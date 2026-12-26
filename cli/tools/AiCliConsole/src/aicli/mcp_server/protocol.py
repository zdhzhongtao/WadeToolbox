"""Zero-dependency MCP stdio JSON-RPC 2.0 server transport.

Supports automatic sniffing and symmetric replies for both:
  - NDJSON (newline-delimited JSON, standard MCP stdio 2024-11-05+)
  - Content-Length framed JSON-RPC messages (LSP-style)

CRITICAL: stdout carries ONLY protocol frames. All diagnostic logs go to stderr and `mcp_memory.log`.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable

from .. import __version__
from ..chat.redact import redact_chat_text

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603

MAX_FRAME_BYTES = 16 * 1024 * 1024

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


class McpLogger:
    """Writes concise, redacted operational logs to stderr and a local log file (never stdout)."""

    def __init__(self, log_path: Path | None = None, stderr_stream: Any | None = None) -> None:
        self.log_path = log_path
        self.stderr_stream = stderr_stream if stderr_stream is not None else sys.stderr

    def log(self, message: str) -> None:
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        safe = redact_chat_text(message, enabled=True).replace("\r", " ").replace("\n", " ")
        line = f"[{ts}] {safe}\n"
        try:
            if self.stderr_stream is not None:
                self.stderr_stream.write(line)
                self.stderr_stream.flush()
        except Exception:
            pass
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except Exception:
                pass


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, data: Any | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def read_frame(stdin_buf: BinaryIO, detected_mode: str | None) -> tuple[bytes | None, str | None, str | None]:
    """Read one JSON-RPC message frame from a binary stream.

    Returns `(payload_bytes, frame_mode, error_message)`.
    When EOF is reached cleanly, returns `(None, detected_mode, None)`.
    """
    while True:
        first_line = stdin_buf.readline()
        if not first_line:
            return None, detected_mode, None
        stripped = first_line.strip()
        if not stripped:
            continue

        # Sniff header-based framing (`Content-Length: N`)
        low = stripped.lower()
        is_header = low.startswith(b"content-length:") or (
            detected_mode == "content-length" and b":" in stripped and not stripped.startswith(b"{")
        )
        if not is_header and not stripped.startswith(b"{") and not stripped.startswith(b"[") and b":" in stripped:
            # Handle optional header before Content-Length
            key_part = stripped.split(b":", 1)[0].strip().lower()
            if key_part in (b"content-type", b"content-length"):
                is_header = True

        if is_header:
            headers: dict[str, str] = {}
            line = first_line
            while True:
                h_stripped = line.strip()
                if not h_stripped:
                    break
                if b":" in h_stripped:
                    k, v = h_stripped.split(b":", 1)
                    headers[k.decode("ascii", errors="replace").strip().lower()] = v.decode(
                        "ascii", errors="replace"
                    ).strip()
                line = stdin_buf.readline()
                if not line:
                    return None, "content-length", "unexpected EOF while reading Content-Length headers"
            raw_len = headers.get("content-length")
            if raw_len is None:
                return None, "content-length", "missing Content-Length header"
            try:
                length = int(raw_len)
            except ValueError:
                return None, "content-length", f"invalid Content-Length value: {raw_len!r}"
            if length < 0:
                return None, "content-length", f"negative Content-Length value: {length}"
            if length > MAX_FRAME_BYTES:
                return None, "content-length", f"Content-Length exceeds limit ({MAX_FRAME_BYTES}): {length}"
            payload = stdin_buf.read(length)
            if len(payload) < length:
                return None, "content-length", "unexpected EOF while reading framed body"
            return payload, "content-length", None

        return stripped, "ndjson", None


def write_frame(stdout_buf: BinaryIO, payload_obj: dict[str, Any], frame_mode: str) -> None:
    """Serialize `payload_obj` and write it to `stdout_buf` using `frame_mode`."""
    raw = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if frame_mode == "content-length":
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stdout_buf.write(header + raw)
    else:
        stdout_buf.write(raw + b"\n")
    stdout_buf.flush()


class McpStdioServer:
    """Minimal, spec-compliant MCP stdio JSON-RPC 2.0 server."""

    def __init__(
        self,
        *,
        server_name: str = "aicli-memory",
        server_version: str = __version__,
        tools: list[dict[str, Any]],
        handlers: dict[str, ToolHandler],
        logger: McpLogger | None = None,
    ) -> None:
        self.server_name = server_name
        self.server_version = server_version
        self.tools = tools
        self.handlers = handlers
        self.logger = logger or McpLogger()
        self.initialized = False
        self.negotiated_version = DEFAULT_PROTOCOL_VERSION

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        """Process a single decoded JSON-RPC message. Returns response dict or None for notifications."""
        if not isinstance(msg, dict):
            return _jsonrpc_error(None, ERR_INVALID_REQUEST, "Invalid Request: expected JSON object")
        if msg.get("jsonrpc") != "2.0":
            return _jsonrpc_error(msg.get("id"), ERR_INVALID_REQUEST, "Invalid Request: jsonrpc must be '2.0'")

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            return _jsonrpc_error(msg.get("id"), ERR_INVALID_REQUEST, "Invalid Request: missing method")

        has_id = "id" in msg
        req_id = msg.get("id")
        params = msg.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            if not has_id:
                return None
            return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Invalid params: expected object")

        # Notifications (no id) NEVER receive a response
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
                self.logger.log("mcp notifications/initialized")
            else:
                self.logger.log(f"mcp notification ignored method={method}")
            return None

        t0 = time.monotonic()
        if method == "initialize":
            requested = str(params.get("protocolVersion") or "").strip()
            if requested in SUPPORTED_PROTOCOL_VERSIONS:
                self.negotiated_version = requested
            else:
                self.negotiated_version = DEFAULT_PROTOCOL_VERSION
            self.logger.log(
                f"mcp initialize requested={requested or '-'} negotiated={self.negotiated_version}"
            )
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": self.negotiated_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": self.server_name,
                        "version": self.server_version,
                    },
                },
            )

        if method == "ping":
            self.logger.log("mcp ping ok")
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            self.logger.log(f"mcp tools/list count={len(self.tools)}")
            return _jsonrpc_result(req_id, {"tools": self.tools})

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name:
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Missing tool name")
            handler = self.handlers.get(tool_name)
            if handler is None:
                self.logger.log(f"mcp tools/call unknown tool={tool_name}")
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, f"Unknown tool: {tool_name}")
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            elif not isinstance(arguments, dict):
                return _jsonrpc_error(req_id, ERR_INVALID_PARAMS, "Tool arguments must be an object")
            try:
                result = handler(arguments)
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                is_err = bool(result.get("isError", False))
                self.logger.log(
                    f"mcp tools/call tool={tool_name} isError={is_err} ms={elapsed_ms}"
                )
                return _jsonrpc_result(req_id, result)
            except Exception as exc:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                self.logger.log(
                    f"mcp tools/call tool={tool_name} exception={type(exc).__name__}: {exc} ms={elapsed_ms}"
                )
                return _jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": redact_chat_text(str(exc), enabled=True)}],
                        "isError": True,
                    },
                )

        self.logger.log(f"mcp unknown method={method}")
        return _jsonrpc_error(req_id, ERR_METHOD_NOT_FOUND, f"Method not found: {method}")

    def serve(
        self,
        stdin_buf: BinaryIO | None = None,
        stdout_buf: BinaryIO | None = None,
    ) -> int:
        in_stream = stdin_buf if stdin_buf is not None else sys.stdin.buffer
        out_stream = stdout_buf if stdout_buf is not None else sys.stdout.buffer
        frame_mode: str | None = None
        self.logger.log(
            f"mcp server started name={self.server_name} version={self.server_version} tools={len(self.tools)}"
        )
        while True:
            payload, new_mode, read_err = read_frame(in_stream, frame_mode)
            if new_mode is not None:
                frame_mode = new_mode
            if read_err is not None:
                self.logger.log(f"mcp read_frame error: {read_err}")
                resp = _jsonrpc_error(None, ERR_PARSE, f"Parse error: {read_err}")
                try:
                    write_frame(out_stream, resp, frame_mode or "ndjson")
                except (BrokenPipeError, OSError):
                    break
                if "EOF" in read_err or "exceeds limit" in read_err:
                    break
                continue
            if payload is None:
                break
            try:
                msg = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self.logger.log(f"mcp invalid json: {exc}")
                resp = _jsonrpc_error(None, ERR_PARSE, f"Parse error: {exc}")
                try:
                    write_frame(out_stream, resp, frame_mode or "ndjson")
                except (BrokenPipeError, OSError):
                    break
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                try:
                    write_frame(out_stream, resp, frame_mode or "ndjson")
                except (BrokenPipeError, OSError):
                    self.logger.log("mcp stdout closed by client")
                    break
        self.logger.log("mcp server stopped")
        return 0
