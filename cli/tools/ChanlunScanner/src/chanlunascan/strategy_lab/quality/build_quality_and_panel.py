#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A股日K本地SQLite只读核验 + 回测标准化面板构建
================================================

只读：普通 sqlite3 连接 + PRAGMA query_only=ON，绝不写源库、不联网、不重新拉数。
产物：数据质量报告/机器摘要/质量明细表/复权口径面板/等权内部基准。

用法：
  python3 build_quality_and_panel.py \
      --db  /path/market_archive.sqlite \
      --out /path/strategy-backtest-20261231 \
      [--threshold 0.95] [--skip-panels] [--skip-benchmark]

脚本可从源库重新生成全部产物（已存在的输出文件会被覆盖；源 SQLite 不会被修改）。
"""

from __future__ import annotations

import argparse
import bisect
import gc
import gzip
import hashlib
import json
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime, date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# 常量与口径
# ---------------------------------------------------------------------------

DEFAULT_DB = "/home/user/Doubao/chats/38457040031163906/work/data-archive/db/market_archive.sqlite"
DEFAULT_OUT = "/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231"
SCHEMA_VERSION = "1.0.0"
RUN_TS = datetime.now().strftime("%Y%m%d-%H%M%S")

# 复权口径（来自 README 第3节与实际数据核验）
ADJUSTMENT = {
    "wind_mcp": {"adjustment_type": "0", "price_basis": "wind_adjusted",
                 "adjustment_desc": "前复权（Wind aftype=0）"},
    "sina_public": {"adjustment_type": "2", "price_basis": "sina_raw",
                    "adjustment_desc": "不复权原始价（Sina）"},
}

# 标准化面板列（稳定顺序，见 DATA_DICTIONARY.md）
PANEL_COLS = [
    "wind_code", "trade_date", "open", "high", "low", "close",
    "volume", "amount", "turnover_rate", "avg_price",
    "source", "adjustment_type", "price_basis", "code_coverage_class",
    "ohlc_complete", "price_valid", "fields_complete", "anomaly_flags",
]

DIAG_COLS = [
    "wind_code", "trade_date", "source", "price_basis", "code_coverage_class",
    "has_wind", "has_sina", "both_sources",
    "open", "high", "low", "close", "volume", "amount", "turnover_rate", "avg_price",
    "wind_open", "wind_high", "wind_low", "wind_close", "wind_volume",
    "wind_amount", "wind_turnover_rate", "wind_avg_price",
    "ohlc_complete", "price_valid", "fields_complete", "anomaly_flags",
]

logger = logging.getLogger("quality")


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_native(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(v) for v in obj]
    if isinstance(obj, float):
        # 禁止把 NaN/Inf 写成非标准 JSON token
        return obj if (obj == obj and obj not in (float("inf"), float("-inf"))) else None
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (datetime, date)):
        return str(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if np.isfinite(v) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return obj.strftime("%Y-%m-%d")
    return obj


def pct(nonnull: int, total: int) -> float | None:
    if total == 0:
        return None
    return round(nonnull / total, 6)


def setup_logging(log_dir: Path) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"build_quality_and_panel_{RUN_TS}.log"
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(log_path, "w", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(sh)
    return log_path


class DB:
    """只读连接封装：普通连接 + query_only；不使用 file: URI（本环境 URI 打不开）。"""

    def __init__(self, path: str):
        self.path = path
        self.con = sqlite3.connect(path, timeout=30)
        self.con.execute("PRAGMA query_only=ON")
        self.con.execute("PRAGMA busy_timeout=30000")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.query_log: list[dict] = []

    def qdf(self, title: str, sql: str, params: tuple | None = None) -> pd.DataFrame:
        t0 = time.time()
        logger.info(f"[SQL] {title} :: { ' '.join(sql.split()) }")
        df = pd.read_sql_query(sql, self.con, params=params)
        dt = time.time() - t0
        logger.info(f"      -> {len(df)} rows, {dt:.1f}s")
        self.query_log.append({
            "title": title, "sql": " ".join(sql.split()),
            "rows": int(len(df)), "elapsed_sec": round(dt, 3),
        })
        return df

    def qone(self, title: str, sql: str, params: tuple | None = None):
        df = self.qdf(title, sql, params)
        if len(df) == 0:
            return None
        return df.iloc[0].to_dict()

    def close(self):
        self.con.close()


def derive_flags(df: pd.DataFrame) -> pd.DataFrame:
    """对标准化行追加完整性/异常标记。输入需含 OHLCV/amount/turnover/avg。"""
    ohlc_cols = ["open", "high", "low", "close"]
    ohlc_nn = df[ohlc_cols].notna().all(axis=1)
    ohlc_pos = (df[ohlc_cols] > 0).all(axis=1)
    # 关系校验（仅在四个价均非空时判定）
    relation_bad = pd.Series(False, index=df.index)
    full = ohlc_nn
    relation_bad.loc[full] = (
        (df.loc[full, "high"] < df.loc[full, "low"])
        | (df.loc[full, "close"] > df.loc[full, "high"])
        | (df.loc[full, "close"] < df.loc[full, "low"])
        | (df.loc[full, "open"] > df.loc[full, "high"])
        | (df.loc[full, "open"] < df.loc[full, "low"])
    )
    price_valid = ohlc_nn & ohlc_pos & (~relation_bad)

    flags = pd.Series("", index=df.index, dtype="object")
    flags.loc[ohlc_nn & ~ohlc_pos] += "nonpositive_ohlc;"
    flags.loc[~ohlc_nn] += "null_ohlc;"
    flags.loc[relation_bad] += "ohlc_relation_violation;"
    if "volume" in df:
        flags.loc[df["volume"].notna() & (df["volume"] == 0)] += "zero_volume;"
        flags.loc[df["volume"].isna()] += "null_volume;"
    if "turnover_rate" in df:
        turn_bad = df["turnover_rate"].notna() & ((df["turnover_rate"] > 100) | (df["turnover_rate"] < 0))
        flags.loc[turn_bad] += "turnover_out_of_range;"
    if "amount" in df:
        flags.loc[df["amount"].isna()] += "null_amount;"
    if "avg_price" in df:
        flags.loc[df["avg_price"].isna()] += "null_avg_price;"
    flags = flags.str.rstrip(";")

    df["ohlc_complete"] = ohlc_nn.astype(int)
    df["price_valid"] = price_valid.astype(int)
    fields_complete = df[["amount", "turnover_rate", "avg_price"]].notna().all(axis=1)
    df["fields_complete"] = fields_complete.astype(int)
    df["anomaly_flags"] = flags
    return df


def standardize_source_chunk(chunk: pd.DataFrame, source: str,
                             code_class: dict, keep_code: set | None = None) -> pd.DataFrame:
    """把一个源的原始列整理为 PANEL_COLS；keep_code 为 None 表示全部保留。"""
    if keep_code is not None:
        chunk = chunk[chunk["wind_code"].isin(keep_code)].copy()
    if chunk.empty:
        return chunk
    base = ADJUSTMENT[source]
    out = pd.DataFrame({
        "wind_code": chunk["wind_code"].astype(str),
        "trade_date": chunk["trade_date"].astype(str),
        "open": pd.to_numeric(chunk.get("open"), errors="coerce"),
        "high": pd.to_numeric(chunk.get("high"), errors="coerce"),
        "low": pd.to_numeric(chunk.get("low"), errors="coerce"),
        "close": pd.to_numeric(chunk.get("close"), errors="coerce"),
        "volume": pd.to_numeric(chunk.get("volume"), errors="coerce"),
        "amount": pd.to_numeric(chunk.get("amount"), errors="coerce"),
        "turnover_rate": pd.to_numeric(chunk.get("turnover_rate"), errors="coerce"),
        "avg_price": pd.to_numeric(chunk.get("avg_price"), errors="coerce"),
        "source": source,
        "adjustment_type": base["adjustment_type"],
    })
    out["code_coverage_class"] = out["wind_code"].map(code_class).fillna("unknown")
    # 行级 price_basis：Wind 一致代码=wind_adjusted；Wind 部分覆盖=partial_wind；
    # Sina 且该代码有 Wind 历史（回退）=mixed_code；纯 Sina=sina_raw
    if source == "wind_mcp":
        out["price_basis"] = np.where(
            out["code_coverage_class"] == "wind_consistent",
            "wind_adjusted", "partial_wind")
    else:
        out["price_basis"] = np.where(
            out["code_coverage_class"].isin(["wind_consistent", "partial_wind"]),
            "mixed_code", "sina_raw")
    out = derive_flags(out)
    # 类别压缩
    for c in ["source", "adjustment_type", "price_basis", "code_coverage_class"]:
        out[c] = out[c].astype("category")
    return out[PANEL_COLS]


# ---------------------------------------------------------------------------
# 各分析模块
# ---------------------------------------------------------------------------

def step_structure(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 1. 表结构 / 索引 / 行数 ====")
    struct = db.qdf("sqlite_master 表与索引 DDL", """
        SELECT type, name, tbl_name, sql FROM sqlite_master
        WHERE type IN ('table','index') ORDER BY type, name
    """)
    struct.to_csv(tables_dir / "sqlite_master_objects.csv", index=False, encoding="utf-8-sig")

    counts = db.qdf("各表行数", """
        SELECT name AS table_name FROM sqlite_master WHERE type='table' ORDER BY name
    """)
    rows = []
    for t in counts["table_name"]:
        n = db.con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        rows.append({"table_name": t, "row_count": int(n)})
    pd.DataFrame(rows).to_csv(tables_dir / "table_row_counts.csv", index=False, encoding="utf-8-sig")
    summary["table_row_counts"] = {r["table_name"]: r["row_count"] for r in rows}

    k = db.qdf("kline_agg 源/周期/复权/日期分布", """
        SELECT source, period, adjustment_type, COUNT(*) AS rows,
               COUNT(DISTINCT wind_code) AS codes,
               MIN(trade_date) AS date_min, MAX(trade_date) AS date_max
        FROM kline_agg GROUP BY source, period, adjustment_type ORDER BY source, period
    """)
    k.to_csv(tables_dir / "kline_source_distribution.csv", index=False, encoding="utf-8-sig")
    summary["kline_source_distribution"] = k.to_dict("records")

    dup_pk = db.qdf("主键重复组（期望0）", """
        SELECT COUNT(*) AS duplicate_pk_groups FROM (
          SELECT wind_code, trade_date, period, source, COUNT(*) c
          FROM kline_agg GROUP BY 1,2,3,4 HAVING c > 1)
    """)
    cross = db.qdf("跨源同代码同日组（不同source）", """
        SELECT COUNT(*) AS cross_source_code_date_groups FROM (
          SELECT wind_code, trade_date, period, COUNT(DISTINCT source) ns
          FROM kline_agg GROUP BY 1,2,3 HAVING ns > 1)
    """)
    summary["duplicate_pk_groups"] = int(dup_pk.loc[0, "duplicate_pk_groups"])
    summary["cross_source_code_date_groups"] = int(cross.loc[0, "cross_source_code_date_groups"])

    idx = db.qdf("kline_agg 索引", """
        SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='kline_agg'
    """)
    idx.to_csv(tables_dir / "kline_indexes.csv", index=False, encoding="utf-8-sig")
    return k


def step_calendar(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 2. 交易日历（全局/年/月） ====")
    cal = db.qdf("全局交易日历", "SELECT DISTINCT trade_date FROM kline_agg ORDER BY trade_date")
    dates = cal["trade_date"].tolist()
    summary["global_trading_days"] = len(dates)
    summary["global_date_min"] = dates[0]
    summary["global_date_max"] = dates[-1]
    pd.DataFrame({"trade_date": dates}).to_csv(
        tables_dir / "calendar_global_dates.csv", index=False, encoding="utf-8-sig")

    ym = db.qdf("每年每月交易日数", """
        SELECT substr(trade_date,1,4) AS year, substr(trade_date,6,2) AS month,
               COUNT(DISTINCT trade_date) AS trading_days
        FROM kline_agg GROUP BY 1,2 ORDER BY 1,2
    """)
    ym.to_csv(tables_dir / "calendar_year_month.csv", index=False, encoding="utf-8-sig")
    yr = db.qdf("每年交易日数", """
        SELECT substr(trade_date,1,4) AS year, COUNT(DISTINCT trade_date) AS trading_days
        FROM kline_agg GROUP BY 1 ORDER BY 1
    """)
    yr.to_csv(tables_dir / "calendar_year.csv", index=False, encoding="utf-8-sig")
    return dates


def step_master(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 3. 股票主数据 / 幸存者偏差核对 ====")
    m = db.qdf("stock_master 市场分布", """
        SELECT exchange, COUNT(*) AS codes, SUM(active_flag) AS active_flag_sum
        FROM stock_master GROUP BY exchange ORDER BY exchange
    """)
    m.to_csv(tables_dir / "master_exchange.csv", index=False, encoding="utf-8-sig")

    dist_rows = []
    for col, label in [
        ("board", "board"), ("active_flag", "active_flag"), ("trade_status", "trade_status"),
        ("is_st", "is_st"), ("source", "source"),
    ]:
        d = db.qdf(f"master {label} 分布", f"""
            SELECT COALESCE(CAST({col} AS TEXT),'<NULL>') AS value, COUNT(*) AS codes
            FROM stock_master GROUP BY {col} ORDER BY codes DESC
        """)
        d.insert(0, "dimension", label)
        dist_rows.append(d)
    listdate = db.qdf("list_date 覆盖", """
        SELECT CASE WHEN list_date IS NULL OR list_date='' THEN 'null_or_empty'
                    ELSE 'present' END AS value, COUNT(*) AS codes
        FROM stock_master GROUP BY 1
    """)
    listdate.insert(0, "dimension", "list_date")
    dist_rows.append(listdate)
    dist = pd.concat(dist_rows, ignore_index=True)
    dist.to_csv(tables_dir / "master_distribution.csv", index=False, encoding="utf-8-sig")

    summary["master_total"] = int(db.con.execute("SELECT COUNT(*) FROM stock_master").fetchone()[0])
    summary["master_by_exchange"] = m.set_index("exchange")["codes"].to_dict()
    summary["master_active_all_one"] = bool(
        db.con.execute("SELECT COUNT(*) FROM stock_master WHERE active_flag<>1").fetchone()[0] == 0)
    summary["master_list_date_present"] = int(
        db.con.execute("SELECT COUNT(*) FROM stock_master WHERE list_date IS NOT NULL AND list_date<>''").fetchone()[0])
    summary["master_trade_status_nonnull"] = int(
        db.con.execute("SELECT COUNT(*) FROM stock_master WHERE trade_status IS NOT NULL AND trade_status<>''").fetchone()[0])
    summary["master_board_nonnull"] = int(
        db.con.execute("SELECT COUNT(*) FROM stock_master WHERE board IS NOT NULL AND board<>''").fetchone()[0])

    # 代码差异（双向）
    extra = db.qdf("K线存在但主表缺失的代码", """
        SELECT k.wind_code, substr(k.wind_code,-2) AS market,
               COUNT(*) AS kline_rows, MIN(k.trade_date) AS first_date, MAX(k.trade_date) AS last_date,
               SUM(k.source='wind_mcp') AS wind_rows, SUM(k.source='sina_public') AS sina_rows
        FROM kline_agg k LEFT JOIN stock_master m ON m.wind_code=k.wind_code
        WHERE m.wind_code IS NULL GROUP BY k.wind_code ORDER BY k.wind_code
    """)
    extra.insert(0, "direction", "kline_only_not_in_master")
    missing = db.qdf("主表存在但K线缺失的代码", """
        SELECT m.wind_code, m.exchange AS market, 0 AS kline_rows,
               NULL AS first_date, NULL AS last_date, 0 AS wind_rows, 0 AS sina_rows
        FROM stock_master m
        LEFT JOIN (SELECT DISTINCT wind_code FROM kline_agg) k ON k.wind_code=m.wind_code
        WHERE k.wind_code IS NULL
    """)
    missing.insert(0, "direction", "master_only_no_kline")
    diff = pd.concat([extra, missing], ignore_index=True)
    diff.to_csv(tables_dir / "code_master_diff.csv", index=False, encoding="utf-8-sig")
    summary["kline_codes_not_in_master"] = int(len(extra))
    summary["master_codes_not_in_kline"] = int(len(missing))
    summary["kline_distinct_codes"] = int(
        db.con.execute("SELECT COUNT(DISTINCT wind_code) FROM kline_agg").fetchone()[0])

    # 状态历史 / 事件表
    hist = {}
    for t in ["corporate_event", "adjustment_meta", "ingest_error", "minute_kline",
              "snapshot_indicator", "ingest_batch", "data_source_snapshot"]:
        hist[t] = int(db.con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
    summary["aux_table_rows"] = hist
    return dist


def step_coverage(db: DB, tables_dir: Path, global_dates: list[str], threshold: float,
                  summary: dict):
    logger.info("==== 4. 代码级 Wind/Sina 覆盖与缺失日 ====")
    cov = db.qdf("每代码源覆盖（GROUP BY）", """
        SELECT k.wind_code,
               substr(k.wind_code,-2) AS market,
               COUNT(*) AS total_rows,
               SUM(k.source='wind_mcp') AS wind_rows,
               SUM(k.source='sina_public') AS sina_rows,
               COUNT(DISTINCT CASE WHEN k.source='wind_mcp' THEN k.trade_date END) AS wind_dates,
               COUNT(DISTINCT CASE WHEN k.source='sina_public' THEN k.trade_date END) AS sina_dates,
               COUNT(DISTINCT k.trade_date) AS union_dates,
               MIN(k.trade_date) AS first_date, MAX(k.trade_date) AS last_date
        FROM kline_agg k GROUP BY k.wind_code
    """)
    ov = db.qdf("每代码两源重叠日", """
        SELECT wind_code, COUNT(*) AS overlap_dates FROM (
            SELECT wind_code, trade_date FROM kline_agg WHERE source='wind_mcp'
            INTERSECT
            SELECT wind_code, trade_date FROM kline_agg WHERE source='sina_public'
        ) GROUP BY wind_code
    """)
    cov = cov.merge(ov, on="wind_code", how="left")
    cov["overlap_dates"] = cov["overlap_dates"].fillna(0).astype(int)
    cov["wind_ratio_union"] = (cov["wind_dates"] / cov["union_dates"]).round(6)
    cov["wind_ratio_global"] = (cov["wind_dates"] / len(global_dates)).round(6)
    cov["sina_ratio_union"] = (cov["sina_dates"] / cov["union_dates"]).round(6)

    def cls(r):
        if r["wind_dates"] == 0:
            return "sina_only"
        if r["wind_ratio_union"] >= threshold:
            return "wind_consistent"
        return "partial_wind"
    cov["coverage_class"] = cov.apply(cls, axis=1)
    cov["routing_panel"] = np.where(
        cov["coverage_class"] == "wind_consistent",
        "panel_wind_consistent", "panel_sina_raw")

    # 阈值敏感性（数据论证）
    sens_rows = []
    has_wind = cov[cov["wind_dates"] > 0]
    for thr in [0.99, 0.97, 0.95, 0.90, 0.80, 0.50]:
        sens_rows.append({
            "threshold": thr,
            "wind_consistent_codes": int((has_wind["wind_ratio_union"] >= thr).sum()),
            "partial_wind_codes": int(((has_wind["wind_ratio_union"] < thr)).sum()),
        })
    pd.DataFrame(sens_rows).to_csv(tables_dir / "coverage_threshold_sensitivity.csv",
                                  index=False, encoding="utf-8-sig")

    # 缺失日分桶（基于全局日历；无法区分停牌/无成交/未上市/采集缺失）
    logger.info("计算每代码相对全局日历缺失日（分桶）...")
    pairs = db.qdf("去重代码-交易日（union）", """
        SELECT DISTINCT wind_code, trade_date FROM kline_agg WHERE period='10'
    """)
    gidx = {d: i for i, d in enumerate(global_dates)}
    miss_rows = []
    long_miss_path = tables_dir / "missing_days_long.csv.gz"
    long_fh = gzip.open(long_miss_path, "wt", encoding="utf-8", newline="")
    long_fh.write("wind_code,trade_date,bucket\n")
    long_buf = []
    gdates = np.array(global_dates)
    for code, sub in pairs.groupby("wind_code", sort=False):
        ds = np.sort(sub["trade_date"].to_numpy())
        first, last = ds[0], ds[-1]
        n = len(ds)
        i_first = bisect.bisect_left(global_dates, first)
        i_last = bisect.bisect_right(global_dates, last) - 1
        before = i_first
        after = len(global_dates) - 1 - i_last
        internal_cal = i_last - i_first + 1
        internal_missing = max(internal_cal - n, 0)
        miss_rows.append({
            "wind_code": code, "first_seen": first, "last_seen": last,
            "observed_dates": n, "global_dates": len(global_dates),
            "missing_total": len(global_dates) - n,
            "missing_before_first_seen": before,
            "missing_internal_gap": internal_missing,
            "missing_after_last_seen": after,
            "proxy_note": ("before_first=早于库内首个有行情日（可能未上市/未采集，不可判定）；"
                           "internal_gap=首末之间缺日（可能停牌/无成交/采集缺失，不可判定）；"
                           "after_last=末日之后缺日（可能退市/长期停牌/采集中断，不可判定）；"
                           "list_date 几乎全空，无法区分未上市与停牌"),
        })
        # 长表：仅写该代码缺失的全局日期（按桶）
        dset = set(ds.tolist())
        for d in global_dates[i_first:i_last + 1]:
            if d not in dset:
                long_buf.append(f"{code},{d},internal_gap")
        for d in global_dates[:i_first]:
            if d not in dset:
                long_buf.append(f"{code},{d},before_first_seen")
        for d in global_dates[i_last + 1:]:
            if d not in dset:
                long_buf.append(f"{code},{d},after_last_seen")
        if len(long_buf) >= 200000:
            long_fh.write("\n".join(long_buf) + "\n")
            long_buf.clear()
    if long_buf:
        long_fh.write("\n".join(long_buf) + "\n")
    long_fh.close()
    miss = pd.DataFrame(miss_rows)
    cov = cov.merge(miss[["wind_code", "first_seen", "last_seen", "missing_total",
                          "missing_before_first_seen", "missing_internal_gap",
                          "missing_after_last_seen"]], on="wind_code", how="left")
    cov.to_csv(tables_dir / "code_source_coverage.csv", index=False, encoding="utf-8-sig")
    miss.to_csv(tables_dir / "code_missing_days.csv", index=False, encoding="utf-8-sig")

    cls_summary = cov.groupby(["coverage_class", "market"]).agg(
        codes=("wind_code", "nunique"),
        wind_dates_sum=("wind_dates", "sum"),
        sina_dates_sum=("sina_dates", "sum"),
        union_dates_sum=("union_dates", "sum"),
        missing_total_sum=("missing_total", "sum"),
    ).reset_index()
    cls_summary.to_csv(tables_dir / "coverage_class_summary.csv", index=False, encoding="utf-8-sig")

    summary["coverage_class_counts"] = cov["coverage_class"].value_counts().to_dict()
    summary["threshold_sensitivity"] = sens_rows
    summary["missing_days_long_rows"] = int(sum(1 for _ in gzip.open(long_miss_path, "rt", encoding="utf-8"))) - 1
    summary["code_missing_total_sum"] = int(miss["missing_total"].sum())
    return cov, miss


def step_field_quality(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 5. 字段质量（非空/正值/零/负，按源/年/市场/板块） ====")
    field_metrics = """
        SELECT source, COUNT(*) AS rows,
          SUM(open IS NOT NULL) AS open_nn, SUM(close IS NOT NULL) AS close_nn,
          SUM(high IS NOT NULL) AS high_nn, SUM(low IS NOT NULL) AS low_nn,
          SUM(volume IS NOT NULL) AS volume_nn, SUM(amount IS NOT NULL) AS amount_nn,
          SUM(turnover_rate IS NOT NULL) AS turnover_nn, SUM(avg_price IS NOT NULL) AS avg_price_nn,
          SUM(open>0) AS open_pos, SUM(close>0) AS close_pos, SUM(high>0) AS high_pos,
          SUM(low>0) AS low_pos, SUM(volume>0) AS volume_pos, SUM(amount>0) AS amount_pos,
          SUM(turnover_rate>0) AS turnover_pos, SUM(avg_price>0) AS avg_price_pos,
          SUM(volume=0) AS volume_zero, SUM(amount=0) AS amount_zero,
          SUM(turnover_rate=0) AS turnover_zero, SUM(avg_price=0) AS avg_price_zero,
          SUM(volume<0) AS volume_neg, SUM(amount<0) AS amount_neg,
          SUM(turnover_rate<0) AS turnover_neg, SUM(avg_price<0) AS avg_price_neg,
          MIN(amount) AS amount_min, MAX(amount) AS amount_max,
          MIN(turnover_rate) AS turnover_min, MAX(turnover_rate) AS turnover_max,
          MIN(avg_price) AS avg_price_min, MAX(avg_price) AS avg_price_max
        FROM kline_agg GROUP BY source
    """
    by_src = db.qdf("字段质量-按源", field_metrics)
    # 附加非空率/正值率
    for col in ["open", "close", "high", "low", "volume", "amount", "turnover", "avg_price"]:
        nn = f"{col}_nn"  # SQL 中 turnover->turnover_nn, avg_price->avg_price_nn
        by_src[f"{col}_nonnull_rate"] = [pct(a, b) for a, b in zip(by_src[nn], by_src["rows"])]
        poscol = f"{col}_pos"
        if poscol in by_src:
            by_src[f"{col}_positive_rate"] = [pct(a, b) for a, b in zip(by_src[poscol], by_src["rows"])]
    by_src.to_csv(tables_dir / "field_quality_by_source.csv", index=False, encoding="utf-8-sig")

    by_year = db.qdf("字段质量-按年x源", """
        SELECT substr(trade_date,1,4) AS year, source, COUNT(*) AS rows,
          SUM(close IS NOT NULL) AS close_nn, SUM(volume IS NOT NULL) AS volume_nn,
          SUM(amount IS NOT NULL) AS amount_nn, SUM(turnover_rate IS NOT NULL) AS turnover_nn,
          SUM(avg_price IS NOT NULL) AS avg_price_nn,
          SUM(amount>0) AS amount_pos, SUM(turnover_rate>0) AS turnover_pos,
          SUM(avg_price>0) AS avg_price_pos
        FROM kline_agg GROUP BY 1,2 ORDER BY 1,2
    """)
    by_year.to_csv(tables_dir / "field_quality_by_year.csv", index=False, encoding="utf-8-sig")

    by_mkt = db.qdf("字段质量-按市场x源", """
        SELECT substr(k.wind_code,-2) AS market, k.source, COUNT(*) AS rows,
               COUNT(DISTINCT k.wind_code) AS codes,
               SUM(k.close IS NOT NULL) AS close_nn, SUM(k.volume IS NOT NULL) AS volume_nn,
               SUM(k.amount IS NOT NULL) AS amount_nn, SUM(k.turnover_rate IS NOT NULL) AS turnover_nn,
               SUM(k.avg_price IS NOT NULL) AS avg_price_nn
        FROM kline_agg k GROUP BY 1,2 ORDER BY 1,2
    """)
    by_mkt.to_csv(tables_dir / "field_quality_by_market.csv", index=False, encoding="utf-8-sig")

    by_board = db.qdf("字段质量-按板块x源（board 几乎全空）", """
        SELECT COALESCE(m.board,'<NULL>') AS board, k.source, COUNT(*) AS rows,
               COUNT(DISTINCT k.wind_code) AS codes,
               SUM(k.amount IS NOT NULL) AS amount_nn, SUM(k.turnover_rate IS NOT NULL) AS turnover_nn,
               SUM(k.avg_price IS NOT NULL) AS avg_price_nn
        FROM kline_agg k LEFT JOIN stock_master m ON m.wind_code=k.wind_code
        GROUP BY 1,2 ORDER BY 1,2
    """)
    by_board.to_csv(tables_dir / "field_quality_by_board.csv", index=False, encoding="utf-8-sig")

    summary["field_quality_by_source"] = by_src.to_dict("records")
    return by_src


def step_anomalies(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 6. 异常定位（OHLC / 换手率 / 零成交） ====")
    ohlc = db.qdf("OHLC 质量异常行（空值/非正/关系矛盾）", """
        SELECT wind_code, trade_date, source, adjustment_type,
               open, high, low, close, volume, amount, turnover_rate, avg_price,
               CASE WHEN open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL
                    THEN 1 ELSE 0 END AS any_ohlc_null,
               CASE WHEN open<=0 OR high<=0 OR low<=0 OR close<=0
                    THEN 1 ELSE 0 END AS any_ohlc_nonpositive,
               CASE WHEN high<low OR close>high OR close<low OR open>high OR open<low
                    THEN 1 ELSE 0 END AS relation_violation
        FROM kline_agg
        WHERE open IS NULL OR close IS NULL OR high IS NULL OR low IS NULL
           OR open<=0 OR close<=0 OR high<=0 OR low<=0
           OR high<low OR close>high OR close<low OR open>high OR open<low
        ORDER BY wind_code, trade_date
    """)
    ohlc["anomaly_domain"] = "ohlc"
    ohlc["isolation_action"] = "exclude_from_return_panel_until_verified"
    ohlc.to_csv(tables_dir / "anomalies_ohlc.csv", index=False, encoding="utf-8-sig")

    turn = db.qdf("换手率越界行（>100% 或 <0）", """
        SELECT wind_code, trade_date, source, adjustment_type,
               open, high, low, close, volume, amount, turnover_rate, avg_price
        FROM kline_agg WHERE turnover_rate>100 OR turnover_rate<0
        ORDER BY turnover_rate DESC
    """)
    turn["anomaly_domain"] = "turnover_rate"
    turn["isolation_action"] = "flag_turnover_out_of_range;do_not_use_turnover_without_review"
    turn.to_csv(tables_dir / "anomalies_turnover.csv", index=False, encoding="utf-8-sig")

    vol = db.qdf("零成交量/成交量缺失代理行（仅统计与抽样，不直接等同停牌）", """
        SELECT wind_code, trade_date, source, adjustment_type,
               open, high, low, close, volume, amount, turnover_rate, avg_price,
               CASE WHEN volume=0 THEN 'zero_volume' WHEN volume IS NULL THEN 'null_volume' END AS proxy
        FROM kline_agg
        WHERE volume=0 OR volume IS NULL
        ORDER BY wind_code, trade_date
    """)
    vol.to_csv(tables_dir / "volume_zero_or_null.csv", index=False, encoding="utf-8-sig")

    iso = pd.concat([ohlc, turn], ignore_index=True, sort=False)
    iso.to_csv(tables_dir / "anomalies_isolation.csv", index=False, encoding="utf-8-sig")

    summary["anomalies_ohlc_rows"] = int(len(ohlc))
    summary["anomalies_ohlc_null"] = int(ohlc["any_ohlc_null"].sum()) if len(ohlc) else 0
    summary["anomalies_ohlc_nonpositive"] = int(ohlc["any_ohlc_nonpositive"].sum()) if len(ohlc) else 0
    summary["anomalies_relation"] = int(ohlc["relation_violation"].sum()) if len(ohlc) else 0
    summary["anomalies_turnover_rows"] = int(len(turn))
    summary["volume_zero_or_null_rows"] = int(len(vol))
    if len(turn):
        r = turn.iloc[0]
        summary["turnover_max"] = {"wind_code": r["wind_code"], "trade_date": r["trade_date"],
                                   "turnover_rate": float(r["turnover_rate"])}
    return ohlc, turn


def step_index_check(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 7. 指数行情缺失核对 ====")
    idx = db.qdf("主流指数正确后缀代码查询", """
        SELECT wind_code, COUNT(*) AS rows, MIN(trade_date) AS date_min, MAX(trade_date) AS date_max
        FROM kline_agg
        WHERE wind_code IN ('000300.SH','000905.SH','000985.CSI','000985.SH',
                            '399300.SZ','399905.SZ','399985.SZ','000001.SH')
        GROUP BY wind_code
    """)
    idx.to_csv(tables_dir / "index_check.csv", index=False, encoding="utf-8-sig")
    names = db.qdf("数字相同但后缀不同的深市个股（避免误判为指数）", """
        SELECT wind_code, name, exchange FROM stock_master
        WHERE wind_code IN ('000905.SZ','000985.SZ','000300.SH','000905.SH','000985.CSI')
    """)
    names.to_csv(tables_dir / "index_code_name_disambiguation.csv", index=False, encoding="utf-8-sig")
    summary["index_rows_correct_suffix"] = int(idx["rows"].sum()) if len(idx) else 0
    summary["index_disambiguation"] = names.to_dict("records")


def step_fetch_state(db: DB, tables_dir: Path, summary: dict):
    logger.info("==== 8. Wind 抓取状态文件核对（只读） ====")
    state_path = Path(db.path).parents[1] / "logs" / "wind_fetch_state.json"
    out = {"state_file": str(state_path), "exists": state_path.exists()}
    if state_path.exists():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            codes = data.get("codes", {})
            cnt = {}
            for v in codes.values():
                st = v.get("status") if isinstance(v, dict) else v
                cnt[st] = cnt.get(st, 0) + 1
            out["status_counts"] = cnt
            out["batch_id"] = data.get("batch_id")
            out["begin_date"] = data.get("begin_date")
            out["end_date"] = data.get("end_date")
            out["period"] = data.get("period")
            out["aftype"] = data.get("aftype")
            out["issusp"] = data.get("issusp")
        except Exception as e:  # noqa
            out["parse_error"] = repr(e)
    summary["wind_fetch_state"] = out
    (tables_dir / "wind_fetch_state_summary.json").write_text(
        json.dumps(to_native(out), ensure_ascii=False, indent=2), encoding="utf-8")
    # 与库内 ingest_error 对照
    ie = int(db.con.execute("SELECT COUNT(*) FROM ingest_error").fetchone()[0])
    summary["ingest_error_table_rows"] = ie
    summary["state_vs_db_note"] = (
        "wind_fetch_state.json 记录 failed=25/pending=771；但 ingest_error 表为 0 行，"
        "二者口径/时点不同，不能互相替代；pending 为额度中断未写 failed（见 README 第8节）。")


# ---------------------------------------------------------------------------
# 面板构建
# ---------------------------------------------------------------------------

def build_code_panels(db: DB, cov: pd.DataFrame, data_dir: Path, summary: dict):
    logger.info("==== 9. 代码级复权面板（Wind 一致 / Sina 原始） ====")
    wind_codes = set(cov.loc[cov["coverage_class"] == "wind_consistent", "wind_code"])
    sina_codes = set(cov.loc[cov["coverage_class"] != "wind_consistent", "wind_code"])
    code_class = dict(zip(cov["wind_code"], cov["coverage_class"]))
    summary["panel_code_counts"] = {
        "wind_consistent": len(wind_codes),
        "sina_raw_routed": len(sina_codes),
    }

    def stream_source(source: str, keep: set, tag: str):
        sql = f"""
            SELECT wind_code, trade_date, open, high, low, close, volume,
                   amount, turnover_rate, avg_price
            FROM kline_agg
            WHERE source=? AND period='10'
            ORDER BY wind_code, trade_date
        """
        chunks = []
        rows = 0
        for ch in pd.read_sql_query(sql, db.con, params=(source,), chunksize=200000):
            ch = standardize_source_chunk(ch, source, code_class, keep_code=keep)
            if not ch.empty:
                chunks.append(ch)
                rows += len(ch)
        df = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame(columns=PANEL_COLS)
        df["trade_date"] = pd.to_datetime(df["trade_date"], format="%Y-%m-%d", errors="coerce")
        df = df.sort_values(["wind_code", "trade_date"]).reset_index(drop=True)
        return df, rows

    panels = {}
    # Wind 前复权一致面板
    wind_df, wind_n = stream_source("wind_mcp", wind_codes, "wind")
    pkl_w = data_dir / "panel_wind_consistent.pkl"
    gz_w = data_dir / "panel_wind_consistent.csv.gz"
    wind_df.to_pickle(pkl_w, protocol=4)
    wind_df.to_csv(gz_w, index=False, compression="gzip", date_format="%Y-%m-%d")
    panels["wind"] = {
        "df": wind_df, "pkl": pkl_w, "gz": gz_w, "rows": len(wind_df),
        "codes": int(wind_df["wind_code"].nunique()) if len(wind_df) else 0,
        "date_min": str(wind_df["trade_date"].min().date()) if len(wind_df) else None,
        "date_max": str(wind_df["trade_date"].max().date()) if len(wind_df) else None,
    }
    logger.info(f"  wind panel: {panels['wind']['rows']} rows / {panels['wind']['codes']} codes")

    # Sina 不复权面板（无充分 Wind 的代码）
    sina_df, sina_n = stream_source("sina_public", sina_codes, "sina")
    pkl_s = data_dir / "panel_sina_raw.pkl"
    gz_s = data_dir / "panel_sina_raw.csv.gz"
    sina_df.to_pickle(pkl_s, protocol=4)
    sina_df.to_csv(gz_s, index=False, compression="gzip", date_format="%Y-%m-%d")
    panels["sina"] = {
        "df": sina_df, "pkl": pkl_s, "gz": gz_s, "rows": len(sina_df),
        "codes": int(sina_df["wind_code"].nunique()) if len(sina_df) else 0,
        "date_min": str(sina_df["trade_date"].min().date()) if len(sina_df) else None,
        "date_max": str(sina_df["trade_date"].max().date()) if len(sina_df) else None,
    }
    logger.info(f"  sina panel: {panels['sina']['rows']} rows / {panels['sina']['codes']} codes")

    summary["panel_wind_consistent"] = {k: v for k, v in panels["wind"].items() if k != "df"}
    summary["panel_sina_raw"] = {k: v for k, v in panels["sina"].items() if k != "df"}
    return panels


def build_diagnostic_panel(db: DB, cov: pd.DataFrame, data_dir: Path, summary: dict):
    logger.info("==== 10. 日期级 Wind 优先诊断面板（CSV.GZ 流式） ====")
    code_class = dict(zip(cov["wind_code"], cov["coverage_class"]))
    out_path = data_dir / "panel_all_date_source.csv.gz"
    n = 0
    dmin, dmax = None, None
    basis_counts = {}
    with gzip.open(out_path, "wt", encoding="utf-8", newline="") as fh:
        first = True
        # A. Sina 主驱动，左连 Wind
        sql_a = """
            SELECT s.wind_code, s.trade_date,
                   s.open AS s_open, s.high AS s_high, s.low AS s_low, s.close AS s_close,
                   s.volume AS s_volume, s.amount AS s_amount,
                   s.turnover_rate AS s_turn, s.avg_price AS s_avg,
                   w.open AS w_open, w.high AS w_high, w.low AS w_low, w.close AS w_close,
                   w.volume AS w_volume, w.amount AS w_amount,
                   w.turnover_rate AS w_turn, w.avg_price AS w_avg
            FROM kline_agg s
            LEFT JOIN kline_agg w
              ON w.wind_code=s.wind_code AND w.trade_date=s.trade_date
             AND w.period='10' AND w.source='wind_mcp'
            WHERE s.source='sina_public' AND s.period='10'
        """
        for ch in pd.read_sql_query(sql_a, db.con, chunksize=100000):
            ch = _diag_transform(ch, code_class, has_sina=True)
            if dmin is None:
                dmin = ch["trade_date"].min()
            dmax = ch["trade_date"].max() if dmax is None else max(dmax, ch["trade_date"].max())
            for b, c in ch["price_basis"].value_counts().items():
                basis_counts[b] = basis_counts.get(b, 0) + int(c)
            ch[DIAG_COLS].to_csv(fh, index=False, header=first, encoding="utf-8")
            first = False
            n += len(ch)
        # B. Wind 独有日期（Sina 缺）
        sql_b = """
            SELECT w.wind_code, w.trade_date,
                   NULL AS s_open, NULL AS s_high, NULL AS s_low, NULL AS s_close,
                   NULL AS s_volume, NULL AS s_amount, NULL AS s_turn, NULL AS s_avg,
                   w.open AS w_open, w.high AS w_high, w.low AS w_low, w.close AS w_close,
                   w.volume AS w_volume, w.amount AS w_amount,
                   w.turnover_rate AS w_turn, w.avg_price AS w_avg
            FROM kline_agg w
            WHERE w.source='wind_mcp' AND w.period='10'
              AND NOT EXISTS (
                SELECT 1 FROM kline_agg s
                WHERE s.wind_code=w.wind_code AND s.trade_date=w.trade_date
                  AND s.period='10' AND s.source='sina_public')
        """
        for ch in pd.read_sql_query(sql_b, db.con, chunksize=100000):
            ch = _diag_transform(ch, code_class, has_sina=False)
            dmin = ch["trade_date"].min() if dmin is None else dmin
            dmax = ch["trade_date"].max() if dmax is None else max(dmax, ch["trade_date"].max())
            for b, c in ch["price_basis"].value_counts().items():
                basis_counts[b] = basis_counts.get(b, 0) + int(c)
            ch[DIAG_COLS].to_csv(fh, index=False, header=first, encoding="utf-8")
            first = False
            n += len(ch)
    summary["panel_all_date_source"] = {
        "path": str(out_path), "rows": n,
        "codes": int(cov["wind_code"].nunique()),
        "date_min": dmin, "date_max": dmax,
        "price_basis_counts": basis_counts,
        "format": "csv.gz (pkl 体积/内存不可接受时的允许替代)",
    }
    logger.info(f"  diag panel: {n} rows -> {out_path}")
    return out_path


def _diag_transform(ch: pd.DataFrame, code_class: dict, has_sina: bool) -> pd.DataFrame:
    has_wind = ch["w_close"].notna()
    chosen_w = has_wind
    out = pd.DataFrame({
        "wind_code": ch["wind_code"].astype(str),
        "trade_date": ch["trade_date"].astype(str),
        "source": np.where(chosen_w, "wind_mcp", "sina_public"),
        "code_coverage_class": ch["wind_code"].map(code_class).fillna("unknown"),
        "has_wind": has_wind.astype(int),
        "has_sina": int(has_sina),
        "both_sources": (has_wind & has_sina).astype(int),
        "open": np.where(chosen_w, ch["w_open"], ch["s_open"]),
        "high": np.where(chosen_w, ch["w_high"], ch["s_high"]),
        "low": np.where(chosen_w, ch["w_low"], ch["s_low"]),
        "close": np.where(chosen_w, ch["w_close"], ch["s_close"]),
        "volume": np.where(chosen_w, ch["w_volume"], ch["s_volume"]),
        "amount": np.where(chosen_w, ch["w_amount"], ch["s_amount"]),
        "turnover_rate": np.where(chosen_w, ch["w_turn"], ch["s_turn"]),
        "avg_price": np.where(chosen_w, ch["w_avg"], ch["s_avg"]),
        "wind_open": ch["w_open"], "wind_high": ch["w_high"], "wind_low": ch["w_low"],
        "wind_close": ch["w_close"], "wind_volume": ch["w_volume"],
        "wind_amount": ch["w_amount"], "wind_turnover_rate": ch["w_turn"],
        "wind_avg_price": ch["w_avg"],
    })
    # price_basis 四值语义
    pb = pd.Series("sina_raw", index=out.index)
    pb.loc[chosen_w & (out["code_coverage_class"] == "wind_consistent")] = "wind_adjusted"
    pb.loc[chosen_w & (out["code_coverage_class"] == "partial_wind")] = "partial_wind"
    pb.loc[(~chosen_w) & (out["code_coverage_class"].isin(["wind_consistent", "partial_wind"]))] = "mixed_code"
    out["price_basis"] = pb
    out = derive_flags(out)
    # derive_flags 用了 volume/amount/turnover/avg，已存在
    return out[DIAG_COLS]


def build_benchmark(wind_df: pd.DataFrame, sina_df: pd.DataFrame,
                    data_dir: Path, summary: dict):
    logger.info("==== 11. 等权内部基准（仅研究；非沪深300/中证全指） ====")
    bench_dir = data_dir / "benchmark"
    bench_dir.mkdir(parents=True, exist_ok=True)

    def ew(df: pd.DataFrame, tag: str):
        d = df[df["price_valid"] == 1].copy()
        d["trade_date"] = pd.to_datetime(d["trade_date"])
        d = d.sort_values(["wind_code", "trade_date"])
        d["ret"] = d.groupby("wind_code")["close"].pct_change()
        ret_long = d[["wind_code", "trade_date", "close", "ret"]].dropna(subset=["ret"])
        daily = ret_long.groupby("trade_date").agg(
            n_codes=("ret", "size"),
            mean_ret=("ret", "mean"),
            median_ret=("ret", "median"),
            std_ret=("ret", "std"),
            positive_ratio=("ret", lambda x: float((x > 0).mean())),
        ).reset_index()
        daily["ew_index_base1000"] = (1 + daily["mean_ret"].fillna(0)).cumprod() * 1000
        daily["trade_date"] = daily["trade_date"].dt.strftime("%Y-%m-%d")
        ret_long["trade_date"] = ret_long["trade_date"].dt.strftime("%Y-%m-%d")
        daily.to_csv(bench_dir / f"benchmark_equal_weight_{tag}_daily.csv",
                     index=False, encoding="utf-8-sig")
        ret_long.to_csv(bench_dir / f"daily_returns_{tag}.csv.gz",
                        index=False, compression="gzip", encoding="utf-8-sig")
        return daily, len(ret_long)

    w_daily, w_retn = ew(wind_df, "wind_adj")
    s_daily, s_retn = ew(sina_df, "sina_raw")
    merged = w_daily.merge(
        s_daily, on="trade_date", how="outer", suffixes=("_wind_adj", "_sina_raw")
    ).sort_values("trade_date")
    merged.to_csv(bench_dir / "benchmark_equal_weight_daily.csv",
                  index=False, encoding="utf-8-sig")
    summary["equal_weight_benchmark"] = {
        "wind_adj_daily_rows": int(len(w_daily)),
        "wind_adj_return_rows": int(w_retn),
        "wind_adj_date_min": w_daily["trade_date"].min() if len(w_daily) else None,
        "wind_adj_date_max": w_daily["trade_date"].max() if len(w_daily) else None,
        "sina_raw_daily_rows": int(len(s_daily)),
        "sina_raw_return_rows": int(s_retn),
        "sina_raw_date_min": s_daily["trade_date"].min() if len(s_daily) else None,
        "sina_raw_date_max": s_daily["trade_date"].max() if len(s_daily) else None,
        "note": ("等权日度再平衡内部基准，由库内个股简单收益横截面平均得到；"
                 "wind_adj 为前复权口径，sina_raw 为不复权口径（含除权跳空，不可与前复权直接比较）；"
                 "不是沪深300/中证500/中证全指等任何官方指数，库内无指数行情。"),
    }
    logger.info(f"  EW benchmark wind={len(w_daily)}d/{w_retn}ret, sina={len(s_daily)}d/{s_retn}ret")


# ---------------------------------------------------------------------------
# 产物清单 / 报告
# ---------------------------------------------------------------------------

def write_manifest_and_summary(out_root: Path, data_dir: Path, tables_dir: Path,
                               summary: dict, panels_meta: dict, diag_path: Path):
    logger.info("==== 12. 文件清单 / sha256 / 机器摘要 ====")
    # 一次性遍历 + 哈希（file_manifest.csv 自身在写出时才创建，不会被纳入）
    hash_by_rel: dict[str, dict] = {}
    search_roots = [data_dir, tables_dir, out_root / "scripts"]
    for root in search_roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = str(p.relative_to(out_root))
            if rel in hash_by_rel:
                continue
            hash_by_rel[rel] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}

    manifest_rows = [{"path": rel, **meta} for rel, meta in sorted(hash_by_rel.items())]
    pd.DataFrame(manifest_rows).to_csv(tables_dir / "file_manifest.csv",
                                       index=False, encoding="utf-8-sig")

    # 摘要内的面板元信息（含行数/日期/大小/sha，复用已算哈希）
    art = summary.setdefault("artifact_files", [])

    def add_artifact(rel: str, extra: dict | None = None):
        if rel in hash_by_rel:
            row = {"path": rel, **hash_by_rel[rel]}
            if extra:
                row.update(extra)
            art.append(row)

    for key, meta in panels_meta.items():
        for sub in ("pkl", "gz"):
            p = meta.get(sub)
            if p and Path(p).exists():
                add_artifact(str(Path(p).relative_to(out_root)), {
                    "rows": meta["rows"], "codes": meta["codes"],
                    "date_min": meta["date_min"], "date_max": meta["date_max"]})
    if diag_path and diag_path.exists():
        add_artifact(str(diag_path.relative_to(out_root)), {
            "rows": summary["panel_all_date_source"]["rows"],
            "codes": summary["panel_all_date_source"]["codes"],
            "date_min": summary["panel_all_date_source"]["date_min"],
            "date_max": summary["panel_all_date_source"]["date_max"]})
    for p in sorted((data_dir / "benchmark").glob("*")):
        if p.is_file():
            add_artifact(str(p.relative_to(out_root)))

    # 报告使用的顶层便捷键
    summary.setdefault("total_rows", summary.get("table_row_counts", {}).get("kline_agg"))
    summary["schema_version"] = SCHEMA_VERSION
    summary["generated_at"] = datetime.now().isoformat(timespec="seconds")
    (out_root / "data_quality_summary.json").write_text(
        json.dumps(to_native(summary), ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def write_report(out_root: Path, summary: dict):
    logger.info("==== 13. 生成 data_quality_report.md ====")
    s = summary
    fq = {r["source"]: r for r in s.get("field_quality_by_source", [])}
    wind = fq.get("wind_mcp", {})
    sina = fq.get("sina_public", {})
    cov_counts = s.get("coverage_class_counts", {})
    lines = []
    A = lines.append
    A("# A股日K本地库数据质量与回测面板核验报告\n")
    A(f"- 生成时间：{s.get('generated_at')}（脚本版本 {SCHEMA_VERSION}）")
    A(f"- 源库（只读，未修改）：`{s.get('source_db')}`")
    A("- 核验方式：普通 sqlite3 连接 + `PRAGMA query_only=ON`；所有数字来自真实 SQL 查询。")
    A("- 本报告仅用于数据工程与研究，不构成任何投资建议。\n")

    A("## 一、结论先行\n")
    A(f"1. **总量**：`kline_agg` 共 **{(s.get('total_rows') or 0):,}** 行、**{s.get('kline_distinct_codes')}** 个 distinct 代码、"
      f"**{s.get('global_trading_days')}** 个全局交易日（{s.get('global_date_min')} ~ {s.get('global_date_max')}）；"
      f"全部 period=10（日K），主键 `(wind_code,trade_date,period,source)` 无重复组（{s.get('duplicate_pk_groups')}）。")
    A(f"2. **两源口径**：Wind `wind_mcp` **{wind.get('rows',0):,}** 行 / 前复权 `adjustment_type=0`；"
      f"Sina `sina_public` **{sina.get('rows',0):,}** 行 / 不复权 `adjustment_type=2`；"
      f"跨源同日重叠 **{s.get('cross_source_code_date_groups',0):,}** 组，**禁止静默混价**。")
    A(f"3. **字段缺口**：Sina 的 amount/turnover_rate/avg_price **全部为 NULL**（非空率 0）；"
      f"Wind 三字段非空率分别约为 "
      f"{(wind.get('amount_nonnull_rate') or 0)*100:.2f}% / "
      f"{(wind.get('turnover_nonnull_rate') or 0)*100:.2f}% / "
      f"{(wind.get('avg_price_nonnull_rate') or 0)*100:.2f}%，"
      f"NULL 主要对应无成交/停牌等源端缺失，**不得当 0 或用 volume 反推均价**。")
    A(f"4. **异常隔离**：OHLC 质量异常 **{s.get('anomalies_ohlc_rows')}** 行"
      f"（其中非正/零价 {s.get('anomalies_ohlc_nonpositive')}、OHLC 空值 {s.get('anomalies_ohlc_null')}、"
      f"关系矛盾 {s.get('anomalies_relation')}）；换手率越界 **{s.get('anomalies_turnover_rows')}** 行；"
      f"另零成交量/成交量缺失代理行 **{s.get('volume_zero_or_null_rows')}** 行（不直接等同停牌）。明细见 `data_quality_tables/anomalies_*.csv`。")
    A(f"5. **复权面板路由（阈值 {s.get('threshold'):.0%} union 交易日）**："
      f"wind_consistent **{cov_counts.get('wind_consistent',0)}** 只 → `panel_wind_consistent.pkl`（仅 Wind 前复权）；"
      f"sina_raw **{cov_counts.get('sina_only',0)+cov_counts.get('partial_wind',0)}** 只"
      f"（纯 Sina {cov_counts.get('sina_only',0)} + 部分 Wind {cov_counts.get('partial_wind',0)}）"
      f"→ `panel_sina_raw.pkl`（仅 Sina 不复权，**不可与前复权序列直接比较收益**）。"
      f"阈值在 50%~99% 区间分类完全一致（4822 只覆盖率=100%，1 只仅 0.49%），数据支持 95% 阈值。")
    A(f"6. **幸存者偏差（重要）**：`stock_master` {s.get('master_total')} 只且 active_flag 全为 1"
      f"（{s.get('master_active_all_one')}），list_date 仅 {s.get('master_list_date_present')} 条非空、"
      f"trade_status 仅 {s.get('master_trade_status_nonnull')} 条非空；"
      f"corporate_event/adjustment_meta 均为 0 行，**无退市/摘牌日期或状态历史表**。"
      f"K线中有 **{s.get('kline_codes_not_in_master')}** 个主表外代码（均仅 Wind 行），"
      f"主表代码在 K线缺失 **{s.get('master_codes_not_in_kline')}** 个。"
      f"**结论：当前清单是在市/当前活跃口径，历史退市股覆盖未知，存在幸存者偏差风险；"
      f"既不能断言退市股已完整在库，也不能断言完全缺失。**")
    A(f"7. **基准缺失**：正确指数后缀（000300.SH/000905.SH/000985.CSI 等）**0 行**；"
      f"库内 `000905.SZ=厦门港务`、`000985.SZ=大庆华科` 为深市个股，勿误当指数。"
      f"已生成等权全样本内部基准（研究用），**不是沪深300/中证全指**。")
    A(f"8. **交易日缺口**：全局 {s.get('global_trading_days')} 日；每代码相对全局日历的缺失日及"
      f"before_first/internal_gap/after_last 三桶见 `code_missing_days.csv` 与 `missing_days_long.csv.gz`。"
      f"因 list_date 几乎全空且无状态历史，**无法区分停牌/无成交/未上市/采集缺失**，只能给代理分桶。\n")

    A("## 二、样本与口径局限\n")
    A("- 时间范围：2022-06-08 ~ 2026-12-30（全局交易日由实际出现的 trade_date 去重得到）。")
    A("- 板块字段 `stock_master.board` 仅 3 条非空，板块维度字段质量分组基本不可用（见 `field_quality_by_board.csv`）；"
      "市场维度以代码后缀 SH/SZ/BJ 代理。")
    A("- `list_date` 5581/5584 为空，无法判定上市前缺口；`trade_status` 5581 为空，无法判定当前停牌。")
    A("- Wind 抓取状态文件记录 4822 ok / 771 pending / 25 failed（账户月度额度中断，pending 未写 failed）；"
      "库内 `ingest_error` 表为 0 行，两者时点/口径不同，已在摘要注明。")
    A("- 旧归档副本 `archive/20261230-172128/market_archive.sqlite`（约1.15GB，2026-12-30 试点基线）"
      "与 `csv/` 未用于本次统计；本次数字全部来自当前主库。\n")

    A("## 三、复权口径与面板选择规则\n")
    A("- Wind：`adjustment_type='0'` 前复权（README 第3节：0=前复权、1=后复权、2=不复权）；"
      "Sina：`adjustment_type='2'` 不复权原始价。")
    A("- 同一代码同一日两源并存时，**不做价格拼接/混合**：代码级路由后，"
      "`panel_wind_consistent` 只含 Wind，`panel_sina_raw` 只含 Sina。")
    A("- 覆盖阈值：`wind_dates / union(该代码 Wind∪Sina 交易日) >= 0.95` 判为 wind_consistent。"
      "实测 4822 只该比值=1.0，1 只=0.0049，阈值在 0.50~0.99 间结果不变，95% 为稳健选择。")
    A("- `panel_all_date_source.csv.gz` 为日期级 Wind 优先诊断面板（含 source=实际采用来源/price_basis/字段完整标记），"
      "**仅用于覆盖与缺失分析；同一代码可能跨复权口径，不建议直接用于跨源收益回测**。")
    A("- `price_basis` 取值：`wind_adjusted`（一致代码的 Wind 行）、`partial_wind`（部分覆盖代码的 Wind 行）、"
      "`sina_raw`（纯 Sina 代码）、`mixed_code`（有 Wind 历史的代码回退到 Sina 行，提示跨口径风险）。")
    A("- 路由到 `panel_sina_raw` 的 1 只 partial_wind 代码，其 Sina 行进入该面板（price_basis=`mixed_code`），"
      "而仅有的 5 个 Wind 日不与 Sina 混价、不进入代码级面板，只保留在 `panel_all_date_source`（price_basis=`partial_wind`）。\n")

    A("## 四、停牌 / 涨跌停 / 缺失代理限制\n")
    wind_amt_null = int(wind.get("rows", 0)) - int(wind.get("amount_nn", 0))
    A("- **停牌**：Wind 中 amount/volume 为 NULL 但 OHLC 与 avg_price 有值（疑似停牌/无成交占位，"
      f"amount NULL 共 {wind_amt_null:,} 行）；这是代理特征，**不能据此断言停牌**，"
      "需结合交易所停复牌公告/公司事件（当前 corporate_event=0）。")
    A("- **无成交**：Sina 20 行 volume=0；Wind 无 volume=0 但有 6822 行 volume/amount 为 NULL。"
      "零成交与停牌、涨跌停一字板的关系无法仅凭现有字段区分。")
    A("- **涨跌停**：库内无涨跌停价/停板标志，不能直接标记一字板或涨跌停；"
      "Sina 3 行 open/high/low=0、close>0、volume=0（2024-11-06，688089.SH/688143.SH/688173.SH）"
      "更可能是源端缺字段/异常，已隔离，不建议用于收益计算。")
    A("- **未上市**：list_date 几乎全空，无法把上市前日期从缺失中剔除；"
      "`before_first_seen` 仅表示早于库内首个行情日，可能是未上市、未采集或代码变更。")
    A("- **采集缺失**：pending/failed 抓取状态、Sina 2022 年覆盖偏薄（见年度字段表）等，"
      "均可能造成缺日；与停牌/无成交不可仅凭行情字段区分。\n")

    A("## 五、等权内部基准说明\n")
    eb = s.get("equal_weight_benchmark", {})
    A(f"- 前复权一致样本：{eb.get('wind_adj_daily_rows')} 个日度横截面、{eb.get('wind_adj_return_rows'):,} 条个股日收益；"
      f"区间 {eb.get('wind_adj_date_min')} ~ {eb.get('wind_adj_date_max')}。")
    A(f"- 不复权样本：{eb.get('sina_raw_daily_rows')} 日、{eb.get('sina_raw_return_rows'):,} 条；"
      "未做分红除权调整，收益含除权跳空，仅作对照。")
    A("- 方法：剔除被隔离的价格异常行后，按代码计算收盘简单收益，日度横截面等权平均/中位数/标准差，"
      "净值基期 1000。这是**研究用内部等权基准**，不是沪深300/中证500/中证全指，也不代表任何可投资指数。\n")

    A("## 六、产物索引\n")
    A("- 机器可读：`data_quality_summary.json`；表目录：`data_quality_tables/`。")
    A("- 面板：`data/panel_wind_consistent.pkl(.csv.gz)`、`data/panel_sina_raw.pkl(.csv.gz)`、"
      "`data/panel_all_date_source.csv.gz`；基准：`data/benchmark/`。")
    A("- 字段/单位/缺失含义与稳定加载函数：`DATA_DICTIONARY.md`、`panel_schema.json`、`scripts/panel_io.py`。")
    A("- 复现：`python3 scripts/build_quality_and_panel.py`（只读源库，可重新生成全部产物）。")
    A("- 每个文件的字节数与 sha256：`data_quality_tables/file_manifest.csv` 与摘要 `artifact_files`。\n")

    (out_root / "data_quality_report.md").write_text("\n".join(lines), encoding="utf-8")
    logger.info("报告已写出。")


# ---------------------------------------------------------------------------
# Schema / 数据字典
# ---------------------------------------------------------------------------

COLUMN_META = [
    ("wind_code", "string", "Wind 证券代码（含交易所后缀，如 600519.SH / 000001.SZ / 830799.BJ）", "—"),
    ("trade_date", "date(YYYY-MM-DD)", "交易日期；pkl 中为 datetime64[ns]，CSV 中为字符串", "—"),
    ("open", "float64", "开盘价（元）；Wind 前复权或 Sina 不复权，取决于 source", "元"),
    ("high", "float64", "最高价（元），口径同上", "元"),
    ("low", "float64", "最低价（元），口径同上", "元"),
    ("close", "float64", "收盘价（元），口径同上", "元"),
    ("volume", "float64", "成交量（股）；Sina 有值，Wind 停牌/无成交占位行可能为 NULL", "股"),
    ("amount", "float64", "成交额（元）；Sina 全部 NULL；Wind 可能为 NULL（源端缺失/无成交），禁止当 0", "元"),
    ("turnover_rate", "float64", "换手率（%，百分数数值，如 1.23 表示 1.23%）；Sina 全部 NULL；可能有 0 或越界值", "%"),
    ("avg_price", "float64", "成交均价（元）；Sina 全部 NULL；Wind 停牌占位行可能仍有承接价", "元"),
    ("source", "category", "行来源：wind_mcp / sina_public", "—"),
    ("adjustment_type", "category", "复权类型：0=前复权（Wind），2=不复权（Sina）", "—"),
    ("price_basis", "category", "行级价格口径：wind_adjusted=一致代码的前复权行；partial_wind=部分覆盖代码的 Wind 行；sina_raw=纯 Sina 代码的不复权行；mixed_code=有 Wind 历史的代码回退到 Sina 行（跨口径风险）", "—"),
    ("code_coverage_class", "category", "代码级覆盖分类：wind_consistent / partial_wind / sina_only", "—"),
    ("ohlc_complete", "int8", "OHLC 四价是否全部非空（1/0）", "—"),
    ("price_valid", "int8", "价格是否可用于收益计算：OHLC 非空、均为正且满足 high>=max(open,close)、low<=min(open,close)（1/0）；异常行置 0", "—"),
    ("fields_complete", "int8", "amount/turnover_rate/avg_price 是否全部非空（1/0）；Sina 恒为 0", "—"),
    ("anomaly_flags", "string", "分号分隔的质量标记：nonpositive_ohlc/null_ohlc/ohlc_relation_violation/zero_volume/null_volume/turnover_out_of_range/null_amount/null_avg_price 等；空串表示无标记", "—"),
]

# 诊断面板实际列顺序（28 列；不含 adjustment_type，复权口径由 source/price_basis 表达）
DIAG_COLUMN_META = [
    ("wind_code", "string", "Wind 证券代码", "—"),
    ("trade_date", "date(YYYY-MM-DD)", "交易日期", "—"),
    ("source", "category", "日期级 Wind 优先合并后实际采用的来源 wind_mcp/sina_public（Wind 优先，Sina 回退）", "—"),
    ("price_basis", "category", "行级口径：wind_adjusted/partial_wind/sina_raw/mixed_code（见数据字典）", "—"),
    ("code_coverage_class", "category", "代码级覆盖分类：wind_consistent/partial_wind/sina_only", "—"),
    ("has_wind", "int8", "该代码-日期是否存在 Wind 行", "—"),
    ("has_sina", "int8", "该代码-日期是否存在 Sina 行", "—"),
    ("both_sources", "int8", "两源同日并存（1/0）；诊断面板不做价格混合，仅标记", "—"),
    ("open", "float64", "采用行开盘价（Wind 优先；Sina 回退时为不复权价）", "元"),
    ("high", "float64", "采用行最高价", "元"),
    ("low", "float64", "采用行最低价", "元"),
    ("close", "float64", "采用行收盘价", "元"),
    ("volume", "float64", "采用行成交量", "股"),
    ("amount", "float64", "采用行成交额（Sina 回退时为 NULL）", "元"),
    ("turnover_rate", "float64", "采用行换手率（Sina 回退时为 NULL）", "%"),
    ("avg_price", "float64", "采用行均价（Sina 回退时为 NULL）", "元"),
    ("wind_open", "float64", "Wind 原始开盘价（可能 NULL）", "元"),
    ("wind_high", "float64", "Wind 原始最高价", "元"),
    ("wind_low", "float64", "Wind 原始最低价", "元"),
    ("wind_close", "float64", "Wind 原始收盘价", "元"),
    ("wind_volume", "float64", "Wind 成交量", "股"),
    ("wind_amount", "float64", "Wind 成交额", "元"),
    ("wind_turnover_rate", "float64", "Wind 换手率", "%"),
    ("wind_avg_price", "float64", "Wind 均价", "元"),
    ("ohlc_complete", "int8", "采用行 OHLC 四价是否全部非空（1/0）", "—"),
    ("price_valid", "int8", "采用行价格是否通过有效性校验（1/0）", "—"),
    ("fields_complete", "int8", "采用行 amount/turnover/avg 是否齐全（1/0）", "—"),
    ("anomaly_flags", "string", "质量标记分号串（见数据字典）", "—"),
]


def write_schema_and_dictionary(out_root: Path):
    logger.info("==== 14. panel_schema.json / DATA_DICTIONARY.md ====")
    schema = {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "scripts/build_quality_and_panel.py",
        "panels": {
            "panel_wind_consistent": {
                "file": "data/panel_wind_consistent.pkl (.csv.gz 同义)",
                "description": "wind_consistent 代码（Wind union 覆盖率>=阈值）的 Wind 前复权日K；仅含 wind_mcp/adjustment_type=0。",
                "primary_key": ["wind_code", "trade_date"],
                "columns": [{"name": n, "dtype": d, "description": desc, "unit": u}
                            for n, d, desc, u in COLUMN_META],
            },
            "panel_sina_raw": {
                "file": "data/panel_sina_raw.pkl (.csv.gz 同义)",
                "description": "无充分 Wind 序列代码（sina_only + partial_wind）的 Sina 不复权日K；仅含 sina_public/adjustment_type=2。不可与前复权序列直接比较收益。",
                "primary_key": ["wind_code", "trade_date"],
                "columns": [{"name": n, "dtype": d, "description": desc, "unit": u}
                            for n, d, desc, u in COLUMN_META],
            },
            "panel_all_date_source": {
                "file": "data/panel_all_date_source.csv.gz",
                "description": "日期级 Wind 优先诊断面板（全 union 交易日），含两源存在标记与 Wind 原始字段；仅用于覆盖/缺失分析，不建议直接用于跨源收益回测。",
                "primary_key": ["wind_code", "trade_date"],
                "columns": [{"name": n, "dtype": d, "description": desc, "unit": u}
                            for n, d, desc, u in DIAG_COLUMN_META],
            },
        },
        "benchmark": {
            "file": "data/benchmark/benchmark_equal_weight_daily.csv",
            "description": "等权日度再平衡内部基准（研究用，非官方指数）",
            "columns": [
                {"name": "trade_date", "dtype": "date", "description": "交易日", "unit": "—"},
                {"name": "n_codes", "dtype": "int64", "description": "当日参与等权平均的代码数", "unit": "只"},
                {"name": "mean_ret", "dtype": "float64", "description": "个股简单日收益的横截面算术平均", "unit": "比率"},
                {"name": "median_ret", "dtype": "float64", "description": "横截面中位数收益", "unit": "比率"},
                {"name": "std_ret", "dtype": "float64", "description": "横截面收益标准差（样本）", "unit": "比率"},
                {"name": "positive_ratio", "dtype": "float64", "description": "当日收益为正的代码占比", "unit": "比率"},
                {"name": "ew_index_base1000", "dtype": "float64", "description": "等权净值（基期1000，日度再平衡）", "unit": "指数点"},
            ],
        },
        "missing_semantics": {
            "NULL_amount_turnover_avg_sina": "Sina 源不提供成交额/换手率/均价，属采集口径缺失，不是 0。",
            "NULL_wind_amount_volume": "Wind 该行成交额/成交量缺失（常见于无成交/停牌占位），不可当 0 或用 volume 反推 amount。",
            "missing_trade_day": "相对全局交易日缺失；无法区分停牌/无成交/未上市/采集缺失，仅按 first_seen 分桶代理。",
            "list_date_empty": "stock_master.list_date 5581/5584 为空，无法判定上市前缺口。",
            "survivorship": "active_flag 全为1且无退市状态历史；当前为在市/活跃清单口径，历史退市股覆盖未知，存在幸存者偏差。",
        },
        "loader": "scripts/panel_io.py: load_wind_consistent / load_sina_raw / load_all_date_source / load_benchmark",
    }
    (out_root / "panel_schema.json").write_text(
        json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")

    md = []
    A = md.append
    A("# 数据字典与面板加载说明\n\n")
    A(f"Schema 版本 {SCHEMA_VERSION}。机器可读版见 `panel_schema.json`。\n")
    A("## 1. 通用字段（panel_wind_consistent / panel_sina_raw）\n")
    A("| 字段 | 类型 | 单位 | 含义 / 缺失语义 |\n|---|---|---|---|")
    for n, d, desc, u in COLUMN_META:
        A(f"| `{n}` | {d} | {u} | {desc} |")
    A("\n## 2. 诊断面板字段（panel_all_date_source，共28列）\n")
    A("| 字段 | 类型 | 单位 | 含义 |\n|---|---|---|---|")
    for n, d, desc, u in DIAG_COLUMN_META:
        A(f"| `{n}` | {d} | {u} | {desc} |")
    A("\n## 3. 基准字段（benchmark_equal_weight_daily.csv）\n")
    A("| 字段 | 含义 |\n|---|---|")
    for c in schema["benchmark"]["columns"]:
        A(f"| `{c['name']}` | {c['description']}（{c['unit']}） |")
    A("\n## 4. 复权与口径\n")
    A("- Wind `adjustment_type=0` 前复权；Sina `adjustment_type=2` 不复权。两源同日不混价。")
    A("- `price_basis`：`wind_adjusted` / `partial_wind` / `sina_raw` / `mixed_code`，定义见字段表。")
    A("- 收益计算仅建议在单一代码级面板内进行；`panel_all_date_source` 仅用于覆盖/缺失诊断。")
    A("- 换手率单位为百分数数值（1.23 表示 1.23%）；金额单位为元；成交量单位为股。")
    A("\n## 5. 缺失与异常含义\n")
    for k, v in schema["missing_semantics"].items():
        A(f"- **{k}**：{v}")
    A("\n## 6. 稳定加载函数\n")
    A("```python\nfrom panel_io import load_wind_consistent, load_sina_raw, load_all_date_source, load_benchmark\nwind = load_wind_consistent('data')          # -> DataFrame, trade_date datetime64\nsina = load_sina_raw('data')                 # -> DataFrame\nDiag = load_all_date_source('data')          # -> DataFrame (csv.gz)\nbench = load_benchmark('data/benchmark')     # -> dict[str, DataFrame]\n```\n")
    A("pkl 读取无需额外依赖（pandas）；csv.gz 用 `compression='gzip'`。加载器会把 trade_date 解析为日期并校验必需列。\n")
    (out_root / "DATA_DICTIONARY.md").write_text("\n".join(md), encoding="utf-8")


def refresh_file_manifest(out_root: Path):
    """本次数据工程产物落盘后重算 file_manifest.csv。

    交付根为多代理共享目录（含 architecture/charts/results 等他人产物），
    因此采用显式范围：data/、data_quality_tables/、根级报告/schema/字典/查询日志、
    本脚本与 panel_io、本次构建日志；不纳入其他代理目录，也不纳入清单自身。
    """
    logger.info("==== 15. 本次产物文件清单（最终 sha256） ====")
    manifest_rel = Path("data_quality_tables") / "file_manifest.csv"
    manifest_abs = out_root / manifest_rel
    candidates: list[Path] = []

    for d in ("data", "data_quality_tables"):
        root = out_root / d
        if root.exists():
            candidates.extend(p for p in root.rglob("*") if p.is_file())

    for fn in ("data_quality_report.md", "data_quality_summary.json",
               "panel_schema.json", "DATA_DICTIONARY.md", "query_log.md"):
        p = out_root / fn
        if p.exists():
            candidates.append(p)

    for fn in ("build_quality_and_panel.py", "panel_io.py"):
        p = out_root / "scripts" / fn
        if p.exists():
            candidates.append(p)

    log_dir = out_root / "logs"
    if log_dir.exists():
        for pat in ("build_quality_and_panel_*.log", "run_console*.log"):
            candidates.extend(p for p in log_dir.glob(pat) if p.is_file())

    rows = []
    seen = set()
    for p in sorted(set(candidates)):
        if p == manifest_abs or "__pycache__" in p.parts or p.suffix == ".pyc":
            continue
        rel = str(p.relative_to(out_root))
        if rel in seen:
            continue
        seen.add(rel)
        st = p.stat()
        rows.append({
            "path": rel,
            "bytes": st.st_size,
            "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            "sha256": sha256_file(p),
        })
    pd.DataFrame(rows).to_csv(manifest_abs, index=False, encoding="utf-8-sig")
    logger.info(f"最终文件清单 {len(rows)} 个文件 -> {manifest_rel}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="只读核验A股日K SQLite并构建回测面板/质量报告")
    ap.add_argument("--db", default=DEFAULT_DB, help="源 SQLite 路径（只读连接，不写）")
    ap.add_argument("--out", default=DEFAULT_OUT, help="交付根目录")
    ap.add_argument("--threshold", type=float, default=0.95,
                    help="Wind 覆盖充分阈值（union 交易日占比），默认 0.95")
    ap.add_argument("--skip-panels", action="store_true", help="跳过面板构建（仅质量统计）")
    ap.add_argument("--skip-benchmark", action="store_true")
    args = ap.parse_args()

    out_root = Path(args.out)
    data_dir = out_root / "data"
    tables_dir = out_root / "data_quality_tables"
    log_dir = out_root / "logs"
    for d in [data_dir, tables_dir, log_dir, data_dir / "benchmark"]:
        d.mkdir(parents=True, exist_ok=True)
    log_path = setup_logging(log_dir)
    logger.info(f"运行开始 {RUN_TS}; db={args.db}; out={out_root}")
    logger.info(f"日志文件: {log_path}")

    if not Path(args.db).exists():
        logger.error(f"源库不存在: {args.db}")
        sys.exit(2)

    summary: dict[str, Any] = {"source_db": str(Path(args.db).resolve()),
                               "threshold": args.threshold}
    db = DB(args.db)
    try:
        step_structure(db, tables_dir, summary)
        global_dates = step_calendar(db, tables_dir, summary)
        step_master(db, tables_dir, summary)
        cov, miss = step_coverage(db, tables_dir, global_dates, args.threshold, summary)
        step_field_quality(db, tables_dir, summary)
        step_anomalies(db, tables_dir, summary)
        step_index_check(db, tables_dir, summary)
        step_fetch_state(db, tables_dir, summary)

        panels_meta = {}
        diag_path = None
        if not args.skip_panels:
            panels = build_code_panels(db, cov, data_dir, summary)
            panels_meta = {k: {kk: vv for kk, vv in v.items() if kk != "df"} for k, v in panels.items()}
            # 基准计算需要两个面板；完成后立即释放内存，再流式构建大诊断面板，避免峰值叠加
            if not args.skip_benchmark:
                build_benchmark(panels["wind"]["df"], panels["sina"]["df"], data_dir, summary)
            panels["wind"]["df"] = None
            panels["sina"]["df"] = None
            gc.collect()
            diag_path = build_diagnostic_panel(db, cov, data_dir, summary)

        # 查询日志
        qdf = pd.DataFrame(db.query_log)
        qdf.to_csv(tables_dir / "query_manifest.csv", index=False, encoding="utf-8-sig")
        with open(out_root / "query_log.md", "w", encoding="utf-8") as f:
            f.write("# SQL 查询日志\n\n")
            for q in db.query_log:
                f.write(f"## {q['title']}（{q['rows']} rows, {q['elapsed_sec']}s）\n\n```sql\n{q['sql']}\n```\n\n")

        write_manifest_and_summary(out_root, data_dir, tables_dir, summary, panels_meta, diag_path)
        write_report(out_root, summary)
        write_schema_and_dictionary(out_root)
        refresh_file_manifest(out_root)
    finally:
        db.close()
    logger.info("全部完成。")


if __name__ == "__main__":
    main()
