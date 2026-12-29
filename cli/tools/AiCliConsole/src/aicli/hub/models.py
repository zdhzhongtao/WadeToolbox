"""Shared dataclasses and error type for AgentConfigHub (`aicli hub`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HUB_MARKER_START = "<!-- aicli:hub:start -->"
HUB_MARKER_END = "<!-- aicli:hub:end -->"
HUB_MANAGED_META_FILE = ".aicli-hub-managed.json"
MAX_HUB_BACKUPS = 20
HUB_KINDS: tuple[str, ...] = ("mcp", "skills", "rules")
VALID_TRANSPORTS: tuple[str, ...] = ("stdio", "http", "sse")
VALID_SKILL_MODES: tuple[str, ...] = ("junction", "copy")


class HubError(ValueError):
    """Domain error raised for AgentConfigHub validation, parsing, or safety violations."""


@dataclass
class McpServerSpec:
    name: str
    transport: str = "stdio"  # "stdio" | "http" | "sse"
    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str = ""
    env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    targets: list[str] = field(default_factory=list)  # empty means all MCP-capable targets
    profiles: list[str] = field(default_factory=lambda: ["default"])
    read_only: bool = False
    description: str = ""

    def applies_to(self, target: str, profile: str | None = None) -> bool:
        if not self.enabled:
            return False
        if self.targets and target not in self.targets:
            return False
        if profile:
            prof_list = self.profiles or ["default"]
            if profile not in prof_list and "all" not in prof_list:
                return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "url": self.url,
            "env": dict(self.env),
            "headers": dict(self.headers),
            "enabled": self.enabled,
            "targets": list(self.targets),
            "profiles": list(self.profiles),
            "read_only": self.read_only,
            "description": self.description,
        }


@dataclass
class SkillCheckResult:
    name: str
    path: str
    valid: bool
    has_skill_md: bool
    frontmatter_name: str = ""
    description: str = ""
    content_hash: str = ""
    file_count: int = 0
    enabled: bool = True
    targets: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "valid": self.valid,
            "has_skill_md": self.has_skill_md,
            "frontmatter_name": self.frontmatter_name,
            "description": self.description,
            "content_hash": self.content_hash,
            "file_count": self.file_count,
            "enabled": self.enabled,
            "targets": list(self.targets),
            "issues": list(self.issues),
        }


@dataclass
class SkillSpec:
    name: str
    source_dir: Path
    description: str = ""
    enabled: bool = True
    targets: list[str] = field(default_factory=list)
    content_hash: str = ""
    file_count: int = 0

    def applies_to(self, target: str) -> bool:
        if not self.enabled:
            return False
        if self.targets and target not in self.targets:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_dir": str(self.source_dir),
            "description": self.description,
            "enabled": self.enabled,
            "targets": list(self.targets),
            "content_hash": self.content_hash,
            "file_count": self.file_count,
        }


@dataclass
class RuleFragment:
    name: str
    path: Path
    line_count: int
    content: str
    order_index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "line_count": self.line_count,
            "size": len(self.content.encode("utf-8")),
            "order_index": self.order_index,
        }


@dataclass(frozen=True)
class TargetCapability:
    id: str
    display_name: str
    supports_mcp: bool
    mcp_format: str  # "json" | "toml" | "yaml" | "unsupported"
    mcp_key_path: str  # e.g. "mcpServers" | "mcp_servers" | ""
    supports_skills: bool
    supports_rules: bool
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "supports_mcp": self.supports_mcp,
            "mcp_format": self.mcp_format,
            "mcp_key_path": self.mcp_key_path,
            "supports_skills": self.supports_skills,
            "supports_rules": self.supports_rules,
            "notes": self.notes,
        }


@dataclass
class FileSyncPlan:
    target: str
    kind: str  # "mcp" | "rules"
    path: Path
    status: str  # "ready" | "unchanged" | "missing" | "unsupported" | "error"
    original_bytes: bytes | None = None
    new_bytes: bytes | None = None
    managed_items: list[str] = field(default_factory=list)
    unmanaged_items: list[str] = field(default_factory=list)
    summary: str = ""
    error: str | None = None
    verify_fn: Callable[[bytes], list[str]] | None = None


@dataclass
class SkillSyncPlan:
    target: str
    name: str
    source_dir: Path
    dest_dir: Path
    desired_mode: str  # "junction" | "copy"
    status: str  # "synced" | "missing" | "drifted" | "conflict" | "unsupported" | "error"
    current_mode: str = ""  # "" | "junction" | "symlink" | "mirror" | "unmanaged"
    source_hash: str = ""
    target_hash: str = ""
    external_modified: bool = False
    summary: str = ""


@dataclass
class HubBackupEntry:
    backup_id: str
    target: str
    kind: str  # "mcp" | "rules"
    file_path: Path
    target_path: str
    size: int
    sha256: str
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "target": self.target,
            "kind": self.kind,
            "file": str(self.file_path),
            "target_path": self.target_path,
            "size": self.size,
            "sha256": self.sha256,
            "created_at": self.created_at,
        }


@dataclass
class SyncItemResult:
    ok: bool
    target: str
    kind: str  # "mcp" | "skills" | "rules"
    item: str  # "" for file-level, skill name for skills
    status: str  # "synced" | "unchanged" | "drifted" | "missing" | "conflict" | "unsupported" | "preview" | "error"
    changed: bool = False
    applied: bool = False
    target_path: str = ""
    diff: str = ""
    backup_id: str | None = None
    pre_restore_backup_id: str | None = None
    external_modified: bool = False
    rolled_back: bool = False
    mode: str = ""
    message: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "target": self.target,
            "kind": self.kind,
            "item": self.item,
            "status": self.status,
            "changed": self.changed,
            "applied": self.applied,
            "target_path": self.target_path,
            "diff": self.diff,
            "backup_id": self.backup_id,
            "pre_restore_backup_id": self.pre_restore_backup_id,
            "external_modified": self.external_modified,
            "rolled_back": self.rolled_back,
            "mode": self.mode,
            "message": self.message,
            "errors": list(self.errors),
        }
