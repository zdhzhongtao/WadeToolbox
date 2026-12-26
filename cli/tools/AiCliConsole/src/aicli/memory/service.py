"""High-level MemoryBridge operations shared by CLI, MCP Server, and WebUI."""

from __future__ import annotations

import difflib
import hashlib
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from ..chat.search import tokenize_terms
from ..paths import AppPaths
from .db import MemoryDB, open_existing_readonly
from .markdown_store import (
    memory_file_path,
    move_or_write_memory_file,
    write_memory_file,
)
from .models import (
    MemoryError,
    MemoryItem,
    inspect_and_redact_memory,
    normalize_kind,
    normalize_status,
    normalize_tags,
    now_iso,
    validate_memory_id,
)
from .scope import effective_default_cwd, load_scope_rules, normalize_scope, resolve_cwd_scopes

_ID_SLUG_RE = re.compile(r"[^a-z0-9-]+")


def make_memory_id(title: str, scope: str, *, existing_ids: set[str] | None = None) -> str:
    """Generate a deterministic-friendly, Windows-safe memory ID."""
    ascii_part = title.lower().strip()
    ascii_part = _ID_SLUG_RE.sub("-", ascii_part).strip("-")
    if len(ascii_part) > 40:
        ascii_part = ascii_part[:40].rstrip("-")
    if not ascii_part:
        digest = hashlib.sha256(f"{scope}:{title}:{datetime.now().timestamp()}".encode("utf-8")).hexdigest()[:8]
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate = f"mem-{ts}-{digest}"
    else:
        ts = datetime.now().strftime("%Y%m%d")
        candidate = f"{ascii_part}-{ts}"
    existing = existing_ids or set()
    if candidate not in existing:
        return candidate
    idx = 2
    while f"{candidate}-{idx}" in existing:
        idx += 1
    return f"{candidate}-{idx}"


def _has_markdown_files(memory_md_dir: Path) -> bool:
    if not memory_md_dir.exists() or not memory_md_dir.is_dir():
        return False
    return any(p.is_file() and not p.name.startswith(".") for p in memory_md_dir.rglob("*.md"))


def _ensure_index_for_read(paths: AppPaths) -> MemoryDB | None:
    """Open `memory.db` read-only if present; bootstrap once if Markdown exists without DB."""
    if paths.memory_db_path.exists():
        return open_existing_readonly(paths.memory_db_path)
    if _has_markdown_files(paths.memory_md_dir):
        with MemoryDB(paths.memory_db_path) as db:
            db.sync_from_markdown(paths.memory_md_dir, full=False)
        return open_existing_readonly(paths.memory_db_path)
    return None


def sync_memories(paths: AppPaths, *, full: bool = False) -> dict[str, Any]:
    paths.memory_md_dir.mkdir(parents=True, exist_ok=True)
    with MemoryDB(paths.memory_db_path) as db:
        return db.sync_from_markdown(paths.memory_md_dir, full=full)


def add_memory(
    paths: AppPaths,
    *,
    title: str,
    content: str,
    scope: str,
    kind: str = "fact",
    tags: list[str] | tuple[str, ...] | str | None = None,
    source: str = "manual",
    status: str = "active",
    mem_id: str | None = None,
    allow_redacted: bool = False,
) -> dict[str, Any]:
    clean_title = (title or "").strip()
    clean_content = (content or "").strip()
    if not clean_title:
        raise MemoryError("记忆标题不能为空")
    if not clean_content:
        raise MemoryError("记忆正文不能为空")

    norm_scope = normalize_scope(scope)
    norm_kind = normalize_kind(kind)
    norm_status = normalize_status(status)
    norm_tags = normalize_tags(tags)
    norm_source = (source or "manual").strip() or "manual"

    safe_title, safe_content, was_redacted = inspect_and_redact_memory(
        clean_title,
        clean_content,
        allow_redacted=allow_redacted,
    )

    with MemoryDB(paths.memory_db_path) as db:
        existing_rows = db.conn.execute("SELECT id FROM memories").fetchall()
        existing_ids = {str(r["id"]) for r in existing_rows}
        if mem_id:
            final_id = validate_memory_id(mem_id)
            if final_id in existing_ids:
                raise MemoryError(f"记忆 ID 已存在: {final_id}")
        else:
            final_id = make_memory_id(safe_title, norm_scope, existing_ids=existing_ids)

        ts = now_iso()
        item = MemoryItem(
            id=final_id,
            title=safe_title,
            scope=norm_scope,
            kind=norm_kind,
            tags=norm_tags,
            status=norm_status,
            source=norm_source,
            created=ts,
            updated=ts,
            content=safe_content,
        )
        path = write_memory_file(paths.memory_md_dir, item)
        mtime_ns = int(path.stat().st_mtime_ns)
        db.upsert_item(item, mtime_ns=mtime_ns)

    msg = f"已写入记忆 {item.id}（scope={item.scope}, status={item.status}）"
    if was_redacted:
        msg += " [敏感内容已脱敏掩码]"
    return {
        "ok": True,
        "item": item.to_dict(include_content=True),
        "redacted": was_redacted,
        "message": msg,
    }


