#!/usr/bin/env python3
"""可复现回测与缠论事件研究主入口。

用法：
    python run_all.py --smoke            # 小样本 smoke test（默认 150 只 / 2024 起）
    python run_all.py --full             # 全量（需数据面板或只读 SQLite；耗时较长）
    python run_all.py --full --no-grid   # 跳过缠论参数网格
    python run_all.py --full --strategies ema,macd

不联网、不写源 SQLite、不 git commit/push、不自动下单。
"""

from __future__ import annotations

import argparse
import gc
import logging
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from bt.config import Config, market_of, board_of
from bt.data import load_panel, add_liquidity, build_internal_benchmark, master_lookup
from bt.engine import run_portfolio, build_market_index
from bt.strategies import REGISTRY, run_strategy
from bt.metrics import (equity_metrics, annual_returns, drawdown_series,
                        market_breakdown, excess_vs_benchmark)
from bt import chanlun as cl
from bt import report as rep

LOG = logging.getLogger("run_all")


def setup_logging(log_dir: Path, smoke: bool):
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = log_dir / f"run_{'smoke' if smoke else 'full'}_{ts}.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler()],
    )
    return path


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=None)
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--full", action="store_true")
    p.add_argument("--no-grid", action="store_true")
    p.add_argument("--strategies", default=None, help="逗号分隔的策略名")
    p.add_argument("--limit-codes", type=int, default=None)
    p.add_argument("--out-root", default=None, help="覆盖产物根目录（分段跑用）")
    p.add_argument("--no-common", action="store_true", help="跳过常用策略，只跑缠论")
    p.add_argument("--no-chanlun", action="store_true", help="跳过缠论，只跑常用策略")
    p.add_argument("--segments", default=None, help="逗号分隔，只跑指定段 train/oos/full")
    p.add_argument("--reuse-chan-raw", action="store_true",
                    help="复用 out-root 下已生成的 chanlun_signals_raw.csv，跳过引擎重算")
    return p.parse_args()


def _reject_detail_dir(out_results: Path) -> Path:
    d = out_results / "rejects_detail"
    d.mkdir(parents=True, exist_ok=True)
    return d


def stream_rejects(rj: pd.DataFrame, out_results: Path, seg: str, sc: str,
                   agg_rows: list) -> None:
    """拒单明细按“情景”流式写盘（每文件一个情景），仅把聚合计数留在内存。

    全量拒单可达数百万行（ema 388 万行/342MB），跨情景 concat 到一个
    DataFrame 再一次性 to_csv 会触发 cgroup OOM（rc=137）。明细不丢弃，
    完整保留在 rejects_detail/<seg>_<sc>.csv；内存只保留 reason 计数。
    """
    if rj is None or rj.empty:
        return
    rj = rj.copy()
    rj["segment"] = seg
    rj["scenario"] = sc
    rj.to_csv(_reject_detail_dir(out_results) / f"{seg}_{sc}.csv",
              index=False, encoding="utf-8-sig")
    g = (rj.groupby(["strategy", "segment", "scenario", "reason"], dropna=False)
          .size().reset_index(name="n"))
    agg_rows.append(g)


def add_strength_bucket(events: pd.DataFrame) -> pd.DataFrame:
    if events.empty:
        return events
    bins = [-0.01, 0.5, 0.7, 0.85, 1.01]
    labels = ["<=0.5", "0.5-0.7", "0.7-0.85", ">0.85"]
    events = events.copy()
    events["strength_bucket"] = pd.cut(events["strength"], bins=bins, labels=labels)
    return events


