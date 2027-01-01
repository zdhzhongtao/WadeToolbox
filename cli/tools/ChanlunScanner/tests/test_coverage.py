"""数据新鲜度/覆盖报告：临时库合成数据，不碰主行情库、不联网。"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.coverage import (
    STATUS_OK,
    STATUS_PARTIAL,
    STATUS_UNAVAILABLE,
    build_coverage_report,
    format_coverage_summary,
)


SCHEMA = """
CREATE TABLE kline_agg (
    wind_code TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    period TEXT NOT NULL,
    source TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL,
    volume REAL, amount REAL, turnover_rate REAL, avg_price REAL,
    PRIMARY KEY (wind_code, trade_date, period, source)
);
CREATE TABLE stock_master (wind_code TEXT PRIMARY KEY, name TEXT);
CREATE TABLE minute_kline (
    wind_code TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL,
    volume REAL, amount REAL, source TEXT
);
CREATE TABLE kline_min (
    wind_code TEXT NOT NULL, freq TEXT NOT NULL, ts TEXT NOT NULL,
    trade_date TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL,
    volume REAL, amount REAL, turnover_rate REAL, avg_price REAL,
    source TEXT NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (wind_code, freq, ts, source)
);
CREATE TABLE ingest_batch (
    batch_id TEXT PRIMARY KEY, source TEXT, scope_desc TEXT, started_at TEXT,
    finished_at TEXT, status TEXT, total_count INTEGER, success_count INTEGER,
    failed_count INTEGER, note TEXT
);
CREATE TABLE ingest_error (
    wind_code TEXT, source TEXT, batch_id TEXT, error_type TEXT,
    reason TEXT, retry_status TEXT, created_at TEXT, updated_at TEXT,
    PRIMARY KEY (wind_code, source, batch_id)
);
"""


def _db(tmp: Path, *, daily_rows=None, master_codes=None,
        minute_rows=None, batch=None, errors=None, legacy_minute=0) -> Path:
    db = tmp / "market.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA)
    if daily_rows:
        conn.executemany(
            "INSERT INTO kline_agg VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            daily_rows,
        )
    if master_codes:
        conn.executemany(
            "INSERT INTO stock_master VALUES (?,?)",
            [(c, c) for c in master_codes],
        )
    if legacy_minute:
        conn.executemany(
            "INSERT INTO minute_kline VALUES (?,?,?,?,?,?,?,?,?)",
            [("A.SH", "2026-12-30 09:35:00", 1, 1, 1, 1, 1, 1, "wind")]
            * legacy_minute,
        )
    if batch:
        conn.execute(
            "INSERT INTO ingest_batch VALUES (?,?,?,?,?,?,?,?,?,?)", batch
        )
    if errors:
        conn.executemany(
            "INSERT INTO ingest_error VALUES (?,?,?,?,?,?,?,?)", errors
        )
    conn.commit()
    conn.close()
    return db


def _daily(code, day, source="wind_mcp", period="10"):
    return (code, day, period, source, 10, 10.2, 9.8, 10.1, 100, 1000, 0.5, 10.05)


def _wind_state(tmp: Path, statuses: dict[str, str]) -> Path:
    path = tmp / "wind_fetch_state.json"
    codes = {
        code: {"status": status, "rows": 1, "reason": "x"}
        for code, status in statuses.items()
    }
    path.write_text(json.dumps({
        "batch_id": "b1", "end_date": "2026-12-30", "codes": codes,
    }), encoding="utf-8")
    return path


class TestCoverage(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_missing_db_unavailable(self):
        report = build_coverage_report(self.tmp / "nope.sqlite", today="2026-12-30")
        self.assertEqual(report["status"], STATUS_UNAVAILABLE)
        self.assertEqual(report["daily"]["status"], "unavailable")
        codes = {r["code"] for r in report["reasons"]}
        self.assertIn("daily_db_missing", codes)
        # 无数据时不得出现任何编造的行情数字
        self.assertEqual(report["summary"]["daily_rows"], 0)

    def test_unconfigured_db_unavailable(self):
        report = build_coverage_report(None, today="2026-12-30")
        self.assertEqual(report["status"], STATUS_UNAVAILABLE)
        self.assertIn("daily_db_not_configured",
                      {r["code"] for r in report["reasons"]})

    def test_empty_daily_table_unavailable(self):
        db = _db(self.tmp)
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["status"], STATUS_UNAVAILABLE)
        # 表存在但无行 -> 组件原因文本明确，且不补造数据
        self.assertIn("无 period=10", report["daily"]["reason"])
        self.assertEqual(report["summary"]["daily_rows"], 0)

    def test_fresh_daily_empty_minute_is_partial_not_fabricated(self):
        db = _db(self.tmp, daily_rows=[
            _daily("600000.SH", "2026-12-29"),
            _daily("600000.SH", "2026-12-30"),
        ], master_codes=["600000.SH"])
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["daily"]["status"], "ok")
        self.assertEqual(report["daily"]["date_max"], "2026-12-30")
        self.assertEqual(report["minute"]["status"], "unavailable")
        self.assertEqual(report["minute"]["five_m_rows"], 0)
        self.assertEqual(report["status"], STATUS_PARTIAL)
        codes = {r["code"] for r in report["reasons"]}
        self.assertIn("minute_empty", codes)
        # 机器可读且可序列化
        json.dumps(report, ensure_ascii=False)
        self.assertIn("latest_daily_date", report["summary"])
        self.assertTrue(format_coverage_summary(report).startswith("status=partial"))

    def test_invalid_daily_ohlc_is_counted_and_not_repaired(self):
        valid = _daily("600000.SH", "2026-12-30")
        high_lower_than_low = (
            "600001.SH", "2026-12-30", "10", "wind_mcp",
            10.0, 9.0, 9.8, 10.1, 100, 1000, 0.5, 10.05,
        )
        null_close = (
            "600002.SH", "2026-12-30", "10", "wind_mcp",
            10.0, 10.2, 9.8, None, 100, 1000, 0.5, 10.05,
        )
        db = _db(
            self.tmp,
            daily_rows=[valid, high_lower_than_low, null_close],
            master_codes=["600000.SH", "600001.SH", "600002.SH"],
        )
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["daily"]["invalid_ohlc_count"], 2)
        self.assertEqual(report["summary"]["invalid_ohlc_rows"], 2)
        self.assertIn(
            "daily_invalid_ohlc",
            {r["code"] for r in report["reasons"]},
        )
        # 原始脏行保留在样本中，报告不声称已修正或删除。
        sample_codes = {
            row["wind_code"] for row in report["daily"]["invalid_ohlc_sample"]
        }
        self.assertIn("600001.SH", sample_codes)
        self.assertIn("600002.SH", sample_codes)

    def test_stale_workday_gap(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")])
        report = build_coverage_report(db, today="2026-12-31")
        self.assertTrue(report["daily"]["freshness"]["is_stale"])
        self.assertIn("daily_stale_workday_gap",
                      {r["code"] for r in report["reasons"]})

    def test_weekend_gap_not_stale(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-25")])
        report = build_coverage_report(db, today="2026-12-27")
        self.assertFalse(report["daily"]["freshness"]["is_stale"])

    def test_lagging_code_marked_unconfirmed(self):
        rows = [
            _daily("A.SH", "2026-12-29"),
            _daily("B.SH", "2026-12-29"),
            _daily("B.SH", "2026-12-30"),
        ]
        db = _db(self.tmp, daily_rows=rows, master_codes=["A.SH", "B.SH"])
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["daily"]["lagging_count"], 1)
        item = report["daily"]["lagging_codes"][0]
        self.assertEqual(item["code"], "A.SH")
        self.assertEqual(
            item["status_proxy"],
            "suspension_or_delist_or_fetch_failed_unconfirmed",
        )
        # 明确不能区分三类原因
        self.assertIn("不可区分", item["note"])

    def test_universe_code_without_kline(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")],
                 master_codes=["A.SH", "C.SH"])
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(
            report["daily"]["universe_codes_without_daily_count"], 1
        )
        self.assertIn("C.SH", report["daily"]["universe_codes_without_daily"])

    def test_minute_slots_and_legacy_table(self):
        db = self.tmp / "m.sqlite"
        conn = sqlite3.connect(db)
        conn.executescript(SCHEMA)
        # 3 根 5m bar（远少于 48 槽）
        for i, ts in enumerate(["2026-12-30 09:30:00",
                                "2026-12-30 09:35:00",
                                "2026-12-30 09:40:00"]):
            conn.execute(
                "INSERT INTO kline_min VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("A.SH", "5m", ts, "2026-12-30", 10, 10.2, 9.8, 10.1,
                 100, 1000, 0.1, 10.0, "wind_mcp", "2026-12-31"),
            )
        conn.commit()
        conn.close()
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["minute"]["five_m_rows"], 3)
        self.assertEqual(report["minute"]["status"], "ok")
        self.assertEqual(report["minute"]["incomplete_slot_date_count"], 1)
        self.assertIn("minute_incomplete_slots",
                      {r["code"] for r in report["reasons"]})

    def test_ingest_failed_batch(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")], batch=(
            "b1", "wind_mcp", "scope", "2026-12-31T01:00:00",
            "2026-12-31T01:10:00", "failed", 10, 8, 2, "额度耗尽",
        ))
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["ingest"]["status"], "partial")
        self.assertIn("ingest_batch_failed",
                      {r["code"] for r in report["reasons"]})

    def test_wind_state_pending_and_quota_manifest(self):
        state = _wind_state(self.tmp, {"000001.SZ": "ok",
                                        "000002.SZ": "pending",
                                        "000003.SZ": "failed"})
        manifest = self.tmp / "wind_remaining_manifest_20261231.json"
        manifest.write_text(json.dumps({
            "quota": {"remaining": 0, "total": 100000, "used": 100000,
                      "status": "exhausted"},
        }), encoding="utf-8")
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")])
        report = build_coverage_report(
            db, today="2026-12-30", wind_state_path=state,
            quota_manifest_path=manifest,
        )
        wq = report["wind_quota"]
        self.assertEqual(wq["pending"], 1)
        self.assertEqual(wq["failed"], 1)
        self.assertTrue(wq["quota_exhausted"])
        codes = {r["code"] for r in report["reasons"]}
        self.assertIn("wind_quota_exhausted", codes)
        self.assertIn("wind_fetch_incomplete", codes)

    def test_wind_state_unknown_without_file(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")])
        report = build_coverage_report(db, today="2026-12-30")
        self.assertEqual(report["wind_quota"]["status"], "unknown")
        self.assertIn("wind_state_unknown",
                      {r["code"] for r in report["reasons"]})

    def test_calendar_holiday(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")])
        report = build_coverage_report(
            db, today="2027-01-01", holidays={"2027-01-01"})
        self.assertFalse(report["calendar"]["is_trading_day"])

    def test_data_version_stat_without_hash(self):
        db = _db(self.tmp, daily_rows=[_daily("A.SH", "2026-12-30")])
        report = build_coverage_report(db, today="2026-12-30")
        self.assertTrue(report["data_version"]["size_bytes"] > 0)
        self.assertNotIn("sha256", report["data_version"])


if __name__ == "__main__":
    unittest.main()
