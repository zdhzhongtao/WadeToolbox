import _path  # noqa: F401

import math
import types
import unittest

from chanlunascan.backtest.compare import compare_table, run_compare, score_strategy
from chanlunascan.config import load_config


DAYS = [
    "2025-01-06",
    "2025-01-07",
    "2025-01-08",
    "2025-01-09",
    "2025-01-10",
]


def _make_records(code: str) -> list[dict]:
    rows: list[dict] = []
    for index, day in enumerate(DAYS):
        close = 10.0 + index
        rows.append(
            {
                "date": day,
                "dt": day,
                "open": close - 1.0,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": 1000,
                "amount": close * 1000,
                "turnover": 1.0,
            }
        )
    return rows


class _FakeAnalyzer:
    """返回无信号的分析结果桩，绕过真实缠论引擎，保证回测可复现。"""

    def __call__(self, records, params):
        return types.SimpleNamespace(code="", signals=[])


class TestCompare(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.records_by_code = {
            "A.SZ": _make_records("A.SZ"),
            "B.SZ": _make_records("B.SZ"),
        }

    def test_run_compare_runs_each_profile(self):
        self.cfg["strategy"]["profiles"] = [
            {
                "id": "p1",
                "name": "保守口径",
                "description": "抬高强度下限",
                "screening": {"min_strength": 0.9},
            }
        ]
        results = run_compare(self.records_by_code, self.cfg, analyzer=_FakeAnalyzer())
        ids = [item["profile_id"] for item in results]
        self.assertIn("default", ids)
        self.assertIn("p1", ids)
        for item in results:
            self.assertIn("stats", item)
            self.assertIn("equity_curve", item)
            self.assertIn("trades", item)
            self.assertIn("config_summary", item)
            self.assertIn("errors", item)
            self.assertIn("builtin", item)

    def test_compare_table_fields_complete_and_sorted(self):
        self.cfg["strategy"]["profiles"] = [
            {"id": "p1", "name": "口径一", "description": "覆盖"}
        ]
        results = run_compare(self.records_by_code, self.cfg, analyzer=_FakeAnalyzer())
        table = compare_table(results)
        expected = {
            "profile_id",
            "name",
            "description",
            "trade_count",
            "wins",
            "losses",
            "win_rate",
            "profit_factor",
            "max_drawdown",
            "total_return",
            "final_equity",
            "score",
            "recommended",
        }
        for row in table:
            self.assertEqual(set(row.keys()), expected)
        scores = [row["score"] for row in table]
        self.assertEqual(scores, sorted(scores, reverse=True, key=lambda s: (s is not None, s if s is not None else -math.inf)))
        # 至多一个推荐；推荐项必须是 score 非 None 的第一名。
        recommended = [row for row in table if row["recommended"]]
        self.assertLessEqual(len(recommended), 1)
        if recommended:
            self.assertIsNotNone(recommended[0]["score"])
            self.assertEqual(recommended[0], table[0])


class TestScoreStrategy(unittest.TestCase):
    def test_known_metrics_deterministic_score(self):
        stats = {
            "trade_count": 5,
            "wins": 3,
            "losses": 2,
            "win_rate": 0.6,
            "profit_factor": 1.5,
            "max_drawdown": 0.10,
            "total_return": 0.20,
            "final_equity": 1_200_000.0,
        }
        score = score_strategy(stats)
        self.assertIsNotNone(score)
        # main = 0.20 / (1 + 0.10); bonus = 0.10*0.6 + 0.05*min(1.5, 2.0)
        expected = 0.20 / 1.10 + 0.10 * 0.6 + 0.05 * 1.5
        self.assertAlmostEqual(score, expected, places=6)

    def test_fewer_than_three_trades_returns_none(self):
        base = {
            "trade_count": 2,
            "win_rate": 0.5,
            "profit_factor": 1.0,
            "max_drawdown": 0.05,
            "total_return": 0.10,
        }
        self.assertIsNone(score_strategy(base))

    def test_missing_total_return_returns_none(self):
        stats = {
            "trade_count": 5,
            "wins": 3,
            "losses": 2,
            "win_rate": 0.6,
            "profit_factor": 1.5,
            "max_drawdown": 0.10,
        }
        self.assertIsNone(score_strategy(stats))

    def test_missing_metrics_neutral_no_exception(self):
        # 空字典 / 部分缺失 / None 值都不应抛异常。
        self.assertIsNone(score_strategy({}))
        partial = {
            "trade_count": 4,
            "total_return": 0.05,
            "win_rate": None,
            "profit_factor": None,
            "max_drawdown": None,
        }
        score = score_strategy(partial)
        self.assertIsNotNone(score)
        self.assertGreater(score, 0.0)

    def test_all_none_scores_recommend_nobody(self):
        # 直接构造结果列表走 _annotate_results：全部 score None 时 recommended 全 False。
        from chanlunascan.backtest.compare import _annotate_results

        results = [
            {"profile_id": "a", "stats": {"trade_count": 0}},
            {"profile_id": "b", "stats": {}},
        ]
        _annotate_results(results)
        for item in results:
            self.assertIsNone(item["score"])
            self.assertFalse(item["recommended"])

    def test_worse_plan_scores_lower(self):
        good = {
            "trade_count": 6,
            "wins": 5,
            "losses": 1,
            "win_rate": 0.83,
            "profit_factor": 2.0,
            "max_drawdown": 0.05,
            "total_return": 0.30,
        }
        bad = {
            "trade_count": 6,
            "wins": 1,
            "losses": 5,
            "win_rate": 0.17,
            "profit_factor": 0.4,
            "max_drawdown": 0.25,
            "total_return": -0.10,
        }
        self.assertGreater(score_strategy(good), score_strategy(bad))


if __name__ == "__main__":
    unittest.main()
