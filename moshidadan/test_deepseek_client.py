"""DeepSeek HTTP 客户端测试。"""
import json
import unittest
from unittest import mock

from deepseek_client import (
    DeepSeekAuthError,
    DeepSeekClient,
    DeepSeekResponseError,
    DeepSeekUnavailableError,
)


class _FakeHttpsResponse:
    """模拟 http.client 响应对象。"""

    def __init__(self, payload, status=200, will_close=False):
        self.status = status
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.will_close = will_close

    def read(self):
        return self._body

    def close(self):
        """模拟关闭响应。"""


class _FakeHttpsConnection:
    """记录 HTTPS 连接创建和请求复用情况。"""

    def __init__(self, responses):
        self._responses = list(responses)
        self.connect_count = 0
        self.close_count = 0
        self.requests = []
        self.tunnels = []

    def connect(self):
        self.connect_count += 1

    def set_tunnel(self, host, port, headers=None):
        self.tunnels.append((host, port, headers or {}))

    def request(self, method, path, body, headers):
        self.requests.append((method, path, body, headers))

    def getresponse(self):
        return self._responses.pop(0)

    def close(self):
        self.close_count += 1


def _chat_response(content):
    return {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps(content)},
            }
        ]
    }


class DeepSeekClientTest(unittest.TestCase):
    def setUp(self):
        proxy_patch = mock.patch("deepseek_client.getproxies", return_value={})
        proxy_patch.start()
        self.addCleanup(proxy_patch.stop)

    def test_rejects_invalid_key_format_before_network(self):
        with mock.patch("deepseek_client.HTTPSConnection") as connection_cls:
            with self.assertRaises(ValueError):
                DeepSeekClient("xx", "https://api.deepseek.com", "deepseek-flash", True)
        connection_cls.assert_not_called()

    def test_chat_json_sends_json_mode_and_returns_dict(self):
        expected = {"sender": {}, "receivers": []}
        connection = _FakeHttpsConnection([_FakeHttpsResponse(_chat_response(expected))])
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", True
        )
        with mock.patch("deepseek_client.HTTPSConnection", return_value=connection):
            result = client.chat_json(
                "输出 json",
                json.dumps({"receiver_text": "张三"}, ensure_ascii=False),
            )

        self.assertEqual(result, expected)
        payload = json.loads(connection.requests[0][2].decode("utf-8"))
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
        connection = _FakeHttpsConnection([_FakeHttpsResponse(response_body)])
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", True
        )
        with mock.patch("deepseek_client.HTTPSConnection", return_value=connection):
            with self.assertRaises(DeepSeekResponseError):
                client.chat_json("输出 json", "{}")

    def test_auth_error_is_not_retried(self):
        connection = _FakeHttpsConnection(
            [_FakeHttpsResponse({"error": "unauthorized"}, status=401)]
        )
        client = DeepSeekClient(
            "sk-invalid", "https://api.deepseek.com", "deepseek-flash", True
        )
        with mock.patch("deepseek_client.HTTPSConnection", return_value=connection):
            with self.assertRaises(DeepSeekAuthError):
                client.chat_json("输出 json", "{}")
        self.assertEqual(len(connection.requests), 1)

    def test_server_error_retries_once(self):
        connection = _FakeHttpsConnection(
            [
                _FakeHttpsResponse({"error": "unavailable"}, status=503),
                _FakeHttpsResponse({"error": "unavailable"}, status=503),
            ]
        )
        client = DeepSeekClient(
            "sk-1234567890",
            "https://api.deepseek.com",
            "deepseek-flash",
            True,
            max_retries=1,
        )
        with mock.patch(
            "deepseek_client.HTTPSConnection", return_value=connection
        ), mock.patch("deepseek_client.time.sleep"):
            with self.assertRaises(DeepSeekUnavailableError):
                client.chat_json("输出 json", "{}")
        self.assertEqual(len(connection.requests), 2)

    def test_reuses_https_connection_across_requests(self):
        response_body = _chat_response({"sender": {}, "receivers": []})
        connection = _FakeHttpsConnection(
            [_FakeHttpsResponse(response_body), _FakeHttpsResponse(response_body)]
        )
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", False
        )

        with mock.patch(
            "deepseek_client.HTTPSConnection", return_value=connection
        ) as connection_cls:
            client.chat_json("输出 json", "{}")
            client.chat_json("输出 json", "{}")

        self.assertEqual(connection_cls.call_count, 1)
        self.assertEqual(connection.connect_count, 1)
        self.assertEqual(len(connection.requests), 2)

    def test_prewarm_opens_tls_before_first_request(self):
        response_body = _chat_response({"sender": {}, "receivers": []})
        connection = _FakeHttpsConnection([_FakeHttpsResponse(response_body)])
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", False
        )

        with mock.patch(
            "deepseek_client.HTTPSConnection", return_value=connection
        ) as connection_cls:
            client.prewarm()
            self.assertEqual(connection.connect_count, 1)
            self.assertEqual(connection.requests, [])

            client.chat_json("输出 json", "{}")

        self.assertEqual(connection_cls.call_count, 1)
        self.assertEqual(connection.connect_count, 1)
        self.assertEqual(len(connection.requests), 1)

    def test_server_closed_connection_is_rebuilt_for_next_request(self):
        response_body = _chat_response({"sender": {}, "receivers": []})
        first = _FakeHttpsConnection(
            [_FakeHttpsResponse(response_body, will_close=True)]
        )
        second = _FakeHttpsConnection([_FakeHttpsResponse(response_body)])
        client = DeepSeekClient(
            "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", False
        )

        with mock.patch(
            "deepseek_client.HTTPSConnection", side_effect=[first, second]
        ) as connection_cls:
            client.chat_json("输出 json", "{}")
            client.chat_json("输出 json", "{}")

        self.assertEqual(connection_cls.call_count, 2)
        self.assertEqual(first.close_count, 1)
        self.assertEqual(len(second.requests), 1)

    def test_prewarm_uses_system_https_proxy_tunnel(self):
        connection = _FakeHttpsConnection([])

        with mock.patch(
            "deepseek_client.getproxies",
            return_value={"https": "http://proxy.local:8080"},
        ), mock.patch(
            "deepseek_client.proxy_bypass", return_value=False
        ), mock.patch(
            "deepseek_client.HTTPSConnection", return_value=connection
        ) as connection_cls:
            client = DeepSeekClient(
                "sk-1234567890", "https://api.deepseek.com", "deepseek-flash", False
            )
            client.prewarm()

        self.assertEqual(connection_cls.call_args.args[:2], ("proxy.local", 8080))
        self.assertEqual(
            connection.tunnels,
            [("api.deepseek.com", 443, {})],
        )
