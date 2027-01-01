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

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

SCHEMA_VERSION = 5

# 标准库 HTTPServer 每请求独立建连；SQLite DDL 并发执行会出现 database is locked。
# 同进程内串行化迁移，跨进程仍由 busy_timeout 和 SQLite 事务处理。
_MIGRATION_LOCK = threading.Lock()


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
    con.execute("PRAGMA busy_timeout = 30000")
    con.execute("PRAGMA foreign_keys = ON")
    if migrate:
        with _MIGRATION_LOCK:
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


def _apply_v4_strategy_fit_logs(con: sqlite3.Connection) -> None:
    """v4 新表由完整 schema 幂等创建；旧库补齐策略参数指纹列。"""
    version_cols = _column_names(con, "strategy_versions")
    if "fingerprint" not in version_cols:
        con.execute("ALTER TABLE strategy_versions ADD COLUMN fingerprint TEXT")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_strategy_versions_fingerprint "
        "ON strategy_versions(strategy_id, fingerprint) "
        "WHERE fingerprint IS NOT NULL"
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_strategy_fit (
            id                      TEXT PRIMARY KEY,
            snapshot_date           TEXT NOT NULL,
            wind_code               TEXT NOT NULL,
            strategy_name           TEXT NOT NULL,
            strategy_version_id     TEXT,
            score                   REAL NOT NULL DEFAULT 0,
            tier                    TEXT NOT NULL DEFAULT 'insufficient_data',
            confidence              REAL NOT NULL DEFAULT 0,
            reasons_json            TEXT,
            features_json           TEXT,
            data_status             TEXT NOT NULL DEFAULT 'unknown',
            created_at              TEXT NOT NULL,
            UNIQUE (snapshot_date, wind_code, strategy_name),
            FOREIGN KEY (strategy_version_id)
                REFERENCES strategy_versions(id) ON DELETE SET NULL
        )
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_stock_fit_date_code "
        "ON stock_strategy_fit(snapshot_date, wind_code)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_stock_fit_strategy_score "
        "ON stock_strategy_fit(strategy_name, score DESC)"
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS app_logs (
            id              TEXT PRIMARY KEY,
            created_at      TEXT NOT NULL,
            level           TEXT NOT NULL DEFAULT 'INFO',
            component       TEXT NOT NULL DEFAULT 'paper',
            event_type      TEXT,
            job_id          TEXT,
            run_id          TEXT,
            message         TEXT NOT NULL,
            details_json    TEXT,
            FOREIGN KEY (job_id) REFERENCES paper_jobs(id) ON DELETE CASCADE,
            FOREIGN KEY (run_id) REFERENCES job_runs(id) ON DELETE SET NULL
        )
        """
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_logs_time ON app_logs(created_at DESC)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_logs_job ON app_logs(job_id, created_at)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_logs_level ON app_logs(level, created_at)"
    )


def _apply_v5_risk_exit_state(con: sqlite3.Connection) -> None:
    """v5 为逐日风控退出补充持仓最高价与持有 bar 计数。"""
    pos_cols = _column_names(con, "positions")
    if "highest_price" not in pos_cols:
        con.execute("ALTER TABLE positions ADD COLUMN highest_price REAL")
    if "bars_held" not in pos_cols:
        con.execute(
            "ALTER TABLE positions ADD COLUMN bars_held INTEGER NOT NULL DEFAULT 0")


def _seed_builtin_strategies(con: sqlite3.Connection) -> None:
    """幂等写入内置策略目录；不覆盖用户的启用状态与自定义名称。"""
    from .strategies import STRATEGY_CATALOG

    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for key, entry in STRATEGY_CATALOG.items():
        strategy_id = f"strat_{entry['canonical_id']}"
        con.execute(
            """
            INSERT INTO strategies(
                id,name,title,description,strategy_type,param_schema,
                default_params,enabled,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,1,?,?)
            ON CONFLICT(id) DO UPDATE SET
                title=COALESCE(strategies.title, excluded.title),
                description=CASE WHEN strategies.description IS NULL
                                 OR strategies.description=''
                                 THEN excluded.description
                                 ELSE strategies.description END,
                strategy_type=excluded.strategy_type,
                param_schema=excluded.param_schema,
                default_params=excluded.default_params,
                updated_at=excluded.updated_at
            """,
            (strategy_id, key, entry["title"], entry.get("description", ""),
             entry["strategy_type"],
             json.dumps(entry.get("params_schema") or {}, ensure_ascii=False),
             json.dumps(entry.get("default_params") or {}, ensure_ascii=False),
             ts, ts),
        )


def migrate_schema(con: sqlite3.Connection) -> None:
    """幂等执行 paper schema，并登记迁移版本。"""
    if not SCHEMA_FILE.exists():
        raise FileNotFoundError(f"paper schema 缺失：{SCHEMA_FILE}")
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    con.executescript(sql)
    _seed_builtin_strategies(con)
    applied = con.execute(
        "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
    ).fetchone()[0]
    if applied < 2:
        _apply_v2_performance_events(con)
    if applied < 3:
        _apply_v3_daily_state_machine(con)
    if applied < 4:
        _apply_v4_strategy_fit_logs(con)
    if applied < 5:
        _apply_v5_risk_exit_state(con)
    con.execute(
        "INSERT INTO schema_migrations(version, applied_at, description) "
        "VALUES (?, ?, ?) ON CONFLICT(version) DO NOTHING",
        (SCHEMA_VERSION, datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "paper_trading_schema v5: risk exit high-water mark and bars held"),
    )
    con.commit()


def is_market_archive_path(path: str | Path) -> bool:
    """供清理保护复用：判断目标是否指向只读行情库。"""
    return Path(path).name in FORBIDDEN_DB_NAMES
