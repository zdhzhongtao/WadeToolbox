"""Read-only legacy memory importer for Codex, WorkBuddy, and Claude Code.

All imported entries land as `status="draft"` and are passed through `aicli.chat.redact`
so no plaintext secret or unreviewed legacy note ever enters active memory recall.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..chat.redact import redact_chat_text
from ..paths import AppPaths
from .db import MemoryDB
from .markdown_store import parse_frontmatter, write_memory_file
from .models import MemoryError, MemoryItem, now_iso
from .scope import infer_scope_from_claude_dir, load_scope_rules

VALID_SOURCES: tuple[str, ...] = ("codex", "workbuddy", "claude", "all")

_CLAUDE_TYPE_TO_KIND = {
    "user": "pref",
    "feedback": "workflow",
    "project": "decision",
    "reference": "fact",
}
_MD_LINK_LINE_RE = re.compile(r"^\s*[-*]\s+\[[^\]]+\]\([^)]+\.md\)(?:\s*[—\-:].*)?$")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.*?)\s*$")
_SLUG_RE = re.compile(r"[^a-z0-9-]+")


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def _slug(text: str, fallback: str) -> str:
    cleaned = _SLUG_RE.sub("-", text.lower()).strip("-")
    if len(cleaned) > 36:
        cleaned = cleaned[:36].rstrip("-")
    return cleaned or fallback


def _epoch_to_iso(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return now_iso()
    sec = float(value) / 1000.0 if value > 1e11 else float(value)
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):
        return now_iso()


def _is_index_only_memory_md(body: str) -> bool:
    """Return True if a Claude `MEMORY.md` file is purely headings + links to sibling `.md` files."""
    non_empty = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if not non_empty:
        return True
    link_lines = 0
    for ln in non_empty:
        if ln.startswith("#"):
            continue
        if _MD_LINK_LINE_RE.match(ln):
            link_lines += 1
            continue
        return False
    return link_lines > 0


def _collect_codex_candidates(paths: AppPaths) -> list[MemoryItem]:
    db_path = paths.codex_memories_db
    if not db_path.exists():
        return []
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    items: list[MemoryItem] = []
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        if "stage1_outputs" not in tables:
            return []
        rows = conn.execute(
            """
            SELECT thread_id, source_updated_at, raw_memory, rollout_summary, rollout_slug, generated_at
            FROM stage1_outputs
            ORDER BY source_updated_at DESC
            """
        ).fetchall()
        for r in rows:
            thread_id = str(r["thread_id"] or "").strip()
            raw_memory = str(r["raw_memory"] or "").strip()
            rollout_summary = str(r["rollout_summary"] or "").strip()
            rollout_slug = str(r["rollout_slug"] or "").strip()
            if not raw_memory and not rollout_summary:
                continue
            parts: list[str] = []
            if rollout_summary:
                parts.append(rollout_summary)
            if raw_memory and raw_memory != rollout_summary:
                parts.append(raw_memory)
            merged_body = redact_chat_text("\n\n".join(parts), enabled=True)
            title_raw = rollout_slug or (rollout_summary.splitlines()[0][:80] if rollout_summary else f"Codex 记忆 {thread_id[:8]}")
            safe_title = redact_chat_text(title_raw, enabled=True)
            src = f"legacy:codex:{thread_id}"
            mem_id = f"legacy-codex-{_slug(thread_id, _short_hash(src))}-{_short_hash(src)[:6]}"
            ts_created = _epoch_to_iso(r["generated_at"])
            ts_updated = _epoch_to_iso(r["source_updated_at"])
            items.append(
                MemoryItem(
                    id=mem_id,
                    title=safe_title,
                    scope="global",
                    kind="fact",
                    tags=["legacy", "codex"],
                    status="draft",
                    source=src,
                    created=ts_created,
                    updated=ts_updated,
                    content=merged_body,
                )
            )
    finally:
        conn.close()
    return items


def _collect_workbuddy_candidates(paths: AppPaths) -> list[MemoryItem]:
    md_path = paths.workbuddy_memory_md
    if not md_path.exists():
        return []
    text = md_path.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    doc_title = "WorkBuddy 记忆"
    cur_title: str | None = None
    cur_lines: list[str] = []

    def _flush() -> None:
        nonlocal cur_title, cur_lines
        body = "\n".join(cur_lines).strip()
        if body:
            sections.append((cur_title or doc_title, cur_lines.copy()))
        cur_lines = []

    for line in lines:
        m = _HEADING_RE.match(line)
        if m:
            level = len(m.group(1))
            htext = m.group(2).strip()
            if level == 1:
                if cur_lines:
                    _flush()
                doc_title = htext or doc_title
                cur_title = None
            else:
                if cur_lines:
                    _flush()
                cur_title = htext
            continue
        cur_lines.append(line)
    if cur_lines:
        _flush()

    ts = now_iso()
    items: list[MemoryItem] = []
    for idx, (sec_title, sec_lines) in enumerate(sections, start=1):
        body = "\n".join(sec_lines).strip()
        if not body:
            continue
        safe_title = redact_chat_text(sec_title, enabled=True)
        safe_body = redact_chat_text(body, enabled=True)
        key_seed = f"{idx}:{sec_title}"
        h6 = _short_hash(key_seed)[:8]
        src = f"legacy:workbuddy:{_slug(sec_title, f'sec-{idx}')}-{h6}"
        mem_id = f"legacy-wb-{_slug(sec_title, f'sec-{idx}')}-{h6}"
        items.append(
            MemoryItem(
                id=mem_id,
                title=safe_title,
                scope="global",
                kind="pref",
                tags=["legacy", "workbuddy"],
                status="draft",
                source=src,
                created=ts,
                updated=ts,
                content=safe_body,
            )
        )
    return items


def _collect_claude_candidates(paths: AppPaths, scope_rules: dict[str, str]) -> list[MemoryItem]:
    cproj = paths.claude_projects
    if not cproj.exists():
        return []
    ts = now_iso()
    items: list[MemoryItem] = []
    for mem_dir in sorted(cproj.glob("*/memory")):
        if not mem_dir.is_dir():
            continue
        proj_dir_name = mem_dir.parent.name
        inferred_scope = infer_scope_from_claude_dir(proj_dir_name, scope_rules)
        for md_file in sorted(mem_dir.glob("*.md")):
            if not md_file.is_file():
                continue
            raw = md_file.read_text(encoding="utf-8-sig", errors="replace")
            fm, body = parse_frontmatter(raw)
            if md_file.name.upper() == "MEMORY.MD" and _is_index_only_memory_md(body):
                continue
            if not body.strip() and not fm.get("description"):
                continue

            fm_name = str(fm.get("name") or "").strip()
            fm_desc = str(fm.get("description") or "").strip()
            fm_type = str(fm.get("type") or "").strip().lower()
            kind = _CLAUDE_TYPE_TO_KIND.get(fm_type, "fact")
            title_raw = fm_name or md_file.stem
            body_raw = body.strip()
            if fm_desc and fm_desc not in body_raw:
                body_raw = f"{fm_desc}\n\n{body_raw}" if body_raw else fm_desc

            safe_title = redact_chat_text(title_raw, enabled=True)
            safe_body = redact_chat_text(body_raw, enabled=True)
            src = f"legacy:claude:{proj_dir_name}/{md_file.name}"
            h8 = _short_hash(src)[:8]
            mem_id = f"legacy-cc-{_slug(md_file.stem, 'note')}-{h8}"
            tags = ["legacy", "claude"]
            if fm_type:
                tags.append(fm_type)
            items.append(
                MemoryItem(
                    id=mem_id,
                    title=safe_title,
                    scope=inferred_scope,
                    kind=kind,
                    tags=tags,
                    status="draft",
                    source=src,
                    created=ts,
                    updated=ts,
                    content=safe_body,
                )
            )
    return items


def import_legacy_memories(
    paths: AppPaths,
    *,
    source: str = "all",
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, Any]:
    """Read-only scan & draft import from Codex, WorkBuddy, and/or Claude legacy memories."""
    src_sel = (source or "all").strip().lower()
    if src_sel not in VALID_SOURCES:
        raise MemoryError(f"不支持的历史源: {source!r}（可选: {', '.join(VALID_SOURCES)}）")

    scope_rules = load_scope_rules(paths.config_path)
    candidates: list[MemoryItem] = []
    warnings: list[str] = []
    by_source_counts: dict[str, int] = {"codex": 0, "workbuddy": 0, "claude": 0}

    if src_sel in ("codex", "all"):
        try:
            cc = _collect_codex_candidates(paths)
            by_source_counts["codex"] = len(cc)
            candidates.extend(cc)
        except sqlite3.Error as exc:
            warnings.append(f"读取 Codex memories_1.sqlite 失败: {exc}")

    if src_sel in ("workbuddy", "all"):
        try:
            wc = _collect_workbuddy_candidates(paths)
            by_source_counts["workbuddy"] = len(wc)
            candidates.extend(wc)
        except OSError as exc:
            warnings.append(f"读取 WorkBuddy MEMORY.md 失败: {exc}")

    if src_sel in ("claude", "all"):
        try:
            clc = _collect_claude_candidates(paths, scope_rules)
            by_source_counts["claude"] = len(clc)
            candidates.extend(clc)
        except OSError as exc:
            warnings.append(f"读取 Claude projects memory 失败: {exc}")

    existing_sources: set[str] = set()
    existing_ids: set[str] = set()
    if paths.memory_db_path.exists():
        with MemoryDB(paths.memory_db_path, readonly=True) as ro_db:
            existing_sources = ro_db.list_existing_sources()
            existing_ids = {
                str(r["id"]) for r in ro_db.conn.execute("SELECT id FROM memories").fetchall()
            }

    to_import: list[MemoryItem] = []
    skipped_dup = 0
    for item in candidates:
        if item.source in existing_sources or item.id in existing_ids:
            skipped_dup += 1
            continue
        existing_sources.add(item.source)
        existing_ids.add(item.id)
        to_import.append(item)

    applied = bool(yes and not dry_run)
    imported_count = 0
    if applied and to_import:
        with MemoryDB(paths.memory_db_path) as db:
            with db.conn:
                for item in to_import:
                    item.status = "draft"
                    fpath = write_memory_file(paths.memory_md_dir, item)
                    db._upsert_in_tx(item, mtime_ns=int(fpath.stat().st_mtime_ns))
                    imported_count += 1

    preview_items = [
        {
            "id": it.id,
            "scope": it.scope,
            "kind": it.kind,
            "status": "draft",
            "source": it.source,
            "title_len": len(it.title),
            "content_len": len(it.content),
        }
        for it in to_import[:100]
    ]
    by_scope: dict[str, int] = {}
    for it in to_import:
        by_scope[it.scope] = by_scope.get(it.scope, 0) + 1

    msg = (
        f"已导入 {imported_count} 条历史记忆为 draft 草稿（跳过已存在 {skipped_dup} 条，源文件未修改）"
        if applied
        else f"预览模式（未写入）：发现 {len(to_import)} 条待导入 draft 草稿（跳过已存在 {skipped_dup} 条）；确认导入请加 --yes"
    )
    return {
        "ok": True,
        "source": src_sel,
        "applied": applied,
        "found_total": len(candidates),
        "found_by_source": by_source_counts,
        "pending_count": len(to_import),
        "imported": imported_count,
        "skipped_duplicate": skipped_dup,
        "by_scope": dict(sorted(by_scope.items())),
        "items": preview_items,
        "warnings": warnings,
        "message": msg,
    }
