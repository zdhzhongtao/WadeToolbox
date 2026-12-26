"""Codex CLI Hub adapter (`~/.codex/config.toml`, `~/.codex/skills`, `~/.codex/AGENTS.md`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class CodexAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="codex",
        display_name="Codex CLI",
        supports_mcp=True,
        mcp_format="toml",
        mcp_key_path="mcp_servers",
        supports_skills=True,
        supports_rules=True,
        notes="MCP 写入 ~/.codex/config.toml [mcp_servers.<name>]，忽略 .system 目录",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.codex_config

    def skills_dir(self, paths: AppPaths) -> Path:
        return paths.codex_skills_dir

    def rules_path(self, paths: AppPaths) -> Path:
        return paths.codex_rules_path

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {"command": spec.command, "args": list(spec.args)}
        else:
            entry = {"url": spec.url}
        if spec.env:
            entry["env"] = dict(spec.env)
        if spec.headers:
            entry["http_headers"] = dict(spec.headers)
        return entry
