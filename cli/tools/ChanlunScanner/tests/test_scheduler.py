import _path  # noqa: F401

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from chanlunascan.config import load_config
from chanlunascan.web.scheduler import ReportScheduler, should_run_today


class TestSchedulerShouldRun(unittest.TestCase):
    def _enabled_cfg(self) -> dict:
        cfg = load_config()
        cfg["schedule"]["enabled"] = True
        cfg["holidays"] = {"dates": [], "workdays": []}
        return cfg

    def test_disabled_schedule_returns_false(self):
        cfg = load_config()
        cfg["schedule"]["enabled"] = False
        self.assertFalse(should_run_today(cfg, "2025-01-06", None))

    def test_already_ran_today_returns_false(self):
        cfg = self._enabled_cfg()
        self.assertFalse(should_run_today(cfg, "2025-01-06", "2025-01-06"))

    def test_weekend_returns_false(self):
        cfg = self._enabled_cfg()
        # 2025-01-04 为周六
        self.assertFalse(should_run_today(cfg, "2025-01-04", None))

    def test_holiday_returns_false(self):
        cfg = self._enabled_cfg()
        cfg["holidays"]["dates"] = ["2025-01-06"]
        self.assertFalse(should_run_today(cfg, "2025-01-06", None))

    def test_weekday_returns_true(self):
        cfg = self._enabled_cfg()
        # 2025-01-06 为周一
        self.assertTrue(should_run_today(cfg, "2025-01-06", None))

    def test_adjusted_workday_weekend_returns_true(self):
        cfg = self._enabled_cfg()
        cfg["holidays"]["workdays"] = ["2025-01-04"]  # 周六补班
        self.assertTrue(should_run_today(cfg, "2025-01-04", None))


class TestReportSchedulerLifecycle(unittest.TestCase):
    def test_start_stop_no_thread_leak(self):
        tmp_dir = Path(tempfile.mkdtemp())
        state_file = tmp_dir / "state.json"
        cfg = load_config()
        cfg["schedule"]["enabled"] = True
        cfg["schedule"]["report_time"] = "16:00"
        cfg["holidays"] = {"dates": [], "workdays": []}

        calls: list[dict] = []
        fixed_clock = datetime(2025, 1, 6, 16, 30)
        scheduler = ReportScheduler(
            cfg,
            lambda config: calls.append(config),
            state_file,
            interval_seconds=0.01,
            clock=lambda: fixed_clock,
            sleep_fn=lambda _seconds: None,
        )
        scheduler.start()
        scheduler.stop(timeout=1.0)

        self.assertFalse(scheduler._thread.is_alive())
        # 成功运行后状态文件落盘当日日期
        self.assertTrue(state_file.exists())
        self.assertTrue(calls)

    def test_run_scan_exception_does_not_kill_thread(self):
        tmp_dir = Path(tempfile.mkdtemp())
        state_file = tmp_dir / "state.json"
        cfg = load_config()
        cfg["schedule"]["enabled"] = True
        cfg["holidays"] = {"dates": [], "workdays": []}

        def _failing_scan(_config):
            raise RuntimeError("boom")

        fixed_clock = datetime(2025, 1, 6, 16, 30)
        scheduler = ReportScheduler(
            cfg,
            _failing_scan,
            state_file,
            interval_seconds=0.01,
            clock=lambda: fixed_clock,
            sleep_fn=lambda _seconds: None,
        )
        scheduler.start()
        scheduler.stop(timeout=1.0)
        self.assertFalse(scheduler._thread.is_alive())


class TestSchedulerFailureState(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.state_file = self.tmp / "state.json"
        self.cfg = load_config()
        self.cfg["schedule"]["enabled"] = True
        self.cfg["schedule"]["report_time"] = "16:00"
        self.cfg["holidays"] = {"dates": [], "workdays": []}
        self.clock = datetime(2025, 1, 6, 16, 30)
        self.scheduler = ReportScheduler(
            self.cfg, lambda _c: None, self.state_file,
            clock=lambda: self.clock, sleep_fn=lambda _s: None,
        )

    def test_failure_records_error_and_consecutive_count(self):
        self.scheduler._record_failure(RuntimeError("boom"), "2025-01-06")
        state = self.scheduler.status()
        self.assertEqual(state["last_status"], "failed")
        self.assertIn("boom", state["last_error"])
        self.assertEqual(state["consecutive_failures"], 1)
        self.assertEqual(state["last_failure_date"], "2025-01-06")
        # 失败不推进成功日期
        self.assertIsNone(state.get("last_run_date"))

        self.scheduler._record_failure(ValueError("again"), "2025-01-06")
        state = self.scheduler.status()
        self.assertEqual(state["consecutive_failures"], 2)
        self.assertIn("again", state["last_error"])

    def test_success_resets_failure_state(self):
        self.scheduler._record_failure(RuntimeError("boom"), "2025-01-06")
        self.scheduler._write_last_run("2025-01-06")
        state = self.scheduler.status()
        self.assertEqual(state["last_status"], "success")
        self.assertEqual(state["last_run_date"], "2025-01-06")
        self.assertEqual(state["consecutive_failures"], 0)
        self.assertIsNone(state["last_error"])

    def test_corrupt_state_is_recovered_and_merged(self):
        self.state_file.write_text("{not json", encoding="utf-8")
        self.scheduler._record_failure(RuntimeError("x"), "2025-01-06")
        state = self.scheduler.status()
        self.assertEqual(state["consecutive_failures"], 1)
        self.assertEqual(state["last_status"], "failed")

    def test_loop_exception_persists_failure_state(self):
        def failing(_config):
            raise RuntimeError("loop-boom")

        scheduler = ReportScheduler(
            self.cfg, failing, self.state_file,
            interval_seconds=0.01,
            clock=lambda: self.clock, sleep_fn=lambda _s: None,
        )
        scheduler.start()
        scheduler.stop(timeout=1.0)
        state = scheduler.status()
        self.assertEqual(state["last_status"], "failed")
        self.assertIn("loop-boom", state["last_error"])
        self.assertGreaterEqual(state["consecutive_failures"], 1)


if __name__ == "__main__":
    unittest.main()
