"""MCP tool definitions and handlers exposing MemoryBridge over stdio."""

from __future__ import annotations

import json
from typing import Any

from ..memory import (
    VALID_KINDS,
    VALID_STATUSES,
    MemoryError,
    MemorySecretError,
    add_memory,
    get_memory,
    list_memory,
    search_memory,
    update_memory,
)
from ..paths import AppPaths
from .protocol import McpLogger, McpStdioServer, ToolHandler


def _text_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    if isinstance(payload, str):
        text = payload
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


def _safe_int(val: Any, default: int, *, min_val: int = 1, max_val: int = 200) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(parsed, max_val))


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    return str(val)


def build_memory_tools(
    paths: AppPaths,
    *,
    default_cwd: str | None = None,
    read_only: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, ToolHandler]]:
    """Build compact MCP tool schemas and handlers (omitting write tools when `read_only=True`)."""

    def handle_search(args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            return _text_result({"ok": False, "error": "query is required"}, is_error=True)
        cwd_arg = args.get("cwd")
        eff_cwd = str(cwd_arg).strip() if cwd_arg else default_cwd
        scope_arg = str(args["scope"]).strip() if args.get("scope") else None
        kind_arg = str(args["kind"]).strip() if args.get("kind") else None
        status_arg = str(args["status"]).strip() if args.get("status") else "active"
        limit_arg = _safe_int(args.get("limit"), 10)
        try:
            res = search_memory(
                paths,
                query=query,
                cwd=eff_cwd,
                scope=scope_arg,
                kind=kind_arg,
                status=status_arg,
                limit=limit_arg,
            )
            return _text_result(res, is_error=False)
        except MemoryError as exc:
            return _text_result({"ok": False, "error": str(exc)}, is_error=True)

    def handle_get(args: dict[str, Any]) -> dict[str, Any]:
        mem_id = str(args.get("id") or "").strip()
        if not mem_id:
            return _text_result({"ok": False, "error": "id is required"}, is_error=True)
        try:
            res = get_memory(paths, mem_id)
            return _text_result(res, is_error=not res.get("ok"))
        except MemoryError as exc:
            return _text_result({"ok": False, "error": str(exc)}, is_error=True)

    def handle_list(args: dict[str, Any]) -> dict[str, Any]:
        cwd_arg = args.get("cwd")
        eff_cwd = str(cwd_arg).strip() if cwd_arg else default_cwd
        scope_arg = str(args["scope"]).strip() if args.get("scope") else None
        kind_arg = str(args["kind"]).strip() if args.get("kind") else None
        status_arg = str(args["status"]).strip() if args.get("status") else "active"
        limit_arg = _safe_int(args.get("limit"), 30)
        try:
            res = list_memory(
                paths,
                cwd=eff_cwd,
                scope=scope_arg,
                kind=kind_arg,
                status=status_arg,
                limit=limit_arg,
                enforce_cwd=True,
            )
            return _text_result(res, is_error=False)
        except MemoryError as exc:
            return _text_result({"ok": False, "error": str(exc)}, is_error=True)

    def handle_add(args: dict[str, Any]) -> dict[str, Any]:
        title = str(args.get("title") or "")
        content = str(args.get("content") or "")
        scope_arg = str(args.get("scope") or "")
        kind_arg = str(args.get("kind") or "fact")
        tags_arg = args.get("tags")
        source_arg = str(args.get("source") or "mcp")
        status_arg = str(args.get("status") or "active")
        allow_redacted = bool(args.get("allow_redacted", False))
        try:
            res = add_memory(
                paths,
                title=title,
                content=content,
                scope=scope_arg,
                kind=kind_arg,
                tags=tags_arg,
                source=source_arg,
                status=status_arg,
                allow_redacted=allow_redacted,
            )
            return _text_result(res, is_error=False)
        except (MemorySecretError, MemoryError) as exc:
            return _text_result({"ok": False, "error": str(exc)}, is_error=True)

    def handle_update(args: dict[str, Any]) -> dict[str, Any]:
        mem_id = str(args.get("id") or "").strip()
        if not mem_id:
            return _text_result({"ok": False, "error": "id is required"}, is_error=True)
        try:
            res = update_memory(
                paths,
                mem_id,
                title=_opt_str(args.get("title")),
                content=_opt_str(args.get("content")),
                scope=_opt_str(args.get("scope")),
                kind=_opt_str(args.get("kind")),
                tags=args.get("tags"),
                status=_opt_str(args.get("status")),
                allow_redacted=bool(args.get("allow_redacted", False)),
            )
            return _text_result(res, is_error=False)
        except (MemorySecretError, MemoryError) as exc:
            return _text_result({"ok": False, "error": str(exc)}, is_error=True)

    tools: list[dict[str, Any]] = [
        {
            "name": "memory_search",
            "description": "Search shared local memories with automatic cwd client-scope firewall.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keywords (CJK/EN)"},
                    "cwd": {"type": "string", "description": "Working dir for scope isolation"},
                    "scope": {"type": "string", "description": "Override: global|repo:<n>|client:<n>"},
                    "kind": {"type": "string", "enum": list(VALID_KINDS)},
                    "status": {"type": "string", "enum": [*VALID_STATUSES, "all"], "default": "active"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["query"],
            },
        },
        {
            "name": "memory_get",
            "description": "Fetch full content and metadata of one memory by ID.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Memory ID"},
                },
                "required": ["id"],
            },
        },
        {
            "name": "memory_list",
            "description": "List memories visible in current cwd scope (or explicit scope).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "cwd": {"type": "string", "description": "Working dir for scope isolation"},
                    "scope": {"type": "string", "description": "Override: global|repo:<n>|client:<n>"},
                    "kind": {"type": "string", "enum": list(VALID_KINDS)},
                    "status": {"type": "string", "enum": [*VALID_STATUSES, "all"], "default": "active"},
                    "limit": {"type": "integer", "default": 30},
                },
            },
        },
    ]
    handlers: dict[str, ToolHandler] = {
        "memory_search": handle_search,
        "memory_get": handle_get,
        "memory_list": handle_list,
    }

    if not read_only:
        tools.extend(
            [
                {
                    "name": "memory_add",
                    "description": "Save a new memory (secrets rejected unless allow_redacted=true).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "content": {"type": "string"},
                            "scope": {"type": "string", "description": "global|repo:<n>|client:<n>"},
                            "kind": {"type": "string", "enum": list(VALID_KINDS), "default": "fact"},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "source": {"type": "string", "default": "mcp"},
                            "allow_redacted": {"type": "boolean", "default": False},
                        },
                        "required": ["title", "content", "scope"],
                    },
                },
                {
                    "name": "memory_update",
                    "description": "Update an existing memory's content, scope, status, or tags.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "content": {"type": "string"},
                            "scope": {"type": "string"},
                            "kind": {"type": "string", "enum": list(VALID_KINDS)},
                            "tags": {"type": "array", "items": {"type": "string"}},
                            "status": {"type": "string", "enum": list(VALID_STATUSES)},
                            "allow_redacted": {"type": "boolean", "default": False},
                        },
                        "required": ["id"],
                    },
                },
            ]
        )
        handlers["memory_add"] = handle_add
        handlers["memory_update"] = handle_update

    return tools, handlers


def serve_memory_mcp(
    paths: AppPaths,
    *,
    default_cwd: str | None = None,
    read_only: bool = False,
) -> int:
    logger = McpLogger(log_path=paths.mcp_log_path)
    tools, handlers = build_memory_tools(paths, default_cwd=default_cwd, read_only=read_only)
    server = McpStdioServer(
        server_name="aicli-memory",
        tools=tools,
        handlers=handlers,
        logger=logger,
    )
    return server.serve()
