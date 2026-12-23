"""Load optional `[chat]` and `[chat.open_commands]` settings from `config.toml`."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_OPEN_COMMANDS: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "--resume", "{session_id}"),
    "codex": ("codex", "resume", "{session_id}"),
    "kimi": ("kimi", "--session", "{session_id}"),
}


@dataclass(frozen=True)
class ChatConfig:
    mask_sensitive: bool = True
    max_message_chars: int = 100_000
    max_file_mb: int = 50
    exclude_projects: tuple[str, ...] = ()
    exclude_dirs: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    open_commands: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(DEFAULT_OPEN_COMMANDS)
    )


def _as_str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip() for item in value if isinstance(item, str) and item.strip())


def _as_positive_int(value: object, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value > 0 else default


def load_chat_config(config_path: Path) -> ChatConfig:
    """Load `[chat]` section from `config.toml`, falling back to safe defaults."""
    open_cmds: dict[str, tuple[str, ...]] = dict(DEFAULT_OPEN_COMMANDS)
    if not config_path.exists():
        return ChatConfig(open_commands=open_cmds)
    raw_text = config_path.read_text(encoding="utf-8-sig")
    if not raw_text.strip():
        return ChatConfig(open_commands=open_cmds)
    data = tomllib.loads(raw_text)
    chat_sec = data.get("chat")
    if not isinstance(chat_sec, dict):
        return ChatConfig(open_commands=open_cmds)

    mask_sensitive = chat_sec.get("mask_sensitive", True)
    if not isinstance(mask_sensitive, bool):
        mask_sensitive = True

    max_message_chars = _as_positive_int(chat_sec.get("max_message_chars"), 100_000)
    max_file_mb = _as_positive_int(chat_sec.get("max_file_mb"), 50)
    exclude_projects = _as_str_tuple(chat_sec.get("exclude_projects"))
    exclude_dirs = _as_str_tuple(chat_sec.get("exclude_dirs"))
    exclude_keywords = _as_str_tuple(chat_sec.get("exclude_keywords"))

    raw_open = chat_sec.get("open_commands")
    if isinstance(raw_open, dict):
        for tool_name, cmd_tpl in raw_open.items():
            if isinstance(cmd_tpl, list) and all(isinstance(part, str) and part.strip() for part in cmd_tpl):
                open_cmds[str(tool_name).strip().lower()] = tuple(cmd_tpl)

    return ChatConfig(
        mask_sensitive=mask_sensitive,
        max_message_chars=max_message_chars,
        max_file_mb=max_file_mb,
        exclude_projects=exclude_projects,
        exclude_dirs=exclude_dirs,
        exclude_keywords=exclude_keywords,
        open_commands=open_cmds,
    )
