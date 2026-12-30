import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.portfolio.book import PortfolioBook


class TestPortfolioBook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.file = self.tmp / "portfolio.json"

    def test_add_holding_and_watch(self):
        book = PortfolioBook(self.file)
        book.add_holding("A.SZ", "Alpha", 1000, 12.5, "2025-01-06")
        book.add_watch("B.SZ", "Beta")
        self.assertEqual(book.holding_codes(), ["A.SZ"])
        self.assertEqual(book.watch_codes(), ["B.SZ"])
        self.assertEqual(book.closed_codes(), [])

    def test_close_marks_record_closed(self):
        book = PortfolioBook(self.file)
        book.add_holding("A.SZ", "Alpha", 1000, 12.5, "2025-01-06")
        self.assertTrue(book.close("A.SZ", "2025-02-10", 13.0))
        self.assertEqual(book.closed_codes(), ["A.SZ"])
        self.assertEqual(book.holding_codes(), [])
        record = book.list_records("closed")[0]
        self.assertEqual(record.closed_dt, "2025-02-10")

    def test_save_load_roundtrip_consistent(self):
        book = PortfolioBook(self.file)
        book.add_holding("A.SZ", "Alpha", 1000, 12.5, "2025-01-06")
        book.add_watch("B.SZ", "Beta")
        book.close("A.SZ", "2025-02-10", 13.0)

        reloaded = PortfolioBook(self.file)
        self.assertEqual(
            [record.code for record in reloaded.records],
            [record.code for record in book.records],
        )
        self.assertEqual(reloaded.closed_codes(), ["A.SZ"])
        self.assertEqual(reloaded.watch_codes(), ["B.SZ"])
        self.assertEqual(reloaded.holding_codes(), [])

    def test_corrupted_file_falls_back_to_empty(self):
        self.file.write_text("{broken", encoding="utf-8")
        book = PortfolioBook(self.file)
        self.assertEqual(book.list_records(), [])

    def test_missing_file_starts_empty(self):
        book = PortfolioBook(self.tmp / "nope.json")
        self.assertEqual(book.list_records(), [])
        self.assertEqual(book.holding_codes(), [])


if __name__ == "__main__":
    unittest.main()
