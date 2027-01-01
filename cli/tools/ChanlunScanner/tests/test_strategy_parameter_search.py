"""参数网格搜索的离线单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _path  # noqa: F401

from chanlunascan.paper_trading.synthetic import generate_synthetic_panel
import chanlunascan.strategy_lab.__main__ as cli_main
from chanlunascan.strategy_lab.optimization import (
    parameter_grid,
    params_fingerprint,
    run_parameter_search,
)


class ParameterSearchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.df = generate_synthetic_panel(
            n_codes=3, n_days=180, start_date="2024-01-02", seed=11
        )
        self.dates = sorted(self.df["trade_date"].astype(str).unique().tolist())
        self.train_end = self.dates[99]
        self.oos_start = self.dates[100]
        self.grid = {"fast": [5, 10], "slow": [20, 40]}

    def test_grid_is_deterministic_and_fingerprinted(self) -> None:
        first = parameter_grid(self.grid)
        second = parameter_grid(self.grid)
        self.assertEqual(len(first), 4)
        self.assertEqual(first, second)
        self.assertEqual(
            params_fingerprint({"b": 2, "a": 1}),
            params_fingerprint({"a": 1, "b": 2}),
        )

    def test_train_selects_and_oos_metrics_are_exported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = run_parameter_search(
                self.df,
                strategy="ema",
                grid=self.grid,
                train_end=self.train_end,
                oos_start=self.oos_start,
                min_train_days=10,
                min_train_trades=0,
            )
            self.assertEqual(len(result.results), 4)
            self.assertIn("train_total_return", result.results.columns)
            self.assertIn("oos_total_return", result.results.columns)
            self.assertIn("train_coverage", result.results.columns)
            self.assertIn("oos_coverage", result.results.columns)

            summary = result.summary
            self.assertEqual(summary["candidate_count"], 4)
            self.assertEqual(summary["train_range"]["end"], self.train_end)
            self.assertEqual(summary["oos_range"]["start"], self.oos_start)
            # 训练段和样本外段都必须保留覆盖统计，即使某段没有成交。
            self.assertGreater(summary["train_coverage"]["days"], 0)
            self.assertGreater(summary["oos_coverage"]["days"], 0)

            paths = result.save(tmp)
            csv_path = Path(paths["results_csv"])
            json_path = Path(paths["summary_json"])
            self.assertTrue(csv_path.exists())
            self.assertTrue(json_path.exists())
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["candidate_count"], 4)

            if summary["selected"] is not None:
                selected_fp = summary["selected"]["param_fingerprint"]
                row = result.results.loc[
                    result.results["param_fingerprint"] == selected_fp
                ].iloc[0]
                self.assertTrue(bool(row["train_eligible"]))
                # 选参只使用训练指标；样本外指标仅作为独立验证结果输出。
                self.assertIn("oos_metrics", summary["selected"])

    def test_insufficient_train_trades_keeps_rows_and_no_recommendation(self) -> None:
        result = run_parameter_search(
            self.df,
            strategy="ema",
            grid=self.grid,
            train_end=self.train_end,
            oos_start=self.oos_start,
            min_train_days=10,
            min_train_trades=9999,
        )
        self.assertEqual(len(result.results), 4)
        self.assertIsNone(result.summary["selected"])
        self.assertEqual(result.summary["eligible_count"], 0)
        self.assertTrue(
            all(not bool(x) for x in result.results["train_eligible"])
        )
        self.assertTrue(any("不推荐参数" in w for w in result.summary["warnings"]))

    def test_cli_loads_panel_and_writes_search_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "search"
            with patch.object(cli_main, "load_daily_panel", return_value=self.df):
                rc = cli_main.main([
                    "--codes", "600000.SH",
                    "--strategy", "ema",
                    "--train-end", self.train_end,
                    "--oos-start", self.oos_start,
                    "--grid", '{"fast":[5,10],"slow":[20,40]}',
                    "--out-dir", str(out_dir),
                ])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "parameter_search_results.csv").exists())
            self.assertTrue((out_dir / "parameter_search_summary.json").exists())

    def test_overlapping_split_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            run_parameter_search(
                self.df,
                strategy="ema",
                grid=self.grid,
                train_end=self.oos_start,
                oos_start=self.train_end,
            )


if __name__ == "__main__":
    unittest.main()
