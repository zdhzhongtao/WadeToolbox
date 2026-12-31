"""周/月聚合导出：合成日K、文件/派生库幂等、空数据、非法周期与 CLI 子进程。

不联网、不写真实主库；--output-db 指向临时独立 SQLite。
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

from chanlunascan.data.higher_export import (
    CSV_FIELDS,
    build_higher_export,
    export_higher,
    write_higher_db,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

DDL = """
CREATE TABLE kline_agg (
    wind_code TEXT NOT NULL, trade_date TEXT NOT NULL, period TEXT NOT NULL,
    open REAL, close REAL, high REAL, low REAL, volume REAL, amount REAL,
    turnover_rate REAL, avg_price REAL, adjustment_type TEXT, source TEXT,
    fetched_at TEXT
);
"""


def _weekdays(start: str, end: str) -> list[str]:
    cur = date.fromisoformat(start)
    last = date.fromisoformat(end)
    out = []
    while cur <= last:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _build_db(tmp: Path) -> Path:
    db = tmp / "daily.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(DDL)
    rows = []
    # 2026-01-05(周一) ~ 2026-02-27(周五)，约 8 个 ISO 周、2 个月。
    for i, d in enumerate(_weekdays("2026-01-05", "2026-02-27")):
        rows.append((
            "600000.SH", d, "10",
            10.0 + i * 0.05,          # open
            10.1 + i * 0.05,          # close
            10.3 + i * 0.05,          # high
            9.8 + i * 0.05,           # low
            1000.0 + i,               # volume
            10000.0 + i * 10,         # amount
            1.2, 10.05, "2", "sina_public", "2026-12-30T16:00:00+08:00",
        ))
    # 第二只代码只有少量数据，验证分组隔离。
    for d in ("2026-01-05", "2026-01-06"):
        rows.append((
            "000001.SZ", d, "10", 20.0, 20.2, 20.4, 19.9, 500.0,
            10000.0, 0.8, 20.1, "2", "sina_public",
            "2026-12-30T16:00:00+08:00",
        ))
    conn.executemany("INSERT INTO kline_agg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return db


class TestHigherExport(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db = _build_db(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_weekly_and_monthly_aggregation(self) -> None:
        week = build_higher_export(self.db, "11")
        self.assertEqual(week["counts"]["codes_total"], 2)
        self.assertEqual(week["counts"]["codes_with_rows"], 2)
        self.assertGreater(week["counts"]["aggregated_rows"], 0)
        first_code = "000001.SZ"
        rows = [r for r in week["rows"] if r["wind_code"] == first_code]
        # 两日同属一个 ISO 周
        self.assertEqual(len(rows), 1)
        bar = rows[0]
        self.assertAlmostEqual(bar["open"], 20.0)
        self.assertAlmostEqual(bar["close"], 20.2)
        self.assertAlmostEqual(bar["high"], 20.4)
        self.assertAlmostEqual(bar["low"], 19.9)
        self.assertAlmostEqual(bar["volume"], 1000.0)
        self.assertAlmostEqual(bar["amount"], 20000.0)
        self.assertEqual(bar["period"], "11")

        month = build_higher_export(self.db, "12")
        m_rows = [r for r in month["rows"] if r["wind_code"] == "600000.SH"]
        # 跨 1 月、2 月两个自然月
        self.assertEqual(len(m_rows), 2)
        jan, feb = m_rows
        self.assertTrue(jan["date"].startswith("2026-01"))
        self.assertTrue(feb["date"].startswith("2026-02"))
        # 月内 open=首条 open，close=末条 close，volume 求和
        self.assertAlmostEqual(jan["open"], 10.0)
        self.assertGreater(jan["volume"], 1000.0)
        self.assertLess(jan["close"], feb["close"])

    def test_filters_source_and_codes(self) -> None:
        report = build_higher_export(
            self.db, "12", codes=["600000.SH"], source="sina_public"
        )
        codes = {r["wind_code"] for r in report["rows"]}
        self.assertEqual(codes, {"600000.SH"})
        # 不存在的 source：空结果但不报错
        empty = build_higher_export(self.db, "12", source="no_such_source")
        self.assertEqual(empty["rows"], [])
        self.assertEqual(empty["counts"]["aggregated_rows"], 0)

    def test_empty_and_missing_table_are_robust(self) -> None:
        empty_db = self.tmp / "empty.sqlite"
        conn = sqlite3.connect(empty_db)
        conn.executescript(DDL)
        conn.commit()
        conn.close()
        report = build_higher_export(empty_db, "11")
        self.assertEqual(report["rows"], [])
        self.assertEqual(report["counts"]["daily_rows"], 0)

        no_table = self.tmp / "no_table.sqlite"
        conn = sqlite3.connect(no_table)
        conn.execute("CREATE TABLE other (x)")
        conn.commit()
        conn.close()
        report = build_higher_export(no_table, "12")
        self.assertEqual(report["rows"], [])
        self.assertTrue(report["warnings"])

    def test_invalid_period_raises(self) -> None:
        with self.assertRaises(ValueError):
            build_higher_export(self.db, "10")

    def test_file_and_db_idempotent(self) -> None:
        out_json = self.tmp / "weekly.json"
        out_csv = self.tmp / "weekly.csv"
        r1 = export_higher(self.db, "11", out_path=out_json, fmt="json")
        r2 = export_higher(self.db, "11", out_path=out_json, fmt="json")
        self.assertEqual(
            r1["counts"]["aggregated_rows"], r2["counts"]["aggregated_rows"]
        )
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["rows"]), r1["counts"]["aggregated_rows"])

        export_higher(self.db, "11", out_path=out_csv, fmt="csv")
        with out_csv.open(encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(reader.fieldnames, list(CSV_FIELDS))
            csv_count = sum(1 for _ in reader)
        self.assertEqual(csv_count, r1["counts"]["aggregated_rows"])

        derived = self.tmp / "higher.sqlite"
        db_write_1 = write_higher_db(r1, derived, self.db)
        db_write_2 = write_higher_db(r2, derived, self.db)
        self.assertEqual(db_write_1["period_rows"], db_write_2["period_rows"])
        conn = sqlite3.connect(derived)
        total = conn.execute(
            "SELECT COUNT(*) FROM kline_agg_higher WHERE period='11'"
        ).fetchone()[0]
        self.assertEqual(total, r1["counts"]["aggregated_rows"])
        conn.close()

    def test_output_db_rejects_source(self) -> None:
        report = build_higher_export(self.db, "12")
        with self.assertRaises(ValueError):
            write_higher_db(report, self.db, self.db)


class TestHigherCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db = _build_db(self.tmp)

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
                "aggregate-higher", "--db", str(self.db),
                "--period", "12", *extra,
            ],
            cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_cli_json_csv_db_and_invalid_period(self) -> None:
        json_out = self.tmp / "m.json"
        code, out, err = self._run("--out", str(json_out))
        self.assertEqual(code, 0, err)
        payload = json.loads(json_out.read_text(encoding="utf-8"))
        self.assertGreater(len(payload["rows"]), 0)

        csv_out = self.tmp / "m.csv"
        code, _, err = self._run("--format", "csv", "--out", str(csv_out))
        self.assertEqual(code, 0, err)
        with csv_out.open(encoding="utf-8") as handle:
            self.assertGreater(sum(1 for _ in csv.DictReader(handle)), 0)

        derived = self.tmp / "derived.sqlite"
        code, _, err = self._run("--output-db", str(derived))
        self.assertEqual(code, 0, err)
        conn = sqlite3.connect(derived)
        self.assertGreater(
            conn.execute(
                "SELECT COUNT(*) FROM kline_agg_higher WHERE period='12'"
            ).fetchone()[0],
            0,
        )
        conn.close()

        # 非法周期（common --period 仅在 handler 校验）
        code, _, err = self._run("--period", "10")
        self.assertEqual(code, 2)
        self.assertIn("仅支持", err)

        # 输出库等于源库：拒绝
        code, _, err = self._run("--output-db", str(self.db))
        self.assertEqual(code, 2)
        self.assertIn("不能与源行情库相同", err)

    def test_cli_empty_data_exits_zero(self) -> None:
        empty = self.tmp / "empty.sqlite"
        conn = sqlite3.connect(empty)
        conn.executescript(DDL)
        conn.commit()
        conn.close()
        out = self.tmp / "empty.json"
        code, _, err = self._run("--db", str(empty), "--out", str(out))
        self.assertEqual(code, 0, err)
        payload = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(payload["rows"], [])


if __name__ == "__main__":
    unittest.main()
