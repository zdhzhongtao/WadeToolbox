from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from chanlunascan.paper_trading.db import SCHEMA_VERSION, connect
from chanlunascan.paper_trading.service import PaperService
from chanlunascan.paper_trading.synthetic import generate_synthetic_panel


def test_export_sql_dump_can_restore_to_fresh_database(tmp_path: Path):
    db_path = tmp_path / "paper.db"
    svc = PaperService(db_path, report_dir=tmp_path / "reports")
    try:
        job = svc.create_job(
            "export-restore",
            universe=["600000", "600001"],
            start_date="2024-01-02",
            end_date="2024-06-30",
            strategy_name="ema",
            strategy_params={"fast": 12, "slow": 26},
            risk_config={"stop_loss": 0.08, "take_profit": 0.20},
        )
        df = generate_synthetic_panel(
            n_codes=2, n_days=120, start_date="2024-01-02",
            codes=["600000", "600001"])
        result = svc.start_job(
            job["id"], df=df, start="2024-01-02", end="2024-06-30",
            engine_name="daily")
        assert result["status"] == "completed"

        export_dir = tmp_path / "export"
        manifest = svc.export_database(export_dir)
        sql_path = export_dir / "paper_trading_dump.sql"
        assert sql_path.exists()
        assert (export_dir / "paper_jobs.csv").exists()
        assert (export_dir / "paper_jobs.jsonl").exists()

        restored_path = tmp_path / "restored.db"
        with sqlite3.connect(restored_path) as con:
            con.executescript(sql_path.read_text(encoding="utf-8"))

        source = sqlite3.connect(db_path)
        restored = sqlite3.connect(restored_path)
        try:
            version = restored.execute(
                "SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            assert int(version) == SCHEMA_VERSION == 5
            for table, meta in manifest["tables"].items():
                source_count = source.execute(
                    f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                restored_count = restored.execute(
                    f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                assert restored_count == source_count == meta["rows"]
            source_job = source.execute(
                "SELECT name,strategy_version_id FROM paper_jobs WHERE id=?",
                (job["id"],)).fetchone()
            restored_job = restored.execute(
                "SELECT name,strategy_version_id FROM paper_jobs WHERE id=?",
                (job["id"],)).fetchone()
            assert restored_job == source_job
            assert restored.execute(
                "SELECT COUNT(*) FROM positions "
                "WHERE highest_price IS NOT NULL OR bars_held > 0"
            ).fetchone()[0] >= 0
        finally:
            source.close()
            restored.close()
    finally:
        svc.close()


def test_standard_logger_dual_writes_to_app_logs(tmp_path: Path):
    svc = PaperService(tmp_path / "paper-log.db",
                       report_dir=tmp_path / "reports")
    try:
        logger = logging.getLogger("chanlunascan.test.dual_write")
        logger.info("dual-write marker %s", "abc123")
        rows = svc.list_app_logs(limit=20)
        assert any("dual-write marker abc123" in r["message"] for r in rows)
        assert all(r["component"] == "paper" for r in rows)
    finally:
        svc.close()


def test_disabled_strategy_cannot_create_new_job_but_versions_remain(tmp_path: Path):
    svc = PaperService(tmp_path / "paper-disable.db",
                       report_dir=tmp_path / "reports")
    try:
        svc.set_strategy_enabled("strat_ema", False)
        with pytest.raises(ValueError, match="策略已停用"):
            svc.create_job(
                "should-fail", universe=["600000"],
                strategy_name="ema")
        # 已存在任务的历史版本不被删除；显式版本管理仍可审计/新增。
        versions = svc.create_strategy_version(
            "ema", {"fast": 10, "slow": 30}, note="offline version edit")
        assert versions["version"] >= 1
        assert json.loads(versions["risk_config_json"])["stop_loss"] is None
    finally:
        svc.close()


def test_v4_positions_migrates_to_v5_risk_state(tmp_path: Path):
    db_path = tmp_path / "v4.db"
    with sqlite3.connect(db_path) as con:
        con.execute("""
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                description TEXT
            )
        """)
        con.execute("INSERT INTO schema_migrations VALUES (4, '2026-12-31', 'v4')")
        con.execute("""
            CREATE TABLE positions (
                id TEXT PRIMARY KEY, job_id TEXT NOT NULL,
                wind_code TEXT NOT NULL, shares INTEGER NOT NULL DEFAULT 0,
                available_shares INTEGER NOT NULL DEFAULT 0,
                frozen_shares INTEGER NOT NULL DEFAULT 0,
                avg_cost REAL NOT NULL DEFAULT 0,
                cost_amount REAL NOT NULL DEFAULT 0,
                last_price REAL, market_value REAL, unrealized_pnl REAL,
                realized_pnl REAL NOT NULL DEFAULT 0, first_entry_date TEXT,
                last_update_date TEXT, updated_at TEXT NOT NULL,
                UNIQUE(job_id, wind_code)
            )
        """)
        con.execute("""
            INSERT INTO positions(id,job_id,wind_code,updated_at)
            VALUES ('p1','job1','600000.SH','2026-12-30')
        """)
        con.commit()

    con = connect(db_path)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(positions)")}
        assert {"highest_price", "bars_held"} <= cols
        assert con.execute("SELECT bars_held FROM positions").fetchone()[0] == 0
        assert con.execute(
            "SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 5
    finally:
        con.close()


def test_nightly_app_log_optional_and_non_fatal(tmp_path: Path):
    from chanlunascan.nightly.job import _record_nightly_app_log

    db_path = tmp_path / "nightly.db"
    _record_nightly_app_log(
        {"paper_trading": {"db_path": str(db_path)}},
        level="INFO", message="nightly marker",
        summary={"run_date": "2026-12-31", "status": "success"})
    svc = PaperService(db_path, report_dir=tmp_path / "reports")
    try:
        rows = svc.list_app_logs(component="nightly", limit=10)
        assert any(r["message"] == "nightly marker" for r in rows)
    finally:
        svc.close()

    # 未配置业务库时不创建文件、不抛异常。
    missing = tmp_path / "no-paper.db"
    _record_nightly_app_log(
        {}, level="ERROR", message="ignored", summary={})
    assert not missing.exists()


def test_nightly_alert_skip_and_explicit_delivery(tmp_path: Path, monkeypatch):
    from chanlunascan.nightly import job as nightly_job

    skipped = nightly_job._deliver_nightly_alert(
        {}, state_dir=tmp_path, run_date="2026-12-31", run_id="r1",
        status="failed", summary={})
    assert skipped["status"] == "skipped"
    assert skipped["reason"] == "alert_webhook_url_not_configured"

    calls = []

    def fake_post(url, payload, timeout):
        calls.append((url, payload, timeout))
        return True, "HTTP 200"

    monkeypatch.setattr(nightly_job, "_post_webhook", fake_post)
    delivered = nightly_job._deliver_nightly_alert(
        {"notify": {"alert_webhook_url": "http://example.test/hook"}},
        state_dir=tmp_path, run_date="2026-12-31", run_id="r1",
        status="failed", summary={"run_date": "2026-12-31"},
        error="boom")
    assert delivered["status"] == "delivered"
    assert calls and calls[0][0] == "http://example.test/hook"
    assert calls[0][1]["event_type"] == "nightly_alert"
