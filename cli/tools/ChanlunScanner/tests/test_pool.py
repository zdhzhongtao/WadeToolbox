import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.screening.pool import (
    is_stock_code,
    merge_pool,
    normalize_codes,
    read_list_file,
    split_code_name,
)


class TestPool(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_normalize_dedup_preserves_order(self):
        codes = ["AAA", "BBB", "AAA", "  CCC  ", "BBB"]
        self.assertEqual(normalize_codes(codes), ["AAA", "BBB", "CCC"])

    def test_split_code_name_strips_label(self):
        self.assertEqual(split_code_name("000001.SZ 平安银行"), "000001.SZ")
        self.assertEqual(split_code_name("600519.SH\t贵州茅台"), "600519.SH")
        self.assertEqual(split_code_name("600000.SH"), "600000.SH")
        self.assertEqual(split_code_name(""), "")

    def test_is_stock_code_shape(self):
        self.assertTrue(is_stock_code("000001.SZ"))
        self.assertTrue(is_stock_code("600519.SH"))
        self.assertFalse(is_stock_code("DEMO01"))
        self.assertFalse(is_stock_code(""))

    def test_read_list_file_skips_comments_and_blank(self):
        list_file = self.tmp / "pool.txt"
        list_file.write_text(
            "# 注释行\nAAA\n\nBBB\n   \nCCC\n",
            encoding="utf-8",
        )
        self.assertEqual(read_list_file(str(list_file)), ["AAA", "BBB", "CCC"])

    def test_read_list_file_strips_names(self):
        list_file = self.tmp / "pool.txt"
        list_file.write_text(
            "000001.SZ 平安银行\n600519.SH 贵州茅台\n# 注释\n",
            encoding="utf-8",
        )
        self.assertEqual(read_list_file(str(list_file)), ["000001.SZ", "600519.SH"])

    def test_read_missing_file_returns_empty(self):
        self.assertEqual(read_list_file(str(self.tmp / "missing.txt")), [])

    def test_merge_pool_config_and_file(self):
        list_file = self.tmp / "pool.txt"
        list_file.write_text("DDD\nAAA\n", encoding="utf-8")
        config = {
            "pool": {
                "codes": ["AAA", "BBB"],
                "external_list_file": str(list_file),
            }
        }
        self.assertEqual(merge_pool(config), ["AAA", "BBB", "DDD"])

    def test_empty_pool(self):
        self.assertEqual(merge_pool({"pool": {"codes": [], "external_list_file": None}}), [])


if __name__ == "__main__":
    unittest.main()
