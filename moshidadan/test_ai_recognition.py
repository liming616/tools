"""DeepSeek 识别 Prompt 与响应结构测试。"""
import json
import unittest

from ai_recognition import (
    RecognitionCoordinator,
    build_user_content,
    is_order_like,
    validate_ai_payload,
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

    def test_deepseek_result_wins_when_grounded(self):
        outcome = self._coordinator().recognize_pair(
            "王五 13700137000 北京市朝阳区",
            "李四 13900139000 上海市浦东新区",
        )
        self.assertEqual(outcome.sender_fields["sender_name"], "王五")
        self.assertEqual(outcome.receiver_rows[0]["name"], "李四")
        self.assertEqual(outcome.source, "deepseek")

    def test_missing_key_uses_local_result(self):
        outcome = self._coordinator(
            secret_manager=FakeSecretManager("", "none", "API Key 未配置")
        ).recognize_receiver("李四 13900139000 上海市浦东新区")
        self.assertEqual(outcome.source, "local")
        self.assertEqual(outcome.receiver_rows[0]["name"], "本地李四")
        self.assertIn("API Key", outcome.warnings[0])

    def test_input_over_limit_skips_deepseek(self):
        coordinator = self._coordinator(
            config={"deepseek": {"enabled": True, "max_input_chars": 5}}
        )
        outcome = coordinator.recognize_receiver("李四 13900139000 上海市")
        self.assertEqual(outcome.source, "local")
        self.assertIn("超过", outcome.warnings[0])

    def test_client_error_uses_local_and_enters_cooldown(self):
        coordinator = self._coordinator(client=FakeClient(error=RuntimeError("offline")))
        first = coordinator.recognize_receiver("李四 13900139000 上海市")
        second = coordinator.recognize_receiver("李四 13900139000 上海市")
        self.assertEqual(first.source, "local")
        self.assertIn("已使用本地识别", first.warnings[0])
        self.assertIn("冷却", second.warnings[0])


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

    def test_deepseek_merged_rows_falls_back_to_multiline_local_rows(self):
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
        self.assertEqual(outcome.source, "local")
        self.assertEqual(len(outcome.receiver_rows), 2)

    def test_ungrounded_ai_address_falls_back_to_local_address(self):
        payload = self._payload()
        payload["receivers"][0]["full_address"] = "上海市浦东新区xx路2号"
        outcome = self._coordinator(client=FakeClient(payload)).recognize_receiver(
            "李四 13900139000 上海市浦东新区"
        )
        self.assertEqual(
            outcome.receiver_rows[0]["full_address"], "上海市浦东新区"
        )
        self.assertEqual(outcome.source, "mixed")
