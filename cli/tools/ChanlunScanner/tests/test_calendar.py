import _path  # noqa: F401

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.config import load_config
from chanlunascan.data.calendar import (
    CalendarConfigError,
    default_holidays,
    filter_trading_days,
    is_trading_day,
    load_calendar_file,
    load_trading_calendar,
)


class TestCalendar(unittest.TestCase):
    def test_weekend_closed_by_default(self):
        # 2026-01-03 周六, 2026-01-04 周日
        self.assertFalse(is_trading_day("2026-01-03"))
        self.assertFalse(is_trading_day("2026-01-04"))

    def test_weekday_trading_without_holidays(self):
        # 2026-01-05 周一
        self.assertTrue(is_trading_day("2026-01-05"))

    def test_holiday_closed(self):
        holidays = {"2026-01-05"}
        self.assertFalse(is_trading_day("2026-01-05", holidays=holidays))

    def test_workday_overrides_weekend(self):
        workdays = {"2026-01-04"}  # 周日补班
        self.assertTrue(is_trading_day("2026-01-04", workdays=workdays))

    def test_default_holidays_empty(self):
        self.assertEqual(default_holidays(), set())

    def test_filter_keeps_order(self):
        dates = ["2026-01-03", "2026-01-05", "2026-01-06"]
        self.assertEqual(filter_trading_days(dates), ["2026-01-05", "2026-01-06"])

    def test_invalid_date_raises(self):
        with self.assertRaises(ValueError):
            is_trading_day("not-a-date")


class TestCalendarLoader(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_comma_separated_dates_and_date_objects(self):
        calendar = load_trading_calendar({
            "holidays": {"dates": "2027-01-01,2027-01-02"},
        })
        self.assertFalse(calendar.is_trading_day("2027-01-01"))
        self.assertFalse(calendar.is_trading_day("2027-01-02"))
        self.assertTrue(calendar.is_trading_day("2027-01-04"))

    def test_explicit_workday_overrides_weekend(self):
        calendar = load_trading_calendar({
            "holidays": {
                "dates": ["2026-02-14"],
                "workdays": ["2026-02-14"],
            },
        })
        # 显式交易所开市安排优先；真实 2027 行政补班周末不应误填为 workday。
        self.assertTrue(calendar.is_trading_day("2026-02-14"))

    def test_json_calendar_file(self):
        path = self.tmp / "calendar.json"
        path.write_text(json.dumps({
            "holidays": ["2027-01-01"],
            "trading_workdays": ["2027-01-04"],
        }), encoding="utf-8")
        holidays, workdays = load_calendar_file(path)
        self.assertIn(dt.date(2027, 1, 1), holidays)
        self.assertIn(dt.date(2027, 1, 4), workdays)

        calendar = load_trading_calendar({
            "holidays": {"calendar_file": str(path)},
        })
        self.assertFalse(calendar.is_trading_day("2027-01-01"))
        self.assertTrue(calendar.is_trading_day("2027-01-04"))
        self.assertEqual(calendar.source, "file")

    def test_csv_calendar_file(self):
        path = self.tmp / "calendar.csv"
        path.write_text(
            "date,type\n"
            "2027-01-01,holiday\n"
            "2027-01-04,trading_day\n",
            encoding="utf-8",
        )
        holidays, workdays = load_calendar_file(path)
        self.assertEqual(len(holidays), 1)
        self.assertEqual(len(workdays), 1)

    def test_missing_file_fail_closed_by_default(self):
        with self.assertRaises(CalendarConfigError):
            load_trading_calendar({
                "holidays": {"calendar_file": str(self.tmp / "missing.json")},
            })

    def test_missing_file_warn_run_falls_back_to_weekend(self):
        calendar = load_trading_calendar({
            "holidays": {
                "calendar_file": str(self.tmp / "missing.json"),
                "on_error": "warn_run",
            },
        }, strict=False)
        self.assertIsNotNone(calendar.load_error)
        self.assertTrue(calendar.is_trading_day("2027-01-04"))
        self.assertFalse(calendar.is_trading_day("2027-01-02"))
        self.assertEqual(calendar.source, "weekend_rule_only")

    def test_invalid_inline_date_fail_closed_and_warn_mode(self):
        with self.assertRaises(CalendarConfigError):
            load_trading_calendar({
                "holidays": {"dates": ["not-a-date"]},
            })

        calendar = load_trading_calendar({
            "holidays": {
                "dates": ["not-a-date"],
                "on_error": "warn_run",
            },
        }, strict=False)
        self.assertIsNotNone(calendar.load_error)
        self.assertTrue(calendar.is_trading_day("2027-01-04"))

    def test_empty_calendar_records_warning_but_keeps_weekend_rule(self):
        calendar = load_trading_calendar({})
        self.assertTrue(any("holiday_calendar_not_configured" in w for w in calendar.warnings))
        self.assertFalse(calendar.is_trading_day("2027-01-02"))
        self.assertTrue(calendar.is_trading_day("2027-01-04"))

    def test_shipped_2027_exchange_calendar(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "config" / "ashare_calendar_2027.json"
        )
        calendar = load_trading_calendar({
            "holidays": {"calendar_file": str(path)},
        })
        for day in ("2027-01-01", "2027-01-02", "2027-01-03"):
            self.assertFalse(calendar.is_trading_day(day), day)
        self.assertTrue(calendar.is_trading_day("2027-01-04"))
        # 行政调休上班的周日仍按交易所周末休市处理，除非交易所另行开市。
        self.assertFalse(calendar.is_trading_day("2027-01-31"))

    def test_example_config_resolves_relative_calendar(self):
        config_path = (
            Path(__file__).resolve().parents[1]
            / "config" / "nightly.example.json"
        )
        cfg = load_config(str(config_path))
        calendar_file = Path(cfg["holidays"]["calendar_file"])
        self.assertTrue(calendar_file.is_absolute())
        self.assertTrue(calendar_file.exists())
        calendar = load_trading_calendar(cfg)
        self.assertFalse(calendar.is_trading_day("2027-01-01"))
        self.assertTrue(calendar.is_trading_day("2027-01-04"))
        self.assertTrue(cfg["nightly"]["skip_non_trading_days"])


if __name__ == "__main__":
    unittest.main()
