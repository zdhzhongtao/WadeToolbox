"""Read-only duplicate file scanning.

Pipeline:

1. Walk the root (recursive or top-level), collect regular files that match
   extension / size filters; symlinks are skipped, nothing is modified.
2. Group candidates by byte size — files with a unique size can never match.
3. Hash only size-collision candidates with SHA-256 (chunked read), then group
   by digest; groups with more than one file are duplicates.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

CHUNK_SIZE = 1 << 20  # 1 MiB


@dataclass(frozen=True)
class FileRecord:
    abs_path: Path
    rel_path: str
    size: int
    mtime_ns: int


@dataclass
class DuplicateGroup:
    digest: str
    size: int
    files: list[FileRecord] = field(default_factory=list)

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def wasted_bytes(self) -> int:
        """Bytes that could be freed if all but one copy were removed."""
        return self.size * (len(self.files) - 1)


@dataclass
class ScanResult:
    root: Path
    scanned_files: int = 0
    skipped_empty: int = 0
    skipped_symlinks: int = 0
    skipped_excluded: int = 0
    skipped_unreadable: int = 0
    candidate_files: int = 0
    groups: list[DuplicateGroup] = field(default_factory=list)

    @property
    def duplicate_groups(self) -> int:
        return len(self.groups)

    @property
    def duplicate_files(self) -> int:
        return sum(len(group.files) for group in self.groups)

    @property
    def wasted_bytes(self) -> int:
        return sum(group.wasted_bytes for group in self.groups)


def _normalize_extensions(extensions: Sequence[str]) -> set[str]:
    normalized: set[str] = set()
    for ext in extensions:
        value = ext.strip().lower()
        if not value:
            continue
        if not value.startswith("."):
            value = "." + value
        normalized.add(value)
    return normalized


def _normalize_excludes(excludes: Sequence[str]) -> set[str]:
    return {item.strip().lower().replace("\\", "/").strip("/") for item in excludes if item.strip()}


def hash_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file, read in fixed-size chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _iter_records(
    root: Path,
    *,
    recursive: bool,
    excludes: set[str],
    extensions: set[str],
    min_size: int,
) -> tuple[list[FileRecord], ScanResult]:
    records: list[FileRecord] = []
    result = ScanResult(root=root)

    if root.is_file():
        entries = [root]
    elif recursive:
        entries = list(root.rglob("*"))
    else:
        entries = list(root.iterdir())

    for entry in entries:
        if entry.is_symlink():
            result.skipped_symlinks += 1
            continue
        if entry.is_dir():
            continue

        try:
            stat = entry.stat()
        except OSError:
            result.skipped_unreadable += 1
            continue

        rel = entry.relative_to(root) if root.is_dir() else Path(entry.name)
        rel_parts = [part.lower() for part in rel.parts[:-1]]
        if excludes.intersection(rel_parts):
            result.skipped_excluded += 1
            continue

        if extensions and entry.suffix.lower() not in extensions:
            continue

        size = stat.st_size
        if size == 0:
            result.skipped_empty += 1
            continue
        if size < min_size:
            continue

        records.append(
            FileRecord(
                abs_path=entry,
                rel_path=rel.as_posix(),
                size=size,
                mtime_ns=stat.st_mtime_ns,
            )
        )

    result.scanned_files = len(records)
    return records, result


def scan(
    root: Path | str,
    *,
    recursive: bool = True,
    exclude: Sequence[str] | None = None,
    extensions: Sequence[str] | None = None,
    min_size: int = 1,
) -> ScanResult:
    """Scan ``root`` and return the grouped duplicate-file result.

    The function is strictly read-only: it opens files for hashing but never
    deletes, moves, or rewrites anything.
    """
    root_path = Path(root).expanduser().resolve()
    excludes = _normalize_excludes(exclude or [])
    extension_filter = _normalize_extensions(extensions or [])

    records, result = _iter_records(
        root_path,
        recursive=recursive,
        excludes=excludes,
        extensions=extension_filter,
        min_size=min_size,
    )

    size_groups: dict[int, list[FileRecord]] = {}
    for record in records:
        size_groups.setdefault(record.size, []).append(record)

    candidates = [record for group in size_groups.values() if len(group) > 1 for record in group]
    result.candidate_files = len(candidates)

    digest_groups: dict[str, list[FileRecord]] = {}
    for record in candidates:
        try:
            digest = hash_file(record.abs_path)
        except OSError:
            result.skipped_unreadable += 1
            continue
        digest_groups.setdefault(digest, []).append(record)

    groups: list[DuplicateGroup] = []
    for digest, files in digest_groups.items():
        if len(files) < 2:
            continue
        files.sort(key=lambda item: item.rel_path)
        groups.append(DuplicateGroup(digest=digest, size=files[0].size, files=files))

    groups.sort(key=lambda group: (-group.wasted_bytes, group.digest))
    result.groups = groups
    return result
