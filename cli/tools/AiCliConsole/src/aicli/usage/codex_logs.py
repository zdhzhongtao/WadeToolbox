"""Incremental parser for Codex CLI `rollout-*.jsonl` logs.

Important token semantics:
In OpenAI/Codex `token_count` events, `last_token_usage.input_tokens` INCLUDES
`cached_input_tokens`. We subtract `cached_input_tokens` to store non-cached
input tokens consistently with Claude Code and Kimi Code.

Privacy guarantee: never reads or stores `response_item`, `user_message`,
`agent_message`, `base_instructions`, or `summary`.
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


def parse_codex_file(
    path: Path,
    start_offset: int = 0,
    prev_state: Mapping[str, Any] | None = None,
    project_prefixes: Mapping[str, str] | None = None,
) -> ParseResult:
    state = dict(prev_state or {})
    session_id = str(state.get("session_id") or path.stem)
    cwd = str(state.get("cwd") or "")
    model = str(state.get("model") or "unknown")
    last_total_sig = state.get("last_total_sig")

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

            ev_type = obj.get("type")
            payload = obj.get("payload")
            if ev_type == "session_meta" and isinstance(payload, dict):
                if payload.get("id"):
                    session_id = str(payload["id"])
                if payload.get("cwd"):
                    cwd = str(payload["cwd"])
                continue

            if ev_type == "turn_context" and isinstance(payload, dict):
                if payload.get("model"):
                    model = str(payload["model"])
                if payload.get("cwd"):
                    cwd = str(payload["cwd"])
                continue

            if ev_type == "event_msg" and isinstance(payload, dict) and payload.get("type") == "token_count":
                info = payload.get("info")
                if info is None:
                    # Normal pre-turn empty token_count event
                    continue
                if not isinstance(info, dict):
                    unrecognized += 1
                    continue
                last_u = info.get("last_token_usage")
                tot_u = info.get("total_token_usage")
                if not isinstance(last_u, dict) or not isinstance(tot_u, dict):
                    unrecognized += 1
                    continue

                tot_in = safe_nonneg_int(tot_u.get("input_tokens"))
                tot_cached = safe_nonneg_int(tot_u.get("cached_input_tokens"))
                tot_cw = safe_nonneg_int(tot_u.get("cache_write_input_tokens"))
                tot_out = safe_nonneg_int(tot_u.get("output_tokens"))
                last_in_raw = safe_nonneg_int(last_u.get("input_tokens"))
                last_cached = safe_nonneg_int(last_u.get("cached_input_tokens"))
                last_cw = safe_nonneg_int(last_u.get("cache_write_input_tokens"))
                last_out = safe_nonneg_int(last_u.get("output_tokens"))
                if None in (tot_in, tot_cached, tot_cw, tot_out, last_in_raw, last_cached, last_cw, last_out):
                    unrecognized += 1
                    continue
                assert last_in_raw is not None and last_cached is not None and last_cw is not None and last_out is not None

                # Validate timestamp BEFORE mutating dedup state: an invalid timestamp
                # must not consume the cumulative snapshot and cause a later valid event to be dropped.
                ts_pair = parse_iso_timestamp(obj.get("timestamp"))
                if ts_pair is None:
                    unrecognized += 1
                    continue
                ts_utc, local_date = ts_pair

                total_sig = f"{tot_in}:{tot_cached}:{tot_cw}:{tot_out}"
                if total_sig == last_total_sig:
                    # Duplicate cumulative snapshot
                    continue
                last_total_sig = total_sig

                # Normalize: non-cached input tokens only
                non_cached_in = max(0, last_in_raw - last_cached)
                # Content-based id: same cumulative totals are the same snapshot even if the
                # timestamp differs or the file is re-parsed from scratch.
                event_id = f"snap:{total_sig}"

                events.append(
                    UsageEvent(
                        tool="codex",
                        session_id=session_id,
                        event_id=event_id,
                        agent_id="main",
                        model=model,
                        ts_utc=ts_utc,
                        local_date=local_date,
                        cwd=cwd,
                        project=resolve_project(cwd, project_prefixes),
                        input_tokens=non_cached_in,
                        output_tokens=last_out,
                        cache_read_tokens=last_cached,
                        cache_write_tokens=last_cw,
                        source_file=source_str,
                    )
                )

    state["session_id"] = session_id
    state["cwd"] = cwd
    state["model"] = model
    state["last_total_sig"] = last_total_sig
    return ParseResult(
        events=events,
        new_offset=offset,
        unrecognized_lines=unrecognized,
        state=state,
    )
