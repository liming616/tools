"""严格原文一致性校验测试。"""
import unittest

from source_consistency import (
    is_grounded_value,
    normalize_consistency_text,
    normalize_phone_digits,
    validate_extracted_fields,
)


class SourceConsistencyTest(unittest.TestCase):
    def test_address_normalization_ignores_width_space_and_punctuation(self):
        source = "北京市朝阳区xx路１号，备注：周末配送"
        value = "北京市朝阳区xx路1号备注周末配送"
        self.assertEqual(
            normalize_consistency_text(source), normalize_consistency_text(value)
        )
        self.assertTrue(is_grounded_value("full_address", value, source))

    def test_phone_ignores_spaces_and_hyphens(self):
        self.assertEqual(normalize_phone_digits("138-0013 8000"), "13800138000")
        self.assertTrue(is_grounded_value("phone", "13800138000", "电话 138-0013-8000"))

    def test_address_number_change_fails(self):
        self.assertFalse(is_grounded_value("full_address", "xx路2号", "xx路1号"))

    def test_receiver_value_must_not_use_sender_source(self):
        receiver_source = "上海市浦东新区博云路2号"
        self.assertFalse(is_grounded_value("name", "寄件人张三", receiver_source))

    def test_validate_extracted_fields_reports_ungrounded_values(self):
        errors = validate_extracted_fields(
            {"name": "张三", "full_address": "上海市浦东新区xx路2号"},
            "张三 上海市浦东新区xx路1号",
        )
        self.assertEqual(errors, ["full_address 与原文不一致"])
