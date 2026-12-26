"""Claude Code Hub adapter (`~/.claude.json`, `~/.claude/skills`, `~/.claude/CLAUDE.md`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class ClaudeAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="claude",
        display_name="Claude Code",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="mcpServers",
        supports_skills=True,
        supports_rules=True,
        notes="MCP 写入 ~/.claude.json 顶层 mcpServers（不碰 ~/.claude/settings.json）",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.claude_json

    def skills_dir(self, paths: AppPaths) -> Path:
        return paths.claude_skills_dir

    def rules_path(self, paths: AppPaths) -> Path:
        return paths.claude_rules_path

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {
                "type": "stdio",
                "command": spec.command,
                "args": list(spec.args),
            }
            if spec.env:
                entry["env"] = dict(spec.env)
            return entry
        entry = {
            "type": spec.transport,
            "url": spec.url,
        }
        if spec.headers:
            entry["headers"] = dict(spec.headers)
        return entry
