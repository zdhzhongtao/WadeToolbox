import _path  # noqa: F401

import types
import unittest

from chanlunascan.backtest.compare import compare_table, run_compare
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
        }
        for row in table:
            self.assertEqual(set(row.keys()), expected)
        returns = [row["total_return"] for row in table]
        self.assertEqual(returns, sorted(returns, reverse=True))


if __name__ == "__main__":
    unittest.main()
