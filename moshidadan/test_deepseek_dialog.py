"""DeepSeek 配置弹窗逻辑测试。"""
import tkinter as tk
import unittest
from unittest import mock

from deepseek_dialog import DeepSeekConfigDialog


class DeepSeekDialogLogicTest(unittest.TestCase):
    def test_apply_user_key_encrypts_and_sets_cipher(self):
        config = {"deepseek": {"enabled": True, "api_key_enc": ""}}
        saved = {}
        dialog = DeepSeekConfigDialog.__new__(DeepSeekConfigDialog)
        dialog._config = config
        dialog._master_key = b"4" * 32
        dialog._on_save = lambda value: saved.update(value)
        dialog._read_form = mock.Mock(
            return_value={
                "enabled": True,
                "model": "deepseek-flash",
                "thinking_enabled": True,
                "timeout_seconds": 25,
                "user_api_key": "sk-user-key",
            }
        )
        dialog.destroy = mock.Mock()
        with mock.patch("deepseek_dialog.encrypt_api_key", return_value="encrypted-value"):
            dialog._on_confirm()
        self.assertEqual(saved["deepseek"]["api_key_cipher"], "aes-256-gcm-v1")
        self.assertFalse(saved["deepseek"]["thinking_enabled"])
        self.assertEqual(saved["deepseek"]["api_key_enc"], "encrypted-value")
        dialog.destroy.assert_called_once()

    def test_clear_user_key_resets_only_ciphertext(self):
        dialog = DeepSeekConfigDialog.__new__(DeepSeekConfigDialog)
        dialog._config = {
            "deepseek": {
                "api_key_enc": "old",
                "model": "deepseek-flash",
            }
        }
        dialog._key_var = mock.Mock()
        with mock.patch("deepseek_dialog.messagebox.showinfo"):
            dialog._clear_user_key()
        self.assertEqual(dialog._config["deepseek"]["api_key_enc"], "")
        self.assertEqual(dialog._config["deepseek"]["model"], "deepseek-flash")


    def test_check_text_uses_square_and_checkmark(self):
        """DeepSeek 复选框应显示方框或对钩，不能显示叉号。"""
        self.assertEqual(
            DeepSeekConfigDialog._check_text("启用 DeepSeek 优先识别", False),
            "□ 启用 DeepSeek 优先识别",
        )
        self.assertEqual(
            DeepSeekConfigDialog._check_text("显示 API Key", True),
            "√ 显示 API Key",
        )
        self.assertNotIn(
            "×",
            DeepSeekConfigDialog._check_text("显示 API Key", True),
        )

    def test_dialog_check_text_updates_with_variables(self):
        """启用和显示 Key 的文字应随 BooleanVar 自动同步。"""
        root = tk.Tk()
        root.withdraw()
        try:
            dialog = DeepSeekConfigDialog(
                root,
                {"deepseek": {"enabled": True}},
                b"a" * 32,
                on_save=None,
            )
            self.assertEqual(
                dialog._enabled_check_text.get(),
                "√ 启用 DeepSeek 优先识别",
            )
            self.assertEqual(
                dialog._show_key_check_text.get(),
                "□ 显示 API Key",
            )

            dialog._enabled_var.set(False)
            dialog._show_key_var.set(True)

            self.assertEqual(
                dialog._enabled_check_text.get(),
                "□ 启用 DeepSeek 优先识别",
            )
            self.assertEqual(
                dialog._show_key_check_text.get(),
                "√ 显示 API Key",
            )
            dialog.destroy()
        finally:
            root.destroy()

    def test_dialog_removes_thinking_control_and_defaults_to_flash(self):
        root = tk.Tk()
        root.withdraw()
        try:
            dialog = DeepSeekConfigDialog(
                root,
                {"deepseek": {"thinking_enabled": True}},
                b"a" * 32,
                on_save=None,
            )
            self.assertEqual(dialog._model_var.get(), "deepseek-flash")
            self.assertFalse(hasattr(dialog, "_thinking_var"))
            self.assertNotIn("thinking_enabled", dialog._read_form())
            dialog.destroy()
        finally:
            root.destroy()
