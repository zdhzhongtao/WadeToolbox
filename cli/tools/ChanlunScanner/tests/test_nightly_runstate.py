"""夜间运行台账：锁、心跳、僵尸接管、失败摘要、幂等重跑、产物清单。"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import time
import unittest
from pathlib import Path

from chanlunascan.nightly.runstate import (
    INDEX_NAME,
    LOCK_NAME,
    NightlyRunStore,
    RunLocked,
    STATUS_FAILED,
    STATUS_INTERRUPTED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    file_entry,
    write_artifacts_manifest,
)


class FakeClock:
    def __init__(self, start: dt.datetime):
        self.t = start

    def __call__(self) -> dt.datetime:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += dt.timedelta(seconds=seconds)


class TestRunStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state_dir = self.tmp / "state"
        self.clock = FakeClock(dt.datetime(2026, 12, 31, 17, 30, 0))
        self.store = NightlyRunStore(
            self.state_dir, stale_seconds=3600, clock=self.clock
        )

    def test_acquire_heartbeat_finish_success(self):
        rec = self.store.acquire("2026-12-31", trigger="cron")
        self.assertEqual(rec["status"], STATUS_RUNNING)
        self.assertEqual(rec["idempotency_key"], "nightly:2026-12-31")
        self.clock.advance(30)
        self.store.heartbeat("daily_scan")
        lock = json.loads((self.state_dir / LOCK_NAME).read_text())
        self.assertEqual(lock["last_stage"], "daily_scan")

        finished = self.store.finish(
            STATUS_SUCCESS,
            counts={"candidates": 3},
            files={"report": "/tmp/report.json"},
            elapsed_seconds=42.0,
            data_quality={"status": "partial", "summary": {"minute": "unavailable"}},
        )
        self.assertEqual(finished["status"], STATUS_SUCCESS)
        self.assertEqual(finished["counts"]["candidates"], 3)
        # 锁文件内容停留在终态、索引与 latest 落盘
        self.assertTrue((self.state_dir / "runs" / f"{rec['run_id']}.json").exists())
        latest = json.loads((self.state_dir / "latest.json").read_text())
        self.assertEqual(latest["run_id"], rec["run_id"])
        index = json.loads((self.state_dir / INDEX_NAME).read_text())
        self.assertEqual(len(index["runs"]), 1)
        # 终态后锁已释放：可立即再次获取
        again = NightlyRunStore(self.state_dir, clock=self.clock)
        rec2 = again.acquire("2027-01-01")
        self.assertEqual(rec2["status"], STATUS_RUNNING)
        again.release()

    def test_live_lock_blocks_second_acquire(self):
        self.store.acquire("2026-12-31")
        other = NightlyRunStore(self.state_dir, clock=self.clock)
        with self.assertRaises(RunLocked) as ctx:
            other.acquire("2026-12-31")
        self.assertEqual(ctx.exception.holder["run_date"], "2026-12-31")
        # 持锁方仍可心跳
        self.store.heartbeat()

    def test_stale_running_is_taken_over_and_marked_recoverable(self):
        old = self.store.acquire("2026-12-30")
        self.store.heartbeat()
        # 模拟崩溃：flock 随进程退出释放，但不写终态、心跳停在旧时间
        self.store.release()
        self.clock.advance(2 * 3600 + 1)
        # 新进程接管
        new_store = NightlyRunStore(
            self.state_dir, stale_seconds=3600, clock=self.clock
        )
        new_rec = new_store.acquire("2026-12-30", trigger="manual_rerun")
        self.assertEqual(new_rec["takeover_of"], old["run_id"])
        old_full = json.loads(
            (self.state_dir / "runs" / f"{old['run_id']}.json").read_text()
        )
        self.assertEqual(old_full["status"], STATUS_INTERRUPTED)
        self.assertTrue(old_full["recoverable"])
        self.assertEqual(old_full["taken_over_by"], new_rec["run_id"])
        # 索引中旧记录也是 interrupted
        index = json.loads((self.state_dir / INDEX_NAME).read_text())
        statuses = {r["run_id"]: r["status"] for r in index["runs"]}
        self.assertEqual(statuses[old["run_id"]], STATUS_INTERRUPTED)
        new_store.finish(STATUS_SUCCESS)

    def test_fresh_orphan_lock_also_marked_interrupted(self):
        old = self.store.acquire("2026-12-31")
        # 未超时但 flock 已释放（进程被杀），新获取仍需收尾旧记录
        self.store.release()
        new_store = NightlyRunStore(self.state_dir, clock=self.clock)
        new_rec = new_store.acquire("2026-12-31")
        self.assertEqual(new_rec["takeover_of"], old["run_id"])
        old_full = json.loads(
            (self.state_dir / "runs" / f"{old['run_id']}.json").read_text()
        )
        self.assertEqual(old_full["status"], STATUS_INTERRUPTED)
        new_store.finish(STATUS_FAILED, error_summary="boom")

    def test_failed_run_persists_error_summary(self):
        rec = self.store.acquire("2026-12-31")
        self.store.fail("RuntimeError: 扫描失败\nstack...")
        latest = json.loads((self.state_dir / "latest.json").read_text())
        self.assertEqual(latest["status"], STATUS_FAILED)
        self.assertIn("扫描失败", latest["error_summary"])
        full = json.loads(
            (self.state_dir / "runs" / f"{rec['run_id']}.json").read_text()
        )
        self.assertEqual(full["status"], STATUS_FAILED)
        self.assertIsNotNone(full["finished_at"])

    def test_idempotent_rerun_records_history(self):
        first = self.store.acquire("2026-12-31")
        self.store.finish(STATUS_SUCCESS, counts={"n": 1})
        # 同日重跑：不覆盖历史，记录 rerun_of
        second = self.store.acquire("2026-12-31", trigger="manual_rerun")
        self.assertEqual(second["rerun_of"], first["run_id"])
        self.assertEqual(second["idempotency_key"], first["idempotency_key"])
        self.store.finish(STATUS_SUCCESS, counts={"n": 2})
        history = self.store.history("2026-12-31")
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["run_id"], second["run_id"])
        self.assertEqual(history[1]["run_id"], first["run_id"])
        # 幂等键相同，可据此去重/审计
        self.assertEqual(
            {r["idempotency_key"] for r in history}, {"nightly:2026-12-31"}
        )

    def test_recoverable_runs_detection(self):
        rec = self.store.acquire("2026-12-30")
        self.clock.advance(3 * 3600)
        stale = NightlyRunStore(
            self.state_dir, stale_seconds=3600, clock=self.clock
        )
        items = stale.recoverable_runs()
        self.assertEqual([i["run_id"] for i in items], [rec["run_id"]])

    def test_artifacts_manifest_absolute_paths_and_missing(self):
        out_dir = self.tmp / "reports" / "2026-12-31"
        out_dir.mkdir(parents=True)
        report = out_dir / "nightly_2026-12-31.json"
        report.write_text("{}", encoding="utf-8")
        entries = {
            "json": file_entry(report),
            "missing": file_entry(out_dir / "nope.csv"),
        }
        self.assertTrue(Path(entries["json"]["path"]).is_absolute())
        self.assertTrue(entries["json"]["exists"])
        self.assertEqual(len(entries["json"]["sha256"]), 64)
        self.assertFalse(entries["missing"]["exists"])
        manifest = {
            "run_date": "2026-12-31",
            "status": "success",
            "artifacts": entries,
        }
        path = write_artifacts_manifest(out_dir, manifest)
        self.assertEqual(path.name, "artifacts_manifest.json")
        loaded = json.loads(path.read_text())
        self.assertEqual(loaded["artifacts"]["json"]["sha256"],
                         entries["json"]["sha256"])


if __name__ == "__main__":
    unittest.main()
