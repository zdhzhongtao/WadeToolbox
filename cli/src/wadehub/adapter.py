"""Output adapter, ResultStatus precedence rules, escalation detection, and artifact registration."""

from __future__ import annotations

import json
from typing import Any

from .artifacts import ArtifactRegistry
from .audit import mask_argv, now_iso, redact_text
from .config import STDERR_MAX_BYTES, STDOUT_EXCERPT_MAX_BYTES, get_by_dot_path, has_dot_path
from .dispatcher import SubprocessOutcome

_DEFAULT_OK_STATUSES = {"applied", "restored", "ok", "imported", "trashed_pending"}
_DEFAULT_BADGE_STATUSES = {"dry_run", "preview", "planned", "noop", "skipped_all", "unchanged", "empty"}
_DEFAULT_FAILED_STATUSES = {"failed", "failed_and_rolled_back", "rollback_partial"}
_DEFAULT_WARNING_STATUSES = {"warning"}


def _quote_arg(arg: str) -> str:
    if arg == "" or any(ch.isspace() or ch in "\"'`$&|<>()^;," for ch in arg):
        escaped = arg.replace('"', '\\"')
        return f'"{escaped}"'
    return arg


def format_command_line(argv: list[str] | None, command_def: dict[str, Any] | None = None) -> str:
    """Render a redacted, copy-ready command line from the real argv that was executed."""
    safe = mask_argv(argv, command_def)
    if not safe:
        return ""
    return " ".join(_quote_arg(a) for a in safe)


def _redact_argv(argv: list[str] | None, command_def: dict[str, Any] | None = None) -> list[str]:
    return mask_argv(argv, command_def)


def _truncate_utf8(text: str, max_bytes: int, *, keep_tail: bool = False) -> tuple[str, bool]:
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text, False
    if keep_tail:
        sliced = encoded[-max_bytes:].decode("utf-8", errors="ignore")
    else:
        sliced = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return sliced, True


def _try_parse_json(text: str) -> tuple[bool, Any]:
    stripped = text.strip()
    if not stripped:
        return False, None
    try:
        return True, json.loads(stripped)
    except json.JSONDecodeError:
        return False, None


def _build_escalation_search_text(stderr_text: str, data: Any) -> str:
    parts: list[str] = []
    if stderr_text:
        parts.append(stderr_text)
    if isinstance(data, dict):
        for key in ("error", "message"):
            val = data.get(key)
            if isinstance(val, str) and val:
                parts.append(val)
        errs = data.get("errors")
        if isinstance(errs, list):
            for item in errs:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    parts.append(json.dumps(item, ensure_ascii=False))
        elif isinstance(errs, str):
            parts.append(errs)
    return "\n".join(parts)


def detect_escalations(
    *,
    command_def: dict[str, Any],
    phase: str,
    status: str,
    data: Any,
    stderr_text: str,
) -> list[dict[str, str]]:
    """Return escalation rules triggered by preview JSON flags or failure error messages."""
    rules = command_def.get("escalations") or []
    if not rules:
        return []
    matched: list[dict[str, str]] = []
    if phase == "preview" and status == "ok" and isinstance(data, dict):
        for esc in rules:
            when_path = esc.get("when_result_path")
            if when_path and bool(get_by_dot_path(data, when_path)):
                matched.append({"flag": esc["flag"], "label": esc["label"], "reason": "preview"})
    if status == "failed":
        hay = _build_escalation_search_text(stderr_text, data)
        if hay:
            for esc in rules:
                needle = esc.get("error_match")
                if needle and needle in hay:
                    if not any(m["flag"] == esc["flag"] for m in matched):
                        matched.append({"flag": esc["flag"], "label": esc["label"], "reason": "error"})
    return matched


