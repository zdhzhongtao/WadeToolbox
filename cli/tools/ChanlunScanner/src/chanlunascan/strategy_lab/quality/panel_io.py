#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回测面板稳定加载器
==================

产物由 scripts/build_quality_and_panel.py 生成：
  data/panel_wind_consistent.pkl(.csv.gz)
  data/panel_sina_raw.pkl(.csv.gz)
  data/panel_all_date_source.csv.gz
  data/benchmark/benchmark_equal_weight_daily.csv
  data/benchmark/daily_returns_*.csv.gz

设计目标：
- 优先读 pkl（快、保留 dtype/category/datetime）；pkl 缺失时回退 csv.gz。
- 统一把 trade_date 解析为 datetime64[ns]，并校验必需列。
- 不做任何复权混合、不联网、不写源库。

用法：
  from panel_io import load_wind_consistent, load_sina_raw, load_all_date_source, load_benchmark
  wind = load_wind_consistent("../data")
"""

from __future__ import annotations

from pathlib import Path
from typing import Union

import pandas as pd

DATA_DIR_DEFAULT = Path(__file__).resolve().parents[1] / "data"

WIND_COLS = [
    "wind_code", "trade_date", "open", "high", "low", "close", "volume",
    "amount", "turnover_rate", "avg_price", "source", "adjustment_type",
    "price_basis", "code_coverage_class", "ohlc_complete", "price_valid",
    "fields_complete", "anomaly_flags",
]

# panel_all_date_source.csv.gz 实际 28 列（source=日期级 Wind 优先采用来源；不含 adjustment_type）
DIAG_COLS = [
    "wind_code", "trade_date", "source", "price_basis",
    "code_coverage_class", "has_wind", "has_sina", "both_sources",
    "open", "high", "low", "close", "volume", "amount", "turnover_rate", "avg_price",
    "wind_open", "wind_high", "wind_low", "wind_close", "wind_volume",
    "wind_amount", "wind_turnover_rate", "wind_avg_price",
    "ohlc_complete", "price_valid", "fields_complete", "anomaly_flags",
]


def _resolve(data_dir: Union[str, Path]) -> Path:
    p = Path(data_dir) if data_dir is not None else DATA_DIR_DEFAULT
    if not p.exists():
        raise FileNotFoundError(f"数据目录不存在: {p}")
    return p


def _read_panel(data_dir: Path, stem: str, required: list[str]) -> pd.DataFrame:
    pkl = data_dir / f"{stem}.pkl"
    gz = data_dir / f"{stem}.csv.gz"
    if pkl.exists():
        df = pd.read_pickle(pkl)
    elif gz.exists():
        df = pd.read_csv(gz, compression="gzip", parse_dates=["trade_date"])
    else:
        raise FileNotFoundError(f"未找到 {stem}.pkl 或 {stem}.csv.gz（目录 {data_dir}）")
    if "trade_date" in df.columns and not pd.api.types.is_datetime64_any_dtype(df["trade_date"]):
        df["trade_date"] = pd.to_datetime(df["trade_date"], format="%Y-%m-%d", errors="coerce")
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise KeyError(f"{stem} 缺少必需列: {missing}；实际列={list(df.columns)}")
    return df


def load_wind_consistent(data_dir: Union[str, Path] = None) -> pd.DataFrame:
    """前复权一致面板（仅 Wind，wind_consistent 代码）。可直接用于收益计算。"""
    df = _read_panel(_resolve(data_dir), "panel_wind_consistent", WIND_COLS)
    return df.sort_values(["wind_code", "trade_date"]).reset_index(drop=True)


def load_sina_raw(data_dir: Union[str, Path] = None) -> pd.DataFrame:
    """不复权面板（仅 Sina；sina_only + partial_wind 代码）。不可与前复权直接比较。"""
    df = _read_panel(_resolve(data_dir), "panel_sina_raw", WIND_COLS)
    return df.sort_values(["wind_code", "trade_date"]).reset_index(drop=True)


def load_all_date_source(data_dir: Union[str, Path] = None) -> pd.DataFrame:
    """日期级 Wind 优先诊断面板（csv.gz；含两源标记与 Wind 原始字段）。

    仅用于覆盖/缺失/源一致性分析；同一代码可能跨口径，不建议直接用于跨源收益回测。
    """
    p = _resolve(data_dir) / "panel_all_date_source.csv.gz"
    if not p.exists():
        raise FileNotFoundError(f"未找到 {p}")
    df = pd.read_csv(p, compression="gzip", parse_dates=["trade_date"])
    missing = [c for c in DIAG_COLS if c not in df.columns]
    if missing:
        raise KeyError(f"panel_all_date_source 缺少列: {missing}")
    return df.sort_values(["wind_code", "trade_date"]).reset_index(drop=True)


def load_benchmark(data_dir: Union[str, Path] = None) -> dict[str, pd.DataFrame]:
    """加载等权内部基准（研究用，非官方指数）。"""
    bench = _resolve(data_dir) / "benchmark"
    out: dict[str, pd.DataFrame] = {}
    for name in [
        "benchmark_equal_weight_daily",
        "benchmark_equal_weight_wind_adj_daily",
        "benchmark_equal_weight_sina_raw_daily",
    ]:
        p = bench / f"{name}.csv"
        if p.exists():
            df = pd.read_csv(p, parse_dates=["trade_date"])
            out[name] = df
    for name in ["daily_returns_wind_adj", "daily_returns_sina_raw"]:
        p = bench / f"{name}.csv.gz"
        if p.exists():
            out[name] = pd.read_csv(p, compression="gzip", parse_dates=["trade_date"])
    if not out:
        raise FileNotFoundError(f"基准目录无可用文件: {bench}")
    return out


def daily_returns(panel: pd.DataFrame, price_valid_only: bool = True) -> pd.DataFrame:
    """从代码级面板计算简单日收益（按代码分组、按日期排序）。

    price_valid_only=True 时先剔除 price_valid=0 的异常价格行。
    返回列: wind_code, trade_date, close, ret。
    """
    d = panel
    if price_valid_only and "price_valid" in d.columns:
        d = d[d["price_valid"] == 1]
    d = d.sort_values(["wind_code", "trade_date"]).copy()
    d["ret"] = d.groupby("wind_code")["close"].pct_change()
    return d[["wind_code", "trade_date", "close", "ret"]].dropna(subset=["ret"])


if __name__ == "__main__":
    import sys
    data = sys.argv[1] if len(sys.argv) > 1 else None
    for fn in (load_wind_consistent, load_sina_raw):
        df = fn(data)
        print(f"{fn.__name__}: shape={df.shape}, codes={df.wind_code.nunique()}, "
              f"date={df.trade_date.min().date()}..{df.trade_date.max().date()}")
    try:
        diag = load_all_date_source(data)
        print(f"load_all_date_source: shape={diag.shape}")
    except FileNotFoundError as e:
        print("diag skip:", e)
    print("benchmark:", {k: v.shape for k, v in load_benchmark(data).items()})
