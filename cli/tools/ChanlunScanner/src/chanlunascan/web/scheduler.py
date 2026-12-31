"""进程内后台定时扫描调度器（仅标准库线程与日历判断）。

职责边界：

- 调度器只在进程内启动 daemon 线程；**不注册系统 cron / Windows 计划任务**。
- 到点触发本地扫描落盘；不自动推送，不接入下单通道，不产生真实委托。
- 状态文件记录最近一次成功运行日期；损坏或缺失时回退空状态，不使线程退出。

测试可注入短 ``interval_seconds``、假时钟 ``clock`` 与假睡眠 ``sleep_fn``，避免真实长睡眠。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from chanlunascan.data.calendar import is_trading_day


def should_run_today(
    config: dict[str, Any],
    today_str: str,
    last_run_date: str | None,
) -> bool:
    """判断今日是否应触发扫描（纯函数，不含时刻比较）。

    :param config: 运行期配置。
    :param today_str: 当日 ``YYYY-MM-DD``。
    :param last_run_date: 状态文件记录的最近成功运行日期；可为 ``None``。
    :return: 启用调度、当日尚未运行、且为交易日时返回 ``True``。
    """
    schedule = config.get("schedule") or {}
    if not bool(schedule.get("enabled", False)):
        return False
    if last_run_date is not None and str(last_run_date) == today_str:
        return False
    holidays = config.get("holidays") or {}
    holiday_dates = holidays.get("dates") or []
    workdays = holidays.get("workdays") or []
    if not is_trading_day(today_str, holiday_dates, True, workdays):
        return False
    return True


def _parse_report_time(report_time: str) -> tuple[int, int]:
    try:
        hour_str, minute_str = str(report_time).split(":")
        return int(hour_str), int(minute_str)
    except (ValueError, AttributeError):
        return 16, 0


class ReportScheduler:
    """后台线程调度器：按交易日与 ``schedule.report_time`` 触发扫描。"""

    def __init__(
        self,
        config: dict[str, Any],
        run_scan: Callable[[dict[str, Any]], Any],
        state_file: str | Path,
        interval_seconds: float = 60.0,
        clock: Optional[Callable[[], dt.datetime]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._config = config
        self._run_scan = run_scan
        self._state_file = Path(state_file).expanduser()
        self._interval = float(interval_seconds)
        self._clock = clock or dt.datetime.now
        self._sleep = sleep_fn or time.sleep
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # 状态文件读写（容错）
    # ------------------------------------------------------------------ #

    def _read_state(self) -> dict[str, Any]:
        """读取完整调度状态；损坏/缺失时回退空 dict（不使线程退出）。"""
        if not self._state_file.exists():
            return {}
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _read_last_run(self) -> str | None:
        value = self._read_state().get("last_run_date")
        return str(value) if value else None

    def _write_state(self, **updates: Any) -> dict[str, Any]:
        """合并写入状态文件（原子替换），保留既有字段。"""
        state = self._read_state()
        state.update(updates)
        state["updated_at"] = self._clock().astimezone().isoformat(
            timespec="seconds"
        )
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_file.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, self._state_file)
        return state

    def _write_last_run(self, today_str: str) -> None:
        self._write_state(
            last_run_date=today_str,
            last_status="success",
            last_success_at=self._clock().astimezone().isoformat(
                timespec="seconds"
            ),
            consecutive_failures=0,
            last_error=None,
        )

    def _record_failure(self, exc: Exception, today_str: str) -> None:
        """失败只记录摘要与连续计数；不更新 last_run_date（允许后续重试）。"""
        state = self._read_state()
        failures = int(state.get("consecutive_failures", 0) or 0) + 1
        self._write_state(
            last_status="failed",
            last_failure_date=today_str,
            last_failure_at=self._clock().astimezone().isoformat(
                timespec="seconds"
            ),
            consecutive_failures=failures,
            last_error=f"{type(exc).__name__}: {exc}"[:500],
        )

    def status(self) -> dict[str, Any]:
        """供 Web/CLI 读取的最近运行状态（含失败摘要）。"""
        return self._read_state()

    # ------------------------------------------------------------------ #
    # 线程生命周期
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        """启动 daemon 后台线程；重复调用不重复起线程。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="chanlunascan-report-scheduler",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: Optional[float] = None) -> None:
        """设置停止事件并 join 后台线程。"""
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)

    def _time_reached(self, now: dt.datetime) -> bool:
        schedule = self._config.get("schedule") or {}
        hour, minute = _parse_report_time(schedule.get("report_time", "16:00"))
        return (now.hour, now.minute) >= (hour, minute)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                now = self._clock()
                today_str = now.date().isoformat()
                last_run = self._read_last_run()
                if self._time_reached(now) and should_run_today(
                    self._config, today_str, last_run
                ):
                    self._run_scan(self._config)
                    self._write_last_run(today_str)
            except Exception as exc:  # 异常落盘摘要但不使线程退出
                try:
                    self._record_failure(exc, today_str)
                except Exception:  # 状态写入失败也不能杀死调度线程
                    pass
            self._sleep(self._interval)
