"""Local loopback HTTP gateway for WadeCliHub (zero third-party dependencies)."""

from __future__ import annotations

import hmac
import json
import mimetypes
import re
import secrets
import threading
import time
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .artifacts import HTML_SANDBOX_CSP, ArtifactRegistry
from .audit import AuditLogger, read_tool_log_tail
from .config import BOOT_NONCE_TTL_SEC, HubPaths, is_path_within
from .dispatcher import ParamValidationError, validate_and_normalize_params, validate_path_value
from .options import DynamicOptionsService
from .presence import PresenceManager
from .registry import ToolRegistry, WatchPathMonitor
from .tasks import QueueFullError, TaskNotCancelableError, TaskNotFoundError, TaskScheduler

MAIN_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'self'"
)
VIEW_SANDBOX_CSP = (
    "sandbox allow-scripts; default-src 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:"
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

mimetypes.add_type("text/javascript; charset=utf-8", ".js")
mimetypes.add_type("text/javascript; charset=utf-8", ".mjs")
mimetypes.add_type("text/css; charset=utf-8", ".css")
mimetypes.add_type("image/svg+xml", ".svg")


class HubState:
    """Shared runtime state wired into the ThreadingHTTPServer instance."""

    def __init__(
        self,
        *,
        paths: HubPaths,
        port: int,
        local_secret: str,
        probe_cli_help: bool = False,
        disable_watchdog: bool = False,
    ) -> None:
        self.paths = paths
        self.port = port
        self.local_secret = local_secret
        self._shutdown_once = threading.Lock()
        self._shutting_down = False
        self.server: ThreadingHTTPServer | None = None

        self._auth_lock = threading.Lock()
        self._boot_nonces: dict[str, float] = {}
        self._sessions: dict[str, str] = {}  # sid -> csrf_token

        self.registry = ToolRegistry(paths, probe_cli_help=probe_cli_help)
        self.artifacts = ArtifactRegistry(paths.tmp_dir)
        self.audit = AuditLogger(paths.operations_log_path, paths.tasks_log_path)
        self.options = DynamicOptionsService()

        self.presence = PresenceManager(
            active_task_count=lambda: self.scheduler.active_count(),
            get_settings=self.registry.get_settings,
            on_shutdown=self.request_shutdown,
            disable_watchdog=disable_watchdog,
        )
        self.scheduler = TaskScheduler(
            artifact_registry=self.artifacts,
            audit_logger=self.audit,
            on_event=self.presence.broadcast,
            on_write_complete=self.options.invalidate_tool,
            get_max_concurrent=lambda: int(self.registry.get_settings().get("max_concurrent_tasks", 2)),
        )
        self.watcher = WatchPathMonitor(
            self.registry,
            has_clients=self.presence.has_clients,
            on_change=lambda evt: self.presence.broadcast("watch", evt),
            interval_sec=3.0,
        )

    def start_background(self) -> None:
        self.presence.start()
        self.watcher.start()

    def issue_boot_nonce(self) -> str:
        nonce = secrets.token_urlsafe(24)
        exp = time.monotonic() + BOOT_NONCE_TTL_SEC
        with self._auth_lock:
            now = time.monotonic()
            self._boot_nonces = {k: v for k, v in self._boot_nonces.items() if v > now}
            self._boot_nonces[nonce] = exp
        return nonce

    def consume_boot_nonce(self, nonce: str) -> tuple[str, str] | None:
        if not nonce or not isinstance(nonce, str):
            return None
        with self._auth_lock:
            now = time.monotonic()
            self._boot_nonces = {k: v for k, v in self._boot_nonces.items() if v > now}
            exp = self._boot_nonces.pop(nonce, None)
            if exp is None or exp <= now:
                return None
            sid = secrets.token_urlsafe(24)
            csrf = secrets.token_urlsafe(24)
            self._sessions[sid] = csrf
            return sid, csrf

    def get_csrf_for_session(self, sid: str | None) -> str | None:
        if not sid:
            return None
        with self._auth_lock:
            return self._sessions.get(sid)

    def request_shutdown(self) -> None:
        """Graceful shutdown sequence preventing SSE handler deadlocks."""
        with self._shutdown_once:
            if self._shutting_down:
                return
            self._shutting_down = True

        def _do_shutdown() -> None:
            self.presence.shutdown_event.set()
            self.presence.broadcast("shutdown", {"reason": "idle_or_signal"})
            self.watcher.stop()
            self.presence.stop()
            self.scheduler.shutdown()
            time.sleep(0.2)
            if self.server is not None:
                try:
                    self.server.shutdown()
                except Exception:
                    pass

        threading.Thread(target=_do_shutdown, name="wadehub-shutdown", daemon=True).start()

    def cleanup(self) -> None:
        self.watcher.stop()
        self.presence.stop()
        self.scheduler.shutdown()
        self.artifacts.cleanup_tmp()


def _ascii_filename(name: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", name).strip("._")
    return cleaned or "artifact"


def _make_handler(state: HubState) -> type[BaseHTTPRequestHandler]:
    allowed_hosts = {f"127.0.0.1:{state.port}", f"localhost:{state.port}"}
    allowed_origins = {f"http://127.0.0.1:{state.port}", f"http://localhost:{state.port}"}

    class HubHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence default stderr request logging; avoid leaking query params or cookies.
            return

        def _send_bytes(
            self,
            status_code: int,
            body: bytes,
            *,
            content_type: str,
            headers: dict[str, str] | None = None,
            csp: str | None = None,
        ) -> None:
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            if csp:
                self.send_header("Content-Security-Policy", csp)
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_json(
            self,
            status_code: int,
            payload: dict[str, Any],
            *,
            headers: dict[str, str] | None = None,
        ) -> None:
            # Keep-alive safety: consume any unread request body before replying, otherwise
            # the leftover bytes corrupt the next request parsed on the same connection.
            self._drain_unread_body()
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(
                status_code,
                raw,
                content_type="application/json; charset=utf-8",
                headers=headers,
            )

        def _ok(self, data: Any, *, headers: dict[str, str] | None = None) -> None:
            self._send_json(200, {"ok": True, "data": data}, headers=headers)

        def _drain_unread_body(self, max_drain: int = 65536) -> None:
            if getattr(self, "_body_consumed", False):
                return
            self._body_consumed = True
            length_raw = self.headers.get("Content-Length") or "0"
            try:
                length = int(length_raw)
            except ValueError:
                return
            if 0 < length <= max_drain:
                try:
                    self.rfile.read(length)
                except OSError:
                    pass
            elif length > max_drain:
                self.close_connection = True

        def _err(self, status_code: int, code: str, message: str) -> None:
            self._drain_unread_body()
            self._send_json(
                status_code,
                {"ok": False, "error": {"code": code, "message": message}},
                headers={"Connection": "close"},
            )
            self.close_connection = True

        def _check_host(self) -> bool:
            self._body_consumed = False
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in allowed_hosts:
                self._err(403, "FORBIDDEN_ORIGIN", "非法的 Host 请求头")
                return False
            return True

        def _check_same_origin_write(self) -> bool:
            origin = self.headers.get("Origin")
            if origin is not None and origin.strip().lower() not in allowed_origins:
                self._err(403, "FORBIDDEN_ORIGIN", "跨源请求已被拒绝")
                return False
            fetch_site = self.headers.get("Sec-Fetch-Site")
            if fetch_site is not None and fetch_site.strip().lower() != "same-origin":
                self._err(403, "FORBIDDEN_ORIGIN", "跨站请求已被拒绝")
                return False
            return True

        def _get_session_id(self) -> str | None:
            raw_cookie = self.headers.get("Cookie")
            if not raw_cookie:
                return None
            jar = cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except cookies.CookieError:
                return None
            morsel = jar.get("wadehub_sid")
            return morsel.value if morsel else None

        def _require_auth(self, *, require_csrf: bool) -> bool:
            sid = self._get_session_id()
            csrf = state.get_csrf_for_session(sid)
            if not csrf:
                self._err(401, "UNAUTHENTICATED", "会话无效或已过期，请通过 wadehub.cmd 重新打开")
                return False
            if require_csrf:
                if not self._check_same_origin_write():
                    return False
                token = self.headers.get("X-WadeHub-Token") or ""
                if not token or not hmac.compare_digest(token, csrf):
                    self._err(403, "FORBIDDEN_ORIGIN", "CSRF token 缺失或无效")
                    return False
            return True

        def _read_json_body(self, max_bytes: int = 1024 * 1024) -> dict[str, Any] | None:
            self._body_consumed = True
            length_raw = self.headers.get("Content-Length") or "0"
            try:
                length = int(length_raw)
            except ValueError:
                self._err(400, "INVALID_PARAMS", "Content-Length 非法")
                return None
            if length < 0 or length > max_bytes:
                self._err(400, "INVALID_PARAMS", "请求体体积超出限制")
                return None
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._err(400, "INVALID_PARAMS", "请求体不是有效 JSON")
                return None
            if not isinstance(parsed, dict):
                self._err(400, "INVALID_PARAMS", "请求体顶层必须是对象")
                return None
            return parsed

        def _serve_static(self, rel_path: str) -> None:
            if not rel_path or rel_path == "/":
                rel_path = "/index.html"
            clean_rel = rel_path.lstrip("/")
            if ".." in clean_rel.split("/"):
                self._err(404, "NOT_FOUND", "静态资源不存在")
                return
            base = state.paths.webui_dir.resolve()
            target = (base / clean_rel).resolve(strict=False)
            if not is_path_within(target, [base]) or not target.is_file():
                self._err(404, "NOT_FOUND", "静态资源不存在")
                return
            try:
                body = target.read_bytes()
            except OSError:
                self._err(404, "NOT_FOUND", "无法读取静态资源")
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if not ctype:
                ctype = "application/octet-stream"
            elif ctype.startswith("text/") or ctype in {"application/javascript"}:
                if "charset" not in ctype:
                    ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(200, body, content_type=ctype, csp=MAIN_CSP)

        def _handle_sse(self, query: dict[str, list[str]]) -> None:
            raw_cid = (query.get("clientId") or [""])[0]
            client_id = raw_cid if _CLIENT_ID_RE.match(raw_cid) else f"c_{secrets.token_hex(8)}"
            client = state.presence.register_sse(client_id)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                init_payload = json.dumps(
                    {
                        "clientId": client_id,
                        "clients": state.presence.active_client_count(),
                    },
                    ensure_ascii=False,
                )
                self.wfile.write(f"event: presence\ndata: {init_payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    frame = state.presence.wait_next_frame(client, timeout_sec=15.0)
                    if frame is None:
                        break
                    self.wfile.write(frame.encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                state.presence.unregister_sse(client_id, client)

        def _handle_artifact(self, art_id: str, query: dict[str, list[str]]) -> None:
            entry = state.artifacts.get(art_id)
            if entry is None:
                self._err(404, "NOT_FOUND", "产物不存在或已清理")
                return
            try:
                data = entry.path.read_bytes()
            except OSError:
                self._err(404, "NOT_FOUND", "无法读取产物文件")
                return
            force_dl = (query.get("download") or ["0"])[0] == "1"
            safe_ascii = _ascii_filename(entry.name)
            encoded_name = urllib.parse.quote(entry.name)
            headers: dict[str, str] = {}
            if force_dl:
                headers["Content-Disposition"] = (
                    f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{encoded_name}"
                )
                self._send_bytes(
                    200,
                    data,
                    content_type="application/octet-stream",
                    headers=headers,
                    csp="default-src 'none'",
                )
                return
            if entry.kind == "html":
                self._send_bytes(
                    200,
                    data,
                    content_type="text/html; charset=utf-8",
                    headers=headers,
                    csp=HTML_SANDBOX_CSP,
                )
                return
            self._send_bytes(
                200,
                data,
                content_type=entry.mime,
                headers=headers,
                csp="default-src 'none'",
            )

        def _handle_custom_view(self, tool_id: str, view_id: str) -> None:
            rec = state.registry.get_tool_record(tool_id)
            if rec is None or not rec.get("manifest"):
                self._err(404, "NOT_FOUND", "工具不存在")
                return
            manifest = rec["manifest"]
            cmd = next((c for c in manifest["commands"] if c.get("view") == view_id and c.get("expose", True)), None)
            if cmd is None or not cmd.get("view_path"):
                self._err(404, "NOT_FOUND", "自定义视图不存在")
                return
            views_root = (rec["tool_dir"] / "webui" / "views").resolve(strict=False)
            vp = (rec["tool_dir"] / cmd["view_path"]).resolve(strict=False)
            if not is_path_within(vp, [views_root]) or not vp.is_file():
                self._err(404, "NOT_FOUND", "视图脚本不存在或越界")
                return
            try:
                script_src = vp.read_text(encoding="utf-8")
            except OSError:
                self._err(500, "INTERNAL", "读取视图脚本失败")
                return
            theme_css_path = state.paths.webui_dir / "theme.css"
            theme_css = theme_css_path.read_text(encoding="utf-8") if theme_css_path.is_file() else ""
            safe_css = re.sub(r"</style", lambda _m: "<\\/style", theme_css, flags=re.IGNORECASE)
            safe_js = re.sub(r"</script", lambda _m: "<\\/script", script_src, flags=re.IGNORECASE)
            html = (
                "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<style>{safe_css}\nhtml,body{{margin:0;padding:12px;background:var(--bg-surface);color:var(--text-primary);}}</style>"
                "</head><body><div id='view-root'></div>"
                f"<script type='module'>{safe_js}</script></body></html>"
            )
            self._send_bytes(
                200,
                html.encode("utf-8"),
                content_type="text/html; charset=utf-8",
                csp=VIEW_SANDBOX_CSP,
            )

        def do_OPTIONS(self) -> None:  # noqa: N802
            # No CORS support; cross-origin preflights are rejected outright.
            self._err(403, "FORBIDDEN_ORIGIN", "不允许跨源预检请求")

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if path == "/api/ping":
                self._ok({"app": "WadeCliHub", "version": __version__})
                return

            if not path.startswith("/api/"):
                self._serve_static(path)
                return

            if not self._require_auth(require_csrf=False):
                return

            if path == "/api/session":
                csrf = state.get_csrf_for_session(self._get_session_id())
                self._ok({"token": csrf})
                return

            if path == "/api/health":
                tstats = state.scheduler.stats()
                self._ok(
                    {
                        "app": "WadeCliHub",
                        "version": __version__,
                        "clients": state.presence.active_client_count(),
                        "tasks": tstats,
                        "recent_tasks": state.scheduler.list_recent(10),
                        "settings": state.registry.get_settings(),
                    }
                )
                return

            if path == "/api/events":
                self._handle_sse(query)
                return

            if path == "/api/tools":
                include_removed = (query.get("include_removed") or ["0"])[0] == "1"
                self._ok({"tools": state.registry.list_public_tools(include_removed=include_removed)})
                return

            m_view = re.fullmatch(r"/api/tools/([a-z0-9_-]+)/view/([a-z0-9_-]+)", path)
            if m_view:
                self._handle_custom_view(m_view.group(1), m_view.group(2))
                return

            m_tool = re.fullmatch(r"/api/tools/([a-z0-9_-]+)", path)
            if m_tool:
                tool = state.registry.get_public_tool(m_tool.group(1))
                if tool is None:
                    self._err(404, "NOT_FOUND", "工具不存在")
                    return
                self._ok(tool)
                return

            m_task = re.fullmatch(r"/api/tasks/([A-Za-z0-9_-]+)", path)
            if m_task:
                try:
                    self._ok(state.scheduler.get(m_task.group(1)))
                except TaskNotFoundError:
                    self._err(404, "NOT_FOUND", "任务不存在")
                return

            if path == "/api/overlay":
                self._ok(state.registry.get_overlay())
                return

            if path == "/api/audit":
                try:
                    limit = int((query.get("limit") or ["50"])[0])
                    offset = int((query.get("offset") or ["0"])[0])
                except ValueError:
                    self._err(400, "INVALID_PARAMS", "limit/offset 必须为整数")
                    return
                res = state.audit.query_operations(
                    tool=(query.get("tool") or [None])[0] or None,
                    command=(query.get("command") or [None])[0] or None,
                    mode=(query.get("mode") or [None])[0] or None,
                    status=(query.get("status") or [None])[0] or None,
                    since=(query.get("since") or [None])[0] or None,
                    until=(query.get("until") or [None])[0] or None,
                    q=(query.get("q") or [None])[0] or None,
                    limit=limit,
                    offset=offset,
                )
                self._ok(res)
                return

            m_log = re.fullmatch(r"/api/audit/tool-logs/([a-z0-9_-]+)/([a-z0-9_-]+)", path)
            if m_log:
                tool_id, log_id = m_log.group(1), m_log.group(2)
                rec = state.registry.get_tool_record(tool_id)
                if rec is None or not rec.get("manifest"):
                    self._err(404, "NOT_FOUND", "工具不存在")
                    return
                log_def = next((lf for lf in rec["manifest"].get("log_files", []) if lf["id"] == log_id), None)
                if log_def is None:
                    self._err(404, "NOT_FOUND", "日志白名单项不存在")
                    return
                try:
                    lines = int((query.get("lines") or ["200"])[0])
                except ValueError:
                    lines = 200
                self._ok(read_tool_log_tail(log_def, max_lines=lines))
                return

            m_art = re.fullmatch(r"/api/artifacts/([A-Za-z0-9_-]+)", path)
            if m_art:
                self._handle_artifact(m_art.group(1), query)
                return

            self._err(404, "NOT_FOUND", "接口不存在")

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            path = urllib.parse.urlsplit(self.path).path

            # Single-instance internal boot nonce endpoint (never accessible from browsers)
            if path == "/api/internal/boot":
                if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
                    self._err(403, "FORBIDDEN_ORIGIN", "浏览器禁止访问内部接口")
                    return
                secret_hdr = self.headers.get("X-WadeHub-Local-Secret") or ""
                if not secret_hdr or not hmac.compare_digest(secret_hdr, state.local_secret):
                    self._err(401, "UNAUTHENTICATED", "内部密钥无效")
                    return
                self._ok({"boot": state.issue_boot_nonce()})
                return

            if path == "/api/bootstrap":
                if not self._check_same_origin_write():
                    return
                body = self._read_json_body()
                if body is None:
                    return
                issued = state.consume_boot_nonce(str(body.get("boot") or ""))
                if issued is None:
                    self._err(401, "UNAUTHENTICATED", "引导凭证无效或已过期")
                    return
                sid, csrf = issued
                cookie_val = f"wadehub_sid={sid}; HttpOnly; SameSite=Strict; Path=/"
                self._ok({"token": csrf}, headers={"Set-Cookie": cookie_val})
                return

            if not self._require_auth(require_csrf=True):
                return

            if path == "/api/heartbeat":
                body = self._read_json_body()
                if body is None:
                    return
                cid = str(body.get("clientId") or "")
                state.presence.heartbeat(cid if _CLIENT_ID_RE.match(cid) else None)
                self._ok({"clients": state.presence.active_client_count()})
                return

            if path == "/api/bye":
                body = self._read_json_body()
                if body is None:
                    return
                cid = str(body.get("clientId") or "")
                if _CLIENT_ID_RE.match(cid):
                    state.presence.bye(cid)
                self._ok({"bye": True})
                return

            if path == "/api/tools/rescan":
                body = self._read_json_body()
                if body is None:
                    return
                probe = bool(body.get("probe", True))
                tools = state.registry.rescan(probe=probe)
                state.options.invalidate_all()
                self._ok({"tools": tools})
                return

            if path == "/api/options":
                body = self._read_json_body()
                if body is None:
                    return
                tool_id = str(body.get("tool") or "")
                command_id = str(body.get("command") or "")
                param_name = body.get("param")
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                refresh = bool(body.get("refresh", False))
                rec = state.registry.get_tool_record(tool_id)
                if rec is None or not rec.get("manifest"):
                    self._err(404, "NOT_FOUND", "工具不存在")
                    return
                ov = state.registry.get_tool_overlay(tool_id)
                if ov.get("disabled"):
                    self._err(409, "TOOL_DISABLED", "该工具已被禁用")
                    return
                res = state.options.resolve(
                    tool_record=rec,
                    command_id=command_id,
                    param_name=str(param_name) if param_name else None,
                    args=args,
                    refresh=refresh,
                )
                self._ok(res)
                return

            if path == "/api/path/validate":
                body = self._read_json_body()
                if body is None:
                    return
                tool_id = str(body.get("tool") or "")
                command_id = str(body.get("command") or "")
                param_name = str(body.get("param") or "")
                raw_val = str(body.get("value") or "")
                rec = state.registry.get_tool_record(tool_id)
                if rec is None or not rec.get("manifest"):
                    self._err(404, "NOT_FOUND", "工具不存在")
                    return
                cmd = next((c for c in rec["manifest"]["commands"] if c["id"] == command_id and c.get("expose", True)), None)
                if cmd is None:
                    self._err(404, "NOT_FOUND", "命令不存在")
                    return
                pdef = next((p for p in cmd["params"] if p["name"] == param_name and not p.get("hidden")), None)
                if pdef is None or pdef["type"] != "path":
                    self._err(400, "INVALID_PARAMS", "参数不是可校验的路径参数")
                    return
                roots = list(pdef.get("path_root") or []) + state.registry.get_effective_extra_path_roots(tool_id)
                ok, msg, resolved = validate_path_value(
                    raw_val,
                    allowed_root_templates=roots,
                    must_exist=bool(pdef.get("path_must_exist", True)),
                )
                self._ok({"valid": ok, "message": msg, "resolved": resolved})
                return

            if path == "/api/run":
                self._handle_run()
                return

            m_cancel = re.fullmatch(r"/api/tasks/([A-Za-z0-9_-]+)/cancel", path)
            if m_cancel:
                try:
                    snap = state.scheduler.cancel(m_cancel.group(1))
                    self._ok(snap)
                except TaskNotFoundError:
                    self._err(404, "NOT_FOUND", "任务不存在")
                except TaskNotCancelableError as exc:
                    self._err(409, "TASK_NOT_CANCELABLE", str(exc))
                return

            self._err(404, "NOT_FOUND", "接口不存在")

        def do_PUT(self) -> None:  # noqa: N802
            if not self._check_host():
                return
            if not self._require_auth(require_csrf=True):
                return
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/overlay":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    updated = state.registry.update_overlay(body)
                except ValueError as exc:
                    self._err(400, "INVALID_PARAMS", str(exc))
                    return
                self._ok(updated)
                return
            self._err(404, "NOT_FOUND", "接口不存在")

        def _handle_run(self) -> None:
            body = self._read_json_body()
            if body is None:
                return
            tool_id = str(body.get("tool") or "")
            command_id = str(body.get("command") or "")
            phase = str(body.get("phase") or "commit")
            confirm = body.get("confirm", False)
            escalate = body.get("escalate") or []

            if phase not in {"preview", "commit"}:
                self._err(400, "INVALID_PARAMS", "phase 必须为 preview 或 commit")
                return
            if not isinstance(escalate, list) or not all(isinstance(x, str) for x in escalate):
                self._err(400, "INVALID_PARAMS", "escalate 必须为字符串数组")
                return

            rec = state.registry.get_tool_record(tool_id)
            if rec is None or not rec.get("manifest"):
                self._err(404, "NOT_FOUND", "工具不存在或清单校验失败")
                return
            ov = state.registry.get_tool_overlay(tool_id)
            if ov.get("removed"):
                self._err(404, "NOT_FOUND", "工具已移除")
                return
            if ov.get("disabled"):
                self._err(409, "TOOL_DISABLED", "工具已禁用，请先在工具管理中启用")
                return

            cmd_def = next((c for c in rec["manifest"]["commands"] if c["id"] == command_id), None)
            if cmd_def is None or not cmd_def.get("expose", True):
                self._err(404, "NOT_FOUND", "命令不存在或未开放")
                return
            if cmd_def["mode"] == "unverified":
                self._err(400, "INVALID_PARAMS", "该命令处于待标注 (unverified) 状态，禁止执行")
                return

            if phase == "preview":
                if not cmd_def.get("previewable", False):
                    self._err(400, "INVALID_PARAMS", "该命令不支持预演 (previewable=false)")
                    return
                escalate = []
            else:
                if cmd_def.get("confirm") and confirm is not True:
                    self._err(400, "INVALID_PARAMS", "执行写/危险操作必须先经确认 (confirm=true)")
                    return
                allowed_esc = {e["flag"] for e in cmd_def.get("escalations", [])}
                for flag in escalate:
                    if flag not in allowed_esc:
                        self._err(409, "ESCALATION_NOT_ALLOWED", f"不允许的升级旗标: {flag}")
                        return

            try:
                norm_params = validate_and_normalize_params(
                    cmd_def,
                    body.get("params"),
                    extra_path_roots=state.registry.get_effective_extra_path_roots(tool_id),
                )
            except ParamValidationError as exc:
                self._err(400, "INVALID_PARAMS", str(exc))
                return

            settings = state.registry.get_settings()
            effective_art_dirs = state.registry.get_effective_artifact_dirs(tool_id)
            try:
                task = state.scheduler.submit(
                    tool_record=rec,
                    command_def=cmd_def,
                    normalized_params=norm_params,
                    phase=phase,
                    escalate=escalate,
                    effective_artifact_dirs=effective_art_dirs,
                    settings=settings,
                )
            except QueueFullError as exc:
                self._err(429, "QUEUE_FULL", str(exc))
                return

            sync_wait_sec = float(settings.get("sync_wait_ms", 2000)) / 1000.0
            waited = state.scheduler.wait_for(task.id, timeout_sec=sync_wait_sec)
            if waited["completed"] and waited["result"] is not None:
                self._ok(waited["result"])
            else:
                t = waited["task"]
                self._ok(
                    {
                        "task_id": t["task_id"],
                        "status": t["status"],
                        "queue_position": t["queue_position"],
                        "cancelable": t["cancelable"],
                        "elapsed_ms": t["elapsed_ms"],
                    }
                )

    return HubHandler


class HubHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(
    *,
    paths: HubPaths,
    port: int,
    local_secret: str,
    probe_cli_help: bool = False,
    disable_watchdog: bool = False,
) -> tuple[HubHTTPServer, HubState]:
    """Create loopback ThreadingHTTPServer bound strictly to 127.0.0.1."""
    state = HubState(
        paths=paths,
        port=port,
        local_secret=local_secret,
        probe_cli_help=probe_cli_help,
        disable_watchdog=disable_watchdog,
    )
    handler = _make_handler(state)
    httpd = HubHTTPServer(("127.0.0.1", port), handler)
    actual_port = int(httpd.server_address[1])
    if actual_port != port:
        state.port = actual_port
        httpd.RequestHandlerClass = _make_handler(state)
    state.server = httpd
    return httpd, state
