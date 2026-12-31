"""分钟数据质量校验与新鲜度判断。"""

from __future__ import annotations

import unittest

from chanlunascan.data.quality import check_minute_bars, freshness_status


def _bars(count=48, day="2026-12-30", start_hour=9, start_minute=30):
    bars = []
    for i in range(count):
        minute_of_day = start_hour * 60 + start_minute + i * 5
        # 简化：不处理午休跨越，仅用于计数/脏数据测试
        hh, mm = divmod(minute_of_day, 60)
        bars.append({
            "ts": f"{day} {hh:02d}:{mm:02d}:00",
            "open": 10, "high": 10.2, "low": 9.8, "close": 10.1,
        })
    return bars


class TestQuality(unittest.TestCase):
    def test_complete_day_no_issues(self):
        result = check_minute_bars(_bars(48))
        self.assertEqual(result["valid"], 48)
        self.assertEqual(result["invalid_ohlc"], 0)
        self.assertEqual(result["missing_slots"], {})
        self.assertEqual(result["issues"], [])

    def test_missing_slots_flagged(self):
        result = check_minute_bars(_bars(40))
        self.assertIn("2026-12-30", result["missing_slots"])
        self.assertEqual(result["missing_slots"]["2026-12-30"], 8)
        self.assertTrue(result["issues"])

    def test_bad_ohlc_isolated(self):
        bars = _bars(2)
        bars.append({"ts": "2026-12-30 10:00:00",
                     "open": 10, "high": 9, "low": 11, "close": 9.5})
        result = check_minute_bars(bars)
        self.assertEqual(result["invalid_ohlc"], 1)
        self.assertEqual(result["valid"], 2)

    def test_duplicate_ts(self):
        bars = _bars(1)
        bars.append(dict(bars[0]))
        result = check_minute_bars(bars)
        self.assertEqual(result["duplicate_ts"], 1)
        self.assertEqual(result["valid"], 1)

    def test_empty(self):
        result = check_minute_bars([])
        self.assertFalse(result["issues"] == [])


class TestFreshness(unittest.TestCase):
    def test_workday_gap_stale(self):
        # 2026-12-31 是周四；最新数据 12-30（周三），中间为工作日 -> stale
        status = freshness_status("2026-12-30", "2026-12-31")
        self.assertTrue(status["is_stale"])

    def test_weekend_normal(self):
        # 2026-12-26 周六；最新 12-25 周五，今天 12-27 周日，缺口为周末
        status = freshness_status("2026-12-25", "2026-12-27")
        self.assertFalse(status["is_stale"])
        self.assertIn("周末", status["note"])

    def test_holiday_not_stale(self):
        status = freshness_status(
            "2026-12-30", "2027-01-01", holidays={"2026-12-31", "2027-01-01"}
        )
        self.assertFalse(status["is_stale"])

    def test_no_data(self):
        status = freshness_status(None, "2026-12-31")
        self.assertTrue(status["is_stale"])


if __name__ == "__main__":
    unittest.main()
