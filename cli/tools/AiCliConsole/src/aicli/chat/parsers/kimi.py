"""Parser for Kimi Code `wire.jsonl` + sibling `state.json` (read-only).

Privacy rule: reads ONLY `id` and `cwd` from `state.json` — never `lastPrompt` or `title`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping

from ...usage import parse_epoch_ms, resolve_project
from .. import ParsedSession
from .common import TurnBuilder, iter_complete_jsonl


def _read_kimi_state_meta(wire_path: Path) -> tuple[str, str, str]:
    """Return `(session_id, cwd, workspace)` reading ONLY `id` and `cwd` from `state.json`."""
    fallback_session = wire_path.stem
    workspace = ""
    agent_dir = wire_path.parent
    agents_dir = agent_dir.parent
    if agents_dir.name == "agents":
        session_dir = agents_dir.parent
        fallback_session = session_dir.name
        workspace = session_dir.parent.name if session_dir.parent else ""
        state_file = session_dir / "state.json"
        if state_file.exists():
            try:
                raw = json.loads(state_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict):
                    sid = str(raw.get("id") or fallback_session)
                    cwd = str(raw.get("cwd") or "")
                    return sid, cwd, workspace
            except Exception:
                pass
    return fallback_session, "", workspace


def _extract_kimi_message_text(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        itype = item.get("type")
        if itype in (None, "text"):
            t = item.get("text")
            if isinstance(t, str) and t.strip():
                parts.append(t.strip())
    return "\n\n".join(parts)


def parse_kimi_session(
    path: Path,
    *,
    project_prefixes: Mapping[str, str] | None = None,
    max_message_chars: int = 100_000,
    include_thinking: bool = False,
) -> ParsedSession:
    session_id, cwd, workspace = _read_kimi_state_meta(path)
    builder = TurnBuilder(max_message_chars=max_message_chars)
    model = ""
    malformed = 0

    stream_text_parts: list[str] = []
    stream_text_ts = ""
    stream_think_parts: list[str] = []
    stream_think_ts = ""

    def _flush_text() -> None:
        nonlocal stream_text_parts, stream_text_ts
        if stream_text_parts:
            combined = "".join(stream_text_parts)
            stream_text_parts = []
            ts_use = stream_text_ts
            stream_text_ts = ""
            if combined.strip():
                builder.add_assistant(combined, ts=ts_use)

    def _flush_think() -> None:
        nonlocal stream_think_parts, stream_think_ts
        if stream_think_parts:
            combined = "".join(stream_think_parts)
            stream_think_parts = []
            ts_use = stream_think_ts
            stream_think_ts = ""
            if include_thinking and combined.strip():
                builder.add_thinking(combined, ts=ts_use)

    def _flush_all() -> None:
        _flush_think()
        _flush_text()

    for obj, is_malformed in iter_complete_jsonl(path):
        if is_malformed or obj is None:
            malformed += 1
            continue

        ev_type = obj.get("type")
        ts_pair = parse_epoch_ms(obj.get("time"))
        ts = ts_pair[0] if ts_pair is not None else ""

        if ev_type == "profile.bind":
            alias = obj.get("modelAlias")
            if isinstance(alias, str) and alias and not model:
                model = alias
            env_disc = obj.get("environmentDisclosure")
            if not cwd and isinstance(env_disc, dict):
                dcwd = env_disc.get("cwd")
                if isinstance(dcwd, str) and dcwd:
                    cwd = dcwd
            # Explicitly skip `systemPrompt`
            continue

        if ev_type in ("llm.request", "usage.record"):
            m = obj.get("model")
            if isinstance(m, str) and m:
                model = m
            continue

        if ev_type == "context.append_loop_event":
            event = obj.get("event")
            if not isinstance(event, dict):
                continue
            inner_type = event.get("type")
            if inner_type == "content.part":
                part = event.get("part")
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    _flush_think()
                    chunk = part.get("text")
                    if isinstance(chunk, str):
                        stream_text_parts.append(chunk)
                        if ts:
                            stream_text_ts = ts
                elif ptype == "think":
                    if include_thinking:
                        _flush_text()
                        chunk = part.get("think")
                        if isinstance(chunk, str):
                            stream_think_parts.append(chunk)
                            if ts:
                                stream_think_ts = ts
                # Other part types ignored
            elif inner_type in ("tool.call", "tool.result", "step.end", "turn.ended"):
                _flush_all()
            continue

        if ev_type == "context.append_message":
            _flush_all()
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "user":
                text = _extract_kimi_message_text(msg.get("content"))
                if text:
                    builder.add_user(text, ts=ts)
            elif role == "assistant":
                text = _extract_kimi_message_text(msg.get("content"))
                if text:
                    builder.add_assistant(text, ts=ts)
            continue

        if ev_type in ("turn.ended", "agent.turn.ended", "prompt.completed"):
            _flush_all()
            continue

    _flush_all()

    return builder.finalize(
        session_id=session_id,
        tool="kimi",
        workspace=workspace,
        project=resolve_project(cwd, project_prefixes),
        cwd=cwd,
        source_file=str(path),
        model=model,
        git_branch="",
        malformed_lines=malformed,
    )
