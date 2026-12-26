"""OpenCode CLI Hub adapter (`~/.config/opencode/opencode.json` top-level `mcp`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class OpenCodeAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="opencode",
        display_name="OpenCode",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="mcp",
        supports_skills=False,
        supports_rules=False,
        notes="MCP 写入 ~/.config/opencode/opencode.json 顶层 mcp（不碰 model/provider）",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.opencode_config

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {
                "type": "local",
                "command": [spec.command, *spec.args],
                "enabled": True,
            }
            if spec.env:
                entry["environment"] = dict(spec.env)
            return entry
        entry = {
            "type": "remote",
            "url": spec.url,
            "enabled": True,
        }
        if spec.headers:
            entry["headers"] = dict(spec.headers)
        return entry