def search_memory(
    paths: AppPaths,
    *,
    query: str,
    cwd: str | None = None,
    scope: str | None = None,
    kind: str | None = None,
    status: str | None = "active",
    limit: int = 10,
    enforce_cwd: bool = True,
) -> dict[str, Any]:
    norm_kind = normalize_kind(kind) if kind else None
    norm_status = "all" if status == "all" else (normalize_status(status) if status else "active")

    allowed_scopes: list[str] | None
    scope_ctx: dict[str, Any] | None
    if scope:
        norm_scope = normalize_scope(scope)
        allowed_scopes = [norm_scope]
        scope_ctx = {
            "cwd": cwd or "",
            "client_scope": norm_scope if norm_scope.startswith("client:") else None,
            "repo_scope": norm_scope if norm_scope.startswith("repo:") else None,
            "allowed_scopes": allowed_scopes,
            "override_scope": norm_scope,
        }
    elif enforce_cwd or cwd:
        rules = load_scope_rules(paths.config_path)
        scope_ctx = resolve_cwd_scopes(effective_default_cwd(cwd), rules)
        allowed_scopes = list(scope_ctx["allowed_scopes"])
    else:
        allowed_scopes = None
        scope_ctx = None

    db = _ensure_index_for_read(paths)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "query": query,
            "allowed_scopes": allowed_scopes,
            "scope_context": scope_ctx,
            "highlight_terms": [],
            "count": 0,
            "results": [],
        }
    try:
        results, terms = db.search_items(
            query,
            allowed_scopes=allowed_scopes,
            status=norm_status,
            kind=norm_kind,
            limit=limit,
        )
        return {
            "ok": True,
            "indexed": True,
            "query": query,
            "allowed_scopes": allowed_scopes,
            "scope_context": scope_ctx,
            "highlight_terms": terms,
            "count": len(results),
            "results": results,
        }
    finally:
        db.close()


def list_memory(
    paths: AppPaths,
    *,
    cwd: str | None = None,
    scope: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 50,
    enforce_cwd: bool = False,
) -> dict[str, Any]:
    norm_kind = normalize_kind(kind) if kind else None
    norm_status = "all" if (not status or status == "all") else normalize_status(status)

    allowed_scopes: list[str] | None
    scope_ctx: dict[str, Any] | None = None
    if scope:
        norm_scope = normalize_scope(scope)
        allowed_scopes = [norm_scope]
    elif enforce_cwd or cwd:
        rules = load_scope_rules(paths.config_path)
        scope_ctx = resolve_cwd_scopes(effective_default_cwd(cwd), rules)
        allowed_scopes = list(scope_ctx["allowed_scopes"])
    else:
        allowed_scopes = None

    db = _ensure_index_for_read(paths)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "allowed_scopes": allowed_scopes,
            "scope_context": scope_ctx,
            "count": 0,
            "items": [],
        }
    try:
        items = db.list_items(
            allowed_scopes=allowed_scopes,
            status=None if norm_status == "all" else norm_status,
            kind=norm_kind,
            limit=limit,
        )
        return {
            "ok": True,
            "indexed": True,
            "allowed_scopes": allowed_scopes,
            "scope_context": scope_ctx,
            "count": len(items),
            "items": [it.to_dict(include_content=False) for it in items],
        }
    finally:
        db.close()


def get_memory(paths: AppPaths, mem_id: str) -> dict[str, Any]:
    clean_id = validate_memory_id(mem_id)
    db = _ensure_index_for_read(paths)
    if db is None:
        return {"ok": False, "error": f"未找到记忆: {clean_id}（索引尚未建立）"}
    try:
        item = db.get_item(clean_id)
        if item is None:
            return {"ok": False, "error": f"未找到记忆: {clean_id}"}
        return {"ok": True, "item": item.to_dict(include_content=True)}
    finally:
        db.close()


