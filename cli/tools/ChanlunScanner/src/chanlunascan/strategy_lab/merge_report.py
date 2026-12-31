#!/usr/bin/env python3
"""合并分段全量回测结果，生成根目录 CSV / 图表 / Markdown / HTML 报告。

分段目录（artifacts/.../runs/<group>/results/）：
- 单进程全段：ema, donchian, rsi（strategy_metrics 含 train/oos/full）
- 拆分进程：macd_train / macd_oos / macd_full、pullback_train / pullback_oos / pullback_full
- 缠论后处理：chanlun（events/event_stats/lag/portfolio/trades/rejects）

失败/不完整段：回退 checkpoint_*.csv，并在 completion_manifest.json 与报告中显式标注，
绝不把 checkpoint 数字包装成最终全量结论。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bt import report as rep  # noqa: E402
from run_all import chanlun_conclusion  # noqa: E402

ART = Path("/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231")
RUNS = ART / "runs"
OUT = ART / "results"
CHARTS = OUT / "charts"
CHARTS.mkdir(parents=True, exist_ok=True)

# 顺序即报告展示顺序
COMMON_GROUPS = [
    "ema", "donchian", "rsi",
    "macd_train", "macd_oos", "macd_full",
    "pullback_train", "pullback_oos", "pullback_full",
]
# 旧的未拆分失败组仅用于审计，不参与合并（其数字被拆分重跑取代）
LEGACY_FAILED = ["macd", "pullback"]

SEG_FILES = {
    "metrics": ["strategy_metrics.csv", "checkpoint_metrics.csv"],
    "annual": ["annual_returns.csv", "checkpoint_annual.csv"],
    "equity": ["daily_equity.csv", "checkpoint_equity.csv"],
    "trades": ["trades.csv", "checkpoint_trades.csv"],
    "market": ["market_breakdown.csv"],
    "daily_returns": ["daily_returns.csv", "checkpoint_daily_returns.csv"],
    "drawdown": ["drawdowns.csv", "checkpoint_drawdown.csv"],
    "signal_summary": ["signal_summary.csv"],
}


def _read_first(group_dir: Path, candidates: list[str]) -> tuple[pd.DataFrame, str | None]:
    for fname in candidates:
        p = group_dir / fname
        if p.exists() and p.stat().st_size > 0:
            try:
                df = pd.read_csv(p)
                if not df.empty:
                    return df, fname
            except Exception as exc:  # noqa: BLE001
                print(f"WARN 读取 {p}: {exc}")
    return pd.DataFrame(), None


def aggregate_rejects(group_dir: Path) -> pd.DataFrame:
    """拒单聚合：优先读流式汇总；旧组明细用分块 groupby，避免一次性读入数亿行。"""
    summary_p = group_dir / "order_rejects_summary.csv"
    if summary_p.exists():
        df = pd.read_csv(summary_p)
        if "n" not in df.columns:
            df = df.groupby(["strategy", "segment", "scenario", "reason"],
                            dropna=False).size().reset_index(name="n")
        return df
    detail_p = group_dir / "order_rejects.csv"
    if not detail_p.exists() or detail_p.stat().st_size == 0:
        return pd.DataFrame()
    needed = ["strategy", "segment", "scenario", "reason"]
    chunks = []
    try:
        reader = pd.read_csv(detail_p, usecols=lambda c: c in needed,
                             chunksize=200_000)
        for ch in reader:
            cols = [c for c in needed if c in ch.columns]
            if not cols:
                continue
            g = ch.groupby(cols, dropna=False).size().reset_index(name="n")
            chunks.append(g)
    except Exception as exc:  # noqa: BLE001
        print(f"WARN 分块聚合拒单失败 {detail_p}: {exc}")
        return pd.DataFrame()
    if not chunks:
        return pd.DataFrame()
    out = pd.concat(chunks, ignore_index=True)
    key = [c for c in needed if c in out.columns]
    return out.groupby(key, dropna=False)["n"].sum().reset_index()


def parse_console_span(group_dir: Path) -> float | None:
    """从 console.log 首末时间戳估算该组墙钟秒数（best-effort）。"""
    p = group_dir / "console.log"
    if not p.exists():
        return None
    ts = []
    pat = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
    try:
        with p.open(errors="ignore") as fh:
            for line in fh:
                m = pat.match(line)
                if m:
                    ts.append(datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
    except Exception:  # noqa: BLE001
        return None
    if len(ts) >= 2:
        return (ts[-1] - ts[0]).total_seconds()
    return None


def collect_common() -> tuple[dict[str, pd.DataFrame], pd.DataFrame, dict]:
    tables = {k: [] for k in SEG_FILES}
    rejects = []
    manifest = {}
    for g in COMMON_GROUPS:
        gdir = RUNS / g / "results"
        if not gdir.exists():
            manifest[g] = {"status": "missing", "files": {}}
            continue
        info = {"status": "ok", "files": {}, "rows": {}, "partial": False,
                "wall_seconds": parse_console_span(RUNS / g)}
        for key, cands in SEG_FILES.items():
            df, used = _read_first(gdir, cands)
            if not df.empty:
                df = df.copy()
                df["group"] = g
                tables[key].append(df)
                info["files"][key] = used
                info["rows"][key] = int(len(df))
                if used and used.startswith("checkpoint"):
                    info["partial"] = True
        rj = aggregate_rejects(gdir)
        if not rj.empty:
            rj = rj.copy()
            rj["group"] = g
            rejects.append(rj)
            info["files"]["rejects"] = "aggregated"
            info["rows"]["reject_summary"] = int(len(rj))
        metrics_used = info["files"].get("metrics", "")
        info["complete"] = (metrics_used == "strategy_metrics.csv")
        if not info["complete"]:
            info["status"] = "partial_or_failed"
        manifest[g] = info

    merged = {}
    for key, parts in tables.items():
        merged[key] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    rej_all = pd.concat(rejects, ignore_index=True) if rejects else pd.DataFrame()
    if not rej_all.empty:
        key = [c for c in ["strategy", "segment", "scenario", "reason"] if c in rej_all.columns]
        group_cols = key + (["group"] if "group" in rej_all.columns else [])
        rej_all = rej_all.groupby(group_cols, dropna=False)["n"].sum().reset_index()
    return merged, rej_all, manifest


def collect_chanlun() -> tuple[dict[str, pd.DataFrame], dict]:
    cdir = RUNS / "chanlun" / "results"
    files = {
        "events": "chanlun_events.csv",
        "stats": "chanlun_event_stats.csv",
        "lag": "chanlun_confirmation_lag.csv",
        "port": "chanlun_portfolio_metrics.csv",
        "trades": "chanlun_trades.csv",
        "rejects": "chanlun_rejects.csv",
        "grid": "chanlun_param_grid.csv",
    }
    out = {}
    info = {"files": {}, "rows": {}, "complete": False,
            "wall_seconds": parse_console_span(RUNS / "chanlun")}
    for key, fname in files.items():
        p = cdir / fname
        if p.exists() and p.stat().st_size > 0:
            df = pd.read_csv(p)
            out[key] = df
            info["files"][key] = fname
            info["rows"][key] = int(len(df))
        else:
            out[key] = pd.DataFrame()
    info["complete"] = "port" in info["files"] and "events" in info["files"]
    return out, info


def best_strategy_oos(metrics: pd.DataFrame) -> tuple[str, pd.DataFrame]:
    if metrics.empty:
        return "", pd.DataFrame()
    d = metrics[(metrics["segment"] == "oos") & (metrics["scenario"] == "base")].copy()
    if d.empty:
        return "", d
    d["_calmar"] = np.where(
        d["max_drawdown"].abs() > 1e-9,
        d["annual_return"] / d["max_drawdown"].abs(), np.nan)
    d = d.sort_values(["_calmar", "annual_return"], ascending=False, na_position="last")
    return str(d.iloc[0]["strategy"]), d


def runtime_summary(manifest: dict, chan_info: dict) -> str:
    parts = []
    total = 0.0
    for g, info in manifest.items():
        ws = info.get("wall_seconds")
        if ws:
            total += ws
            parts.append(f"{g} {ws/60:.1f} 分钟")
    if chan_info.get("wall_seconds"):
        total += chan_info["wall_seconds"]
        parts.append(f"chanlun 后处理 {chan_info['wall_seconds']/60:.1f} 分钟")
    driver = RUNS / "rerun_status.log"
    driver_span = None
    if driver.exists():
        starts, ends = [], []
        for line in driver.read_text(errors="ignore").splitlines():
            m = re.search(r"(\d{2}:\d{2}:\d{2})", line)
            if not m:
                continue
            t = datetime.strptime(m.group(1), "%H:%M:%S")
            if "DRIVER_START" in line:
                starts.append(t)
            if "DRIVER_ALL_DONE" in line:
                ends.append(t)
        if starts and ends:
            driver_span = (ends[-1] - starts[0]).total_seconds()
    if driver_span:
        return f"本次分段重跑驱动墙钟约 {driver_span/60:.1f} 分钟（" + "；".join(parts) + "）。"
    if total:
        return "各段 console 首末时间戳合计约 {:.1f} 分钟（{}）。".format(total/60, "；".join(parts))
    return "耗时见各 runs/<group>/console.log 与 rerun_status.log（未能自动汇总）。"


def main() -> None:
    tables, rejects, manifest = collect_common()
    chan, chan_info = collect_chanlun()

    metrics = tables["metrics"]
    annual = tables["annual"]
    equity = tables["equity"]
    trades = tables["trades"]
    market = tables["market"]
    daily_ret = tables["daily_returns"]
    drawdown = tables["drawdown"]
    signal_sum = tables["signal_summary"]

    rep.save_csv(metrics, OUT / "strategy_metrics.csv")
    rep.save_csv(metrics, OUT / "strategy_metrics_all.csv")
    rep.save_csv(annual, OUT / "annual_returns.csv")
    rep.save_csv(equity, OUT / "daily_equity.csv")
    rep.save_csv(trades, OUT / "trades.csv")
    rep.save_csv(market, OUT / "market_breakdown.csv")
    rep.save_csv(daily_ret, OUT / "daily_returns.csv")
    rep.save_csv(drawdown, OUT / "drawdowns.csv")
    rep.save_csv(signal_sum, OUT / "signal_summary.csv")
    rep.save_csv(rejects, OUT / "order_rejects_summary.csv")
    rep.save_csv(rejects, OUT / "order_rejects.csv")

    if not equity.empty and "segment" in equity.columns:
        rep.save_csv(equity[equity["segment"] == "full"], OUT / "daily_equity_full.csv")
    if not trades.empty and "segment" in trades.columns:
        rep.save_csv(trades[trades["segment"] == "full"], OUT / "trades_full.csv")

    for key, fname in {
        "events": "chanlun_events.csv",
        "stats": "chanlun_event_stats.csv",
        "lag": "chanlun_confirmation_lag.csv",
        "port": "chanlun_portfolio_metrics.csv",
        "trades": "chanlun_trades.csv",
        "rejects": "chanlun_rejects.csv",
        "grid": "chanlun_param_grid.csv",
    }.items():
        if not chan.get(key).empty:
            rep.save_csv(chan[key], OUT / fname)

    bench = pd.DataFrame()
    for g in ["ema", "donchian", "rsi", "macd_full", "pullback_full"]:
        p = RUNS / g / "results" / "internal_benchmark.csv"
        if p.exists():
            bench = pd.read_csv(p)
            rep.save_csv(bench, OUT / "internal_benchmark.csv")
            break

    qc = {}
    qc_p = RUNS / "ema" / "results" / "data_quality_summary.json"
    if not qc_p.exists():
        qc_p = ART / "data_quality_summary.json"
    if qc_p.exists():
        try:
            qc = json.loads(qc_p.read_text())
        except Exception:  # noqa: BLE001
            qc = {}

    charts = {}
    if not equity.empty:
        p = rep.chart_equity_curves(equity, bench, CHARTS / "equity_full_base.png", "full")
        if p:
            charts["equity"] = p
        p = rep.chart_drawdowns(equity, CHARTS / "drawdown_full.png", "full")
        if p:
            charts["drawdown"] = p
    if not annual.empty:
        p = rep.chart_annual(annual, CHARTS / "annual_returns.png")
        if p:
            charts["annual"] = p
    if not metrics.empty:
        p = rep.chart_metrics_compare(metrics, CHARTS / "metrics_oos_base.png", "oos")
        if p:
            charts["metrics"] = p
    if not chan.get("events").empty:
        p = rep.chart_chanlun_forward(chan["events"], CHARTS / "chanlun_fwd_20.png", 20)
        if p:
            charts["chanlun_fwd"] = p

    best_name, oos_base = best_strategy_oos(metrics)

    grid_df = chan.get("grid", pd.DataFrame())
    chan_concl = chanlun_conclusion(
        chan.get("events", pd.DataFrame()),
        chan.get("port", pd.DataFrame()),
        grid_df if not grid_df.empty else pd.DataFrame(),
        False)
    if not chan_info["complete"]:
        chan_concl = ("【不完整】缠论事件/组合后处理未全部完成，以下仅为已落盘部分的初步结果，"
                      "不能作为最终缠论结论。\n" + chan_concl)

    incomplete = [g for g, i in manifest.items() if not i.get("complete")]
    partial = [g for g, i in manifest.items() if i.get("partial")]
    failed_legacy = []
    for g in LEGACY_FAILED:
        if (RUNS / g / "FAILED").exists() or (RUNS / g / "FAILED_POST").exists():
            failed_legacy.append(g)

    date_min = date_max = ""
    if not equity.empty and "date" in equity.columns:
        d = pd.to_datetime(equity["date"])
        date_min, date_max = str(d.min().date()), str(d.max().date())

    summary = {
        "data_source": "本地 Wind 前复权面板 panel_wind_consistent.pkl（adj=0）",
        "date_min": date_min or qc.get("date_min", ""),
        "date_max": date_max or qc.get("date_max", ""),
        "train_range": "2022-06-08~2024-12-31",
        "oos_range": "2025-01-01~2026-12-30",
        "n_codes": qc.get("n_codes", qc.get("codes", "见质检 JSON")),
        "n_rows": qc.get("n_rows", qc.get("rows", "见质检 JSON")),
        "mode": "全量分段合并（每策略/每段/每费用情景独立进程，拒单流式聚合）",
        "smoke": False,
        "数据来源": "本地 Wind 前复权面板 panel_wind_consistent.pkl（adj=0）",
        "样本区间": f"{date_min} ~ {date_max}",
        "训练段": "2022-06-08~2024-12-31",
        "样本外": "2025-01-01~2026-12-30",
        "标的数": qc.get("n_codes", qc.get("codes", "见质检 JSON")),
        "行情行数": qc.get("n_rows", qc.get("rows", "见质检 JSON")),
        "运行模式": "全量分段合并（每策略/每段/每费用情景独立进程，拒单流式聚合）",
        "最优策略(OOS base, 按Calmar)": best_name or "无可用指标",
        "实际耗时": runtime_summary(manifest, chan_info),
        "未完成/部分段": (("；".join(incomplete) if incomplete else "无（拆分重跑段均已落最终指标）")
                          + (f"；仅 checkpoint 兜底: {','.join(partial)}" if partial else "")
                          + (f"；旧失败组(已被拆分取代): {','.join(failed_legacy)}" if failed_legacy else "")),
        "缠论网格": "未运行（本次 --no-grid；18 组合网格为 300 只分层子集，非全市场）",
        "Sina对照": "未跑（见局限）",
    }

    limitations = [
        "Sina 不复权面板（panel_sina_raw.pkl，632,574 行/774 只）无成交额 amount、换手率 turnover_rate、"
        "均价 avg_price，且为不复权口径；与 Wind 前复权不可拼接。本次未跑 Sina-only 常用策略对照："
        "现有引擎的流动性过滤（20 日成交额、换手率上限）与复权收益口径依赖 Wind 字段，"
        "直接套用会产生口径偏差。如需对照，应单独加载 Sina、使用 volume 代理流动性并以 adj=2 独立成组，"
        "不得与 Wind 结果混合排名。",
        "源数据无退市/指数/公司行动/精确涨跌停/停牌标志，active_flag 全为 1，存在幸存者偏差与"
        "近似涨跌停阈值；涨停开盘拒单、停牌无法成交等为规则近似，可能高估可成交性。",
        "样本仅约 4.5 年且主要为单一市场阶段；样本外为 2025-01~2026-12，结论不代表未来表现。",
        "成交假设：T+1、次日开盘/可成交均价、100 股整数手、目标仓位 5%、最多 20 持仓；"
        "费用含佣金/印花税/滑点/最低佣金，零费用情景仅为敏感性下界，不代表真实成本。",
        "train/oos/full 三段在 full 上存在日期重叠；根目录 daily_equity/trades 为按 segment 标记的"
        "分段并集，复核全样本请过滤 segment=='full'（已另存 daily_equity_full.csv/trades_full.csv）。",
        "拒单逐笔明细体积巨大（ema/donchian/rsi 单组 160~370MB），根目录 order_rejects.csv 仅保留"
        "按 strategy/segment/scenario/reason 的聚合计数；逐笔明细与 rejects_detail/ 分片保留在"
        "runs/<group>/results/。",
        "缠论事件为因果确认后口径（confirm_date=滚动前缀首次可确认日），禁止端点日成交；"
        "参数网格本次未运行，事件研究与组合结果仅对应默认参数，不代表参数稳健性。",
        "本报告仅用于量化研究与回测，不构成投资建议；不联网、不写源 SQLite、不 git push、不自动下单。",
    ]
    if incomplete:
        limitations.append(
            "以下分段未产出最终 strategy_metrics.csv，指标来自 checkpoint 或缺失，"
            f"不得视为完整全量结论：{', '.join(incomplete)}。详见 completion_manifest.json 与各 console.log。")

    best_txt = ""
    if best_name and not oos_base.empty:
        row = oos_base[oos_base["strategy"] == best_name].iloc[0]
        best_txt = (f"样本外基准费用下按 Calmar 排序的相对最优为 **{best_name}**："
                    f"年化 {row.get('annual_return', float('nan')):.4f}，"
                    f"最大回撤 {row.get('max_drawdown', float('nan')):.4f}，"
                    f"夏普(rf=0) {row.get('sharpe_rf0', float('nan')):.3f}，"
                    f"胜率 {row.get('win_rate', float('nan')):.3f}，"
                    f"成交 {int(row.get('n_trades', 0))} 笔。"
                    "若该值为负或回撤过大，仅说明在当前样本/费用/约束下不具备正期望，"
                    "不代表策略有效。")

    conclusion = (
        "## 常用策略（全量分段合并）\n"
        + best_txt + "\n\n"
        + "各策略样本外/全样本×费用情景的完整数值见下方核心指标表与 strategy_metrics.csv；"
        "费用敏感性显示零费用到基准费用的年化差异，高换手策略对成本最敏感。\n\n"
        "## 缠论\n" + chan_concl + "\n")

    manifest_out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "groups": manifest,
        "chanlun": chan_info,
        "incomplete_groups": incomplete,
        "checkpoint_fallback_groups": partial,
        "legacy_failed_groups": failed_legacy,
        "runtime": runtime_summary(manifest, chan_info),
    }
    rep.save_json(manifest_out, OUT / "completion_manifest.json")

    rep.write_markdown(summary, metrics, annual, chan.get("stats"),
                       chan.get("events"), grid_df if not grid_df.empty else None,
                       OUT / "strategy_report.md", limitations, conclusion)
    rep.write_html(summary, metrics, annual, market, chan.get("stats"),
                   grid_df if not grid_df.empty else None, charts,
                   OUT / "strategy_report.html", limitations, conclusion, trades)

    print("MERGE_DONE")
    print("metrics rows:", len(metrics), "| oos base:", len(oos_base),
          "| rejects rows:", len(rejects), "| chan events:", len(chan.get("events", [])))
    print("incomplete:", incomplete, "partial:", partial, "legacy_failed:", failed_legacy)
    print("best:", best_name)
    print("charts:", {k: str(v) for k, v in charts.items()})


if __name__ == "__main__":
    main()
