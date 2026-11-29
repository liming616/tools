"""DeepSeek 识别 Prompt 与响应结构测试。"""
import json
import unittest

from ai_recognition import (
    build_user_content,
    is_order_like,
    validate_ai_payload,
)


class AiRecognitionSchemaTest(unittest.TestCase):
    def test_build_user_content_uses_json(self):
        content = build_user_content(
            "王五 13700137000 北京市", "李四 13900139000 上海市"
        )
        payload = json.loads(content)
        self.assertEqual(payload["sender_text"], "王五 13700137000 北京市")
        self.assertIn("李四", payload["receiver_text"])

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

    def test_validate_payload_rejects_out_of_range_source_index(self):
        payload = {
            "sender": {},
            "receivers": [{"source_indexes": [3], "name": "张三"}],
        }
        with self.assertRaises(ValueError):
            validate_ai_payload(payload, 1)
