"""Read-only aggregation payload for WadeCliHub's `pack-view` page."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import AppPaths
from .budget import compile_context_pack
from .injector import list_pack_backups
from .models import (
    PACK_MARKER_END,
    PACK_MARKER_START,
    PACK_TARGETS,
    TARGET_FILENAMES,
    PackError,
)


def _list_recent_reports(reports_dir: Path, limit: int = 12) -> list[dict[str, Any]]:
    if not reports_dir.exists() or not reports_dir.is_dir():
        return []
    found: list[tuple[float, Path]] = []
    for p in reports_dir.glob("pack-*.md"):
        try:
            st = p.stat()
            found.append((st.st_mtime, p))
        except OSError:
            continue
    found.sort(key=lambda kv: -kv[0])
    out: list[dict[str, Any]] = []
    for mtime, p in found[:limit]:
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        out.append({
            "name": p.name,
            "path": str(p),
            "size_bytes": size,
            "modified_at": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return out


def _inspect_target_files(repo_path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for tid in PACK_TARGETS:
        fname = TARGET_FILENAMES[tid]
        fp = repo_path / fname
        exists = fp.is_file()
        has_block = False
        size = 0
        if exists:
            try:
                raw = fp.read_bytes()
                size = len(raw)
                has_block = (
                    PACK_MARKER_START.encode("utf-8") in raw
                    and PACK_MARKER_END.encode("utf-8") in raw
                )
            except OSError:
                pass
        items.append({
            "target": tid,
            "filename": fname,
            "path": str(fp),
            "exists": exists,
            "has_managed_block": has_block,
            "size_bytes": size,
        })
    return items


def build_pack_view(
    paths: AppPaths,
    *,
    repo: str = "",
    budget: int = 16000,
    task: str = "",
) -> dict[str, Any]:
    """Build JSON view state for `webui/views/pack.js` without writing any file."""
    reports = _list_recent_reports(paths.reports_dir)
    repo_str = (repo or "").strip()
    if not repo_str:
        return {
            "ok": True,
            "has_repo": False,
            "repo_path": "",
            "budget": budget,
            "task": task,
            "reports_dir": str(paths.reports_dir),
            "pack_backups_dir": str(paths.pack_backups_dir),
            "recent_reports": reports,
            "target_files": [],
            "backups": [],
            "preview_markdown": "",
            "stats": None,
            "error": "",
        }

    repo_path = Path(repo_str)
    try:
        compiled = compile_context_pack(repo_path, budget=budget, task=task)
    except PackError as exc:
        return {
            "ok": True,
            "has_repo": False,
            "repo_path": repo_str,
            "budget": budget,
            "task": task,
            "reports_dir": str(paths.reports_dir),
            "pack_backups_dir": str(paths.pack_backups_dir),
            "recent_reports": reports,
            "target_files": [],
            "backups": [],
            "preview_markdown": "",
            "stats": None,
            "error": str(exc),
        }

    resolved = Path(compiled.repo_path)
    return {
        "ok": True,
        "has_repo": True,
        "repo_path": compiled.repo_path,
        "repo_name": compiled.repo_name,
        "budget": compiled.budget,
        "effective_budget": compiled.effective_budget,
        "task": compiled.task,
        "reports_dir": str(paths.reports_dir),
        "pack_backups_dir": str(paths.pack_backups_dir),
        "recent_reports": reports,
        "target_files": _inspect_target_files(resolved),
        "backups": [b.to_dict() for b in list_pack_backups(paths, resolved)[:12]],
        "preview_markdown": compiled.markdown,
        "stats": {
            "file_count": compiled.file_count,
            "included_files": compiled.included_files,
            "symbol_count": compiled.symbol_count,
            "raw_tokens": compiled.raw_tokens,
            "estimated_tokens": compiled.estimated_tokens,
            "compression_ratio": compiled.compression_ratio,
            "language_counts": compiled.language_counts,
            "entry_files": compiled.entry_files,
            "skipped_sensitive": compiled.skipped_sensitive,
            "skipped_symlinks": compiled.skipped_symlinks,
            "skipped_unreadable": compiled.skipped_unreadable,
            "oversized_count": compiled.oversized_count,
            "git_hotspots": compiled.git_hotspots,
            "tier_tokens": compiled.tier_tokens,
            "duration_ms": compiled.duration_ms,
        },
        "error": "",
    }
