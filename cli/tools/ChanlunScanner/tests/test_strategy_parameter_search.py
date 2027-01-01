"""参数网格搜索的离线单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import _path  # noqa: F401

from chanlunascan.paper_trading.synthetic import generate_synthetic_panel
from chanlunascan.strategy_lab.adapter import BacktestRequest, run_backtest
import chanlunascan.strategy_lab.__main__ as cli_main
from chanlunascan.strategy_lab.optimization import (
    derive_walk_forward_windows,
    parameter_grid,
    params_fingerprint,
    run_parameter_search,
    run_walk_forward_search,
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

    def test_walk_forward_windows_are_complete_and_mark_overlap(self) -> None:
        dates = [f"2024-01-{day:02d}" for day in range(1, 101)]
        windows, meta = derive_walk_forward_windows(
            dates, train_window_days=30, oos_window_days=10
        )
        self.assertEqual(len(windows), 7)
        self.assertEqual(windows[0]["train_start"], dates[0])
        self.assertEqual(windows[0]["train_end"], dates[29])
        self.assertEqual(windows[0]["oos_start"], dates[30])
        self.assertEqual(windows[-1]["oos_end"], dates[99])
        self.assertFalse(meta["overlapping_oos"])
        self.assertEqual(meta["tail_days_not_covered_by_complete_folds"], 0)

        overlapping, overlap_meta = derive_walk_forward_windows(
            dates, train_window_days=30, oos_window_days=10, step_days=5
        )
        self.assertTrue(overlap_meta["overlapping_oos"])
        self.assertGreater(len(overlapping), len(windows))

    def test_walk_forward_aggregates_folds_and_exports_candidates(self) -> None:
        result = run_walk_forward_search(
            self.df,
            strategy="ema",
            grid=self.grid,
            train_window_days=60,
            oos_window_days=20,
            min_train_days=10,
            min_train_trades=0,
        )
        self.assertEqual(result.summary["fold_count"], 6)
        self.assertEqual(result.summary["selected_fold_count"], 6)
        self.assertEqual(len(result.folds), 6)
        self.assertEqual(len(result.candidates), 24)
        self.assertIn("compounded_oos_return_approx", result.summary["aggregate"])
        self.assertIn("selected_parameter_frequency", result.summary)
        self.assertIn("selected_params_by_fold", result.summary)
        # 每折选参只来自训练段；候选明细保留 fold 维度。
        self.assertTrue((result.candidates["fold"] >= 1).all())
        self.assertTrue(result.folds["selected"].all())

        with tempfile.TemporaryDirectory() as tmp:
            paths = result.save(tmp)
            self.assertTrue((Path(tmp) / "walk_forward_folds.csv").exists())
            self.assertTrue((Path(tmp) / "walk_forward_candidates.csv").exists())
            self.assertTrue((Path(tmp) / "walk_forward_summary.json").exists())
            self.assertIn("folds_csv", paths)

    def test_cli_walk_forward_writes_three_artifacts(self) -> None:
        class FakeWalkForwardResult:
            summary = {"mode": "walk_forward", "fold_count": 1}

            def save(self, out_dir: str) -> dict[str, str]:
                path = Path(out_dir)
                path.mkdir(parents=True, exist_ok=True)
                for name in (
                    "walk_forward_folds.csv",
                    "walk_forward_candidates.csv",
                    "walk_forward_summary.json",
                ):
                    (path / name).write_text("x", encoding="utf-8")
                return {
                    "folds_csv": str(path / "walk_forward_folds.csv"),
                    "candidates_csv": str(path / "walk_forward_candidates.csv"),
                    "summary_json": str(path / "walk_forward_summary.json"),
                }

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "wf"
            with patch.object(cli_main, "load_daily_panel", return_value=self.df), \
                 patch.object(
                     cli_main,
                     "run_walk_forward_search",
                     return_value=FakeWalkForwardResult(),
                 ) as search:
                rc = cli_main.main([
                    "--codes", "600000.SH",
                    "--strategy", "ema",
                    "--walk-forward",
                    "--train-window-days", "60",
                    "--oos-window-days", "20",
                    "--out-dir", str(out_dir),
                ])
                self.assertEqual(rc, 0)
                self.assertTrue((out_dir / "walk_forward_summary.json").exists())
                self.assertEqual(search.call_args.kwargs["train_window_days"], 60)
                self.assertEqual(search.call_args.kwargs["oos_window_days"], 20)

    def test_cli_rejects_fixed_split_with_walk_forward(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(cli_main, "load_daily_panel", return_value=self.df):
                with self.assertRaises(SystemExit):
                    cli_main.main([
                        "--codes", "600000.SH",
                        "--strategy", "ema",
                        "--walk-forward",
                        "--train-end", self.train_end,
                        "--oos-start", self.oos_start,
                        "--out-dir", str(tmp),
                    ])

    def test_continuous_walk_forward_carries_equity_across_non_overlapping_oos(self) -> None:
        result = run_walk_forward_search(
            self.df,
            strategy="ema",
            grid=self.grid,
            train_window_days=60,
            oos_window_days=20,
            step_days=20,
            min_train_days=10,
            min_train_trades=0,
            continuous_portfolio=True,
        )

        continuous = result.summary["continuous_portfolio"]
        self.assertTrue(continuous["enabled"])
        self.assertEqual(continuous["state_carried_folds"], result.summary["fold_count"])
        self.assertIsNotNone(result.equity_curve)
        self.assertFalse(result.equity_curve.empty)
        self.assertTrue(result.equity_curve["date"].is_monotonic_increasing)
        self.assertEqual(result.equity_curve["date"].nunique(), len(result.equity_curve))

        folds = result.folds.sort_values("fold")
        for previous, current in zip(folds.itertuples(), folds.iloc[1:].itertuples()):
            self.assertAlmostEqual(
                float(previous.fold_end_equity),
                float(current.fold_start_equity),
                places=8,
            )
            self.assertTrue(bool(current.state_carried))

        with tempfile.TemporaryDirectory() as tmp:
            paths = result.save(tmp)
            self.assertTrue((Path(tmp) / "walk_forward_equity_curve.csv").exists())
            self.assertIn("equity_curve_csv", paths)

    def test_continuous_walk_forward_rejects_overlapping_oos(self) -> None:
        with self.assertRaises(ValueError):
            run_walk_forward_search(
                self.df,
                strategy="ema",
                grid=self.grid,
                train_window_days=60,
                oos_window_days=20,
                step_days=10,
                min_train_days=10,
                min_train_trades=0,
                continuous_portfolio=True,
            )

    def test_engine_carries_pending_exit_and_equity_across_segments(self) -> None:
        df = generate_synthetic_panel(
            n_codes=1, n_days=50, start_date="2024-01-02", seed=23
        )
        dates = sorted(df["trade_date"].astype(str).unique().tolist())
        code = str(df["wind_code"].iloc[0])
        events = pd.DataFrame([
            {
                "code": code, "date": dates[25], "side": "entry",
                "strength": 1.0, "reason": "test_entry", "signal_price": None,
            },
            {
                "code": code, "date": dates[35], "side": "exit",
                "strength": 1.0, "reason": "test_exit", "signal_price": None,
            },
        ])
        common = {
            "df": df,
            "events": events,
            "initial_cash": 1_000_000.0,
            "liquidity": {
                "require_liquidity": True,
                "min_amount": 0.0,
                "use_volume_proxy": True,
                "amount_window": 20,
                "max_turnover": 100000.0,
            },
        }

        full = run_backtest(BacktestRequest(
            start=dates[25], end=dates[-1], **common,
        ))
        first = run_backtest(BacktestRequest(
            start=dates[25], end=dates[35], **common,
        ))
        carried_state = first.raw["final_state"]
        self.assertTrue(carried_state["pending_exits"])

        second = run_backtest(BacktestRequest(
            start=dates[36],
            end=dates[-1],
            initial_state=carried_state,
            **common,
        ))

        self.assertAlmostEqual(
            float(full.equity.iloc[-1]["equity"]),
            float(second.equity.iloc[-1]["equity"]),
            places=6,
        )
        self.assertEqual(len(first.trades) + len(second.trades), len(full.trades))
        split_trades = pd.concat([first.trades, second.trades], ignore_index=True)
        self.assertAlmostEqual(
            float(full.trades["net_pnl"].sum()),
            float(split_trades["net_pnl"].sum()),
            places=6,
        )


if __name__ == "__main__":
    unittest.main()
