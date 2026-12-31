"""夜间任务可靠性：锁互斥、失败摘要、重试、幂等重跑、产物/通知清单、质量嵌入。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from chanlunascan.config import load_config
from chanlunascan.nightly import job as job_module
from chanlunascan.nightly.job import run_nightly
from chanlunascan.nightly.runstate import NightlyRunStore

from test_nightly import (
    FakeMinuteStore,
    _fake_analyzer,
    _fake_run_scan,
    _full_day_5m,
)


def _empty_quality_db(path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE kline_agg ("
        "code TEXT, period TEXT, trade_date TEXT, open REAL, high REAL, "
        "low REAL, close REAL, volume REAL, amount REAL, source TEXT, "
        "adj_type INTEGER, updated_at TEXT)"
    )
    conn.execute("CREATE TABLE stock_master (code TEXT, name TEXT)")
    conn.commit()
    conn.close()


class TestNightlyReliability(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = load_config(None)
        self.cfg["report"]["out_dir"] = str(self.tmp / "reports")
        self.cfg["tracking"]["ledger_file"] = str(self.tmp / "ledger.json")
        self.cfg["pool"] = {"codes": ["600000.SH"], "external_list_file": None}
        self.cfg["notify"]["webhook_url"] = "http://127.0.0.1:9/hook"
        self.cfg["nightly"]["run_state_file"] = str(self.tmp / "state.json")
        self.cfg["nightly"]["minute_db"] = str(self.tmp / "no.sqlite")
        self.cfg["nightly"]["fetch_command"] = ""
        self.cfg["nightly"]["webhook_backoff"] = [0, 0, 0]
        self.cfg["nightly"]["webhook_max_attempts"] = 3
        self.store = FakeMinuteStore(_full_day_5m())
        self.post_calls = []
        self._post_patcher = mock.patch.object(
            job_module,
            "_post_webhook",
            side_effect=lambda url, payload, timeout=8.0: (
                self.post_calls.append(payload) or True
            ),
        )
        self._post_patcher.start()
        self._scan_patcher = mock.patch(
            "chanlunascan.cli.run_scan", side_effect=_fake_run_scan()
        )
        self._scan_patcher.start()

    def tearDown(self):
        self._post_patcher.stop()
        self._scan_patcher.stop()

    def _run(self, **kwargs):
        return run_nightly(
            self.cfg, minute_store=self.store,
            analyzer=_fake_analyzer, run_date="2026-12-30", **kwargs,
        )

    def test_concurrent_lock_rejected(self):
        holder = NightlyRunStore(self.tmp)
        holder.acquire("2026-12-30")
        try:
            summary = self._run()
            self.assertEqual(summary["status"], "skipped")
            self.assertIn("run_id", summary["holder"])
            # 未产生新的运行产物目录内容（仅锁等待返回）
        finally:
            holder.release()

    def test_scan_exception_persists_failed_run_and_error_artifact(self):
        self._scan_patcher.stop()
        self._scan_patcher = mock.patch(
            "chanlunascan.cli.run_scan",
            side_effect=RuntimeError("模拟扫描崩溃"),
        )
        self._scan_patcher.start()
        summary = self._run()
        self.assertEqual(summary["status"], "failed")
        self.assertIn("模拟扫描崩溃", summary["error_summary"])
        # 错误产物落盘
        error_path = Path(summary["files"]["error_json"])
        self.assertTrue(error_path.exists())
        self.assertIn("模拟扫描崩溃", error_path.read_text(encoding="utf-8"))
        # 运行台账记录 failed + 错误摘要
        index = json.loads((self.tmp / "index.json").read_text())
        latest = index["runs"][0]
        self.assertEqual(latest["status"], "failed")
        self.assertIn("模拟扫描崩溃", latest["error_summary"])

    def test_webhook_retry_then_success_and_fingerprint_persisted(self):
        outcomes = [False, False, True]
        calls = []

        def flaky_post(url, payload, timeout=8.0):
            calls.append(payload)
            return outcomes.pop(0)

        self._post_patcher.stop()
        self._post_patcher = mock.patch.object(
            job_module, "_post_webhook", side_effect=flaky_post
        )
        self._post_patcher.start()

        summary = self._run()
        self.assertEqual(len(calls), 3)
        self.assertEqual(summary["notify"]["webhook"], "sent")
        self.assertEqual(summary["notify"]["attempts"], 3)
        # 信号级幂等状态仍写入
        state = json.loads(Path(self.cfg["nightly"]["run_state_file"]).read_text())
        self.assertIn("2026-12-30", state["pushed"])
        # webhook 投递指纹持久化（失败两次不计 sent）
        notify_state = json.loads((self.tmp / "notify_state.json").read_text())
        self.assertEqual(len(notify_state["sent"]), 1)
        self.assertEqual(notify_state["failed"], {})

    def test_webhook_all_failed_not_marked_sent(self):
        self._post_patcher.stop()
        self._post_patcher = mock.patch.object(
            job_module, "_post_webhook", return_value=False
        )
        self._post_patcher.start()
        summary = self._run()
        self.assertEqual(summary["notify"]["webhook"], "failed")
        self.assertEqual(summary["notify"]["attempts"], 3)
        notify_state = json.loads((self.tmp / "notify_state.json").read_text())
        self.assertEqual(notify_state["sent"], {})
        self.assertEqual(len(notify_state["failed"]), 1)
        # 信号指纹不推进，次日重跑仍会尝试推送
        state_path = Path(self.cfg["nightly"]["run_state_file"])
        state = (
            json.loads(state_path.read_text(encoding="utf-8"))
            if state_path.exists() else {"pushed": {}}
        )
        self.assertEqual(state.get("pushed", {}).get("2026-12-30", []), [])

    def test_rerun_records_history_and_manifests(self):
        first = self._run()
        second = self._run()
        self.assertIsNone(first["rerun_of"])
        self.assertEqual(second["rerun_of"], first["run_id"])
        index = json.loads((self.tmp / "index.json").read_text())
        self.assertEqual(len(index["runs"]), 2)
        # 产物清单
        am = Path(first["files"]["artifacts_manifest"])
        self.assertTrue(am.exists())
        am_data = json.loads(am.read_text(encoding="utf-8"))
        for key in ("report_json", "report_csv", "data_quality"):
            entry = am_data["artifacts"][key]
            self.assertTrue(Path(entry["path"]).is_absolute())
            self.assertTrue(entry["exists"])
            self.assertEqual(len(entry["sha256"]), 64)
        # 通知 manifest：附件显式 skipped，webhook 状态可读
        nm = Path(first["files"]["notification_manifest"])
        self.assertTrue(nm.exists())
        nm_data = json.loads(nm.read_text(encoding="utf-8"))
        self.assertIn("fingerprint", nm_data)
        self.assertEqual(
            nm_data["delivery"]["attachments"]["status"], "skipped"
        )
        self.assertEqual(
            nm_data["delivery"]["attachments"]["reason"],
            "no_attachment_channel_configured",
        )
        self.assertIn("data_quality", nm_data)
        self.assertIn("summary", nm_data)

    def test_coverage_report_embedded_and_written(self):
        db = self.tmp / "empty_archive.sqlite"
        _empty_quality_db(db)
        self.cfg["data"]["sqlite_path"] = str(db)
        summary = self._run()
        quality_path = Path(summary["files"]["data_quality"])
        self.assertTrue(quality_path.exists())
        report = json.loads(quality_path.read_text(encoding="utf-8"))
        # 空日K -> 显式 unavailable，不补造
        self.assertEqual(report["daily"]["status"], "unavailable")
        self.assertEqual(summary["data_quality"]["status"], "unavailable")
        # 运行状态降级为 partial（扫描本身成功）
        self.assertEqual(summary["status"], "partial")
        # 运行台账记录质量状态
        index = json.loads((self.tmp / "index.json").read_text())
        self.assertEqual(index["runs"][0]["data_quality"]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
