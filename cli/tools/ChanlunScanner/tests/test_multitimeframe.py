import _path  # noqa: F401

import unittest

from chanlunascan.chanlun.multitimeframe import (
    aggregate_higher,
    filter_signals_by_trend,
    higher_trend_state,
    make_linked_analyzer,
)


class FakeSignal:
    def __init__(self, direction: str, kind: str = "buy1"):
        self.kind = kind
        self.direction = direction
        self.bar_index = 0
        self.price = 0.0
        self.dt = ""
        self.strength = 0.5
        self.note = ""
        self.related = {}


class FakeResult:
    def __init__(self, signals: list[FakeSignal]):
        self.signals = signals
        self.trend_state = "unknown"


def _record(date: str, close: float, volume: float = 1000.0) -> dict:
    return {
        "date": date,
        "dt": date,
        "open": close - 1.0,
        "high": close + 1.0,
        "low": close - 1.0,
        "close": close,
        "volume": volume,
        "amount": close * volume,
        "turnover": 1.0,
        "avg_price": close,
    }


class TestAggregateHigher(unittest.TestCase):
    def test_weekly_aggregation_ohlcv(self):
        records = [
            _record("2025-01-06", 10.0, volume=100),
            _record("2025-01-07", 11.0, volume=200),
            _record("2025-01-13", 12.0, volume=300),
        ]
        weekly = aggregate_higher(records, "11")
        self.assertEqual(len(weekly), 2)

        first = weekly[0]
        self.assertEqual(first["open"], 9.0)  # 首条 open
        self.assertEqual(first["close"], 11.0)  # 末条 close
        self.assertEqual(first["high"], 12.0)  # max high
        self.assertEqual(first["low"], 9.0)  # min low
        self.assertEqual(first["volume"], 300.0)  # 求和
        self.assertEqual(first["amount"], 3200.0)
        self.assertEqual(first["turnover"], 1.0)
        self.assertEqual(first["avg_price"], 11.0)

    def test_monthly_aggregation(self):
        records = [
            _record("2025-01-28", 10.0),
            _record("2025-01-30", 11.0),
            _record("2025-02-03", 12.0),
        ]
        monthly = aggregate_higher(records, "12")
        self.assertEqual(len(monthly), 2)
        self.assertEqual(monthly[0]["close"], 11.0)
        self.assertEqual(monthly[1]["close"], 12.0)

    def test_invalid_period_returns_empty(self):
        self.assertEqual(aggregate_higher([_record("2025-01-06", 10.0)], "10"), [])
        self.assertEqual(aggregate_higher([], "11"), [])
        self.assertEqual(aggregate_higher(None, "12"), [])

    def test_missing_date_records_skipped(self):
        records = [
            {"open": 1, "high": 2, "low": 1, "close": 2},
            _record("2025-01-06", 10.0),
        ]
        out = aggregate_higher(records, "11")
        self.assertEqual(len(out), 1)


class TestFilterByTrend(unittest.TestCase):
    def test_uptrend_keeps_only_buy(self):
        result = FakeResult([FakeSignal("buy"), FakeSignal("sell"), FakeSignal("buy")])
        filter_signals_by_trend(result, "uptrend")
        self.assertEqual([s.direction for s in result.signals], ["buy", "buy"])
        for signal in result.signals:
            self.assertEqual(signal.related["higher_trend"], "uptrend")
            self.assertTrue(signal.related["linked"])

    def test_downtrend_keeps_only_sell(self):
        result = FakeResult([FakeSignal("buy"), FakeSignal("sell"), FakeSignal("sell")])
        filter_signals_by_trend(result, "downtrend")
        self.assertEqual([s.direction for s in result.signals], ["sell", "sell"])

    def test_unknown_and_consolidation_keep_all(self):
        for trend in ("unknown", "consolidation"):
            result = FakeResult([FakeSignal("buy"), FakeSignal("sell")])
            filter_signals_by_trend(result, trend)
            self.assertEqual(len(result.signals), 2)

    def test_missing_signals_attribute_no_crash(self):
        filter_signals_by_trend(object(), "uptrend")


class TestHigherTrendState(unittest.TestCase):
    def test_empty_records_unknown(self):
        self.assertEqual(higher_trend_state([], None, "11"), "unknown")
        self.assertEqual(higher_trend_state(None, {}, "12"), "unknown")

    def test_invalid_period_unknown(self):
        self.assertEqual(higher_trend_state([_record("2025-01-06", 10.0)], None, "10"), "unknown")


class TestLinkedAnalyzer(unittest.TestCase):
    def test_disabled_delegates_without_filtering(self):
        captured: dict = {}

        def fake_base(records, params):
            result = FakeResult([FakeSignal("buy"), FakeSignal("sell")])
            captured["called"] = True
            return result

        analyzer = make_linked_analyzer(False, "11", base_analyzer=fake_base)
        result = analyzer([], {})
        self.assertEqual(len(result.signals), 2)
        self.assertFalse(hasattr(result, "higher_trend"))

    def test_enabled_filters_and_attaches_trend(self):
        def fake_base(records, params):
            return FakeResult([FakeSignal("buy"), FakeSignal("sell")])

        analyzer = make_linked_analyzer(True, "11", base_analyzer=fake_base)
        result = analyzer([_record("2025-01-06", 10.0)], {})
        # 真实大周期趋势在数据不足时为 unknown，全部保留；信号被挂上 linked 标记。
        self.assertIn(result.higher_trend, ("uptrend", "downtrend", "consolidation", "unknown"))
        for signal in result.signals:
            self.assertTrue(signal.related["linked"])

    def test_enabled_bad_input_does_not_raise(self):
        def fake_base(records, params):
            return FakeResult([FakeSignal("buy")])

        analyzer = make_linked_analyzer(True, "11", base_analyzer=fake_base)
        result = analyzer([{"open": None, "close": None}], {})
        self.assertEqual(len(result.signals), 1)

    def test_filter_internal_exception_falls_back_to_base(self):
        # 传入非标准 result（无 signals），过滤步骤异常被吞掉，仍返回 base 结果。
        class BareResult:
            pass

        def fake_base(records, params):
            return BareResult()

        analyzer = make_linked_analyzer(True, "11", base_analyzer=fake_base)
        result = analyzer([], {})
        self.assertIsInstance(result, BareResult)


if __name__ == "__main__":
    unittest.main()
