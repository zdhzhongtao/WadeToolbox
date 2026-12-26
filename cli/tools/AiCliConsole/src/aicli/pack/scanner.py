"""Safe read-only repository scanner with ignore lists, secret blacklist, symlink/size guards."""

from __future__ import annotations

import fnmatch
import math
import os
import re
import time
from collections import Counter
from pathlib import Path

from .extractors import extract_file_summary, extract_project_metadata
from .models import (
    IGNORED_DIRS,
    MAX_FILE_BYTES,
    SENSITIVE_FILE_PATTERNS,
    FileSummary,
    ManifestInfo,
    PackError,
    ScanResult,
)

_EXT_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyw": "python",
    ".cs": "csharp",
    ".csx": "csharp",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".rs": "rust",
    ".ps1": "powershell",
    ".psm1": "powershell",
    ".psd1": "powershell",
    ".sql": "sql",
    ".json": "json",
    ".jsonc": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".mdx": "markdown",
    ".csproj": "dotnet",
    ".sln": "dotnet",
    ".slnx": "dotnet",
    ".xaml": "dotnet",
    ".props": "dotnet",
    ".targets": "dotnet",
    ".html": "web",
    ".htm": "web",
    ".css": "web",
    ".scss": "web",
    ".svg": "web",
    ".cmd": "shell",
    ".bat": "shell",
    ".sh": "shell",
}

_BINARY_EXTENSIONS: frozenset[str] = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff",
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".zip",
    ".7z", ".tar", ".gz", ".rar", ".whl", ".nupkg",
    ".exe", ".dll", ".pdb", ".so", ".dylib", ".lib", ".a", ".o", ".obj",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".webm",
    ".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".class", ".jar",
    ".snk", ".cer", ".crt", ".der",
})

_MANIFEST_BASENAMES = frozenset({
    "package.json",
    "pyproject.toml",
    "cargo.toml",
    "plugin.json",
    "web_manifest.json",
    "readme.md",
})


def is_sensitive_filename(name: str) -> bool:
    """Return True if filename matches the strict read blacklist."""
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat) for pat in SENSITIVE_FILE_PATTERNS)


def is_ignored_dir(name: str) -> bool:
    """Return True if directory name should be pruned during scan."""
    return name.lower() in IGNORED_DIRS


def detect_language(path: Path | str) -> str:
    """Map a file extension to its normalized language bucket."""
    name = path.name if isinstance(path, Path) else path
    ext = os.path.splitext(name)[1].lower()
    return _EXT_LANGUAGE.get(ext, "other")


def is_symlink_or_junction(path: str, entry: os.DirEntry[str] | None = None) -> bool:
    """Return True if `path` is a symbolic link or Windows directory junction."""
    if entry is not None:
        try:
            if entry.is_symlink():
                return True
            entry_is_junc = getattr(entry, "is_junction", None)
            if callable(entry_is_junc):
                return bool(entry_is_junc())
        except OSError:
            return True
    else:
        try:
            if os.path.islink(path):
                return True
        except OSError:
            return True
    is_junc = getattr(os.path, "isjunction", None)
    if callable(is_junc):
        try:
            if is_junc(path):
                return True
        except OSError:
            return True
    return False


_CJK_RUN_RE = re.compile(r"[\u3000-\u303F\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF\uF900-\uFAFF\uFF00-\uFFEF]+")


def estimate_tokens(text: str) -> int:
    """Conservatively estimate token count: CJK ≈ 1.5/char, ASCII/other ≈ 0.28/char."""
    if not text:
        return 0
    if text.isascii():
        return (len(text) * 28 + 99) // 100
    cjk = sum(m.end() - m.start() for m in _CJK_RUN_RE.finditer(text))
    non_cjk = len(text) - cjk
    return (cjk * 150 + non_cjk * 28 + 99) // 100


def _is_manifest_candidate(name: str) -> bool:
    low = name.lower()
    return low in _MANIFEST_BASENAMES or low.endswith(".csproj")


def _read_text_safe(file_path: str) -> tuple[bool, str]:
    """Read a text file after a 4 KB null-byte binary probe. Returns (is_binary, text)."""
    with open(file_path, "rb") as fh:
        head = fh.read(4096)
        if b"\x00" in head:
            return True, ""
        rest = fh.read()
    raw = head + rest
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return False, raw.decode("utf-8", errors="replace")


