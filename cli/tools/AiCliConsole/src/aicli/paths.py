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
    creds_path: Path
    usage_db_path: Path
    reports_dir: Path
    backups_dir: Path
    state_path: Path
    history_log_path: Path
    claude_settings: Path
    claude_projects: Path
    codex_config: Path
    codex_sessions: Path
    kimi_config: Path
    kimi_sessions: Path

    def config_for(self, tool: str) -> Path:
        if tool == "claude":
            return self.claude_settings
        if tool == "codex":
            return self.codex_config
        if tool == "kimi":
            return self.kimi_config
        raise ValueError(f"未知工具: {tool}")

    def sessions_for(self, tool: str) -> Path:
        if tool == "claude":
            return self.claude_projects
        if tool == "codex":
            return self.codex_sessions
        if tool == "kimi":
            return self.kimi_sessions
        raise ValueError(f"未知工具: {tool}")

    def backup_dir_for(self, tool: str) -> Path:
        return self.backups_dir / tool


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

    return AppPaths(
        home=home,
        appdata_dir=appdata_dir,
        localappdata_dir=localappdata_dir,
        config_path=appdata_dir / "config.toml",
        secrets_path=appdata_dir / "secrets.dat",
        creds_path=appdata_dir / "creds.json",
        usage_db_path=localappdata_dir / "usage.db",
        reports_dir=localappdata_dir / "reports",
        backups_dir=localappdata_dir / "backups",
        state_path=localappdata_dir / "state.json",
        history_log_path=localappdata_dir / "history.jsonl",
        claude_settings=home / ".claude" / "settings.json",
        claude_projects=home / ".claude" / "projects",
        codex_config=home / ".codex" / "config.toml",
        codex_sessions=home / ".codex" / "sessions",
        kimi_config=home / ".kimi-code" / "config.toml",
        kimi_sessions=home / ".kimi-code" / "sessions",
    )
