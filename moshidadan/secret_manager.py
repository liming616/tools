"""DeepSeek API Key 的 AES-256-GCM 加密与来源解析。"""
import base64
import importlib.util
import json
import os
from dataclasses import dataclass
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"DSK1"
_NONCE_SIZE = 12
_AAD = b"moshidadan:deepseek:v1"


@dataclass(frozen=True)
class ApiKeyResolution:
    """表示一次 API Key 解析结果。"""

    value: str
    source: str
    error: str = ""


def _build_aad(key_version: str) -> bytes:
    """根据密钥版本生成附加认证数据。"""
    return _AAD + b":" + str(key_version or "v1").encode("ascii")


def _validate_master_key(master_key: bytes) -> None:
    """校验 AES-256 主密钥长度。"""
    if len(master_key) != 32:
        raise ValueError("master_key 必须为 32 字节")


def encrypt_api_key(api_key: str, master_key: bytes, key_version: str = "v1") -> str:
    """使用 AES-256-GCM 加密 API Key，返回可跨机器保存的 Base64 密文。"""
    if not api_key:
        raise ValueError("api_key 不能为空")
    _validate_master_key(master_key)
    nonce = os.urandom(_NONCE_SIZE)
    ciphertext = AESGCM(master_key).encrypt(
        nonce, api_key.encode("utf-8"), _build_aad(key_version)
    )
    return base64.b64encode(_MAGIC + nonce + ciphertext).decode("ascii")


def decrypt_api_key(payload: str, master_key: bytes, key_version: str = "v1") -> str:
    """解密 API Key 密文，认证失败时抛出异常。"""
    _validate_master_key(master_key)
    raw = base64.b64decode(payload.encode("ascii"), validate=True)
    if not raw.startswith(_MAGIC) or len(raw) <= len(_MAGIC) + _NONCE_SIZE:
        raise ValueError("不支持的密文格式")
    nonce = raw[len(_MAGIC):len(_MAGIC) + _NONCE_SIZE]
    ciphertext = raw[len(_MAGIC) + _NONCE_SIZE:]
    plain = AESGCM(master_key).decrypt(nonce, ciphertext, _build_aad(key_version))
    return plain.decode("utf-8")


def mask_api_key(api_key: str) -> str:
    """返回只保留前后少量字符的 API Key 掩码。"""
    value = str(api_key or "")
    if len(value) <= 8:
        return "****"
    return value[:3] + "****" + value[-4:]


def load_master_key(python_file: str) -> Optional[bytes]:
    """从构建生成的 Python 模块读取 AES 主密钥。"""
    try:
        spec = importlib.util.spec_from_file_location(
            "app_secret_key_generated", python_file
        )
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        key = module.get_master_key()
        return key if isinstance(key, bytes) and len(key) == 32 else None
    except Exception:
        return None


class SecretManager:
    """按用户 Key、内置 Key、未配置的顺序解析 API Key。"""

    def __init__(
        self,
        runtime_config: dict,
        builtin_secret_path: str,
        master_key: Optional[bytes],
    ):
        self._runtime_config = runtime_config or {}
        self._builtin_secret_path = builtin_secret_path
        self._master_key = master_key

    def resolve(self) -> ApiKeyResolution:
        """返回最终生效的 API Key 及来源。"""
        if self._master_key is None:
            return ApiKeyResolution("", "none", "加密主密钥不可用")
        user_error = ""
        user_cfg = self._runtime_config.get("deepseek") or {}
        user_payload = str(user_cfg.get("api_key_enc") or "").strip()
        if user_payload:
            try:
                return ApiKeyResolution(
                    decrypt_api_key(
                        user_payload,
                        self._master_key,
                        str(user_cfg.get("key_version") or "v1"),
                    ),
                    "user",
                )
            except Exception as exc:
                user_error = "用户 Key 解密失败: " + type(exc).__name__
        builtin_payload, builtin_version = self._load_builtin_secret()
        if builtin_payload:
            try:
                return ApiKeyResolution(
                    decrypt_api_key(
                        builtin_payload, self._master_key, builtin_version
                    ),
                    "builtin",
                )
            except Exception as exc:
                builtin_error = "内置 Key 解密失败: " + type(exc).__name__
                return ApiKeyResolution(
                    "", "none", user_error + "; " + builtin_error
                    if user_error else builtin_error
                )
        return ApiKeyResolution("", "none", user_error or "API Key 未配置")

    def _load_builtin_secret(self) -> tuple[str, str]:
        """读取程序内置 Key 密文及版本。"""
        try:
            with open(self._builtin_secret_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            cfg = data.get("deepseek") or {}
            return (
                str(cfg.get("api_key_enc") or "").strip(),
                str(cfg.get("key_version") or "v1"),
            )
        except (OSError, ValueError, TypeError):
            return "", "v1"