def adapt_result(
    *,
    task_id: str,
    tool_id: str,
    command_def: dict[str, Any],
    phase: str,
    outcome: SubprocessOutcome,
    artifact_registry: ArtifactRegistry,
    effective_artifact_dirs: list[str],
    raw_artifact_id: str | None = None,
) -> dict[str, Any]:
    """Convert SubprocessOutcome into canonical ExecutionResult dict per Section 6.2."""
    stdout_text = outcome.stdout_bytes.decode("utf-8", errors="replace")
    stderr_raw = outcome.stderr_bytes.decode("utf-8", errors="replace")
    safe_stderr_full = redact_text(stderr_raw)
    stderr_out, stderr_trunc = _truncate_utf8(safe_stderr_full, STDERR_MAX_BYTES, keep_tail=True)

    output_mode = command_def.get("output", "json")
    result_cfg = command_def.get("result") or {}
    warning_exit_codes = set(result_cfg.get("warning_exit_codes") or [])
    ok_path = result_cfg.get("ok_path")
    false_ok_status = result_cfg.get("false_ok_status") or "failed"
    status_path = result_cfg.get("status_path")
    status_map = result_cfg.get("status_map") or {}

    kind = "text"
    data: Any = None
    parse_error: str | None = None
    status = "ok"
    status_badge: str | None = None

    if outcome.timed_out:
        status = "timeout"
        if output_mode == "json":
            ok_j, parsed = _try_parse_json(stdout_text)
            if ok_j:
                kind, data = "json", parsed
    elif outcome.canceled:
        status = "canceled"
    else:
        exit_code = outcome.exit_code
        is_json, parsed = (_try_parse_json(stdout_text) if output_mode == "json" else (False, None))
        if is_json:
            kind = "json"
            data = parsed

        # Rule 2: warning_exit_codes
        if exit_code is not None and exit_code in warning_exit_codes:
            status = "warning"
            if output_mode == "json" and not is_json:
                kind = "text"
        # Rule 3: exit_code != 0 -> failed; preserve stderr without JSON parse error masking it
        elif exit_code != 0:
            status = "failed"
            if not is_json:
                kind = "text"
        # Rule 4: exit_code == 0 and preview phase -> ok with preview badge
        elif phase == "preview":
            status = "ok"
            status_badge = "preview"
            if output_mode == "json" and not is_json:
                kind = "text"
                parse_error = "命令声明输出 JSON，但预览输出无法解析为有效 JSON"
        # Rule 5: exit_code == 0 and output == json
        elif output_mode == "json":
            if outcome.overflowed or not is_json:
                kind = "text"
                status = "failed"
                parse_error = (
                    "输出超过 16 MB 内存解析上限，完整内容已转存为临时产物"
                    if outcome.overflowed
                    else "命令退出码为 0，但 stdout 不是有效 JSON"
                )
            elif isinstance(parsed, list):
                # Top-level JSON arrays always succeed without ok/status probing
                status = "ok"
            elif isinstance(parsed, dict):
                resolved_by_ok = False
                if ok_path:
                    if has_dot_path(parsed, ok_path) and get_by_dot_path(parsed, ok_path) is False:
                        status = false_ok_status
                        resolved_by_ok = True
                elif isinstance(parsed.get("ok"), bool) and parsed["ok"] is False:
                    status = false_ok_status
                    resolved_by_ok = True

                if not resolved_by_ok and status_path:
                    raw_status = get_by_dot_path(parsed, status_path)
                    if isinstance(raw_status, str):
                        if raw_status in status_map:
                            status = status_map[raw_status]
                            if raw_status in _DEFAULT_BADGE_STATUSES:
                                status_badge = raw_status
                        elif raw_status in _DEFAULT_OK_STATUSES:
                            status = "ok"
                        elif raw_status in _DEFAULT_BADGE_STATUSES:
                            status = "ok"
                            status_badge = raw_status
                        elif raw_status in _DEFAULT_FAILED_STATUSES:
                            status = "failed"
                        elif raw_status in _DEFAULT_WARNING_STATUSES:
                            status = "warning"
            else:
                status = "ok"
        # Rule 6: exit_code == 0 and output == text
        else:
            kind = "text"
            status = "ok"

    # Build human-friendly excerpt
    safe_stdout = redact_text(stdout_text)
    if kind == "json" and isinstance(data, dict):
        msg = data.get("message") or data.get("error") or ""
        if isinstance(msg, str) and msg.strip():
            stdout_excerpt, excerpt_trunc = _truncate_utf8(redact_text(msg.strip()), STDOUT_EXCERPT_MAX_BYTES)
        else:
            compact = json.dumps(data, ensure_ascii=False)
            stdout_excerpt, excerpt_trunc = _truncate_utf8(redact_text(compact), STDOUT_EXCERPT_MAX_BYTES)
    elif parse_error:
        stdout_excerpt = parse_error
        excerpt_trunc = False
    else:
        stdout_excerpt, excerpt_trunc = _truncate_utf8(safe_stdout, STDOUT_EXCERPT_MAX_BYTES)

    # Register allowlisted artifacts from JSON result paths
    artifacts_out: list[dict[str, Any]] = []
    if kind == "json" and isinstance(data, dict):
        for art_decl in command_def.get("artifacts", []):
            raw_path = get_by_dot_path(data, art_decl["path"])
            if isinstance(raw_path, str) and raw_path:
                entry = artifact_registry.register_file(
                    raw_path,
                    label=art_decl.get("label") or art_decl["path"],
                    allowed_dirs=effective_artifact_dirs,
                )
                if entry is not None:
                    artifacts_out.append(entry.to_public_dict())

    available_escalations = detect_escalations(
        command_def=command_def,
        phase=phase,
        status=status,
        data=data,
        stderr_text=safe_stderr_full,
    )

    if kind == "text" and stdout_text and not data:
        # Expose bounded redacted text payload for text-mode rendering
        text_display, text_trunc = _truncate_utf8(safe_stdout, 256 * 1024)
        excerpt_trunc = excerpt_trunc or text_trunc
        data = text_display

    return {
        "task_id": task_id,
        "tool": tool_id,
        "command": command_def["id"],
        "phase": phase,
        "status": status,
        "status_badge": status_badge,
        "exit_code": outcome.exit_code,
        "duration_ms": outcome.duration_ms,
        "kind": kind,
        "data": data,
        "argv": _redact_argv(outcome.argv, command_def),
        "command_line": format_command_line(outcome.argv, command_def),
        "artifacts": artifacts_out,
        "available_escalations": available_escalations,
        "stdout_excerpt": stdout_excerpt,
        "stderr": stderr_out,
        "truncated": bool(outcome.overflowed or stderr_trunc or excerpt_trunc),
        "raw_artifact_id": raw_artifact_id,
        "finished_at": now_iso(),
    }
