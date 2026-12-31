"""从只读日 K 库导出周/月聚合 K 线（文件或独立派生库）。

复用 :func:`chanlunascan.chanlun.multitimeframe.aggregate_higher`
（ISO 周键 / 自然月分组，空数据与缺字段健壮）。

边界：

- 源行情库以 ``mode=ro`` 打开；**默认只写 JSON/CSV 文件**，不写源库
  period=11/12。
- ``--output-db`` 必须是独立 SQLite（与源库同路径直接拒绝），写入
  ``kline_agg_higher`` 表，按 (wind_code, period, trade_date) 幂等 upsert。
- 不联网、不补造缺失交易日；源数据为空时输出空行文件与零计数。
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Optional

from ..chanlun.multitimeframe import aggregate_higher
from .coverage import _connect_readonly, _table_exists
from .universe_snapshot import ensure_distinct_db

#: 周 K / 月 K 周期标识（与 kline_agg.period 一致）。
HIGHER_PERIODS: tuple[str, ...] = ("11", "12")

CSV_FIELDS: tuple[str, ...] = (
    "wind_code", "period", "date", "open", "high", "low", "close",
    "volume", "amount", "turnover", "avg_price",
)

#: 日 K 读取列（按实际表结构裁剪）。
_SELECT_COLUMNS = (
    "wind_code", "trade_date", "open", "high", "low", "close",
    "volume", "amount", "turnover_rate", "avg_price",
    "source", "adjustment_type", "fetched_at",
)


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _query_daily(
    conn: sqlite3.Connection,
    *,
    codes: Optional[list[str]],
    start: Optional[str],
    end: Optional[str],
    source: Optional[str],
    adjustment_type: Optional[str],
) -> list[dict[str, Any]]:
    if not _table_exists(conn, "kline_agg"):
        return []
    available = _column_names(conn, "kline_agg")
    columns = [c for c in _SELECT_COLUMNS if c in available]
    if "wind_code" not in columns or "trade_date" not in columns:
        return []
    if not any(c in available for c in ("open", "high", "low", "close")):
        return []

    sql = f"SELECT {', '.join(columns)} FROM kline_agg WHERE period='10'"
    params: list[Any] = []
    if codes:
        placeholders = ",".join("?" for _ in codes)
        sql += f" AND wind_code IN ({placeholders})"
        params.extend(codes)
    if start:
        sql += " AND trade_date >= ?"
        params.append(start)
    if end:
        sql += " AND trade_date <= ?"
        params.append(end)
    if source and "source" in available:
        sql += " AND source=?"
        params.append(source)
    if adjustment_type and "adjustment_type" in available:
        sql += " AND adjustment_type=?"
        params.append(adjustment_type)
    sql += " ORDER BY wind_code, trade_date"

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []
    return [dict(zip(columns, row)) for row in rows]


def _dedupe(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """同一 (code, trade_date) 多来源/复权重复时保留 fetched_at 最新者。"""
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    duplicates = 0
    for row in rows:
        key = (str(row.get("wind_code")), str(row.get("trade_date")))
        fetched = str(row.get("fetched_at") or "")
        existing = latest.get(key)
        if existing is None:
            latest[key] = row
        else:
            duplicates += 1
            if fetched > str(existing.get("fetched_at") or ""):
                latest[key] = row
    return list(latest.values()), duplicates


def _to_aggregate_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": row.get("trade_date"),
        "open": row.get("open"),
        "high": row.get("high"),
        "low": row.get("low"),
        "close": row.get("close"),
        "volume": row.get("volume"),
        "amount": row.get("amount"),
        "turnover": row.get("turnover_rate"),
        "avg_price": row.get("avg_price"),
    }


def build_higher_export(
    db_path: str | Path,
    period: str,
    *,
    codes: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    source: Optional[str] = None,
    adjustment_type: Optional[str] = None,
) -> dict[str, Any]:
    """读取只读日 K 并聚合为周/月线报告 dict（不写库、不写文件）。"""
    if period not in HIGHER_PERIODS:
        raise ValueError(
            f"不支持的聚合周期 {period!r}；仅支持 11(周K)/12(月K)"
        )

    db_path = Path(db_path).expanduser()
    generated_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    report: dict[str, Any] = {
        "schema_version": 1,
        "period": period,
        "generated_at": generated_at,
        "source_db": str(db_path),
        "filters": {
            "codes": codes or [],
            "start": start,
            "end": end,
            "source": source,
            "adjustment_type": adjustment_type,
        },
        "counts": {
            "daily_rows": 0,
            "deduped_duplicates": 0,
            "codes_total": 0,
            "codes_with_rows": 0,
            "codes_empty": 0,
            "aggregated_rows": 0,
            "date_min": None,
            "date_max": None,
        },
        "rows": [],
        "warnings": [],
    }

    if not db_path.exists():
        report["warnings"].append(f"行情库不存在: {db_path}")
        return report

    conn = _connect_readonly(db_path)
    if conn is None:
        report["warnings"].append(f"行情库无法只读打开: {db_path}")
        return report

    if not _table_exists(conn, "kline_agg"):
        report["warnings"].append("kline_agg 表不存在；无日K可聚合")
    try:
        raw = _query_daily(
            conn,
            codes=codes,
            start=start,
            end=end,
            source=source,
            adjustment_type=adjustment_type,
        )
    finally:
        conn.close()
    if not raw and not report["warnings"]:
        report["warnings"].append("查询区间内无日K行（空输入）")

    deduped, duplicates = _dedupe(raw)
    report["counts"]["daily_rows"] = len(raw)
    report["counts"]["deduped_duplicates"] = duplicates

    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in deduped:
        code = str(row.get("wind_code") or "")
        if not code:
            continue
        by_code.setdefault(code, []).append(row)

    report["counts"]["codes_total"] = len(by_code)
    aggregated: list[dict[str, Any]] = []
    dates: list[str] = []

    for code in sorted(by_code):
        records = [_to_aggregate_record(r) for r in by_code[code]]
        bars = aggregate_higher(records, period)
        if not bars:
            report["counts"]["codes_empty"] += 1
            continue
        report["counts"]["codes_with_rows"] += 1
        for bar in bars:
            out = {"wind_code": code, "period": period}
            out.update(bar)
            aggregated.append(out)
            if bar.get("date"):
                dates.append(str(bar["date"]))

    aggregated.sort(key=lambda r: (r["wind_code"], str(r.get("date"))))
    report["rows"] = aggregated
    report["counts"]["aggregated_rows"] = len(aggregated)
    if dates:
        report["counts"]["date_min"] = min(dates)
        report["counts"]["date_max"] = max(dates)
    return report


def write_higher_json(report: dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 同目录临时文件 + 原子替换，保证重复执行产生完整文件而非半截。
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{out_path.name}.", suffix=".tmp", dir=str(out_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, default=str)
        os.replace(tmp_name, out_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return out_path


def write_higher_csv(report: dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{out_path.name}.", suffix=".tmp", dir=str(out_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(CSV_FIELDS))
            writer.writeheader()
            for row in report.get("rows", []):
                writer.writerow({k: row.get(k) for k in CSV_FIELDS})
        os.replace(tmp_name, out_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return out_path


def _ensure_higher_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kline_agg_higher (
            wind_code TEXT NOT NULL,
            period TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume REAL,
            amount REAL,
            turnover REAL,
            avg_price REAL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (wind_code, period, trade_date)
        )
        """
    )


