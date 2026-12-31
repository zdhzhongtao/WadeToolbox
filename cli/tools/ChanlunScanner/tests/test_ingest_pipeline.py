"""数据更新薄编排：统一锁、批次记录、失败隔离、中止模式。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.ingest_pipeline import (
    IngestLocked,
    run_pipeline,
)


class TestIngestPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state = self.tmp / "runtime"

    def _steps(self):
        return [
            {"name": "wind", "runnable": lambda: {"status": "ok", "rows": 1}},
            {"name": "sina", "runnable": lambda: {"status": "ok", "rows": 2}},
        ]

    def test_all_success_batch_recorded(self):
        batch = run_pipeline(self._steps(), state_dir=self.state)
        self.assertEqual(batch["status"], "success")
        self.assertEqual([s["name"] for s in batch["steps"]], ["wind", "sina"])
        batch_path = self.state / "ingest_batches" / f"{batch['batch_id']}.json"
        self.assertTrue(batch_path.exists())
        loaded = json.loads(batch_path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["status"], "success")
        index = json.loads(
            (self.state / "ingest_batches" / "index.json").read_text()
        )
        self.assertEqual(index["batches"][0]["batch_id"], batch["batch_id"])
        # 锁已释放：可再次运行
        again = run_pipeline(self._steps(), state_dir=self.state)
        self.assertEqual(again["status"], "success")

    def test_failure_isolated_continue_and_partial(self):
        steps = [
            {"name": "wind", "runnable": lambda: (_ for _ in ()).throw(
                RuntimeError("wind quota exhausted")
            )},
            {"name": "sina", "runnable": lambda: {"status": "ok"}},
        ]
        batch = run_pipeline(steps, state_dir=self.state)
        self.assertEqual(batch["status"], "partial")
        self.assertEqual(batch["steps"][0]["status"], "failed")
        self.assertIn("wind quota exhausted", batch["steps"][0]["error"])
        self.assertEqual(batch["steps"][1]["status"], "ok")

    def test_abort_on_error_marks_remaining_skipped(self):
        steps = [
            {"name": "wind", "runnable": lambda: {"status": "failed",
                                                  "error": "boom"}},
            {"name": "sina", "runnable": lambda: {"status": "ok"}},
        ]
        batch = run_pipeline(
            steps, state_dir=self.state, abort_on_error=True
        )
        self.assertEqual(batch["status"], "failed")
        self.assertEqual(batch["steps"][0]["status"], "failed")
        self.assertEqual(batch["steps"][1]["status"], "skipped")
        self.assertIn("前序步骤失败", batch["steps"][1]["reason"])

    def test_all_failed_status_failed(self):
        steps = [
            {"name": "a", "runnable": lambda: {"status": "failed", "error": "x"}},
            {"name": "b", "runnable": lambda: {"status": "error", "error": "y"}},
        ]
        batch = run_pipeline(steps, state_dir=self.state)
        self.assertEqual(batch["status"], "failed")

    def test_lock_contention(self):
        import fcntl

        lock_path = self.state / "ingest.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = lock_path.open("a+")
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with self.assertRaises(IngestLocked):
                run_pipeline(self._steps(), state_dir=self.state)
        finally:
            fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
            fd.close()

    def test_command_runner_injected(self):
        calls = []

        def fake_runner(step, timeout):
            calls.append(step["name"])
            return {"status": "ok", "returncode": 0}

        batch = run_pipeline(
            [{"name": "cmd", "command": ["true"]}],
            state_dir=self.state,
            runner=fake_runner,
        )
        self.assertEqual(calls, ["cmd"])
        self.assertEqual(batch["status"], "success")


if __name__ == "__main__":
    unittest.main()
