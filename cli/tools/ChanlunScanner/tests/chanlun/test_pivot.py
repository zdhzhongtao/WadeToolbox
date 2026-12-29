"""中枢识别测试。"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun.pivot import build_pivots


def _stroke(index: int, direction: str, high: float, low: float) -> dict:
    return {
        "start_index": index * 4,
        "end_index": index * 4 + 3,
        "direction": direction,
        "start_price": low,
        "end_price": high,
        "high": high,
        "low": low,
        "start_fractal": index * 4,
        "end_fractal": index * 4 + 3,
        "dt_start": f"d{index * 4:03d}",
        "dt_end": f"d{index * 4 + 3:03d}",
    }


class TestPivot(unittest.TestCase):
    def test_overlapping_strokes_form_pivot(self) -> None:
        strokes = [
            _stroke(0, "up", 10.0, 6.0),
            _stroke(1, "down", 9.5, 6.5),
            _stroke(2, "up", 10.5, 7.0),
        ]
        pivots = build_pivots(strokes, min_strokes=3)
        self.assertEqual(len(pivots), 1)
        self.assertAlmostEqual(pivots[0]["lower_edge"], 7.0)
        self.assertAlmostEqual(pivots[0]["upper_edge"], 9.5)

    def test_non_overlapping_no_pivot(self) -> None:
        strokes = [
            _stroke(0, "up", 10.0, 9.0),
            _stroke(1, "down", 2.0, 1.0),
            _stroke(2, "up", 3.0, 2.0),
        ]
        self.assertEqual(build_pivots(strokes, min_strokes=3), [])

    def test_too_few_strokes(self) -> None:
        self.assertEqual(build_pivots([_stroke(0, "up", 10.0, 6.0)], min_strokes=3), [])


if __name__ == "__main__":
    unittest.main()
