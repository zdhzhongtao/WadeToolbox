"""Lightweight `ledger.json` capture ledger living in `_ai/00-索引/ledger.json`.

Uniqueness key is `(source, session_id)` — the same session / page is never archived twice.
Entries carry `decision`: `saved` (an inbox md was written) or `evaluated`
(`--auto` judged it not worth saving; recorded so it is not re-evaluated).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .vault import KbError, atomic_write_text, ledger_path, now_iso

LEDGER_VERSION = 1

SOURCE_LABELS = {
    "cc": "CC 对话",
    "codex": "Codex 对话",
    "kimi": "Kimi 对话",
    "jot": "jot 速记",
    "clip": "网页 clip",
    "intake": "收编",
    "chat-export": "对话导出",
}


def empty_ledger() -> dict[str, Any]:
    return {"version": LEDGER_VERSION, "updated_at": "", "entries": []}


def load_ledger(vault: Path) -> dict[str, Any]:
    p = ledger_path(vault)
    if not p.exists():
        return empty_ledger()
    try:
        raw = p.read_text(encoding="utf-8-sig")
        data = json.loads(raw) if raw.strip() else {}
    except (OSError, json.JSONDecodeError) as exc:
        raise KbError(f"台账文件解析失败: {p} ({exc})") from exc
    if not isinstance(data, dict):
        raise KbError(f"台账文件格式错误（顶层须为对象）: {p}")
    entries = data.get("entries")
    if not isinstance(entries, list):
        entries = []
    data["entries"] = [e for e in entries if isinstance(e, dict)]
    data.setdefault("version", LEDGER_VERSION)
    data.setdefault("updated_at", "")
    return data


def save_ledger(vault: Path, ledger: dict[str, Any]) -> None:
    ledger["version"] = LEDGER_VERSION
    ledger["updated_at"] = now_iso()
    atomic_write_text(ledger_path(vault), json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")


def entry_key(source: str, session_id: str) -> tuple[str, str]:
    return (str(source or "").strip(), str(session_id or "").strip())


def find_entry(ledger: dict[str, Any], source: str, session_id: str) -> dict[str, Any] | None:
    key = entry_key(source, session_id)
    for entry in ledger.get("entries") or []:
        if entry_key(entry.get("source", ""), entry.get("session_id", "")) == key:
            return entry
    return None


def upsert_entry(ledger: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    key = entry_key(entry.get("source", ""), entry.get("session_id", ""))
    entries = ledger.setdefault("entries", [])
    for idx, existing in enumerate(entries):
        if entry_key(existing.get("source", ""), existing.get("session_id", "")) == key:
            entries[idx] = entry
            return entry
    entries.append(entry)
    return entry


def saved_entries(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in (ledger.get("entries") or []) if e.get("decision") == "saved"]


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(str(source or ""), str(source or "其他"))
