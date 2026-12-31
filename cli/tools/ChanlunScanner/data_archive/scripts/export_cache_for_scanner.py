#!/usr/bin/env python3
"""把 SQLite 存档库中的日 K 导出为 ChanlunScanner 可直接读取的 JSON 缓存目录。

缓存 schema 与 scanner 的 data/cache.py 保持一致::

    { "code": "600519.SH", "period": "10", "source": "...",
      "bars": [ { "date", "open", "close", "high", "low", "volume",
                  "amount", "turnover", "avg_price" }, ... ] }

数据源优先级: 同一标的优先 wind_mcp（前复权、含成交额/换手），缺失部分再用
sina_public（不复权 OHLCV）补齐；两类来源的 bar 按日期合并去重。

用法:
    python3 export_cache_for_scanner.py [--cache-dir ../cache] [--period 10]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
DEFAULT_CACHE = BASE_DIR / "cache"


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--period", default="10")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    args.cache_dir.mkdir(parents=True, exist_ok=True)

    codes = [r[0] for r in conn.execute(
        "SELECT DISTINCT wind_code FROM kline_agg WHERE period=? ORDER BY wind_code",
        (args.period,),
    ).fetchall()]

    written, empty = 0, 0
    for code in codes:
        # 优先 Wind，新浪补齐；按日期合并
        bars_by_date: dict[str, dict] = {}
        for source in ("wind_mcp", "sina_public"):
            rows = conn.execute(
                """SELECT trade_date, open, close, high, low, volume, amount,
                          turnover_rate, avg_price
                   FROM kline_agg
                   WHERE wind_code=? AND period=? AND source=?
                   ORDER BY trade_date""",
                (code, args.period, source),
            ).fetchall()
            for day, o, c, h, lo, vol, amt, tr, avg in rows:
                bar = {
                    "date": day, "open": o, "close": c, "high": h, "low": lo,
                    "volume": vol, "amount": amt, "turnover": tr, "avg_price": avg,
                }
                if day not in bars_by_date:
                    bars_by_date[day] = bar
                else:
                    # Wind 字段更全；已有记录非空字段不被新浪 NULL 覆盖
                    existing = bars_by_date[day]
                    for k, v in bar.items():
                        if existing.get(k) is None and v is not None:
                            existing[k] = v

        bars = [bars_by_date[d] for d in sorted(bars_by_date)]
        if not bars:
            empty += 1
            continue
        payload = {
            "code": code,
            "period": args.period,
            "source": "archive_db",
            "exported_at": now(),
            "bars": bars,
        }
        safe = code.replace(".", "_").replace("/", "_")
        (args.cache_dir / f"{safe}_{args.period}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        written += 1

    print(f"导出缓存: {written} 只有 K 线, {empty} 只空, 目录 {args.cache_dir}")
    conn.close()


if __name__ == "__main__":
    main()
