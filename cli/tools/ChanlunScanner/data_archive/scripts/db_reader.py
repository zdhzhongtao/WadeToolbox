#!/usr/bin/env python3
"""回测 / 模拟盘读数辅助：从存档库读取日 K DataFrame。

数据源优先级: wind_mcp（前复权、字段全）→ sina_public（不复权 OHLCV）补齐缺失日期。
注意: 两类来源价格口径不同（复权 vs 不复权），策略回测应统一以 Wind 前复权序列为主；
若使用补齐的新浪价格，需先做复权对齐，不要直接混拼价格序列计算涨跌幅。

示例:
    from db_reader import load_daily_bars
    df = load_daily_bars("600519.SH", begin="2026-01-01", end="2026-12-30")
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"

COLUMNS = [
    "trade_date", "open", "close", "high", "low", "volume",
    "amount", "turnover_rate", "avg_price", "source",
]


def load_daily_bars(
    code: str,
    db_path: Path | str = DEFAULT_DB,
    begin: str | None = None,
    end: str | None = None,
    prefer_source: tuple[str, ...] = ("wind_mcp", "sina_public"),
):
    """返回按日期升序的日 K 记录列表（dict）；跨来源按日期合并，Wind 字段优先。"""
    conn = sqlite3.connect(db_path, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    bars: dict[str, dict] = {}
    for source in prefer_source:
        sql = f"""
            SELECT {', '.join(COLUMNS)} FROM kline_agg
            WHERE wind_code=? AND period='10' AND source=?
        """
        params: list = [code, source]
        if begin:
            sql += " AND trade_date >= ?"
            params.append(begin)
        if end:
            sql += " AND trade_date <= ?"
            params.append(end)
        sql += " ORDER BY trade_date"
        for row in conn.execute(sql, params):
            rec = dict(zip(COLUMNS, row))
            day = rec["trade_date"]
            if day not in bars:
                bars[day] = rec
            else:
                old = bars[day]
                for k, v in rec.items():
                    if old.get(k) is None and v is not None:
                        old[k] = v
    conn.close()
    return [bars[d] for d in sorted(bars)]


def to_dataframe(bars: list[dict]):
    """转 pandas DataFrame（无 pandas 环境时返回 None）。"""
    try:
        import pandas as pd
    except ImportError:
        return None
    df = pd.DataFrame(bars)
    if not df.empty:
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        df = df.sort_values("trade_date").reset_index(drop=True)
    return df


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("code")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--begin")
    ap.add_argument("--end")
    args = ap.parse_args()
    bars = load_daily_bars(args.code, args.db, args.begin, args.end)
    df = to_dataframe(bars)
    print(f"{args.code}: {len(bars)} 条日 K")
    if df is not None and not df.empty:
        print(df.head(3).to_string(index=False))
        print(df.tail(3).to_string(index=False))


if __name__ == "__main__":
    main()