def run_common_strategies(cfg, panel, bars, idx_of, lookup, bench,
                          segments, scenarios, smoke: bool, out_results: Path):
    """运行全部常用策略 × 样本段 × 费用情景。"""
    metrics_rows = []
    equity_long = []
    daily_returns = []
    trades_all = []
    reject_agg = []
    annual_all = []
    market_all = []
    drawdown_all = []
    signal_summary = []

    enabled = cfg.strategies
    only = enabled.get("only")
    jobs = []  # (job_label, reg_name, params, risk_override)
    for reg_name in REGISTRY.keys():
        if only and reg_name not in only:
            continue
        conf = enabled.get(reg_name, {}) if isinstance(enabled.get(reg_name), dict) else {}
        variants = conf.get("variants")
        if not variants:
            variants = [{"name": reg_name, "params": {}}]
        for v in variants:
            jobs.append((v.get("name", reg_name), reg_name,
                         v.get("params", {}), v.get("risk_override", {})))

    for name, reg_name, params, risk_override in jobs:
        t0 = time.time()
        spec = REGISTRY[reg_name]
        risk = dict(spec["risk"])
        risk.update(risk_override)

        # 生成每只股票信号
        ev_parts = []
        n_codes_with_liq = 0
        for code in panel.codes():
            df = panel.get(code)
            if df is None or len(df) < 60:
                continue
            if bool(df.get("liquidity_ok", pd.Series(dtype=bool)).any()):
                n_codes_with_liq += 1
            try:
                ev, _ = run_strategy(reg_name, df, params)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("策略 %s 代码 %s 信号失败: %s", name, code, exc)
                continue
            if not ev.empty:
                ev["code"] = code
                ev_parts.append(ev)
        events = pd.concat(ev_parts, ignore_index=True) if ev_parts else pd.DataFrame(
            columns=["code", "date", "side", "strength", "reason"])
        LOG.info("策略 %s 信号 %d 条（%.1fs）", name, len(events), time.time() - t0)

        for seg_name, (s_start, s_end) in segments.items():
            seg_events = events
            if not events.empty:
                seg_events = events[(events["date"] >= s_start) &
                                    (events["date"] <= s_end)]
            for sc_name, costs in scenarios.items():
                gc.collect()  # 释放上一情景引擎内的事件桶/临时副本，压低峰值内存
                t1 = time.time()
                res = run_portfolio(
                    panel, bars, idx_of, seg_events, risk, costs,
                    cfg.portfolio, cfg.liquidity, lookup,
                    start=s_start, end=s_end, strategy_name=name,
                    scenario=sc_name, signal_source="strategy")
                eq = res["equity"]
                tr = res["trades"]
                rj = res["rejects"]
                m = equity_metrics(eq, tr, float(cfg.portfolio.get("initial_cash", 1e7)),
                                    f"{name}/{seg_name}/{sc_name}")
                ex = excess_vs_benchmark(eq, bench[(bench["date"] >= s_start) &
                                                  (bench["date"] <= s_end)])
                m.update(ex)
                m.update({
                    "strategy": name, "segment": seg_name, "scenario": sc_name,
                    "n_codes_loaded": len(panel.codes()),
                    "n_codes_liquidity_any": n_codes_with_liq,
                    "n_signals": int(len(seg_events)),
                    **{f"out_{k}": v for k, v in res["outcomes"].items()},
                    "runtime_sec": round(time.time() - t1, 1),
                })
                metrics_rows.append(m)

                if not eq.empty:
                    e = eq.copy()
                    e["strategy"] = name
                    e["segment"] = seg_name
                    e["scenario"] = sc_name
                    b = bench[["date", "bench_ret", "bench_equity"]]
                    e = e.merge(b, on="date", how="left")
                    e["bench_ret"] = e["bench_ret"].fillna(0.0)
                    e["bench_equity"] = e["bench_equity"].ffill()
                    equity_long.append(e)
                    dr = e[["date", "daily_return", "bench_ret"]].copy()
                    dr["strategy"] = name
                    dr["segment"] = seg_name
                    dr["scenario"] = sc_name
                    daily_returns.append(dr)

                if not tr.empty:
                    tr = tr.copy()
                    tr["segment"] = seg_name
                    trades_all.append(tr)
                # 拒单明细按情景落盘，内存仅留聚合（避免数百万行 concat OOM）
                stream_rejects(rj, out_results, seg_name, sc_name, reject_agg)

                ann = annual_returns(eq)
                if not ann.empty:
                    ann["strategy"] = name
                    ann["segment"] = seg_name
                    ann["scenario"] = sc_name
                    annual_all.append(ann)

                mk = market_breakdown(tr)
                if not mk.empty:
                    mk["strategy"] = name
                    mk["segment"] = seg_name
                    mk["scenario"] = sc_name
                    market_all.append(mk)

                dd = drawdown_series(eq)
                if not dd.empty:
                    dd["strategy"] = name
                    dd["segment"] = seg_name
                    dd["scenario"] = sc_name
                    drawdown_all.append(dd)

                LOG.info("  %s/%s/%s: 交易%d 年化%.3f 回撤%.3f（%.1fs）",
                         name, seg_name, sc_name, m.get("n_trades", 0),
                         m.get("annual_return") or 0, m.get("max_drawdown") or 0,
                         time.time() - t1)

                # 每个情景跑完立即落盘检查点，OOM/中断时已完成情景不丢
                if metrics_rows:
                    pd.DataFrame(metrics_rows).to_csv(
                        out_results / "checkpoint_metrics.csv", index=False,
                        encoding="utf-8-sig")

        # 信号级汇总
        if not events.empty:
            sig = events.groupby(["side", "reason"]).size().reset_index(name="n")
            sig["strategy"] = name
            signal_summary.append(sig)
        gc.collect()  # 释放本策略全量信号 DataFrame，再进入下一策略

        # 增量检查点：每个策略跑完立即落盘，防止进程中断丢失已完成指标
        if metrics_rows:
            pd.DataFrame(metrics_rows).to_csv(
                out_results / "checkpoint_metrics.csv", index=False, encoding="utf-8-sig")
        if annual_all:
            pd.concat(annual_all, ignore_index=True).to_csv(
                out_results / "checkpoint_annual.csv", index=False, encoding="utf-8-sig")
        if trades_all:
            pd.concat(trades_all, ignore_index=True).to_csv(
                out_results / "checkpoint_trades.csv", index=False, encoding="utf-8-sig")
        # 小表也逐策略 checkpoint，中断后图表/分市场/回撤不丢
        for fname, parts in [
            ("checkpoint_equity.csv", equity_long),
            ("checkpoint_daily_returns.csv", daily_returns),
            ("checkpoint_market.csv", market_all),
            ("checkpoint_drawdown.csv", drawdown_all),
        ]:
            if parts:
                pd.concat(parts, ignore_index=True).to_csv(
                    out_results / fname, index=False, encoding="utf-8-sig")
        if reject_agg:
            pd.concat(reject_agg, ignore_index=True).to_csv(
                out_results / "order_rejects_summary.csv", index=False, encoding="utf-8-sig")

    reject_summary = (pd.concat(reject_agg, ignore_index=True)
                      if reject_agg else pd.DataFrame())
    out = {
        "metrics": pd.DataFrame(metrics_rows),
        "equity_long": pd.concat(equity_long, ignore_index=True) if equity_long else pd.DataFrame(),
        "daily_returns": pd.concat(daily_returns, ignore_index=True) if daily_returns else pd.DataFrame(),
        "trades": pd.concat(trades_all, ignore_index=True) if trades_all else pd.DataFrame(),
        "rejects": reject_summary,
        "annual": pd.concat(annual_all, ignore_index=True) if annual_all else pd.DataFrame(),
        "market": pd.concat(market_all, ignore_index=True) if market_all else pd.DataFrame(),
        "drawdown": pd.concat(drawdown_all, ignore_index=True) if drawdown_all else pd.DataFrame(),
        "signal_summary": pd.concat(signal_summary, ignore_index=True) if signal_summary else pd.DataFrame(),
    }
    return out


