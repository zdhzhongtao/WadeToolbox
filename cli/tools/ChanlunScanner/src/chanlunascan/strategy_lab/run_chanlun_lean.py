#!/usr/bin/env python3
"""内存精简版缠论事件研究+组合：跳过 build_event_study 里的全市场基准拼接，
直接逐信号算远期收益，再复用 run_all.run_chanlun 的组合/落盘/结论逻辑。

用法：python3 run_chanlun_lean.py
"""
from __future__ import annotations

import gc
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bt.config import Config, market_of, board_of  # noqa: E402
from bt.data import load_panel, add_liquidity, build_internal_benchmark, master_lookup  # noqa: E402
from bt.engine import build_market_index  # noqa: E402
from bt import chanlun as cl  # noqa: E402
import run_all as ra  # noqa: E402

OUT_ROOT = Path("/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231/runs/chanlun")
RESULTS = OUT_ROOT / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


def lean_build_event_study(panel, all_signals: pd.DataFrame, horizons: list[int],
                           master_lookup: dict) -> pd.DataFrame:
    """逐信号算确认日后远期收益；不构建全市场等权基准（省内存），
    excess 列缺失，统计与结论只使用原始远期收益。"""
    rows = []
    for _, s in all_signals.iterrows():
        code = s["code"]
        df = panel.series.get((code, panel.primary_adj))
        if df is None or not bool(s.get("confirmed")) or pd.isna(s.get("confirm_date")):
            continue
        fwd = cl._forward_returns(df, s["confirm_date"], horizons)
        raw_idx = df.index.get_loc(s["confirm_date"])
        end_idx = (df.index.get_loc(s["endpoint_date"])
                   if s.get("endpoint_date") in df.index else np.nan)
        lag_bars = (raw_idx - end_idx) if not pd.isna(end_idx) else np.nan
        meta = master_lookup.get(code, {}) or {}
        row = s.to_dict()
        row["confirm_lag_bars"] = lag_bars
        row["market"] = meta.get("exchange") or market_of(code)
        row["board"] = meta.get("board") or board_of(code)
        row["year"] = str(s["confirm_date"])[:4]
        row["liquidity_status"] = (
            df.loc[s["confirm_date"], "liq_status"]
            if "liq_status" in df.columns and s["confirm_date"] in df.index else "unknown")
        for h in horizons:
            row[f"fwd_close_{h}"] = fwd.get(h, {}).get("fwd_close", np.nan)
            row[f"fwd_open_{h}"] = fwd.get(h, {}).get("fwd_open_to_close", np.nan)
        rows.append(row)
    return pd.DataFrame(rows)


def main() -> None:
    cfg = Config.load(None)
    cfg.raw.setdefault("output", {})["artifacts_root"] = str(OUT_ROOT)
    smoke = False

    panel = load_panel(cfg, smoke=smoke)
    for key in list(panel.series.keys()):
        panel.series[key] = add_liquidity(panel.series[key], cfg.liquidity)
    lookup = master_lookup(panel)
    bench = build_internal_benchmark(panel, cfg.liquidity)
    bars, idx_of = build_market_index(panel)

    # 打补丁：用精简事件研究替换原实现
    cl.build_event_study = lean_build_event_study

    segments = {
        "train": (cfg.data.get("start_date"), cfg.data.get("train_end")),
        "oos": (cfg.data.get("oos_start"), cfg.data.get("oos_end")),
        "full": (cfg.data.get("start_date"), cfg.data.get("end_date")),
    }
    scenarios = cfg.costs

    result = ra.run_chanlun(
        cfg, panel, bars, idx_of, lookup, bench, segments, scenarios,
        smoke, do_grid=False, out_results=RESULTS)

    print("\n===== 缠论结论 =====")
    print(ra.chanlun_conclusion(result["events"], result["portfolio_metrics"],
                                pd.DataFrame(), False))
    print("\nLEAN DONE ->", RESULTS)


if __name__ == "__main__":
    main()