def update_memory(
    paths: AppPaths,
    mem_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    scope: str | None = None,
    kind: str | None = None,
    tags: list[str] | tuple[str, ...] | str | None = None,
    status: str | None = None,
    allow_redacted: bool = False,
) -> dict[str, Any]:
    clean_id = validate_memory_id(mem_id)
    with MemoryDB(paths.memory_db_path) as db:
        existing = db.get_item(clean_id)
        if existing is None and _has_markdown_files(paths.memory_md_dir):
            db.sync_from_markdown(paths.memory_md_dir, full=False)
            existing = db.get_item(clean_id)
        if existing is None:
            raise MemoryError(f"未找到记忆: {clean_id}")

        new_title = existing.title if title is None else title.strip()
        new_content = existing.content if content is None else content.strip()
        if not new_title:
            raise MemoryError("记忆标题不能为空")
        if not new_content:
            raise MemoryError("记忆正文不能为空")

        new_scope = existing.scope if scope is None else normalize_scope(scope)
        new_kind = existing.kind if kind is None else normalize_kind(kind)
        new_status = existing.status if status is None else normalize_status(status)
        new_tags = existing.tags if tags is None else normalize_tags(tags)

        # Only run redaction check on fields supplied (or full content) so existing masked items stay editable
        safe_title, safe_content, was_redacted = inspect_and_redact_memory(
            new_title,
            new_content,
            allow_redacted=allow_redacted,
        )

        old_path = Path(existing.file_path) if existing.file_path else memory_file_path(
            paths.memory_md_dir, existing.scope, existing.id
        )
        updated_item = MemoryItem(
            id=existing.id,
            title=safe_title,
            scope=new_scope,
            kind=new_kind,
            tags=new_tags,
            status=new_status,
            source=existing.source,
            created=existing.created or now_iso(),
            updated=now_iso(),
            content=safe_content,
        )
        new_path = move_or_write_memory_file(paths.memory_md_dir, updated_item, old_path)
        mtime_ns = int(new_path.stat().st_mtime_ns)
        db.upsert_item(updated_item, mtime_ns=mtime_ns)

    msg = f"已更新记忆 {updated_item.id}（scope={updated_item.scope}, status={updated_item.status}）"
    if was_redacted:
        msg += " [敏感内容已脱敏掩码]"
    return {
        "ok": True,
        "item": updated_item.to_dict(include_content=True),
        "redacted": was_redacted,
        "message": msg,
    }


def approve_memory(paths: AppPaths, mem_id: str) -> dict[str, Any]:
    res = update_memory(paths, mem_id, status="active", allow_redacted=True)
    res["message"] = f"已批准记忆 {mem_id} 生效（status=active）"
    return res


