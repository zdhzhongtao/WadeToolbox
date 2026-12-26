"""Gemini CLI Hub adapter (`~/.gemini/settings.json`, `~/.gemini/GEMINI.md`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...paths import AppPaths
from ..models import McpServerSpec, TargetCapability
from .base import HubTargetAdapter


class GeminiAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="gemini",
        display_name="Gemini CLI",
        supports_mcp=True,
        mcp_format="json",
        mcp_key_path="mcpServers",
        supports_skills=False,
        supports_rules=True,
        notes="本机 ~/.gemini/settings.json 不存在时标为 missing（不凭空创建）；无 skills 目录",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.gemini_settings

    def rules_path(self, paths: AppPaths) -> Path:
        return paths.gemini_rules_path

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            entry: dict[str, Any] = {
                "command": spec.command,
                "args": list(spec.args),
            }
            if spec.env:
                entry["env"] = dict(spec.env)
            return entry
        entry = {"url": spec.url}
        if spec.transport == "http":
            entry["httpUrl"] = spec.url
        if spec.headers:
            entry["headers"] = dict(spec.headers)
        return entry
