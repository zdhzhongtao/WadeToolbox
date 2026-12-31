#!/usr/bin/env python3
"""把 Wind MCP 工具返回的原始 JSON 结果入库到 SQLite 存档库。

适用文件（放在 --dir 目录下，文件名约定）:
- <WIND_CODE>.kline.json      : get_stock_kline 原始响应（data.columns + data.rows）
- <WIND_CODE>.basicinfo.json  : get_stock_basicinfo 原始响应（data.data[0].columns/rows）

说明:
- 本脚本只读取本地已落地的 MCP 响应 JSON，不直接发起网络请求、不调用 MCP 服务。
- K 线列映射与 ChanlunScanner 的 wind_export Provider 保持一致:
  TIME→date, OPEN→open, MATCH→close, HIGH→high, LOW→low,
  TURNOVER→amount(元), VOLUME→volume(股), CHANGEHANDRATE→turnover_rate, AVPRICE→avg_price。
- 复权类型默认按 MCP 默认前复权(aftype=0)记录；如文件顶层带 meta.aftype 则采用该值。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
DEFAULT_DIR = BASE_DIR / "exports" / "wind"

KLINE_COL_MAP = {
    "TIME": "trade_date",
    "OPEN": "open",
    "MATCH": "close",
    "HIGH": "high",
    "LOW": "low",
    "TURNOVER": "amount",
    "VOLUME": "volume",
    "CHANGEHANDRATE": "turnover_rate",
    "AVPRICE": "avg_price",
}

INFO_COL_MAP = {
    "Wind代码": "wind_code",
    "证券简称": "name",
    "上市板": "board",
    "首发上市日期": "list_date",
    "WIND行业明细": "industry",
    "WIND行业": "industry",
    "最新是否属于风险警示板": "is_st",
    "是否属于风险警示板": "is_st",
    "最新交易日是否属于风险警示板": "is_st",
    "最新交易状态": "trade_status",
}


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_kline_payload(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], str, str]:
    """返回 (rows, period, adjustment_type)。period 默认 10 日 K。"""
    data = payload.get("data") or {}
    meta = payload.get("meta") or {}
    period = str(meta.get("period") or "10")
    aftype = str(meta.get("aftype") or "0")
    columns = [c["name"] for c in data.get("columns", [])]
    rows: list[dict[str, Any]] = []
    for raw in data.get("rows", []):
        record: dict[str, Any] = {}
        for col, val in zip(columns, raw):
            target = KLINE_COL_MAP.get(col)
            if not target:
                continue
            record[target] = val
        day = str(record.get("trade_date") or "")[:10]
        if not day:
            continue
        record["trade_date"] = day
        for f in ("open", "close", "high", "low", "volume", "amount",
                  "turnover_rate", "avg_price"):
            record[f] = to_float(record.get(f))
        rows.append(record)
    return rows, period, aftype


def parse_info_payload(payload: dict[str, Any]) -> dict[str, Any] | None:
    data = payload.get("data") or {}
    blocks = data.get("data") or []
    if not blocks:
        return None
    block = blocks[0]
    columns = [c["name"] for c in block.get("columns", [])]
    for raw in block.get("rows", []):
        record: dict[str, Any] = {}
        for col, val in zip(columns, raw):
            target = INFO_COL_MAP.get(col)
            if target:
                record[target] = val
        if record.get("wind_code"):
            return record
    return None


def upsert_master(conn: sqlite3.Connection, info: dict[str, Any], source: str) -> None:
    code = info["wind_code"]
    ts = now()
    conn.execute(
        """
        INSERT INTO stock_master
            (wind_code, name, board, list_date, industry, is_st, trade_status,
             source, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(wind_code) DO UPDATE SET
            name = COALESCE(excluded.name, stock_master.name),
            board = COALESCE(excluded.board, stock_master.board),
            list_date = COALESCE(excluded.list_date, stock_master.list_date),
            industry = COALESCE(excluded.industry, stock_master.industry),
            is_st = COALESCE(excluded.is_st, stock_master.is_st),
            trade_status = COALESCE(excluded.trade_status, stock_master.trade_status),
            updated_at = excluded.updated_at
        """,
        (
            code, info.get("name"), info.get("board"), info.get("list_date"),
            info.get("industry"), info.get("is_st"), info.get("trade_status"),
            source, ts,
        ),
    )


def upsert_kline(
    conn: sqlite3.Connection,
    code: str,
    rows: list[dict[str, Any]],
    period: str,
    aftype: str,
    source: str,
) -> int:
    ts = now()
    n = 0
    for r in rows:
        conn.execute(
            """
            INSERT INTO kline_agg
                (wind_code, trade_date, period, open, close, high, low, volume,
                 amount, turnover_rate, avg_price, adjustment_type, source, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(wind_code, trade_date, period, source) DO UPDATE SET
                open = excluded.open, close = excluded.close, high = excluded.high,
                low = excluded.low, volume = excluded.volume, amount = excluded.amount,
                turnover_rate = excluded.turnover_rate, avg_price = excluded.avg_price,
                adjustment_type = excluded.adjustment_type, fetched_at = excluded.fetched_at
            """,
            (
                code, r["trade_date"], period, r.get("open"), r.get("close"),
                r.get("high"), r.get("low"), r.get("volume"), r.get("amount"),
                r.get("turnover_rate"), r.get("avg_price"), aftype, source, ts,
            ),
        )
        n += 1
    return n


def record_error(conn: sqlite3.Connection, code: str, source: str,
                 batch_id: str, error_type: str, reason: str) -> None:
    ts = now()
    conn.execute(
        """
        INSERT INTO ingest_error
            (wind_code, source, batch_id, error_type, reason, retry_status,
             created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
        ON CONFLICT(wind_code, source, batch_id) DO UPDATE SET
            error_type = excluded.error_type, reason = excluded.reason,
            updated_at = excluded.updated_at
        """,
        (code, source, batch_id, error_type, reason, ts, ts),
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--batch-id", default=f"wind-{dt.datetime.now():%Y%m%d-%H%M%S}")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    source = "wind_mcp"
    started = now()
    kline_files = sorted(args.dir.glob("*.kline.json"))
    info_files = sorted(args.dir.glob("*.basicinfo.json"))

    total = len(kline_files)
    success = 0
    failed = 0
    bars_total = 0

    conn.execute(
        "INSERT INTO ingest_batch (batch_id, source, scope_desc, started_at, status) "
        "VALUES (?, ?, ?, ?, 'running')",
        (args.batch_id, source, f"Wind MCP 导出入库: K线 {len(kline_files)} 只, 档案 {len(info_files)} 只", started),
    )

    for f in info_files:
        code = f.name.replace(".basicinfo.json", "")
        try:
            info = parse_info_payload(load_json(f))
            if info:
                upsert_master(conn, info, source)
            else:
                record_error(conn, code, source, args.batch_id, "empty", "basicinfo 返回空档案")
                failed += 1
        except Exception as exc:  # noqa: BLE001
            record_error(conn, code, source, args.batch_id, "parse", str(exc)[:300])
            failed += 1

    for f in kline_files:
        code = f.name.replace(".kline.json", "")
        try:
            payload = load_json(f)
            if payload.get("error"):
                raise ValueError(str(payload["error"])[:300])
            rows, period, aftype = parse_kline_payload(payload)
            if not rows:
                record_error(conn, code, source, args.batch_id, "empty", "K 线返回空序列")
                failed += 1
                continue
            bars_total += upsert_kline(conn, code, rows, period, aftype, source)
            success += 1
        except Exception as exc:  # noqa: BLE001
            record_error(conn, code, source, args.batch_id, "parse", str(exc)[:300])
            failed += 1

    finished = now()
    status = "success" if failed == 0 else ("partial" if success else "failed")
    conn.execute(
        """UPDATE ingest_batch SET finished_at=?, status=?, total_count=?,
           success_count=?, failed_count=?, note=? WHERE batch_id=?""",
        (finished, status, total, success, failed, f"入库 K 线记录 {bars_total} 条", args.batch_id),
    )
    conn.commit()

    print(f"批次 {args.batch_id}: 成功 {success}/{total}, 失败 {failed}, K线记录 {bars_total} 条")
    conn.close()


if __name__ == "__main__":
    main()
