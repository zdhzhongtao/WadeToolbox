#!/usr/bin/env python3
"""备用公开行情源（新浪财经日 K）批量入库，作为 Wind MCP 拉不到时的兜底。

合规边界:
- 仅拉取公开行情报价（日 K OHLCV），不抓取登录后、付费或受版权限制的私有数据。
- 新浪该接口不提供成交额与换手率，对应字段写 NULL，并在统计与文档中标注为缺口。
- 不复权（raw）；如需前复权序列，以 Wind MCP 入库结果为准。

特性:
- 限速（默认 0.25s/只）、失败重试 2 次、断点续传（已有最新交易日记录的标的跳过重复下载）。
- 失败标的写入 ingest_error，记录原因与重试状态；批次结果写入 ingest_batch。
- 原始响应 JSON 留存到 exports/sina_raw/，便于复核与二次导入。

用法:
    python3 ingest_sina.py [--limit 50] [--sleep 0.25] [--datalen 1023] [--force]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
RAW_DIR = BASE_DIR / "exports" / "sina_raw"
LOG_DIR = BASE_DIR / "logs"
SINA_URL = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=no&datalen={datalen}"
)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; market-archive/1.0)"}


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fetch_kline(symbol: str, datalen: int, retries: int = 2) -> list[dict[str, Any]]:
    url = SINA_URL.format(symbol=symbol, datalen=datalen)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, list):
                raise ValueError(f"返回结构非数组: {str(data)[:120]}")
            return data
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            time.sleep(0.8 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def existing_latest(conn: sqlite3.Connection, code: str) -> str | None:
    row = conn.execute(
        "SELECT MAX(trade_date) FROM kline_agg WHERE wind_code=? AND source='sina_public'",
        (code,),
    ).fetchone()
    return row[0] if row and row[0] else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只（0=全部）")
    ap.add_argument("--sleep", type=float, default=0.25, help="每只请求间隔秒数")
    ap.add_argument("--datalen", type=int, default=1023, help="单只返回 K 线条数上限")
    ap.add_argument("--force", action="store_true", help="忽略已有记录强制重拉")
    ap.add_argument("--batch-id", default=f"sina-{dt.datetime.now():%Y%m%d-%H%M%S}")
    args = ap.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(args.db, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    source = "sina_public"

    rows = conn.execute(
        "SELECT wind_code, name, sina_code FROM stock_master ORDER BY wind_code"
    ).fetchall()
    if args.limit:
        rows = rows[: args.limit]

    total = len(rows)
    started = now()
    conn.execute(
        "INSERT INTO ingest_batch (batch_id, source, scope_desc, started_at, status) "
        "VALUES (?, ?, ?, ?, 'running')",
        (args.batch_id, source, f"新浪公开日 K 兜底批量入库，共 {total} 只", started),
    )

    success, failed, skipped, bars_total = 0, 0, 0, 0
    error_rows: list[dict[str, Any]] = []
    today_str = dt.datetime.now().strftime("%Y-%m-%d")

    for idx, (code, name, sina_code) in enumerate(rows, 1):
        if not sina_code:
            failed += 1
            error_rows.append({"wind_code": code, "error_type": "invalid_code",
                               "reason": "清单缺少新浪代码"})
            conn.execute(
                """INSERT INTO ingest_error (wind_code, source, batch_id, error_type,
                   reason, retry_status, created_at, updated_at)
                   VALUES (?, ?, ?, 'invalid_code', ?, 'pending', ?, ?)
                   ON CONFLICT(wind_code, source, batch_id) DO UPDATE SET updated_at=excluded.updated_at""",
                (code, source, args.batch_id, "清单缺少新浪代码", now(), now()),
            )
            continue

        latest = existing_latest(conn, code)
        if latest and latest >= today_str and not args.force:
            # 断点续传：已有当日记录，跳过下载（增量更新由后续运行补齐新交易日）
            skipped += 1
            continue

        try:
            data = fetch_kline(sina_code, args.datalen)
            if not data:
                raise ValueError("返回空序列（停牌/退市/代码无效）")

            (RAW_DIR / f"{code}.json").write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )

            ts = now()
            inserted = 0
            for bar in data:
                day = str(bar.get("day") or "")[:10]
                if not day:
                    continue
                conn.execute(
                    """INSERT INTO kline_agg
                       (wind_code, trade_date, period, open, close, high, low, volume,
                        amount, turnover_rate, avg_price, adjustment_type, source, fetched_at)
                       VALUES (?, ?, '10', ?, ?, ?, ?, ?, NULL, NULL, NULL, '2', ?, ?)
                       ON CONFLICT(wind_code, trade_date, period, source) DO UPDATE SET
                         open=excluded.open, close=excluded.close, high=excluded.high,
                         low=excluded.low, volume=excluded.volume, fetched_at=excluded.fetched_at""",
                    (
                        code, day, to_float(bar.get("open")), to_float(bar.get("close")),
                        to_float(bar.get("high")), to_float(bar.get("low")),
                        to_float(bar.get("volume")), source, ts,
                    ),
                )
                inserted += 1
            bars_total += inserted
            success += 1
        except Exception as exc:  # noqa: BLE001
            reason = str(exc)[:300]
            failed += 1
            error_rows.append({"wind_code": code, "error_type": "network/parse", "reason": reason})
            conn.execute(
                """INSERT INTO ingest_error (wind_code, source, batch_id, error_type,
                   reason, retry_status, created_at, updated_at)
                   VALUES (?, ?, ?, 'network/parse', ?, 'pending', ?, ?)
                   ON CONFLICT(wind_code, source, batch_id) DO UPDATE SET
                     error_type=excluded.error_type, reason=excluded.reason, updated_at=excluded.updated_at""",
                (code, source, args.batch_id, reason, now(), now()),
            )

        if idx % 50 == 0:
            conn.commit()
            print(f"[{idx}/{total}] 成功 {success} 失败 {failed} 跳过 {skipped} K线 {bars_total}")
        time.sleep(args.sleep)

    conn.commit()
    finished = now()
    status = "success" if failed == 0 else ("partial" if success else "failed")
    conn.execute(
        """UPDATE ingest_batch SET finished_at=?, status=?, total_count=?, success_count=?,
           failed_count=?, note=? WHERE batch_id=?""",
        (finished, status, total, success, failed,
         f"入库日 K 记录 {bars_total} 条；跳过 {skipped}（已有记录）；amount/turnover 为公开源缺口",
         args.batch_id),
    )
    conn.commit()

    summary = {
        "batch_id": args.batch_id, "source": source, "started_at": started,
        "finished_at": finished, "total": total, "success": success, "failed": failed,
        "skipped": skipped, "bars_total": bars_total, "errors": error_rows[:200],
    }
    (LOG_DIR / f"{args.batch_id}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"完成: 成功 {success} 失败 {failed} 跳过 {skipped} K线记录 {bars_total}")
    conn.close()


if __name__ == "__main__":
    main()
