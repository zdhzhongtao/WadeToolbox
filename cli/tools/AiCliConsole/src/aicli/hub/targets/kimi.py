"""Kimi Code Hub adapter (read-only unsupported placeholder based on local probe)."""

from __future__ import annotations

from typing import Any

from ...paths import AppPaths
from ..models import TargetCapability
from .base import HubTargetAdapter


class KimiAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="kimi",
        display_name="Kimi Code",
        supports_mcp=False,
        mcp_format="unsupported",
        mcp_key_path="",
        supports_skills=False,
        supports_rules=False,
        notes="本机 ~/.kimi-code/ 仅含模型配置，无 mcp.json / skills / 规则文档，暂标为 unsupported",
    )

    def discover(self, paths: AppPaths) -> dict[str, Any]:
        info = super().discover(paths)
        info["config_exists"] = paths.kimi_config.exists()
        info["config_path"] = str(paths.kimi_config)
        return info
