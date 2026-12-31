"""SQLite 在线备份：临时库验证可恢复性、manifest、哈希、失败与显式 prune。

不备份真实 2.33GB 主库；所有源/目标均在临时目录。
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.ops.backup import (
    BackupError,
    backup_many,
    backup_sqlite,
    prune_backups,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_source(tmp: Path, name: str = "market.sqlite", rows: int = 100) -> Path:
    db = tmp / name
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE kline_agg (wind_code TEXT, trade_date TEXT, close REAL)")
    conn.executemany(
        "INSERT INTO kline_agg VALUES (?,?,?)",
        [(f"{i:06d}.SZ", "2026-12-30", 10.0 + i * 0.01) for i in range(rows)],
    )
    conn.execute("CREATE TABLE stock_master (wind_code TEXT PRIMARY KEY, name TEXT)")
    conn.executemany(
        "INSERT INTO stock_master VALUES (?,?)",
        [(f"{i:06d}.SZ", f"名称{i}") for i in range(rows)],
    )
    conn.commit()
    conn.close()
    return db


class TestBackup(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src = _make_source(self.tmp)
        self.dst_dir = self.tmp / "backups"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_backup_is_openable_and_counts_match(self) -> None:
        manifest = backup_sqlite(self.src, self.dst_dir, label="daily")
        target = Path(manifest["target_path"])
        self.assertTrue(target.exists())
        self.assertEqual(manifest["status"], "success")
        self.assertEqual(manifest["source_size_bytes"], self.src.stat().st_size)
        self.assertEqual(manifest["target_size_bytes"], target.stat().st_size)

        # SHA256 与目标文件一致
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        self.assertEqual(manifest["sha256"], digest)
        self.assertIn("kline_agg", manifest["tables"])
        self.assertEqual(manifest["row_counts"]["kline_agg"], 100)
        self.assertEqual(manifest["row_counts"]["stock_master"], 100)
        self.assertIn("started_at", manifest)
        self.assertIn("finished_at", manifest)

        # 备份可打开、quick_check 通过且行数一致
        conn = sqlite3.connect(target)
        self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM kline_agg").fetchone()[0], 100
        )
        dump = "\n".join(conn.iterdump())
        conn.close()

        # SQL dump 可恢复到新库并保留行数。
        restored = self.tmp / "restored-market.sqlite"
        restore_conn = sqlite3.connect(restored)
        try:
            restore_conn.executescript(dump)
            self.assertEqual(
                restore_conn.execute("SELECT COUNT(*) FROM kline_agg").fetchone()[0],
                100,
            )
        finally:
            restore_conn.close()

        # sidecar manifest 存在且内容一致
        sidecar = target.with_name(target.name + ".manifest.json")
        self.assertTrue(sidecar.exists())
        self.assertEqual(json.loads(sidecar.read_text(encoding="utf-8")), manifest)

    def test_backup_many_writes_index(self) -> None:
        paper = _make_source(self.tmp, "paper.sqlite", rows=10)
        result = backup_many(
            [(self.src, None), (paper, "paper")], self.dst_dir
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["backups"]), 2)
        index = json.loads(
            (self.dst_dir / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(index["backup_count"], 2)
        self.assertTrue(all(b["sha256"] for b in index["backups"]))

    def test_failure_writes_no_success_manifest(self) -> None:
        missing = self.tmp / "does-not-exist.sqlite"
        with self.assertRaises(BackupError):
            backup_sqlite(missing, self.dst_dir)
        # 没有任何成功备份文件或聚合 manifest
        self.assertFalse((self.dst_dir / "manifest.json").exists())
        self.assertEqual(list(self.dst_dir.glob("*.manifest.json")), [])

    def test_prune_requires_explicit_call(self) -> None:
        # 造 3 个同前缀旧备份（含 sidecar）
        self.dst_dir.mkdir(parents=True, exist_ok=True)
        for i, day in enumerate(("01", "02", "03")):
            f = self.dst_dir / f"market_202601{day}T120000.sqlite"
            f.write_bytes(b"fake")
            f.with_name(f.name + ".manifest.json").write_text("{}")
        # 不调用 prune：keep 仅为策略，文件全部保留
        backup_many([(self.src, None)], self.dst_dir, keep=2, prune=False)
        files = list(self.dst_dir.glob("market_*.sqlite"))
        self.assertEqual(len(files), 4)

        # 显式 prune：保留最新 2 个（1 个真实备份 + 最新伪造）
        removed = prune_backups(self.dst_dir, "market", keep=2)
        self.assertEqual(len(removed), 2)
        remaining = sorted(p.name for p in self.dst_dir.glob("market_*.sqlite"))
        self.assertEqual(len(remaining), 2)
        # 被删备份的 sidecar 一并清理
        sidecars = list(self.dst_dir.glob("*.manifest.json"))
        self.assertEqual(len(sidecars), 2)

    def test_prune_rejects_zero_keep(self) -> None:
        with self.assertRaises(BackupError):
            prune_backups(self.dst_dir, "market", 0)


class TestBackupCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src = _make_source(self.tmp)
        self.dst = self.tmp / "backups"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *extra: str) -> tuple[int, dict, str]:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + str(
            REPO_ROOT / "tests"
        )
        proc = subprocess.run(
            [
                sys.executable, "-m", "chanlunascan.cli", "backup",
                "--source", str(self.src), "--target-dir", str(self.dst),
                *extra,
            ],
            cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
        )
        try:
            payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError:
            payload = {}
        return proc.returncode, payload, proc.stderr

    def test_cli_success_and_prune_guard(self) -> None:
        code, payload, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(payload["backups"]), 1)
        self.assertTrue((self.dst / "manifest.json").exists())

        # --prune 缺少 --keep 时参数错误（exit 2），不删除任何文件
        code, _, err = self._run("--prune")
        self.assertEqual(code, 2)
        self.assertIn("--keep", err)

    def test_cli_missing_source_fails_without_manifest(self) -> None:
        code, _, err = self._run("--source", str(self.tmp / "nope.sqlite"))
        self.assertEqual(code, 1)
        self.assertIn("备份失败", err)


if __name__ == "__main__":
    unittest.main()
