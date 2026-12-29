"""引擎集成测试：合成序列上的契约正确性与边界条件。"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun import Bar, ChanlunResult, Signal, analyze, from_records
from chanlunascan.chanlun.engine import DEFAULT_PARAMS


def _bars_from_closes(closes: list[float]) -> list[Bar]:
    bars: list[Bar] = []
    for i, close in enumerate(closes):
        open_ = closes[i - 1] if i > 0 else close
        if close >= open_:
            high, low = close, open_
        else:
            high, low = open_, close
        bars.append(Bar(dt=f"d{i:03d}", open=open_, high=high, low=low, close=close))
    return bars


class TestEngineOnSample(unittest.TestCase):
    def setUp(self) -> None:
        # 下跌 - 反弹 - 下跌（更低低点）- 回升 的合成序列
        self.closes = [
            100, 98, 96, 94, 92, 90,
            92, 94, 96,
            94, 92, 90, 88, 86,
            88, 90, 92, 94,
        ]
        self.bars = _bars_from_closes(self.closes)

    def test_analyze_returns_result_contract(self) -> None:
        result = analyze(self.bars)
        self.assertIsInstance(result, ChanlunResult)
        self.assertEqual(result.bars, self.bars)
        self.assertIsInstance(result.merged_bars, list)
        self.assertIsInstance(result.fractals, list)
        self.assertIsInstance(result.strokes, list)
        self.assertIsInstance(result.pivots, list)
        self.assertIsInstance(result.signals, list)
        self.assertIsInstance(result.divergence_notes, list)
        self.assertIn(result.trend_state, ["uptrend", "downtrend", "consolidation", "unknown"])
        self.assertIsNone(result.error)
        for signal in result.signals:
            self.assertIsInstance(signal, Signal)
            self.assertIn(signal.kind, ["buy1", "buy2", "sell1", "sell2"])
            self.assertIn(signal.direction, ["buy", "sell"])
            self.assertGreaterEqual(signal.strength, 0.0)
            self.assertLessEqual(signal.strength, 1.0)

    def test_default_params(self) -> None:
        self.assertEqual(DEFAULT_PARAMS["stroke_min_merged_bars"], 4)
        self.assertEqual(DEFAULT_PARAMS["pivot_min_strokes"], 3)
        self.assertEqual(DEFAULT_PARAMS["divergence_lookback"], 2)
        self.assertTrue(DEFAULT_PARAMS["segment_enabled"])

    def test_empty_input_no_error(self) -> None:
        result = analyze([])
        self.assertIsNone(result.error)
        self.assertEqual(result.trend_state, "unknown")
        self.assertEqual(result.signals, [])

    def test_single_bar_no_error(self) -> None:
        single = [Bar(dt="d0", open=10.0, high=10.5, low=9.8, close=10.2)]
        result = analyze(single)
        self.assertIsNone(result.error)
        self.assertEqual(result.trend_state, "unknown")

    def test_from_records_integration(self) -> None:
        records = [
            {"date": f"2024-01-{i + 1:02d}", "open": c, "high": c + 0.4,
             "low": c - 0.4, "close": c, "volume": 100.0}
            for i, c in enumerate(self.closes)
        ]
        bars = from_records(records)
        self.assertEqual(len(bars), len(self.closes))
        result = analyze(bars)
        self.assertIsInstance(result, ChanlunResult)
        self.assertIsNone(result.error)


if __name__ == "__main__":
    unittest.main()