def run_chanlun(cfg, panel, bars, idx_of, lookup, bench, segments, scenarios,
                smoke: bool, do_grid: bool, out_results: Path):
    """缠论事件研究 + 保守组合回测 + 参数网格。"""
    ch_cfg = cfg.chanlun
    horizons = list(ch_cfg.get("event_horizons", [1, 5, 10, 20, 60]))
    params = ch_cfg.get("engine_params", {})

    # 1) 全样本引擎分析（可复用已落盘的原始信号，避免 ~880s 重算）
    t0 = time.time()
    raw_path = out_results / "chanlun_signals_raw.csv"
    if ch_cfg.get("reuse_raw") and raw_path.exists():
        raw = pd.read_csv(raw_path)
        LOG.info("复用缠论原始信号 %s（%d 行，%.1fs）",
                 raw_path.name, len(raw), time.time() - t0)
    else:
        sig_rows = []
        codes = panel.codes()
        for i, code in enumerate(codes):
            df = panel.get(code)
            if df is None or len(df) < 80:
                continue
            try:
                sig_rows.extend(cl.analyze_code(
                    code, df, params,
                    causal_confirm=bool(ch_cfg.get("causal_confirm", True)),
                    confirm_window=int(ch_cfg.get("confirm_window", 120))))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("缠论 %s 失败: %s", code, exc)
            if (i + 1) % 500 == 0:
                LOG.info("缠论分析进度 %d/%d", i + 1, len(codes))
        raw = pd.DataFrame(sig_rows)
        LOG.info("缠论分析完成：%d 信号，耗时 %.1fs", len(raw), time.time() - t0)
        rep.save_csv(raw, out_results / "chanlun_signals_raw.csv")

    if raw.empty:
        return {"events": pd.DataFrame(), "stats": pd.DataFrame(),
                "grid": pd.DataFrame(), "portfolio_metrics": pd.DataFrame(),
                "trades": pd.DataFrame()}

    # 2) 事件研究（远期收益 + 基准比较）
    events = cl.build_event_study(panel, raw, horizons, lookup)
    events = add_strength_bucket(events)
    train_end = cfg.data.get("train_end")
    oos_start = cfg.data.get("oos_start")
    events["sample"] = np.where(
        events["confirm_date"] <= train_end, "train",
        np.where(events["confirm_date"] >= oos_start, "oos", "between"))
    rep.save_csv(events, out_results / "chanlun_events.csv")

    group_specs = [
        ("kind", ["kind"]),
        ("kind_year", ["kind", "year"]),
        ("kind_market", ["kind", "market"]),
        ("kind_board", ["kind", "board"]),
        ("kind_liquidity", ["kind", "liquidity_status"]),
        ("kind_sample", ["kind", "sample"]),
        ("kind_strength", ["kind", "strength_bucket"]),
    ]
    stats_parts = []
    for gname, cols in group_specs:
        st = cl.aggregate_event_stats(events, horizons, cols)
        if not st.empty:
            st["group_by"] = gname
            stats_parts.append(st)
    stats = pd.concat(stats_parts, ignore_index=True) if stats_parts else pd.DataFrame()
    rep.save_csv(stats, out_results / "chanlun_event_stats.csv")

    # 确认延迟分布
    lag = events.groupby("kind")["confirm_lag_bars"].describe(
        percentiles=[0.25, 0.5, 0.75]).reset_index()
    rep.save_csv(lag, out_results / "chanlun_confirmation_lag.csv")

    # 3) 保守组合回测（已确认信号；sell1/sell2 + 趋势破坏/止损/超时）
    port_events = cl.to_portfolio_events(events)
    risk = dict(ch_cfg.get("risk", {}))
    metrics_rows, equity_long, trades_all, annual_all, market_all, dd_all = \
        [], [], [], [], [], []
    reject_agg = []
    for seg_name, (s_start, s_end) in segments.items():
        seg_ev = port_events
        if not seg_ev.empty:
            seg_ev = seg_ev[(seg_ev["date"] >= s_start) & (seg_ev["date"] <= s_end)]
        for sc_name, costs in scenarios.items():
            gc.collect()
            res = run_portfolio(
                panel, bars, idx_of, seg_ev, risk, costs,
                cfg.portfolio, cfg.liquidity, lookup,
                start=s_start, end=s_end, strategy_name="chanlun",
                scenario=sc_name, signal_source="chanlun")
            eq, tr, rj = res["equity"], res["trades"], res["rejects"]
            m = equity_metrics(eq, tr, float(cfg.portfolio.get("initial_cash", 1e7)),
                               f"chanlun/{seg_name}/{sc_name}")
            ex = excess_vs_benchmark(eq, bench[(bench["date"] >= s_start) &
                                              (bench["date"] <= s_end)])
            m.update(ex)
            m.update({"strategy": "chanlun", "segment": seg_name,
                     "scenario": sc_name, "n_signals": int(len(seg_ev)),
                     **{f"out_{k}": v for k, v in res["outcomes"].items()}})
            metrics_rows.append(m)
            if not eq.empty:
                e = eq.copy()
                e["strategy"] = "chanlun"; e["segment"] = seg_name; e["scenario"] = sc_name
                e = e.merge(bench[["date", "bench_ret", "bench_equity"]], on="date", how="left")
                equity_long.append(e)
            if not tr.empty:
                tr = tr.copy(); tr["segment"] = seg_name; trades_all.append(tr)
            stream_rejects(rj, out_results, seg_name, sc_name, reject_agg)
            ann = annual_returns(eq)
            if not ann.empty:
                ann["strategy"] = "chanlun"; ann["segment"] = seg_name
                ann["scenario"] = sc_name; annual_all.append(ann)
            mk = market_breakdown(tr)
            if not mk.empty:
                mk["strategy"] = "chanlun"; mk["segment"] = seg_name
                mk["scenario"] = sc_name; market_all.append(mk)
            dds = drawdown_series(eq)
            if not dds.empty:
                dds["strategy"] = "chanlun"; dds["segment"] = seg_name
                dds["scenario"] = sc_name; dd_all.append(dds)

    port_metrics = pd.DataFrame(metrics_rows)
    rep.save_csv(port_metrics, out_results / "chanlun_portfolio_metrics.csv")
    if trades_all:
        rep.save_csv(pd.concat(trades_all, ignore_index=True),
                     out_results / "chanlun_trades.csv")
    if reject_agg:
        rep.save_csv(pd.concat(reject_agg, ignore_index=True),
                     out_results / "chanlun_rejects.csv")

    # 4) 参数网格（仅全量模式；smoke 跳过）
    grid = pd.DataFrame()
    grid_meta = {}
    if do_grid and not smoke and ch_cfg.get("run_grid", True):
        grid_cfg = ch_cfg.get("grid", {})
        subset = int(ch_cfg.get("grid_codes", 300))
        grid, grid_meta = cl.run_param_grid(
            panel, lookup, grid_cfg, horizons, code_subset=subset,
            progress=lambda i, n, p, el: LOG.info("网格 %d/%d %s %.1fs", i, n, p, el))
        rep.save_csv(grid, out_results / "chanlun_param_grid.csv")
        rep.save_json(grid_meta, out_results / "chanlun_grid_meta.json")

    return {
        "events": events, "stats": stats, "lag": lag, "grid": grid,
        "grid_meta": grid_meta, "portfolio_metrics": port_metrics,
        "equity": pd.concat(equity_long, ignore_index=True) if equity_long else pd.DataFrame(),
        "trades": pd.concat(trades_all, ignore_index=True) if trades_all else pd.DataFrame(),
        "annual": pd.concat(annual_all, ignore_index=True) if annual_all else pd.DataFrame(),
        "market": pd.concat(market_all, ignore_index=True) if market_all else pd.DataFrame(),
        "drawdown": pd.concat(dd_all, ignore_index=True) if dd_all else pd.DataFrame(),
    }


