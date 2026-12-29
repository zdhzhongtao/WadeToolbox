"""SQLite usage ledger (`usage.db`) with incremental file state, dedup, and aggregations."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ..paths import AppPaths
from ..specs import USAGE_TOOLS
from ..writer import iter_key_switch_history
from . import UsageEvent, resolve_project
from .claude_logs import parse_claude_file
from .codex_logs import parse_codex_file
from .kimi_logs import parse_kimi_file
from .pricetable import PriceTable, load_project_prefixes

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS usage_events (
    tool TEXT NOT NULL,
    session_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT 'main',
    model TEXT NOT NULL,
    ts_utc TEXT NOT NULL,
    local_date TEXT NOT NULL,
    cwd TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '其他',
    input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cache_read_tokens INTEGER NOT NULL,
    cache_write_tokens INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    key_fingerprint TEXT NOT NULL DEFAULT '',
    profile_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (tool, session_id, event_id)
);

CREATE INDEX IF NOT EXISTS idx_usage_local_date ON usage_events(local_date);
CREATE INDEX IF NOT EXISTS idx_usage_tool ON usage_events(tool);
CREATE INDEX IF NOT EXISTS idx_usage_model ON usage_events(model);
CREATE INDEX IF NOT EXISTS idx_usage_project ON usage_events(project);
CREATE INDEX IF NOT EXISTS idx_usage_source_file ON usage_events(source_file);

CREATE TABLE IF NOT EXISTS file_state (
    source_file TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    byte_offset INTEGER NOT NULL,
    file_size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    unrecognized_lines INTEGER NOT NULL DEFAULT 0,
    state_json TEXT NOT NULL DEFAULT '{}',
    head_hash TEXT NOT NULL DEFAULT '',
    tail_hash TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""


@dataclass
class SyncStats:
    files_scanned: int = 0
    files_skipped: int = 0
    files_reset: int = 0
    files_removed: int = 0
    events_seen: int = 0
    unrecognized_lines_total: int = 0
    attributed_events: int = 0
    errors: list[str] | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _file_head_hash(path: Path, limit: int = 4096) -> str:
    with path.open("rb") as fh:
        return hashlib.sha256(fh.read(limit)).hexdigest()


def _file_boundary_hash(path: Path, offset: int, window: int = 512) -> str:
    """Hash the bytes immediately before `offset` (stable across pure appends)."""
    if offset <= 0:
        return ""
    start = max(0, offset - window)
    with path.open("rb") as fh:
        fh.seek(start)
        return hashlib.sha256(fh.read(offset - start)).hexdigest()


def discover_log_files(paths: AppPaths, tools: tuple[str, ...] = USAGE_TOOLS) -> list[tuple[str, Path]]:
    discovered: list[tuple[str, Path]] = []
    if "claude" in tools and paths.claude_projects.exists():
        for p in sorted(paths.claude_projects.rglob("*.jsonl")):
            if p.is_file():
                discovered.append(("claude", p))
    if "codex" in tools and paths.codex_sessions.exists():
        for p in sorted(paths.codex_sessions.rglob("rollout-*.jsonl")):
            if p.is_file():
                discovered.append(("codex", p))
    if "kimi" in tools and paths.kimi_sessions.exists():
        for p in sorted(paths.kimi_sessions.rglob("wire.jsonl")):
            if p.is_file():
                discovered.append(("kimi", p))
    return discovered


class UsageStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA busy_timeout=30000;")
        self.conn.executescript(SCHEMA_SQL)
        self._ensure_schema_columns()
        self.conn.commit()

    def _ensure_schema_columns(self) -> None:
        cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(file_state)")}
        for col in ("head_hash", "tail_hash"):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE file_state ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        ev_cols = {str(r["name"]) for r in self.conn.execute("PRAGMA table_info(usage_events)")}
        for col in ("key_fingerprint", "profile_id"):
            if col not in ev_cols:
                self.conn.execute(f"ALTER TABLE usage_events ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_key_fingerprint ON usage_events(key_fingerprint)")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "UsageStore":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def reset_all(self) -> None:
        self.conn.execute("DELETE FROM usage_events")
        self.conn.execute("DELETE FROM file_state")
        self.conn.commit()

    def reset_tools(self, tools: tuple[str, ...]) -> None:
        """Clear cached data only for the given tools (used by `--tool X --rebuild`)."""
        if not tools:
            return
        placeholders = ",".join("?" for _ in tools)
        params = tuple(tools)
        self.conn.execute(f"DELETE FROM usage_events WHERE tool IN ({placeholders})", params)
        self.conn.execute(f"DELETE FROM file_state WHERE tool IN ({placeholders})", params)
        self.conn.commit()

    def sync(
        self,
        paths: AppPaths,
        *,
        tools: tuple[str, ...] = USAGE_TOOLS,
        rebuild: bool = False,
        project_prefixes: Mapping[str, str] | None = None,
    ) -> SyncStats:
        if rebuild:
            self.reset_tools(tools)
        if project_prefixes is None:
            project_prefixes = load_project_prefixes(paths.config_path)

        stats = SyncStats(errors=[])
        assert stats.errors is not None
        files = discover_log_files(paths, tools=tools)

        # Load existing file_state map
        existing_states: dict[str, sqlite3.Row] = {}
        for row in self.conn.execute("SELECT * FROM file_state"):
            existing_states[str(row["source_file"])] = row

        # Drop cached rows whose log file no longer exists (for selected tools only)
        discovered_paths = {str(path) for _, path in files}
        removed_any = False
        for src_str, prev in existing_states.items():
            if str(prev["tool"]) not in tools:
                continue
            if src_str in discovered_paths or Path(src_str).exists():
                continue
            self.conn.execute("DELETE FROM usage_events WHERE source_file = ?", (src_str,))
            self.conn.execute("DELETE FROM file_state WHERE source_file = ?", (src_str,))
            stats.files_removed += 1
            removed_any = True
        if removed_any:
            self.conn.commit()

        for tool, path in files:
            src_str = str(path)
            try:
                st = path.stat()
                head_hash = _file_head_hash(path)
            except OSError as exc:
                stats.errors.append(f"无法读取 {src_str}: {exc}")
                continue

            prev = existing_states.get(src_str)
            start_offset = 0
            prev_unrec = 0
            prev_state_dict: dict[str, Any] = {}
            was_reset = False

            if prev is not None:
                prev_off = int(prev["byte_offset"])
                prev_size = int(prev["file_size"])
                prev_mtime = int(prev["mtime_ns"])
                prev_head = str(prev["head_hash"] or "")
                prev_tail = str(prev["tail_hash"] or "")
                head_changed = bool(prev_head) and prev_head != head_hash
                boundary_changed = False
                if prev_off > 0 and prev_tail:
                    try:
                        boundary_changed = _file_boundary_hash(path, prev_off) != prev_tail
                    except OSError:
                        boundary_changed = False
                if (
                    st.st_size == prev_size
                    and st.st_mtime_ns == prev_mtime
                    and prev_off == st.st_size
                    and not head_changed
                    and not boundary_changed
                ):
                    stats.files_skipped += 1
                    continue
                if st.st_size < prev_off or st.st_size < prev_size or head_changed or boundary_changed:
                    # Truncated or rewritten (even when size did not shrink) -> full rescan
                    self.conn.execute("DELETE FROM usage_events WHERE source_file = ?", (src_str,))
                    start_offset = 0
                    prev_unrec = 0
                    prev_state_dict = {}
                    was_reset = True
                    stats.files_reset += 1
                else:
                    start_offset = prev_off
                    prev_unrec = int(prev["unrecognized_lines"])
                    try:
                        loaded = json.loads(str(prev["state_json"] or "{}"))
                        if isinstance(loaded, dict):
                            prev_state_dict = loaded
                    except Exception:
                        prev_state_dict = {}

            try:
                if tool == "claude":
                    res = parse_claude_file(path, start_offset, prev_state_dict, project_prefixes)
                elif tool == "codex":
                    res = parse_codex_file(path, start_offset, prev_state_dict, project_prefixes)
                elif tool == "kimi":
                    res = parse_kimi_file(path, start_offset, prev_state_dict, project_prefixes)
                else:
                    continue
            except OSError as exc:
                stats.errors.append(f"解析失败 {src_str}: {exc}")
                continue

            try:
                tail_hash = _file_boundary_hash(path, res.new_offset)
            except OSError:
                tail_hash = ""

            if res.events:
                self._upsert_events(res.events)
            self.conn.execute(
                """
                INSERT INTO file_state
                    (source_file, tool, byte_offset, file_size, mtime_ns, unrecognized_lines, state_json, head_hash, tail_hash, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_file) DO UPDATE SET
                    byte_offset = excluded.byte_offset,
                    file_size = excluded.file_size,
                    mtime_ns = excluded.mtime_ns,
                    unrecognized_lines = excluded.unrecognized_lines,
                    state_json = excluded.state_json,
                    head_hash = excluded.head_hash,
                    tail_hash = excluded.tail_hash,
                    updated_at = excluded.updated_at
                """,
                (
                    src_str,
                    tool,
                    res.new_offset,
                    st.st_size,
                    st.st_mtime_ns,
                    prev_unrec + res.unrecognized_lines,
                    json.dumps(res.state, ensure_ascii=False),
                    head_hash,
                    tail_hash,
                    _now_iso(),
                ),
            )
            self.conn.commit()
            stats.files_scanned += 1
            stats.events_seen += len(res.events)
            if was_reset:
                pass

        # Keep cached project labels in sync with the current `[projects]` prefix mapping
        self.recompute_projects(project_prefixes)
        # Attribute usage events to key switches from history.jsonl (left-closed, right-open intervals)
        stats.attributed_events = self.backfill_key_attribution(paths)

        # Compute total unrecognized lines across tracked files for requested tools
        placeholders = ",".join("?" for _ in tools)
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(unrecognized_lines), 0) AS total FROM file_state WHERE tool IN ({placeholders})",
            tuple(tools),
        ).fetchone()
        stats.unrecognized_lines_total = int(row["total"]) if row else 0
        return stats

    def backfill_key_attribution(self, paths: AppPaths) -> int:
        """Fill usage_events.key_fingerprint / profile_id from history.jsonl switch intervals.

        Intervals per tool are [switch_i.ts_utc, switch_{i+1}.ts_utc) with the last switch open-ended.
        Timestamps are compared via julianday() so 'Z' UTC strings and timezone offsets never mix.
        """
        events = iter_key_switch_history(paths)
        if not events:
            return 0
        by_tool: dict[str, list[dict[str, Any]]] = {}
        for ev in events:
            by_tool.setdefault(ev["tool"], []).append(ev)
        updated_total = 0
        for tool, items in by_tool.items():
            items.sort(key=lambda e: e["ts_utc"])
            for i, item in enumerate(items):
                start_iso = item["ts_utc"]
                end_iso = items[i + 1]["ts_utc"] if i + 1 < len(items) else None
                fp = item["key_fingerprint"]
                pid = item["profile_id"] or ""
                if end_iso is not None:
                    cur = self.conn.execute(
                        """
                        UPDATE usage_events
                        SET key_fingerprint = ?, profile_id = ?
                        WHERE tool = ?
                          AND julianday(ts_utc) >= julianday(?)
                          AND julianday(ts_utc) < julianday(?)
                          AND (key_fingerprint != ? OR profile_id != ?)
                        """,
                        (fp, pid, tool, start_iso, end_iso, fp, pid),
                    )
                else:
                    cur = self.conn.execute(
                        """
                        UPDATE usage_events
                        SET key_fingerprint = ?, profile_id = ?
                        WHERE tool = ?
                          AND julianday(ts_utc) >= julianday(?)
                          AND (key_fingerprint != ? OR profile_id != ?)
                        """,
                        (fp, pid, tool, start_iso, fp, pid),
                    )
                if cur.rowcount and cur.rowcount > 0:
                    updated_total += int(cur.rowcount)
        if updated_total:
            self.conn.commit()
        return updated_total

    def recompute_projects(self, project_prefixes: Mapping[str, str] | None = None) -> int:
        """Recompute cached `project` labels after the `[projects]` mapping changes."""
        rows = self.conn.execute("SELECT DISTINCT cwd, project FROM usage_events").fetchall()
        updates: list[tuple[str, str, str]] = []
        for r in rows:
            cwd = str(r["cwd"] or "")
            current = str(r["project"] or "")
            new_label = resolve_project(cwd, project_prefixes)
            if new_label != current:
                updates.append((new_label, cwd, current))
        if updates:
            self.conn.executemany(
                "UPDATE usage_events SET project = ? WHERE cwd = ? AND project = ?",
                updates,
            )
            self.conn.commit()
        return len(updates)

    def _upsert_events(self, events: list[UsageEvent]) -> None:
        self.conn.executemany(
            """
            INSERT INTO usage_events (
                tool, session_id, event_id, agent_id, model,
                ts_utc, local_date, cwd, project,
                input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                source_file
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tool, session_id, event_id) DO UPDATE SET
                model = excluded.model,
                input_tokens = MAX(usage_events.input_tokens, excluded.input_tokens),
                output_tokens = MAX(usage_events.output_tokens, excluded.output_tokens),
                cache_read_tokens = MAX(usage_events.cache_read_tokens, excluded.cache_read_tokens),
                cache_write_tokens = MAX(usage_events.cache_write_tokens, excluded.cache_write_tokens)
            """,
            [
                (
                    e.tool,
                    e.session_id,
                    e.event_id,
                    e.agent_id,
                    e.model,
                    e.ts_utc,
                    e.local_date,
                    e.cwd,
                    e.project,
                    e.input_tokens,
                    e.output_tokens,
                    e.cache_read_tokens,
                    e.cache_write_tokens,
                    e.source_file,
                )
                for e in events
            ],
        )

    def unrecognized_summary(self, tools: tuple[str, ...] | None = None) -> dict[str, int]:
        if tools:
            placeholders = ",".join("?" for _ in tools)
            rows = self.conn.execute(
                f"SELECT tool, COALESCE(SUM(unrecognized_lines), 0) AS cnt FROM file_state WHERE tool IN ({placeholders}) GROUP BY tool",
                tuple(tools),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT tool, COALESCE(SUM(unrecognized_lines), 0) AS cnt FROM file_state GROUP BY tool"
            ).fetchall()
        return {str(r["tool"]): int(r["cnt"]) for r in rows}

    def query_summary(
        self,
        *,
        group_by: str,
        date_from: str | None = None,
        date_to: str | None = None,
        tool_filter: str | None = None,
        price_table: PriceTable | None = None,
    ) -> dict[str, Any]:
        col_map = {
            "day": "local_date",
            "tool": "tool",
            "model": "model",
            "project": "project",
        }
        if group_by not in col_map:
            raise ValueError(f"不支持的分组维度: {group_by}")
        group_col = col_map[group_by]

        clauses: list[str] = []
        params: list[Any] = []
        if date_from:
            clauses.append("local_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("local_date <= ?")
            params.append(date_to)
        if tool_filter:
            clauses.append("tool = ?")
            params.append(tool_filter)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        # Aggregate at (group_col, model) granularity so cost calculations are always exact per model
        sql = f"""
            SELECT
                {group_col} AS grp_key,
                model,
                COUNT(*) AS events,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(cache_read_tokens) AS cache_read_tokens,
                SUM(cache_write_tokens) AS cache_write_tokens
            FROM usage_events
            {where_sql}
            GROUP BY {group_col}, model
            ORDER BY {group_col} ASC, model ASC
        """
        buckets: dict[str, dict[str, Any]] = {}
        totals = {
            "events": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "total_tokens": 0,
            "cost": 0.0,
            "has_priced": False,
            "unpriced_models": set(),
        }

        for r in self.conn.execute(sql, params):
            gk = str(r["grp_key"])
            model = str(r["model"])
            ev = int(r["events"])
            inp = int(r["input_tokens"])
            out = int(r["output_tokens"])
            cr = int(r["cache_read_tokens"])
            cw = int(r["cache_write_tokens"])
            tot = inp + out + cr + cw

            b = buckets.setdefault(
                gk,
                {
                    "key": gk,
                    "events": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                    "total_tokens": 0,
                    "cost": 0.0,
                    "priced_any": False,
                    "unpriced_models": set(),
                },
            )
            b["events"] += ev
            b["input_tokens"] += inp
            b["output_tokens"] += out
            b["cache_read_tokens"] += cr
            b["cache_write_tokens"] += cw
            b["total_tokens"] += tot

            totals["events"] += ev
            totals["input_tokens"] += inp
            totals["output_tokens"] += out
            totals["cache_read_tokens"] += cr
            totals["cache_write_tokens"] += cw
            totals["total_tokens"] += tot

            mp = price_table.lookup(model) if price_table else None
            if mp is not None:
                c = mp.estimate_cost(inp, out, cr, cw)
                b["cost"] += c
                b["priced_any"] = True
                totals["cost"] += c
                totals["has_priced"] = True
            else:
                b["unpriced_models"].add(model)
                totals["unpriced_models"].add(model)

        rows: list[dict[str, Any]] = []
        for b in buckets.values():
            unpriced = sorted(b["unpriced_models"])
            if not b["priced_any"]:
                cost_val: float | None = None
                cost_label = "未配置价格"
            elif unpriced:
                cost_val = round(b["cost"], 4)
                cost_label = f"¥{b['cost']:.4f}*（部分未配价）"
            else:
                cost_val = round(b["cost"], 4)
                cost_label = f"¥{b['cost']:.4f}"
            prompt_denom = b["input_tokens"] + b["cache_read_tokens"] + b["cache_write_tokens"]
            hit_rate = (b["cache_read_tokens"] / prompt_denom) if prompt_denom > 0 else 0.0
            rows.append(
                {
                    "key": b["key"],
                    "events": b["events"],
                    "input_tokens": b["input_tokens"],
                    "output_tokens": b["output_tokens"],
                    "cache_read_tokens": b["cache_read_tokens"],
                    "cache_write_tokens": b["cache_write_tokens"],
                    "total_tokens": b["total_tokens"],
                    "cache_hit_rate": hit_rate,
                    "cost": cost_val,
                    "cost_label": cost_label,
                    "unpriced_models": unpriced,
                }
            )

        if group_by == "day":
            rows.sort(key=lambda x: x["key"])
        else:
            rows.sort(key=lambda x: x["total_tokens"], reverse=True)

        total_prompt = totals["input_tokens"] + totals["cache_read_tokens"] + totals["cache_write_tokens"]
        total_unpriced = sorted(totals["unpriced_models"])
        if not totals["has_priced"]:
            total_cost_val: float | None = None
            total_cost_label = "未配置价格"
        elif total_unpriced:
            total_cost_val = round(totals["cost"], 4)
            total_cost_label = f"¥{totals['cost']:.4f}*（含 {len(total_unpriced)} 个未配价模型）"
        else:
            total_cost_val = round(totals["cost"], 4)
            total_cost_label = f"¥{totals['cost']:.4f}"

        unrec_by_tool = self.unrecognized_summary((tool_filter,) if tool_filter else None)
        return {
            "group_by": group_by,
            "date_from": date_from,
            "date_to": date_to,
            "tool_filter": tool_filter,
            "rows": rows,
            "totals": {
                "events": totals["events"],
                "input_tokens": totals["input_tokens"],
                "output_tokens": totals["output_tokens"],
                "cache_read_tokens": totals["cache_read_tokens"],
                "cache_write_tokens": totals["cache_write_tokens"],
                "total_tokens": totals["total_tokens"],
                "cache_hit_rate": (totals["cache_read_tokens"] / total_prompt) if total_prompt > 0 else 0.0,
                "cost": total_cost_val,
                "cost_label": total_cost_label,
                "unpriced_models": total_unpriced,
            },
            "unrecognized_lines": sum(unrec_by_tool.values()),
            "unrecognized_by_tool": unrec_by_tool,
        }

    def list_observed_models(self) -> list[str]:
        rows = self.conn.execute("SELECT DISTINCT model FROM usage_events ORDER BY model ASC").fetchall()
        return [str(r["model"]) for r in rows]


def read_usage_summary_readonly(db_path: Path) -> tuple[dict[str, int], list[str]]:
    """Read unrecognized counts and observed models from `usage.db` without opening it read-write."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        unrec: dict[str, int] = {}
        if "file_state" in tables:
            rows = conn.execute(
                "SELECT tool, COALESCE(SUM(unrecognized_lines), 0) AS cnt FROM file_state GROUP BY tool"
            ).fetchall()
            unrec = {str(r["tool"]): int(r["cnt"]) for r in rows}
        observed: list[str] = []
        if "usage_events" in tables:
            rows = conn.execute("SELECT DISTINCT model FROM usage_events ORDER BY model ASC").fetchall()
            observed = [str(r["model"]) for r in rows]
        return unrec, observed
    finally:
        conn.close()
