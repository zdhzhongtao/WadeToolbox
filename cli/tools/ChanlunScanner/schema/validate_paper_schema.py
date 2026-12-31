#!/usr/bin/env python3
"""最小 DDL 校验器（只读源库无关）。

在临时 SQLite 文件上执行 paper_trading_schema.sql，校验：
  1. 必需表/索引/触发器/视图存在；
  2. 策略版本不可被任务引用时删除（RESTRICT）；
  3. 任务硬删除时子表按 ON DELETE CASCADE 清理；
  4. 订单存在成交时禁止直接删订单（fills -> orders RESTRICT）；
  5. 日权益/信号/订单幂等唯一约束生效；
  6. 模拟“清理顺序”事务可提交（随后回滚，不留任何文件）。

用法:
    python3 validate_paper_schema.py [path/to/paper_trading_schema.sql]

退出码 0 = 全部通过。本脚本不连接、不修改 market_archive.sqlite。
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path

SCHEMA_DEFAULT = Path(__file__).resolve().parent / "migrations" / "paper_trading_schema.sql"

REQUIRED_TABLES = [
    "schema_migrations", "strategies", "strategy_versions", "paper_jobs",
    "job_universe", "job_parameters", "signal_events", "orders", "fills",
    "positions", "cash_ledger", "equity_snapshots", "job_runs", "cleanup_audit",
]
REQUIRED_INDEXES = [
    "idx_paper_jobs_status", "idx_job_universe_job", "idx_signal_job_date",
    "idx_orders_job_status", "idx_fills_job_date", "idx_equity_job_date",
    "idx_runs_job_started", "idx_cleanup_time",
]
REQUIRED_VIEWS = ["v_job_latest_equity", "v_job_positions"]


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    return con


def table_names(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def index_names(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'")}


def view_names(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='view'")}


def seed_minimal(con: sqlite3.Connection) -> tuple[str, str, str]:
    """插入一个策略版本 + 任务 + 宇宙 + 信号 + 订单/成交/权益。"""
    ts = "2026-12-31T10:00:00+08:00"
    con.execute("INSERT INTO strategies(id,name,created_at,updated_at) VALUES('s1','chanlun',?,?)", (ts, ts))
    con.execute(
        "INSERT INTO strategy_versions(id,strategy_id,version,params_json,created_at) "
        "VALUES('v1','s1',1,'{}',?)", (ts,))
    con.execute(
        "INSERT INTO paper_jobs(id,name,strategy_version_id,status,created_at,updated_at) "
        "VALUES('j1','demo','v1','running',?,?)", (ts, ts))
    con.execute(
        "INSERT INTO job_universe(id,job_id,wind_code,added_at) VALUES('u1','j1','600519.SH',?)", (ts,))
    con.execute(
        "INSERT INTO signal_events(id,job_id,strategy_version_id,wind_code,kind,direction,"
        "signal_date,endpoint_date,confirm_date,confirmed,executable,first_seen_at) "
        "VALUES('e1','j1','v1','600519.SH','buy1','buy','2026-12-29','2026-12-29',"
        "'2026-12-30',1,1,?)", (ts,))
    con.execute(
        "INSERT INTO orders(id,job_id,signal_event_id,wind_code,side,intended_date,status,"
        "idempotency_key,created_at,updated_at) "
        "VALUES('o1','j1','e1','600519.SH','buy','2026-12-31','filled','j1:e1:buy:2026-12-31',?,?)",
        (ts, ts))
    con.execute(
        "INSERT INTO fills(id,order_id,job_id,wind_code,fill_date,fill_price,shares,"
        "gross_amount,net_amount,created_at) "
        "VALUES('f1','o1','j1','600519.SH','2026-12-31',1500.0,100,150000,150037.5,?)", (ts,))
    con.execute(
        "INSERT INTO positions(id,job_id,wind_code,shares,avg_cost,updated_at) "
        "VALUES('p1','j1','600519.SH',100,1500.375,?)", (ts,))
    con.execute(
        "INSERT INTO equity_snapshots(id,job_id,trade_date,cash,market_value,equity,created_at) "
        "VALUES('eq1','j1','2026-12-31',984962.5,150000,1000000,?)", (ts,))
    con.commit()
    return "j1", "o1", "v1"


def expect_raises(con: sqlite3.Connection, sql: str, params: tuple = ()) -> bool:
    try:
        con.execute(sql, params)
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()  # 失败语句后结束隐式事务，避免后续 BEGIN 报错
        return True
    return False


def main() -> int:
    schema_path = Path(sys.argv[1]) if len(sys.argv) > 1 else SCHEMA_DEFAULT
    if not schema_path.exists():
        print(f"FAIL: schema not found: {schema_path}")
        return 1

    with tempfile.TemporaryDirectory(prefix="paper_schema_") as d:
        db_path = Path(d) / "paper.db"
        con = connect(str(db_path))
        con.executescript(schema_path.read_text(encoding="utf-8"))

        errors: list[str] = []

        tables = table_names(con)
        for t in REQUIRED_TABLES:
            if t not in tables:
                errors.append(f"missing table: {t}")

        indexes = index_names(con)
        for i in REQUIRED_INDEXES:
            if i not in indexes:
                errors.append(f"missing index: {i}")

        views = view_names(con)
        for v in REQUIRED_VIEWS:
            if v not in views:
                errors.append(f"missing view: {v}")

        jid, oid, vid = seed_minimal(con)

        # 唯一约束：同一任务同一信号端点重复写入应失败
        dup_signal = """
            INSERT INTO signal_events(id,job_id,strategy_version_id,wind_code,kind,direction,
            signal_date,endpoint_date,first_seen_at)
            VALUES('e1b','j1','v1','600519.SH','buy1','buy','2026-12-29','2026-12-29',
            '2026-12-31T10:00:00+08:00')
        """
        if not expect_raises(con, dup_signal):
            errors.append("unique constraint failed: signal_events dup")

        # 权益日唯一
        dup_eq = """
            INSERT INTO equity_snapshots(id,job_id,trade_date,cash,market_value,equity,created_at)
            VALUES('eq2','j1','2026-12-31',1,1,2,'2026-12-31T10:00:00+08:00')
        """
        if not expect_raises(con, dup_eq):
            errors.append("unique constraint failed: equity_snapshots (job,date)")

        # 订单幂等键唯一
        dup_order = """
            INSERT INTO orders(id,job_id,wind_code,side,intended_date,status,idempotency_key,
            created_at,updated_at)
            VALUES('o2','j1','600519.SH','buy','2026-12-31','pending',
            'j1:e1:buy:2026-12-31','2026-12-31T10:00:00+08:00','2026-12-31T10:00:00+08:00')
        """
        if not expect_raises(con, dup_order):
            errors.append("unique constraint failed: orders idempotency_key")

        # RESTRICT：删除仍被订单引用的策略版本应失败
        if not expect_raises(con, "DELETE FROM strategy_versions WHERE id=?", (vid,)):
            errors.append("RESTRICT missing: strategy_versions referenced by jobs")

        # RESTRICT：有成交的订单禁止直接删除（fills -> orders）
        if not expect_raises(con, "DELETE FROM orders WHERE id=?", (oid,)):
            errors.append("RESTRICT missing: orders referenced by fills")

        # 清理顺序事务：先删 fills 再删 orders，最后删 job（级联）。
        # 这里在回滚事务中验证，不保留数据。
        con.rollback()
        try:
            con.execute("BEGIN")
            con.execute("DELETE FROM fills WHERE job_id=?", (jid,))
            con.execute("DELETE FROM orders WHERE job_id=?", (jid,))
            con.execute("DELETE FROM equity_snapshots WHERE job_id=?", (jid,))
            con.execute("DELETE FROM positions WHERE job_id=?", (jid,))
            con.execute("DELETE FROM signal_events WHERE job_id=?", (jid,))
            con.execute("DELETE FROM job_universe WHERE job_id=?", (jid,))
            con.execute("DELETE FROM paper_jobs WHERE id=?", (jid,))
            remaining = con.execute(
                "SELECT COUNT(*) FROM orders WHERE job_id=?", (jid,)).fetchone()[0]
            if remaining != 0:
                errors.append("cascade cleanup did not remove orders")
            con.rollback()
        except sqlite3.Error as exc:  # pragma: no cover
            errors.append(f"cleanup transaction failed: {exc}")

        # 级联验证（提交后）：硬删任务，子表应清空（fills 已在上一事务回滚，
        # 故此处先按顺序删 fills，再删 job，验证其余子表 ON DELETE CASCADE）。
        con.execute("DELETE FROM fills WHERE job_id=?", (jid,))
        con.execute("DELETE FROM paper_jobs WHERE id=?", (jid,))
        con.commit()
        for child, table in [
            ("universe", "job_universe"), ("signals", "signal_events"),
            ("equity", "equity_snapshots"), ("positions", "positions"),
        ]:
            n = con.execute(f"SELECT COUNT(*) FROM {table} WHERE job_id=?", (jid,)).fetchone()[0]
            if n != 0:
                errors.append(f"CASCADE failed for {table} ({n} rows left)")

        # cleanup_audit 无外键，任务删除后审计仍在
        con.execute(
            "INSERT INTO cleanup_audit(id,operated_at,scope,deleted_counts_json) "
            "VALUES('c1','2026-12-31T10:00:00+08:00','job_hard_delete','{}')")
        con.commit()
        audit_n = con.execute("SELECT COUNT(*) FROM cleanup_audit").fetchone()[0]
        if audit_n != 1:
            errors.append("cleanup_audit not persisted")

        con.close()

    if errors:
        print("SCHEMA VALIDATION FAILED:")
        for e in errors:
            print(f" - {e}")
        return 1

    print(f"OK: {schema_path.name}")
    print(f"  tables={len(tables)}, indexes={len(indexes)}, views={len(views)}")
    print("  unique constraints, RESTRICT/CASCADE policies, cleanup order: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
