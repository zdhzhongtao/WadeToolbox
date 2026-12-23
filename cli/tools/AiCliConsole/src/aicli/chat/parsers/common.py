"""Shared JSONL streaming, truncation, content hashing, and turn builder helpers."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterator

from ...usage import trailing_line_is_complete_json
from .. import ChatMessage, ParsedSession, SessionRecord

TRUNCATION_SUFFIX = "\n[...已截断，超出单条字符上限]"
_WS_RE = re.compile(r"\s+")


def normalize_for_hash(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def compute_text_hash(text: str) -> str:
    norm = normalize_for_hash(text)
    return hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()


def truncate_message(text: str, max_chars: int) -> tuple[str, bool]:
    if max_chars <= 0 or len(text) <= max_chars:
        return text, False
    return text[:max_chars] + TRUNCATION_SUFFIX, True


def iter_complete_jsonl(path: Path) -> Iterator[tuple[dict[str, Any] | None, bool]]:
    """Yield `(obj, is_malformed)` from a JSONL file.

    Trailing incomplete JSON lines without a terminating newline are ignored
    cleanly (left for the next incremental run) rather than counted as malformed.
    """
    with path.open("rb") as fh:
        while True:
            raw_line = fh.readline()
            if not raw_line:
                break
            if not raw_line.endswith(b"\n"):
                if not trailing_line_is_complete_json(raw_line):
                    break
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped.decode("utf-8", errors="replace"))
            except (json.JSONDecodeError, RecursionError):
                yield None, True
                continue
            if not isinstance(obj, dict):
                yield None, True
                continue
            yield obj, False


class TurnBuilder:
    """Organize extracted messages into turns with in-turn deduplication and truncation."""

    def __init__(self, *, max_message_chars: int) -> None:
        self.max_message_chars = max_message_chars
        self.messages: list[ChatMessage] = []
        self.turn_index = 0
        self._turn_user_hashes: set[str] = set()
        self._turn_assistant_hashes: set[str] = set()
        self._turn_thinking_hashes: set[str] = set()
        self._turn_has_assistant = False
        self.started_at = ""
        self.updated_at = ""

    def _record_ts(self, ts: str) -> None:
        if not ts:
            return
        if not self.started_at or ts < self.started_at:
            self.started_at = ts
        if not self.updated_at or ts > self.updated_at:
            self.updated_at = ts

    def add_user(self, raw_text: str, ts: str = "") -> bool:
        cleaned = raw_text.strip()
        if not cleaned:
            return False
        h = compute_text_hash(cleaned)
        # Dedup repeated user event (e.g. Codex response_item + event_msg in the same turn)
        if self.turn_index > 0 and not self._turn_has_assistant and h in self._turn_user_hashes:
            self._record_ts(ts)
            return False
        self.turn_index += 1
        self._turn_user_hashes = {h}
        self._turn_assistant_hashes = set()
        self._turn_thinking_hashes = set()
        self._turn_has_assistant = False
        text, truncated = truncate_message(cleaned, self.max_message_chars)
        self._record_ts(ts)
        self.messages.append(
            ChatMessage(
                turn_index=self.turn_index,
                role="user",
                ts=ts,
                text=text,
                content_hash=h,
                char_count=len(text),
                truncated=truncated,
            )
        )
        return True

    def add_assistant(self, raw_text: str, ts: str = "") -> bool:
        cleaned = raw_text.strip()
        if not cleaned:
            return False
        h = compute_text_hash(cleaned)
        if h in self._turn_assistant_hashes:
            self._record_ts(ts)
            return False
        if self.turn_index == 0:
            self.turn_index = 1
        self._turn_assistant_hashes.add(h)
        self._turn_has_assistant = True
        text, truncated = truncate_message(cleaned, self.max_message_chars)
        self._record_ts(ts)
        self.messages.append(
            ChatMessage(
                turn_index=self.turn_index,
                role="assistant",
                ts=ts,
                text=text,
                content_hash=h,
                char_count=len(text),
                truncated=truncated,
            )
        )
        return True

    def add_thinking(self, raw_text: str, ts: str = "") -> bool:
        cleaned = raw_text.strip()
        if not cleaned:
            return False
        h = compute_text_hash(cleaned)
        if h in self._turn_thinking_hashes:
            return False
        if self.turn_index == 0:
            self.turn_index = 1
        self._turn_thinking_hashes.add(h)
        text, truncated = truncate_message(cleaned, self.max_message_chars)
        self._record_ts(ts)
        self.messages.append(
            ChatMessage(
                turn_index=self.turn_index,
                role="thinking",
                ts=ts,
                text=text,
                content_hash=h,
                char_count=len(text),
                truncated=truncated,
            )
        )
        return True

    def build_content_hash(self) -> str:
        digest = hashlib.sha256()
        for msg in self.messages:
            digest.update(f"{msg.turn_index}:{msg.role}:{msg.content_hash}\n".encode("utf-8"))
        return digest.hexdigest()

    def finalize(
        self,
        *,
        session_id: str,
        tool: str,
        workspace: str,
        project: str,
        cwd: str,
        source_file: str,
        model: str,
        git_branch: str,
        malformed_lines: int,
    ) -> ParsedSession:
        # Sort stably by turn_index then original order (ts kept within turn)
        ordered = sorted(
            enumerate(self.messages),
            key=lambda item: (item[1].turn_index, item[1].ts or "9999", item[0]),
        )
        messages = [m for _i, m in ordered]
        turn_count = max((m.turn_index for m in messages), default=0)
        session = SessionRecord(
            session_id=session_id,
            tool=tool,
            workspace=workspace,
            project=project,
            cwd=cwd,
            source_file=source_file,
            started_at=self.started_at,
            updated_at=self.updated_at or self.started_at,
            turn_count=turn_count,
            model=model,
            git_branch=git_branch,
        )
        return ParsedSession(
            session=session,
            messages=messages,
            malformed_lines=malformed_lines,
            content_hash=self.build_content_hash(),
        )
