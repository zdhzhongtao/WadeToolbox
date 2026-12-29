"""K 线包含处理与记录装载测试。"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun import Bar, from_records
from chanlunascan.chanlun.engine import merge_bars


def _bar(dt: str, open_: float, high: float, low: float, close: float) -> Bar:
    return Bar(dt=dt, open=open_, high=high, low=low, close=close)


class TestInclusionMerge(unittest.TestCase):
    def test_contained_bar_is_merged(self) -> None:
        # 第二根完全落在第一根区间内 -> 合并为一根
        bars = [
            _bar("d1", 10.0, 12.0, 8.0, 10.5),
            _bar("d2", 10.5, 11.0, 9.0, 10.0),
        ]
        merged = merge_bars(bars)
        self.assertEqual(len(merged), 1)

    def test_non_contained_bar_kept(self) -> None:
        # 高点、低点同步抬高，不存在包含关系 -> 保留两根
        bars = [
            _bar("d1", 10.0, 11.0, 9.0, 10.0),
            _bar("d2", 10.0, 12.0, 10.0, 11.5),
        ]
        merged = merge_bars(bars)
        self.assertEqual(len(merged), 2)

    def test_merge_sums_volume_and_amount(self) -> None:
        first = Bar(dt="d1", open=10.0, high=12.0, low=8.0, close=10.5, volume=100.0, amount=1000.0)
        second = Bar(dt="d2", open=10.5, high=11.0, low=9.0, close=10.0, volume=50.0, amount=500.0)
        merged = merge_bars([first, second])
        self.assertEqual(merged[0].volume, 150.0)
        self.assertEqual(merged[0].amount, 1500.0)

    def test_from_records_sorts_and_drops_dirty(self) -> None:
        records = [
            {"date": "2024-01-03", "open": 11, "high": 12, "low": 10, "close": 11.5},
            {"dt": "2024-01-01", "open": 9, "high": 10, "low": 8, "close": 9.5},
            {"date": "2024-01-02", "open": 10, "high": 11, "low": 9, "close": 10.0},
            # 缺少 close，应剔除
            {"date": "2024-01-04", "open": 10, "high": 11, "low": 9},
        ]
        bars = from_records(records)
        self.assertEqual([b.dt for b in bars], ["2024-01-01", "2024-01-02", "2024-01-03"])
        self.assertTrue(all(b.high >= b.low for b in bars))

    def test_from_records_empty(self) -> None:
        self.assertEqual(from_records([]), [])
        self.assertEqual(from_records(None), [])


if __name__ == "__main__":
    unittest.main()