def chanlun_conclusion(events: pd.DataFrame, port_metrics: pd.DataFrame,
                       grid: pd.DataFrame, smoke: bool) -> str:
    """三选一证据化结论：值得继续实验 / 需改进后再评估 / 不建议作为主策略。"""
    if events is None or events.empty:
        return "需改进后再评估：本次未产生可确认缠论信号，无法判断有效性（smoke 小样本更不能外推）。"
    oos = pd.DataFrame()
    if port_metrics is not None and not port_metrics.empty:
        oos = port_metrics[(port_metrics["segment"] == "oos") &
                           (port_metrics["scenario"] == "base")]
    med20 = np.nan
    win20 = np.nan
    if "fwd_close_20" in events:
        x = events["fwd_close_20"].dropna()
        med20 = x.median() if len(x) else np.nan
        win20 = (x > 0).mean() if len(x) else np.nan
    n_conf = int(events["confirmed"].sum()) if "confirmed" in events else len(events)
    lag_med = events["confirm_lag_bars"].median() if "confirm_lag_bars" in events else np.nan

    ann = float(oos["annual_return"].iloc[0]) if not oos.empty and "annual_return" in oos and oos["annual_return"].notna().any() else np.nan
    mdd = float(oos["max_drawdown"].iloc[0]) if not oos.empty and "max_drawdown" in oos and oos["max_drawdown"].notna().any() else np.nan
    sharpe = float(oos["sharpe_rf0"].iloc[0]) if not oos.empty and "sharpe_rf0" in oos and oos["sharpe_rf0"].notna().any() else np.nan
    ntr = int(oos["n_trades"].iloc[0]) if not oos.empty and "n_trades" in oos else 0

    grid_note = ""
    if grid is not None and not grid.empty and "median_20d" in grid:
        spread = grid["median_20d"].dropna().std()
        grid_note = f"参数网格 20 日收益中位数离散度 {spread:.4f}（越大越不稳定）。"

    # 规则化判定（仅用于生成可追溯的初稿，非投资建议）
    positive_event = (not np.isnan(med20)) and med20 > 0.005 and (win20 or 0) > 0.52
    good_port = (not np.isnan(ann)) and ann > 0 and (not np.isnan(sharpe)) and sharpe > 0.5 \
        and (np.isnan(mdd) or mdd > -0.30) and ntr >= 30
    bad_port = (not np.isnan(ann)) and (ann < 0 or (not np.isnan(mdd) and mdd < -0.40))

    if smoke:
        decision = "需改进后再评估（smoke 小样本，仅验证流程，不构成全量结论）"
    elif good_port and positive_event and n_conf >= 200 and (np.isnan(lag_med) or lag_med <= 15):
        decision = "值得继续实验"
    elif bad_port or (not positive_event and ntr >= 30):
        decision = "不建议作为主策略"
    else:
        decision = "需改进后再评估"

    return (f"结论：**{decision}**。\n"
            f"- 样本外（2025-01~2026-12）基准费用：年化 {ann:.4f}，最大回撤 {mdd:.4f}，"
            f"夏普(rf=0) {sharpe:.3f}，成交 {ntr} 笔。\n"
            f"- 事件研究：已确认信号 {n_conf} 个，确认后 20 日收盘收益中位数 {med20:.4f}，"
            f"胜率 {win20:.3f}；确认延迟中位数 {lag_med} 个交易日。\n"
            f"- 容量/成本：信号数量与换手、滑点佣金后表现需结合全量结果；"
            f"{grid_note}\n"
            "- 缠论一类点依赖反向笔确认，端点日成交存在未来函数；"
            "本结论基于确认后可执行口径，且未计入真实涨跌停/停牌/退市偏差。")


