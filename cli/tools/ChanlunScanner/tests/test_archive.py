import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.report.archive import archive_report, list_reports, load_report


def _make_output(date: str, buy: int = 1, sell: int = 1, watch: int = 2, errors: int = 0) -> dict:
    report = {
        "report_date": date,
        "window": {
            "period": "10",
            "begin_date": "2025-01-06",
            "end_date": date,
            "history_days": 320,
        },
        "buy_candidates": {"buy1": [{}] * buy, "buy2": []},
        "sell_candidates": {"sell1": [{}] * sell, "sell2": []},
        "watchlist": [{}] * watch,
        "errors": [{}] * errors,
    }
    return {"report": report, "markdown": "# 报告 Markdown", "html": "<p>report</p>"}


class TestArchive(unittest.TestCase):
    def setUp(self):
        self.out_dir = Path(tempfile.mkdtemp())

    def test_archive_list_and_load_roundtrip(self):
        archive_report(_make_output("2025-01-06"), self.out_dir)
        archive_report(_make_output("2025-01-07", buy=2), self.out_dir)

        reports = list_reports(self.out_dir)
        self.assertEqual([item["date"] for item in reports], ["2025-01-07", "2025-01-06"])

        latest = reports[0]
        self.assertTrue(latest["has_json"])
        self.assertTrue(latest["has_md"])
        self.assertTrue(latest["has_html"])
        self.assertEqual(latest["counts"]["buy"], 2)
        self.assertEqual(latest["counts"]["sell"], 1)
        self.assertEqual(latest["counts"]["watchlist"], 2)
        self.assertEqual(latest["counts"]["errors"], 0)

        loaded = load_report(self.out_dir, "2025-01-06")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["window"]["end_date"], "2025-01-06")
        self.assertIsNone(load_report(self.out_dir, "1999-01-01"))

    def test_missing_markdown_and_html_tolerated(self):
        archive_dir = archive_report(_make_output("2025-01-06"), self.out_dir)
        (archive_dir / "report.md").unlink()
        (archive_dir / "report.html").unlink()

        reports = list_reports(self.out_dir)
        self.assertEqual(len(reports), 1)
        self.assertTrue(reports[0]["has_json"])
        self.assertFalse(reports[0]["has_md"])
        self.assertFalse(reports[0]["has_html"])

    def test_empty_history_returns_empty_list(self):
        self.assertEqual(list_reports(self.out_dir), [])


if __name__ == "__main__":
    unittest.main()
