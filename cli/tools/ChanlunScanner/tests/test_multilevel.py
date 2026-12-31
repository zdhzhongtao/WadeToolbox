"""多级别联立：趋势冲突过滤、跨级别确认聚类、失效条件、错误隔离。"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from chanlunascan.chanlun.multilevel import (
    LEVEL_PRIORITY,
    analyze_level,
    analyze_multi_level,
    envelope_to_candidate,
    resolve_conflicts,
)


def _signal(kind="buy1", direction="buy", dt="2026-12-30T10:00:00",
            price=10.0, strength=0.7, bar_index=0):
    return SimpleNamespace(
        kind=kind, direction=direction, dt=dt, price=price,
        strength=strength, note="test", bar_index=bar_index,
    )


def _result(trend="unknown", signals=None, bars=None):
    return SimpleNamespace(
        trend_state=trend, signals=signals or [], bars=bars or [],
    )


def _analyzer(trend, signals=None, bars=None):
    def _fn(records, params):
        return _result(trend, signals, bars)
    return _fn


def _level(code, level, trend, signals=None, bars=None):
    return analyze_level(
        code, level, [{"ts": "2026-12-30 10:00:00", "close": 10}],
        {}, analyzer=_analyzer(trend, signals, bars),
    )


class TestConflictResolution(unittest.TestCase):
    def test_uptrend_filters_lower_sell(self):
        daily = _level("A.SH", "10", "uptrend")
        minute = _level("A.SH", "5m", "unknown", [_signal("sell1", "sell")])
        out = resolve_conflicts([daily, minute])
        env = next(e for e in out if e["level"] == "5m")
        self.assertEqual(env["status"], "filtered")
        self.assertEqual(env["conflict_with"][0]["level"], "10")

    def test_downtrend_filters_lower_buy(self):
        daily = _level("A.SH", "10", "downtrend")
        m30 = _level("A.SH", "30m", "unknown", [_signal("buy1", "buy")])
        out = resolve_conflicts([daily, m30])
        env = next(e for e in out if e["level"] == "30m")
        self.assertEqual(env["status"], "filtered")

    def test_consolidation_does_not_filter(self):
        daily = _level("A.SH", "10", "consolidation")
        m5 = _level("A.SH", "5m", "unknown", [_signal("buy1", "buy")])
        out = resolve_conflicts([daily, m5])
        self.assertEqual(out[0]["status"], "active")
        self.assertEqual(out[0]["conflict_with"], [])

    def test_nearest_higher_trend_used(self):
        # 60m 为 unknown，应跳过并使用最近的明确高周期 10m? 实际级别链 10>60m>30m
        daily = _level("A.SH", "10", "uptrend")
        h60 = _level("A.SH", "60m", "unknown")
        m30 = _level("A.SH", "30m", "unknown", [_signal("sell1", "sell")])
        out = resolve_conflicts([daily, h60, m30])
        env = next(e for e in out if e["level"] == "30m")
        self.assertEqual(env["status"], "filtered")
        self.assertEqual(env["conflict_with"][0]["level"], "10")

    def test_cross_level_cluster_confirmed(self):
        m15 = _level("A.SH", "15m", "unknown", [_signal("buy1", "buy")])
        m5 = _level("A.SH", "5m", "unknown", [_signal("buy1", "buy")])
        out = resolve_conflicts([m15, m5])
        primary = next(e for e in out if e["level"] == "15m")
        self.assertEqual(primary["status"], "active")
        self.assertEqual(len(primary["confirmed_levels"]), 1)
        self.assertEqual(primary["confirmed_levels"][0]["level"], "5m")

    def test_invalidation_by_signal_bar_extreme(self):
        bars = [SimpleNamespace(low=10.0, high=10.5, close=9.5)]
        env_result = _level("A.SH", "5m", "unknown",
                           [_signal("buy1", "buy", bar_index=0)], bars=bars)
        out = resolve_conflicts([env_result])
        self.assertEqual(out[0]["status"], "invalidated")
        self.assertEqual(out[0]["invalidation"]["price"], 10.0)

    def test_sell_invalidation_on_break_high(self):
        bars = [SimpleNamespace(low=9.5, high=10.0, close=10.6)]
        env_result = _level("A.SH", "5m", "unknown",
                           [_signal("sell1", "sell", bar_index=0)], bars=bars)
        out = resolve_conflicts([env_result])
        self.assertEqual(out[0]["status"], "invalidated")


class TestMultiLevelEntry(unittest.TestCase):
    def test_level_error_isolated(self):
        def bad_analyzer(records, params):
            raise RuntimeError("boom")

        result = analyze_multi_level(
            "A.SH",
            {"5m": [{"ts": "2026-12-30 09:35:00", "close": 10}]},
            {},
            analyzer=bad_analyzer,
        )
        self.assertIn("5m", result["level_errors"])
        self.assertEqual(result["signals"], [])

    def test_envelope_to_candidate(self):
        env = {
            "code": "A.SH", "level": "5m", "kind": "buy1", "direction": "buy",
            "signal_dt": "2026-12-30T10:00:00", "signal_price": 10.1,
            "strength": 0.7, "status": "active", "note": "n",
            "invalidation": {"price": 9.9}, "confirmed_levels": [],
            "conflict_with": [],
        }
        cand = envelope_to_candidate(env)
        self.assertEqual(cand.code, "A.SH")
        self.assertEqual(cand.level, "5m")
        self.assertEqual(cand.signal_dt, "2026-12-30T10:00:00")
        self.assertEqual(cand.status, "active")

    def test_priority_order_constant(self):
        self.assertEqual(LEVEL_PRIORITY[0], "10")
        self.assertIn("5m", LEVEL_PRIORITY)


if __name__ == "__main__":
    unittest.main()
