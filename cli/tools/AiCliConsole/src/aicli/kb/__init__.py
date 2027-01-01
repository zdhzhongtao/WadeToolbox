"""Phase-1 AI knowledge base: capture (archive/jot), ledger dedupe, weekly report."""

from __future__ import annotations

from .archive import (
    RECOMMEND_THRESHOLD,
    archive_list,
    archive_scan,
    archive_status,
    find_current_source_file,
    jot_note,
    load_sessions,
    read_clipboard_text,
    save_archive,
)
from .ledger import load_ledger, saved_entries, source_label
from .report import build_archive_view, build_report, inbox_stats, render_report_markdown
from .vault import (
    DEFAULT_VAULT,
    INBOX_DIR,
    KbError,
    ensure_skeleton,
    inbox_dir,
    ledger_path,
    resolve_vault,
    weekly_dir,
)

__all__ = [
    "DEFAULT_VAULT",
    "INBOX_DIR",
    "KbError",
    "RECOMMEND_THRESHOLD",
    "archive_list",
    "archive_scan",
    "archive_status",
    "build_archive_view",
    "build_report",
    "ensure_skeleton",
    "find_current_source_file",
    "inbox_dir",
    "inbox_stats",
    "jot_note",
    "ledger_path",
    "load_ledger",
    "load_sessions",
    "read_clipboard_text",
    "render_report_markdown",
    "resolve_vault",
    "save_archive",
    "saved_entries",
    "source_label",
    "weekly_dir",
]
