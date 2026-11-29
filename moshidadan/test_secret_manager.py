"""AES 密钥管理测试。"""
import json
import os
import tempfile
import unittest

from secret_manager import (
    SecretManager,
    decrypt_api_key,
    encrypt_api_key,
    mask_api_key,
)


class SecretManagerCryptoTest(unittest.TestCase):
    def setUp(self):
        self.master_key = b"0" * 32

    def test_round_trip_without_machine_binding(self):
        payload = encrypt_api_key("sk-test-123456", self.master_key)
        self.assertNotIn("sk-test", payload)
        self.assertEqual(decrypt_api_key(payload, self.master_key), "sk-test-123456")

    def test_nonce_changes_each_time(self):
        first = encrypt_api_key("sk-test-123456", self.master_key)
        second = encrypt_api_key("sk-test-123456", self.master_key)
        self.assertNotEqual(first, second)

    def test_mask_keeps_only_suffix(self):
        self.assertEqual(mask_api_key("sk-1234567890abcd"), "sk-****abcd")

    def test_tampered_payload_raises(self):
        payload = encrypt_api_key("sk-test-123456", self.master_key)
        tampered = payload[:-2] + ("AA" if payload[-2:] != "AA" else "BB")
        with self.assertRaises(Exception):
            decrypt_api_key(tampered, self.master_key)


class SecretManagerSourceTest(unittest.TestCase):
    def setUp(self):
        self.master_key = b"1" * 32

    def _write_builtin(self, directory):
        path = os.path.join(directory, "app_secret.generated.json")
        payload = encrypt_api_key("sk-built-in", self.master_key)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"deepseek": {"api_key_enc": payload}}, f)
        return path

    def test_user_key_wins(self):
        with tempfile.TemporaryDirectory() as directory:
            builtin = self._write_builtin(directory)
            user_payload = encrypt_api_key("sk-user", self.master_key)
            manager = SecretManager(
                {"deepseek": {"api_key_enc": user_payload}},
                builtin,
                self.master_key,
            )
            result = manager.resolve()
        self.assertEqual(result.value, "sk-user")
        self.assertEqual(result.source, "user")

    def test_user_failure_falls_back_to_builtin(self):
        with tempfile.TemporaryDirectory() as directory:
            builtin = self._write_builtin(directory)
            manager = SecretManager(
                {"deepseek": {"api_key_enc": "bad"}},
                builtin,
                self.master_key,
            )
            result = manager.resolve()
        self.assertEqual(result.value, "sk-built-in")
        self.assertEqual(result.source, "builtin")

    def test_key_version_is_used_for_user_and_builtin(self):
        with tempfile.TemporaryDirectory() as directory:
            builtin = os.path.join(directory, "app_secret.generated.json")
            builtin_payload = encrypt_api_key("sk-built-in-v2", self.master_key, "v2")
            with open(builtin, "w", encoding="utf-8") as f:
                json.dump({"deepseek": {"api_key_enc": builtin_payload, "key_version": "v2"}}, f)
            manager = SecretManager({}, builtin, self.master_key)
            self.assertEqual(manager.resolve().value, "sk-built-in-v2")
            user_payload = encrypt_api_key("sk-user-v2", self.master_key, "v2")
            manager = SecretManager(
                {"deepseek": {"api_key_enc": user_payload, "key_version": "v2"}},
                builtin,
                self.master_key,
            )
            self.assertEqual(manager.resolve().value, "sk-user-v2")

    def test_missing_all_returns_none(self):
        manager = SecretManager({}, "missing.json", self.master_key)
        result = manager.resolve()
        self.assertEqual(result.value, "")
        self.assertEqual(result.source, "none")

    def test_missing_master_key_returns_none(self):
        manager = SecretManager({}, "missing.json", None)
        result = manager.resolve()
        self.assertEqual(result.source, "none")
        self.assertIn("主密钥", result.error)
