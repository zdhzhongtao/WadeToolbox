"""Copilot CLI Hub adapter (`~/.copilot/mcp-config.json`, `~/.copilot/skills`, `~/.copilot/copilot-instructions.md`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class CopilotAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="copilot",
        display_name="Copilot CLI",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="mcpServers",
        supports_skills=True,
        supports_rules=True,
        notes="MCP（~/.copilot/mcp-config.json，stdio 使用 type='local' + tools=['*']）、Skills（~/.copilot/skills）、Rules（~/.copilot/copilot-instructions.md）",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.copilot_mcp_path

    def skills_dir(self, paths: AppPaths) -> Path:
        return paths.copilot_skills_dir

    def rules_path(self, paths: AppPaths) -> Path:
        return paths.copilot_rules_path

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {
                "type": "local",
                "command": spec.command,
                "args": list(spec.args),
                "tools": ["*"],
            }
            if spec.env:
                entry["env"] = dict(spec.env)
            return entry
        entry = {
            "type": spec.transport,
            "url": spec.url,
            "tools": ["*"],
        }
        if spec.headers:
            entry["headers"] = dict(spec.headers)
        return entry
