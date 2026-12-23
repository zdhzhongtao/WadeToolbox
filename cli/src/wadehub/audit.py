"""Audit logging, redaction, retention pruning, and read-only CLI log tail viewer."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import atomic_write_text, expand_path_template

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{6,}"), r"\1<masked>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "sk-<masked>"),
    (re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|password|passwd|secret|x-wadehub-token|x-wadehub-local-secret)\s*[:=]\s*['\"]?)([^'\"\s,&;]{4,})"), r"\1<masked>"),
    (re.compile(r"(?i)(Cookie:\s*)([^\r\n]+)"), r"\1<masked>"),
]

_SENSITIVE_KEY_RE = re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token|cookie|credential)")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def redact_text(text: str) -> str:
    """Mask common bearer tokens, API keys, passwords, and Hub session secrets."""
    if not text:
        return ""
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def mask_argv(argv: list[str] | None, command_def: dict[str, Any] | None = None) -> list[str]:
    """Return a copy of argv with values of `sensitive: true` flags and secret patterns masked."""
    if not argv:
        return []
    sensitive_flags: set[str] = set()
    if isinstance(command_def, dict):
        for p in command_def.get("params", []) or []:
            if isinstance(p, dict) and p.get("sensitive") and isinstance(p.get("flag"), str) and p["flag"]:
                sensitive_flags.add(p["flag"])
    out: list[str] = []
    skip_next = False
    for raw in argv:
        s = str(raw)
        if skip_next:
            out.append("<masked>")
            skip_next = False
            continue
        if s in sensitive_flags:
            out.append(s)
            skip_next = True
            continue
        matched_eq = next((f for f in sensitive_flags if s.startswith(f + "=")), None)
        if matched_eq is not None:
            out.append(f"{matched_eq}=<masked>")
            continue
        out.append(redact_text(s))
    return out


def mask_params(params: dict[str, Any], command_def: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of params with sensitive fields masked."""
    sensitive_names = {p["name"] for p in command_def.get("params", []) if p.get("sensitive")}
    out: dict[str, Any] = {}
    for k, v in params.items():
        if k in sensitive_names or _SENSITIVE_KEY_RE.search(k):
            out[k] = "<masked>"
        elif isinstance(v, str):
            out[k] = redact_text(v)
        elif isinstance(v, list):
            out[k] = [redact_text(item) if isinstance(item, str) else item for item in v]
        else:
            out[k] = v
    return out


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


