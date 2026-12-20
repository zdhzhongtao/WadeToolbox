"""Opaque artifact registry with strict artifact_dirs allowlist and sandbox CSP."""

from __future__ import annotations

import mimetypes
import secrets
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import expand_path_template, is_path_within

HTML_SANDBOX_CSP = (
    "sandbox allow-scripts; default-src 'none'; "
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:"
)

_EXT_KIND_MAP = {
    ".html": "html",
    ".htm": "html",
    ".json": "json",
    ".jsonl": "json",
    ".csv": "csv",
    ".md": "text",
    ".txt": "text",
    ".log": "text",
}


@dataclass(frozen=True)
class ArtifactEntry:
    id: str
    name: str
    label: str
    kind: str
    size: int
    path: Path
    mime: str
    temporary: bool = False

    def to_public_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "label": self.label,
            "kind": self.kind,
            "size": self.size,
            "url": f"/api/artifacts/{self.id}",
        }


def _infer_mime(path: Path, kind: str) -> str:
    if kind == "html":
        return "text/html; charset=utf-8"
    if kind == "json":
        return "application/json; charset=utf-8"
    if kind == "csv":
        return "text/csv; charset=utf-8"
    if kind == "text":
        return "text/plain; charset=utf-8"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


class ArtifactRegistry:
    """Thread-safe registry mapping opaque IDs to allowlisted local files."""

    def __init__(self, tmp_dir: Path) -> None:
        self.tmp_dir = tmp_dir
        self._entries: dict[str, ArtifactEntry] = {}
        self._lock = threading.Lock()

    def register_file(
        self,
        raw_path: str,
        *,
        label: str,
        allowed_dirs: list[str],
    ) -> ArtifactEntry | None:
        """Register an existing file only if it resolves strictly inside allowed_dirs."""
        if not raw_path or not isinstance(raw_path, str):
            return None
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            return None
        roots = [expand_path_template(d) for d in allowed_dirs if isinstance(d, str) and d.strip()]
        if not roots or not is_path_within(candidate, roots):
            return None
        try:
            resolved = candidate.resolve(strict=True)
            if not resolved.is_file():
                return None
            # Re-check resolved target against roots (guards against symlink escapes)
            if not is_path_within(resolved, roots):
                return None
            size = resolved.stat().st_size
        except OSError:
            return None
        kind = _EXT_KIND_MAP.get(resolved.suffix.lower(), "file")
        entry = ArtifactEntry(
            id=f"art_{secrets.token_urlsafe(12)}",
            name=resolved.name,
            label=label,
            kind=kind,
            size=size,
            path=resolved,
            mime=_infer_mime(resolved, kind),
            temporary=False,
        )
        with self._lock:
            self._entries[entry.id] = entry
        return entry

    def register_temp_bytes(self, data: bytes, *, suffix: str = ".txt", label: str = "完整原始输出") -> ArtifactEntry:
        """Spool oversized raw output to tmp_dir and return an opaque artifact entry."""
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        art_id = f"art_{secrets.token_urlsafe(12)}"
        file_path = self.tmp_dir / f"{art_id}{suffix}"
        file_path.write_bytes(data)
        kind = _EXT_KIND_MAP.get(suffix.lower(), "text")
        entry = ArtifactEntry(
            id=art_id,
            name=file_path.name,
            label=label,
            kind=kind,
            size=len(data),
            path=file_path,
            mime=_infer_mime(file_path, kind),
            temporary=True,
        )
        with self._lock:
            self._entries[art_id] = entry
        return entry

    def get(self, artifact_id: str) -> ArtifactEntry | None:
        with self._lock:
            entry = self._entries.get(artifact_id)
        if entry is None or not entry.path.is_file():
            return None
        return entry

    def cleanup_tmp(self) -> None:
        """Delete temporary output directory on graceful shutdown."""
        with self._lock:
            self._entries = {k: v for k, v in self._entries.items() if not v.temporary}
        if self.tmp_dir.exists():
            shutil.rmtree(self.tmp_dir, ignore_errors=True)
