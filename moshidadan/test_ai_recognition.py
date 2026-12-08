"""DeepSeek 识别 Prompt 与响应结构测试。"""
import json
import unittest
from unittest import mock

from ai_recognition import (
    RecognitionCoordinator,
    SplitOutcome,
    build_user_content,
    is_order_like,
    validate_ai_payload,
    validate_split_payload,
    validate_smart_ai_payload,
)
from secret_manager import ApiKeyResolution


class AiRecognitionSchemaTest(unittest.TestCase):
    def test_build_user_content_uses_json(self):
        content = build_user_content(
            "王五 13700137000 北京市", "李四 13900139000 上海市"
        )
        payload = json.loads(content)
        self.assertEqual(payload["sender_text"], "王五 13700137000 北京市")
        self.assertEqual(payload["receiver_lines"], ["李四 13900139000 上海市"])

    def test_order_like_requires_phone_address_or_label(self):
        self.assertTrue(is_order_like("张三 13800138000 北京市朝阳区"))
        self.assertFalse(is_order_like("今天下午开会"))

    def test_smart_payload_allows_duplicate_source_when_original_repeats(self):
        source = (
            "张三 13800138000 北京市朝阳区\n"
            "张三 13800138000 北京市朝阳区"
        )
        row = {
            "source_text": "张三 13800138000 北京市朝阳区",
            "name": "张三",
            "phone": "13800138000",
            "landline": "",
            "full_address": "北京市朝阳区",
            "unmatched_text": "",
            "confidence": 0.9,
        }
        payload = {"sender": {}, "receivers": [row, dict(row)]}
        self.assertEqual(validate_smart_ai_payload(payload, source), payload)

    def test_smart_payload_rejects_duplicate_count_above_original(self):
        source = "张三 13800138000 北京市朝阳区"
        row = {
            "source_text": source,
            "name": "张三",
            "phone": "13800138000",
            "landline": "",
            "full_address": "北京市朝阳区",
            "unmatched_text": "",
            "confidence": 0.9,
        }
        with self.assertRaisesRegex(ValueError, "返回次数超过原文"):
            validate_smart_ai_payload(
                {"sender": {}, "receivers": [row, dict(row)]},
                source,
            )

    def test_split_payload_allows_duplicate_fragment_when_original_repeats(self):
        fragment = "张三 13800138000 北京市朝阳区"
        source = fragment + "\n" + fragment
        payload = {"receivers": [fragment, fragment]}
        self.assertEqual(validate_split_payload(payload, source), payload)

    def test_validate_payload_accepts_valid_structure(self):
        payload = {
            "sender": {"name": "王五"},
            "receivers": [
                {
                    "source_indexes": [0],
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                }
            ],
        }
        self.assertEqual(validate_ai_payload(payload, 1), payload)

    def test_validate_payload_rejects_non_object_sender(self):
        with self.assertRaises(ValueError):
            validate_ai_payload({"sender": "bad", "receivers": []}, 1)

    def test_validate_payload_rejects_merged_receiver_lines(self):
        payload = {
            "sender": {},
            "receivers": [{"source_indexes": [0], "name": "张三"}],
        }
        with self.assertRaises(ValueError):
            validate_ai_payload(payload, 2)

    def test_validate_payload_rejects_out_of_range_source_index(self):
        payload = {
            "sender": {},
            "receivers": [{"source_indexes": [3], "name": "张三"}],
        }
        with self.assertRaises(ValueError):
            validate_ai_payload(payload, 1)


    def test_split_payload_accepts_grounded_receiver_fragments(self):
        source = "张三 13800138000 北京市朝阳区 李四 13900139000 上海市浦东新区"
        payload = {
            "receivers": [
                "张三 13800138000 北京市朝阳区",
                "李四 13900139000 上海市浦东新区",
            ]
        }
        self.assertEqual(validate_split_payload(payload, source), payload)

    def test_split_payload_rejects_invented_fragment(self):
        source = "张三 13800138000 北京市朝阳区"
        with self.assertRaises(ValueError):
            validate_split_payload(
                {"receivers": ["张三 13800138000 北京市朝阳区", "王五 13900139000"]},
                source,
            )

    def test_smart_payload_accepts_multiple_source_texts(self):
        source = "张三 13800138000 北京市朝阳区 李四 13900139000 上海市浦东新区"
        payload = {
            "sender": {},
            "receivers": [
                {
                    "source_text": "张三 13800138000 北京市朝阳区",
                    "name": "张三",
                    "phone": "13800138000",
                    "landline": "",
                    "full_address": "北京市朝阳区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
                {
                    "source_text": "李四 13900139000 上海市浦东新区",
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
            ],
        }
        self.assertEqual(validate_smart_ai_payload(payload, source), payload)


class FakeClient:
    """返回可配置 DeepSeek JSON 的测试客户端。"""

    def __init__(self, payload=None, error=None):
        self._payload = payload
        self._error = error

    def chat_json(self, system_prompt, user_content):
        if self._error is not None:
            raise self._error
        return self._payload


class FakeSecretManager:
    """返回固定测试 Key。"""

    def __init__(self, value="sk-test", source="builtin", error=""):
        self._value = value
        self._source = source
        self._error = error

    def resolve(self):
        return ApiKeyResolution(self._value, self._source, self._error)


class RecognitionCoordinatorTest(unittest.TestCase):
    def _payload(self):
        return {
            "sender": {
                "name": "王五",
                "phone": "13700137000",
                "landline": "",
                "full_address": "北京市朝阳区",
                "company": "",
                "confidence": 0.9,
            },
            "receivers": [
                {
                    "source_indexes": [0],
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                }
            ],
        }

    def _coordinator(self, client=None, secret_manager=None, config=None):
        return RecognitionCoordinator(
            config or {"deepseek": {"enabled": True}},
            secret_manager or FakeSecretManager(),
            lambda key: client or FakeClient(self._payload()),
            lambda text: {
                "sender_name": "本地王五",
                "sender_phone": "13700137000",
                "sender_landline": "",
                "sender_address": "北京市朝阳区",
                "sender_company": "",
                "sender_warehouse_code": "",
            },
            lambda text: [
                {
                    "name": "本地李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "notes": "",
                }
            ],
        )

    def test_split_receivers_returns_multiple_fragments(self):
        source = (
            "张三 13800138000 北京市朝阳区 "
            "李四 13900139000 上海市浦东新区"
        )
        client = FakeClient({
            "receivers": [
                "张三 13800138000 北京市朝阳区",
                "李四 13900139000 上海市浦东新区",
            ]
        })
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: client,
            lambda text: {},
            lambda text: [],
        )

        outcome = coordinator.split_receivers(source)

        self.assertEqual(outcome.source, "deepseek")
        self.assertEqual(len(outcome.lines), 2)
        self.assertIn("张三", outcome.lines[0])

    def test_smart_recognition_returns_multiple_rows_without_line_input(self):
        source = (
            "张三 13800138000 北京市朝阳区 "
            "李四 13900139000 上海市浦东新区"
        )
        client = FakeClient({
            "sender": {},
            "receivers": [
                {
                    "source_text": "张三 13800138000 北京市朝阳区",
                    "name": "张三",
                    "phone": "13800138000",
                    "landline": "",
                    "full_address": "北京市朝阳区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
                {
                    "source_text": "李四 13900139000 上海市浦东新区",
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
            ],
        })
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: client,
            lambda text: {},
            lambda text: [],
        )

        outcome = coordinator.recognize_smart("", source)

        self.assertEqual([row["name"] for row in outcome.receiver_rows], ["张三", "李四"])
        self.assertEqual(outcome.source, "deepseek")

    def test_deepseek_result_wins_when_grounded(self):
        outcome = self._coordinator().recognize_pair(
            "王五 13700137000 北京市朝阳区",
            "李四 13900139000 上海市浦东新区",
        )
        self.assertEqual(outcome.sender_fields["sender_name"], "王五")
        self.assertEqual(outcome.receiver_rows[0]["name"], "李四")
        self.assertEqual(outcome.source, "deepseek")

    def test_missing_key_does_not_use_local_recognition(self):
        local_sender = mock.Mock(return_value={"sender_name": "本地寄件人"})
        local_receiver = mock.Mock(return_value=[{"name": "本地李四"}])
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager("", "none", "API Key 未配置"),
            lambda key: FakeClient(self._payload()),
            local_sender,
            local_receiver,
        )
        outcome = coordinator.recognize_receiver("李四 13900139000 上海市浦东新区")
        self.assertEqual(outcome.source, "error")
        self.assertEqual(outcome.receiver_rows, [])
        self.assertIn("API Key", outcome.warnings[0])
        local_sender.assert_not_called()
        local_receiver.assert_not_called()

    def test_input_over_limit_does_not_use_local_recognition(self):
        local_sender = mock.Mock()
        local_receiver = mock.Mock()
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True, "max_input_chars": 5}},
            FakeSecretManager(),
            lambda key: FakeClient(self._payload()),
            local_sender,
            local_receiver,
        )
        outcome = coordinator.recognize_receiver("李四 13900139000 上海市")
        self.assertEqual(outcome.source, "error")
        self.assertEqual(outcome.receiver_rows, [])
        self.assertIn("超过", outcome.warnings[0])
        local_sender.assert_not_called()
        local_receiver.assert_not_called()

    def test_client_error_does_not_use_local_and_enters_cooldown(self):
        local_sender = mock.Mock()
        local_receiver = mock.Mock()
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(error=RuntimeError("offline")),
            local_sender,
            local_receiver,
        )
        first = coordinator.recognize_receiver("李四 13900139000 上海市")
        second = coordinator.recognize_receiver("李四 13900139000 上海市")
        self.assertEqual(first.source, "error")
        self.assertEqual(first.receiver_rows, [])
        self.assertIn("未使用本地兜底", first.warnings[0])
        self.assertIn("冷却", second.warnings[0])
        local_sender.assert_not_called()
        local_receiver.assert_not_called()

    def test_deepseek_disabled_still_uses_local_recognition(self):
        local_receiver = mock.Mock(return_value=[{"name": "本地李四"}])
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": False}},
            FakeSecretManager(),
            lambda key: FakeClient(self._payload()),
            lambda text: {"sender_name": "本地寄件人"},
            local_receiver,
        )
        outcome = coordinator.recognize_receiver("李四 13900139000 上海市")
        self.assertEqual(outcome.source, "local")
        self.assertEqual(outcome.receiver_rows[0]["name"], "本地李四")
        local_receiver.assert_called_once()

    def test_coordinator_reuses_client_for_same_api_key(self):
        factory = mock.Mock(return_value=FakeClient(self._payload()))
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            factory,
            lambda text: {},
            lambda text: [{}],
        )

        coordinator.recognize_receiver("李四 13900139000 上海市浦东新区")
        coordinator.recognize_receiver("王五 13800138000 北京市朝阳区")

        self.assertEqual(factory.call_count, 1)

    def test_coordinator_rebuilds_client_when_api_key_changes(self):
        factory = mock.Mock(return_value=FakeClient(self._payload()))
        secret_manager = mock.Mock()
        secret_manager.resolve.side_effect = [
            ApiKeyResolution("sk-first", "user", ""),
            ApiKeyResolution("sk-second", "user", ""),
        ]
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            secret_manager,
            factory,
            lambda text: {},
            lambda text: [{}],
        )

        coordinator.recognize_receiver("李四 13900139000 上海市浦东新区")
        coordinator.recognize_receiver("李四 13900139000 上海市浦东新区")

        self.assertEqual(factory.call_count, 2)

    def test_prewarm_uses_the_client_cached_for_recognition(self):
        client = mock.Mock()
        client.chat_json.return_value = self._payload()
        factory = mock.Mock(return_value=client)
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            factory,
            lambda text: {},
            lambda text: [{}],
        )

        coordinator.prewarm()
        coordinator.recognize_receiver("李四 13900139000 上海市浦东新区")

        client.prewarm.assert_called_once_with()
        client.chat_json.assert_called_once()
        self.assertEqual(factory.call_count, 1)

    def test_prewarm_failure_does_not_block_recognition(self):
        client = mock.Mock()
        client.prewarm.side_effect = OSError("offline")
        client.chat_json.return_value = self._payload()
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            mock.Mock(return_value=client),
            lambda text: {},
            lambda text: [{}],
        )

        coordinator.prewarm()
        outcome = coordinator.recognize_pair(
            "王五 13700137000 北京市朝阳区",
            "李四 13900139000 上海市浦东新区",
        )

        self.assertEqual(outcome.source, "deepseek")
        client.chat_json.assert_called_once()


    def test_multiline_input_returns_one_row_per_line(self):
        payload = {
            "sender": {},
            "receivers": [
                {
                    "source_indexes": [0],
                    "name": "张三",
                    "phone": "13800138000",
                    "landline": "",
                    "full_address": "北京市朝阳区xx路1号",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
                {
                    "source_indexes": [1],
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区yy路2号",
                    "unmatched_text": "",
                    "confidence": 0.9,
                },
            ],
        }
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [
                {"name": "张三"},
                {"name": "李四"},
            ],
        )
        outcome = coordinator.recognize_receiver(
            "张三 13800138000 北京市朝阳区xx路1号\n"
            "李四 13900139000 上海市浦东新区yy路2号"
        )
        self.assertEqual(len(outcome.receiver_rows), 2)
        self.assertEqual(
            [row["name"] for row in outcome.receiver_rows], ["张三", "李四"]
        )

    def test_deepseek_merged_rows_moves_source_lines_to_notes(self):
        payload = self._payload()
        payload["sender"] = {}
        payload["receivers"][0]["source_indexes"] = [0]
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [{"name": "张三"}, {"name": "李四"}],
        )
        outcome = coordinator.recognize_receiver(
            "张三 13800138000 北京市朝阳区xx路1号\n"
            "李四 13900139000 上海市浦东新区yy路2号"
        )
        self.assertEqual(outcome.source, "mixed")
        self.assertEqual(len(outcome.receiver_rows), 2)
        self.assertEqual([row["name"] for row in outcome.receiver_rows], ["", ""])
        self.assertEqual(
            [row["notes"] for row in outcome.receiver_rows],
            [
                "张三 13800138000 北京市朝阳区xx路1号",
                "李四 13900139000 上海市浦东新区yy路2号",
            ],
        )

    def test_deepseek_receiver_gets_item_count_from_source_text(self):
        """DeepSeek 模式也使用同一规则回填总件数。"""
        payload = self._payload()
        payload["receivers"][0]["full_address"] = "上海市浦东新区"
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [{}],
        )

        outcome = coordinator.recognize_pair(
            "王五 13700137000 北京市朝阳区",
            "李四 13900139000 上海市浦东新区 苹果x2 香蕉x3",
        )

        self.assertEqual(outcome.receiver_rows[0]["item_count"], "5")

    def test_deepseek_packaging_range_keeps_count_and_full_product_note(self):
        source = "李四 13900139000 上海市浦东新区 5箱芒果4-6个装"
        payload = {
            "sender": {},
            "receivers": [
                {
                    "source_text": source,
                    "name": "李四",
                    "phone": "13900139000",
                    "landline": "",
                    "full_address": "上海市浦东新区",
                    "unmatched_text": "",
                    "confidence": 0.9,
                }
            ],
        }
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [{}],
        )

        outcome = coordinator.recognize_smart("", source)

        row = outcome.receiver_rows[0]
        self.assertEqual(row["item_count"], "5")
        self.assertEqual(row["notes"], "5箱芒果4-6个装")

    def test_smart_validation_error_includes_specific_reason(self):
        source = "张三 13800138000 北京市朝阳区"
        row = {
            "source_text": source,
            "name": "张三",
            "phone": "13800138000",
            "landline": "",
            "full_address": "北京市朝阳区",
            "unmatched_text": "",
            "confidence": 0.9,
        }
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(
                {"sender": {}, "receivers": [row, dict(row)]}
            ),
            lambda text: {},
            lambda text: [],
        )

        outcome = coordinator.recognize_smart("", source)

        self.assertEqual(outcome.source, "error")
        self.assertIn("返回次数超过原文", outcome.warnings[0])

    def test_ungrounded_ai_address_uses_local_grounded_fallback(self):
        payload = self._payload()
        payload["receivers"][0]["full_address"] = "上海市浦东新区xx路2号"
        outcome = self._coordinator(client=FakeClient(payload)).recognize_receiver(
            "李四 13900139000 上海市浦东新区"
        )
        self.assertEqual(
            outcome.receiver_rows[0]["full_address"],
            "上海市浦东新区",
        )
        self.assertEqual(outcome.receiver_rows[0]["name"], "李四")
        self.assertEqual(outcome.source, "mixed")
        self.assertTrue(outcome.warnings)


    def test_empty_deepseek_receiver_puts_source_in_notes_without_local_fields(self):
        payload = {
            "sender": {},
            "receivers": [
                {
                    "source_indexes": [0],
                    "name": "",
                    "phone": "",
                    "landline": "",
                    "full_address": "",
                    "unmatched_text": "",
                    "confidence": 0.0,
                }
            ],
        }
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [
                {
                    "name": "孙先生",
                    "phone": "18273823222",
                    "landline": "",
                    "full_address": "孙先生 18273823222",
                    "notes": "",
                }
            ],
        )

        outcome = coordinator.recognize_receiver("孙先生 18273823222")

        row = outcome.receiver_rows[0]
        self.assertEqual(row["name"], "")
        self.assertEqual(row["phone"], "")
        self.assertEqual(row["full_address"], "")
        self.assertEqual(row["notes"], "孙先生 18273823222")
        self.assertIn("未返回有效收件人信息", outcome.warnings[0])

    def test_deepseek_truncated_city_address_uses_local_complete_candidate(self):
        """回归：AI 地址截断时补全地址，且地址不得进入备注。"""
        source = (
            "2箱中果，沈阳市皇姑区昆山西路148-4号，"
            "15640300099无忧小草"
        )
        payload = {
            "sender": {},
            "receivers": [
                {
                    "source_indexes": [0],
                    "name": "",
                    "phone": "15640300099",
                    "landline": "",
                    "full_address": "山西路148-4号",
                    "unmatched_text": "2箱中果",
                    "confidence": 0.9,
                }
            ],
        }
        coordinator = RecognitionCoordinator(
            {"deepseek": {"enabled": True}},
            FakeSecretManager(),
            lambda key: FakeClient(payload),
            lambda text: {},
            lambda text: [],
        )

        outcome = coordinator.recognize_pair("", source)
        row = outcome.receiver_rows[0]

        self.assertEqual(row["name"], "无忧小草")
        self.assertEqual(row["full_address"], "沈阳市皇姑区昆山西路148-4号")
        self.assertEqual(row["notes"], "2箱中果")
        self.assertEqual(row["item_count"], "2")
