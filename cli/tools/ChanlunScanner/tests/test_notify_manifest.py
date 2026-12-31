"""本地通知 manifest、附件渠道状态、webhook 重试与幂等指纹。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.notify.manifest import (
    attachment_status,
    build_manifest,
    build_multipart,
    content_fingerprint,
    write_manifest,
)
from chanlunascan.notify.webhook import WebhookDelivery


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.report = self.tmp / "nightly_2026-12-31.json"
        self.report.write_text('{"candidates": 2}', encoding="utf-8")

    def test_manifest_fields_and_absolute_artifact_paths(self):
        manifest = build_manifest(
            run_date="2026-12-31",
            status="partial",
            summary={"candidates": 2, "minute": "unavailable"},
            error_summary="",
            data_version={"path": "/data/market.sqlite", "size_bytes": 123},
            freshness={"daily": {"is_stale": False}},
            data_quality={"status": "partial", "reasons": ["minute_empty"]},
            artifacts={"json": self.report},
            ledger_path=self.tmp / "ledger.json",
            idempotency_key="nightly:2026-12-31",
        )
        self.assertEqual(manifest["status"], "partial")
        self.assertEqual(manifest["summary"]["candidates"], 2)
        entry = manifest["artifacts"]["json"]
        self.assertTrue(Path(entry["path"]).is_absolute())
        self.assertTrue(entry["exists"])
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertFalse(manifest["artifacts"]["ledger"]["exists"])
        self.assertEqual(manifest["idempotency_key"], "nightly:2026-12-31")
        # 指纹稳定且忽略 generated_at/delivery
        fp1 = manifest["fingerprint"]
        manifest["generated_at"] = "2099-01-01T00:00:00+08:00"
        manifest["delivery"] = {"x": 1}
        self.assertEqual(content_fingerprint(manifest), fp1)

    def test_write_manifest_atomic(self):
        manifest = build_manifest(run_date="2026-12-31", status="success")
        path = write_manifest(self.tmp / "out", manifest)
        self.assertEqual(path.name, "notification_manifest.json")
        loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["run_date"], "2026-12-31")

    def test_attachments_skipped_without_channel(self):
        status = attachment_status({"json": {"path": "/x", "exists": True}})
        self.assertEqual(status["status"], "skipped")
        self.assertEqual(status["reason"], "no_attachment_channel_configured")

    def test_attachments_uploader_isolated_and_missing(self):
        calls = []

        def uploader(path):
            calls.append(path)
            if "bad" in str(path):
                raise RuntimeError("upload denied")
            return f"https://example.test/{Path(path).name}"

        good = self.tmp / "good.json"
        good.write_text("{}")
        bad = self.tmp / "bad.csv"
        bad.write_text("x")
        missing = self.tmp / "missing.html"
        status = attachment_status(
            {
                "good": {"path": str(good), "exists": True},
                "bad": {"path": str(bad), "exists": True},
                "missing": {"path": str(missing), "exists": False},
            },
            uploader=uploader,
        )
        self.assertEqual(status["status"], "partial")
        self.assertEqual(status["files"]["good"]["status"], "uploaded")
        self.assertEqual(status["files"]["bad"]["status"], "failed")
        self.assertEqual(status["files"]["missing"]["status"], "missing")
        self.assertEqual(len(calls), 2)

    def test_multipart_body_contains_fields_and_bytes(self):
        body, ctype = build_multipart(
            fields={"run_date": "2026-12-31"},
            files={"report": ("r.json", b'{"a":1}', "application/json")},
        )
        self.assertIn(b'name="run_date"', body)
        self.assertIn(b'filename="r.json"', body)
        self.assertIn(b'{"a":1}', body)
        self.assertIn("multipart/form-data", ctype)


class TestWebhook(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.sleeps = []

    def _delivery(self, poster, **kw):
        return WebhookDelivery(
            "https://hooks.example.test/x",
            state_dir=self.tmp,
            max_attempts=3,
            backoff=(0, 0, 0),
            sleep_fn=self.sleeps.append,
            poster=poster,
            **kw,
        )

    def test_success_first_try_persists_fingerprint(self):
        calls = []

        def poster(url, payload, timeout):
            calls.append(payload)
            return True, "HTTP 200"

        d = self._delivery(poster)
        result = d.deliver({"run_date": "2026-12-31", "status": "success"})
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(len(calls), 1)
        state = json.loads((self.tmp / "notify_state.json").read_text())
        self.assertIn(result["fingerprint"], state["sent"])
        # 同内容第二次：幂等跳过，不再请求
        again = d.deliver({"run_date": "2026-12-31", "status": "success"})
        self.assertEqual(again["status"], "skipped_duplicate")
        self.assertEqual(len(calls), 1)

    def test_failure_retries_then_records_failed_not_sent(self):
        attempts = []

        def poster(url, payload, timeout):
            attempts.append(1)
            return False, "HTTP 500"

        d = self._delivery(poster)
        result = d.deliver({"run_date": "2026-12-31", "status": "failed"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(len(attempts), 3)
        state = json.loads((self.tmp / "notify_state.json").read_text())
        self.assertEqual(state["sent"], {})
        self.assertIn(result["fingerprint"], state["failed"])
        # 失败指纹不被去重：下次运行仍会重试
        d2 = self._delivery(poster)
        result2 = d2.deliver({"run_date": "2026-12-31", "status": "failed"})
        self.assertEqual(result2["status"], "failed")
        self.assertEqual(len(attempts), 6)

    def test_exception_poster_retried(self):
        def poster(url, payload, timeout):
            raise ConnectionError("reset")

        d = self._delivery(poster)
        result = d.deliver({"a": 1})
        self.assertEqual(result["status"], "failed")
        self.assertIn("ConnectionError", result["last_error"])

    def test_no_url_skips_without_state(self):
        d = WebhookDelivery("", state_dir=self.tmp)
        result = d.deliver({"a": 1})
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "webhook_url_not_configured")
        self.assertFalse((self.tmp / "notify_state.json").exists())

    def test_fingerprint_changes_with_payload(self):
        d = self._delivery(lambda *a: (True, "ok"))
        r1 = d.deliver({"status": "success", "n": 1})
        r2 = d.deliver({"status": "success", "n": 2})
        self.assertNotEqual(r1["fingerprint"], r2["fingerprint"])


if __name__ == "__main__":
    unittest.main()
