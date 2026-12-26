"""WorkBuddy Hub adapter (`~/.workbuddy/mcp.json`, `~/.workbuddy/skills`, `~/.workbuddy/USER.md`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class WorkBuddyAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="workbuddy",
        display_name="WorkBuddy",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="mcpServers",
        supports_skills=True,
        supports_rules=True,
        notes="忽略迁移 .json 与无顶层 SKILL.md 的内置目录；MCP 保留 disabled 字段语义",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.workbuddy_mcp_path

    def skills_dir(self, paths: AppPaths) -> Path:
        return paths.workbuddy_skills_dir

    def rules_path(self, paths: AppPaths) -> Path:
        return paths.workbuddy_rules_path

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {
                "command": spec.command,
                "args": list(spec.args),
                "disabled": False,
            }
            if spec.env:
                entry["env"] = dict(spec.env)
            return entry
        entry = {
            "type": spec.transport,
            "url": spec.url,
            "disabled": False,
        }
        if spec.headers:
            entry["headers"] = dict(spec.headers)
        return entry
