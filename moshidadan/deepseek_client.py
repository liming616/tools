"""DeepSeek OpenAI 兼容 HTTP 客户端。"""
import base64
import http.client
import json
from http.client import HTTPSConnection
import socket
import ssl
import time
from urllib.parse import unquote, urlsplit
from urllib.request import getproxies, proxy_bypass


class DeepSeekError(Exception):
    """DeepSeek 客户端基础异常。"""


class DeepSeekAuthError(DeepSeekError):
    """认证、权限或余额异常。"""


class DeepSeekRateLimitError(DeepSeekError):
    """限流异常。"""


class DeepSeekUnavailableError(DeepSeekError):
    """网络或服务不可用异常。"""


class DeepSeekResponseError(DeepSeekError):
    """空内容、截断或非法 JSON 异常。"""


class DeepSeekClient:
    """调用 DeepSeek Chat Completions JSON 模式并复用 HTTPS 连接。"""

    def __init__(
        self,
        api_key,
        base_url,
        model,
        thinking_enabled,
        timeout_seconds=25,
        max_retries=1,
    ):
        self._api_key = str(api_key or "").strip()
        self._base_url = str(base_url or "https://api.deepseek.com").rstrip("/")
        self._model = str(model or "deepseek-flash").strip()
        self._thinking_enabled = bool(thinking_enabled)
        self._timeout_seconds = int(timeout_seconds)
        self._max_retries = max(0, int(max_retries))
        if not self._api_key:
            raise ValueError("api_key 不能为空")
        if len(self._api_key) <= 8 or not self._api_key.startswith("sk-"):
            raise ValueError("DeepSeek API Key 格式无效，应以 sk- 开头")
        if not self._base_url.startswith("https://"):
            raise ValueError("base_url 必须使用 HTTPS")

        parsed = urlsplit(self._base_url)
        if not parsed.hostname:
            raise ValueError("base_url 缺少有效主机名")
        self._host = parsed.hostname
        self._port = parsed.port or 443
        self._request_path = (parsed.path.rstrip("/") or "") + "/chat/completions"
        self._proxy = self._resolve_proxy()
        self._ssl_context = ssl.create_default_context()
        self._connection = None
        self._last_used = 0.0
        self._idle_timeout_seconds = 60.0

    def prewarm(self) -> None:
        """提前建立 TLS 连接，供首次识别直接复用。"""
        connect_timeout = min(5.0, float(self._timeout_seconds))
        try:
            self._ensure_connection(connect_timeout)
        except (http.client.HTTPException, OSError):
            self.close()
            raise

    def close(self) -> None:
        """关闭当前持久连接。"""
        connection = self._connection
        self._connection = None
        self._last_used = 0.0
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

    def chat_json(self, system_prompt: str, user_content: str) -> dict:
        """调用 DeepSeek 并返回解析后的 JSON 对象。"""
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "thinking": {
                "type": "enabled" if self._thinking_enabled else "disabled"
            },
            "temperature": 0,
            "max_tokens": 2048,
            "stream": False,
        }
        last_error = None
        for attempt in range(self._max_retries + 1):
            try:
                status, body_bytes = self._post_json(payload)
            except (socket.timeout, TimeoutError) as exc:
                last_error = DeepSeekUnavailableError("DeepSeek 请求超时")
                if attempt < self._max_retries:
                    time.sleep(1.0)
                    continue
                raise last_error from exc
            except (http.client.HTTPException, OSError) as exc:
                last_error = DeepSeekUnavailableError("DeepSeek 网络不可用")
                if attempt < self._max_retries:
                    time.sleep(1.0)
                    continue
                raise last_error from exc

            if status in (401, 402, 403):
                raise DeepSeekAuthError("DeepSeek 认证或账户状态异常")
            if status == 429:
                last_error = DeepSeekRateLimitError("DeepSeek 请求被限流")
                if attempt < self._max_retries:
                    time.sleep(1.0)
                    continue
                raise last_error
            if status in (408, 500, 502, 503, 504):
                last_error = DeepSeekUnavailableError("DeepSeek 服务暂不可用")
                if attempt < self._max_retries:
                    time.sleep(1.0)
                    continue
                raise last_error
            if status >= 400:
                raise DeepSeekUnavailableError("DeepSeek HTTP " + str(status))

            try:
                body = json.loads(body_bytes.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise DeepSeekResponseError("DeepSeek 返回内容无法解析") from exc
            choice = (body.get("choices") or [{}])[0]
            if choice.get("finish_reason") == "length":
                raise DeepSeekResponseError("DeepSeek 输出被截断")
            content = choice.get("message", {}).get("content", "")
            if not str(content or "").strip():
                raise DeepSeekResponseError("DeepSeek 返回空 JSON 内容")
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                raise DeepSeekResponseError("DeepSeek 返回内容无法解析") from exc
            if not isinstance(parsed, dict):
                raise DeepSeekResponseError("DeepSeek 返回的 JSON 顶层不是对象")
            return parsed
        raise last_error or DeepSeekUnavailableError("DeepSeek 请求失败")

    def _ensure_connection(self, connect_timeout=None):
        """按空闲时间维护连接，并在需要时建立 TLS。"""
        now = time.monotonic()
        if (
            self._connection is not None
            and now - self._last_used > self._idle_timeout_seconds
        ):
            self.close()
        if self._connection is None:
            timeout = connect_timeout or self._timeout_seconds
            connection_host = self._host
            connection_port = self._port
            if self._proxy is not None:
                connection_host = self._proxy["host"]
                connection_port = self._proxy["port"]
            connection = HTTPSConnection(
                connection_host,
                connection_port,
                timeout=timeout,
                context=self._ssl_context,
            )
            if self._proxy is not None:
                connection.set_tunnel(
                    self._host,
                    self._port,
                    headers=self._proxy["headers"],
                )
            self._connection = connection
            connection.connect()
            if connect_timeout is not None and getattr(connection, "sock", None):
                connection.sock.settimeout(self._timeout_seconds)
        self._last_used = now
        return self._connection

    def _post_json(self, payload):
        """发送一次 HTTP 请求，保留可复用的连接。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Connection": "keep-alive",
        }
        connection = self._ensure_connection()
        try:
            connection.request("POST", self._request_path, body, headers)
            response = connection.getresponse()
            status = response.status
            body_bytes = response.read()
            will_close = bool(response.will_close)
            response.close()
            self._last_used = time.monotonic()
            if will_close:
                self.close()
            return status, body_bytes
        except Exception:
            self.close()
            raise

    def _resolve_proxy(self):
        """解析系统 HTTPS 代理并生成隧道认证头。"""
        try:
            proxies = getproxies()
            proxy_url = str(proxies.get("https") or proxies.get("http") or "").strip()
            if not proxy_url or proxy_bypass(self._host):
                return None
            if "://" not in proxy_url:
                proxy_url = "http://" + proxy_url
            parsed = urlsplit(proxy_url)
            if not parsed.hostname:
                return None
            headers = {}
            if parsed.username:
                username = unquote(parsed.username)
                password = unquote(parsed.password or "")
                token = base64.b64encode(
                    (username + ":" + password).encode("utf-8")
                ).decode("ascii")
                headers["Proxy-Authorization"] = "Basic " + token
            return {
                "host": parsed.hostname,
                "port": parsed.port or 8080,
                "headers": headers,
            }
        except (OSError, ValueError):
            return None
