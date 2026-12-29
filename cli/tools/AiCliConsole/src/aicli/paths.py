"""Centralized filesystem paths for aicli."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

LEGACY_SCRIPTS = {
    "claude": Path(r"C:\1A.Work\Tool.Code\switch_cc_model.ps1"),
    "codex": Path(r"C:\1A.Work\Tool.Code\switch_codex_model.ps1"),
    "kimi": Path(r"C:\1A.Work\Tool.Code\switch_kimi_model.bat"),
}


@dataclass(frozen=True)
class AppPaths:
    home: Path
    appdata_dir: Path
    localappdata_dir: Path
    config_path: Path
    secrets_path: Path
    keys_path: Path
    keys_state_path: Path
    creds_path: Path
    usage_db_path: Path
    chat_db_path: Path
    chat_last_path: Path
    chat_log_path: Path
    reports_dir: Path
    backups_dir: Path
    state_path: Path
    history_log_path: Path
    hub_dir: Path
    hub_skills_dir: Path
    hub_rules_dir: Path
    hub_mcp_path: Path
    hub_manifest_path: Path
    hub_backups_dir: Path
    hub_state_path: Path
    pack_backups_dir: Path
    memory_db_path: Path
    memory_md_dir: Path
    mcp_log_path: Path
    claude_json: Path
    claude_settings: Path
    claude_projects: Path
    claude_skills_dir: Path
    claude_rules_path: Path
    codex_config: Path
    codex_sessions: Path
    codex_skills_dir: Path
    codex_rules_path: Path
    codex_memories_db: Path
    kimi_dir: Path
    kimi_config: Path
    kimi_sessions: Path
    gemini_env: Path
    gemini_settings: Path
    gemini_rules_path: Path
    opencode_config: Path
    copilot_providers_path: Path
    copilot_mcp_path: Path
    copilot_skills_dir: Path
    copilot_rules_path: Path
    dsh_config: Path
    dsh_credentials: Path
    vscode_mcp_path: Path
    visualstudio_mcp_path: Path
    workbuddy_mcp_path: Path
    workbuddy_skills_dir: Path
    workbuddy_rules_path: Path
    workbuddy_memory_md: Path
    agents_skills_dir: Path

    def config_for(self, tool: str) -> Path:
        if tool == "claude":
            return self.claude_settings
        if tool == "codex":
            return self.codex_config
        if tool == "kimi":
            return self.kimi_config
        if tool == "gemini":
            return self.gemini_env
        if tool == "opencode":
            return self.opencode_config
        if tool == "copilot":
            return self.copilot_providers_path
        if tool == "dsh":
            return self.dsh_config
        raise ValueError(f"未知工具: {tool}")

    def sessions_for(self, tool: str) -> Path | None:
        if tool == "claude":
            return self.claude_projects
        if tool == "codex":
            return self.codex_sessions
        if tool == "kimi":
            return self.kimi_sessions
        if tool in ("gemini", "opencode", "copilot", "dsh"):
            return None
        raise ValueError(f"未知工具: {tool}")

    def backup_dir_for(self, tool: str) -> Path:
        return self.backups_dir / tool

    def hub_backup_dir_for(self, target: str) -> Path:
        return self.hub_backups_dir / target

    def pack_backup_dir_for(self, repo_slug: str) -> Path:
        return self.pack_backups_dir / repo_slug


def get_paths() -> AppPaths:
    home_env = os.environ.get("AICLI_HOME")
    home = Path(home_env) if home_env else Path.home()

    appdata_env = os.environ.get("AICLI_APPDATA_DIR")
    if appdata_env:
        appdata_dir = Path(appdata_env)
    else:
        raw = os.environ.get("APPDATA")
        appdata_dir = (Path(raw) if raw else home / "AppData" / "Roaming") / "AiCliConsole"

    local_env = os.environ.get("AICLI_LOCALAPPDATA_DIR")
    if local_env:
        localappdata_dir = Path(local_env)
    else:
        raw = os.environ.get("LOCALAPPDATA")
        localappdata_dir = (Path(raw) if raw else home / "AppData" / "Local") / "AiCliConsole"

    hub_dir = appdata_dir / "hub"
    roaming_root = (home / "AppData" / "Roaming") if home_env else Path(os.environ.get("APPDATA") or str(home / "AppData" / "Roaming"))
    dsh_desktop = home / ".dsh" / "profiles" / "desktop" / "cordis.patch.yml"
    dsh_web = home / ".dsh" / "profiles" / "web" / "cordis.patch.yml"
    dsh_config = dsh_web if (not dsh_desktop.exists() and dsh_web.exists()) else dsh_desktop

    return AppPaths(
        home=home,
        appdata_dir=appdata_dir,
        localappdata_dir=localappdata_dir,
        config_path=appdata_dir / "config.toml",
        secrets_path=appdata_dir / "secrets.dat",
        keys_path=appdata_dir / "keys.json",
        keys_state_path=localappdata_dir / "keys_state.json",
        creds_path=appdata_dir / "creds.json",
        usage_db_path=localappdata_dir / "usage.db",
        chat_db_path=localappdata_dir / "chat.db",
        chat_last_path=localappdata_dir / "chat_last.json",
        chat_log_path=localappdata_dir / "logs" / "chat_index.log",
        reports_dir=localappdata_dir / "reports",
        backups_dir=localappdata_dir / "backups",
        state_path=localappdata_dir / "state.json",
        history_log_path=localappdata_dir / "history.jsonl",
        hub_dir=hub_dir,
        hub_skills_dir=hub_dir / "skills",
        hub_rules_dir=hub_dir / "rules",
        hub_mcp_path=hub_dir / "mcp.toml",
        hub_manifest_path=hub_dir / "manifest.toml",
        hub_backups_dir=localappdata_dir / "backups" / "hub",
        hub_state_path=localappdata_dir / "hub_state.json",
        pack_backups_dir=localappdata_dir / "backups" / "pack",
        memory_db_path=localappdata_dir / "memory.db",
        memory_md_dir=hub_dir / "memories",
        mcp_log_path=localappdata_dir / "logs" / "mcp_memory.log",
        claude_json=home / ".claude.json",
        claude_settings=home / ".claude" / "settings.json",
        claude_projects=home / ".claude" / "projects",
        claude_skills_dir=home / ".claude" / "skills",
        claude_rules_path=home / ".claude" / "CLAUDE.md",
        codex_config=home / ".codex" / "config.toml",
        codex_sessions=home / ".codex" / "sessions",
        codex_skills_dir=home / ".codex" / "skills",
        codex_rules_path=home / ".codex" / "AGENTS.md",
        codex_memories_db=home / ".codex" / "memories_1.sqlite",
        kimi_dir=home / ".kimi-code",
        kimi_config=home / ".kimi-code" / "config.toml",
        kimi_sessions=home / ".kimi-code" / "sessions",
        gemini_env=home / ".gemini" / ".env",
        gemini_settings=home / ".gemini" / "settings.json",
        gemini_rules_path=home / ".gemini" / "GEMINI.md",
        opencode_config=home / ".config" / "opencode" / "opencode.json",
        copilot_providers_path=home / ".copilot" / "providers.json",
        copilot_mcp_path=home / ".copilot" / "mcp-config.json",
        copilot_skills_dir=home / ".copilot" / "skills",
        copilot_rules_path=home / ".copilot" / "copilot-instructions.md",
        dsh_config=dsh_config,
        dsh_credentials=home / ".dsh" / ".credentials.yaml",
        vscode_mcp_path=roaming_root / "Code" / "User" / "mcp.json",
        visualstudio_mcp_path=home / ".mcp.json",
        workbuddy_mcp_path=home / ".workbuddy" / "mcp.json",
        workbuddy_skills_dir=home / ".workbuddy" / "skills",
        workbuddy_rules_path=home / ".workbuddy" / "USER.md",
        workbuddy_memory_md=home / ".workbuddy" / "MEMORY.md",
        agents_skills_dir=home / ".agents" / "skills",
    )


def get_aicli_mcp_cmd_path() -> Path:
    """Return the absolute path to the `aicli-mcp.cmd` stdio launcher."""
    return Path(__file__).resolve().parents[2] / "aicli-mcp.cmd"
