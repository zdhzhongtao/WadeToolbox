"""夜间任务编排集成测试：产物、台账幂等、重复运行不重复推送、分钟降级、错误隔离。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from chanlunascan.config import load_config
from chanlunascan.data.minutes import aggregate_minutes
from chanlunascan.nightly import job as job_module
from chanlunascan.nightly.job import run_nightly


def _full_day_5m(date_str="2026-12-30"):
    bars = []
    sessions = [("09:30", "11:30"), ("13:00", "15:00")]
    idx = 0
    for start, end in sessions:
        sh, sm = map(int, start.split(":"))
        eh, em = map(int, end.split(":"))
        cur = sh * 60 + sm
        stop = eh * 60 + em
        while cur < stop:
            hh, mm = divmod(cur, 60)
            close = 10.0 + idx * 0.01
            bars.append({
                "ts": f"{date_str} {hh:02d}:{mm:02d}:00",
                "dt": f"{date_str} {hh:02d}:{mm:02d}:00",
                "date": date_str,
                "open": close - 0.005, "high": close + 0.02,
                "low": close - 0.02, "close": close,
                "volume": 100, "amount": 1000,
            })
            cur += 5
            idx += 1
    return bars


class FakeMinuteStore:
    def __init__(self, raw):
        self.raw = raw
        self.upserted = []

    def count(self, freq=None):
        return len(self.raw) if freq == "5m" else 0

    def fetch_bars(self, code, freq, begin=None, end=None):
        if freq == "5m":
            return list(self.raw)
        bars, _ = aggregate_minutes(self.raw, freq)
        return bars

    def upsert_bars(self, code, freq, bars, source, fetched_at=None):
        self.upserted.append((freq, len(bars)))
        return len(bars)

    def close(self):
        pass


def _fake_analyzer(records, params):
    return SimpleNamespace(
        trend_state="unknown",
        bars=[SimpleNamespace(low=9.8, high=10.3, close=10.1)],
        signals=[SimpleNamespace(
            kind="buy1", direction="buy", dt=records[-1]["date"],
            price=10.0, strength=0.7, note="fake", bar_index=0,
        )],
    )


def _fake_run_scan(report_errors=None, buy_count=1):
    def _fn(config, provider=None, analyzer=None, report_mode="scan",
            news_provider=None, tracking_enabled=True):
        buy1 = [{
            "code": "600000.SH", "name": "测试", "signal_kind": "buy1",
            "direction": "buy", "verdict": "buy", "verdict_reason": "x",
            "strength": 0.8, "score": 0.8, "summary": "日K买点",
            "signal_dt": "2026-12-30", "signal_price": 10.0,
        }] if buy_count else []
        return {
            "report": {
                "window": {"period": "10", "begin_date": "2026-01-01",
                           "end_date": "2026-12-31",
                           "available_data_end_date": "2026-12-30"},
                "buy_candidates": {"buy1": buy1, "buy2": []},
                "sell_candidates": {"sell1": [], "sell2": []},
                "watchlist": [],
                "errors": report_errors or [],
            },
            "written": {"json": "report.json", "markdown": "report.md",
                         "html": "report.html"},
            "pool": ["600000.SH"],
        }
    return _fn


class TestNightly(unittest.TestCase):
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
        self.raw = _full_day_5m()
        self.store = FakeMinuteStore(self.raw)
        self.webhook_calls = []

        def fake_post(url, payload, timeout=8.0):
            self.webhook_calls.append(payload)
            return True

        self.post_patcher = mock.patch.object(
            job_module, "_post_webhook", side_effect=fake_post
        )
        self.post_patcher.start()
        self.scan_patcher = mock.patch(
            "chanlunascan.cli.run_scan", side_effect=_fake_run_scan()
        )
        self.scan_patcher.start()

    def tearDown(self):
        self.post_patcher.stop()
        self.scan_patcher.stop()

    def _run(self, **kwargs):
        return run_nightly(
            self.cfg, minute_store=self.store,
            analyzer=_fake_analyzer, run_date="2026-12-30", **kwargs
        )

    def test_full_run_artifacts_and_ledger(self):
        summary = self._run()
        self.assertEqual(summary["counts"]["daily_buy"], 1)
        self.assertGreaterEqual(summary["counts"]["minute_active"], 4)
        out_dir = Path(summary["files"]["json"]).parent
        for key in ("json", "html", "csv"):
            self.assertTrue(Path(summary["files"][key]).exists(), key)
        # CSV 同时包含日K与分钟行
        csv_text = Path(summary["files"]["csv"]).read_text(encoding="utf-8-sig")
        self.assertIn("600000.SH", csv_text)
        self.assertIn("60m", csv_text)
        # 分钟聚合回写
        freqs = {f for f, _ in self.store.upserted}
        self.assertEqual(freqs, {"15m", "30m", "60m"})
        # 台账写入分钟信号
        ledger = json.loads(Path(self.cfg["tracking"]["ledger_file"]).read_text())["records"]
        self.assertTrue(any(r["level"] == "5m" for r in ledger))
        # 首次运行推送一次
        self.assertEqual(len(self.webhook_calls), 1)
        self.assertEqual(self.webhook_calls[0]["new_signal_count"],
                         summary["counts"]["daily_buy"]
                         + summary["counts"]["minute_active"])

    def test_second_run_idempotent_no_repush(self):
        first = self._run()
        self.assertEqual(len(self.webhook_calls), 1)
        ledger_before = json.loads(
            Path(self.cfg["tracking"]["ledger_file"]).read_text()
        )["records"]
        second = self._run()
        self.assertEqual(len(self.webhook_calls), 1)  # 无新指纹不重复推送
        ledger_after = json.loads(
            Path(self.cfg["tracking"]["ledger_file"]).read_text()
        )["records"]
        self.assertEqual(len(ledger_before), len(ledger_after))
        # 产物仍被覆盖写
        self.assertTrue(Path(second["files"]["json"]).exists())
        self.assertGreaterEqual(first["elapsed_seconds"], 0)

    def test_dry_run_no_ledger_no_push(self):
        summary = self._run(dry_run=True)
        self.assertEqual(len(self.webhook_calls), 0)
        self.assertFalse(Path(self.cfg["tracking"]["ledger_file"]).exists())
        self.assertTrue(Path(summary["files"]["csv"]).exists())

    def test_minute_unavailable_graceful(self):
        summary = run_nightly(
            self.cfg, minute_store=None, analyzer=_fake_analyzer,
            run_date="2026-12-30",
        )
        self.assertEqual(summary["minute_scan"]["status"], "unavailable")
        self.assertEqual(summary["counts"]["daily_buy"], 1)
        # 日K产物仍在
        self.assertTrue(Path(summary["files"]["html"]).exists())

    def test_bad_data_isolated(self):
        self.scan_patcher.stop()
        self.scan_patcher = mock.patch(
            "chanlunascan.cli.run_scan",
            side_effect=_fake_run_scan(report_errors=[
                {"code": "BAD.SH", "error": "模拟脏数据"},
            ]),
        )
        self.scan_patcher.start()
        summary = self._run()
        self.assertGreaterEqual(summary["counts"]["errors"], 1)
        self.assertTrue(Path(summary["files"]["json"]).exists())


if __name__ == "__main__":
    unittest.main()
