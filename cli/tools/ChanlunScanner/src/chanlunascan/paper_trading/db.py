"""模拟盘运行时数据库：路径解析、幂等迁移与连接。

安全边界：

* 运行时库与只读行情库（``market_archive.sqlite``）严格分离；本模块只对
  ``PAPER_TRADING_DB`` 指定的模拟盘库执行 DDL/DML，绝不打开或写行情库。
* 默认放在仓库外的 ``~/.local/share/wadetoolbox/paper-trading/paper.db``；
  仓库内联调用可用 ``.runtime/paper.db``（已被 .gitignore 忽略）。
* 迁移脚本 ``schema/migrations/paper_trading_schema.sql`` 全部使用
  ``CREATE TABLE/INDEX/TRIGGER/VIEW IF NOT EXISTS``，可重复执行；
  ``schema_migrations`` 记录已应用版本。
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SCHEMA_VERSION = 3


def _resolve_schema_file() -> Path:
    """定位工程根下 ``schema/migrations/paper_trading_schema.sql``。

    开发布局：``<root>/src/chanlunascan/paper_trading/db.py``（root = parents[3]）；
    同时向上查找以兼容打包/安装后的目录结构。
    """
    here = Path(__file__).resolve()
    candidates = []
    if len(here.parents) > 3:
        candidates.append(here.parents[3])
    candidates.extend(here.parents)
    for base in candidates:
        candidate = base / "schema" / "migrations" / "paper_trading_schema.sql"
        if candidate.exists():
            return candidate
    return (here.parents[3] if len(here.parents) > 3 else here.parent) / \
        "schema" / "migrations" / "paper_trading_schema.sql"


SCHEMA_FILE = _resolve_schema_file()

# 明确禁止作为模拟盘运行时库的文件名（防止误把只读行情库当可写库）。
FORBIDDEN_DB_NAMES = {
    "market_archive.sqlite",
    "market_archive.sqlite-wal",
    "market_archive.sqlite-shm",
}


def default_db_path() -> Path:
    """返回默认运行时库路径（仓库外用户目录）。"""
    home = Path(os.environ.get("HOME", str(Path.home())))
    return home / ".local" / "share" / "wadetoolbox" / "paper-trading" / "paper.db"


def resolve_db_path(explicit: Optional[str | Path] = None) -> Path:
    """优先级：显式参数 > ``PAPER_TRADING_DB`` > 仓库外默认路径。"""
    raw = explicit or os.environ.get("PAPER_TRADING_DB")
    path = Path(raw) if raw else default_db_path()
    if path.name in FORBIDDEN_DB_NAMES:
        raise ValueError(
            f"拒绝把只读行情库作为模拟盘运行时库：{path}。"
            "请使用独立的 paper-trading.db 路径；行情库只能以 mode=ro 读取。"
        )
    return path


def connect(db_path: str | Path, *, migrate: bool = True) -> sqlite3.Connection:
    """打开（必要时创建）模拟盘库并执行幂等迁移。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    if migrate:
        migrate_schema(con)
    return con


def _column_names(con: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}


def _apply_v2_performance_events(con: sqlite3.Connection) -> None:
    """旧库补齐运行性能字段与操作时间线；新库由 schema 文件直接创建。"""
    run_cols = {
        "duration_seconds": "REAL",
        "peak_rss_mb": "REAL",
        "rows_per_second": "REAL",
        "metrics_json": "TEXT",
        "stage_timings_json": "TEXT",
    }
    existing = _column_names(con, "job_runs")
    for name, decl in run_cols.items():
        if name not in existing:
            con.execute(f"ALTER TABLE job_runs ADD COLUMN {name} {decl}")

    con.execute(
        """
        CREATE TABLE IF NOT EXISTS job_events (
            id              TEXT PRIMARY KEY,
            job_id          TEXT,
            run_id          TEXT,
            event_type      TEXT NOT NULL,
            status          TEXT,
            message         TEXT,
            metrics_json    TEXT,
            created_at      TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
            FOREIGN KEY (run_id) REFERENCES job_runs(id) ON DELETE SET NULL
        )
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_events_job_time "
        "ON job_events(job_id, created_at)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_events_run ON job_events(run_id)"
    )


def _apply_v3_daily_state_machine(con: sqlite3.Connection) -> None:
    """旧库补齐逐日状态机字段：卖出冻结、等待原因、信号可执行说明。

    新库由 schema 文件直接创建；这里只对历史库做幂等 ALTER。
    """
    order_cols = {
        "frozen_shares": "INTEGER NOT NULL DEFAULT 0",
        "last_wait_date": "TEXT",
        "wait_reason": "TEXT",
    }
    existing_orders = _column_names(con, "orders")
    for name, decl in order_cols.items():
        if name not in existing_orders:
            con.execute(f"ALTER TABLE orders ADD COLUMN {name} {decl}")

    pos_cols = {"frozen_shares": "INTEGER NOT NULL DEFAULT 0"}
    existing_pos = _column_names(con, "positions")
    for name, decl in pos_cols.items():
        if name not in existing_pos:
            con.execute(f"ALTER TABLE positions ADD COLUMN {name} {decl}")

    sig_cols = {"exec_note": "TEXT"}
    existing_sig = _column_names(con, "signal_events")
    for name, decl in sig_cols.items():
        if name not in existing_sig:
            con.execute(f"ALTER TABLE signal_events ADD COLUMN {name} {decl}")


def migrate_schema(con: sqlite3.Connection) -> None:
    """幂等执行 paper schema，并登记迁移版本。"""
    if not SCHEMA_FILE.exists():
        raise FileNotFoundError(f"paper schema 缺失：{SCHEMA_FILE}")
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    con.executescript(sql)
    applied = con.execute(
        "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
    ).fetchone()[0]
    if applied < 2:
        _apply_v2_performance_events(con)
    if applied < 3:
        _apply_v3_daily_state_machine(con)
    con.execute(
        "INSERT INTO schema_migrations(version, applied_at, description) "
        "VALUES (?, ?, ?) ON CONFLICT(version) DO NOTHING",
        (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "paper_trading_schema v3: daily state machine freeze/wait/exec_note"),
    )
    con.commit()


def is_market_archive_path(path: str | Path) -> bool:
    """供清理保护复用：判断目标是否指向只读行情库。"""
    return Path(path).name in FORBIDDEN_DB_NAMES
