"""Shared constants, dataclasses, and domain error for ContextPack (`aicli pack`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PACK_MARKER_START = "<!-- aicli:context-pack:start -->"
PACK_MARKER_END = "<!-- aicli:context-pack:end -->"
MAX_PACK_BACKUPS = 20
MAX_FILE_BYTES = 1_048_576  # 1 MB

PACK_TARGETS: tuple[str, ...] = ("claude", "codex", "gemini", "copilot")
TARGET_FILENAMES: dict[str, str] = {
    "claude": "CLAUDE.md",
    "codex": "AGENTS.md",
    "gemini": "GEMINI.md",
    "copilot": ".github/copilot-instructions.md",
}

IGNORED_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    "bin",
    "obj",
    "target",
    "dist",
    ".venv",
    "__pycache__",
    "packages",
    ".vs",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".idea",
    "testresults",
})

SENSITIVE_FILE_PATTERNS: tuple[str, ...] = (
    ".env*",
    "*.pfx",
    "*.pem",
    "*.key",
    "id_ed25519*",
    "secrets.*",
    "credentials.*",
    "*.dat",
)


class PackError(ValueError):
    """Domain error raised for ContextPack validation, scanning, or injection safety failures."""


@dataclass
class SymbolInfo:
    kind: str  # "class" | "interface" | "struct" | "record" | "enum" | "trait" | "type" | "function" | "method" | "table" | "view" | "procedure" | "trigger" | "index" | "route"
    name: str
    signature: str = ""
    line: int = 0
    parent: str = ""
    exported: bool = True

    def format_short(self) -> str:
        sig = (self.signature or self.name).strip()
        return sig

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "signature": self.signature,
            "line": self.line,
            "parent": self.parent,
            "exported": self.exported,
        }


@dataclass
class FileSummary:
    rel_path: str
    language: str
    size_bytes: int
    line_count: int = 0
    raw_tokens: int = 0
    oversized: bool = False
    is_binary: bool = False
    is_entry: bool = False
    is_manifest: bool = False
    is_test: bool = False
    docstring: str = ""
    namespaces: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    hotspot_score: int = 0
    weight: float = 0.0
    task_matches: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "language": self.language,
            "size_bytes": self.size_bytes,
            "line_count": self.line_count,
            "raw_tokens": self.raw_tokens,
            "oversized": self.oversized,
            "is_binary": self.is_binary,
            "is_entry": self.is_entry,
            "is_manifest": self.is_manifest,
            "is_test": self.is_test,
            "docstring": self.docstring,
            "namespaces": list(self.namespaces),
            "imports": list(self.imports),
            "symbols": [s.to_dict() for s in self.symbols],
            "routes": list(self.routes),
            "hotspot_score": self.hotspot_score,
            "weight": round(self.weight, 2),
            "task_matches": self.task_matches,
        }


@dataclass
class ManifestInfo:
    rel_path: str
    kind: str  # "package.json" | "pyproject.toml" | "csproj" | "Cargo.toml" | "plugin.json" | "web_manifest.json" | "readme"
    name: str = ""
    version: str = ""
    description: str = ""
    tech_stack: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "kind": self.kind,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "tech_stack": list(self.tech_stack),
            "commands": list(self.commands),
            "dependencies": list(self.dependencies),
            "summary": self.summary,
        }


@dataclass
class ScanResult:
    repo_path: Path
    repo_name: str
    files: list[FileSummary] = field(default_factory=list)
    directories: list[str] = field(default_factory=list)
    manifests: list[ManifestInfo] = field(default_factory=list)
    readme_summary: str = ""
    language_counts: dict[str, int] = field(default_factory=dict)
    language_bytes: dict[str, int] = field(default_factory=dict)
    total_raw_tokens: int = 0
    total_bytes: int = 0
    skipped_sensitive: int = 0
    skipped_symlinks: int = 0
    skipped_ignored_dirs: int = 0
    skipped_unreadable: int = 0
    oversized_files: list[dict[str, Any]] = field(default_factory=list)
    binary_count: int = 0
    scan_duration_ms: int = 0


@dataclass
class GitHotspotResult:
    available: bool
    reason: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    duration_ms: int = 0

    def top(self, limit: int = 20) -> list[dict[str, Any]]:
        ranked = sorted(self.counts.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [{"path": p, "changes": c} for p, c in ranked]

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "reason": self.reason,
            "tracked_files": len(self.counts),
            "duration_ms": self.duration_ms,
            "top_files": self.top(20),
        }


@dataclass
class PackBuildResult:
    repo_path: str
    repo_name: str
    budget: int
    effective_budget: int
    estimated_tokens: int
    raw_tokens: int
    compression_ratio: float
    task: str
    markdown: str
    file_count: int
    included_files: int
    symbol_count: int
    language_counts: dict[str, int]
    entry_files: list[str]
    skipped_sensitive: int
    skipped_symlinks: int
    skipped_unreadable: int
    oversized_count: int
    git_hotspots: dict[str, Any]
    duration_ms: int
    tier_tokens: dict[str, int]


@dataclass
class PackBackupEntry:
    backup_id: str
    repo_slug: str
    target: str
    file_path: Path
    target_path: str
    size: int
    sha256: str
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "repo_slug": self.repo_slug,
            "target": self.target,
            "file": str(self.file_path),
            "target_path": self.target_path,
            "size": self.size,
            "sha256": self.sha256,
            "created_at": self.created_at,
        }
