import _path  # noqa: F401

import unittest

from chanlunascan.data.calendar import (
    default_holidays,
    filter_trading_days,
    is_trading_day,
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


if __name__ == "__main__":
    unittest.main()
