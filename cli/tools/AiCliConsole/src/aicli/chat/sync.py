"""Incremental read-only scanner & indexer populating independent `chat.db`."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Sequence

from ..paths import AppPaths
from ..usage.pricetable import load_project_prefixes
from . import CHAT_TOOLS, ParsedSession
from .config import ChatConfig, load_chat_config
from .db import ChatDB, now_iso
from .parsers import parse_claude_session, parse_codex_session, parse_kimi_session
from .search import tokenize_text

_LOG_MAX_BYTES = 2 * 1024 * 1024  # 2 MB rotation threshold


def _norm_path_for_match(raw: str | Path) -> str:
    return str(raw).replace("\\", "/").rstrip("/").lower()


def _is_excluded_dir(path: Path, exclude_dirs: Sequence[str]) -> bool:
    if not exclude_dirs:
        return False
    norm_file = _norm_path_for_match(path)
    for ex in exclude_dirs:
        norm_ex = _norm_path_for_match(ex)
        if not norm_ex:
            continue
        if norm_file == norm_ex or norm_file.startswith(norm_ex + "/") or f"/{norm_ex}/" in norm_file:
            return True
    return False


def _is_excluded_session(parsed: ParsedSession, cfg: ChatConfig) -> str | None:
    if cfg.exclude_projects:
        proj_low = parsed.session.project.lower()
        if any(ep.lower() == proj_low for ep in cfg.exclude_projects):
            return f"excluded_project:{parsed.session.project}"
    if cfg.exclude_dirs and parsed.session.cwd:
        if _is_excluded_dir(Path(parsed.session.cwd), cfg.exclude_dirs):
            return "excluded_cwd"
    if cfg.exclude_keywords:
        lower_kws = [k.lower() for k in cfg.exclude_keywords if k]
        for msg in parsed.messages:
            low_txt = msg.text.lower()
            for kw in lower_kws:
                if kw in low_txt:
                    return f"excluded_keyword:{kw}"
    return None


def discover_chat_files(
    paths: AppPaths,
    *,
    tools: Sequence[str] = CHAT_TOOLS,
    include_subagents: bool = False,
) -> list[tuple[str, Path]]:
    """Discover candidate session JSONL files strictly read-only."""
    discovered: list[tuple[str, Path]] = []
    if "claude" in tools and paths.claude_projects.exists():
        for p in sorted(paths.claude_projects.rglob("*.jsonl")):
            if not p.is_file():
                continue
            parts_low = {part.lower() for part in p.parts}
            if "tool-results" in parts_low:
                continue
            if not include_subagents and "subagents" in parts_low:
                continue
            discovered.append(("claude", p))
    if "codex" in tools and paths.codex_sessions.exists():
        for p in sorted(paths.codex_sessions.rglob("rollout-*.jsonl")):
            if p.is_file():
                discovered.append(("codex", p))
    if "kimi" in tools and paths.kimi_sessions.exists():
        for p in sorted(paths.kimi_sessions.rglob("wire.jsonl")):
            if not p.is_file():
                continue
            # agents/<agent>/wire.jsonl -> skip non-main subagent unless opted in
            if not include_subagents and p.parent.parent.name == "agents" and p.parent.name != "main":
                continue
            discovered.append(("kimi", p))
    return discovered


def _append_index_log(log_path: Path, entry: dict[str, object]) -> None:
    """Append metadata-only index summary line (NEVER contains chat message text)."""
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size >= _LOG_MAX_BYTES:
            rotated = log_path.with_suffix(log_path.suffix + ".1")
            if rotated.exists():
                rotated.unlink()
            log_path.replace(rotated)
        line = json.dumps(entry, ensure_ascii=False)
        with log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _parse_file(
    tool: str,
    path: Path,
    *,
    project_prefixes: dict[str, str] | None,
    max_message_chars: int,
    include_thinking: bool,
    include_subagents: bool,
) -> ParsedSession:
    if tool == "claude":
        return parse_claude_session(
            path,
            project_prefixes=project_prefixes,
            max_message_chars=max_message_chars,
            include_thinking=include_thinking,
            include_subagents=include_subagents,
        )
    if tool == "codex":
        return parse_codex_session(
            path,
            project_prefixes=project_prefixes,
            max_message_chars=max_message_chars,
            include_thinking=include_thinking,
        )
    if tool == "kimi":
        return parse_kimi_session(
            path,
            project_prefixes=project_prefixes,
            max_message_chars=max_message_chars,
            include_thinking=include_thinking,
        )
    raise ValueError(f"不支持的会话工具: {tool}")


def sync_chat_index(
    paths: AppPaths,
    *,
    full: bool = False,
    tool: str | None = None,
    include_thinking: bool = False,
    include_subagents: bool = False,
) -> dict[str, object]:
    """Incrementally or fully index local chat session logs into `chat.db`."""
    started = time.monotonic()
    cfg = load_chat_config(paths.config_path)
    project_prefixes = load_project_prefixes(paths.config_path)
    selected_tools: tuple[str, ...] = (tool,) if tool else CHAT_TOOLS
    max_file_bytes = int(cfg.max_file_mb) * 1024 * 1024

    added = 0
    updated = 0
    unchanged = 0
    deleted = 0
    skipped = 0
    failed = 0
    malformed_total = 0
    failure_samples: list[dict[str, str]] = []

    with ChatDB(paths.chat_db_path) as db:
        if full:
            db.clear_tools(selected_tools)

        discovered = discover_chat_files(
            paths,
            tools=selected_tools,
            include_subagents=include_subagents,
        )
        seen_paths: set[str] = set()

        for file_tool, path in discovered:
            src_str = str(path)
            seen_paths.add(src_str)
            try:
                st = path.stat()
            except OSError as exc:
                failed += 1
                reason = f"stat_error: {type(exc).__name__}"
                db.record_failure(source_file=src_str, tool=file_tool, reason=reason, status="failed")
                if len(failure_samples) < 20:
                    failure_samples.append({"path": src_str, "reason": reason})
                continue

            size = int(st.st_size)
            mtime_ns = int(st.st_mtime_ns)

            if _is_excluded_dir(path, cfg.exclude_dirs):
                skipped += 1
                db.record_failure(
                    source_file=src_str,
                    tool=file_tool,
                    reason="excluded_dir",
                    size=size,
                    mtime_ns=mtime_ns,
                    status="skipped",
                    drop_existing_session=True,
                )
                continue

            if size > max_file_bytes:
                skipped += 1
                reason = f"exceeds_max_file_mb:{cfg.max_file_mb}"
                db.record_failure(
                    source_file=src_str,
                    tool=file_tool,
                    reason=reason,
                    size=size,
                    mtime_ns=mtime_ns,
                    status="skipped",
                    drop_existing_session=True,
                )
                if len(failure_samples) < 20:
                    failure_samples.append({"path": src_str, "reason": reason})
                continue

            prev = None if full else db.get_file_state(src_str)
            if (
                prev is not None
                and str(prev["status"]) == "ok"
                and int(prev["size"]) == size
                and int(prev["mtime_ns"]) == mtime_ns
            ):
                unchanged += 1
                continue

            try:
                parsed = _parse_file(
                    file_tool,
                    path,
                    project_prefixes=project_prefixes,
                    max_message_chars=cfg.max_message_chars,
                    include_thinking=include_thinking,
                    include_subagents=include_subagents,
                )
            except Exception as exc:
                failed += 1
                reason = f"parse_error: {type(exc).__name__}: {exc}"
                db.record_failure(
                    source_file=src_str,
                    tool=file_tool,
                    reason=reason[:300],
                    size=size,
                    mtime_ns=mtime_ns,
                    status="failed",
                )
                if len(failure_samples) < 20:
                    failure_samples.append({"path": src_str, "reason": reason[:120]})
                continue

            malformed_total += parsed.malformed_lines
            excl_reason = _is_excluded_session(parsed, cfg)
            if excl_reason is not None:
                skipped += 1
                db.record_failure(
                    source_file=src_str,
                    tool=file_tool,
                    reason=excl_reason,
                    size=size,
                    mtime_ns=mtime_ns,
                    status="skipped",
                    drop_existing_session=True,
                )
                continue

            if not parsed.messages:
                # No chat messages (e.g. empty/control-only session file) — track without error
                db.touch_file_state(
                    source_file=src_str,
                    tool=file_tool,
                    size=size,
                    mtime_ns=mtime_ns,
                    content_hash=parsed.content_hash,
                    status="ok",
                )
                if prev is not None:
                    db.delete_source_file_atomic(src_str, clear_failure=True)
                    db.touch_file_state(
                        source_file=src_str,
                        tool=file_tool,
                        size=size,
                        mtime_ns=mtime_ns,
                        content_hash=parsed.content_hash,
                        status="ok",
                    )
                    deleted += 1
                else:
                    skipped += 1
                continue

            # If content hash didn't change (e.g. only control line or mtime changed), just update file state
            if prev is not None and str(prev["status"]) == "ok" and str(prev["content_hash"]) == parsed.content_hash:
                db.touch_file_state(
                    source_file=src_str,
                    tool=file_tool,
                    size=size,
                    mtime_ns=mtime_ns,
                    content_hash=parsed.content_hash,
                    status="ok",
                )
                unchanged += 1
                continue

            try:
                outcome = db.replace_session_atomic(
                    session=parsed.session,
                    messages=parsed.messages,
                    size=size,
                    mtime_ns=mtime_ns,
                    content_hash=parsed.content_hash,
                    tokenizer=tokenize_text,
                )
                if outcome == "added":
                    added += 1
                else:
                    updated += 1
            except Exception as exc:
                failed += 1
                reason = f"db_error: {type(exc).__name__}: {exc}"
                db.record_failure(
                    source_file=src_str,
                    tool=file_tool,
                    reason=reason[:300],
                    size=size,
                    mtime_ns=mtime_ns,
                    status="failed",
                )
                if len(failure_samples) < 20:
                    failure_samples.append({"path": src_str, "reason": reason[:120]})

        # Clean up files removed from disk (only within selected tools)
        for tracked_path in db.list_tracked_files(selected_tools):
            if tracked_path not in seen_paths:
                if db.delete_source_file_atomic(tracked_path, clear_failure=True):
                    deleted += 1

        duration_ms = int((time.monotonic() - started) * 1000)
        ts_now = now_iso()
        summary_data = {
            "ts": ts_now,
            "mode": "full" if full else "incremental",
            "tools": list(selected_tools),
            "include_thinking": bool(include_thinking),
            "include_subagents": bool(include_subagents),
            "added": added,
            "updated": updated,
            "unchanged": unchanged,
            "deleted": deleted,
            "skipped": skipped,
            "failed": failed,
            "malformed_lines": malformed_total,
            "duration_ms": duration_ms,
        }
        with db.conn:
            db.set_meta("last_indexed_at", ts_now)
            db.set_meta("last_duration_ms", str(duration_ms))
            db.set_meta("last_summary_json", json.dumps(summary_data, ensure_ascii=False))

    _append_index_log(
        paths.chat_log_path,
        {**summary_data, "failures": failure_samples},
    )

    msg = (
        f"{'全量重建' if full else '增量索引'}完成："
        f"新增 {added} / 更新 {updated} / 未变 {unchanged} / 删除 {deleted} / 跳过 {skipped} / 失败 {failed}"
        f"（耗时 {duration_ms} ms）"
    )
    return {
        "ok": True,
        **summary_data,
        "db_path": str(paths.chat_db_path),
        "message": msg,
    }
