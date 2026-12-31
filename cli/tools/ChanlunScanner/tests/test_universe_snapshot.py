"""宇宙快照：合成临时库验证分类、CSV/JSON、幂等派生库与 CLI。

不联网、不碰真实主库；所有数据库均在临时目录。
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.data.universe_snapshot import (
    PROXY_LIST_DATE_MISSING,
    PROXY_NOT_LISTED_YET,
    PROXY_NO_BAR_AFTER_LISTING,
    PROXY_QUOTED,
    PROXY_STALE,
    SNAPSHOT_FIELDS,
    build_universe_snapshot,
    write_snapshot_csv,
    write_snapshot_db,
    write_snapshot_json,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

MASTER_DDL = """
CREATE TABLE stock_master (
    wind_code TEXT PRIMARY KEY, name TEXT, exchange TEXT, sina_code TEXT,
    board TEXT, list_date TEXT, industry TEXT, is_st TEXT, trade_status TEXT,
    source TEXT, active_flag INTEGER, first_seen_at TEXT, updated_at TEXT
);
"""

DAILY_DDL = """
CREATE TABLE kline_agg (
    wind_code TEXT NOT NULL, trade_date TEXT NOT NULL, period TEXT NOT NULL,
    open REAL, close REAL, high REAL, low REAL, volume REAL, amount REAL,
    turnover_rate REAL, avg_price REAL, adjustment_type TEXT, source TEXT,
    fetched_at TEXT
);
"""


def _weekday_dates(end: str, count: int) -> list[str]:
    end_d = date.fromisoformat(end)
    out: list[str] = []
    cur = end_d
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur -= timedelta(days=1)
    return list(reversed(out))


def _build_db(tmp: Path) -> tuple[Path, list[str]]:
    db = tmp / "market.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(MASTER_DDL + DAILY_DDL)

    master = [
        ("000001.SZ", "平安银行", "SZ", "sz000001", "主板", "1991-04-03",
         "银行", "否", "正常交易中", "list_csv", 1),
        ("000002.SZ", "万科A", "SZ", "sz000002", "主板", "1991-01-29",
         "房地产", "否", "停牌", "list_csv", 1),
        ("000003.SZ", "缺失上市日", "SZ", "sz000003", "主板", None,
         "未知", None, None, "list_csv", 1),
        ("000004.SZ", "尚未上市", "SZ", "sz000004", "主板", "2027-01-01",
         "未知", "否", None, "list_csv", 1),
        ("000005.SZ", "上市无行情", "SZ", "sz000005", "主板", "2020-01-01",
         "未知", "否", None, "list_csv", 1),
        ("000006.SZ", "短历史次新", "SZ", "sz000006", "主板", "2026-11-01",
         "未知", "否", "正常交易中", "list_csv", 1),
        ("000007.SZ", "已退市/非活跃", "SZ", "sz000007", "主板", "1995-01-01",
         "未知", "是", "退市", "list_csv", 0),
    ]
    conn.executemany(
        "INSERT INTO stock_master VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(c, n, ex, sc, b, ld, ind, st, ts, src, af, None, None)
         for c, n, ex, sc, b, ld, ind, st, ts, src, af in master],
    )

    dates = _weekday_dates("2026-12-30", 30)
    rows = []

    def bar(code: str, d: str) -> tuple:
        return (code, d, "10", 10.0, 10.1, 10.2, 9.9, 1000.0, None,
                None, None, "2", "sina_public", "2026-12-30T16:00:00+08:00")

    for d in dates:
        rows.append(bar("000001.SZ", d))
    for d in dates[:20]:  # 最新 2026-12-20 附近，滞后于全市场
        rows.append(bar("000002.SZ", d))
    for d in dates[-2:]:  # 仅 2 个交易日，短历史
        rows.append(bar("000006.SZ", d))
    # 不在 stock_master 的孤儿代码，且最新 bar 滞后
    for d in dates[:3]:
        rows.append(bar("999999.SZ", d))
    conn.executemany(
        "INSERT INTO kline_agg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    conn.commit()
    conn.close()
    return db, dates


class TestUniverseSnapshot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db, self.dates = _build_db(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _report(self, **kwargs):
        return build_universe_snapshot(self.db, "2026-12-31", **kwargs)

    def test_classification_and_quality_counts(self) -> None:
        report = self._report()
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["snapshot_date"], "2026-12-31")
        q = report["quality"]
        self.assertEqual(q["market_latest_date"], "2026-12-30")
        self.assertEqual(q["market_sessions"], 30)
        self.assertEqual(q["stock_master_total"], 7)
        self.assertEqual(q["with_bar"], 3)
        self.assertEqual(q["without_bar"], 4)
        # K 线侧质量统计：孤儿代码与滞后代码（含主数据缺失者）
        self.assertEqual(q["kline_distinct_codes"], 4)
        self.assertEqual(q["kline_codes_without_master"], 1)
        self.assertEqual(q["lagging_kline_codes"], 2)
        orphan_sample = q["kline_codes_without_master_sample"]
        self.assertIn("999999.SZ", orphan_sample)
        lagging_codes = {x["wind_code"] for x in q["lagging_kline_sample"]}
        self.assertIn("000002.SZ", lagging_codes)
        self.assertIn("999999.SZ", lagging_codes)

        by_code = {r["wind_code"]: r for r in report["rows"]}

        r1 = by_code["000001.SZ"]
        self.assertEqual(r1["tradability_proxy"], PROXY_QUOTED)
        self.assertTrue(r1["has_bar"])
        self.assertEqual(r1["bar_age_days"], 1)
        self.assertEqual(r1["gap_proxy"], 0)
        self.assertEqual(r1["missing_session_count_proxy"], 0)
        self.assertFalse(r1["is_short_history"])
        self.assertEqual(r1["name"], "平安银行")
        self.assertEqual(r1["exchange"], "SZ")
        self.assertEqual(r1["source"], "list_csv")

        r2 = by_code["000002.SZ"]
        self.assertEqual(r2["tradability_proxy"], PROXY_STALE)
        self.assertEqual(r2["latest_bar_date"], self.dates[19])
        expected_gap = (
            date.fromisoformat(self.dates[-1])
            - date.fromisoformat(self.dates[19])
        ).days
        self.assertEqual(r2["gap_proxy"], expected_gap)
        self.assertEqual(r2["missing_session_count_proxy"], 10)

        r3 = by_code["000003.SZ"]
        self.assertEqual(r3["tradability_proxy"], PROXY_LIST_DATE_MISSING)
        self.assertFalse(r3["has_bar"])

        r4 = by_code["000004.SZ"]
        self.assertEqual(r4["tradability_proxy"], PROXY_NOT_LISTED_YET)

        r5 = by_code["000005.SZ"]
        self.assertEqual(r5["tradability_proxy"], PROXY_NO_BAR_AFTER_LISTING)

        r6 = by_code["000006.SZ"]
        self.assertEqual(r6["tradability_proxy"], PROXY_QUOTED)
        self.assertTrue(r6["is_short_history"])
        self.assertEqual(r6["missing_session_count_proxy"], 28)

        r7 = by_code["000007.SZ"]
        self.assertEqual(r7["active_flag"], 0)

        # 不允许把无 bar 直接判退市：原因码必须保留三类不可区分说明
        self.assertIn("不可区分", report["note"])
        stale_reasons = [x for x in report["reasons"]
                         if x["code"] == "universe_stale_quotes"]
        self.assertEqual(len(stale_reasons), 1)

    def test_active_only_filter(self) -> None:
        report = self._report(active_only=True)
        codes = {r["wind_code"] for r in report["rows"]}
        self.assertNotIn("000007.SZ", codes)
        self.assertIn("000001.SZ", codes)
        self.assertEqual(report["quality"]["stock_master_total"], 6)

    def test_default_date_uses_latest_market_day(self) -> None:
        report = build_universe_snapshot(self.db)
        self.assertEqual(report["snapshot_date"], "2026-12-30")
        r1 = next(r for r in report["rows"] if r["wind_code"] == "000001.SZ")
        self.assertEqual(r1["bar_age_days"], 0)

    def test_json_csv_outputs(self) -> None:
        report = self._report()
        json_path = write_snapshot_json(report, self.tmp / "snap.json")
        loaded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(len(loaded["rows"]), 7)

        csv_path = write_snapshot_csv(report, self.tmp / "snap.csv")
        with csv_path.open(encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames, list(SNAPSHOT_FIELDS))
            csv_rows = list(reader)
        self.assertEqual(len(csv_rows), 7)
        self.assertEqual(csv_rows[0]["snapshot_date"], "2026-12-31")
        self.assertEqual(
            csv_rows[0]["tradability_proxy"], PROXY_QUOTED
        )

    def test_output_db_idempotent_and_distinct_dates(self) -> None:
        report = self._report()
        out_db = self.tmp / "universe.sqlite"
        first = write_snapshot_db(report, out_db, self.db)
        self.assertEqual(first["upserted"], 7)
        self.assertEqual(first["snapshot_rows"], 7)

        # 同快照重跑：不产生重复行
        second = write_snapshot_db(report, out_db, self.db)
        self.assertEqual(second["snapshot_rows"], 7)

        conn = sqlite3.connect(out_db)
        count = conn.execute("SELECT COUNT(*) FROM universe_status").fetchone()[0]
        self.assertEqual(count, 7)
        # 另一快照日可共存（联合主键）
        report2 = build_universe_snapshot(self.db, "2026-12-30")
        write_snapshot_db(report2, out_db, self.db)
        count = conn.execute("SELECT COUNT(*) FROM universe_status").fetchone()[0]
        self.assertEqual(count, 14)
        conn.close()

    def test_output_db_rejects_source_db(self) -> None:
        report = self._report()
        with self.assertRaises(ValueError):
            write_snapshot_db(report, self.db, self.db)

    def test_missing_master_table_unavailable(self) -> None:
        db = self.tmp / "no_master.sqlite"
        conn = sqlite3.connect(db)
        conn.executescript(DAILY_DDL)
        conn.commit()
        conn.close()
        report = build_universe_snapshot(db, "2026-12-31")
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["rows"], [])
        self.assertEqual(
            report["quality"]["stock_master_table_exists"], False
        )

    def test_missing_db_unavailable(self) -> None:
        report = build_universe_snapshot(self.tmp / "missing.sqlite", "2026-12-31")
        self.assertEqual(report["status"], "unavailable")
        self.assertTrue(
            any(r["code"] == "universe_db_missing" for r in report["reasons"])
        )


class TestUniverseCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db, _ = _build_db(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *extra: str) -> tuple[int, str, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + str(
            REPO_ROOT / "tests"
        )
        proc = subprocess.run(
            [
                sys.executable, "-m", "chanlunascan.cli",
                "universe-snapshot", "--db", str(self.db),
                "--date", "2026-12-31", *extra,
            ],
            cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_cli_json_csv_and_output_db(self) -> None:
        json_file = self.tmp / "u.json"
        code, out, err = self._run("--out", str(json_file))
        self.assertEqual(code, 3, err)  # partial：存在滞后/无 bar 代码
        payload = json.loads(json_file.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["rows"]), 7)

        csv_file = self.tmp / "u.csv"
        code, _, err = self._run("--format", "csv", "--out", str(csv_file))
        self.assertEqual(code, 3, err)
        with csv_file.open(encoding="utf-8") as handle:
            self.assertEqual(len(list(csv.DictReader(handle))), 7)

        out_db = self.tmp / "derived.sqlite"
        code, _, err = self._run("--output-db", str(out_db))
        self.assertEqual(code, 3, err)
        conn = sqlite3.connect(out_db)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM universe_status").fetchone()[0], 7
        )
        conn.close()

    def test_cli_stdout_json(self) -> None:
        code, out, err = self._run()
        self.assertEqual(code, 3, err)
        payload = json.loads(out)
        self.assertIn("quality", payload)
        self.assertEqual(len(payload["rows"]), 7)

    def test_cli_refuses_output_db_equal_source(self) -> None:
        code, _, err = self._run("--output-db", str(self.db))
        self.assertEqual(code, 2)
        self.assertIn("不能与源行情库相同", err)


if __name__ == "__main__":
    unittest.main()
