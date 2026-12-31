#!/usr/bin/env python3
"""初始化本地可移植 SQLite 行情存档库，并载入全市场股票清单。

用法:
    python3 init_db.py [--db ../db/market_archive.sqlite] [--list ../artifacts/A股全市场代码清单_20261230.csv]

设计要点:
- 单文件 SQLite，便于复制存档、离线复测、回测与模拟盘读取；不依赖外部数据库服务。
- 主数据、K 线（日/周/月复用一张表，period 区分）、分钟线、复权信息、快照指标、
  公司事件、批次记录、错误日志、数据源快照、存档清单分表管理。
- 所有行情记录带 source 与 fetched_at，便于追溯来源与增量更新。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
DEFAULT_LIST = (
    BASE_DIR.parent.parent
    / "artifacts"
    / "A股全市场代码清单_20261230.csv"
)

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. 股票主数据（静态/准静态档案）
CREATE TABLE IF NOT EXISTS stock_master (
    wind_code      TEXT PRIMARY KEY,          -- Wind 代码，如 600519.SH
    name           TEXT,                      -- 证券简称
    exchange       TEXT,                      -- SH / SZ / BJ
    sina_code      TEXT,                      -- 新浪公开行情代码，如 sh600519
    board          TEXT,                      -- 上市板（主板/创业板/科创板/北交所等，Wind 档案回填）
    list_date      TEXT,                      -- 首发上市日期 YYYY-MM-DD
    industry       TEXT,                      -- Wind 行业分类明细
    is_st          TEXT,                      -- 是否风险警示：是/否
    trade_status   TEXT,                      -- 最新交易状态
    source         TEXT NOT NULL DEFAULT 'list_csv',
    active_flag    INTEGER NOT NULL DEFAULT 1,
    first_seen_at  TEXT,
    updated_at     TEXT
);

-- 2. 聚合 K 线（日 K=period 10，周 K=11，月 K=12；分钟线见 minute_kline）
CREATE TABLE IF NOT EXISTS kline_agg (
    wind_code      TEXT NOT NULL,
    trade_date     TEXT NOT NULL,             -- YYYY-MM-DD
    period         TEXT NOT NULL,             -- 10 日 / 11 周 / 12 月
    open           REAL,
    close          REAL,
    high           REAL,
    low            REAL,
    volume         REAL,                      -- 成交量（股）
    amount         REAL,                      -- 成交额（元），公开源缺失时为 NULL
    turnover_rate  REAL,                      -- 换手率（%），公开源缺失时为 NULL
    avg_price      REAL,                      -- 成交均价（可选）
    adjustment_type TEXT,                     -- 0 前复权 / 1 后复权 / 2 不复权
    source         TEXT NOT NULL,             -- wind_mcp / sina_public
    fetched_at     TEXT NOT NULL,
    PRIMARY KEY (wind_code, trade_date, period, source)
);
CREATE INDEX IF NOT EXISTS idx_kline_date ON kline_agg(trade_date);
CREATE INDEX IF NOT EXISTS idx_kline_code_period ON kline_agg(wind_code, period);

-- 3. 分钟级 K 线（按需拉取；全市场默认不批量下载，避免体积失控）
CREATE TABLE IF NOT EXISTS minute_kline (
    wind_code      TEXT NOT NULL,
    ts             TEXT NOT NULL,             -- ISO 时间戳
    open           REAL,
    close          REAL,
    high           REAL,
    low            REAL,
    volume         REAL,
    amount         REAL,
    turnover_rate  REAL,
    source         TEXT NOT NULL,
    fetched_at     TEXT NOT NULL,
    PRIMARY KEY (wind_code, ts, source)
);

-- 4. 复权信息
CREATE TABLE IF NOT EXISTS adjustment_meta (
    wind_code       TEXT NOT NULL,
    adjustment_type TEXT NOT NULL,
    benchmark_date  TEXT,
    source          TEXT NOT NULL,
    updated_at      TEXT,
    PRIMARY KEY (wind_code, adjustment_type, source)
);

-- 5. 行情快照/派生指标（通用键值表，避免指标扩容反复改表）
CREATE TABLE IF NOT EXISTS snapshot_indicator (
    wind_code       TEXT NOT NULL,
    snapshot_date   TEXT NOT NULL,
    indicator_name  TEXT NOT NULL,
    indicator_value TEXT,
    source          TEXT NOT NULL,
    fetched_at      TEXT NOT NULL,
    PRIMARY KEY (wind_code, snapshot_date, indicator_name, source)
);

-- 6. 公司事件（分红、融资、风险警示变动等结构化事件）
CREATE TABLE IF NOT EXISTS corporate_event (
    wind_code    TEXT NOT NULL,
    event_date   TEXT NOT NULL,
    event_type   TEXT NOT NULL,
    detail_json  TEXT,
    source       TEXT NOT NULL,
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (wind_code, event_date, event_type, source)
);

-- 7. 拉取批次记录
CREATE TABLE IF NOT EXISTS ingest_batch (
    batch_id      TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    scope_desc    TEXT,
    started_at    TEXT,
    finished_at   TEXT,
    status        TEXT,                      -- running / success / partial / failed
    total_count   INTEGER DEFAULT 0,
    success_count INTEGER DEFAULT 0,
    failed_count  INTEGER DEFAULT 0,
    note          TEXT
);

-- 8. 错误日志（失败标的 + 原因 + 重试状态，支持断点续传与重试）
CREATE TABLE IF NOT EXISTS ingest_error (
    wind_code    TEXT NOT NULL,
    source       TEXT NOT NULL,
    batch_id     TEXT,
    error_type   TEXT,                        -- network / empty / parse / auth / invalid_code ...
    reason       TEXT,
    retry_status TEXT NOT NULL DEFAULT 'pending',  -- pending / retried / resolved / skipped
    created_at    TEXT,
    updated_at   TEXT,
    PRIMARY KEY (wind_code, source, batch_id)
);

-- 9. 数据源快照（来源、覆盖范围、字段、授权口径）
CREATE TABLE IF NOT EXISTS data_source_snapshot (
    source         TEXT PRIMARY KEY,
    tool_or_endpoint TEXT,
    coverage_note  TEXT,
    record_count   INTEGER,
    fetched_at     TEXT,
    license_note   TEXT,
    fields_note    TEXT
);

-- 10. 存档清单（每次导出备份的文件、校验值与记录数）
CREATE TABLE IF NOT EXISTS archive_manifest (
    archive_id        TEXT PRIMARY KEY,
    created_at        TEXT,
    db_file           TEXT,
    file_list_json    TEXT,
    record_counts_json TEXT,
    sha256_db         TEXT,
    note              TEXT
);
"""


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def load_list(conn: sqlite3.Connection, list_path: Path) -> int:
    if not list_path.exists():
        raise FileNotFoundError(f"清单文件不存在: {list_path}")
    ts = now()
    n = 0
    with list_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = (row.get("Wind代码") or "").strip()
            if not code:
                continue
            conn.execute(
                """
                INSERT INTO stock_master
                    (wind_code, name, exchange, sina_code, source, active_flag,
                     first_seen_at, updated_at)
                VALUES (?, ?, ?, ?, 'list_csv', 1, ?, ?)
                ON CONFLICT(wind_code) DO UPDATE SET
                    name = excluded.name,
                    exchange = excluded.exchange,
                    sina_code = excluded.sina_code,
                    updated_at = excluded.updated_at
                """,
                (
                    code,
                    (row.get("证券简称") or "").strip(),
                    (row.get("交易所") or "").strip(),
                    (row.get("新浪代码") or "").strip(),
                    ts,
                    ts,
                ),
            )
            n += 1
    conn.commit()
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--list", type=Path, default=DEFAULT_LIST)
    args = ap.parse_args()

    conn = connect(args.db)
    init_schema(conn)
    n = load_list(conn, args.list)

    counts = conn.execute(
        "SELECT exchange, COUNT(*) FROM stock_master GROUP BY exchange ORDER BY exchange"
    ).fetchall()
    print(f"数据库: {args.db}")
    print(f"清单入库: {n} 只")
    for ex, c in counts:
        print(f"  {ex}: {c}")
    conn.close()


if __name__ == "__main__":
    main()
