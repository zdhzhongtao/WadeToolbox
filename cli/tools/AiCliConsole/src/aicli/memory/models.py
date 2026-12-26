"""Shared dataclasses, validation, and secret redaction gate for MemoryBridge."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..chat.redact import redact_chat_text

VALID_KINDS: tuple[str, ...] = ("fact", "pref", "pitfall", "decision", "workflow")
VALID_STATUSES: tuple[str, ...] = ("active", "draft", "archived", "superseded")

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class MemoryError(ValueError):
    """Base error for MemoryBridge validation, storage, or policy violations."""


class MemorySecretError(MemoryError):
    """Raised when attempting to persist unredacted secret material into memory."""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def compute_content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_kind(kind: str | None, *, default: str = "fact") -> str:
    raw = (kind or default).strip().lower()
    if raw not in VALID_KINDS:
        raise MemoryError(
            f"不支持的记忆类型: {kind!r}（可选: {', '.join(VALID_KINDS)}）"
        )
    return raw


def normalize_status(status: str | None, *, default: str = "active") -> str:
    raw = (status or default).strip().lower()
    if raw not in VALID_STATUSES:
        raise MemoryError(
            f"不支持的记忆状态: {status!r}（可选: {', '.join(VALID_STATUSES)}）"
        )
    return raw


def normalize_tags(tags: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_items = [part.strip() for part in tags.replace("，", ",").split(",")]
    else:
        raw_items = [str(part).strip() for part in tags]
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not item:
            continue
        low = item.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(item)
    return out


def validate_memory_id(mem_id: str) -> str:
    cleaned = (mem_id or "").strip()
    if not cleaned or not _SAFE_ID_RE.match(cleaned) or ".." in cleaned:
        raise MemoryError(
            f"非法的记忆 ID: {mem_id!r}（仅允许字母/数字开头，含字母、数字、点、下划线、连字符）"
        )
    return cleaned


def inspect_and_redact_memory(
    title: str,
    content: str,
    *,
    allow_redacted: bool = False,
) -> tuple[str, str, bool]:
    """Check title & content through `aicli.chat.redact.redact_chat_text` (preserves UUID/GUID).

    Raises `MemorySecretError` when sensitive content is detected and `allow_redacted` is False.
    Returns `(safe_title, safe_content, was_redacted)`.
    """
    safe_title = redact_chat_text(title, enabled=True)
    safe_content = redact_chat_text(content, enabled=True)
    was_redacted = (safe_title != title) or (safe_content != content)
    if was_redacted and not allow_redacted:
        raise MemorySecretError(
            "检测到敏感信息（如 API Key / Bearer / password / client_secret / 连接串），已拒绝写入记忆。"
            "请移除敏感值，或显式传入 --allow-redacted（MCP 传 allow_redacted=true）以掩码形式写入。"
        )
    return safe_title, safe_content, was_redacted


@dataclass
class MemoryItem:
    id: str
    title: str
    scope: str
    kind: str = "fact"
    tags: list[str] = field(default_factory=list)
    status: str = "active"
    source: str = "manual"
    created: str = ""
    updated: str = ""
    content: str = ""
    file_path: str = ""
    content_hash: str = ""

    def to_dict(self, *, include_content: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "scope": self.scope,
            "kind": self.kind,
            "tags": list(self.tags),
            "status": self.status,
            "source": self.source,
            "created": self.created,
            "updated": self.updated,
            "file_path": self.file_path,
        }
        if include_content:
            payload["content"] = self.content
        return payload