class AuditLogger:
    """Thread-safe JSONL audit and task-event logger with retention rotation."""

    def __init__(self, operations_path: Path, tasks_path: Path) -> None:
        self.operations_path = operations_path
        self.tasks_path = tasks_path
        self._lock = threading.Lock()
        self._write_count = 0

    def _append_jsonl(self, path: Path, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")

    def log_operation(
        self,
        *,
        tool: str,
        command: str,
        phase: str,
        params: dict[str, Any],
        command_def: dict[str, Any],
        escalate: list[str],
        mode: str,
        exit_code: int | None,
        status: str,
        duration_ms: int,
        artifacts: list[dict[str, Any]],
        task_id: str,
        stderr: str = "",
        stdout_excerpt: str = "",
        source: str = "web",
        retention_days: int = 90,
        max_entries: int = 10000,
        argv: list[str] | None = None,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "ts": now_iso(),
            "tool": tool,
            "command": command,
            "phase": phase,
            "params": mask_params(params, command_def),
            "escalate": list(escalate),
            "mode": mode,
            "exit_code": exit_code,
            "status": status,
            "duration_ms": duration_ms,
            "artifacts": [a.get("id") for a in artifacts if isinstance(a, dict) and a.get("id")],
            "stdout_excerpt": redact_text(stdout_excerpt)[:500],
            "stderr": redact_text(stderr)[:1000],
            "source": source,
            "task_id": task_id,
        }
        if argv is not None:
            safe_argv = mask_argv(argv, command_def)
            record["argv"] = safe_argv
            record["command_line"] = " ".join(safe_argv)
        with self._lock:
            self._append_jsonl(self.operations_path, record)
            self._write_count += 1
            if self._write_count % 200 == 0:
                self._prune_file_locked(self.operations_path, retention_days, max_entries)
        return record

    def log_task_event(
        self,
        *,
        event: str,
        task_id: str,
        tool: str,
        command: str,
        phase: str,
        status: str,
        detail: str = "",
        retention_days: int = 90,
        max_entries: int = 10000,
    ) -> None:
        record = {
            "ts": now_iso(),
            "event": event,
            "task_id": task_id,
            "tool": tool,
            "command": command,
            "phase": phase,
            "status": status,
            "detail": redact_text(detail)[:300],
        }
        with self._lock:
            self._append_jsonl(self.tasks_path, record)
            if self._write_count % 200 == 0:
                self._prune_file_locked(self.tasks_path, retention_days, max_entries)

    def prune(self, *, retention_days: int = 90, max_entries: int = 10000) -> dict[str, int]:
        with self._lock:
            ops_kept = self._prune_file_locked(self.operations_path, retention_days, max_entries)
            tasks_kept = self._prune_file_locked(self.tasks_path, retention_days, max_entries)
        return {"operations_kept": ops_kept, "tasks_kept": tasks_kept}

    def _prune_file_locked(self, path: Path, retention_days: int, max_entries: int) -> int:
        if not path.is_file():
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))
        kept: list[str] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return 0
        for line in lines:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            dt = _parse_iso_dt(rec.get("ts"))
            if dt is not None and dt < cutoff:
                continue
            kept.append(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
        if len(kept) > max(1, max_entries):
            kept = kept[-max(1, max_entries) :]
        if len(kept) != len(lines):
            content = ("\n".join(kept) + "\n") if kept else ""
            atomic_write_text(path, content)
        return len(kept)

    def query_operations(
        self,
        *,
        tool: str | None = None,
        command: str | None = None,
        mode: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        since_dt = _parse_iso_dt(since)
        until_dt = _parse_iso_dt(until)
        q_norm = q.strip().lower() if q else ""

        records: list[dict[str, Any]] = []
        with self._lock:
            if not self.operations_path.is_file():
                return {"items": [], "total": 0, "limit": limit, "offset": offset}
            try:
                lines = self.operations_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return {"items": [], "total": 0, "limit": limit, "offset": offset}

        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if tool and rec.get("tool") != tool:
                continue
            if command and rec.get("command") != command:
                continue
            if mode and rec.get("mode") != mode:
                continue
            if status and rec.get("status") != status:
                continue
            rec_dt = _parse_iso_dt(rec.get("ts"))
            if since_dt and (rec_dt is None or rec_dt < since_dt):
                continue
            if until_dt and (rec_dt is None or rec_dt > until_dt):
                continue
            if q_norm:
                hay = json.dumps(rec, ensure_ascii=False).lower()
                if q_norm not in hay:
                    continue
            records.append(rec)

        total = len(records)
        return {
            "items": records[offset : offset + limit],
            "total": total,
            "limit": limit,
            "offset": offset,
        }


def read_tool_log_tail(log_def: dict[str, Any], *, max_lines: int = 200, max_bytes: int = 256 * 1024) -> dict[str, Any]:
    """Read-only tail viewer for a manifest-allowlisted CLI log file."""
    max_lines = max(1, min(int(max_lines), 1000))
    path = expand_path_template(log_def["path"])
    fmt = log_def.get("format", "text")
    base: dict[str, Any] = {
        "id": log_def["id"],
        "label": log_def["label"],
        "format": fmt,
        "exists": False,
        "size": 0,
        "updated_at": None,
        "lines": [],
        "entries": [],
        "truncated": False,
    }
    if not path.is_file():
        return base

    try:
        st = os.stat(path)
        size = st.st_size
        base["exists"] = True
        base["size"] = size
        base["updated_at"] = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
                raw = handle.read()
                base["truncated"] = True
                # Skip partial first line when seeking into the middle of a file
                nl = raw.find(b"\n")
                if nl != -1:
                    raw = raw[nl + 1 :]
            else:
                raw = handle.read()
    except OSError as exc:
        base["error"] = str(exc)
        return base

    text = raw.decode("utf-8", errors="replace")
    raw_lines = text.splitlines()
    if len(raw_lines) > max_lines:
        raw_lines = raw_lines[-max_lines:]
        base["truncated"] = True

    safe_lines = [redact_text(line) for line in raw_lines]
    base["lines"] = safe_lines
    if fmt == "jsonl":
        entries: list[Any] = []
        for line in reversed(safe_lines):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                entries.append({"raw": line})
        base["entries"] = entries
    return base
