"""Session authentication: single-use QR tokens, PIN brute-force guard, and CSRF validation."""

from __future__ import annotations

import hmac
import secrets
import threading
import time
from http import cookies
from typing import Callable
from urllib.parse import urlsplit

SESSION_COOKIE_NAME = "deskdrop_sid"
MAX_PIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


class AuthManager:
    """Thread-safe authentication manager for a single DeskDrop LAN session."""

    def __init__(
        self,
        *,
        pin_len: int = 4,
        allowed_hosts: set[str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if pin_len not in (4, 6):
            raise ValueError("PIN 位数仅支持 4 或 6")
        self.pin_len = pin_len
        self._clock = clock
        self._lock = threading.Lock()
        self._allowed_hosts: set[str] = {h.strip().lower() for h in (allowed_hosts or set()) if h.strip()}

        self._qr_token: str = secrets.token_urlsafe(24)
        self._pin: str = f"{secrets.randbelow(10 ** pin_len):0{pin_len}d}"
        self._sessions: set[str] = set()
        self._failed_attempts: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    @property
    def pin(self) -> str:
        with self._lock:
            return self._pin

    @property
    def current_qr_token(self) -> str:
        with self._lock:
            return self._qr_token

    def set_allowed_hosts(self, hosts: set[str]) -> None:
        with self._lock:
            self._allowed_hosts = {h.strip().lower() for h in hosts if h.strip()}

    def consume_qr_token(self, token: str | None) -> str | None:
        """Validate single-use QR token; on match invalidate & rotate token and return a new sid."""
        if not token or not isinstance(token, str):
            return None
        with self._lock:
            if not hmac.compare_digest(token, self._qr_token):
                return None
            # Immediately invalidate the consumed URL token and rotate a fresh one for UI display.
            self._qr_token = secrets.token_urlsafe(24)
            sid = secrets.token_urlsafe(32)
            self._sessions.add(sid)
            return sid

    def lockout_remaining(self, client_ip: str) -> int:
        with self._lock:
            until = self._locked_until.get(client_ip)
            if until is None:
                return 0
            remain = until - self._clock()
            if remain <= 0:
                self._locked_until.pop(client_ip, None)
                self._failed_attempts.pop(client_ip, None)
                return 0
            return int(remain) + (1 if remain > int(remain) else 0)

    def verify_pin(self, client_ip: str, pin_attempt: str | None) -> tuple[bool, str | None, int]:
        """Verify PIN for client_ip.

        Returns (ok, session_id_or_None, retry_after_sec).
        Locks the source IP for 60s after 5 consecutive failures.
        """
        with self._lock:
            now = self._clock()
            until = self._locked_until.get(client_ip)
            if until is not None:
                remain = until - now
                if remain > 0:
                    retry_after = int(remain) + (1 if remain > int(remain) else 0)
                    return False, None, retry_after
                self._locked_until.pop(client_ip, None)
                self._failed_attempts.pop(client_ip, None)

            candidate = (pin_attempt or "").strip()
            if candidate and hmac.compare_digest(candidate, self._pin):
                self._failed_attempts.pop(client_ip, None)
                sid = secrets.token_urlsafe(32)
                self._sessions.add(sid)
                return True, sid, 0

            count = self._failed_attempts.get(client_ip, 0) + 1
            if count >= MAX_PIN_ATTEMPTS:
                self._failed_attempts.pop(client_ip, None)
                self._locked_until[client_ip] = now + LOCKOUT_SECONDS
                return False, None, LOCKOUT_SECONDS
            self._failed_attempts[client_ip] = count
            return False, None, 0

    def extract_session_id(self, cookie_header: str | None) -> str | None:
        if not cookie_header:
            return None
        jar = cookies.SimpleCookie()
        try:
            jar.load(cookie_header)
        except cookies.CookieError:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel else None

    def validate_cookie(self, cookie_header: str | None) -> bool:
        sid = self.extract_session_id(cookie_header)
        if not sid:
            return False
        with self._lock:
            return any(hmac.compare_digest(sid, active) for active in self._sessions)

    @staticmethod
    def make_session_cookie(sid: str) -> str:
        return f"{SESSION_COOKIE_NAME}={sid}; Path=/; HttpOnly; SameSite=Strict"

    def check_host(self, host_header: str | None) -> bool:
        if not host_header:
            return False
        host = host_header.strip().lower()
        with self._lock:
            if not self._allowed_hosts:
                return True
            return host in self._allowed_hosts

    def check_origin(
        self,
        origin_header: str | None,
        host_header: str | None,
        fetch_site: str | None = None,
    ) -> bool:
        """Validate Origin/Host and Sec-Fetch-Site for state-changing requests (anti-CSRF)."""
        if fetch_site is not None:
            fs = fetch_site.strip().lower()
            if fs and fs != "same-origin":
                return False
        if origin_header is None:
            return True
        raw_origin = origin_header.strip().lower()
        if not raw_origin or raw_origin == "null":
            return False
        parsed = urlsplit(raw_origin)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return False
        if not host_header:
            return False
        return parsed.netloc.lower() == host_header.strip().lower()

    def clear_sessions(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._failed_attempts.clear()
            self._locked_until.clear()
