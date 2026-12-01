"""日志诊断辅助函数测试。"""
import unittest

from logger import text_fingerprint


class LoggerFingerprintTest(unittest.TestCase):
    def test_text_fingerprint_is_stable_and_does_not_expose_content(self):
        text = "张三 13800138000 北京市朝阳区"
        first = text_fingerprint(text)
        second = text_fingerprint(text)

        self.assertEqual(first, second)
        self.assertEqual(len(first), 16)
        self.assertNotIn("张三", first)
        self.assertNotIn("13800138000", first)

    def test_text_fingerprint_changes_with_content(self):
        self.assertNotEqual(
            text_fingerprint("张三 13800138000"),
            text_fingerprint("李四 13900139000"),
        )
