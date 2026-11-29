"""DeepSeek Key 构建期加密、验证和清理工具。"""
import argparse
import base64
import getpass
import json
import os
from pathlib import Path

from secret_manager import decrypt_api_key, encrypt_api_key, mask_api_key


def _write_json(path: Path, data: dict) -> None:
    """使用 UTF-8 原子写入 JSON。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def generate_master_key() -> str:
    """生成 32 字节随机主密钥的 Base64 文本。"""
    return base64.b64encode(os.urandom(32)).decode("ascii")


def write_master_key_module(master_key_b64: str, output_dir: str) -> str:
    """生成运行时读取的 AES 主密钥模块。"""
    master_key = base64.b64decode(master_key_b64, validate=True)
    if len(master_key) != 32:
        raise ValueError("主密钥必须为 32 字节")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    key_file = output / "app_secret_key.generated.py"
    key_file.write_text(
        "import base64\n"
        f"SECRET_KEY_B64 = {master_key_b64!r}\n"
        "def get_master_key():\n"
        "    return base64.b64decode(SECRET_KEY_B64)\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(key_file)


def _validate_api_key(api_key: str) -> str:
    """校验 DeepSeek API Key 的基本格式。"""
    value = str(api_key or "").strip()
    if not value:
        raise ValueError("DEEPSEEK_API_KEY 未配置")
    if len(value) <= 8 or not value.startswith("sk-"):
        raise ValueError("DeepSeek API Key 格式无效，应以 sk- 开头")
    return value


def encrypt_build_key(api_key: str, master_key_b64: str, output_dir: str) -> dict:
    """生成程序内置 API Key 密文和主密钥模块。"""
    api_key = _validate_api_key(api_key)
    master_key = base64.b64decode(master_key_b64, validate=True)
    payload = encrypt_api_key(api_key, master_key)
    secret_data = {
        "deepseek": {
            "api_key_cipher": "aes-256-gcm-v1",
            "api_key_enc": payload,
            "key_version": "v1",
        }
    }
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    _write_json(output / "app_secret.generated.json", secret_data)
    write_master_key_module(master_key_b64, output_dir)
    return secret_data


def encrypt_user_key(api_key: str, master_key_b64: str, config_path: str) -> bool:
    """把用户自定义 API Key 加密写入运行配置。"""
    api_key = _validate_api_key(api_key)
    master_key = base64.b64decode(master_key_b64, validate=True)
    payload = encrypt_api_key(api_key, master_key)
    path = Path(config_path)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    deepseek = data.setdefault("deepseek", {})
    deepseek["api_key_cipher"] = "aes-256-gcm-v1"
    deepseek["api_key_enc"] = payload
    deepseek.setdefault("key_version", "v1")
    _write_json(path, data)
    return True


def verify_secret(secret_file: str, master_key_b64: str) -> str:
    """验证密文可解密并返回明文，供调用方立即掩码或使用。"""
    master_key = base64.b64decode(master_key_b64, validate=True)
    data = json.loads(Path(secret_file).read_text(encoding="utf-8"))
    payload = str((data.get("deepseek") or {}).get("api_key_enc") or "")
    if not payload:
        raise ValueError("api_key_enc 未配置")
    return _validate_api_key(decrypt_api_key(payload, master_key))


def clear_user_key(config_path: str) -> bool:
    """清除运行配置中的用户自定义 API Key。"""
    path = Path(config_path)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data.setdefault("deepseek", {})["api_key_enc"] = ""
    _write_json(path, data)
    return True


def collect_generated_secret_datas(directory: str = ".") -> list[tuple[str, str]]:
    """返回 PyInstaller 需要打包的已生成密钥文件。"""
    result = []
    base = Path(directory)
    for name in ("app_secret.generated.json", "app_secret_key.generated.py"):
        if (base / name).exists():
            result.append((name, "."))
    return result


def load_build_master_key(env_file: str = ".env.build") -> str:
    """从构建环境文件读取主密钥 Base64。"""
    path = Path(env_file)
    if not path.exists():
        return ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("MOSHIDADAN_SECRET_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return ""
    return ""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DeepSeek Key 加密工具")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-master-key", help="生成构建主密钥模块")
    sub.add_parser("encrypt-build-key", help="生成程序内置 Key 密文")
    sub.add_parser("encrypt-user-key", help="加密写入用户自定义 Key")
    sub.add_parser("verify", help="验证配置或内置密文")
    sub.add_parser("clear", help="清除用户自定义 Key")
    return parser


def main(argv=None) -> int:
    """命令行入口。"""
    args = _build_parser().parse_args(argv)
    master_key_b64 = os.environ.get("MOSHIDADAN_SECRET_KEY", "")
    if args.command == "init-master-key":
        master_key_b64 = generate_master_key()
        write_master_key_module(master_key_b64, os.getcwd())
        Path(".env.build").write_text(
            "MOSHIDADAN_SECRET_KEY=" + master_key_b64 + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print("已生成 app_secret_key.generated.py 和 .env.build")
        return 0
    if not master_key_b64:
        master_key_b64 = load_build_master_key(".env.build")
    if not master_key_b64:
        raise SystemExit("MOSHIDADAN_SECRET_KEY 未配置，且未找到 .env.build")
    if args.command == "encrypt-build-key":
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            api_key = getpass.getpass("请输入 DeepSeek API Key（输入不显示）: ").strip()
        encrypt_build_key(api_key, master_key_b64, os.getcwd())
        print("已生成 app_secret.generated.json")
    elif args.command == "encrypt-user-key":
        api_key = getpass.getpass("DeepSeek API Key: ")
        encrypt_user_key(api_key, master_key_b64, os.path.join(os.getcwd(), "config.json"))
        print("已加密写入 config.json")
    elif args.command == "verify":
        for name in ("config.json", "app_secret.generated.json"):
            path = os.path.join(os.getcwd(), name)
            if os.path.exists(path):
                try:
                    print(name + ": " + mask_api_key(verify_secret(path, master_key_b64)))
                except Exception as exc:
                    print(name + ": FAILED " + type(exc).__name__)
    elif args.command == "clear":
        clear_user_key(os.path.join(os.getcwd(), "config.json"))
        print("已清除用户自定义 Key")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
