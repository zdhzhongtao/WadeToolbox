"""VS Code Copilot user-level MCP Hub adapter (`%APPDATA%\\Code\\User\\mcp.json`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class VSCodeAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="vscode",
        display_name="VS Code Copilot",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="servers",
        supports_skills=False,
        supports_rules=False,
        notes="用户级 MCP 写入 %APPDATA%\\Code\\User\\mcp.json（顶层 servers，保留 inputs 与市场安装项）",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.vscode_mcp_path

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
