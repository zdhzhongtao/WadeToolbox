"""真实只读行情加载（历史/仿真研究）。

* 以 ``file:<path>?mode=ro`` 打开迁移后的行情库，**绝不写入/删除**；
* 默认日K ``period='10'``、Wind 前复权 ``adjustment_type='0'``；新浪源
  ``adjustment_type='2'`` 的 ``amount`` 为 NULL，这里用 ``volume*close``
  代理成交额并显式标记 ``amount_proxy=True`` / ``liquidity_status``；
* 支持按代码限量、固定日期窗口读取；keyset 分页（与 ``streaming.py`` 一致），
  不一次性把全市场载入内存。

本模块不连网络、不自动下单。
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Optional

import pandas as pd

from .synthetic import normalize_code

# 迁移后的唯一主库位置（旧路径 /home/user/Doubao/... 保留为软链/只读副本）。
DEFAULT_MARKET_DB = Path(
    "/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/"
    "market_archive.sqlite"
)
LEGACY_MARKET_DB = Path(
    "/home/user/Doubao/chats/38457040031163906/work/data-archive/db/"
    "market_archive.sqlite"
)
ENV_MARKET_DB = "PAPER_MARKET_DB"

DAILY_PERIOD = "10"
WIND_ADJUSTMENT = "0"
SINA_ADJUSTMENT = "2"

_COLUMNS = [
    "wind_code", "trade_date", "open", "high", "low", "close",
    "volume", "amount", "turnover_rate", "avg_price",
    "adjustment_type", "source",
]


def resolve_market_db(explicit: Optional[str | Path] = None) -> Path:
    """优先级：显式参数 > ``PAPER_MARKET_DB`` > 迁移后默认 > 旧路径兜底。"""
    raw = explicit or os.environ.get(ENV_MARKET_DB)
    if raw:
        p = Path(raw)
        if not p.exists():
            raise FileNotFoundError(f"指定的行情库不存在：{p}")
        return p
    if DEFAULT_MARKET_DB.exists():
        return DEFAULT_MARKET_DB
    if LEGACY_MARKET_DB.exists():
        return LEGACY_MARKET_DB
    raise FileNotFoundError(
        "未找到行情库：既无 PAPER_MARKET_DB，也不存在迁移后路径 "
        f"{DEFAULT_MARKET_DB}（旧路径 {LEGACY_MARKET_DB} 亦不可用）。"
    )


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def load_daily_panel(
    db_path: Optional[str | Path] = None,
    *,
    codes: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    adjustment_type: str = WIND_ADJUSTMENT,
    period: str = DAILY_PERIOD,
    limit_codes: Optional[int] = None,
    limit_rows: Optional[int] = None,
    page_size: int = 200000,
) -> pd.DataFrame:
    """只读读取日K长表。

    ``codes`` 为 6 位或带后缀代码；返回列与严格引擎/合成面板对齐，并增加
    ``amount_proxy``、``liquidity_status`` 标记。按 (code, date) 排序。
    """
    path = resolve_market_db(db_path)
    con = _connect_ro(path)
    try:
        norm_codes = None
        if codes:
            norm_codes = sorted({normalize_code(c) for c in codes if str(c).strip()})
            if limit_codes:
                norm_codes = norm_codes[: int(limit_codes)]

        where = ["period=?", "adjustment_type=?"]
        params: list = [str(period), str(adjustment_type)]
        if start:
            where.append("trade_date>=?")
            params.append(str(start))
        if end:
            where.append("trade_date<=?")
            params.append(str(end))
        if norm_codes:
            where.append(
                "wind_code IN (" + ",".join("?" for _ in norm_codes) + ")"
            )
            params.extend(norm_codes)

        sql = (
            "SELECT wind_code,trade_date,open,high,low,close,volume,amount,"
            "turnover_rate,avg_price,adjustment_type,source "
            "FROM kline_agg WHERE " + " AND ".join(where) +
            " ORDER BY wind_code,trade_date"
        )
        # 日期窗口内单代码行数有限；分页主要用于避免超大结果集一次性物化。
        frames: list[pd.DataFrame] = []
        last_code = last_date = None
        remaining_rows = int(limit_rows) if limit_rows else None
        while True:
            current_page_size = page_size
            if remaining_rows is not None:
                current_page_size = min(page_size, remaining_rows)
            page_params = list(params)
            page_sql = sql
            if last_code is not None:
                page_sql += " AND (wind_code>? OR (wind_code=? AND trade_date>?))"
                page_params.extend([last_code, last_code, last_date])
            page_sql += " LIMIT ?"
            page_params.append(current_page_size)
            rows = con.execute(page_sql, page_params).fetchall()
            if not rows:
                break
            frames.append(pd.DataFrame([dict(r) for r in rows], columns=_COLUMNS))
            if remaining_rows is not None:
                remaining_rows -= len(rows)
                if remaining_rows <= 0:
                    break
            last = dict(rows[-1])
            last_code, last_date = last["wind_code"], last["trade_date"]
            if len(rows) < current_page_size:
                break
    finally:
        con.close()

    if not frames:
        return pd.DataFrame(columns=_COLUMNS + ["amount_proxy", "liquidity_status"])

    df = pd.concat(frames, ignore_index=True)
    for c in ["open", "high", "low", "close", "volume", "amount",
              "turnover_rate", "avg_price"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # 新浪等源 amount 缺失：用 volume*close 代理（显式标记，不等同真实成交额）。
    proxy_mask = df["amount"].isna() | (df["amount"] <= 0)
    df["amount_proxy"] = False
    if "volume" in df.columns and "close" in df.columns:
        proxy = df["volume"] * df["close"]
        df.loc[proxy_mask, "amount"] = proxy[proxy_mask]
        df.loc[proxy_mask, "amount_proxy"] = True
    df["liquidity_status"] = "wind_amount"
    df.loc[df["amount_proxy"], "liquidity_status"] = "proxy_volume_price"
    df["trade_date"] = df["trade_date"].astype(str)
    return df


def market_meta(db_path: Optional[str | Path] = None) -> dict[str, str]:
    """返回只读行情源元信息（写入运行记录/报表，便于复现）。"""
    path = resolve_market_db(db_path)
    con = _connect_ro(path)
    try:
        row = con.execute(
            "SELECT COUNT(*) n, MIN(trade_date) mn, MAX(trade_date) mx "
            "FROM kline_agg WHERE period=?", (DAILY_PERIOD,)).fetchone()
        return {
            "db_path": str(path),
            "mode": "ro",
            "period": DAILY_PERIOD,
            "adjustment_type": WIND_ADJUSTMENT,
            "daily_rows": str(row["n"]),
            "date_min": str(row["mn"]),
            "date_max": str(row["mx"]),
        }
    finally:
        con.close()
