"""DeepSeek OpenAI 兼容 HTTP 客户端。"""
import json
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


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
    """调用 DeepSeek Chat Completions JSON 模式。"""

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
        request = Request(
            self._base_url + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + self._api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        last_error = None
        for attempt in range(self._max_retries + 1):
            try:
                with urlopen(request, timeout=self._timeout_seconds) as response:
                    body = json.loads(response.read().decode("utf-8"))
                choice = body.get("choices", [{}])[0]
                if choice.get("finish_reason") == "length":
                    raise DeepSeekResponseError("DeepSeek 输出被截断")
                content = choice.get("message", {}).get("content", "")
                if not str(content or "").strip():
                    raise DeepSeekResponseError("DeepSeek 返回空 JSON 内容")
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise DeepSeekResponseError("DeepSeek 返回的 JSON 顶层不是对象")
                return parsed
            except HTTPError as exc:
                if exc.code in (401, 402, 403):
                    raise DeepSeekAuthError("DeepSeek 认证或账户状态异常") from exc
                if exc.code == 429:
                    last_error = DeepSeekRateLimitError("DeepSeek 请求被限流")
                    if attempt < self._max_retries:
                        time.sleep(1.0)
                        continue
                    raise last_error from exc
                if exc.code in (408, 500, 502, 503, 504):
                    last_error = DeepSeekUnavailableError("DeepSeek 服务暂不可用")
                    if attempt < self._max_retries:
                        time.sleep(1.0)
                        continue
                    raise last_error from exc
                raise DeepSeekUnavailableError("DeepSeek HTTP " + str(exc.code)) from exc
            except (socket.timeout, TimeoutError) as exc:
                last_error = DeepSeekUnavailableError("DeepSeek 请求超时")
                if attempt < self._max_retries:
                    time.sleep(1.0)
                    continue
                raise last_error from exc
            except URLError as exc:
                raise DeepSeekUnavailableError("DeepSeek 网络不可用") from exc
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise DeepSeekResponseError("DeepSeek 返回内容无法解析") from exc
        raise last_error or DeepSeekUnavailableError("DeepSeek 请求失败")
