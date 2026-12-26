"""Phase 2 MemoryBridge package (`aicli mem ...`).

STRICT ISOLATION: must never import `secrets`, `keys`, `creds`, `usage.store`, or `format.redact_text`.
"""

from __future__ import annotations

from .legacy_import import VALID_SOURCES, import_legacy_memories
from .models import (
    VALID_KINDS,
    VALID_STATUSES,
    MemoryError,
    MemoryItem,
    MemorySecretError,
)
from .scope import load_scope_rules, normalize_scope, resolve_cwd_scopes
from .service import (
    add_memory,
    approve_all_drafts,
    approve_memory,
    archive_memory,
    compute_duplicate_pairs,
    delete_memory,
    find_duplicates,
    get_memory,
    list_memory,
    merge_memories,
    search_memory,
    sync_memories,
    update_memory,
)
from .view import build_memory_view

__all__ = [
    "VALID_KINDS",
    "VALID_SOURCES",
    "VALID_STATUSES",
    "MemoryError",
    "MemoryItem",
    "MemorySecretError",
    "add_memory",
    "approve_all_drafts",
    "approve_memory",
    "archive_memory",
    "build_memory_view",
    "compute_duplicate_pairs",
    "delete_memory",
    "find_duplicates",
    "get_memory",
    "import_legacy_memories",
    "list_memory",
    "load_scope_rules",
    "merge_memories",
    "normalize_scope",
    "resolve_cwd_scopes",
    "search_memory",
    "sync_memories",
    "update_memory",
]
