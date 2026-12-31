"""会话感知分钟聚合器测试：午休不跨桶、跨日不合并、缺失不补造、OHLCV 口径。"""

from __future__ import annotations

import datetime as dt
import unittest

from chanlunascan.data.minutes import (
    EXPECTED_5M_SLOTS,
    aggregate_minutes,
    bucket_key,
    parse_ts,
)


def _bar(ts: str, close: float, open_=10.0, high=10.2, low=9.8,
         volume=100.0, amount=1000.0) -> dict:
    return {
        "ts": ts, "dt": ts, "date": ts[:10],
        "open": open_, "high": high, "low": low, "close": close,
        "volume": volume, "amount": amount,
    }


def _full_day(date_str: str, base_close: float = 10.0) -> list[dict]:
    """生成一个完整交易日 48 根 5m bar（09:30 起，每 5 分钟一根）。"""
    bars = []
    sessions = [
        (dt.time(9, 30), dt.time(11, 30)),
        (dt.time(13, 0), dt.time(15, 0)),
    ]
    idx = 0
    for start, end in sessions:
        cur = dt.datetime.combine(dt.date.fromisoformat(date_str), start)
        end_dt = dt.datetime.combine(dt.date.fromisoformat(date_str), end)
        while cur < end_dt:
            close = base_close + idx * 0.01
            bars.append(_bar(cur.strftime("%Y-%m-%d %H:%M:%S"), close,
                             open_=close - 0.005, high=close + 0.02,
                             low=close - 0.02))
            cur += dt.timedelta(minutes=5)
            idx += 1
    return bars


class TestParseTs(unittest.TestCase):
    def test_iso_with_z_and_offset(self):
        self.assertEqual(
            parse_ts("2026-12-30T09:35:00Z").year, 2026
        )
        parsed = parse_ts("2026-12-30 13:05:00+08:00")
        self.assertEqual(parsed.hour, 13)

    def test_bad_timestamp(self):
        self.assertIsNone(parse_ts("not-a-time"))
        self.assertIsNone(parse_ts(None))


class TestBucketKey(unittest.TestCase):
    def test_lunch_break_not_merged(self):
        # 11:25 属于上午最后一桶（ elapsed=115 //15 =7）
        am = bucket_key(dt.datetime(2026, 12, 30, 11, 25), 15)
        pm = bucket_key(dt.datetime(2026, 12, 30, 13, 0), 15)
        self.assertIsNotNone(am)
        self.assertIsNotNone(pm)
        self.assertNotEqual(am[1:], pm[1:])  # 时段不同，桶键不同

    def test_out_of_session(self):
        self.assertIsNone(bucket_key(dt.datetime(2026, 12, 30, 12, 5), 15))
        self.assertIsNone(bucket_key(dt.datetime(2026, 12, 30, 15, 5), 15))


class TestAggregate(unittest.TestCase):
    def test_full_day_counts(self):
        raw = _full_day("2026-12-30")
        self.assertEqual(len(raw), EXPECTED_5M_SLOTS)
        for target, expected in (("15m", 16), ("30m", 8), ("60m", 4)):
            bars, stats = aggregate_minutes(raw, target)
            self.assertEqual(len(bars), expected, f"{target} 桶数错误")
            self.assertEqual(stats["skipped_rows"], 0)
            # 每个聚合桶的 bar_count 之和等于输入数
            self.assertEqual(sum(b["bar_count"] for b in bars), len(raw))

    def test_ohlcv_aggregation_rules(self):
        # 同一 15m 桶内 3 根：open 取首、high 最大、low 最小、close 取末、量额求和
        raw = [
            _bar("2026-12-30 09:30:00", 10.1, open_=10.0, high=10.2, low=9.9,
                 volume=10, amount=100),
            _bar("2026-12-30 09:35:00", 10.3, open_=10.1, high=10.4, low=10.0,
                 volume=20, amount=200),
            _bar("2026-12-30 09:40:00", 10.25, open_=10.3, high=10.35, low=10.15,
                 volume=30, amount=300),
        ]
        bars, _ = aggregate_minutes(raw, "15m")
        self.assertEqual(len(bars), 1)
        b = bars[0]
        self.assertAlmostEqual(b["open"], 10.0)
        self.assertAlmostEqual(b["high"], 10.4)
        self.assertAlmostEqual(b["low"], 9.9)
        self.assertAlmostEqual(b["close"], 10.25)
        self.assertAlmostEqual(b["volume"], 60)
        self.assertAlmostEqual(b["amount"], 600)
        self.assertEqual(b["bar_count"], 3)
        self.assertIn("ts", b) and self.assertIn("dt", b)

    def test_cross_day_not_merged(self):
        raw = _full_day("2026-12-29") + _full_day("2026-12-30")
        bars, _ = aggregate_minutes(raw, "60m")
        dates = {b["date"] for b in bars}
        self.assertEqual(dates, {"2026-12-29", "2026-12-30"})
        self.assertEqual(len(bars), 8)

    def test_missing_bars_no_fabrication(self):
        # 桶内只有 1 根，仍然只输出 1 根聚合 bar，不补零/不补时间
        raw = [_bar("2026-12-30 09:30:00", 10.0)]
        bars, _ = aggregate_minutes(raw, "15m")
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["bar_count"], 1)

    def test_dirty_rows_isolated(self):
        raw = _full_day("2026-12-30")
        raw.append({"ts": "bad", "open": None, "close": 1})
        raw.append(_bar("2026-12-30 12:05:00", 10.0))  # 午休时段
        bars, stats = aggregate_minutes(raw, "30m")
        self.assertEqual(stats["skipped_rows"], 1)
        self.assertEqual(stats["out_of_session"], 1)
        # 正常交易日仍为 8 个 30m 桶
        self.assertEqual(len(bars), 8)

    def test_unsupported_target(self):
        with self.assertRaises(ValueError):
            aggregate_minutes([], "5m")


if __name__ == "__main__":
    unittest.main()
