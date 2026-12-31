import _path  # noqa: F401

import unittest

from chanlunascan.report.benchmark import (
    align_equity,
    benchmark_equity,
    benchmark_summary,
)


def _record(date: str, close: float) -> dict:
    return {"date": date, "dt": date, "close": close}


class TestBenchmarkEquity(unittest.TestCase):
    def test_first_equity_equals_initial_cash(self):
        records = [_record("2025-01-06", 10.0), _record("2025-01-07", 11.0)]
        curve = benchmark_equity(records, 1_000_000.0)
        self.assertEqual(curve[0]["equity"], 1_000_000.0)
        self.assertAlmostEqual(curve[1]["equity"], 1_100_000.0)

    def test_empty_records_return_empty(self):
        self.assertEqual(benchmark_equity([], 1000.0), [])
        self.assertEqual(benchmark_equity(None, 1000.0), [])

    def test_records_without_close_skipped(self):
        records = [{"date": "2025-01-06"}, _record("2025-01-07", 11.0)]
        curve = benchmark_equity(records, 1000.0)
        self.assertEqual(len(curve), 1)
        self.assertEqual(curve[0]["date"], "2025-01-07")


class TestAlignEquity(unittest.TestCase):
    def test_inner_join_by_date(self):
        strategy = [
            {"date": "2025-01-06", "equity": 100.0},
            {"date": "2025-01-07", "equity": 110.0},
            {"date": "2025-01-08", "equity": 120.0},
        ]
        benchmark = [
            {"date": "2025-01-07", "equity": 90.0},
            {"date": "2025-01-08", "equity": 95.0},
        ]
        aligned = align_equity(strategy, benchmark)
        self.assertEqual([row["date"] for row in aligned], ["2025-01-07", "2025-01-08"])
        self.assertEqual(aligned[0]["strategy"], 110.0)
        self.assertEqual(aligned[0]["benchmark"], 90.0)

    def test_empty_curves(self):
        self.assertEqual(align_equity([], []), [])
        self.assertEqual(align_equity(None, None), [])


class TestBenchmarkSummary(unittest.TestCase):
    def test_returns_excess_and_final_equity(self):
        aligned = [
            {"date": "2025-01-06", "strategy": 1_000_000.0, "benchmark": 1_000_000.0},
            {"date": "2025-01-07", "strategy": 1_100_000.0, "benchmark": 1_050_000.0},
        ]
        summary = benchmark_summary(aligned, 1_000_000.0)
        self.assertAlmostEqual(summary["benchmark_total_return"], 0.05)
        self.assertAlmostEqual(summary["strategy_total_return"], 0.10)
        self.assertAlmostEqual(summary["excess_return"], 0.05)
        self.assertEqual(summary["benchmark_final_equity"], 1_050_000.0)
        self.assertEqual(summary["strategy_final_equity"], 1_100_000.0)

    def test_empty_aligned_returns_none_fields(self):
        summary = benchmark_summary([], 1_000_000.0)
        self.assertIsNone(summary["benchmark_total_return"])
        self.assertIsNone(summary["strategy_total_return"])
        self.assertIsNone(summary["excess_return"])
        self.assertIsNone(summary["benchmark_final_equity"])
        self.assertIsNone(summary["strategy_final_equity"])

    def test_none_equity_values_no_crash(self):
        aligned = [
            {"date": "2025-01-06", "strategy": None, "benchmark": None},
            {"date": "2025-01-07", "strategy": None, "benchmark": None},
        ]
        summary = benchmark_summary(aligned, 1000.0)
        self.assertIsNone(summary["strategy_total_return"])
        self.assertIsNone(summary["excess_return"])


if __name__ == "__main__":
    unittest.main()
