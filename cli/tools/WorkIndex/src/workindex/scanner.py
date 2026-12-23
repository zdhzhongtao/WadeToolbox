"""Read-only filesystem scanner with directory exclusion, ignore rules,
extension whitelist, size limits, and binary detection helpers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import fnmatch
import os
from pathlib import Path
import re
import stat as stat_mod
import threading

from .config import Config, normalize_ext

_DEFAULT_SCAN_WORKERS = 8


@dataclass(slots=True)
class CandidateFile:
    abs_path: str
    rel_path: str  # forward-slash separated relative to root
    project: str
    ext: str
    size: int
    mtime_ns: int


@dataclass(slots=True)
class ScanFailure:
    rel_path: str
    reason: str
    size: int


@dataclass(slots=True)
class ScanResult:
    candidates: list[CandidateFile] = field(default_factory=list)
    failures: list[ScanFailure] = field(default_factory=list)
    image_candidates: list[CandidateFile] = field(default_factory=list)
    image_failures: list[ScanFailure] = field(default_factory=list)
    failed_dirs: list[str] = field(default_factory=list)  # 访问失败目录的相对路径（用于保护孤儿清理）
    skipped_dirs: int = 0
    skipped_ignored: int = 0
    skipped_ext: int = 0
    skipped_symlinks: int = 0
    scanned_files: int = 0


def has_utf16_bom(data: bytes) -> bool:
    """Return True if bytes start with a UTF-16LE/BE BOM (excluding UTF-32LE)."""
    if data.startswith(b"\xff\xfe\x00\x00"):
        return False
    return data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff")


def is_binary_bytes(data: bytes) -> bool:
    """Detect binary data via NUL byte check while sparing UTF-16 BOM text."""
    if not data:
        return False
    if has_utf16_bom(data):
        return False
    return b"\x00" in data


def project_from_rel_path(rel_path: str) -> str:
    """Return first directory segment of a forward-slash relative path."""
    idx = rel_path.find("/")
    if idx <= 0:
        return "."
    return rel_path[:idx]


class _IgnoreMatcher:
    """Fast matcher splitting simple suffix/prefix globs from regex fallback."""

    __slots__ = ("_suffixes", "_prefixes", "_regex")

    def __init__(self, patterns_lower: tuple[str, ...]) -> None:
        suffixes: list[str] = []
        prefixes: list[str] = []
        complex_patterns: list[str] = []
        for pat in patterns_lower:
            if pat.startswith("*") and not any(ch in pat[1:] for ch in ("*", "?", "[")):
                suffixes.append(pat[1:])
            elif pat.endswith("*") and not any(ch in pat[:-1] for ch in ("*", "?", "[")):
                prefixes.append(pat[:-1])
            else:
                complex_patterns.append(fnmatch.translate(pat))
        self._suffixes = tuple(suffixes)
        self._prefixes = tuple(prefixes)
        self._regex = re.compile("|".join(f"(?:{p})" for p in complex_patterns)) if complex_patterns else None

    def matches(self, lower_name: str) -> bool:
        if self._suffixes and lower_name.endswith(self._suffixes):
            return True
        if self._prefixes and lower_name.startswith(self._prefixes):
            return True
        if self._regex is not None and self._regex.match(lower_name):
            return True
        return False


def _should_skip_link_or_junction(entry: os.DirEntry[str], is_dir: bool) -> bool:
    """Skip symlinks and directory junctions to avoid cycles or root escapes.

    Avoids blindly skipping OneDrive cloud-placeholder files that carry
    FILE_ATTRIBUTE_REPARSE_POINT without being symlinks or junctions.
    """
    try:
        if entry.is_symlink():
            return True
        if is_dir:
            if hasattr(entry, "is_junction") and entry.is_junction():
                return True
            st = entry.stat(follow_symlinks=False)
            attrs = getattr(st, "st_file_attributes", 0)
            reparse_flag = getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if attrs & reparse_flag:
                return True
    except OSError:
        return True
    return False


def scan_directory(cfg: Config, *, workers: int = _DEFAULT_SCAN_WORKERS) -> ScanResult:
    """Walk cfg.root strictly read-only and classify files (multi-threaded os.scandir)."""
    root_path = Path(cfg.root).resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"Index root does not exist: {root_path}")
    if not root_path.is_dir():
        raise NotADirectoryError(f"Index root is not a directory: {root_path}")

    exclude_dirs_lower = frozenset(d.strip().lower() for d in cfg.exclude_dirs if d.strip())
    ignore_patterns_lower = tuple(p.strip().lower() for p in cfg.ignore_files if p.strip())
    ignore_matcher = _IgnoreMatcher(ignore_patterns_lower)
    allowed_exts = frozenset(normalize_ext(e) for e in cfg.effective_extensions() if normalize_ext(e))
    ocr_enabled = bool(cfg.ocr_enabled)
    ocr_exts = frozenset(normalize_ext(e) for e in cfg.ocr_extensions if normalize_ext(e)) if ocr_enabled else frozenset()
    ocr_prefixes = tuple(
        p.replace("\\", "/").strip().strip("/").lower()
        for p in cfg.ocr_include_prefixes
        if p.strip()
    )
    ocr_match_all = not ocr_prefixes or any(p in ("*", ".") for p in ocr_prefixes)
    ocr_max_bytes = max(1, int(cfg.ocr_max_file_bytes))
    default_max = cfg.max_file_bytes
    ext_max_map = {normalize_ext(k): v for k, v in cfg.ext_max_bytes.items()}

    root_str = str(root_path)
    queue: list[tuple[str, str]] = [(root_str, "")]
    active = 0
    done = False
    cond = threading.Condition()

    worker_results: list[ScanResult] = []
    results_lock = threading.Lock()
    worker_errors: list[BaseException] = []
    num_workers = max(1, min(workers, os.cpu_count() or 4))

    def worker() -> None:
        nonlocal active, done
        local = ScanResult()
        local_cands = local.candidates
        local_fails = local.failures
        local_img_cands = local.image_candidates
        local_img_fails = local.image_failures
        local_dirs_to_push: list[tuple[str, str]] = []

        while True:
            with cond:
                if local_dirs_to_push:
                    queue.extend(local_dirs_to_push)
                    local_dirs_to_push.clear()
                    cond.notify_all()
                while not queue and not done:
                    if active == 0:
                        done = True
                        cond.notify_all()
                        break
                    cond.wait()
                if done:
                    break
                current_dir, current_rel = queue.pop()
                active += 1

            try:
                try:
                    with os.scandir(current_dir) as it:
                        for entry in it:
                            name = entry.name
                            rel_path = f"{current_rel}/{name}" if current_rel else name

                            try:
                                is_dir = entry.is_dir(follow_symlinks=False)
                            except OSError as exc:
                                local_fails.append(
                                    ScanFailure(rel_path=rel_path, reason=f"stat_error: {exc.strerror or exc}", size=0)
                                )
                                continue

                            if is_dir:
                                if name.lower() in exclude_dirs_lower:
                                    local.skipped_dirs += 1
                                    continue
                                if _should_skip_link_or_junction(entry, True):
                                    # 符号链接/目录联接单独计数，避免与排除规则混在一起
                                    local.skipped_symlinks += 1
                                    continue
                                local_dirs_to_push.append((entry.path, rel_path))
                                continue

                            local.scanned_files += 1
                            if _should_skip_link_or_junction(entry, False):
                                local.skipped_symlinks += 1
                                continue
                            lower_name = name.lower()

                            # Ignore sensitive/noisy files BEFORE extension check so .env* etc.
                            # never enter docs, docs_fts, or failures.
                            if ignore_matcher.matches(lower_name):
                                local.skipped_ignored += 1
                                continue

                            dot = lower_name.rfind(".")
                            if dot <= 0:
                                # Dot-only or extensionless files (e.g., ".gitignore", "LICENSE").
                                # Preserve splitext semantics for non-leading-dot extensions.
                                ext = ""
                            else:
                                ext = lower_name[dot:]
                            if not ext or ext not in allowed_exts:
                                if ocr_enabled and ext in ocr_exts:
                                    rel_lower = rel_path.lower()
                                    if ocr_match_all or any(
                                        rel_lower == pref or rel_lower.startswith(pref + "/")
                                        for pref in ocr_prefixes
                                    ):
                                        try:
                                            st = entry.stat(follow_symlinks=False)
                                        except OSError as exc:
                                            local_img_fails.append(
                                                ScanFailure(rel_path=rel_path, reason=f"stat_error: {exc.strerror or exc}", size=0)
                                            )
                                            continue
                                        if st.st_size > ocr_max_bytes:
                                            limit_mb = ocr_max_bytes / (1024 * 1024)
                                            local_img_fails.append(
                                                ScanFailure(
                                                    rel_path=rel_path,
                                                    reason=f"size_limit_exceeded ({st.st_size} > {ocr_max_bytes} bytes / {limit_mb:.1f} MB)",
                                                    size=st.st_size,
                                                )
                                            )
                                            continue
                                        local_img_cands.append(
                                            CandidateFile(
                                                abs_path=entry.path,
                                                rel_path=rel_path,
                                                project=project_from_rel_path(rel_path),
                                                ext=ext,
                                                size=st.st_size,
                                                mtime_ns=st.st_mtime_ns,
                                            )
                                        )
                                        continue
                                local.skipped_ext += 1
                                continue

                            try:
                                st = entry.stat(follow_symlinks=False)
                            except OSError as exc:
                                local_fails.append(
                                    ScanFailure(rel_path=rel_path, reason=f"stat_error: {exc.strerror or exc}", size=0)
                                )
                                continue

                            max_bytes = ext_max_map.get(ext, default_max)
                            if st.st_size > max_bytes:
                                limit_mb = max_bytes / (1024 * 1024)
                                local_fails.append(
                                    ScanFailure(
                                        rel_path=rel_path,
                                        reason=f"size_limit_exceeded ({st.st_size} > {max_bytes} bytes / {limit_mb:.1f} MB)",
                                        size=st.st_size,
                                    )
                                )
                                continue

                            local_cands.append(
                                CandidateFile(
                                    abs_path=entry.path,
                                    rel_path=rel_path,
                                    project=project_from_rel_path(rel_path),
                                    ext=ext,
                                    size=st.st_size,
                                    mtime_ns=st.st_mtime_ns,
                                )
                            )
                except OSError as exc:
                    rel_label = current_rel or "."
                    local_fails.append(
                        ScanFailure(rel_path=rel_label, reason=f"dir_access_error: {exc.strerror or exc}", size=0)
                    )
                    local.failed_dirs.append(rel_label)
            except BaseException as exc:  # pragma: no cover - 防御：工作线程异常需上报而非静默丢文件
                with results_lock:
                    worker_errors.append(exc)
                break
            finally:
                with cond:
                    if local_dirs_to_push:
                        queue.extend(local_dirs_to_push)
                        local_dirs_to_push.clear()
                    active -= 1
                    if active == 0 and not queue:
                        done = True
                    cond.notify_all()

        with results_lock:
            worker_results.append(local)

    if num_workers == 1:
        worker()
    else:
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(num_workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    if worker_errors:
        raise worker_errors[0]

    merged = ScanResult()
    for part in worker_results:
        merged.candidates.extend(part.candidates)
        merged.failures.extend(part.failures)
        merged.image_candidates.extend(part.image_candidates)
        merged.image_failures.extend(part.image_failures)
        merged.failed_dirs.extend(part.failed_dirs)
        merged.skipped_dirs += part.skipped_dirs
        merged.skipped_ignored += part.skipped_ignored
        merged.skipped_ext += part.skipped_ext
        merged.skipped_symlinks += part.skipped_symlinks
        merged.scanned_files += part.scanned_files

    merged.candidates.sort(key=lambda c: c.rel_path.lower())
    merged.image_candidates.sort(key=lambda c: c.rel_path.lower())
    merged.failures.sort(key=lambda f: f.rel_path.lower())
    return merged
