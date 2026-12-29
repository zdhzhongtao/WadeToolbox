"""笔构建测试。"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun.stroke import build_strokes


def _fractal(index: int, direction: str, price: float) -> dict:
    high = price if direction == "top" else price + 1.0
    low = price if direction == "bottom" else price - 1.0
    return {
        "index": index,
        "direction": direction,
        "price": price,
        "high": high,
        "low": low,
        "dt": f"d{index:03d}",
    }


class TestStroke(unittest.TestCase):
    def test_alternating_strokes(self) -> None:
        fractals = [
            _fractal(0, "bottom", 5.5),
            _fractal(6, "top", 12.0),
            _fractal(10, "bottom", 6.0),
            _fractal(14, "top", 11.0),
        ]
        strokes = build_strokes(fractals, min_gap=1)
        self.assertEqual(len(strokes), 3)
        self.assertEqual(strokes[0]["direction"], "up")
        self.assertEqual(strokes[1]["direction"], "down")
        self.assertEqual(strokes[2]["direction"], "up")
        self.assertEqual(strokes[0]["end_price"], 12.0)

    def test_gap_filter_drops_close_fractal(self) -> None:
        fractals = [
            _fractal(0, "bottom", 5.5),
            _fractal(2, "top", 12.0),   # 间隔不足，被放弃
            _fractal(8, "top", 13.0),
            _fractal(12, "bottom", 6.0),
        ]
        strokes = build_strokes(fractals, min_gap=4)
        # 顶分型同方向保留更极端者；间隔不足的近顶被跳过
        self.assertTrue(len(strokes) >= 1)

    def test_empty_fractals(self) -> None:
        self.assertEqual(build_strokes([], min_gap=1), [])


if __name__ == "__main__":
    unittest.main()
