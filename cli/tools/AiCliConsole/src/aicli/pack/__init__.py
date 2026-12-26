"""Phase 3 ContextPack: zero-dependency repository context compiler & safe injector."""

from .budget import build_context_pack, compile_context_pack, get_repo_stats
from .git_hotspot import collect_git_hotspots
from .injector import (
    inject_context_pack,
    list_pack_backups,
    merge_context_pack_bytes,
    restore_pack_backup,
)
from .models import (
    IGNORED_DIRS,
    MAX_FILE_BYTES,
    MAX_PACK_BACKUPS,
    PACK_MARKER_END,
    PACK_MARKER_START,
    PACK_TARGETS,
    SENSITIVE_FILE_PATTERNS,
    TARGET_FILENAMES,
    PackError,
)
from .scanner import (
    detect_language,
    estimate_tokens,
    is_ignored_dir,
    is_sensitive_filename,
    scan_repository,
)
from .view import build_pack_view

__all__ = [
    "IGNORED_DIRS",
    "MAX_FILE_BYTES",
    "MAX_PACK_BACKUPS",
    "PACK_MARKER_END",
    "PACK_MARKER_START",
    "PACK_TARGETS",
    "SENSITIVE_FILE_PATTERNS",
    "TARGET_FILENAMES",
    "PackError",
    "build_context_pack",
    "build_pack_view",
    "collect_git_hotspots",
    "compile_context_pack",
    "detect_language",
    "estimate_tokens",
    "get_repo_stats",
    "inject_context_pack",
    "is_ignored_dir",
    "is_sensitive_filename",
    "list_pack_backups",
    "merge_context_pack_bytes",
    "restore_pack_backup",
    "scan_repository",
]
