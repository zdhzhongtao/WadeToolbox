"""Streaming LAN HTTP server and loopback control server for DeskDrop."""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__
from .auth import AuthManager
from .mobile_ui import render_app_page, render_login_page
from .paths import AuditLog, DeskDropPaths, atomic_write_text, now_iso
from .qrcode import encode_qr, render_svg
from .storage import (
    CHUNK_SIZE,
    ClipboardStore,
    IncompleteUploadError,
    QuotaExceededError,
    SecurityError,
    ShareEntry,
    ShareRegistry,
    UploadReceiver,
    guess_mime_type,
    stream_directory_zip,
)

MOBILE_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

_SINGLE_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _safe_ascii_filename(name: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._ -]+', "_", name).strip()
    return cleaned or "download"


def _content_disposition(filename: str) -> str:
    ascii_fallback = _safe_ascii_filename(filename).replace('"', "_")
    utf8_encoded = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{utf8_encoded}"


def parse_byte_range(range_header: str | None, total_size: int) -> tuple[str, int, int]:
    """Parse a single HTTP byte Range header.

    Returns ("none", 0, total_size - 1), ("ok", start, end), or ("invalid", 0, 0).
    """
    if not range_header:
        return "none", 0, max(0, total_size - 1)
    header = range_header.strip()
    if "," in header:
        # Ignore multi-range requests and serve full body
        return "none", 0, max(0, total_size - 1)
    m = _SINGLE_RANGE_RE.match(header)
    if not m:
        return "invalid", 0, 0
    start_s, end_s = m.group(1), m.group(2)
    if not start_s and not end_s:
        return "invalid", 0, 0
    if total_size <= 0:
        return "invalid", 0, 0

    if start_s == "":
        suffix = int(end_s)
        if suffix <= 0:
            return "invalid", 0, 0
        start = max(0, total_size - suffix)
        end = total_size - 1
        return "ok", start, end

    start = int(start_s)
    end = int(end_s) if end_s else (total_size - 1)
    if start >= total_size or start < 0:
        return "invalid", 0, 0
    end = min(end, total_size - 1)
    if end < start:
        return "invalid", 0, 0
    return "ok", start, end


@dataclass
class SessionConfig:
    bind_ip: str
    port: int
    mode: str  # "both" | "send-only" | "recv-only"
    recv_dir: Path
    share_paths: list[Path]
    pin_len: int = 4
    max_file_bytes: int = 4 * 1024**3
    max_session_bytes: int = 10 * 1024**3
    max_clipboard_bytes: int = 65536
    idle_timeout_sec: int = 1800
    once: bool = False
    watch: bool = False
    enable_control: bool = True
    write_lock_file: bool = True


