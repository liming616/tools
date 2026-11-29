"""DeepSeek 密钥工具测试。"""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from deepseek_key_tool import (
    clear_user_key,
    collect_generated_secret_datas,
    encrypt_build_key,
    encrypt_user_key,
    generate_master_key,
    load_build_master_key,
    verify_secret,
    write_master_key_module,
)
from secret_manager import encrypt_api_key


class DeepSeekKeyToolTest(unittest.TestCase):
    def test_encrypt_build_key_creates_secret_files(self):
        master_key_b64 = base64.b64encode(b"2" * 32).decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            result = encrypt_build_key("sk-build-key", master_key_b64, directory)
            secret_path = os.path.join(directory, "app_secret.generated.json")
            key_path = os.path.join(directory, "app_secret_key.generated.py")
            self.assertTrue(os.path.exists(secret_path))
            self.assertTrue(os.path.exists(key_path))
            self.assertEqual(result["deepseek"]["api_key_cipher"], "aes-256-gcm-v1")

    def test_encrypt_build_key_rejects_invalid_key_format(self):
        master_key_b64 = base64.b64encode(b"7" * 32).decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                encrypt_build_key("xx", master_key_b64, directory)

    def test_init_master_key_creates_module_without_api_key(self):
        with tempfile.TemporaryDirectory() as directory:
            key_file = write_master_key_module(generate_master_key(), directory)
            self.assertTrue(Path(key_file).exists())
            source = Path(key_file).read_text(encoding="utf-8")
            self.assertIn("get_master_key", source)
            self.assertNotIn("sk-", source)

    def test_verify_secret_rejects_invalid_key_format(self):
        master_key_b64 = base64.b64encode(b"9" * 32).decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            result = encrypt_build_key("sk-build-key", master_key_b64, directory)
            secret_file = Path(directory) / "app_secret.generated.json"
            data = json.loads(secret_file.read_text(encoding="utf-8"))
            data["deepseek"]["api_key_enc"] = encrypt_api_key("xx", b"9" * 32)
            secret_file.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_secret(str(secret_file), master_key_b64)

    def test_user_key_round_trip_and_clear(self):
        master_key_b64 = base64.b64encode(b"3" * 32).decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.json")
            Path(config_path).write_text(
                json.dumps({"deepseek": {}}), encoding="utf-8"
            )
            self.assertTrue(
                encrypt_user_key("sk-user-key", master_key_b64, config_path)
            )
            self.assertEqual(verify_secret(config_path, master_key_b64), "sk-user-key")
            self.assertTrue(clear_user_key(config_path))
            with open(config_path, "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["deepseek"]["api_key_enc"], "")

    def test_collect_generated_secret_datas_is_conditional(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(collect_generated_secret_datas(directory), [])
            (Path(directory) / "app_secret.generated.json").write_text(
                "{}", encoding="utf-8"
            )
            (Path(directory) / "app_secret_key.generated.py").write_text(
                "SECRET_KEY_B64 = ''\n", encoding="utf-8"
            )
            self.assertEqual(
                collect_generated_secret_datas(directory),
                [
                    ("app_secret.generated.json", "."),
                    ("app_secret_key.generated.py", "."),
                ],
            )


    def test_load_master_key_from_env_file(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env.build"
            env_file.write_text(
                "MOSHIDADAN_SECRET_KEY=" + base64.b64encode(b"6" * 32).decode("ascii") + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                load_build_master_key(str(env_file)),
                base64.b64encode(b"6" * 32).decode("ascii"),
            )

    def test_one_click_batch_exists_and_calls_tool(self):
        batch = Path(__file__).with_name("setup_deepseek_key.bat")
        self.assertTrue(batch.exists())
        content = batch.read_text(encoding="utf-8")
        self.assertIn("deepseek_key_tool.py encrypt-build-key", content)
        self.assertNotIn("set /p", content.lower())