def write_higher_db(report: dict[str, Any], output_db: Path,
                    source_db: Path) -> dict[str, int]:
    """幂等写入独立派生库（按 wind_code+period+trade_date upsert）。"""
    output_db = Path(output_db)
    ensure_distinct_db(source_db, output_db)
    output_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(output_db, timeout=30)
    try:
        _ensure_higher_schema(conn)
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        rows = [
            (
                r.get("wind_code"), r.get("period"), r.get("date"),
                r.get("open"), r.get("high"), r.get("low"), r.get("close"),
                r.get("volume"), r.get("amount"), r.get("turnover"),
                r.get("avg_price"), now,
            )
            for r in report.get("rows", [])
        ]
        conn.executemany(
            """
            INSERT INTO kline_agg_higher (
                wind_code, period, trade_date, open, high, low, close,
                volume, amount, turnover, avg_price, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(wind_code, period, trade_date) DO UPDATE SET
                open=excluded.open,
                high=excluded.high,
                low=excluded.low,
                close=excluded.close,
                volume=excluded.volume,
                amount=excluded.amount,
                turnover=excluded.turnover,
                avg_price=excluded.avg_price,
                updated_at=excluded.updated_at
            """,
            rows,
        )
        conn.commit()
        period = report.get("period")
        total = int(conn.execute(
            "SELECT COUNT(*) FROM kline_agg_higher WHERE period=?",
            (period,),
        ).fetchone()[0])
    finally:
        conn.close()
    return {"upserted": len(rows), "period_rows": total}


def export_higher(
    db_path: str | Path,
    period: str,
    *,
    codes: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    source: Optional[str] = None,
    adjustment_type: Optional[str] = None,
    out_path: Optional[str | Path] = None,
    fmt: str = "json",
    output_db: Optional[str | Path] = None,
) -> dict[str, Any]:
    """聚合 + 可选文件/派生库输出；返回带产物路径与写入计数的报告。"""
    report = build_higher_export(
        db_path,
        period,
        codes=codes,
        start=start,
        end=end,
        source=source,
        adjustment_type=adjustment_type,
    )
    written: dict[str, str] = {}
    if out_path:
        if fmt == "csv":
            path = write_higher_csv(report, Path(out_path))
        else:
            path = write_higher_json(report, Path(out_path))
        written["file"] = str(path)
    if output_db:
        counts = write_higher_db(report, Path(output_db), Path(db_path))
        report["db_write"] = counts
        written["output_db"] = str(Path(output_db))
    report["written"] = written
    return report