def sync_code_to_artifacts(art_root: Path):
    dst_scripts = art_root / "scripts"
    dst_scripts.mkdir(parents=True, exist_ok=True)
    src_root = Path(__file__).resolve().parent
    for item in ["run_all.py", "requirements.txt", "README.md", "config.json"]:
        src = src_root / item
        if src.exists():
            shutil.copy2(src, dst_scripts / item)
    bt_dst = dst_scripts / "bt"
    if bt_dst.exists():
        shutil.rmtree(bt_dst)
    shutil.copytree(src_root / "bt", bt_dst)
    tests_src = src_root / "tests"
    if tests_src.exists():
        tests_dst = dst_scripts / "tests"
        if tests_dst.exists():
            shutil.rmtree(tests_dst)
        shutil.copytree(tests_src, tests_dst)


def main():
    args = parse_args()
    smoke = args.smoke or not args.full
    cfg = Config.load(args.config)
    if args.limit_codes:
        cfg.raw.setdefault("data", {})["smoke_codes"] = args.limit_codes
    if args.out_root:
        cfg.raw.setdefault("output", {})["artifacts_root"] = args.out_root
    if args.reuse_chan_raw:
        cfg.raw.setdefault("chanlun", {})["reuse_raw"] = True
    art = cfg.artifacts_root
    if smoke:
        results_dir = art / "results" / "smoke"
        charts_dir = art / "charts" / "smoke"
        report_name = "strategy_report_smoke"
    else:
        results_dir = art / "results"
        charts_dir = art / "charts"
        report_name = "strategy_report"
    logs_dir = art / "logs"
    results_dir.mkdir(parents=True, exist_ok=True)
    charts_dir.mkdir(parents=True, exist_ok=True)
    log_path = setup_logging(logs_dir, smoke)

    LOG.info("启动 run_all smoke=%s config=%s", smoke, cfg.path)
    t_start = time.time()

    # smoke 时把样本起点切到 smoke_start，使分段/报告与裁剪后的面板一致
    if smoke:
        cfg.raw.setdefault("data", {})["start_date"] = cfg.data.get(
            "smoke_start_date", cfg.data.get("start_date"))

    # 数据
    panel = load_panel(cfg, smoke=smoke)
    LOG.info("数据：%s", panel.quality)
    for key in list(panel.series.keys()):
        panel.series[key] = add_liquidity(panel.series[key], cfg.liquidity)
    lookup = master_lookup(panel)
    bench = build_internal_benchmark(panel, cfg.liquidity)
    rep.save_csv(bench, results_dir / "internal_benchmark.csv")
    rep.save_json(panel.quality, results_dir / "data_quality_summary.json")

    bars, idx_of = build_market_index(panel)

    train_end = cfg.data.get("train_end")
    oos_start = cfg.data.get("oos_start")
    oos_end = cfg.data.get("oos_end")
    data_start = cfg.data.get("start_date")
    data_end = cfg.data.get("end_date")
    segments = {
        "train": (data_start, train_end),
        "oos": (oos_start, oos_end),
        "full": (data_start, data_end),
    }
    if args.segments:
        keep = {s.strip() for s in args.segments.split(",") if s.strip()}
        segments = {k: v for k, v in segments.items() if k in keep}
        LOG.info("分段过滤：仅跑 %s", list(segments.keys()))
    scenarios = cfg.costs
    # smoke 也跑 base/low/zero 三档，验证零费用与最小佣金=0 逻辑

    empty_common = {
        "metrics": pd.DataFrame(), "equity_long": pd.DataFrame(),
        "daily_returns": pd.DataFrame(), "trades": pd.DataFrame(),
        "rejects": pd.DataFrame(), "annual": pd.DataFrame(),
        "market": pd.DataFrame(), "drawdown": pd.DataFrame(),
        "signal_summary": pd.DataFrame(),
    }
    if args.no_common:
        common = empty_common
    else:
        # 常用策略
        if args.strategies:
            cfg.raw.setdefault("strategies", {})["only"] = args.strategies.split(",")
        common = run_common_strategies(
            cfg, panel, bars, idx_of, lookup, bench, segments, scenarios,
            smoke, results_dir)

        # 落盘常用策略结果
        rep.save_csv(common["metrics"], results_dir / "strategy_metrics.csv")
        rep.save_csv(common["equity_long"], results_dir / "daily_equity.csv")
        rep.save_csv(common["daily_returns"], results_dir / "daily_returns.csv")
        rep.save_csv(common["trades"], results_dir / "trades.csv")
        rep.save_csv(common["rejects"], results_dir / "order_rejects.csv")
        rep.save_csv(common["annual"], results_dir / "annual_returns.csv")
        rep.save_csv(common["market"], results_dir / "market_breakdown.csv")
        rep.save_csv(common["drawdown"], results_dir / "drawdowns.csv")
        rep.save_csv(common["signal_summary"], results_dir / "signal_summary.csv")

    # 缠论
    do_grid = not args.no_grid
    if args.no_chanlun:
        chan = {
            "events": pd.DataFrame(), "stats": pd.DataFrame(), "lag": pd.DataFrame(),
            "grid": pd.DataFrame(), "grid_meta": {}, "portfolio_metrics": pd.DataFrame(),
            "equity": pd.DataFrame(), "trades": pd.DataFrame(), "annual": pd.DataFrame(),
            "market": pd.DataFrame(), "drawdown": pd.DataFrame(),
        }
    else:
        chan = run_chanlun(
            cfg, panel, bars, idx_of, lookup, bench, segments, scenarios,
            smoke, do_grid, results_dir)

    if args.no_common or args.no_chanlun:
        LOG.info("分段模式（no_common=%s no_chanlun=%s），仅落盘本分片结果，跳过汇总报表。",
                 args.no_common, args.no_chanlun)
        print("=== SEGMENT DONE ===")
        return

    # 图表
    charts = {}
    charts["equity"] = rep.chart_equity_curves(
        common["equity_long"], bench, charts_dir / "equity_curves.png", "full")
    charts["drawdown"] = rep.chart_drawdowns(
        common["equity_long"], charts_dir / "drawdowns.png", "full")
    charts["annual"] = rep.chart_annual(
        common["annual"], charts_dir / "annual_returns.png")
    charts["metrics"] = rep.chart_metrics_compare(
        common["metrics"], charts_dir / "metrics_compare.png", "oos")
    if not chan["events"].empty:
        charts["chanlun_fwd"] = rep.chart_chanlun_forward(
            chan["events"], charts_dir / "chanlun_forward_dist.png", 20)

    # 汇总 markdown/html
    summary = {
        "mode": "smoke" if smoke else "full",
        "smoke": smoke,
        "data_source": panel.source,
        "date_min": panel.quality.get("date_min"),
        "date_max": panel.quality.get("date_max"),
        "n_codes": panel.quality.get("n_codes"),
        "n_rows": panel.quality.get("rows"),
        "train_range": f"{data_start}~{train_end}",
        "oos_range": f"{oos_start}~{oos_end}",
        "runtime_sec": round(time.time() - t_start, 1),
        "log_file": str(log_path),
    }
    limitations = [
        "无真实指数基准；内部基准为“合格标的等权日收益”，不是沪深300/中证全指。",
        "无退市股历史、无停牌/涨跌停/公司事件标志；涨跌停为按板块/ST 的近似阈值"
        "（主板约9.8%、创业板/科创板约19.8%、北交所约29.8%、ST约4.9%），"
        "未考虑历史规则变更与精确涨停价，不能保证成交。",
        "Sina 不复权（adjustment_type=2）行缺少 amount/turnover/avg_price；"
        "默认主口径仅用 Wind 前复权（adjustment_type=0），Sina 仅以 volume*close 代理流动性并单独标记，"
        "禁止与前复权价格拼接。",
        "样本仅约4.5年（2022-06~2026-12），样本外约2年；参数选择只能在训练段完成或使用固定常见参数，"
        "样本外不调参，仍需警惕过拟合与 regime 变化。",
        "费用为默认假设：买入佣金0.025%、卖出0.025%+印花税0.05%、双边滑点0.05%、最小佣金5元；"
        "印花税历史税率变化（如2023-08-28前为0.1%）未逐日建模，零成本/低成本情景仅为敏感性。",
        "组合为事件驱动：入场分配、出场清仓，持仓期间不按漂移强制再平衡；"
        "单票目标5%权益、最多20持仓、100股整数手、不杠杆不做空；"
        "现金留存与持仓漂移会使实际权重偏离5%。",
        "止损/止盈/移动止盈按日内 high/low 触发的保守假设成交，跳空、一字板、停牌可能无法成交；"
        "无止损策略（EMA/MACD）的回撤风险完全由出场信号承担。",
        "缠论信号端点为背驰笔分型，必须等待反向笔/分型确认；事件研究主口径为确认日收盘至未来N日收盘，"
        "组合在确认次日开盘成交；确认延迟与未来函数风险已单独统计。",
        "本框架仅用于研究，不构成投资建议；不自动下单、不写源数据库、不联网。",
    ]
    conclusion = chanlun_conclusion(
        chan["events"], chan["portfolio_metrics"], chan["grid"], smoke)

    # 合并缠论组合指标进总指标表
    if not chan["portfolio_metrics"].empty:
        all_metrics = pd.concat([common["metrics"], chan["portfolio_metrics"]],
                               ignore_index=True)
        rep.save_csv(all_metrics, results_dir / "strategy_metrics_all.csv")
    else:
        all_metrics = common["metrics"]

    rep.write_markdown(
        summary, all_metrics, common["annual"], chan["stats"],
        chan["events"], chan["grid"],
        results_dir / f"{report_name}.md", limitations, conclusion)
    rep.write_html(
        summary, all_metrics, common["annual"], common["market"],
        chan["stats"], chan["grid"], charts,
        results_dir / f"{report_name}.html", limitations, conclusion,
        common["trades"])

    sync_code_to_artifacts(art)
    LOG.info("完成，耗时 %.1fs；产物目录 %s", time.time() - t_start, results_dir)
    print("\n=== SUMMARY ===")
    print(pd.DataFrame([summary]).to_string(index=False))
    print("结论：", conclusion.split("\n")[0])


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        logging.exception("run_all 失败")
        raise
