"""Parser for Claude Code session JSONL logs (read-only)."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping

from ...usage import parse_iso_timestamp, resolve_project
from .. import ParsedSession
from .common import TurnBuilder, iter_complete_jsonl


def _extract_claude_text(content: object, *, include_thinking: bool, is_assistant: bool) -> tuple[str, str]:
    """Return `(visible_text, thinking_text)` extracted from Claude message.content."""
    if isinstance(content, str):
        return content.strip(), ""
    if not isinstance(content, list):
        return "", ""
    texts: list[str] = []
    thinks: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            t = block.get("text")
            if isinstance(t, str) and t.strip():
                texts.append(t.strip())
        elif is_assistant and include_thinking and btype == "thinking":
            tk = block.get("thinking")
            if isinstance(tk, str) and tk.strip():
                thinks.append(tk.strip())
        # tool_use, tool_result, images, etc. are explicitly skipped
    return "\n\n".join(texts), "\n\n".join(thinks)


def parse_claude_session(
    path: Path,
    *,
    project_prefixes: Mapping[str, str] | None = None,
    max_message_chars: int = 100_000,
    include_thinking: bool = False,
    include_subagents: bool = False,
) -> ParsedSession:
    builder = TurnBuilder(max_message_chars=max_message_chars)
    session_id = path.stem
    workspace = path.parent.name
    cwd = ""
    git_branch = ""
    model = ""
    malformed = 0

    for obj, is_malformed in iter_complete_jsonl(path):
        if is_malformed or obj is None:
            malformed += 1
            continue

        # Sticky non-content metadata updates across control/chat lines
        line_cwd = obj.get("cwd")
        if isinstance(line_cwd, str) and line_cwd:
            cwd = line_cwd
        line_branch = obj.get("gitBranch")
        if isinstance(line_branch, str) and line_branch:
            git_branch = line_branch
        line_sid = obj.get("sessionId") or obj.get("session_id")
        if isinstance(line_sid, str) and line_sid:
            session_id = line_sid

        if not include_subagents and obj.get("isSidechain") is True:
            continue

        ev_type = obj.get("type")
        if ev_type not in ("user", "assistant"):
            continue

        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue

        ts_pair = parse_iso_timestamp(obj.get("timestamp"))
        ts = ts_pair[0] if ts_pair is not None else ""

        if ev_type == "user":
            visible, _ = _extract_claude_text(
                msg.get("content"),
                include_thinking=False,
                is_assistant=False,
            )
            # CRITICAL: user lines containing only `tool_result` produce empty `visible`
            # and MUST be skipped without opening a new turn.
            if not visible:
                continue
            builder.add_user(visible, ts=ts)
        else:
            msg_model = msg.get("model") or obj.get("requestedModel")
            if isinstance(msg_model, str) and msg_model:
                model = msg_model
            visible, thinking = _extract_claude_text(
                msg.get("content"),
                include_thinking=include_thinking,
                is_assistant=True,
            )
            if thinking and include_thinking:
                builder.add_thinking(thinking, ts=ts)
            if visible:
                builder.add_assistant(visible, ts=ts)

    return builder.finalize(
        session_id=session_id,
        tool="claude",
        workspace=workspace,
        project=resolve_project(cwd, project_prefixes),
        cwd=cwd,
        source_file=str(path),
        model=model,
        git_branch=git_branch,
        malformed_lines=malformed,
    )
