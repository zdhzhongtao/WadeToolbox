"""``data-quality`` CLI：机器可读输出、退出码、不补造数据。"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.cli import main

from test_coverage import _daily, _db, _wind_state


class TestDataQualityCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _run(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["data-quality", *args])
        return code, buf.getvalue()

    def test_missing_db_exit_4_unavailable(self):
        code, out = self._run("--db", str(self.tmp / "nope.sqlite"),
                              "--date", "2026-12-30")
        self.assertEqual(code, 4)
        report = json.loads(out)
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["daily"]["status"], "unavailable")
        self.assertIn("daily_db_missing", [r["code"] for r in report["reasons"]])

    def test_empty_db_exit_4(self):
        db = _db(self.tmp)
        code, out = self._run("--db", str(db), "--date", "2026-12-30")
        self.assertEqual(code, 4)
        report = json.loads(out)
        self.assertEqual(report["summary"]["daily_rows"], 0)

    def test_partial_db_exit_3_with_wind_and_minute_status(self):
        db = _db(
            self.tmp,
            daily_rows=[_daily("600000.SH", "2026-12-30")],
            master_codes=["600000.SH"],
        )
        wind = _wind_state(self.tmp, {
            "600000.SH": "ok",
            "600001.SH": "pending",
            "600002.SH": "pending",
            "600003.SH": "failed",
        })
        code, out = self._run(
            "--db", str(db), "--date", "2026-12-30",
            "--wind-state", str(wind),
        )
        self.assertEqual(code, 3)
        report = json.loads(out)
        self.assertEqual(report["daily"]["status"], "ok")
        self.assertEqual(report["wind_quota"]["pending"], 2)
        self.assertEqual(report["wind_quota"]["failed"], 1)
        # 空分钟显式 unavailable + minute_empty，不声称分钟信号可用
        self.assertEqual(report["minute"]["status"], "unavailable")
        self.assertIn("minute_empty", [r["code"] for r in report["reasons"]])

    def test_summary_mode_human_text(self):
        db = _db(self.tmp)
        code, out = self._run("--db", str(db), "--summary")
        self.assertEqual(code, 4)
        self.assertIn("status=unavailable", out)


if __name__ == "__main__":
    unittest.main()