def approve_all_drafts(
    paths: AppPaths,
    *,
    scope: str | None = None,
    ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Batch-approve draft memories into `active`, optionally filtered by `scope` or explicit `ids`."""
    norm_scope = normalize_scope(scope) if scope else None
    id_filter: set[str] | None = None
    if ids is not None:
        id_filter = {validate_memory_id(mid) for mid in ids}

    with MemoryDB(paths.memory_db_path) as db:
        if _has_markdown_files(paths.memory_md_dir):
            db.sync_from_markdown(paths.memory_md_dir, full=False)
        allowed = [norm_scope] if norm_scope else None
        candidates = db.list_items(allowed_scopes=allowed, status="draft", limit=500)
        if id_filter is not None:
            candidates = [it for it in candidates if it.id in id_filter]

        approved_ids: list[str] = []
        if candidates:
            ts = now_iso()
            with db.conn:
                for it in candidates:
                    updated = MemoryItem(
                        id=it.id,
                        title=it.title,
                        scope=it.scope,
                        kind=it.kind,
                        tags=list(it.tags),
                        status="active",
                        source=it.source,
                        created=it.created or ts,
                        updated=ts,
                        content=it.content,
                        file_path=it.file_path,
                    )
                    fpath = write_memory_file(paths.memory_md_dir, updated)
                    db._upsert_in_tx(updated, mtime_ns=int(fpath.stat().st_mtime_ns))
                    approved_ids.append(updated.id)

    scope_label = norm_scope or "all"
    msg = (
        f"已批量批准 {len(approved_ids)} 条草稿记忆生效（scope={scope_label}）"
        if approved_ids
        else f"没有待批准的草稿记忆（scope={scope_label}）"
    )
    return {
        "ok": True,
        "approved_count": len(approved_ids),
        "approved_ids": approved_ids,
        "scope": scope_label,
        "message": msg,
    }


def _fuse_memory_content(keep_content: str, drop_content: str) -> str:
    base = keep_content.strip()
    extra_src = drop_content.strip()
    if not extra_src:
        return base
    existing_lines = {ln.strip().lower() for ln in base.splitlines() if ln.strip()}
    extra_lines: list[str] = []
    seen_extra: set[str] = set()
    for raw_ln in extra_src.splitlines():
        key = raw_ln.strip().lower()
        if not key:
            continue
        if key in existing_lines or key in seen_extra:
            continue
        seen_extra.add(key)
        extra_lines.append(raw_ln.rstrip())
    if not extra_lines:
        return base
    return f"{base}\n\n---\n\n" + "\n".join(extra_lines) if base else "\n".join(extra_lines)


def merge_memories(
    paths: AppPaths,
    keep_id: str,
    drop_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    tags: list[str] | tuple[str, ...] | str | None = None,
    allow_redacted: bool = False,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, Any]:
    """Safely fuse `drop_id` into `keep_id`, marking `drop_id` as `superseded` (never cross-client)."""
    clean_keep = validate_memory_id(keep_id)
    clean_drop = validate_memory_id(drop_id)
    if clean_keep == clean_drop:
        raise MemoryError("不能将同一条记忆与自身融合")

    with MemoryDB(paths.memory_db_path) as db:
        keep_item = db.get_item(clean_keep)
        drop_item = db.get_item(clean_drop)
        if (keep_item is None or drop_item is None) and _has_markdown_files(paths.memory_md_dir):
            db.sync_from_markdown(paths.memory_md_dir, full=False)
            keep_item = keep_item or db.get_item(clean_keep)
            drop_item = drop_item or db.get_item(clean_drop)
        if keep_item is None:
            raise MemoryError(f"未找到保留记忆: {clean_keep}")
        if drop_item is None:
            raise MemoryError(f"未找到待融合记忆: {clean_drop}")

        if (
            keep_item.scope.startswith("client:")
            and drop_item.scope.startswith("client:")
            and keep_item.scope != drop_item.scope
        ):
            raise MemoryError(
                f"拒绝跨客户融合记忆：{keep_item.scope} 与 {drop_item.scope} 属于不同客户作用域"
            )

        merged_title = title.strip() if title is not None else keep_item.title
        if not merged_title:
            raise MemoryError("融合后的标题不能为空")
        merged_tags = (
            normalize_tags(tags)
            if tags is not None
            else normalize_tags([*keep_item.tags, *drop_item.tags])
        )
        merged_content = (
            content.strip()
            if content is not None
            else _fuse_memory_content(keep_item.content, drop_item.content)
        )
        if not merged_content:
            raise MemoryError("融合后的正文不能为空")

        eff_allow_redacted = True if (title is None and content is None) else allow_redacted
        safe_title, safe_content, was_redacted = inspect_and_redact_memory(
            merged_title,
            merged_content,
            allow_redacted=eff_allow_redacted,
        )

        diff_text = "".join(
            difflib.unified_diff(
                keep_item.content.splitlines(keepends=True),
                safe_content.splitlines(keepends=True),
                fromfile=f"a/{keep_item.id}.md",
                tofile=f"b/{keep_item.id}.md",
            )
        )

        if dry_run or not yes:
            return {
                "ok": True,
                "applied": False,
                "keep_id": keep_item.id,
                "drop_id": drop_item.id,
                "merged_title": safe_title,
                "merged_tags": merged_tags,
                "merged_content": safe_content,
                "redacted": was_redacted,
                "diff": diff_text,
                "message": f"预览融合 {keep_item.id} ← {drop_item.id}（未写入）；确认请加 --yes",
            }

        ts = now_iso()
        new_keep = MemoryItem(
            id=keep_item.id,
            title=safe_title,
            scope=keep_item.scope,
            kind=keep_item.kind,
            tags=merged_tags,
            status="active" if keep_item.status == "draft" else keep_item.status,
            source=keep_item.source,
            created=keep_item.created or ts,
            updated=ts,
            content=safe_content,
            file_path=keep_item.file_path,
        )
        new_drop = MemoryItem(
            id=drop_item.id,
            title=drop_item.title,
            scope=drop_item.scope,
            kind=drop_item.kind,
            tags=normalize_tags([*drop_item.tags, f"merged-into:{keep_item.id}"]),
            status="superseded",
            source=drop_item.source,
            created=drop_item.created or ts,
            updated=ts,
            content=drop_item.content,
            file_path=drop_item.file_path,
        )

        with db.conn:
            keep_path = write_memory_file(paths.memory_md_dir, new_keep)
            drop_path = write_memory_file(paths.memory_md_dir, new_drop)
            db._upsert_in_tx(new_keep, mtime_ns=int(keep_path.stat().st_mtime_ns))
            db._upsert_in_tx(new_drop, mtime_ns=int(drop_path.stat().st_mtime_ns))

    return {
        "ok": True,
        "applied": True,
        "keep_id": new_keep.id,
        "drop_id": new_drop.id,
        "redacted": was_redacted,
        "kept": new_keep.to_dict(include_content=True),
        "superseded": new_drop.to_dict(include_content=False),
        "diff": diff_text,
        "message": f"已融合记忆 {new_keep.id} ← {new_drop.id}（{new_drop.id} 已标记为 superseded）",
    }


def archive_memory(paths: AppPaths, mem_id: str) -> dict[str, Any]:
    res = update_memory(paths, mem_id, status="archived", allow_redacted=True)
    res["message"] = f"已归档记忆 {mem_id}（status=archived）"
    return res


def delete_memory(paths: AppPaths, mem_id: str) -> dict[str, Any]:
    clean_id = validate_memory_id(mem_id)
    removed_file = False
    removed_db = False
    with MemoryDB(paths.memory_db_path) as db:
        existing = db.get_item(clean_id)
        if existing is not None:
            fpath = Path(existing.file_path) if existing.file_path else memory_file_path(
                paths.memory_md_dir, existing.scope, existing.id
            )
            if fpath.exists():
                fpath.unlink()
                removed_file = True
            removed_db = db.delete_item(clean_id)
        else:
            # Fallback scan in case index was stale
            for cand in paths.memory_md_dir.rglob(f"{clean_id}.md") if paths.memory_md_dir.exists() else ():
                if cand.is_file():
                    cand.unlink()
                    removed_file = True
    if not removed_file and not removed_db:
        raise MemoryError(f"未找到记忆: {clean_id}")
    return {
        "ok": True,
        "deleted": clean_id,
        "removed_file": removed_file,
        "removed_db": removed_db,
        "message": f"已删除记忆 {clean_id}",
    }


def compute_duplicate_pairs(
    items: Sequence[MemoryItem],
    *,
    threshold: float = 0.75,
) -> list[dict[str, Any]]:
    """Compute high-similarity memory pairs within the same scope using tokenized Jaccard similarity."""
    safe_threshold = max(0.1, min(float(threshold), 1.0))
    active_items = [it for it in items if it.status not in ("archived", "superseded")]

    by_scope: dict[str, list[tuple[MemoryItem, set[str]]]] = {}
    for it in active_items:
        bag = set(tokenize_terms(f"{it.title} {it.content}"))
        if not bag:
            continue
        by_scope.setdefault(it.scope, []).append((it, bag))

    pairs: list[dict[str, Any]] = []
    for sc, entries in sorted(by_scope.items()):
        n = len(entries)
        for i in range(n):
            a_item, a_bag = entries[i]
            for j in range(i + 1, n):
                b_item, b_bag = entries[j]
                union_len = len(a_bag | b_bag)
                if union_len == 0:
                    continue
                sim = len(a_bag & b_bag) / union_len
                if sim >= safe_threshold:
                    pairs.append(
                        {
                            "scope": sc,
                            "similarity": round(sim, 3),
                            "a": {"id": a_item.id, "title": a_item.title, "status": a_item.status},
                            "b": {"id": b_item.id, "title": b_item.title, "status": b_item.status},
                            "suggestion": "建议保留较新或更完整条目，将另一条融合或 archive",
                        }
                    )
    pairs.sort(key=lambda x: x["similarity"], reverse=True)
    return pairs


def find_duplicates(
    paths: AppPaths,
    *,
    threshold: float = 0.75,
    scope: str | None = None,
) -> dict[str, Any]:
    """Find similar memories within the same scope using Jaccard similarity on tokenized terms."""
    safe_threshold = max(0.1, min(float(threshold), 1.0))
    allowed = [normalize_scope(scope)] if scope else None
    db = _ensure_index_for_read(paths)
    if db is None:
        return {"ok": True, "threshold": safe_threshold, "pairs": [], "count": 0}
    try:
        items = db.list_items(allowed_scopes=allowed, status="all", limit=500)
    finally:
        db.close()

    pairs = compute_duplicate_pairs(items, threshold=safe_threshold)
    return {
        "ok": True,
        "threshold": safe_threshold,
        "count": len(pairs),
        "pairs": pairs,
        "message": f"发现 {len(pairs)} 组高相似度记忆（阈值 {safe_threshold:.2f}）",
    }
