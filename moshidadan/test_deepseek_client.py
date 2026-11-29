"""DeepSeek HTTP 客户端测试。"""
import io
import json
import unittest
from unittest import mock
from urllib.error import HTTPError

from deepseek_client import (
    DeepSeekAuthError,
    DeepSeekClient,
    DeepSeekResponseError,
    DeepSeekUnavailableError,
)


def _response(payload):
    fake = mock.MagicMock()
    fake.read.return_value = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    fake.__enter__.return_value = fake
    fake.__exit__.return_value = False
    return fake


class DeepSeekClientTest(unittest.TestCase):
    def test_rejects_invalid_key_format_before_network(self):
        with mock.patch("deepseek_client.urlopen") as urlopen:
            with self.assertRaises(ValueError):
                DeepSeekClient("xx", "https://api.deepseek.com", "deepseek-flash", True)
        urlopen.assert_not_called()

    def test_chat_json_sends_json_mode_and_returns_dict(self):
        response_body = {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": json.dumps({"sender": {}, "receivers": []})},
                }
            ]
        }
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", True
        )
        with mock.patch(
            "deepseek_client.urlopen", return_value=_response(response_body)
        ) as urlopen:
            result = client.chat_json("输出 json", json.dumps({"receiver_text": "张三"}, ensure_ascii=False))

        self.assertEqual(result, {"sender": {}, "receivers": []})
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertNotIn("Authorization", str(payload))

    def test_length_finish_reason_raises(self):
        response_body = {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": json.dumps({"sender": {}})},
                }
            ]
        }
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", True
        )
        with mock.patch("deepseek_client.urlopen", return_value=_response(response_body)):
            with self.assertRaises(DeepSeekResponseError):
                client.chat_json("输出 json", "{}")

    def test_auth_error_is_not_retried(self):
        error = HTTPError(
            "https://api.deepseek.com", 401, "Unauthorized", {}, io.BytesIO(b"")
        )
        client = DeepSeekClient(
            "sk-invalid", "https://api.deepseek.com", "deepseek-flash", True
        )
        try:
            with mock.patch("deepseek_client.urlopen", side_effect=error) as urlopen:
                with self.assertRaises(DeepSeekAuthError):
                    client.chat_json("输出 json", "{}")
            self.assertEqual(urlopen.call_count, 1)
        finally:
            error.close()

    def test_server_error_retries_once(self):
        first = HTTPError(
            "https://api.deepseek.com", 503, "Unavailable", {}, io.BytesIO(b"")
        )
        client = DeepSeekClient(
            "sk-1234567890",
            "https://api.deepseek.com",
            "deepseek-flash",
            True,
            max_retries=1,
        )
        try:
            with mock.patch(
                "deepseek_client.urlopen", side_effect=first
            ) as urlopen, mock.patch("deepseek_client.time.sleep"):
                with self.assertRaises(DeepSeekUnavailableError):
                    client.chat_json("输出 json", "{}")
            self.assertEqual(urlopen.call_count, 2)
        finally:
            first.close()
