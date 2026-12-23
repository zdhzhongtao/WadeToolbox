"""Parser for Codex CLI `rollout-*.jsonl` session logs (read-only)."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping

from ...usage import parse_iso_timestamp, resolve_project
from .. import ParsedSession
from .common import TurnBuilder, iter_complete_jsonl


def _extract_codex_content(content: object, *, allowed_types: tuple[str, ...]) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype in allowed_types:
            t = block.get("text")
            if isinstance(t, str) and t.strip():
                parts.append(t.strip())
    return "\n\n".join(parts)


def parse_codex_session(
    path: Path,
    *,
    project_prefixes: Mapping[str, str] | None = None,
    max_message_chars: int = 100_000,
    include_thinking: bool = False,
) -> ParsedSession:
    builder = TurnBuilder(max_message_chars=max_message_chars)
    session_id = path.stem
    cwd = ""
    git_branch = ""
    model = ""
    malformed = 0
    workspace = str(path.parent.name)

    for obj, is_malformed in iter_complete_jsonl(path):
        if is_malformed or obj is None:
            malformed += 1
            continue

        ev_type = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue

        ts_pair = parse_iso_timestamp(obj.get("timestamp"))
        ts = ts_pair[0] if ts_pair is not None else ""

        if ev_type == "session_meta":
            sid = payload.get("id") or payload.get("session_id")
            if isinstance(sid, str) and sid:
                session_id = sid
            pcwd = payload.get("cwd")
            if isinstance(pcwd, str) and pcwd:
                cwd = pcwd
            git_info = payload.get("git")
            if isinstance(git_info, dict) and isinstance(git_info.get("branch"), str):
                git_branch = git_info["branch"]
            continue

        if ev_type == "turn_context":
            pcwd = payload.get("cwd")
            if isinstance(pcwd, str) and pcwd:
                cwd = pcwd
            pmodel = payload.get("model")
            if isinstance(pmodel, str) and pmodel:
                model = pmodel
            continue

        if ev_type == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                if role in ("developer", "system"):
                    continue
                if role == "user":
                    text = _extract_codex_content(
                        payload.get("content"),
                        allowed_types=("input_text", "text"),
                    )
                    if text:
                        builder.add_user(text, ts=ts)
                elif role == "assistant":
                    text = _extract_codex_content(
                        payload.get("content"),
                        allowed_types=("output_text", "text"),
                    )
                    if text:
                        builder.add_assistant(text, ts=ts)
            elif ptype == "reasoning" and include_thinking:
                think_text = _extract_codex_content(
                    payload.get("content"),
                    allowed_types=("reasoning_text", "text", "output_text"),
                )
                if not think_text:
                    think_text = _extract_codex_content(
                        payload.get("summary"),
                        allowed_types=("summary_text", "text"),
                    )
                if think_text:
                    builder.add_thinking(think_text, ts=ts)
            # function_call, function_call_output, custom_tool_call*, web_search_call skipped
            continue

        if ev_type == "event_msg":
            ptype = payload.get("type")
            if ptype == "thread_settings_applied":
                settings = payload.get("thread_settings")
                if isinstance(settings, dict):
                    if isinstance(settings.get("cwd"), str) and settings["cwd"]:
                        cwd = settings["cwd"]
                    if isinstance(settings.get("model"), str) and settings["model"]:
                        model = settings["model"]
            elif ptype == "user_message":
                msg_text = payload.get("message")
                if isinstance(msg_text, str) and msg_text.strip():
                    # TurnBuilder deduplicates against response_item user message in the same turn
                    builder.add_user(msg_text, ts=ts)
            elif ptype == "agent_message":
                msg_text = payload.get("message")
                if isinstance(msg_text, str) and msg_text.strip():
                    # TurnBuilder deduplicates against response_item assistant message in the same turn
                    builder.add_assistant(msg_text, ts=ts)

    return builder.finalize(
        session_id=session_id,
        tool="codex",
        workspace=workspace,
        project=resolve_project(cwd, project_prefixes),
        cwd=cwd,
        source_file=str(path),
        model=model,
        git_branch=git_branch,
        malformed_lines=malformed,
    )
