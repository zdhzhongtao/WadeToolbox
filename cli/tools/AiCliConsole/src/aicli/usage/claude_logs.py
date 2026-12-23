"""Incremental parser for Claude Code session jsonl logs.

Privacy guarantee: never reads or stores prompt/reply content, thinking blocks,
tool inputs, `last-prompt`, or `ai-title`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from . import (
    ParseResult,
    UsageEvent,
    parse_iso_timestamp,
    resolve_project,
    safe_nonneg_int,
    trailing_line_is_complete_json,
)


def parse_claude_file(
    path: Path,
    start_offset: int = 0,
    prev_state: Mapping[str, Any] | None = None,
    project_prefixes: Mapping[str, str] | None = None,
) -> ParseResult:
    state = dict(prev_state or {})
    # Session cwd is sticky: many assistant lines omit `cwd` after the first one.
    last_cwd = str(state.get("cwd") or "")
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
                # Accept a trailing complete JSON record; leave a partial line for the next run.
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

            # Session cwd often appears on the initial `user` line before any assistant record;
            # read only the non-content `cwd` field so assistant lines omitting it still map cleanly.
            line_cwd = obj.get("cwd")
            if isinstance(line_cwd, str) and line_cwd:
                last_cwd = line_cwd

            if obj.get("type") != "assistant":
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict) or "usage" not in msg:
                continue

            usage = msg.get("usage")
            if not isinstance(usage, dict):
                unrecognized += 1
                continue

            in_tok = safe_nonneg_int(usage.get("input_tokens"))
            out_tok = safe_nonneg_int(usage.get("output_tokens"))
            cr_tok = safe_nonneg_int(usage.get("cache_read_input_tokens"))
            cw_tok = safe_nonneg_int(usage.get("cache_creation_input_tokens"))
            if None in (in_tok, out_tok, cr_tok, cw_tok):
                unrecognized += 1
                continue
            assert in_tok is not None and out_tok is not None and cr_tok is not None and cw_tok is not None

            # Skip zero-token synthetic API error entries cleanly
            if obj.get("isApiErrorMessage") and (in_tok + out_tok + cr_tok + cw_tok) == 0:
                continue

            ts_pair = parse_iso_timestamp(obj.get("timestamp"))
            if ts_pair is None:
                unrecognized += 1
                continue
            ts_utc, local_date = ts_pair

            session_id = str(obj.get("sessionId") or obj.get("session_id") or path.stem)
            event_id = str(msg.get("id") or obj.get("requestId") or obj.get("uuid") or f"off:{pos_before}")
            model = str(msg.get("model") or obj.get("requestedModel") or "unknown")
            raw_cwd = str(obj.get("cwd") or "")
            if raw_cwd:
                last_cwd = raw_cwd
            cwd = raw_cwd or last_cwd
            agent_id = "subagent" if obj.get("isSidechain") else "main"

            events.append(
                UsageEvent(
                    tool="claude",
                    session_id=session_id,
                    event_id=event_id,
                    agent_id=agent_id,
                    model=model,
                    ts_utc=ts_utc,
                    local_date=local_date,
                    cwd=cwd,
                    project=resolve_project(cwd, project_prefixes),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=cr_tok,
                    cache_write_tokens=cw_tok,
                    source_file=source_str,
                )
            )

    state["cwd"] = last_cwd
    return ParseResult(
        events=events,
        new_offset=offset,
        unrecognized_lines=unrecognized,
        state=state,
    )
