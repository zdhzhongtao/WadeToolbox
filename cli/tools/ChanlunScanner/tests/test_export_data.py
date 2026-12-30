import _path  # noqa: F401

import unittest

from chanlunascan.web.export_data import CSV_COLUMNS, build_export, records_to_csv


class TestExportData(unittest.TestCase):
    def test_csv_header_and_row_count(self):
        records = [
            {
                "date": "2025-01-06",
                "dt": "2025-01-06",
                "open": 10.0,
                "high": 11.0,
                "low": 9.0,
                "close": 10.5,
                "volume": 1000,
                "amount": 10500.0,
                "turnover": 1.2,
            },
            {"date": "2025-01-07", "close": 11.0},
        ]
        csv_text = records_to_csv(records)
        lines = csv_text.splitlines()
        self.assertEqual(lines[0], ",".join(CSV_COLUMNS))
        self.assertEqual(len(lines), 3)
        self.assertIn("2025-01-07", lines[2])
        # 缺失字段留空：第二行除 date/close 外列为空
        self.assertIn(",,", lines[2])

    def test_build_export_count_and_payload(self):
        records = [{"date": "d1"}, {"date": "d2"}]
        payload = build_export(records, "A.SZ", "10")
        self.assertEqual(payload["code"], "A.SZ")
        self.assertEqual(payload["period"], "10")
        self.assertEqual(payload["count"], 2)
        self.assertEqual(len(payload["records"]), 2)

    def test_build_export_empty_records(self):
        payload = build_export([], "B.SZ", "11")
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["records"], [])


if __name__ == "__main__":
    unittest.main()
