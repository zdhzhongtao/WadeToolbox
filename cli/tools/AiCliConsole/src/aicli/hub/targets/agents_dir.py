"""Generic `.agents` skills directory adapter (`~/.agents/skills`)."""

from __future__ import annotations

from pathlib import Path

from ...paths import AppPaths
from ..models import TargetCapability
from .base import HubTargetAdapter


class AgentsDirAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="agents",
        display_name="通用 .agents",
        supports_mcp=False,
        mcp_format="unsupported",
        mcp_key_path="",
        supports_skills=True,
        supports_rules=False,
        notes="仅管理共享 Skills 目录（~/.agents/skills）",
    )

    def skills_dir(self, paths: AppPaths) -> Path:
        return paths.agents_skills_dir
