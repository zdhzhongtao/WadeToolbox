import _path  # noqa: F401

import unittest

from chanlunascan.backtest.stats import compute_stats


class TestBacktestStats(unittest.TestCase):
    def test_known_trades_and_equity_curve(self):
        trades = [
            {"pct": 0.10},
            {"pct": 0.20},
            {"pct": -0.05},
        ]
        curve = [1_000_000.0, 1_050_000.0, 1_020_000.0, 1_080_000.0]
        stats = compute_stats(trades, curve, 1_000_000.0)

        self.assertEqual(stats["trade_count"], 3)
        self.assertEqual(stats["wins"], 2)
        self.assertEqual(stats["losses"], 1)
        self.assertAlmostEqual(stats["win_rate"], 2 / 3, places=6)
        self.assertAlmostEqual(stats["avg_win_pct"], 0.15, places=6)
        self.assertAlmostEqual(stats["avg_loss_pct"], -0.05, places=6)
        self.assertAlmostEqual(stats["profit_factor"], 0.30 / 0.05, places=6)
        self.assertAlmostEqual(stats["total_return"], 0.08, places=6)
        self.assertEqual(stats["final_equity"], 1_080_000.0)
        self.assertAlmostEqual(
            stats["max_drawdown"], 30_000 / 1_050_000, places=6
        )

    def test_empty_inputs_use_safe_defaults(self):
        stats = compute_stats([], [], 1_000_000.0)
        self.assertEqual(stats["trade_count"], 0)
        self.assertEqual(stats["wins"], 0)
        self.assertEqual(stats["losses"], 0)
        self.assertEqual(stats["win_rate"], 0.0)
        self.assertIsNone(stats["avg_win_pct"])
        self.assertIsNone(stats["avg_loss_pct"])
        self.assertIsNone(stats["profit_factor"])
        self.assertEqual(stats["max_drawdown"], 0.0)
        self.assertEqual(stats["total_return"], 0.0)
        self.assertEqual(stats["final_equity"], 1_000_000.0)


if __name__ == "__main__":
    unittest.main()
