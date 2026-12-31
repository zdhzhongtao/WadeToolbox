"""多周期聚合边界：空输入、部分交易日缺槽位、真实 MinuteStore 幂等写回、CLI 证据。

全部使用临时库；不触碰 2.33GB 主行情库。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.minute_store import MinuteStore
from chanlunascan.data.minutes import aggregate_minutes
from chanlunascan.data.quality import check_minute_bars
from chanlunascan.nightly.job import aggregate_minutes_to_store

REPO_ROOT = Path(__file__).resolve().parents[1]


def _morning_5m(date_str="2026-12-30"):
    """只造上午 24 个 5m 槽位（09:30-11:30），下午全部缺失。"""
    bars = []
    cur = 9 * 60 + 30
    end = 11 * 60 + 30
    idx = 0
    while cur < end:
        hh, mm = divmod(cur, 60)
        close = 10.0 + idx * 0.01
        bars.append({
            "ts": f"{date_str} {hh:02d}:{mm:02d}:00",
            "date": date_str,
            "open": close - 0.005, "high": close + 0.02,
            "low": close - 0.02, "close": close,
            "volume": 100, "amount": 1000,
        })
        cur += 5
        idx += 1
    return bars


def _freq_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT freq, COUNT(*) FROM kline_min GROUP BY freq"
        ).fetchall()
        return {freq: count for freq, count in rows}
    finally:
        conn.close()


class TestAggregationEdges(unittest.TestCase):
    def test_empty_input_produces_zero_stats(self):
        bars, stats = aggregate_minutes([], "15m")
        self.assertEqual(bars, [])
        self.assertEqual(stats["input_rows"], 0)
        self.assertEqual(stats["output_bars"], 0)
        self.assertEqual(stats["skipped_rows"], 0)

    def test_partial_trading_day_reports_missing_slots_and_no_fabrication(self):
        bars = _morning_5m()
        self.assertEqual(len(bars), 24)
        quality = check_minute_bars(bars, "5m")
        # 下午 24 个槽位缺失（半日市/停牌/缺 bar 无法区分，只报缺失）
        self.assertEqual(quality["missing_slots"]["2026-12-30"], 24)
        self.assertEqual(quality["valid"], 24)
        self.assertTrue(quality["issues"])

        for target, expected in (("15m", 8), ("30m", 4), ("60m", 2)):
            agg, stats = aggregate_minutes(bars, target)
            self.assertEqual(len(agg), expected, target)
            self.assertEqual(stats["input_rows"], 24)
            # 聚合时间戳全部落在上午，不补造下午 bar
            for bar in agg:
                self.assertLessEqual(str(bar.get("ts", ""))[11:16], "11:30")

    def test_idempotent_writeback_through_real_store(self):
        tmp = Path(tempfile.mkdtemp())
        db = tmp / "minute.sqlite"
        store = MinuteStore(db)
        try:
            store.upsert_bars("600000.SH", "5m", _morning_5m(), source="test")
            first = aggregate_minutes_to_store(
                store, ["600000.SH"], ["15m", "30m", "60m"]
            )
            self.assertEqual(first["per_level"], {"15m": 8, "30m": 4, "60m": 2})
            counts_after_first = _freq_counts(db)
            self.assertEqual(counts_after_first["5m"], 24)
            self.assertEqual(counts_after_first["15m"], 8)
            self.assertEqual(counts_after_first["30m"], 4)
            self.assertEqual(counts_after_first["60m"], 2)

            # 再次聚合：upsert 返回传入行数，但表内行数不得翻倍
            second = aggregate_minutes_to_store(
                store, ["600000.SH"], ["15m", "30m", "60m"]
            )
            self.assertEqual(second["per_level"], {"15m": 8, "30m": 4, "60m": 2})
            self.assertEqual(_freq_counts(db), counts_after_first)
            # 读取值仍正确（INSERT OR REPLACE 覆盖而非重复）
            bars_15m = store.fetch_bars("600000.SH", "15m")
            self.assertEqual(len(bars_15m), 8)
            self.assertAlmostEqual(bars_15m[-1]["close"], 10.23, places=6)

            # 空代码列表：不报错、零写入
            empty = aggregate_minutes_to_store(store, [], ["15m"])
            self.assertEqual(empty["codes"], 0)
            self.assertEqual(empty["aggregated_bars"], 0)
        finally:
            store.close()


class TestAggregateCLI(unittest.TestCase):
    def _run_cli(self, db: Path, *extra: str) -> tuple[int, dict, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + str(
            REPO_ROOT / "tests"
        )
        proc = subprocess.run(
            [
                sys.executable, "-m", "chanlunascan.cli",
                "aggregate-minutes", "--db", str(db), *extra,
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        try:
            payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {}
        return proc.returncode, payload, proc.stderr

    def test_cli_aggregates_and_is_idempotent(self):
        tmp = Path(tempfile.mkdtemp())
        db = tmp / "minute.sqlite"
        store = MinuteStore(db)
        store.upsert_bars("600000.SH", "5m", _morning_5m(), source="test")
        store.close()

        code, stats, err = self._run_cli(db, "--code", "600000.SH")
        self.assertEqual(code, 0, err)
        self.assertEqual(stats["per_level"], {"15m": 8, "30m": 4, "60m": 2})
        counts_first = _freq_counts(db)

        # 第二次 CLI 运行幂等
        code2, stats2, err2 = self._run_cli(db, "--code", "600000.SH")
        self.assertEqual(code2, 0, err2)
        self.assertEqual(stats2["per_level"], {"15m": 8, "30m": 4, "60m": 2})
        self.assertEqual(_freq_counts(db), counts_first)

    def test_cli_empty_5m_degrades_with_zero_stats(self):
        tmp = Path(tempfile.mkdtemp())
        db = tmp / "empty.sqlite"
        MinuteStore(db).close()  # 仅建表
        code, stats, err = self._run_cli(db)
        self.assertEqual(code, 0, err)
        self.assertEqual(stats["codes"], 0)
        self.assertEqual(stats["aggregated_bars"], 0)
        self.assertEqual(stats["per_level"], {"15m": 0, "30m": 0, "60m": 0})


if __name__ == "__main__":
    unittest.main()
