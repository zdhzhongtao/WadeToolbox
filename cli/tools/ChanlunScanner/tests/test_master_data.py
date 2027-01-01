"""权威主数据快照校验与滞后代码匹配。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.master_data import (
    classify_lagging_codes,
    load_master_events,
)
from chanlunascan.data.coverage import _attach_master_events


class MasterDataTest(unittest.TestCase):
    def test_load_csv_and_classify_suspension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.csv"
            path.write_text(
                "wind_code,effective_date,end_date,event_type,status,source\n"
                "600000.SH,2026-12-29,2026-12-31,suspension,suspended,Wind\n"
                "000001.SZ,2026-12-30,,delisting,delisted,Wind\n",
                encoding="utf-8",
            )
            master = load_master_events(path)
            self.assertEqual(master["valid_events"], 2)
            self.assertEqual(master["error_count"], 0)

            classified = classify_lagging_codes(
                ["600000.SH", "000001.SZ", "600001.SH"],
                master,
                as_of="2026-12-31",
            )
            self.assertEqual(
                classified["600000.SH"]["classification"], "confirmed_suspension"
            )
            self.assertEqual(
                classified["000001.SZ"]["classification"], "confirmed_delisting"
            )
            self.assertEqual(classified["600001.SH"]["classification"], "unconfirmed")

    def test_invalid_rows_are_collected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.json"
            path.write_text(json.dumps([
                {"wind_code": "600000.SH", "effective_date": "2026-13-01",
                 "event_type": "suspension"},
                {"wind_code": "", "effective_date": "2026-12-31",
                 "event_type": "delisting"},
            ]), encoding="utf-8")
            master = load_master_events(path)
            self.assertEqual(master["valid_events"], 0)
            self.assertEqual(master["error_count"], 2)

    def test_coverage_helper_annotates_lagging_sample(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.csv"
            path.write_text(
                "wind_code,effective_date,event_type\n"
                "600000.SH,2026-12-30,suspension\n",
                encoding="utf-8",
            )
            daily = {"lagging_codes": [
                {"wind_code": "600000.SH"}, {"wind_code": "600001.SH"}
            ]}
            attached = _attach_master_events(daily, path, "2026-12-31")
            self.assertEqual(attached["status"], "ok")
            self.assertEqual(
                daily["master_event_classification"]["600000.SH"]["classification"],
                "confirmed_suspension",
            )
            self.assertEqual(
                daily["master_event_classification"]["600001.SH"]["classification"],
                "unconfirmed",
            )


if __name__ == "__main__":
    unittest.main()
