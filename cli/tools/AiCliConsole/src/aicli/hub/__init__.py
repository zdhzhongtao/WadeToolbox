"""Phase 1 AgentConfigHub package (`aicli hub ...`).

Single source of truth for Skills, MCP servers, and Rules across local AI CLIs.
STRICT ISOLATION: this package must never access DPAPI secret storage or key profile metadata.
"""

from __future__ import annotations

from .discover import run_discover
from .models import (
    HUB_KINDS,
    HUB_MANAGED_META_FILE,
    HUB_MARKER_END,
    HUB_MARKER_START,
    HubError,
)
from .store import (
    BUILTIN_MCP_PRESETS,
    add_mcp_server,
    build_builtin_mcp_spec,
    check_mcp_env_vars,
    check_skill,
    init_hub,
    list_builtin_mcp_presets,
    list_hub_skills,
    list_rule_fragments,
    load_manifest,
    load_mcp_servers,
    register_builtin_mcp_preset,
    remove_mcp_server,
    render_rules,
    toggle_mcp_server,
    update_skill_manifest,
)
from .syncer import (
    build_hub_view,
    compute_diff,
    compute_status,
    list_hub_backups,
    restore_hub_backup,
    run_sync,
)
from .targets import HUB_TARGETS

__all__ = [
    "BUILTIN_MCP_PRESETS",
    "HUB_KINDS",
    "HUB_MANAGED_META_FILE",
    "HUB_MARKER_END",
    "HUB_MARKER_START",
    "HUB_TARGETS",
    "HubError",
    "add_mcp_server",
    "build_builtin_mcp_spec",
    "build_hub_view",
    "check_mcp_env_vars",
    "check_skill",
    "compute_diff",
    "compute_status",
    "init_hub",
    "list_builtin_mcp_presets",
    "list_hub_backups",
    "list_hub_skills",
    "list_rule_fragments",
    "load_manifest",
    "load_mcp_servers",
    "register_builtin_mcp_preset",
    "remove_mcp_server",
    "render_rules",
    "restore_hub_backup",
    "run_discover",
    "run_sync",
    "toggle_mcp_server",
    "update_skill_manifest",
]
