"""数据装载、标准化、流动性过滤与内部等权基准。

优先读取数据代理产出的标准化面板（``panel_wind_consistent.pkl``）；
若不存在，则以**只读**方式访问源 SQLite 的 ``kline_agg`` / ``stock_master``。
禁止写源库；同一 ``wind_code`` 的不同 ``adjustment_type`` 永远分成不同序列，
不做跨复权拼接。

Sina（adjustment_type='2'）的 amount/turnover/avg_price 为 NULL：
- 不把缺失当 0；
- 用 ``volume * close`` 构造成交额代理（仅用于流动性粗筛），并在
  ``liq_status`` 中明确标记 ``proxy_volume_price``；
- 报告中区分 ``wind_amount`` / ``proxy_volume_price`` / ``no_liquidity_data``。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import board_of, market_of

REQUIRED_COLS = ["open", "high", "low", "close", "volume"]
OPTIONAL_COLS = ["amount", "turnover_rate", "avg_price"]
DATE_COL = "trade_date"
CODE_COL = "wind_code"


@dataclass
class PanelData:
    """装载后的行情面板。

    ``series`` 键为 ``(wind_code, adjustment_type)``，值为按日期升序、
    以 ``trade_date`` 为索引的 DataFrame。
    """

    series: dict[tuple[str, str], pd.DataFrame]
    master: pd.DataFrame
    dates: list[str]
    primary_adj: str
    source: str
    requested_codes: list[str] | None = None
    quality: dict[str, Any] = field(default_factory=dict)

    def codes(self, adj: str | None = None) -> list[str]:
        if adj is None:
            adj = self.primary_adj
        return sorted({c for (c, a) in self.series.keys() if a == adj})

    def get(self, code: str, adj: str | None = None) -> pd.DataFrame | None:
        adj = adj or self.primary_adj
        return self.series.get((code, adj))


def _normalize_frame(df: pd.DataFrame) -> pd.DataFrame:
    """统一列名/日期类型/排序，丢弃 OHLC 缺失行。"""
    if df is None or df.empty:
        return pd.DataFrame()
    rename = {}
    for c in df.columns:
        cl = str(c).strip().lower()
        if cl in ("date", "dt", "trade_date", "trade_dt"):
            rename[c] = DATE_COL
        elif cl in ("code", "wind_code", "symbol", "ts_code"):
            rename[c] = CODE_COL
        elif cl in ("turnover", "turnover_rate", "turnoverratio"):
            rename[c] = "turnover_rate"
        elif cl in ("avg_price", "vwap"):
            rename[c] = "avg_price"
    df = df.rename(columns=rename)
    if DATE_COL not in df.columns or CODE_COL not in df.columns:
        raise ValueError(f"面板缺少 {DATE_COL}/{CODE_COL} 列，实际列为 {list(df.columns)}")
    df[DATE_COL] = df[DATE_COL].astype(str)
    for c in REQUIRED_COLS:
        if c not in df.columns:
            raise ValueError(f"面板缺少必需列 {c}")
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in OPTIONAL_COLS:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        else:
            df[c] = np.nan
    if "adjustment_type" not in df.columns:
        df["adjustment_type"] = "0"
    df["adjustment_type"] = df["adjustment_type"].astype(str)
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[df["high"] >= df["low"]]
    df = df.sort_values([CODE_COL, DATE_COL])
    return df


def _split_series(df: pd.DataFrame) -> dict[tuple[str, str], pd.DataFrame]:
    out: dict[tuple[str, str], pd.DataFrame] = {}
    for (code, adj), g in df.groupby([CODE_COL, "adjustment_type"], sort=True):
        g = g.drop_duplicates(subset=[DATE_COL], keep="last")
        g = g.set_index(DATE_COL, drop=False)
        g.index.name = DATE_COL
        out[(str(code), str(adj))] = g[
            ["open", "high", "low", "close", "volume", "amount", "turnover_rate",
             "avg_price", "adjustment_type"]
        ]
    return out


def _load_from_sqlite(cfg: dict, smoke: bool) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    db = cfg["sqlite_path"]
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    adj = str(cfg.get("adjustment_type", "0"))
    start = cfg.get("start_date")
    end = cfg.get("end_date")

    where = ["adjustment_type = ?"]
    params: list[Any] = [adj]
    if start:
        where.append("trade_date >= ?")
        params.append(start)
    if end:
        where.append("trade_date <= ?")
        params.append(end)

    code_limit = None
    if smoke:
        code_limit = int(cfg.get("smoke_codes", 150))
        # 取行数最多的一批代码，保证 smoke 有足够历史
        codes = pd.read_sql_query(
            """
            SELECT wind_code FROM kline_agg
            WHERE adjustment_type=? AND trade_date>=? AND trade_date<=?
            GROUP BY wind_code ORDER BY COUNT(*) DESC LIMIT ?
            """,
            con, params=[adj, start, end, code_limit],
        )["wind_code"].tolist()
        ph = ",".join("?" * len(codes))
        where.append(f"wind_code IN ({ph})")
        params.extend(codes)

    sql = (
        "SELECT wind_code, trade_date, open, high, low, close, volume, "
        "amount, turnover_rate, avg_price, adjustment_type, source "
        "FROM kline_agg WHERE " + " AND ".join(where) +
        " ORDER BY wind_code, trade_date"
    )
    df = pd.read_sql_query(sql, con, params=params)
    master = pd.read_sql_query("SELECT * FROM stock_master", con)
    con.close()
    return df, master, ("sqlite_smoke" if smoke else "sqlite_full")


def _try_load_panel(cfg: dict) -> tuple[pd.DataFrame | None, pd.DataFrame | None, str]:
    panel_dir = Path(cfg.get("panel_dir", ""))
    if not panel_dir.exists():
        return None, None, "no_panel_dir"
    wind_path = panel_dir / cfg.get("panel_wind", "panel_wind_consistent.pkl")
    if wind_path.exists():
        obj = pd.read_pickle(wind_path)
        if isinstance(obj, dict):
            # 兼容 {"wind": df, "sina": df} 或 {"panel": df}
            df = None
            for k in ("wind", "panel", "df", "data", "wind_consistent"):
                if k in obj and isinstance(obj[k], pd.DataFrame):
                    df = obj[k]
                    break
            if df is None:
                for v in obj.values():
                    if isinstance(v, pd.DataFrame) and "close" in getattr(v, "columns", []):
                        df = v
                        break
            master = None
            mpath = panel_dir / "stock_master.pkl"
            if mpath.exists():
                master = pd.read_pickle(mpath)
            return df, master, f"panel:{wind_path.name}"
        if isinstance(obj, pd.DataFrame):
            return obj, None, f"panel:{wind_path.name}"
    return None, None, "panel_missing"


def load_panel(config, smoke: bool = False, codes: list[str] | None = None) -> PanelData:
    """加载行情。``smoke=True`` 时限制代码数（默认 150）与时间窗。"""
    cfg = dict(config.data)
    if smoke:
        # smoke 仅取最近约 2 年（相对数据末端），保证速度
        cfg["start_date"] = cfg.get("smoke_start_date") or "2024-01-01"

    df, master, source = _try_load_panel(cfg)
    if df is None:
        df, master, source = _load_from_sqlite(cfg, smoke)

    df = _normalize_frame(df)
    if codes:
        df = df[df[CODE_COL].isin(codes)]

    if smoke:
        # 面板路径同样需要 smoke 裁剪：仅取 smoke 起始日之后、行数最多的一批，
        # 与 SQLite 回退路径保持一致，避免 --limit-codes 对 pkl 失效。
        smoke_start = cfg.get("smoke_start_date")
        if smoke_start:
            df = df[df[DATE_COL] >= str(smoke_start)]
        code_limit = cfg.get("smoke_codes")
        if code_limit:
            top = (df.groupby(CODE_COL).size()
                   .nlargest(int(code_limit)).index.tolist())
            df = df[df[CODE_COL].isin(top)]

    if master is None or master.empty:
        master = pd.DataFrame(columns=["wind_code", "name", "exchange", "is_st", "board"])
    else:
        master = master.copy()
        master["wind_code"] = master["wind_code"].astype(str)

    dates = sorted(df[DATE_COL].unique().tolist())

    quality = {
        "source": source,
        "rows": int(len(df)),
        "n_codes": int(df[CODE_COL].nunique()),
        "date_min": dates[0] if dates else None,
        "date_max": dates[-1] if dates else None,
        "adjustment_types": sorted(df["adjustment_type"].unique().tolist()),
    }

    # 内存优化：回测/指标仅需行情与流动性字段；丢弃逐行文本诊断列
    # （price_basis/code_coverage_class/ohlc_complete/...），质检信息已在
    # data_quality_summary 与 data_quality_report 中留存。
    keep_cols = [c for c in [
        "wind_code", "trade_date", "open", "high", "low", "close",
        "volume", "amount", "turnover_rate", "avg_price",
        "adjustment_type", "source",
    ] if c in df.columns]
    if len(keep_cols) < len(df.columns):
        df = df[keep_cols]

    series = _split_series(df)
    return PanelData(
        series=series, master=master, dates=dates,
        primary_adj=str(cfg.get("adjustment_type", "0")),
        source=source, requested_codes=codes, quality=quality,
    )


def add_liquidity(df: pd.DataFrame, liq_cfg: dict) -> pd.DataFrame:
    """计算近 20 日平均成交额（或 volume*close 代理）与换手率异常标记。

    返回新增列：``amount_ma``、``proxy_amount``、``liq_status``、
    ``turnover_abnormal``、``liquidity_ok``（仅基于流动性，不含价格可得性）。
    """
    out = df.copy()
    w = int(liq_cfg.get("amount_window", 20))
    min_amt = float(liq_cfg.get("min_amount", 20_000_000))
    max_turn = liq_cfg.get("max_turnover", 30.0)

    amount_ma = out["amount"].rolling(w, min_periods=w).mean()
    proxy = out["volume"] * out["close"]
    proxy_ma = proxy.rolling(w, min_periods=w).mean()

    has_amount = out["amount"].notna() & (out["amount"] > 0)
    use_proxy = bool(liq_cfg.get("use_volume_proxy", True))

    out["amount_ma"] = amount_ma
    out["proxy_amount"] = proxy
    out["proxy_amount_ma"] = proxy_ma

    if use_proxy:
        eff_amt = amount_ma.where(has_amount, proxy_ma)
        status = np.where(has_amount, "wind_amount",
                          np.where(proxy_ma.notna(), "proxy_volume_price", "no_liquidity_data"))
    else:
        eff_amt = amount_ma
        status = np.where(has_amount, "wind_amount", "no_liquidity_data")

    out["eff_amount_ma"] = eff_amt
    out["liq_status"] = status
    out["turnover_abnormal"] = (
        out["turnover_rate"].notna() & (out["turnover_rate"] > float(max_turn))
    )
    # 缺失成交额且不允许代理时，liquidity_ok=False；换手率异常也否决。
    enough = eff_amt >= min_amt
    if not use_proxy:
        enough = enough & has_amount
    out["liquidity_ok"] = bool(liq_cfg.get("require_liquidity", True)) & enough & ~out["turnover_abnormal"]
    return out


def build_internal_benchmark(panel: PanelData, liq_cfg: dict,
                             start: str | None = None, end: str | None = None
                             ) -> pd.DataFrame:
    """构建“合格标的等权日收益”内部基准（非沪深300/中证全指）。

    合格口径：信号/收益计算日前一交易日满足流动性（amount/proxy 阈值）、
    当日与前一日均有收盘价。每日对合格个股的日收益做等权平均。
    """
    rows = []
    for (code, adj), df in panel.series.items():
        if adj != panel.primary_adj:
            continue
        d = add_liquidity(df, liq_cfg)
        d = d.copy()
        d["ret"] = d["close"].pct_change()
        d["elig_prev"] = d["liquidity_ok"].shift(1).fillna(False)
        d = d[d["elig_prev"] & d["ret"].notna()]
        if start:
            d = d[d.index >= start]
        if end:
            d = d[d.index <= end]
        if d.empty:
            continue
        g = d.groupby(DATE_COL)["ret"].agg(["mean", "count"])
        rows.append(g)
    if not rows:
        return pd.DataFrame(columns=["date", "bench_ret", "n_names"])
    bench = pd.concat(rows).groupby(level=0).agg(bench_ret=("mean", "mean"),
                                                n_names=("count", "sum"))
    bench = bench.reset_index().rename(columns={DATE_COL: "date"})
    bench["bench_equity"] = (1 + bench["bench_ret"].fillna(0)).cumprod()
    return bench


def master_lookup(panel: PanelData) -> dict[str, dict]:
    """code -> {name, exchange, board, is_st}，缺失时用代码前缀推断板块。"""
    m = panel.master
    lookup: dict[str, dict] = {}
    if not m.empty:
        for _, r in m.iterrows():
            code = str(r["wind_code"])
            lookup[code] = {
                "name": r.get("name"),
                "exchange": r.get("exchange") or market_of(code),
                "board": r.get("board") if pd.notna(r.get("board")) else board_of(code),
                "is_st": r.get("is_st"),
            }
    for (code, _adj) in panel.series.keys():
        lookup.setdefault(code, {
            "name": None, "exchange": market_of(code),
            "board": board_of(code), "is_st": None,
        })
    return lookup
