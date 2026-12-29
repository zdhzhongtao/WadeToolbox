"""背驰计算与候选信号测试。

合成笔序列为确定性结构；MACD 数值口径由 :mod:`divergence` 的单元断言校验，
信号映射（一买 / 二买 / 一卖 / 二卖）由注入的背驰标记驱动。
"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun.divergence import compute_macd, detect_divergence
from chanlunascan.chanlun.signals import build_signals


def _stroke(index: int, direction: str, high: float, low: float) -> dict:
    if direction == "up":
        start_price, end_price = low, high
    else:
        start_price, end_price = high, low
    return {
        "start_index": index * 4,
        "end_index": index * 4 + 3,
        "direction": direction,
        "start_price": start_price,
        "end_price": end_price,
        "high": high,
        "low": low,
        "start_fractal": index * 4,
        "end_fractal": index * 4 + 3,
        "dt_start": f"d{index * 4:03d}",
        "dt_end": f"d{index * 4 + 3:03d}",
    }


def _flag(direction: str, compare: int) -> dict:
    return {
        "type": direction,
        "divergence": True,
        "note": "合成背驰标记",
        "compare_stroke": compare,
        "curr_area": 1.0,
        "prev_area": 2.0,
    }


class TestMacd(unittest.TestCase):
    def test_macd_lengths_and_hist(self) -> None:
        closes = [10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5, 14.0]
        dif, dea, hist = compute_macd(closes)
        self.assertEqual(len(dif), len(closes))
        self.assertEqual(len(dea), len(closes))
        self.assertEqual(len(hist), len(closes))
        for d, e, h in zip(dif, dea, hist):
            self.assertAlmostEqual(h, 2.0 * (d - e), places=6)

    def test_macd_empty(self) -> None:
        self.assertEqual(compute_macd([]), ([], [], []))

    def test_divergence_empty_strokes(self) -> None:
        notes, flags = detect_divergence([], [1.0, 2.0], lookback=2)
        self.assertEqual(notes, [])
        self.assertEqual(flags, {})


class TestSignals(unittest.TestCase):
    def test_buy1_and_buy2(self) -> None:
        strokes = [
            _stroke(0, "up", 10.0, 6.0),
            _stroke(1, "down", 9.5, 8.5),   # 向下背驰 -> 一买
            _stroke(2, "up", 10.0, 8.5),
            _stroke(3, "down", 9.0, 8.6),   # 回调不破一买低点 -> 二买
        ]
        flags = {1: _flag("down", 0)}
        signals = build_signals(strokes, flags, [])
        kinds = [s.kind for s in signals]
        self.assertIn("buy1", kinds)
        self.assertIn("buy2", kinds)
        buy1 = next(s for s in signals if s.kind == "buy1")
        self.assertEqual(buy1.direction, "buy")
        self.assertGreaterEqual(buy1.strength, 0.0)
        self.assertLessEqual(buy1.strength, 1.0)

    def test_sell1_and_sell2(self) -> None:
        strokes = [
            _stroke(0, "down", 6.0, 2.0),
            _stroke(1, "up", 9.5, 5.0),      # 向上背驰 -> 一卖
            _stroke(2, "down", 6.0, 4.0),
            _stroke(3, "up", 5.5, 4.0),      # 反弹不破一卖高点 -> 二卖
        ]
        flags = {1: _flag("up", 0)}
        signals = build_signals(strokes, flags, [])
        kinds = [s.kind for s in signals]
        self.assertIn("sell1", kinds)
        self.assertIn("sell2", kinds)
        sell1 = next(s for s in signals if s.kind == "sell1")
        self.assertEqual(sell1.direction, "sell")

    def test_unconfirmed_strength_capped(self) -> None:
        # 背驰笔之后没有反方向笔，结构待确认，strength 不得超过 0.5
        strokes = [_stroke(0, "down", 10.0, 8.0)]
        flags = {0: _flag("down", -1)}
        signals = build_signals(strokes, flags, [])
        self.assertEqual(len(signals), 1)
        self.assertLessEqual(signals[0].strength, 0.5)
        self.assertIn("结构待确认", signals[0].note)

    def test_no_divergence_no_signal(self) -> None:
        strokes = [_stroke(0, "up", 10.0, 6.0), _stroke(1, "down", 9.0, 6.5)]
        signals = build_signals(strokes, {}, [])
        self.assertEqual(signals, [])

    def test_empty_strokes_no_signal(self) -> None:
        self.assertEqual(build_signals([], {}, []), [])


if __name__ == "__main__":
    unittest.main()
