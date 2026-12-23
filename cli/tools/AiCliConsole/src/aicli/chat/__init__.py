"""Local AI chat session history indexing and search subpackage (`aicli.chat`).

Privacy & isolation boundaries:
- Strictly separate from `usage.db`: chat content lives only in `chat.db`.
- Must NEVER import or read `aicli.secrets`, `aicli.keys`, `aicli.creds`,
  `aicli.usage.store`, or `aicli.format.redact_text`.
"""

from __future__ import annotations

from dataclasses import dataclass

CHAT_TOOLS: tuple[str, ...] = ("claude", "codex", "kimi")


@dataclass(frozen=True)
class ChatMessage:
    turn_index: int
    role: str  # "user" | "assistant" | "thinking"
    ts: str
    text: str
    content_hash: str
    char_count: int
    truncated: bool = False


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    tool: str
    workspace: str
    project: str
    cwd: str
    source_file: str
    started_at: str
    updated_at: str
    turn_count: int
    model: str
    git_branch: str


@dataclass(frozen=True)
class ParsedSession:
    session: SessionRecord
    messages: list[ChatMessage]
    malformed_lines: int = 0
    content_hash: str = ""
