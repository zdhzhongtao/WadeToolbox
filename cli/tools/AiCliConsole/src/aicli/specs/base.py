"""Shared dataclasses and protocol for CLI tool adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class AgentSpec:
    id: str
    display_name: str
    short_name: str
    config_format: str  # "json" | "toml" | "dotenv"
    color: str
    config_rel_path: str
    supports_usage: bool = False
    supports_key_switch: bool = True
    supports_model_switch: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "short_name": self.short_name,
            "config_format": self.config_format,
            "color": self.color,
            "config_rel_path": self.config_rel_path,
            "supports_usage": self.supports_usage,
            "supports_key_switch": self.supports_key_switch,
            "supports_model_switch": self.supports_model_switch,
        }


@dataclass
class ToolStatus:
    tool: str
    config_path: str
    exists: bool
    parseable: bool
    provider: str = ""
    base_url: str = ""
    primary_model: str = ""
    secondary_model: str = ""
    tier_info: str = ""
    secret_masked: str = "未设置"
    secret_source: str = "none"
    error: str | None = None
    guardrail_errors: list[str] = field(default_factory=list)
    raw_extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "config_path": self.config_path,
            "exists": self.exists,
            "parseable": self.parseable,
            "provider": self.provider,
            "base_url": self.base_url,
            "primary_model": self.primary_model,
            "secondary_model": self.secondary_model,
            "tier_info": self.tier_info,
            "secret_masked": self.secret_masked,
            "secret_source": self.secret_source,
            "error": self.error,
            "guardrail_errors": list(self.guardrail_errors),
        }


@dataclass
class CompanionWrite:
    path: Path
    original_bytes: bytes | None
    new_bytes: bytes
    verify_fn: Callable[[bytes], list[str]] | None = None


@dataclass
class WritePlan:
    tool: str
    preset_name: str
    config_path: Path
    original_bytes: bytes | None
    new_bytes: bytes
    old_summary: dict[str, Any]
    new_summary: dict[str, Any]
    secret_status: str  # "unchanged" | "changed" | "set" | "cleared" | "env_ref"
    extra_secrets: list[str] = field(default_factory=list)
    verify_fn: Callable[[bytes], list[str]] | None = None
    companion_writes: list[CompanionWrite] = field(default_factory=list)
