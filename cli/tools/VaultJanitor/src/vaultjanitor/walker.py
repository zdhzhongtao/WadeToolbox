"""库遍历器：os.scandir 高速递归遍历、排除规则与文件分类。"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path

from .config import VaultConfig
from .models import FileEntry


@dataclass
class WalkResult:
    entries: list[FileEntry] = field(default_factory=list)
    notes: list[FileEntry] = field(default_factory=list)
    html_files: list[FileEntry] = field(default_factory=list)
    attachments: list[FileEntry] = field(default_factory=list)
    skipped_dirs: list[str] = field(default_factory=list)
    symlinks_skipped: list[str] = field(default_factory=list)
    dir_count: int = 0
    errors: list[str] = field(default_factory=list)
    total_bytes: int = 0


def _build_exclude_matcher(exclude_dirs: list[str]) -> tuple[set[str], set[str]]:
    """拆分为单段目录名集合与多段相对路径集合（均为小写）。"""
    single_names: set[str] = set()
    rel_paths: set[str] = set()
    for raw in exclude_dirs:
        norm = raw.replace("\\", "/").strip("/")
        if not norm:
            continue
        low = norm.lower()
        if "/" in low:
            rel_paths.add(low)
        else:
            single_names.add(low)
    # 硬边界兜底
    single_names.add(".obsidian")
    return single_names, rel_paths


def walk_vault(cfg: VaultConfig) -> WalkResult:
    """只读遍历笔记库；附件仅采集目录项 stat，绝不读取文件内容。"""
    vault_root = cfg.vault_path.resolve()
    if not vault_root.is_dir():
        raise FileNotFoundError(f"笔记库目录不存在: {vault_root}")

    md_exts = set(cfg.markdown_exts)
    html_exts = set(cfg.html_exts)
    ex_names, ex_paths = _build_exclude_matcher(cfg.effective_exclude_dirs())

    result = WalkResult()
    stack: list[tuple[str, str]] = [(str(vault_root), "")]

    while stack:
        abs_dir, rel_dir = stack.pop()
        result.dir_count += 1
        try:
            with os.scandir(abs_dir) as it:
                for de in it:
                    name = de.name
                    rel_path = f"{rel_dir}/{name}" if rel_dir else name
                    rel_low = rel_path.lower()
                    name_low = name.lower()

                    try:
                        is_link = de.is_symlink() or (
                            hasattr(de, "is_junction") and de.is_junction()
                        )
                    except OSError:
                        is_link = False
                    if is_link:
                        # 符号链接不跟随（避免循环/逃逸），单独计数并在报告与 CLI 提示，不再静默消失
                        result.symlinks_skipped.append(rel_path)
                        continue

                    try:
                        is_dir = de.is_dir(follow_symlinks=False)
                    except OSError as exc:
                        result.errors.append(f"{rel_path}: {exc}")
                        continue

                    if is_dir:
                        if name_low in ex_names or _matches_exclude_path(rel_low, ex_paths):
                            result.skipped_dirs.append(rel_path)
                            continue
                        stack.append((de.path, rel_path))
                        continue

                    try:
                        is_file = de.is_file(follow_symlinks=False)
                    except OSError as exc:
                        result.errors.append(f"{rel_path}: {exc}")
                        continue
                    if not is_file:
                        continue

                    try:
                        st = de.stat(follow_symlinks=False)
                    except OSError as exc:
                        result.errors.append(f"{rel_path}: {exc}")
                        continue

                    stem, ext = os.path.splitext(name)
                    ext_low = ext.lower()
                    top_zone = rel_path.split("/", 1)[0] if "/" in rel_path else "(root)"

                    if ext_low in md_exts:
                        kind = "note"
                    elif ext_low in html_exts:
                        kind = "html"
                    else:
                        kind = "attachment"

                    entry = FileEntry(
                        rel_path=rel_path,
                        abs_path=de.path,
                        name=name,
                        stem=stem,
                        ext=ext_low,
                        size=st.st_size,
                        mtime_ns=st.st_mtime_ns,
                        kind=kind,
                        top_zone=top_zone,
                    )
                    result.entries.append(entry)
                    result.total_bytes += st.st_size
                    if kind == "note":
                        result.notes.append(entry)
                    elif kind == "html":
                        result.html_files.append(entry)
                    else:
                        result.attachments.append(entry)
        except OSError as exc:
            result.errors.append(f"{rel_dir or '.'}: {exc}")

    # 稳定排序便于报告与对比
    result.entries.sort(key=lambda e: e.rel_key)
    result.notes.sort(key=lambda e: e.rel_key)
    result.html_files.sort(key=lambda e: e.rel_key)
    result.attachments.sort(key=lambda e: e.rel_key)
    result.skipped_dirs.sort(key=lambda s: s.lower())
    result.symlinks_skipped.sort(key=lambda s: s.lower())
    return result


def _matches_exclude_path(rel_low: str, ex_paths: set[str]) -> bool:
    """多段排除规则既匹配相对路径完全相等，也匹配其任意层级的子路径（如 a/b 命中 x/a/b）。"""
    if not ex_paths:
        return False
    if rel_low in ex_paths:
        return True
    return any(rel_low.endswith("/" + p) for p in ex_paths)
