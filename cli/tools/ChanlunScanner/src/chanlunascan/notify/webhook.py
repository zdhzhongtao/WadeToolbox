"""安全的 webhook 投递：超时、有限重试、指数退避、幂等指纹去重。

- 失败只记录 ``failed`` 与错误摘要，**不会**把指纹写入已发送集合；
- 指纹持久化在状态目录 ``notify_state.json``，进程重启后仍能去重；
- 默认 poster 仅在显式配置 URL 时由调用方注入，本模块不内置任何外部端点，
  也不在测试外发起真实网络请求。
"""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from ..nightly.runstate import atomic_write_json, load_json, now_iso
from .manifest import content_fingerprint

STATE_NAME = "notify_state.json"
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SECONDS = (0.5, 1.0, 2.0)
DEFAULT_TIMEOUT_SECONDS = 8.0

# poster: (url, payload_dict, timeout) -> (ok: bool, detail: str)
Poster = Callable[[str, dict[str, Any], float], tuple[bool, str]]


def default_poster(url: str, payload: dict[str, Any], timeout: float) -> tuple[bool, str]:
    """标准库 JSON POST；2xx 视为成功，其余/异常均失败（不抛异常）。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            code = getattr(response, "status", None) or response.getcode()
            if 200 <= int(code) < 300:
                return True, f"HTTP {code}"
            return False, f"HTTP {code}"
    except Exception as exc:  # noqa: BLE001 - 网络错误转为可重试结果
        return False, f"{type(exc).__name__}: {exc}"[:300]


class WebhookDelivery:
    def __init__(
        self,
        url: Optional[str],
        *,
        state_dir: Optional[str | Path] = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        poster: Optional[Poster] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock: Optional[Callable[[], dt.datetime]] = None,
    ) -> None:
        self.url = (url or "").strip()
        self.state_dir = Path(state_dir) if state_dir else None
        self.max_attempts = max(1, int(max_attempts))
        self.backoff = tuple(backoff)
        self.timeout = timeout
        self._poster = poster or default_poster
        self._sleep = sleep_fn
        self._clock = clock or dt.datetime.now
        self._state = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if self.state_dir is None:
            return {"sent": {}, "failed": {}}
        data = load_json(self.state_dir / STATE_NAME, {})
        if not isinstance(data, dict):
            return {"sent": {}, "failed": {}}
        data.setdefault("sent", {})
        data.setdefault("failed", {})
        return data

    def _save_state(self) -> None:
        if self.state_dir is None:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.state_dir / STATE_NAME, self._state)

    def _fingerprint(self, payload: dict[str, Any],
                     fingerprint: Optional[str]) -> str:
        return fingerprint or content_fingerprint(payload)

    def deliver(
        self,
        payload: dict[str, Any],
        *,
        fingerprint: Optional[str] = None,
        run_date: Optional[str] = None,
    ) -> dict[str, Any]:
        """投递报告载荷。返回机器可读的投递状态（不抛异常）。"""
        fp = self._fingerprint(payload, fingerprint)
        if not self.url:
            return {
                "status": "skipped",
                "reason": "webhook_url_not_configured",
                "fingerprint": fp,
                "attempts": 0,
            }

        sent = self._state["sent"].get(fp)
        if isinstance(sent, dict) and sent.get("status") == "delivered":
            return {
                "status": "skipped_duplicate",
                "reason": "fingerprint_already_delivered",
                "fingerprint": fp,
                "attempts": sent.get("attempts", 0),
                "delivered_at": sent.get("delivered_at"),
            }

        attempts = 0
        last_detail = ""
        for attempt in range(1, self.max_attempts + 1):
            attempts = attempt
            try:
                ok, detail = self._poster(self.url, payload, self.timeout)
            except Exception as exc:  # noqa: BLE001 - poster 异常也走重试
                ok, detail = False, f"{type(exc).__name__}: {exc}"[:300]
            if ok:
                now = now_iso(self._clock)
                self._state["sent"][fp] = {
                    "status": "delivered",
                    "run_date": run_date,
                    "attempts": attempts,
                    "delivered_at": now,
                    "detail": detail,
                }
                self._state["failed"].pop(fp, None)
                self._save_state()
                return {
                    "status": "delivered",
                    "fingerprint": fp,
                    "attempts": attempts,
                    "delivered_at": now,
                    "detail": detail,
                }
            last_detail = detail
            if attempt < self.max_attempts:
                wait = self.backoff[min(attempt - 1, len(self.backoff) - 1)]
                if wait > 0:
                    self._sleep(wait)

        now = now_iso(self._clock)
        self._state["failed"][fp] = {
            "status": "failed",
            "run_date": run_date,
            "attempts": attempts,
            "last_error": last_detail,
            "updated_at": now,
        }
        self._save_state()
        return {
            "status": "failed",
            "fingerprint": fp,
            "attempts": attempts,
            "last_error": last_detail,
            "failed_at": now,
        }
