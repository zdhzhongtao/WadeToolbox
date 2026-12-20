"""SSE EventBus, browser presence tracking, watchdog auto-exit, and clean shutdown."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import BYE_EXIT_COUNTDOWN_SEC, BYE_GRACE_SEC, EXIT_COUNTDOWN_SEC, WATCHDOG_INTERVAL_SEC


@dataclass
class SSEClient:
    client_id: str
    queue: deque[str] = field(default_factory=deque)
    closed: bool = False


class PresenceManager:
    """Tracks active SSE connections, heartbeats, /api/bye signals, and exit watchdog."""

    def __init__(
        self,
        *,
        active_task_count: Callable[[], int],
        get_settings: Callable[[], dict[str, Any]],
        on_shutdown: Callable[[], None],
        disable_watchdog: bool = False,
    ) -> None:
        self._active_task_count = active_task_count
        self._get_settings = get_settings
        self._on_shutdown = on_shutdown
        self._disable_watchdog = disable_watchdog

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._started_mono = time.monotonic()
        self._ever_connected = False
        self._last_heartbeat_mono = time.monotonic()
        self._all_bye_mono: float | None = None
        self._exit_deadline_mono: float | None = None
        self._known_clients: set[str] = set()
        self._bye_clients: set[str] = set()
        self._sse_clients: dict[str, SSEClient] = {}
        self.shutdown_event = threading.Event()

        self._watchdog_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._disable_watchdog:
            return
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop, name="wadehub-watchdog", daemon=True
        )
        self._watchdog_thread.start()

    def stop(self) -> None:
        self.shutdown_event.set()
        with self._cond:
            for client in self._sse_clients.values():
                client.closed = True
            self._sse_clients.clear()
            self._cond.notify_all()
        if self._watchdog_thread is not None:
            self._watchdog_thread.join(timeout=2)

    def register_sse(self, client_id: str) -> SSEClient:
        now = time.monotonic()
        with self._cond:
            self._ever_connected = True
            self._last_heartbeat_mono = now
            self._exit_deadline_mono = None
            self._all_bye_mono = None
            self._known_clients.add(client_id)
            self._bye_clients.discard(client_id)
            # Replace stale connection with same client_id
            prev = self._sse_clients.pop(client_id, None)
            if prev is not None:
                prev.closed = True
            client = SSEClient(client_id=client_id)
            self._sse_clients[client_id] = client
            self._cond.notify_all()
            return client

    def unregister_sse(self, client_id: str, client: SSEClient) -> None:
        with self._cond:
            cur = self._sse_clients.get(client_id)
            if cur is client:
                self._sse_clients.pop(client_id, None)
            client.closed = True
            if not self._sse_clients and self._known_clients and self._known_clients.issubset(self._bye_clients):
                self._all_bye_mono = time.monotonic()
            self._cond.notify_all()

    def heartbeat(self, client_id: str | None = None) -> None:
        now = time.monotonic()
        with self._cond:
            self._ever_connected = True
            self._last_heartbeat_mono = now
            self._exit_deadline_mono = None
            self._all_bye_mono = None
            if client_id:
                self._known_clients.add(client_id)
                self._bye_clients.discard(client_id)
            self._cond.notify_all()

    def bye(self, client_id: str) -> None:
        now = time.monotonic()
        with self._cond:
            if client_id:
                self._bye_clients.add(client_id)
                client = self._sse_clients.pop(client_id, None)
                if client is not None:
                    client.closed = True
            if not self._sse_clients and (
                not self._known_clients or self._known_clients.issubset(self._bye_clients)
            ):
                self._all_bye_mono = now
            self._cond.notify_all()

    def broadcast(self, event_name: str, payload: dict[str, Any]) -> None:
        data_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        frame = f"event: {event_name}\ndata: {data_str}\n\n"
        with self._cond:
            for client in self._sse_clients.values():
                if not client.closed:
                    client.queue.append(frame)
                    if len(client.queue) > 200:
                        client.queue.popleft()
            self._cond.notify_all()

    def wait_next_frame(self, client: SSEClient, timeout_sec: float = 15.0) -> str | None:
        """Return next SSE frame, ': keepalive\\n\\n' on timeout, or None when closing."""
        deadline = time.monotonic() + timeout_sec
        with self._cond:
            while not self.shutdown_event.is_set() and not client.closed:
                if client.queue:
                    return client.queue.popleft()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return ": keepalive\n\n"
                self._cond.wait(timeout=remaining)
            return None

    def active_client_count(self) -> int:
        with self._lock:
            return len(self._sse_clients)

    def has_clients(self) -> bool:
        with self._lock:
            return bool(self._sse_clients)

    def evaluate_exit(self, now: float | None = None) -> bool:
        """Deterministic watchdog step; returns True when shutdown should trigger."""
        now = time.monotonic() if now is None else now
        if self.shutdown_event.is_set():
            return False
        if self._active_task_count() > 0:
            with self._lock:
                self._exit_deadline_mono = None
            return False

        settings = self._get_settings()
        startup_idle_sec = float(settings.get("startup_idle_sec", 60))
        heartbeat_grace_sec = float(settings.get("heartbeat_grace_sec", 30))

        with self._lock:
            if self._sse_clients:
                self._exit_deadline_mono = None
                return False

            should_start_countdown = False
            countdown = EXIT_COUNTDOWN_SEC
            if not self._ever_connected:
                if (now - self._started_mono) >= startup_idle_sec:
                    should_start_countdown = True
            else:
                if self._all_bye_mono is not None and (now - self._all_bye_mono) >= BYE_GRACE_SEC:
                    should_start_countdown = True
                    countdown = BYE_EXIT_COUNTDOWN_SEC
                elif (now - self._last_heartbeat_mono) >= heartbeat_grace_sec:
                    should_start_countdown = True

            if not should_start_countdown:
                self._exit_deadline_mono = None
                return False

            if self._exit_deadline_mono is None:
                self._exit_deadline_mono = now + countdown
                return False

            if now >= self._exit_deadline_mono:
                return True
            return False

    def _watchdog_loop(self) -> None:
        while not self.shutdown_event.wait(timeout=WATCHDOG_INTERVAL_SEC):
            if self.evaluate_exit():
                self.shutdown_event.set()
                try:
                    self._on_shutdown()
                except Exception:
                    pass
                return
