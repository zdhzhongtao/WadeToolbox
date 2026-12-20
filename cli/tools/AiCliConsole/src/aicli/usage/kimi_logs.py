"""Incremental parser for Kimi Code `wire.jsonl` logs.

Reads `usage.record` events (`inputOther`, `output`, `inputCacheRead`, `inputCacheCreation`).
Reads ONLY `id` and `cwd` from the sibling session `state.json` — never `lastPrompt` or `title`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from . import (
    ParseResult,
    UsageEvent,
    parse_epoch_ms,
    resolve_project,
    safe_nonneg_int,
    trailing_line_is_complete_json,
)


def _read_session_meta(wire_path: Path) -> tuple[str, str]:
    """Return `(session_id, cwd)` reading ONLY non-content fields from `state.json`."""
    fallback_session = wire_path.stem
    agent_dir = wire_path.parent
    agents_dir = agent_dir.parent
    if agents_dir.name == "agents":
        session_dir = agents_dir.parent
        fallback_session = session_dir.name
        state_file = session_dir / "state.json"
        if state_file.exists():
            try:
                raw = json.loads(state_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict):
                    sid = str(raw.get("id") or fallback_session)
                    cwd = str(raw.get("cwd") or "")
                    return sid, cwd
            except Exception:
                pass
    return fallback_session, ""


def parse_kimi_file(
    path: Path,
    start_offset: int = 0,
    prev_state: Mapping[str, Any] | None = None,
    project_prefixes: Mapping[str, str] | None = None,
) -> ParseResult:
    state = dict(prev_state or {})
    if "session_id" in state and "cwd" in state and state["cwd"]:
        session_id = str(state["session_id"])
        cwd = str(state["cwd"])
    else:
        session_id, cwd = _read_session_meta(path)
        state["session_id"] = session_id
        state["cwd"] = cwd

    default_agent = path.parent.name if path.parent.parent.name == "agents" else "main"
    project = resolve_project(cwd, project_prefixes)
    events: list[UsageEvent] = []
    unrecognized = 0
    offset = start_offset
    source_str = str(path)

    with path.open("rb") as fh:
        fh.seek(start_offset)
        while True:
            pos_before = fh.tell()
            raw_line = fh.readline()
            if not raw_line:
                break
            if not raw_line.endswith(b"\n"):
                if trailing_line_is_complete_json(raw_line):
                    offset = fh.tell()
                else:
                    offset = pos_before
                    break
            else:
                offset = fh.tell()
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                unrecognized += 1
                continue
            if not isinstance(obj, dict):
                unrecognized += 1
                continue

            if obj.get("type") != "usage.record":
                continue

            usage = obj.get("usage")
            if not isinstance(usage, dict):
                unrecognized += 1
                continue

            in_other = safe_nonneg_int(usage.get("inputOther"))
            out_tok = safe_nonneg_int(usage.get("output"))
            cr_tok = safe_nonneg_int(usage.get("inputCacheRead"))
            cw_tok = safe_nonneg_int(usage.get("inputCacheCreation"))
            if None in (in_other, out_tok, cr_tok, cw_tok):
                unrecognized += 1
                continue
            assert in_other is not None and out_tok is not None and cr_tok is not None and cw_tok is not None

            ts_pair = parse_epoch_ms(obj.get("time"))
            if ts_pair is None:
                unrecognized += 1
                continue
            ts_utc, local_date = ts_pair

            agent_id = str(obj.get("agentId") or default_agent)
            # usageScope: observed real Kimi logs (188 sessions) contain both `turn` and
            # `session` records; every `usage.record` is the usage of ONE API call (session-scope
            # records are single-call values, not cumulative session totals), so both are additive
            # and summed. `scope` is still recorded in the event id to keep identities distinct.
            scope = str(obj.get("usageScope") or "turn")
            model = str(obj.get("model") or "unknown")
            raw_time = int(obj["time"])
            # Content-based id (no byte offset): log rewrite/rotation no longer breaks dedup.
            event_id = (
                f"{agent_id}:{raw_time}:{scope}:{model}:"
                f"{in_other}:{out_tok}:{cr_tok}:{cw_tok}"
            )

            events.append(
                UsageEvent(
                    tool="kimi",
                    session_id=session_id,
                    event_id=event_id,
                    agent_id=agent_id,
                    model=model,
                    ts_utc=ts_utc,
                    local_date=local_date,
                    cwd=cwd,
                    project=project,
                    input_tokens=in_other,
                    output_tokens=out_tok,
                    cache_read_tokens=cr_tok,
                    cache_write_tokens=cw_tok,
                    source_file=source_str,
                )
            )

    return ParseResult(
        events=events,
        new_offset=offset,
        unrecognized_lines=unrecognized,
        state=state,
    )
