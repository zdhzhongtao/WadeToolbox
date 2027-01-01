"""Markdown rendering for archived sessions and jot notes (frontmatter + folded tool calls)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ..chat.parsers.common import compute_text_hash, iter_complete_jsonl

_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WS_RE = re.compile(r"\s+")

_ROLE_LABELS = {"user": "用户", "assistant": "助手", "thinking": "思考"}


def yaml_quote(val: str) -> str:
    return json.dumps(str(val), ensure_ascii=False)


def inline_list(values: Iterable[str]) -> str:
    items = [str(v) for v in values if str(v).strip()]
    return "[" + ", ".join(yaml_quote(v) for v in items) + "]"


def sanitize_filename(title: str, *, max_len: int = 40) -> str:
    cleaned = _UNSAFE_FILENAME_RE.sub(" ", str(title or ""))
    cleaned = _WS_RE.sub("-", cleaned.strip())
    cleaned = cleaned.strip(".-_ ")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(".-_ ")
    return cleaned or "未命名"


def first_line_title(text: str, *, max_len: int = 80) -> str:
    for line in str(text or "").splitlines():
        s = line.strip().lstrip("#").strip()
        if s:
            return s[: max_len - 1] + "…" if len(s) > max_len else s
    return ""


def unique_md_path(directory: Path, stem: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}.md"
    n = 2
    while candidate.exists():
        candidate = directory / f"{stem}-{n}.md"
        n += 1
    return candidate


# ---------------------------------------------------------------------------
# Tool call folding (read-only peek at source session jsonl)
# ---------------------------------------------------------------------------


def _claude_visible_user(content: object) -> bool:
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text")
                if isinstance(t, str) and t.strip():
                    return True
    return False


def _collect_claude(path: Path) -> dict[int, list[str]]:
    calls: dict[int, list[str]] = {}
    turn = 0
    for obj, malformed in iter_complete_jsonl(path):
        if malformed or obj is None:
            continue
        if obj.get("isSidechain") is True:
            continue
        ev = obj.get("type")
        msg = obj.get("message")
        if not isinstance(msg, dict):
            continue
        if ev == "user":
            if _claude_visible_user(msg.get("content")):
                turn += 1
        elif ev == "assistant":
            content = msg.get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        name = str(block.get("name") or "tool")
                        calls.setdefault(max(turn, 1), []).append(name)
    return calls


def _content_text(content: object, allowed: tuple[str, ...]) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") in allowed:
            t = block.get("text")
            if isinstance(t, str) and t.strip():
                parts.append(t.strip())
    return "\n\n".join(parts)


def _collect_codex(path: Path) -> dict[int, list[str]]:
    calls: dict[int, list[str]] = {}
    turn = 0
    has_assistant = False
    turn_user_hashes: set[str] = set()

    def add_user(text: str) -> None:
        nonlocal turn, has_assistant, turn_user_hashes
        cleaned = text.strip()
        if not cleaned:
            return
        h = compute_text_hash(cleaned)
        if turn > 0 and not has_assistant and h in turn_user_hashes:
            return
        turn += 1
        turn_user_hashes = {h}
        has_assistant = False

    def add_assistant(text: str) -> None:
        nonlocal has_assistant
        if text.strip():
            has_assistant = True

    for obj, malformed in iter_complete_jsonl(path):
        if malformed or obj is None:
            continue
        ev = obj.get("type")
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        if ev == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                if role == "user":
                    add_user(_content_text(payload.get("content"), ("input_text", "text")))
                elif role == "assistant":
                    add_assistant(_content_text(payload.get("content"), ("output_text", "text")))
            elif ptype in ("function_call", "custom_tool_call", "web_search_call"):
                name = str(payload.get("name") or ptype)
                calls.setdefault(max(turn, 1), []).append(name)
        elif ev == "event_msg":
            ptype = payload.get("type")
            if ptype == "user_message":
                add_user(str(payload.get("message") or ""))
            elif ptype == "agent_message":
                add_assistant(str(payload.get("message") or ""))
    return calls


def _kimi_text(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") in (None, "text"):
            t = item.get("text")
            if isinstance(t, str) and t.strip():
                parts.append(t.strip())
    return "\n\n".join(parts)


def _collect_kimi(path: Path) -> dict[int, list[str]]:
    calls: dict[int, list[str]] = {}
    turn = 0
    for obj, malformed in iter_complete_jsonl(path):
        if malformed or obj is None:
            continue
        ev = obj.get("type")
        if ev == "context.append_message":
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "user" and _kimi_text(msg.get("content")):
                turn += 1
        elif ev == "context.append_loop_event":
            event = obj.get("event")
            if isinstance(event, dict) and event.get("type") == "tool.call":
                name = str(event.get("name") or "tool")
                calls.setdefault(max(turn, 1), []).append(name)
    return calls


def collect_toolcalls(source_file: str, tool: str) -> dict[int, list[str]]:
    """Return `{turn_index: [tool names...]}` read from the session jsonl (best-effort)."""
    if not source_file:
        return {}
    path = Path(source_file)
    if not path.is_file():
        return {}
    try:
        if tool == "claude":
            return _collect_claude(path)
        if tool == "codex":
            return _collect_codex(path)
        if tool == "kimi":
            return _collect_kimi(path)
    except OSError:
        return {}
    return {}


def summarize_toolcalls(names: list[str]) -> str:
    counts: dict[str, int] = {}
    for name in names:
        counts[name] = counts.get(name, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return "、".join(f"{name} ×{cnt}" if cnt > 1 else name for name, cnt in ordered)


# ---------------------------------------------------------------------------
# Session -> Markdown
# ---------------------------------------------------------------------------


def render_session_markdown(
    detail: dict[str, Any],
    *,
    title: str,
    archived_date: str,
    archived_at: str,
    source_key: str,
) -> str:
    sess = detail.get("session") or {}
    turns = detail.get("turns") or []
    tool = str(sess.get("tool") or "")
    project = str(sess.get("project") or "").strip()
    session_id = str(sess.get("session_id") or "")
    short_id = re.sub(r"[^A-Za-z0-9]", "", session_id)[:8] or "session"
    note_id = f"chat-{source_key}-{archived_date.replace('-', '')}-{short_id}"
    scope = f"repo:{project}" if project and project != "其他" else "global"
    tags = ["chat", tool]
    if project and project != "其他":
        tags.append(project)

    fm_lines = [
        "---",
        f"id: {yaml_quote(note_id)}",
        f"title: {yaml_quote(title)}",
        f"kind: {yaml_quote('chat')}",
        f"source: {yaml_quote(tool)}",
        f"scope: {yaml_quote(scope)}",
        f"tags: {inline_list(tags)}",
        'status: "inbox"',
        f"created: {yaml_quote(archived_date)}",
        f"project: {yaml_quote(project or '其他')}",
        f"tool: {yaml_quote(tool)}",
        f"session_id: {yaml_quote(session_id)}",
        f"turn_count: {int(sess.get('turn_count') or 0)}",
        f"model: {yaml_quote(str(sess.get('model') or ''))}",
        f"archived: {yaml_quote(archived_date)}",
        "---",
    ]

    toolcalls = collect_toolcalls(str(sess.get("source_file") or ""), tool)
    lines: list[str] = [
        *fm_lines,
        f"# {title}",
        "",
        f"> 来源：{tool} · 项目 {project or '其他'} · {int(sess.get('turn_count') or 0)} 轮 · 归档于 {archived_at}",
        f"> 工作目录：`{sess.get('cwd') or '-'}` · 模型：`{sess.get('model') or '-'}` · 会话：`{session_id}`",
        "",
    ]

    for turn in turns:
        t_idx = int(turn.get("turn_index") or 0)
        lines.append(f"## Turn {t_idx}")
        lines.append("")
        for msg in turn.get("messages") or []:
            role = str(msg.get("role") or "")
            label = _ROLE_LABELS.get(role, role or "消息")
            ts_suffix = f"（{msg.get('time')}）" if msg.get("time") else ""
            lines.append(f"### {label}{ts_suffix}")
            lines.append("")
            lines.append(str(msg.get("text") or ""))
            lines.append("")
        names = toolcalls.get(t_idx) or []
        if names:
            lines.append(f"> 工具调用（{len(names)} 次）：{summarize_toolcalls(names)}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Jot -> Markdown
# ---------------------------------------------------------------------------


def render_jot_markdown(
    *,
    note_id: str,
    title: str,
    kind: str,
    body: str,
    created: str,
) -> str:
    fm_lines = [
        "---",
        f"id: {yaml_quote(note_id)}",
        f"title: {yaml_quote(title)}",
        f"kind: {yaml_quote(kind)}",
        'source: "jot"',
        'scope: "global"',
        "tags: []",
        'status: "inbox"',
        f"created: {yaml_quote(created)}",
        "---",
    ]
    cleaned_body = body.replace("\r\n", "\n").strip("\n")
    lines = [*fm_lines, f"# {title}", ""]
    if cleaned_body:
        lines.append(cleaned_body)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def jot_note_id(created: str, filename_stem: str) -> str:
    digest = hashlib.sha1(filename_stem.encode("utf-8")).hexdigest()[:6]
    return f"jot-{created.replace('-', '')}-{digest}"


def datetime_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d")
