"""分型识别测试。"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun import Bar
from chanlunascan.chanlun.fractal import detect_fractals


def _bar(dt: str, high: float, low: float, close: float) -> Bar:
    return Bar(dt=dt, open=close, high=high, low=low, close=close)


class TestFractal(unittest.TestCase):
    def test_detect_top_and_bottom(self) -> None:
        bars = [
            _bar("d0", 10.0, 8.0, 9.0),
            _bar("d1", 12.0, 9.5, 11.0),   # 顶分型
            _bar("d2", 10.5, 8.2, 9.5),
            _bar("d3", 9.0, 7.0, 8.0),
            _bar("d4", 7.5, 5.5, 6.5),    # 底分型
            _bar("d5", 8.8, 6.8, 7.8),
        ]
        fractals = detect_fractals(bars)
        directions = [f["direction"] for f in fractals]
        self.assertIn("top", directions)
        self.assertIn("bottom", directions)
        top = next(f for f in fractals if f["direction"] == "top")
        bottom = next(f for f in fractals if f["direction"] == "bottom")
        self.assertEqual(top["price"], 12.0)
        self.assertEqual(bottom["price"], 5.5)

    def test_insufficient_bars_no_fractal(self) -> None:
        self.assertEqual(detect_fractals([]), [])
        self.assertEqual(detect_fractals([_bar("d0", 10, 8, 9)]), [])

    def test_no_fractal_on_monotonic(self) -> None:
        bars = [_bar(f"d{i}", 10 + i, 8 + i, 9 + i) for i in range(5)]
        self.assertEqual(detect_fractals(bars), [])


if __name__ == "__main__":
    unittest.main()
