"""保守缠论事件研究与组合信号适配。

复用来源：``work/scanner/cli/tools/ChanlunScanner/src/chanlunascan/chanlun/``
（engine / bars / fractal / stroke / divergence / pivot / signals）。
本文件只做数据适配、**结构确认**与事件统计，不修改原引擎逻辑；
如未来复制引擎到本工程，需保留来源说明。

关键口径
--------
* 引擎输出的 ``signal.bar_index/dt`` 是**背驰笔端点（分型）**，在该日收盘时
  反向笔尚未形成，不能当作可成交信号。
* 一类买卖点（buy1/sell1）的确认：其后出现第一根反向笔，且该反向笔的终点
  分型被右侧 K 线确认（合并空间中 ``end_index+1`` 存在）。确认日取该合并 K
  线的首个原始交易日（即分型被确认的当日收盘）。
* 二类买卖点（buy2/sell2）的确认：回调/反弹笔自身终点分型被确认
  （``end_index+1`` 存在）；同时也记录“后续反向笔确认”的更保守日期。
* 事件研究主口径：**确认日收盘 -> 未来 N 个交易日收盘**；附口径：
  确认后下一开盘买入 -> 第 N 日收盘。组合回测统一在确认日次日开盘成交。
* 未确认信号保留在端点日滞后统计中，但不进入可交易事件。
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import market_of, board_of

# 原始开发机上的扫描器源码路径（仅作向后兼容的候选之一）。
LEGACY_ENGINE_SRC = Path(
    "/home/user/Doubao/chats/38457040031163906/work/scanner/cli/tools/"
    "ChanlunScanner/src"
)
# 导入到目标仓库后的相对位置：
# src/chanlunascan/strategy_lab/bt/chanlun.py -> ../../../src
REPO_ENGINE_SRC = Path(__file__).resolve().parents[3]

_ENGINE_CACHE: tuple | None = None
_ENGINE_IMPORT_ERROR: Exception | None = None


def _engine_candidates() -> list[Path]:
    candidates: list[Path] = []
    env_src = os.environ.get("CHANLUN_SCANNER_SRC") or os.environ.get("CHANLUN_SRC")
    if env_src:
        candidates.append(Path(env_src))
    candidates.append(REPO_ENGINE_SRC)
    candidates.append(LEGACY_ENGINE_SRC)
    return candidates


def _resolve_engine_src() -> Path | None:
    for cand in _engine_candidates():
        if (cand / "chanlunascan" / "chanlun" / "engine.py").is_file():
            return cand
    # 已安装 / 已在 sys.path 的情况（例如 pip install -e .）
    try:
        import chanlunascan.chanlun.engine as _eng  # noqa: F401
        return Path(_eng.__file__).resolve().parents[3]
    except Exception:  # noqa: BLE001
        return None


def load_engine():
    """动态加载原始缠论包（避免把源码复制进本工程造成口径漂移）。

    候选顺序：``CHANLUN_SCANNER_SRC`` 环境变量 → 目标仓库相对路径 →
    原始开发机绝对路径 → 已安装包。找不到时抛出带修复指引的 ImportError。
    """
    global _ENGINE_CACHE, _ENGINE_IMPORT_ERROR
    if _ENGINE_CACHE is not None:
        return _ENGINE_CACHE
    src = _resolve_engine_src()
    if src is None:
        raise ImportError(
            "未找到扫描器缠论引擎（chanlunascan.chanlun）。"
            "请设置 CHANLUN_SCANNER_SRC 指向 ChanlunScanner/src，"
            "或在已安装 chanlunascan 的环境中运行。"
        )
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from chanlunascan.chanlun.engine import (  # noqa: WPS433
        analyze, merge_bars, DEFAULT_PARAMS)
    from chanlunascan.chanlun.bars import from_records  # noqa: WPS433
    from chanlunascan.chanlun.fractal import detect_fractals  # noqa: WPS433
    from chanlunascan.chanlun.stroke import build_strokes  # noqa: WPS433
    _ENGINE_CACHE = (analyze, from_records, DEFAULT_PARAMS,
                     merge_bars, detect_fractals, build_strokes)
    return _ENGINE_CACHE


def _engine_unavailable(*_args, **_kwargs):  # pragma: no cover - 仅缺引擎时触发
    raise ImportError(
        f"缠论引擎未加载：{_ENGINE_IMPORT_ERROR or '未找到 chanlunascan.chanlun'}。"
        "常用策略回测不依赖本模块；仅缠论事件研究需要它。"
    )


try:  # 懒加载失败不应阻断 bt.engine / bt.data 等不依赖缠论的模块导入
    (analyze, from_records, DEFAULT_PARAMS,
     merge_bars, detect_fractals, build_strokes) = load_engine()
except Exception as _exc:  # noqa: BLE001
    _ENGINE_IMPORT_ERROR = _exc
    analyze = from_records = DEFAULT_PARAMS = None
    merge_bars = detect_fractals = build_strokes = _engine_unavailable


def df_to_records(df: pd.DataFrame) -> list[dict]:
    """原始 DataFrame -> 引擎记录（日期字段 date）。"""
    d = df.reset_index()
    date_col = "trade_date" if "trade_date" in d.columns else d.columns[0]
    recs = []
    for r in d.itertuples(index=False):
        recs.append({
            "date": getattr(r, date_col),
            "open": float(r.open), "high": float(r.high),
            "low": float(r.low), "close": float(r.close),
            "volume": float(getattr(r, "volume", 0.0) or 0.0),
            "amount": float(getattr(r, "amount", 0.0) or 0.0),
            "turnover": (float(r.turnover_rate)
                         if hasattr(r, "turnover_rate") and pd.notna(r.turnover_rate)
                         else None),
        })
    return recs


def _merged_date_map(result) -> list[str]:
    """合并 K 线 -> 其首个原始交易日（引擎 merge_bars 保留 prev.dt）。"""
    return [str(b.dt) for b in result.merged_bars]


def _confirm_dates(signal, strokes: list[dict], merged_dates: list[str],
                   kind: str) -> dict:
    """计算端点日 / 分型确认日 / 反向笔确认日。

    返回：endpoint_date, fractal_confirm_date, turn_confirm_date,
    confirm_index(合并下标), confirm_date, confirmed(bool), confirm_mode。
    """
    e = int(signal.bar_index)
    endpoint_date = str(signal.dt)

    def at_merge(i: int) -> str | None:
        if 0 <= i < len(merged_dates):
            return merged_dates[i]
        return None

    # 分型自身确认：右侧合并 K 线存在
    fractal_confirm = at_merge(e + 1)

    # 反向笔确认（一类点的保守口径）
    stroke_idx = int(signal.related.get("stroke_index", -1))
    turn_confirm = None
    if stroke_idx >= 0 and stroke_idx + 1 < len(strokes):
        rev = strokes[stroke_idx + 1]
        # 反向笔方向应与本笔相反（笔交替）
        if rev["direction"] != strokes[stroke_idx]["direction"]:
            e2 = int(rev["end_index"])
            turn_confirm = at_merge(e2 + 1)

    if kind in ("buy1", "sell1"):
        # 一类点必须等反向笔
        confirm_date = turn_confirm or fractal_confirm
        confirmed = turn_confirm is not None
        mode = "turn_reverse_stroke" if confirmed else "unconfirmed"
    else:
        # 二类点：回调/反弹笔终点分型确认即可；若反向笔也形成则记录更保守日期
        confirm_date = fractal_confirm
        confirmed = fractal_confirm is not None
        mode = "endpoint_fractal" if confirmed else "unconfirmed"

    return {
        "endpoint_date": endpoint_date,
        "fractal_confirm_date": fractal_confirm,
        "turn_confirm_date": turn_confirm,
        "confirm_date": confirm_date,
        "confirm_merge_index": (e + 1 if fractal_confirm else None),
        "confirmed": bool(confirmed),
        "confirm_mode": mode,
    }


def _prefix_structure(bars: list, pos: int, min_gap: int,
                      cache: dict) -> tuple[set, set]:
    """只跑因果结构（合并->分型->笔），返回 (已被反向笔确认的笔终点集合,
    已形成的分型下标集合)。

    不计算 MACD/中枢/信号：确认与否是纯结构问题，且端点 e 在全量分析中
    已确定。缓存键为原始下标，同一股票的多个信号二分复用。
    """
    if pos in cache:
        return cache[pos]
    try:
        merged = merge_bars(bars[:pos + 1])
        fractals = detect_fractals(merged)
        strokes = build_strokes(fractals, min_gap)
        fractal_idx = {int(f["index"]) for f in fractals}
        # 某笔终点若存在后续反向笔，则该端点的一类点在该前缀已确认
        turn_end = set()
        for i, st in enumerate(strokes):
            if i + 1 < len(strokes):
                turn_end.add(int(st["end_index"]))
    except Exception:  # 前缀过短/异常
        fractal_idx, turn_end = set(), set()
    cache[pos] = (turn_end, fractal_idx)
    return cache[pos]


def _causal_confirm_at(df: pd.DataFrame, end_pos: int, e_merge_index: int,
                       kind: str, min_gap: int, window: int, cache: dict,
                       bars: list) -> tuple[str | None, int]:
    """用滚动前缀结构重算二分查找“首次可确认日”（原始交易日）。

    一类点：端点 e 所在笔之后出现反向笔（e 进入 turn_end）；
    二类点：终点分型 e 已被右侧合并 K 线确认（e 进入 fractal_idx）。
    返回 (confirm_date, raw_lag)；窗口内未确认返回 (None, -1)。
    """
    n = len(df)
    hi = min(end_pos + window, n - 1)
    is_turn = kind in ("buy1", "sell1")

    def predicate(pos: int) -> bool:
        turn_end, fractal_idx = _prefix_structure(bars, pos, min_gap, cache)
        return e_merge_index in turn_end if is_turn else e_merge_index in fractal_idx

    if not predicate(hi):
        return None, -1
    lo = end_pos
    while lo < hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            hi = mid
        else:
            lo = mid + 1
    return str(df.index[lo]), int(lo - end_pos)


def analyze_code(code: str, df: pd.DataFrame, params: dict | None = None,
                 causal_confirm: bool = True,
                 confirm_window: int = 120) -> list[dict]:
    """对单只股票跑引擎并附加确认信息，返回信号字典列表。

    causal_confirm=True 时，confirm_date 以“滚动前缀重算首次可确认日”为准
    （无未来函数，可用于 T+1 开盘成交）；同时保留最终结构几何日
    geom_confirm_date 与几何滞后用于对照。
    """
    params = params or {}
    min_gap = int(params.get("stroke_min_merged_bars", 4))
    bars = from_records(df_to_records(df))
    result = analyze(bars, params)
    merged_dates = _merged_date_map(result)
    prefix_cache: dict = {}
    out = []
    for sig in result.signals:
        cd = _confirm_dates(sig, result.strokes, merged_dates, sig.kind)
        geom_confirm = cd["confirm_date"]
        confirm_date = geom_confirm
        confirmed = cd["confirmed"]
        mode = cd["confirm_mode"]
        raw_lag = None
        if causal_confirm:
            end_pos = (df.index.get_loc(cd["endpoint_date"])
                       if cd["endpoint_date"] in df.index else -1)
            if end_pos >= 0:
                cdate, lag = _causal_confirm_at(
                    df, end_pos, int(sig.bar_index), sig.kind, min_gap,
                    confirm_window, prefix_cache, bars)
                if cdate is not None:
                    confirm_date = cdate
                    confirmed = True
                    mode = "causal_prefix"
                    raw_lag = lag
                else:
                    confirm_date = None
                    confirmed = False
                    mode = "not_confirmed_within_window"
        row = {
            "code": code,
            "kind": sig.kind,
            "direction": sig.direction,
            "strength": float(sig.strength),
            "endpoint_date": cd["endpoint_date"],
            "fractal_confirm_date": cd["fractal_confirm_date"],
            "turn_confirm_date": cd["turn_confirm_date"],
            "geom_confirm_date": geom_confirm,
            "confirm_date": confirm_date,
            "confirm_lag_bars": raw_lag,
            "confirmed": confirmed,
            "confirm_mode": mode,
            "endpoint_price": float(sig.price),
            "note": sig.note,
            "stroke_index": sig.related.get("stroke_index"),
            "compare_stroke": sig.related.get("compare_stroke"),
            "pivot_index": sig.related.get("pivot_index"),
            "error": result.error,
        }
        out.append(row)
    return out


def _forward_returns(df: pd.DataFrame, confirm_date: str,
                    horizons: list[int]) -> dict[int, dict]:
    """确认日收盘起的远期收益；附下一开盘口径。"""
    if confirm_date is None or confirm_date not in df.index:
        return {}
    p = df.index.get_loc(confirm_date)
    close = df["close"].values
    open_ = df["open"].values
    res: dict[int, dict] = {}
    for h in horizons:
        if p + h >= len(close):
            res[h] = {"fwd_close": np.nan, "fwd_open_to_close": np.nan}
            continue
        fwd_close = close[p + h] / close[p] - 1 if close[p] > 0 else np.nan
        # 下一开盘买入，第 h 日收盘卖出（h 为确认日后的交易日数）
        if p + 1 < len(open_) and open_[p + 1] > 0:
            fwd_oc = close[p + h] / open_[p + 1] - 1
        else:
            fwd_oc = np.nan
        res[h] = {"fwd_close": fwd_close, "fwd_open_to_close": fwd_oc}
    return res


def build_event_study(panel, all_signals: pd.DataFrame, horizons: list[int],
                      master_lookup: dict) -> pd.DataFrame:
    """为每个已确认信号计算远期收益与同日期同市场基准比较。"""
    rows = []

    # 市场×日期等权基准（合格标的：当日有流动性标记且非 NaN）
    bench_parts = []
    for code, df in panel.series.items():
        if code[1] != panel.primary_adj:
            continue
        if "liquidity_ok" not in df.columns:
            continue
        d = df[df["liquidity_ok"]].copy()
        if d.empty:
            continue
        mkt = market_of(code[0])
        for h in horizons:
            tmp = pd.DataFrame({
                "date": d.index, "market": mkt,
                f"bench_fwd_{h}": d["close"].shift(-h) / d["close"] - 1,
            })
            bench_parts.append(tmp)
    bench = pd.concat(bench_parts, ignore_index=True) if bench_parts else pd.DataFrame()
    del bench_parts
    if not bench.empty:
        bench = bench.groupby(["date", "market"])[
            [f"bench_fwd_{h}" for h in horizons]].mean().reset_index()

    for _, s in all_signals.iterrows():
        code = s["code"]
        df = panel.series.get((code, panel.primary_adj))
        if df is None or not s["confirmed"] or pd.isna(s["confirm_date"]):
            continue
        fwd = _forward_returns(df, s["confirm_date"], horizons)
        raw_idx = df.index.get_loc(s["confirm_date"])
        end_idx = df.index.get_loc(s["endpoint_date"]) if s["endpoint_date"] in df.index else np.nan
        lag_bars = (raw_idx - end_idx) if not pd.isna(end_idx) else np.nan
        meta = master_lookup.get(code, {})
        row = s.to_dict()
        row["confirm_lag_bars"] = lag_bars
        row["market"] = meta.get("exchange") or market_of(code)
        row["board"] = meta.get("board") or board_of(code)
        row["year"] = str(s["confirm_date"])[:4]
        row["liquidity_status"] = (
            df.loc[s["confirm_date"], "liq_status"] if "liq_status" in df.columns
            and s["confirm_date"] in df.index else "unknown")
        for h in horizons:
            row[f"fwd_close_{h}"] = fwd.get(h, {}).get("fwd_close", np.nan)
            row[f"fwd_open_{h}"] = fwd.get(h, {}).get("fwd_open_to_close", np.nan)
        rows.append(row)

    ev = pd.DataFrame(rows)
    if not ev.empty and not bench.empty:
        ev = ev.merge(bench, left_on=["confirm_date", "market"],
                      right_on=["date", "market"], how="left")
        for h in horizons:
            ev[f"excess_close_{h}"] = ev[f"fwd_close_{h}"] - ev[f"bench_fwd_{h}"]
    return ev


def aggregate_event_stats(events: pd.DataFrame, horizons: list[int],
                           group_cols: list[str] | None = None) -> pd.DataFrame:
    """按 kind/年/市场/板块/流动性/样本内外等维度汇总远期收益分布。"""
    if events.empty:
        return pd.DataFrame()
    if group_cols is None:
        group_cols = ["kind"]
    rows = []
    for keys, g in events.groupby(group_cols, dropna=False, observed=False):
        if not isinstance(keys, tuple):
            keys = (keys,)
        base = dict(zip(group_cols, keys))
        base["n_signals"] = len(g)
        base["n_confirmed"] = int(g["confirmed"].sum()) if "confirmed" in g else len(g)
        for h in horizons:
            x = g[f"fwd_close_{h}"].dropna()
            base[f"mean_{h}d"] = x.mean() if len(x) else np.nan
            base[f"median_{h}d"] = x.median() if len(x) else np.nan
            base[f"winrate_{h}d"] = (x > 0).mean() if len(x) else np.nan
            base[f"q25_{h}d"] = x.quantile(0.25) if len(x) else np.nan
            base[f"q75_{h}d"] = x.quantile(0.75) if len(x) else np.nan
            if f"excess_close_{h}" in g:
                ex = g[f"excess_close_{h}"].dropna()
                base[f"excess_mean_{h}d"] = ex.mean() if len(ex) else np.nan
        # 确认延迟
        if "confirm_lag_bars" in g:
            lag = g["confirm_lag_bars"].dropna()
            base["lag_median_bars"] = lag.median() if len(lag) else np.nan
            base["lag_mean_bars"] = lag.mean() if len(lag) else np.nan
        rows.append(base)
    return pd.DataFrame(rows)


def to_portfolio_events(events: pd.DataFrame) -> pd.DataFrame:
    """已确认 buy1/buy2 -> entry；sell1/sell2 -> exit。

    事件日期=确认日（引擎在次日开盘成交）。仅保留 confirmed 行。
    """
    if events.empty:
        return pd.DataFrame(columns=["code", "date", "side", "strength", "reason"])
    e = events[events["confirmed"]].copy()
    e["date"] = e["confirm_date"]
    e["side"] = e["kind"].map({"buy1": "entry", "buy2": "entry",
                               "sell1": "exit", "sell2": "exit"})
    e["reason"] = e["kind"] + "_confirmed"
    e["strength"] = e["strength"].astype(float)
    return e[["code", "date", "side", "strength", "reason"]].dropna(subset=["date"])


def run_param_grid(panel, master_lookup, grid: dict, horizons: list[int],
                   code_subset: int | None = None,
                   progress=None) -> tuple[pd.DataFrame, dict]:
    """参数网格：在代码子集上运行缠论引擎，统计信号/确认/延迟/远期收益/耗时。

    全市场×全参数算力不足时，调用方应明确代码子集与覆盖范围，不得伪造全量。
    """
    combos = []
    for sb in grid.get("stroke_min_merged_bars", [4]):
        for dl in grid.get("divergence_lookback", [2]):
            for pm in grid.get("pivot_min_strokes", [3]):
                combos.append({
                    "stroke_min_merged_bars": sb,
                    "divergence_lookback": dl,
                    "pivot_min_strokes": pm,
                })

    codes = panel.codes()
    if code_subset and len(codes) > code_subset:
        # 固定随机种子抽取，保证可复现；优先覆盖各市场
        rng = np.random.default_rng(20261231)
        by_mkt = {"SH": [], "SZ": [], "BJ": []}
        for c in codes:
            by_mkt[market_of(c)].append(c)
        picked = []
        per = max(1, code_subset // 3)
        for m, cs in by_mkt.items():
            idx = rng.choice(len(cs), size=min(per, len(cs)), replace=False)
            picked.extend(cs[i] for i in idx)
        codes = picked[:code_subset]

    rows = []
    timings = {}
    for ci, params in enumerate(combos):
        t0 = time.time()
        sig_rows = []
        n_bars = 0
        for code in codes:
            df = panel.get(code)
            if df is None or len(df) < 60:
                continue
            n_bars += len(df)
            try:
                sig_rows.extend(analyze_code(code, df, params))
            except Exception as exc:  # noqa: BLE001
                sig_rows.append({"code": code, "kind": "error", "confirmed": False,
                                 "error": str(exc)})
        elapsed = time.time() - t0
        timings[f"{ci}"] = elapsed
        sdf = pd.DataFrame(sig_rows)
        n_sig = len(sdf[sdf.get("kind", "") != "error"]) if not sdf.empty else 0
        n_conf = int(sdf["confirmed"].sum()) if not sdf.empty and "confirmed" in sdf else 0
        # 事件研究（仅远期收益，不跑组合，省时间）
        fwd_summary = {}
        if not sdf.empty and n_conf:
            ev = build_event_study(panel, sdf, horizons, master_lookup)
            for h in horizons:
                col = f"fwd_close_{h}"
                fwd_summary[f"median_{h}d"] = float(ev[col].median()) if col in ev and ev[col].notna().any() else np.nan
                fwd_summary[f"winrate_{h}d"] = float((ev[col] > 0).mean()) if col in ev and ev[col].notna().any() else np.nan
        row = {
            "combo_index": ci, **params,
            "n_codes": len(codes), "n_bars": n_bars,
            "n_signals": n_sig, "n_confirmed": n_conf,
            "confirm_rate": n_conf / n_sig if n_sig else np.nan,
            "elapsed_sec": round(elapsed, 1),
            **fwd_summary,
        }
        rows.append(row)
        if progress:
            progress(ci + 1, len(combos), params, elapsed)

    grid_df = pd.DataFrame(rows)
    meta = {"subset_codes": len(codes), "codes": codes,
            "total_elapsed_sec": round(sum(timings.values()), 1),
            "note": "随机分层子集（SH/SZ/BJ），非全市场；仅用于参数稳定性判断。"}
    return grid_df, meta
