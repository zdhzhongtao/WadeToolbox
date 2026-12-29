"""Read-only aggregation payload for WadeCliHub's `mem-view` governance page."""

from __future__ import annotations

from typing import Any

from ..chat.search import make_snippet
from ..hub.store import load_mcp_servers
from ..paths import AppPaths
from .models import VALID_KINDS, VALID_STATUSES, MemoryError, normalize_kind, normalize_status, validate_memory_id
from .scope import load_scope_rules, normalize_scope, resolve_cwd_scopes
from .service import _ensure_index_for_read, compute_duplicate_pairs


def build_memory_view(
    paths: AppPaths,
    *,
    query: str = "",
    scope: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    cwd: str | None = None,
    mem_id: str | None = None,
    sort: str = "updated_desc",
    limit: int = 50,
) -> dict[str, Any]:
    """Build JSON view state for `webui/views/memory.js` using a single read-only DB connection."""
    q = (query or "").strip()
    if sort not in ("updated_desc", "updated_asc", "title", "scope"):
        sort = "updated_desc"
    effective_status = status if status else ("active" if q else "all")
    norm_kind = normalize_kind(kind) if kind else None
    norm_status = "all" if effective_status == "all" else normalize_status(effective_status)
    scope_rules = load_scope_rules(paths.config_path)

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
    elif cwd:
        scope_ctx = resolve_cwd_scopes(cwd, scope_rules)
        allowed_scopes = list(scope_ctx["allowed_scopes"])
    else:
        allowed_scopes = None
        scope_ctx = None

    mcp_registered = False
    try:
        mcp_registered = any(s.name == "aicli-memory" and s.enabled for s in load_mcp_servers(paths))
    except Exception:
        mcp_registered = False

    db = _ensure_index_for_read(paths)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "mode": "search" if q else "list",
            "memory_md_dir": str(paths.memory_md_dir),
            "memory_db_path": str(paths.memory_db_path),
            "mcp_registered": mcp_registered,
            "scope_rules": scope_rules,
            "allowed_scopes": allowed_scopes,
            "scope_context": scope_ctx,
            "valid_kinds": list(VALID_KINDS),
            "valid_statuses": list(VALID_STATUSES),
            "stats": {
                "total": 0,
                "by_status": {"active": 0, "draft": 0, "archived": 0, "superseded": 0},
                "by_kind": {},
                "scopes": [],
                "db_size_bytes": 0,
                "last_synced_at": "",
            },
            "filters": {
                "query": q,
                "scope": scope or "",
                "kind": kind or "",
                "status": effective_status,
                "cwd": cwd or "",
                "sort": sort,
                "limit": limit,
            },
            "highlight_terms": [],
            "items": [],
            "duplicate_pairs": [],
            "detail": None,
        }
    try:
        st = db.stats()

        detail: dict[str, Any] | None = None
        if mem_id:
            try:
                clean_id = validate_memory_id(mem_id)
                found_item = db.get_item(clean_id)
                if found_item is None:
                    detail = {"ok": False, "error": f"未找到记忆: {clean_id}"}
                else:
                    detail = {"ok": True, "item": found_item.to_dict(include_content=True)}
            except MemoryError as exc:
                detail = {"ok": False, "error": str(exc)}

        if q:
            items, terms = db.search_items(
                q,
                allowed_scopes=allowed_scopes,
                status=norm_status,
                kind=norm_kind,
                limit=limit,
            )
            mode = "search"
        else:
            raw_items = db.list_items(
                allowed_scopes=allowed_scopes,
                status=None if norm_status == "all" else norm_status,
                kind=norm_kind,
                limit=limit,
            )
            items = []
            for it in raw_items:
                entry = it.to_dict(include_content=False)
                entry["snippet"] = make_snippet(it.content or it.title, [], window=180, mask_sensitive=True)
                items.append(entry)
            terms = []
            mode = "list"

        if sort == "title":
            items.sort(key=lambda it: (str(it.get("title") or "").lower(), str(it.get("updated") or "")))
        elif sort == "scope":
            items.sort(key=lambda it: (str(it.get("scope") or ""), str(it.get("title") or "").lower()))
        elif sort == "updated_asc":
            items.sort(key=lambda it: str(it.get("updated") or ""))
        else:
            items.sort(key=lambda it: str(it.get("updated") or ""), reverse=True)

        dup_candidates = db.list_items(allowed_scopes=allowed_scopes, status="all", limit=300)
        duplicate_pairs = compute_duplicate_pairs(dup_candidates, threshold=0.70)
    finally:
        db.close()

    return {
        "ok": True,
        "indexed": True,
        "mode": mode,
        "memory_md_dir": str(paths.memory_md_dir),
        "memory_db_path": str(paths.memory_db_path),
        "mcp_registered": mcp_registered,
        "scope_rules": scope_rules,
        "allowed_scopes": allowed_scopes,
        "scope_context": scope_ctx,
        "valid_kinds": list(VALID_KINDS),
        "valid_statuses": list(VALID_STATUSES),
        "stats": st,
        "filters": {
            "query": q,
            "scope": scope or "",
            "kind": kind or "",
            "status": effective_status,
            "cwd": cwd or "",
            "sort": sort,
            "limit": limit,
        },
        "highlight_terms": terms,
        "items": items,
        "duplicate_pairs": duplicate_pairs,
        "detail": detail,
    }
