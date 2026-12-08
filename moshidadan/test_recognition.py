"""文本识别壳层单元测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from recognition import (
    extract_item_count,
    find_packaging_specs,
    normalize_multiline_text,
    normalize_text,
    recognize_line,
    recognize_batch,
)


class RecognitionTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(
            normalize_text("张三\n13800138000\n北京市朝阳区xx路"),
            "张三 13800138000 北京市朝阳区xx路",
        )

    def test_recognize_line_fields(self):
        fields = recognize_line("收货人：李四 电话：13900139000 地址：上海市浦东新区博云路2号")
        self.assertEqual(fields["name"], "李四")
        self.assertEqual(fields["phone"], "13900139000")
        self.assertIn("上海市", fields["full_address"])
        self.assertEqual(fields["province"], "上海")

    def test_recognize_line_unknown_to_notes(self):
        fields = recognize_line("这是一条无法识别的备注内容")
        self.assertTrue(fields["notes"])

    def test_recognize_batch_multiline(self):
        rows = recognize_batch("张三 13800138000 北京市朝阳区xx路\n李四 13900139000 上海市浦东新区博云路2号")
        self.assertEqual(len(rows), 2)

    def test_notes_clean_without_address_junk(self):
        fields = recognize_line("张三 13800138000 北京市朝阳区xx路1号 苹果x2 周末配送")
        self.assertNotIn("13800138000", fields["notes"])
        self.assertNotIn("朝阳区xx路", fields["notes"])
        self.assertIn("周末配送", fields["notes"])

    def test_notes_prefer_explicit_tag(self):
        fields = recognize_line("地址：北京市朝阳区xx路1号\n备注：冷冻保存")
        self.assertIn("冷冻保存", fields["notes"])

    def test_product_text_moves_to_notes_when_receiver_exists(self):
        """识别到收件人时，商品仍应进入备注而不是物品类型。"""
        fields = recognize_line(
            "张三 13800138000 北京市朝阳区xx路1号 苹果x2 周末配送"
        )

        self.assertEqual(fields["name"], "张三")
        self.assertEqual(fields["phone"], "13800138000")
        self.assertEqual(fields["items"], [])
        self.assertEqual(fields["items_text"], "")
        self.assertIn("苹果x2", fields["notes"])
        self.assertIn("周末配送", fields["notes"])

    def test_explicit_total_item_count_wins_over_item_sum(self):
        self.assertEqual(
            extract_item_count("共2件 苹果x2 香蕉x3"),
            "2",
        )

    def test_item_count_sums_explicit_item_quantities(self):
        self.assertEqual(
            extract_item_count("苹果x2 香蕉x3"),
            "5",
        )

    def test_item_count_supports_chinese_quantities(self):
        self.assertEqual(
            extract_item_count("大桃两箱 梨三箱"),
            "5",
        )

    def test_item_count_does_not_count_unquantified_items(self):
        self.assertEqual(extract_item_count("苹果 香蕉"), "")

    def test_recognize_line_keeps_full_product_text_in_notes(self):
        fields = recognize_line(
            "张三 13800138000 北京市朝阳区xx路1号 5箱芒果4-6个装"
        )
        self.assertEqual(fields["item_count"], "5")
        self.assertEqual(fields["notes"], "5箱芒果4-6个装")

    def test_recognize_line_returns_item_count(self):
        fields = recognize_line(
            "张三 13800138000 北京市朝阳区xx路1号 苹果x2 香蕉x3"
        )
        self.assertEqual(fields["item_count"], "5")

    def test_packaging_range_is_not_counted_as_item_quantity(self):
        self.assertEqual(extract_item_count("5箱芒果4-6个装"), "5")

    def test_quantity_range_after_each_measure_is_not_counted(self):
        self.assertEqual(extract_item_count("5箱芒果 每箱4-6个"), "5")

    def test_quantity_range_with_slash_unit_is_not_counted(self):
        self.assertEqual(extract_item_count("4至6个/箱 5箱芒果"), "5")

    def test_single_packaging_spec_is_not_a_total_count(self):
        self.assertEqual(extract_item_count("6个装苹果"), "")

    def test_find_packaging_specs_returns_full_spec_text(self):
        specs = find_packaging_specs("5箱芒果4-6个装")
        self.assertEqual([value for _, _, value in specs], ["4-6个装"])

    def test_product_and_explicit_note_are_not_duplicated(self):
        """商品标签同时吞入备注时，最终备注只能保留一次。"""
        fields = recognize_line(
            "收货人：李四 电话：13900139000 地址：上海市浦东新区博云路2号 "
            "商品：文件x2 备注：周末配送"
        )

        self.assertEqual(fields["notes"].count("周末配送"), 1)
        self.assertIn("文件x2", fields["notes"])

    def test_city_only_address_and_phone_name_are_separated_from_notes(self):
        """回归：城市开头地址、粘连姓名和商品必须归入正确字段。"""
        fields = recognize_line(
            "2箱中果，沈阳市皇姑区昆山西路148-4号，15640300099无忧小草"
        )

        self.assertEqual(fields["name"], "无忧小草")
        self.assertEqual(fields["phone"], "15640300099")
        self.assertEqual(
            fields["full_address"],
            "沈阳市皇姑区昆山西路148-4号",
        )
        self.assertEqual(fields["notes"], "2箱中果")
        self.assertEqual(fields["item_count"], "2")


if __name__ == "__main__":
    unittest.main()


    def test_normalize_multiline_text_preserves_recipient_lines(self):
        text = " 张三 13800138000 北京市朝阳区xx路1号 \n\n 李四 13900139000 上海市浦东新区yy路2号 "
        self.assertEqual(
            normalize_multiline_text(text),
            "张三 13800138000 北京市朝阳区xx路1号\n李四 13900139000 上海市浦东新区yy路2号",
        )
