import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.screening.pool import merge_pool, normalize_codes, read_list_file


class TestPool(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_normalize_dedup_preserves_order(self):
        codes = ["AAA", "BBB", "AAA", "  CCC  ", "BBB"]
        self.assertEqual(normalize_codes(codes), ["AAA", "BBB", "CCC"])

    def test_read_list_file_skips_comments_and_blank(self):
        list_file = self.tmp / "pool.txt"
        list_file.write_text(
            "# 注释行\nAAA\n\nBBB\n   \nCCC\n",
            encoding="utf-8",
        )
        self.assertEqual(read_list_file(str(list_file)), ["AAA", "BBB", "CCC"])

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
