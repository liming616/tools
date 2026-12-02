"""app_config.json v2.0.1 结构完整性测试。"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config_manager import load_app_config, get_flow_strategies
from flow_product import resolve_product


class AppConfigV201Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_config.json")
        with open(path, "r", encoding="utf-8") as f:
            cls.cfg = json.load(f)

    def test_meta(self):
        self.assertEqual(self.cfg["app_name"], "产地快打")
        self.assertEqual(self.cfg["version"], "v3.2.3")
        self.assertEqual(self.cfg["sender_defaults"]["temperature_layer"], "冷藏(0-4℃)")

    def test_templates_options(self):
        opts = self.cfg["templates"]["options"]
        keys = [o["key"] for o in opts]
        self.assertEqual(keys, ["JD_MONTHLY", "JD_OFFICIAL", "SF"])
        self.assertFalse(next(o for o in opts if o["key"] == "SF")["enabled"])

    def test_only_monthly_template_is_selectable(self):
        """模板下拉保留全部选项，但只允许月结模板被选择。"""
        enabled_keys = [
            item["key"]
            for item in self.cfg["templates"]["options"]
            if item.get("enabled", True)
        ]
        self.assertEqual(enabled_keys, ["JD_MONTHLY"])

    def test_list_headers(self):
        month = self.cfg["template_configs"]["JD_MONTHLY"]["list_headers"]
        self.assertEqual(len(month), 16)
        self.assertEqual(month[0], "序号")
        official = self.cfg["template_configs"]["JD_OFFICIAL"]["list_headers"]
        self.assertEqual(len(official), 9)
        self.assertEqual(official[0], "序号")

    def test_official_required_category(self):
        cats = self.cfg["template_configs"]["JD_OFFICIAL"]["export_categories"]
        required = [c for c in cats if c.get("required")]
        self.assertTrue(required)
        self.assertEqual(required[0]["color"], "FFF2CC")

    def test_flow_product(self):
        for key in ("JD_MONTHLY", "JD_OFFICIAL"):
            self.assertIn(key, self.cfg["flow_product_config"])
            strategies = self.cfg["flow_product_config"][key]["strategies"]
            self.assertTrue(strategies)
            for s in strategies:
                self.assertIn("rules", s)
                self.assertIn("fallback_product", s)

    def test_load_app_config_keeps_flow_product(self):
        """回归：load_app_config 不应再按白名单丢弃 flow_product_config/sender_defaults。"""
        app = load_app_config()
        self.assertIn("flow_product_config", app)
        self.assertIn("sender_defaults", app)
        self.assertEqual(app["flow_product_config"], self.cfg["flow_product_config"])
        self.assertNotEqual(get_flow_strategies(app, "JD_MONTHLY"), [])

    def test_surname_list_present(self):
        """app_config 应保留 surname_list 字段。"""
        self.assertIn("surname_list", self.cfg)

    def test_official_headers_and_export_use_weight_product(self):
        """京东散单应使用时效产品和重量字段，并删除原产品类型与件数。"""
        official = self.cfg["template_configs"]["JD_OFFICIAL"]
        headers = official["list_headers"]
        self.assertIn("时效产品", headers)
        self.assertIn("重量（kg）", headers)
        self.assertNotIn("产品类型", headers)
        self.assertNotIn("件数", headers)

        categories = official["export_categories"]
        fields = [
            field
            for category in categories
            for field in category.get("fields", [])
        ]
        self.assertIn("时效产品", fields)
        self.assertIn("重量(kg)", fields)
        self.assertNotIn("产品类型", fields)
        self.assertNotIn("件数", fields)
        self.assertEqual(
            official["dropdown_options"]["时效产品"],
            ["生鲜标快", "生鲜特快", "电商标快", "京东标快", "京东特快"],
        )



    def test_fixed_all_flow_product_options(self):
        """两个模板应提供全部固定全流向产品。"""
        expected = {
            "JD_MONTHLY": (
                ("p0", "全流向-生鲜特快", "生鲜特快"),
                ("p4", "全流向-生鲜标快", "生鲜标快"),
                ("p5", "全流向-电商标快", "电商标快"),
                ("p6", "全流向-京东标快", "京东标快"),
                ("p7", "全流向-京东特快", "京东特快"),
            ),
            "JD_OFFICIAL": (
                ("q0", "全流向-生鲜特快", "生鲜特快"),
                ("q4", "全流向-生鲜标快", "生鲜标快"),
                ("q5", "全流向-电商标快", "电商标快"),
                ("q6", "全流向-京东标快", "京东标快"),
                ("q7", "全流向-京东特快", "京东特快"),
            ),
        }
        for template_key, options in expected.items():
            strategies = get_flow_strategies(self.cfg, template_key)
            for strategy_id, name, product in options:
                strategy = next(
                    (item for item in strategies if item.get("id") == strategy_id),
                    None,
                )
                self.assertIsNotNone(strategy)
                self.assertEqual(strategy["name"], name)
                self.assertEqual(strategy["rules"], [])
                for province, city in (("北京", "北京"), ("广东", "广州"), ("", "")):
                    self.assertEqual(
                        resolve_product(strategy, province, city),
                        product,
                    )
if __name__ == "__main__":
    unittest.main()