class DeskDropSession:
    """Thread-safe runtime state for an active DeskDrop session."""

    def __init__(
        self,
        *,
        paths: DeskDropPaths,
        cfg: SessionConfig,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.paths = paths
        self.cfg = cfg
        self._clock = clock
        self.started_at = now_iso()
        self.started_mono = clock()
        self.last_activity_mono = self.started_mono
        self._state_lock = threading.Lock()
        self._active_transfers = 0
        self._events: deque[dict[str, object]] = deque(maxlen=50)
        self._stop_once = threading.Lock()
        self._stopping = False
        self.stop_event = threading.Event()
        self.stop_reason = ""
        self.control_secret = secrets.token_urlsafe(24)

        self.audit = AuditLog(paths.session_log_path)
        self.auth = AuthManager(pin_len=cfg.pin_len, clock=clock)
        self.shares = ShareRegistry(cfg.share_paths if cfg.mode != "recv-only" else [])
        self.receiver = UploadReceiver(
            cfg.recv_dir,
            max_file_bytes=cfg.max_file_bytes,
            max_session_bytes=cfg.max_session_bytes,
        )
        self.clipboard = ClipboardStore(max_bytes=cfg.max_clipboard_bytes)

        self.bind_ip = cfg.bind_ip
        self.port = cfg.port
        self.lan_server: ThreadingHTTPServer | None = None
        self.control_server: ThreadingHTTPServer | None = None
        self.control_port = 0

    def configure_bound_endpoint(self, bind_ip: str, port: int) -> None:
        self.bind_ip = bind_ip
        self.port = port
        hosts = {f"{bind_ip}:{port}"}
        if bind_ip == "127.0.0.1":
            hosts.add(f"localhost:{port}")
        if port == 80:
            hosts.add(bind_ip)
        self.auth.set_allowed_hosts(hosts)

    @property
    def base_url(self) -> str:
        return f"http://{self.bind_ip}:{self.port}"

    @property
    def qr_url(self) -> str:
        return f"{self.base_url}/?t={self.auth.current_qr_token}"

    def touch(self) -> None:
        with self._state_lock:
            self.last_activity_mono = self._clock()

    def begin_transfer(self) -> None:
        with self._state_lock:
            self._active_transfers += 1
            self.last_activity_mono = self._clock()

    def end_transfer(self) -> None:
        with self._state_lock:
            self._active_transfers = max(0, self._active_transfers - 1)
            self.last_activity_mono = self._clock()

    @property
    def active_transfers(self) -> int:
        with self._state_lock:
            return self._active_transfers

    def idle_remaining_sec(self) -> int | None:
        if self.cfg.idle_timeout_sec <= 0:
            return None
        with self._state_lock:
            if self._active_transfers > 0:
                return self.cfg.idle_timeout_sec
            elapsed = self._clock() - self.last_activity_mono
        remain = int(max(0.0, self.cfg.idle_timeout_sec - elapsed))
        return remain

    def log_event(
        self,
        event: str,
        *,
        ip: str = "-",
        filename: str = "-",
        size_bytes: int | None = None,
        detail: str = "",
    ) -> None:
        self.audit.record(event, ip=ip, filename=filename, size_bytes=size_bytes, detail=detail)
        with self._state_lock:
            self._events.appendleft(
                {
                    "time": now_iso(),
                    "event": event,
                    "ip": ip,
                    "file": filename,
                    "bytes": size_bytes,
                    "detail": detail,
                }
            )

    def recent_events(self) -> list[dict[str, object]]:
        with self._state_lock:
            return list(self._events)

    def build_local_status(self) -> dict[str, Any]:
        qr_url = self.qr_url
        qr = encode_qr(qr_url, ec_level="M")
        return {
            "active": not self._stopping,
            "pid": os.getpid(),
            "mode": self.cfg.mode,
            "watch": self.cfg.watch,
            "once": self.cfg.once,
            "bind_ip": self.bind_ip,
            "port": self.port,
            "url": self.base_url,
            "qr_url": qr_url,
            "qr_version": qr.version,
            "qr_size": qr.size,
            "qr_matrix": qr.matrix,
            "qr_svg": render_svg(qr.matrix, border=4, module_size=6),
            "pin": self.auth.pin,
            "pin_len": self.cfg.pin_len,
            "recv_dir": str(self.cfg.recv_dir),
            "started_at": self.started_at,
            "idle_timeout_sec": self.cfg.idle_timeout_sec,
            "idle_remaining_sec": self.idle_remaining_sec(),
            "active_transfers": self.active_transfers,
            "shared_files": self.shares.list_mobile(),
            "received_files": self.receiver.list_local(),
            "clipboard": self.clipboard.list_items(),
            "recent_events": self.recent_events(),
            # Safe summary line (never includes PIN, token, or clipboard text)
            "message": f"DeskDrop 运行中（{self.base_url}，共享 {len(self.shares.list_mobile())} 项，已接收 {len(self.receiver.list_local())} 项）",
        }

    def trigger_stop(self, reason: str = "manual", delay_sec: float = 0.0) -> None:
        with self._stop_once:
            if self._stopping:
                return
            self._stopping = True
            self.stop_reason = reason

        def _shutdown() -> None:
            if delay_sec > 0:
                time.sleep(delay_sec)
            self.stop_event.set()
            if self.lan_server is not None:
                try:
                    self.lan_server.shutdown()
                except Exception:
                    pass
            if self.control_server is not None:
                try:
                    self.control_server.shutdown()
                except Exception:
                    pass

        threading.Thread(target=_shutdown, name="deskdrop-stop", daemon=True).start()

    def write_lock(self) -> None:
        if not self.cfg.write_lock_file or not self.cfg.enable_control:
            return
        # Never store PIN, QR token, or clipboard text in session.lock.
        payload = {
            "pid": os.getpid(),
            "control_port": self.control_port,
            "control_secret": self.control_secret,
            "host": self.bind_ip,
            "port": self.port,
            "mode": self.cfg.mode,
            "started_at": self.started_at,
        }
        atomic_write_text(self.paths.session_lock_path, json.dumps(payload, ensure_ascii=False, indent=2))

    def remove_lock(self) -> None:
        if not self.cfg.write_lock_file:
            return
        try:
            if self.paths.session_lock_path.is_file():
                data = json.loads(self.paths.session_lock_path.read_text(encoding="utf-8"))
                if data.get("pid") == os.getpid():
                    self.paths.session_lock_path.unlink(missing_ok=True)
        except Exception:
            pass

    def destroy_secrets(self) -> None:
        self.clipboard.clear()
        self.auth.clear_sessions()


class _DeskDropHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_lan_handler(session: DeskDropSession) -> type[BaseHTTPRequestHandler]:
    class LanHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence default request logging so query tokens never hit stderr.
            return

        def _client_ip(self) -> str:
            return str(self.client_address[0]) if self.client_address else "-"

        def _drain_unread(self, max_bytes: int = 65536) -> None:
            if getattr(self, "_body_consumed", False):
                return
            self._body_consumed = True
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                length = int(raw_len)
            except ValueError:
                self.close_connection = True
                return
            if 0 < length <= max_bytes:
                try:
                    self.rfile.read(length)
                except OSError:
                    self.close_connection = True
            elif length > max_bytes:
                self.close_connection = True

        def _send_bytes(
            self,
            status_code: int,
            body: bytes,
            *,
            content_type: str,
            headers: dict[str, str] | None = None,
            csp: str | None = MOBILE_CSP,
        ) -> None:
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            if csp:
                self.send_header("Content-Security-Policy", csp)
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD" and body:
                self.wfile.write(body)

        def _send_json(
            self,
            status_code: int,
            payload: dict[str, Any],
            *,
            headers: dict[str, str] | None = None,
            close_conn: bool = False,
        ) -> None:
            self._drain_unread()
            hdrs = dict(headers or {})
            if close_conn:
                hdrs["Connection"] = "close"
                self.close_connection = True
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status_code, raw, content_type="application/json; charset=utf-8", headers=hdrs, csp=None)

        def _check_host(self) -> bool:
            self._body_consumed = False
            if not session.auth.check_host(self.headers.get("Host")):
                self._send_json(403, {"ok": False, "error": "非法的 Host 请求头"}, close_conn=True)
                return False
            return True

        def _is_authenticated(self) -> bool:
            return session.auth.validate_cookie(self.headers.get("Cookie"))

        def _require_auth(self) -> bool:
            if not self._is_authenticated():
                self._send_json(401, {"ok": False, "error": "请先扫码或输入 PIN 验证"}, close_conn=True)
                return False
            return True

        def _check_csrf(self) -> bool:
            if not session.auth.check_origin(
                self.headers.get("Origin"),
                self.headers.get("Host"),
                self.headers.get("Sec-Fetch-Site"),
            ):
                self._send_json(403, {"ok": False, "error": "跨站或非法 Origin 请求被拒绝"}, close_conn=True)
                return False
            return True

        def _read_small_body(self, max_bytes: int = 128 * 1024) -> bytes | None:
            self._body_consumed = True
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                length = int(raw_len)
            except ValueError:
                self._send_json(400, {"ok": False, "error": "非法的 Content-Length"}, close_conn=True)
                return None
            if length < 0 or length > max_bytes:
                self._send_json(413, {"ok": False, "error": "请求体超过上限"}, close_conn=True)
                return None
            return self.rfile.read(length) if length > 0 else b""

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._body_consumed = False
            self._send_json(403, {"ok": False, "error": "不允许跨源预检请求"}, close_conn=True)

        def do_HEAD(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            parsed = urlsplit(self.path)
            if parsed.path.startswith("/download/"):
                if not self._require_auth():
                    return
                file_id = parsed.path[len("/download/") :]
                self._serve_download(file_id, head_only=True)
                return
            if parsed.path == "/":
                body = render_app_page(
                    mode=session.cfg.mode,
                    watch=session.cfg.watch,
                    max_file_gb=session.cfg.max_file_bytes / (1024**3),
                ) if self._is_authenticated() else render_login_page(session.cfg.pin_len)
                self._send_bytes(200, body, content_type="text/html; charset=utf-8")
                return
            self._send_json(404, {"ok": False, "error": "Not found"}, close_conn=True)

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            session.touch()
            parsed = urlsplit(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path == "/":
                tokens = query.get("t")
                if tokens:
                    sid = session.auth.consume_qr_token(tokens[0])
                    if sid:
                        session.log_event("AUTH_QR", ip=self._client_ip(), detail="token_consumed")
                        # Redirect to strip token from URL & browser history immediately.
                        self._send_bytes(
                            302,
                            b"",
                            content_type="text/plain; charset=utf-8",
                            headers={
                                "Location": "/",
                                "Set-Cookie": session.auth.make_session_cookie(sid),
                            },
                            csp=None,
                        )
                        return
                    session.log_event("AUTH_QR_FAIL", ip=self._client_ip(), detail="invalid_or_reused_token")
                    # Fall through to PIN login page with a clear message.
                    page = render_login_page(
                        session.cfg.pin_len,
                        error_msg="二维码链接已失效或已被使用，请输入电脑端 PIN 码",
                        locked_sec=session.auth.lockout_remaining(self._client_ip()),
                    )
                    self._send_bytes(401, page, content_type="text/html; charset=utf-8")
                    return

                if self._is_authenticated():
                    page = render_app_page(
                        mode=session.cfg.mode,
                        watch=session.cfg.watch,
                        max_file_gb=session.cfg.max_file_bytes / (1024**3),
                    )
                    self._send_bytes(200, page, content_type="text/html; charset=utf-8")
                else:
                    locked = session.auth.lockout_remaining(self._client_ip())
                    msg = f"错误次数过多，请等待 {locked} 秒后重试" if locked > 0 else ""
                    page = render_login_page(session.cfg.pin_len, error_msg=msg, locked_sec=locked)
                    self._send_bytes(200, page, content_type="text/html; charset=utf-8")
                return

            if path == "/api/state":
                if not self._require_auth():
                    return
                if session.cfg.watch:
                    updated = session.shares.refresh_all()
                    for ent in updated:
                        session.log_event(
                            "RELOAD",
                            ip="-",
                            filename=ent.display_name,
                            size_bytes=ent.size,
                            detail=f"v{ent.version_seq}",
                        )
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "mode": session.cfg.mode,
                        "watch": session.cfg.watch,
                        "files": session.shares.list_mobile() if session.cfg.mode != "recv-only" else [],
                        "received": session.receiver.list_public() if session.cfg.mode != "send-only" else [],
                        "clipboard": session.clipboard.list_items(),
                    },
                )
                return

            if path == "/api/clipboard":
                if not self._require_auth():
                    return
                self._send_json(200, {"ok": True, "items": session.clipboard.list_items()})
                return

            if path.startswith("/download/"):
                if not self._require_auth():
                    return
                file_id = path[len("/download/") :]
                self._serve_download(file_id, head_only=False)
                return

            self._send_json(404, {"ok": False, "error": "接口不存在"}, close_conn=True)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            if not self._check_csrf():
                return
            session.touch()
            path = urlsplit(self.path).path

            if path == "/api/auth/pin":
                self._handle_pin_login()
                return

            if not self._require_auth():
                return

            if path == "/api/upload":
                self._handle_upload()
                return

            if path == "/api/clipboard":
                self._handle_clipboard_post()
                return

            self._send_json(404, {"ok": False, "error": "接口不存在"}, close_conn=True)

        def do_DELETE(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            if not self._check_csrf():
                return
            if not self._require_auth():
                return
            session.touch()
            path = urlsplit(self.path).path
            if path == "/api/clipboard":
                session.clipboard.clear()
                session.log_event("CLIP_CLEAR", ip=self._client_ip(), detail="source=phone")
                self._send_json(200, {"ok": True})
                return
            self._send_json(404, {"ok": False, "error": "接口不存在"}, close_conn=True)

        def _handle_pin_login(self) -> None:
            accept = (self.headers.get("Accept") or "").lower()
            ctype = (self.headers.get("Content-Type") or "").lower()
            wants_html = "text/html" in accept and "application/json" not in accept
            raw = self._read_small_body(max_bytes=8192)
            if raw is None:
                return
            pin_val = ""
            if "application/json" in ctype:
                try:
                    data = json.loads(raw.decode("utf-8"))
                    if isinstance(data, dict):
                        pin_val = str(data.get("pin") or "")
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
            else:
                parsed = parse_qs(raw.decode("utf-8", errors="replace"))
                pin_val = (parsed.get("pin") or [""])[0]

            ok, sid, retry_after = session.auth.verify_pin(self._client_ip(), pin_val)
            if ok and sid:
                session.log_event("AUTH_PIN_OK", ip=self._client_ip())
                cookie_val = session.auth.make_session_cookie(sid)
                if wants_html:
                    self._send_bytes(
                        302,
                        b"",
                        content_type="text/plain; charset=utf-8",
                        headers={"Location": "/", "Set-Cookie": cookie_val},
                        csp=None,
                    )
                else:
                    self._send_json(200, {"ok": True}, headers={"Set-Cookie": cookie_val})
                return

            if retry_after > 0:
                session.log_event("AUTH_PIN_LOCKED", ip=self._client_ip(), detail=f"retry_after={retry_after}")
                msg = f"错误次数过多，已锁定，请等待 {retry_after} 秒后再试"
                if wants_html:
                    self._send_bytes(
                        429,
                        render_login_page(session.cfg.pin_len, error_msg=msg, locked_sec=retry_after),
                        content_type="text/html; charset=utf-8",
                        headers={"Retry-After": str(retry_after)},
                    )
                else:
                    self._send_json(
                        429,
                        {"ok": False, "error": msg, "retry_after": retry_after},
                        headers={"Retry-After": str(retry_after)},
                    )
                return

            session.log_event("AUTH_PIN_FAIL", ip=self._client_ip())
            msg = "PIN 码不正确，请重新输入"
            if wants_html:
                self._send_bytes(
                    401,
                    render_login_page(session.cfg.pin_len, error_msg=msg),
                    content_type="text/html; charset=utf-8",
                )
            else:
                self._send_json(401, {"ok": False, "error": msg})

        def _serve_download(self, file_id: str, *, head_only: bool) -> None:
            if session.cfg.mode == "recv-only":
                self._send_json(403, {"ok": False, "error": "当前为仅接收模式，不提供文件下载"}, close_conn=True)
                return
            entry: ShareEntry | None = session.shares.get(file_id)
            if entry is None:
                self._send_json(404, {"ok": False, "error": "文件不存在"}, close_conn=True)
                return

            if session.cfg.watch:
                if session.shares.refresh_entry(file_id):
                    session.log_event(
                        "RELOAD",
                        ip="-",
                        filename=entry.display_name,
                        size_bytes=entry.size,
                        detail=f"v{entry.version_seq}",
                    )

            if entry.missing or not entry.path.exists():
                self._send_json(404, {"ok": False, "error": "文件正在重建或已移除，请稍后刷新"}, close_conn=True)
                return

            if entry.is_dir:
                self._serve_directory_zip(entry, head_only=head_only)
                return

            try:
                st = entry.path.stat()
            except OSError:
                self._send_json(404, {"ok": False, "error": "文件不可读"}, close_conn=True)
                return

            total_size = st.st_size
            mime = guess_mime_type(entry.display_name)
            etag = f'"{entry.sha256[:16]}"' if entry.sha256 else f'"{total_size}-{st.st_mtime_ns}"'
            r_status, start, end = parse_byte_range(self.headers.get("Range"), total_size)
            if r_status == "invalid":
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total_size}")
                self.send_header("Content-Length", "0")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                return

            length = 0 if total_size == 0 else (end - start + 1)
            status_code = 206 if r_status == "ok" else 200
            self.send_response(status_code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Disposition", _content_disposition(entry.display_name))
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if status_code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
            self.end_headers()

            if head_only:
                return

            session.begin_transfer()
            sent = 0
            completed = False
            try:
                with entry.path.open("rb") as fh:
                    if start > 0:
                        fh.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk = fh.read(min(CHUNK_SIZE, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        sent += len(chunk)
                        remaining -= len(chunk)
                completed = sent == length
            except (BrokenPipeError, ConnectionResetError, OSError):
                completed = False
            finally:
                session.end_transfer()

            if completed:
                session.shares.increment_download(entry.file_id)
                session.log_event(
                    "DOWNLOAD",
                    ip=self._client_ip(),
                    filename=entry.display_name,
                    size_bytes=sent,
                    detail="range" if status_code == 206 else "full",
                )
                if session.cfg.once and (end == total_size - 1 or total_size == 0):
                    session.trigger_stop("once_download_completed", delay_sec=0.25)

        def _serve_directory_zip(self, entry: ShareEntry, *, head_only: bool) -> None:
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", _content_disposition(entry.display_name))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Connection", "close")
            if not head_only:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()

            if head_only:
                return

            def _write_chunk(data: bytes) -> None:
                if not data:
                    return
                self.wfile.write(f"{len(data):X}\r\n".encode("ascii"))
                self.wfile.write(data)
                self.wfile.write(b"\r\n")

            session.begin_transfer()
            total = 0
            completed = False
            try:
                total = stream_directory_zip(entry.path, _write_chunk)
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
                completed = True
            except (BrokenPipeError, ConnectionResetError, OSError):
                completed = False
            finally:
                session.end_transfer()

            if completed:
                session.shares.increment_download(entry.file_id)
                session.log_event(
                    "DOWNLOAD_ZIP",
                    ip=self._client_ip(),
                    filename=entry.display_name,
                    size_bytes=total,
                )
                if session.cfg.once:
                    session.trigger_stop("once_download_completed", delay_sec=0.25)

        def _handle_upload(self) -> None:
            if session.cfg.mode == "send-only":
                self._send_json(403, {"ok": False, "error": "当前为仅发送模式，不接受文件上传"}, close_conn=True)
                return

            ctype = (self.headers.get("Content-Type") or "").strip()
            raw_len = self.headers.get("Content-Length")
            expected_len: int | None = None
            if raw_len is not None:
                try:
                    expected_len = int(raw_len)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "非法的 Content-Length"}, close_conn=True)
                    return

            self._body_consumed = True
            session.begin_transfer()
            accept = (self.headers.get("Accept") or "").lower()
            is_form = "multipart/form-data" in ctype.lower()
            try:
                if is_form:
                    saved = session.receiver.receive_multipart_stream(
                        self.rfile,
                        content_type=ctype,
                        content_length=expected_len,
                        client_ip=self._client_ip(),
                    )
                else:
                    if expected_len is None:
                        self._send_json(411, {"ok": False, "error": "缺少 Content-Length"}, close_conn=True)
                        return
                    raw_name = unquote(self.headers.get("X-Filename") or "file")
                    rec = session.receiver.receive_stream(
                        raw_name,
                        self.rfile,
                        expected_length=expected_len,
                        client_ip=self._client_ip(),
                    )
                    saved = [rec]
            except QuotaExceededError as exc:
                self._send_json(413, {"ok": False, "error": str(exc)}, close_conn=True)
                return
            except SecurityError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)}, close_conn=True)
                return
            except IncompleteUploadError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)}, close_conn=True)
                return
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close_connection = True
                return
            finally:
                session.end_transfer()

            for rec in saved:
                session.log_event(
                    "UPLOAD",
                    ip=self._client_ip(),
                    filename=rec.name,
                    size_bytes=rec.size,
                    detail="multipart" if is_form else "stream",
                )

            if is_form and "text/html" in accept and "application/json" not in accept:
                self._send_bytes(
                    303,
                    b"",
                    content_type="text/plain; charset=utf-8",
                    headers={"Location": "/"},
                    csp=None,
                )
            else:
                self._send_json(
                    200,
                    {"ok": True, "files": [r.to_public_dict() for r in saved]},
                )

            if session.cfg.once and session.cfg.mode == "recv-only" and saved:
                session.trigger_stop("once_upload_completed", delay_sec=0.25)

        def _handle_clipboard_post(self) -> None:
            raw = self._read_small_body(max_bytes=max(session.cfg.max_clipboard_bytes * 2, 131072))
            if raw is None:
                return
            try:
                data = json.loads(raw.decode("utf-8"))
                text = data.get("text") if isinstance(data, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "剪贴板请求 JSON 无效"})
                return
            try:
                item = session.clipboard.add(text, source="phone")  # type: ignore[arg-type]
            except QuotaExceededError as exc:
                self._send_json(413, {"ok": False, "error": str(exc)})
                return
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            # Strictly never log clipboard text content!
            session.log_event(
                "CLIP_ADD",
                ip=self._client_ip(),
                size_bytes=int(item["size_bytes"]),  # type: ignore[arg-type]
                detail="source=phone",
            )
            self._send_json(200, {"ok": True, "item": item})

    return LanHandler