def scan_repository(repo_path: Path) -> ScanResult:
    """Strictly read-only scan of `repo_path` respecting ignore dirs, blacklist, symlinks, and 1 MB cap."""
    resolved = Path(repo_path).resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise PackError(f"仓库目录不存在或不是文件夹: {repo_path}")

    t0 = time.perf_counter()
    files: list[FileSummary] = []
    directories: list[str] = []
    manifests: list[ManifestInfo] = []
    readme_summary = ""
    lang_counts: Counter[str] = Counter()
    lang_bytes: Counter[str] = Counter()
    oversized_files: list[dict[str, object]] = []

    skipped_sensitive = 0
    skipped_symlinks = 0
    skipped_ignored_dirs = 0
    skipped_unreadable = 0
    binary_count = 0
    total_raw_tokens = 0
    total_bytes = 0

    root_str = str(resolved)
    stack: list[tuple[str, str]] = [(root_str, "")]

    while stack:
        cur_abs, cur_rel = stack.pop()
        try:
            with os.scandir(cur_abs) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            skipped_unreadable += 1
            continue

        subdirs: list[tuple[str, str]] = []
        for entry in entries:
            if is_symlink_or_junction(entry.path, entry):
                skipped_symlinks += 1
                continue

            name = entry.name
            rel_posix = f"{cur_rel}/{name}" if cur_rel else name

            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue

            if is_dir:
                if is_ignored_dir(name):
                    skipped_ignored_dirs += 1
                    continue
                directories.append(rel_posix)
                subdirs.append((entry.path, rel_posix))
                continue

            if is_sensitive_filename(name):
                skipped_sensitive += 1
                continue

            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue

            size_bytes = st.st_size
            lang = detect_language(name)
            total_bytes += size_bytes

            if size_bytes > MAX_FILE_BYTES:
                est = int(math.ceil(size_bytes * 0.28))
                fs = FileSummary(
                    rel_path=rel_posix,
                    language=lang,
                    size_bytes=size_bytes,
                    raw_tokens=est,
                    oversized=True,
                )
                files.append(fs)
                oversized_files.append({"path": rel_posix, "size_bytes": size_bytes, "language": lang})
                lang_counts[lang] += 1
                lang_bytes[lang] += size_bytes
                total_raw_tokens += est
                continue

            ext = os.path.splitext(name)[1].lower()
            if ext in _BINARY_EXTENSIONS:
                binary_count += 1
                lang_counts["binary"] += 1
                lang_bytes["binary"] += size_bytes
                continue

            try:
                is_bin, text = _read_text_safe(entry.path)
            except OSError:
                skipped_unreadable += 1
                continue

            if is_bin:
                binary_count += 1
                lang_counts["binary"] += 1
                lang_bytes["binary"] += size_bytes
                continue

            raw_tok = estimate_tokens(text)
            summary = extract_file_summary(rel_posix, lang, size_bytes, text, raw_tok)
            files.append(summary)
            lang_counts[lang] += 1
            lang_bytes[lang] += size_bytes
            total_raw_tokens += raw_tok

            if _is_manifest_candidate(name):
                meta = extract_project_metadata(rel_posix, text)
                if meta is not None:
                    if meta.kind == "readme" and not readme_summary:
                        readme_summary = meta.summary
                    else:
                        manifests.append(meta)

        # Reverse so popped in alphabetical order
        for sub in reversed(subdirs):
            stack.append(sub)

    duration_ms = int((time.perf_counter() - t0) * 1000)
    return ScanResult(
        repo_path=resolved,
        repo_name=resolved.name,
        files=files,
        directories=sorted(directories),
        manifests=manifests,
        readme_summary=readme_summary,
        language_counts=dict(sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        language_bytes=dict(sorted(lang_bytes.items(), key=lambda kv: (-kv[1], kv[0]))),
        total_raw_tokens=total_raw_tokens,
        total_bytes=total_bytes,
        skipped_sensitive=skipped_sensitive,
        skipped_symlinks=skipped_symlinks,
        skipped_ignored_dirs=skipped_ignored_dirs,
        skipped_unreadable=skipped_unreadable,
        oversized_files=oversized_files,
        binary_count=binary_count,
        scan_duration_ms=duration_ms,
    )
