"""Read-only aggregator powering `aicli chat view --json` and WadeCliHub `chat.js`."""

from __future__ import annotations

from typing import Any

from ..memory.scope import load_scope_rules, resolve_cwd_scopes
from ..paths import AppPaths
from .config import load_chat_config
from .search import (
    PRIVACY_NOTICE,
    get_session_detail,
    get_stats,
    list_failures,
    list_projects,
    list_sessions,
    search_messages,
)


def build_chat_view(
    paths: AppPaths,
    *,
    query: str = "",
    tool: str | None = None,
    project: str | None = None,
    role: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    path_substr: str | None = None,
    sort: str = "relevance",
    limit: int = 30,
    session: str | None = None,
    turn: int | None = None,
    full: bool = False,
) -> dict[str, Any]:
    cfg = load_chat_config(paths.config_path)
    stats = get_stats(paths)
    indexed = bool(stats.get("indexed"))
    failures = list_failures(paths, limit=30).get("failures", []) if indexed else []
    projects = list_projects(paths) if indexed else []

    clean_query = (query or "").strip()
    mode = "search" if clean_query else "sessions"
    results: list[dict[str, Any]] = []
    highlight_terms: list[str] = []
    sessions: list[dict[str, Any]] = []

    if indexed:
        if clean_query:
            sres = search_messages(
                paths,
                cfg,
                query=clean_query,
                tool=tool,
                project=project,
                role=role,
                date_from=date_from,
                date_to=date_to,
                path_substr=path_substr,
                sort=sort,
                limit=limit,
                write_last=True,
            )
            results = sres.get("results", [])
            highlight_terms = sres.get("highlight_terms", [])
        else:
            lres = list_sessions(
                paths,
                cfg,
                tool=tool,
                project=project,
                date_from=date_from,
                date_to=date_to,
                path_substr=path_substr,
                sort=sort,
                limit=limit,
            )
            sessions = lres.get("sessions", [])

    detail: dict[str, Any] | None = None
    if indexed and session:
        dres = get_session_detail(
            paths,
            cfg,
            target=session,
            turn=turn,
            full=full,
        )
        detail = dres if dres.get("ok") else {"ok": False, "error": dres.get("error", "未找到会话")}
        if detail.get("ok"):
            sess_cwd = str((detail.get("session") or {}).get("cwd") or "").strip()
            try:
                scope_rules = load_scope_rules(paths.config_path)
                resolved = resolve_cwd_scopes(sess_cwd, scope_rules)
                suggested_scope = resolved.get("client_scope") or resolved.get("repo_scope") or "global"
            except Exception:
                suggested_scope = "global"
            detail["suggested_scope"] = suggested_scope

    return {
        "ok": True,
        "indexed": indexed,
        "privacy_notice": PRIVACY_NOTICE,
        "filters": {
            "query": clean_query,
            "tool": tool or "",
            "project": project or "",
            "role": role or "",
            "date_from": date_from or "",
            "date_to": date_to or "",
            "path_substr": path_substr or "",
            "sort": sort or "relevance",
            "limit": int(limit or 30),
            "session": session or "",
            "turn": turn,
            "full": bool(full),
        },
        "stats": stats,
        "projects": projects,
        "failures": failures,
        "mode": mode,
        "highlight_terms": highlight_terms,
        "results": results,
        "sessions": sessions,
        "detail": detail,
    }
