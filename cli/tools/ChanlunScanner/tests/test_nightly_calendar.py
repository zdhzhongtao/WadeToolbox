"""夜间任务交易日闸门：节假日/周末跳过、日历失败策略与手动强制补跑。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _path  # noqa: F401

from chanlunascan.cli import build_parser
from chanlunascan.config import load_config
from chanlunascan.nightly.job import (
    _evaluate_trading_calendar,
    run_nightly,
)
from chanlunascan.nightly.runstate import STATUS_SKIPPED

from test_nightly import (
    FakeMinuteStore,
    _fake_analyzer,
    _fake_run_scan,
    _full_day_5m,
)


class TestNightlyCalendarGate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = load_config(None)
        self.cfg["report"]["out_dir"] = str(self.tmp / "reports")
        self.cfg["tracking"]["ledger_file"] = str(self.tmp / "ledger.json")
        self.cfg["pool"] = {"codes": ["600000.SH"], "external_list_file": None}
        self.cfg["notify"]["webhook_url"] = None
        self.cfg["nightly"]["run_state_file"] = str(self.tmp / "state.json")
        self.cfg["nightly"]["minute_db"] = str(self.tmp / "no.sqlite")
        self.cfg["nightly"]["fetch_command"] = ""
        self.cfg["nightly"]["skip_non_trading_days"] = True
        self.cfg["holidays"] = {
            "enabled": True,
            "dates": ["2027-01-01"],
            "workdays": [],
            "calendar_file": None,
            "on_error": "fail_closed",
            "weekend_closed": True,
        }

    def _run(self, run_date: str, **kwargs):
        return run_nightly(
            self.cfg,
            run_date=run_date,
            minute_store=None,
            analyzer=_fake_analyzer,
            **kwargs,
        )

    def test_saturday_skipped_without_scan_or_daily_report(self):
        with mock.patch("chanlunascan.cli.run_scan") as scan:
            summary = self._run("2027-01-02")

        self.assertEqual(summary["status"], STATUS_SKIPPED)
        self.assertEqual(summary["skip_reason"], "weekend_closed")
        self.assertEqual(summary["counts"]["skipped"], 1)
        scan.assert_not_called()

        date_dir = self.tmp / "reports" / "nightly" / "2027-01-02"
        skip_path = Path(summary["files"]["skip_json"])
        self.assertTrue(skip_path.exists())
        self.assertEqual(skip_path.name, "nightly_2027-01-02.skipped.json")
        self.assertFalse((date_dir / "nightly_2027-01-02.json").exists())
        self.assertFalse((date_dir / "nightly_2027-01-02.html").exists())

        index = json.loads((self.tmp / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["runs"][0]["status"], STATUS_SKIPPED)
        self.assertEqual(index["runs"][0]["skip_reason"], "weekend_closed")

    def test_configured_holiday_friday_skipped(self):
        with mock.patch("chanlunascan.cli.run_scan") as scan:
            summary = self._run("2027-01-01")

        self.assertEqual(summary["status"], STATUS_SKIPPED)
        self.assertEqual(summary["skip_reason"], "exchange_holiday_closed")
        scan.assert_not_called()

    def test_explicit_makeup_workday_opens(self):
        self.cfg["holidays"]["workdays"] = ["2027-01-02"]
        info, _ = _evaluate_trading_calendar(self.cfg, "2027-01-02")
        self.assertTrue(info["decision"]["is_trading_day"])
        self.assertEqual(info["decision"]["reason"], "explicit_trading_workday")

    def test_gate_can_be_disabled_by_config(self):
        self.cfg["nightly"]["skip_non_trading_days"] = False
        info, _ = _evaluate_trading_calendar(self.cfg, "2027-01-02")
        self.assertFalse(info["enabled"])
        self.assertTrue(info["decision"]["is_trading_day"])
        self.assertEqual(info["decision"]["reason"], "calendar_gate_disabled")

    def test_calendar_file_failure_fails_closed(self):
        self.cfg["holidays"]["calendar_file"] = str(self.tmp / "missing.json")
        with mock.patch("chanlunascan.cli.run_scan") as scan:
            summary = self._run("2027-01-04")

        self.assertEqual(summary["status"], STATUS_SKIPPED)
        self.assertEqual(summary["skip_reason"], "calendar_unavailable")
        scan.assert_not_called()

    def test_calendar_failure_warn_run_falls_back_to_weekend(self):
        self.cfg["holidays"]["calendar_file"] = str(self.tmp / "missing.json")
        self.cfg["holidays"]["on_error"] = "warn_run"
        info, calendar = _evaluate_trading_calendar(self.cfg, "2027-01-04")
        self.assertTrue(info["decision"]["is_trading_day"])
        self.assertEqual(info["decision"]["reason"], "weekday")
        self.assertIsNotNone(calendar.load_error)
        self.assertIn("missing.json", calendar.load_error)

    def test_force_bypasses_holiday_gate_and_runs_scan(self):
        minute_store = FakeMinuteStore(_full_day_5m("2027-01-01"))
        with mock.patch(
            "chanlunascan.cli.run_scan",
            side_effect=_fake_run_scan(buy_count=1),
        ) as scan:
            summary = run_nightly(
                self.cfg,
                minute_store=minute_store,
                analyzer=_fake_analyzer,
                run_date="2027-01-01",
                ignore_trading_calendar=True,
            )

        scan.assert_called_once()
        self.assertIn(summary["status"], {"success", "partial"})
        self.assertEqual(summary["counts"]["daily_buy"], 1)
        self.assertTrue(Path(summary["files"]["json"]).exists())

    def test_cli_force_alias(self):
        args = build_parser().parse_args([
            "nightly", "--date", "2027-01-01", "--ignore-trading-calendar",
        ])
        self.assertTrue(args.ignore_trading_calendar)

        args = build_parser().parse_args([
            "nightly", "--date", "2027-01-01", "--force",
        ])
        self.assertTrue(args.ignore_trading_calendar)


if __name__ == "__main__":
    unittest.main()