def _make_control_handler(session: DeskDropSession) -> type[BaseHTTPRequestHandler]:
    class ControlHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            self.wfile.write(raw)

        def _authorize(self) -> bool:
            if not self.client_address or self.client_address[0] != "127.0.0.1":
                self._send_json(403, {"ok": False, "error": "仅允许本机回环访问"})
                return False
            if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
                self._send_json(403, {"ok": False, "error": "浏览器禁止直接访问控制接口"})
                return False
            supplied = self.headers.get("X-DeskDrop-Control-Secret") or ""
            if not supplied or not hmac.compare_digest(supplied, session.control_secret):
                self._send_json(401, {"ok": False, "error": "控制密钥无效"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            if urlsplit(self.path).path == "/_local/status":
                self._send_json(200, {"ok": True, "data": session.build_local_status()})
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorize():
                return
            path = urlsplit(self.path).path
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(min(length, 262144)) if length > 0 else b""
            if path == "/_local/stop":
                session.log_event("STOP", ip="127.0.0.1", detail="control_stop")
                self._send_json(200, {"ok": True, "message": "正在停止 DeskDrop 会话"})
                session.trigger_stop("control_stop", delay_sec=0.15)
                return
            if path == "/_local/clipboard":
                try:
                    data = json.loads(body.decode("utf-8")) if body else {}
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(400, {"ok": False, "error": "无效 JSON"})
                    return
                if data.get("clear"):
                    session.clipboard.clear()
                    session.log_event("CLIP_CLEAR", ip="127.0.0.1", detail="source=pc")
                    self._send_json(200, {"ok": True, "cleared": True})
                    return
                text = data.get("text")
                try:
                    item = session.clipboard.add(text, source="pc")
                except (QuotaExceededError, ValueError) as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                session.log_event(
                    "CLIP_ADD",
                    ip="127.0.0.1",
                    size_bytes=int(item["size_bytes"]),  # type: ignore[arg-type]
                    detail="source=pc",
                )
                self._send_json(200, {"ok": True, "item": item})
                return
            self._send_json(404, {"ok": False, "error": "Not found"})

    return ControlHandler


class RunningDeskDrop:
    """Handle to a started DeskDropSession running on background threads."""

    def __init__(self, session: DeskDropSession) -> None:
        self.session = session
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        lan_srv = _DeskDropHTTPServer((self.session.cfg.bind_ip, self.session.cfg.port), _make_lan_handler(self.session))
        actual_port = int(lan_srv.server_address[1])
        self.session.lan_server = lan_srv
        self.session.configure_bound_endpoint(self.session.cfg.bind_ip, actual_port)

        if self.session.cfg.enable_control:
            ctrl_srv = _DeskDropHTTPServer(("127.0.0.1", 0), _make_control_handler(self.session))
            self.session.control_server = ctrl_srv
            self.session.control_port = int(ctrl_srv.server_address[1])
            t_ctrl = threading.Thread(target=ctrl_srv.serve_forever, name="deskdrop-ctrl", daemon=True)
            t_ctrl.start()
            self._threads.append(t_ctrl)
            self.session.write_lock()

        t_lan = threading.Thread(target=lan_srv.serve_forever, name="deskdrop-lan", daemon=True)
        t_lan.start()
        self._threads.append(t_lan)

        if self.session.cfg.watch and self.session.cfg.mode != "recv-only":
            t_watch = threading.Thread(target=self._watch_loop, name="deskdrop-watch", daemon=True)
            t_watch.start()
            self._threads.append(t_watch)

        if self.session.cfg.idle_timeout_sec > 0:
            t_idle = threading.Thread(target=self._idle_loop, name="deskdrop-idle", daemon=True)
            t_idle.start()
            self._threads.append(t_idle)

        self.session.log_event(
            "START",
            ip=self.session.bind_ip,
            detail=f"port={self.session.port} mode={self.session.cfg.mode} watch={int(self.session.cfg.watch)} once={int(self.session.cfg.once)}",
        )

    def _watch_loop(self) -> None:
        while not self.session.stop_event.wait(1.5):
            updated = self.session.shares.refresh_all()
            for ent in updated:
                self.session.log_event(
                    "RELOAD",
                    ip="-",
                    filename=ent.display_name,
                    size_bytes=ent.size,
                    detail=f"v{ent.version_seq}",
                )

    def _idle_loop(self) -> None:
        while not self.session.stop_event.wait(1.0):
            rem = self.session.idle_remaining_sec()
            if rem is not None and rem <= 0 and self.session.active_transfers == 0:
                self.session.log_event("IDLE_TIMEOUT", ip="-", detail="auto_stop")
                self.session.trigger_stop("idle_timeout")
                break

    def wait(self) -> None:
        while not self.session.stop_event.is_set():
            try:
                self.session.stop_event.wait(0.5)
            except KeyboardInterrupt:
                self.session.trigger_stop("sigint")
                break

    def shutdown(self) -> None:
        self.session.trigger_stop(self.session.stop_reason or "shutdown")
        self.session.stop_event.wait(timeout=2.0)
        for t in self._threads:
            if t.is_alive() and t.name in ("deskdrop-lan", "deskdrop-ctrl"):
                t.join(timeout=1.5)
        for srv in (self.session.lan_server, self.session.control_server):
            if srv is not None:
                try:
                    srv.server_close()
                except Exception:
                    pass
        self.session.remove_lock()
        self.session.destroy_secrets()
        self.session.log_event(
            "EXIT",
            ip="-",
            detail=(
                f"reason={self.session.stop_reason or 'exit'} "
                f"downloads={self.session.shares.total_downloads()} "
                f"uploads={len(self.session.receiver.list_local())}"
            ),
        )
