"""config_manager v2.0.1 扩展测试：温层默认值 + 流向策略读取。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_manager import (
    DEFAULT_CONFIG,
    _migrate_config,
    get_default_temperature,
    get_flow_strategies,
    validate_flow_strategy_selection,
)


class ConfigManagerV201Test(unittest.TestCase):
    def setUp(self):
        self.app_config = {
            "sender_defaults": {"temperature_layer": "冷藏(0-4℃)"},
            "flow_product_config": {
                "JD_MONTHLY": {
                    "strategies": [{"id": "p1", "name": "s1", "rules": [], "fallback_product": "x"}]
                }
            },
        }

    def test_default_temperature(self):
        self.assertEqual(get_default_temperature(self.app_config), "冷藏(0-4℃)")

    def test_default_temperature_fallback(self):
        self.assertEqual(get_default_temperature({}), "冷藏(0-4℃)")

    def test_flow_strategies(self):
        strategies = get_flow_strategies(self.app_config, "JD_MONTHLY")
        self.assertEqual(len(strategies), 1)
        self.assertEqual(strategies[0]["id"], "p1")

    def test_flow_strategies_missing(self):
        self.assertEqual(get_flow_strategies(self.app_config, "JD_OFFICIAL"), [])


    def test_flow_strategy_selection_validation(self):
        """存在策略时，空选择和失效选择都必须校验失败。"""
        strategies = [{"id": "p0"}, {"id": "p4"}]

        self.assertEqual(validate_flow_strategy_selection(strategies, "p4"), [])
        self.assertEqual(validate_flow_strategy_selection([], ""), [])
        self.assertEqual(
            validate_flow_strategy_selection(strategies, ""),
            ["流向产品配置 为必填项"],
        )
        self.assertEqual(
            validate_flow_strategy_selection(strategies, "invalid"),
            ["流向产品配置 为必填项"],
        )
    def test_auto_recognize_and_combo_copy_default_enabled(self):
        """自动识别和连击复制默认都应开启。"""
        self.assertTrue(DEFAULT_CONFIG["auto_recognize"])
        self.assertTrue(DEFAULT_CONFIG["combo_copy"])


class ConfigMigrationV4Test(unittest.TestCase):
    """配置版本 4 的 DeepSeek 默认值与迁移行为测试。"""

    def test_migrate_v3_adds_deepseek_defaults(self):
        """v3 配置升级时应补齐 DeepSeek 默认配置。"""
        migrated = _migrate_config({"version": 3}, 3)
        self.assertEqual(migrated["deepseek"]["api_key_cipher"], "aes-256-gcm-v1")
        self.assertEqual(migrated["deepseek"]["model"], "deepseek-flash")
        self.assertFalse(migrated["deepseek"]["thinking_enabled"])
        self.assertTrue(migrated["deepseek"]["enabled"])
        self.assertEqual(migrated["deepseek"]["timeout_seconds"], 25)

    def test_migrate_v3_preserves_existing_deepseek_values(self):
        """v3 迁移应保留已有 DeepSeek 配置并补齐缺失字段。"""
        migrated = _migrate_config(
            {
                "version": 3,
                "deepseek": {
                    "model": "custom-model",
                    "timeout_seconds": 40,
                },
            },
            3,
        )
        self.assertEqual(migrated["deepseek"]["model"], "custom-model")
        self.assertEqual(migrated["deepseek"]["timeout_seconds"], 40)
        self.assertEqual(migrated["deepseek"]["api_key_cipher"], "aes-256-gcm-v1")


if __name__ == "__main__":
    unittest.main()


class DeepSeekEnabledCompatibilityTest(unittest.TestCase):
    """DeepSeek 固定启用后的旧配置兼容测试。"""

    def test_load_config_forces_deepseek_enabled(self):
        import config_manager

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "version": config_manager.CONFIG_VERSION,
                        "deepseek": {"enabled": False},
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(config_manager, "CONFIG_FILE", str(config_path)):
                config = config_manager.load_config()
            self.assertTrue(config["deepseek"]["enabled"])

    def test_save_config_forces_deepseek_enabled(self):
        import config_manager

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            with mock.patch.object(config_manager, "CONFIG_FILE", str(config_path)):
                self.assertTrue(
                    config_manager.save_config(
                        {"deepseek": {"enabled": False}}
                    )
                )
            saved = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["deepseek"]["enabled"])
