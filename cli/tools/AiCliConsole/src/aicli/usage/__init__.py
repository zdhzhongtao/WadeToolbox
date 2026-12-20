"""Shared dataclasses and helpers for usage log parsing."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

DEFAULT_PROJECT_PREFIXES: dict[str, str] = {
    r"C:\1A.Work\Carlsberg.BCM.BattleCapManagement": "Carlsberg.BCM",
    r"C:\1A.Work\Carlsberg": "Carlsberg",
    r"C:\1A.Work\Tool.Code": "Tool.Code",
    r"C:\1A.Work\Angel": "Angel",
}


@dataclass(frozen=True)
class UsageEvent:
    tool: str
    session_id: str
    event_id: str
    agent_id: str
    model: str
    ts_utc: str
    local_date: str
    cwd: str
    project: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    source_file: str


@dataclass
class ParseResult:
    events: list[UsageEvent] = field(default_factory=list)
    new_offset: int = 0
    unrecognized_lines: int = 0
    state: dict[str, Any] = field(default_factory=dict)


def trailing_line_is_complete_json(raw_line: bytes) -> bool:
    """Whether a trailing line lacking `\n` already forms a complete JSON value.

    JSONL writers normally terminate each line with `\n`; a trailing line without it is
    either a still-being-written partial line (JSON parse fails) or a complete record
    written by an editor/tool that omitted the final newline (parse succeeds).
    """
    stripped = raw_line.strip()
    if not stripped:
        return True
    try:
        json.loads(stripped.decode("utf-8", errors="replace"))
        return True
    except (json.JSONDecodeError, RecursionError):
        return False


def normalize_path_prefix(path: str) -> str:
    return path.strip().replace("\\", "/").rstrip("/").lower()


def resolve_project(cwd: str, project_prefixes: Mapping[str, str] | None = None) -> str:
    """Map a working directory to a configured project label, or `'其他'` if unmatched."""
    if not cwd:
        return "其他"
    prefixes = DEFAULT_PROJECT_PREFIXES if project_prefixes is None else project_prefixes
    norm_cwd = normalize_path_prefix(cwd)
    # Match longest prefix first for specificity (e.g. Carlsberg.BCM before Carlsberg)
    ordered = sorted(prefixes.items(), key=lambda kv: len(normalize_path_prefix(kv[0])), reverse=True)
    for prefix, label in ordered:
        norm_pre = normalize_path_prefix(prefix)
        if not norm_pre:
            continue
        if norm_cwd == norm_pre or norm_cwd.startswith(norm_pre + "/"):
            return str(label)
    return "其他"


def parse_iso_timestamp(raw: str | None) -> tuple[str, str] | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ts_utc = dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    local_date = dt.astimezone().strftime("%Y-%m-%d")
    return ts_utc, local_date


def parse_epoch_ms(raw: Any) -> tuple[str, str] | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        dt = datetime.fromtimestamp(float(raw) / 1000.0, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return None
    ts_utc = dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    local_date = dt.astimezone().strftime("%Y-%m-%d")
    return ts_utc, local_date


def safe_nonneg_int(value: Any) -> int | None:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float):
        # json.loads 默认接受 NaN/Infinity；非有限值视为无效计数而不是让整次解析崩溃
        if not math.isfinite(value):
            return None
        if value != int(value):
            return None
    iv = int(value)
    return iv if iv >= 0 else 0
