"""SQLite WAL + FTS5 index layer for independent `memory.db`."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Sequence

from ..chat.search import make_snippet, parse_search_query, tokenize_text
from .markdown_store import scan_memory_files
from .models import MemoryItem, compute_content_hash, now_iso

SCHEMA_VERSION = "1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    source TEXT NOT NULL DEFAULT 'manual',
    created TEXT NOT NULL DEFAULT '',
    updated TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL DEFAULT '',
    embedding BLOB
);

CREATE INDEX IF NOT EXISTS idx_memories_scope_status ON memories(scope, status);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_memories_updated ON memories(updated DESC);
CREATE INDEX IF NOT EXISTS idx_memories_source ON memories(source);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    mem_id UNINDEXED,
    title_tokens,
    tags_tokens,
    body_tokens,
    tokenize='unicode61'
);
"""


def _row_to_item(row: sqlite3.Row) -> MemoryItem:
    try:
        tags_raw = json.loads(str(row["tags_json"] or "[]"))
        tags = [str(t) for t in tags_raw] if isinstance(tags_raw, list) else []
    except json.JSONDecodeError:
        tags = []
    return MemoryItem(
        id=str(row["id"]),
        title=str(row["title"]),
        scope=str(row["scope"]),
        kind=str(row["kind"]),
        tags=tags,
        status=str(row["status"]),
        source=str(row["source"]),
        created=str(row["created"]),
        updated=str(row["updated"]),
        content=str(row["content"]),
        file_path=str(row["file_path"]),
        content_hash=str(row["content_hash"]),
    )


class MemoryDB:
    """Context-managed SQLite FTS5 wrapper for `%LOCALAPPDATA%\\AiCliConsole\\memory.db`."""

    def __init__(self, db_path: Path, *, readonly: bool = False) -> None:
        self.db_path = db_path
        self.readonly = readonly
        if readonly:
            uri = f"{db_path.resolve().as_uri()}?mode=ro"
            self.conn = sqlite3.connect(uri, uri=True, timeout=30.0)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA busy_timeout=30000;")
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(db_path), timeout=30.0)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA busy_timeout=30000;")
            self.conn.executescript(SCHEMA_SQL)
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                ("schema_version", SCHEMA_VERSION),
            )
            self.conn.commit()

    def __enter__(self) -> "MemoryDB":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None  # type: ignore[assignment]

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default

    def set_meta(self, key: str, value: str, *, commit: bool = False) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            (key, value),
        )
        if commit:
            self.conn.commit()

    def _upsert_in_tx(self, item: MemoryItem, *, mtime_ns: int = 0) -> None:
        chash = item.content_hash or compute_content_hash(item.content)
        self.conn.execute(
            """
            INSERT INTO memories(
                id, title, scope, kind, tags_json, status, source,
                created, updated, content, file_path, mtime_ns, content_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                scope = excluded.scope,
                kind = excluded.kind,
                tags_json = excluded.tags_json,
                status = excluded.status,
                source = excluded.source,
                created = excluded.created,
                updated = excluded.updated,
                content = excluded.content,
                file_path = excluded.file_path,
                mtime_ns = excluded.mtime_ns,
                content_hash = excluded.content_hash
            """,
            (
                item.id,
                item.title,
                item.scope,
                item.kind,
                json.dumps(item.tags, ensure_ascii=False),
                item.status,
                item.source,
                item.created,
                item.updated,
                item.content,
                item.file_path,
                int(mtime_ns),
                chash,
            ),
        )
        self.conn.execute("DELETE FROM memories_fts WHERE mem_id = ?", (item.id,))
        self.conn.execute(
            """
            INSERT INTO memories_fts(mem_id, title_tokens, tags_tokens, body_tokens)
            VALUES (?, ?, ?, ?)
            """,
            (
                item.id,
                tokenize_text(item.title),
                tokenize_text(" ".join(item.tags)),
                tokenize_text(item.content),
            ),
        )

    def upsert_item(self, item: MemoryItem, *, mtime_ns: int = 0) -> None:
        with self.conn:
            self._upsert_in_tx(item, mtime_ns=mtime_ns)

    def delete_item(self, mem_id: str) -> bool:
        with self.conn:
            self.conn.execute("DELETE FROM memories_fts WHERE mem_id = ?", (mem_id,))
            cur = self.conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
        return cur.rowcount > 0

    def get_item(self, mem_id: str) -> MemoryItem | None:
        row = self.conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
        return _row_to_item(row) if row is not None else None

    def list_existing_sources(self) -> set[str]:
        rows = self.conn.execute("SELECT DISTINCT source FROM memories WHERE source != ''").fetchall()
        return {str(r["source"]) for r in rows}

    def list_items(
        self,
        *,
        allowed_scopes: Sequence[str] | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[MemoryItem]:
        where: list[str] = []
        params: list[Any] = []
        if allowed_scopes is not None:
            if not allowed_scopes:
                return []
            placeholders = ",".join("?" for _ in allowed_scopes)
            where.append(f"scope IN ({placeholders})")
            params.extend(allowed_scopes)
        if status and status != "all":
            where.append("status = ?")
            params.append(status)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        safe_limit = max(1, min(int(limit or 50), 500))
        params.append(safe_limit)
        rows = self.conn.execute(
            f"SELECT * FROM memories {where_sql} ORDER BY updated DESC, id ASC LIMIT ?",
            tuple(params),
        ).fetchall()
        return [_row_to_item(r) for r in rows]

    def search_items(
        self,
        query: str,
        *,
        allowed_scopes: Sequence[str] | None = None,
        status: str | None = "active",
        kind: str | None = None,
        limit: int = 10,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Run FTS5 hybrid search strictly bounded by `allowed_scopes` firewall (or all scopes if None)."""
        if allowed_scopes is not None and not allowed_scopes:
            return [], []
        fts_expr, pos_terms, neg_terms, phrase_terms = parse_search_query(query)
        if not fts_expr:
            return [], []

        where = ["memories_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if allowed_scopes is not None:
            placeholders = ",".join("?" for _ in allowed_scopes)
            where.append(f"m.scope IN ({placeholders})")
            params.extend(allowed_scopes)
        if status and status != "all":
            where.append("m.status = ?")
            params.append(status)
        if kind:
            where.append("m.kind = ?")
            params.append(kind)

        safe_limit = max(1, min(int(limit or 10), 200))
        fetch_limit = min(max(safe_limit * 5, 50), 500)
        params.append(fetch_limit)

        sql = f"""
            SELECT
                m.*,
                bm25(memories_fts, 0.0, 5.0, 3.0, 1.0) AS score
            FROM memories_fts
            JOIN memories m ON m.id = memories_fts.mem_id
            WHERE {" AND ".join(where)}
            ORDER BY score ASC, m.updated DESC
            LIMIT ?
        """
        try:
            rows = self.conn.execute(sql, tuple(params)).fetchall()
        except sqlite3.OperationalError:
            return [], []
        results: list[dict[str, Any]] = []
        for r in rows:
            item = _row_to_item(r)
            haystack = f"{item.title}\n{' '.join(item.tags)}\n{item.content}".lower()
            if phrase_terms and any(pt.lower() not in haystack for pt in phrase_terms):
                continue
            if neg_terms and any(nt.lower() in haystack for nt in neg_terms):
                continue
            snippet = make_snippet(item.content or item.title, pos_terms, window=220, mask_sensitive=True)
            data = item.to_dict(include_content=True)
            data["score"] = round(float(r["score"] or 0.0), 4)
            data["snippet"] = snippet
            results.append(data)
            if len(results) >= safe_limit:
                break
        return results, pos_terms

    def list_scopes_summary(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT scope, status, COUNT(*) AS cnt
            FROM memories
            GROUP BY scope, status
            ORDER BY scope ASC
            """
        ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for r in rows:
            sc = str(r["scope"])
            st = str(r["status"])
            cnt = int(r["cnt"])
            entry = grouped.setdefault(
                sc,
                {"scope": sc, "total": 0, "active": 0, "draft": 0, "archived": 0, "superseded": 0},
            )
            entry["total"] += cnt
            if st in entry:
                entry[st] += cnt
        return list(grouped.values())

    def stats(self) -> dict[str, Any]:
        total = int(self.conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
        by_status: dict[str, int] = {"active": 0, "draft": 0, "archived": 0, "superseded": 0}
        for r in self.conn.execute("SELECT status, COUNT(*) AS cnt FROM memories GROUP BY status").fetchall():
            by_status[str(r["status"])] = int(r["cnt"])
        by_kind: dict[str, int] = {}
        for r in self.conn.execute("SELECT kind, COUNT(*) AS cnt FROM memories GROUP BY kind ORDER BY cnt DESC").fetchall():
            by_kind[str(r["kind"])] = int(r["cnt"])
        try:
            db_size = int(self.db_path.stat().st_size)
        except OSError:
            db_size = 0
        return {
            "db_path": str(self.db_path),
            "db_size_bytes": db_size,
            "total": total,
            "by_status": by_status,
            "by_kind": by_kind,
            "scopes": self.list_scopes_summary(),
            "last_synced_at": self.get_meta("last_synced_at", "") or "",
        }

    def sync_from_markdown(self, memory_md_dir: Path, *, full: bool = False) -> dict[str, Any]:
        """Synchronize Markdown source-of-truth files into `memory.db` (incremental or full)."""
        found, parse_errors = scan_memory_files(memory_md_dir)
        added = 0
        updated = 0
        skipped = 0
        removed = 0

        existing_rows = {
            str(r["id"]): (str(r["file_path"]), int(r["mtime_ns"]), str(r["content_hash"]))
            for r in self.conn.execute("SELECT id, file_path, mtime_ns, content_hash FROM memories").fetchall()
        }
        seen_ids: set[str] = set()

        with self.conn:
            if full:
                self.conn.execute("DELETE FROM memories_fts")
                self.conn.execute("DELETE FROM memories")
                existing_rows = {}
            for item, mtime_ns in found:
                seen_ids.add(item.id)
                prev = existing_rows.get(item.id)
                if prev is None:
                    self._upsert_in_tx(item, mtime_ns=mtime_ns)
                    added += 1
                else:
                    prev_path, prev_mtime, prev_hash = prev
                    if (
                        prev_path == item.file_path
                        and prev_mtime == mtime_ns
                        and prev_hash == item.content_hash
                    ):
                        skipped += 1
                    else:
                        self._upsert_in_tx(item, mtime_ns=mtime_ns)
                        updated += 1
            for old_id in list(existing_rows.keys()):
                if old_id not in seen_ids:
                    self.conn.execute("DELETE FROM memories_fts WHERE mem_id = ?", (old_id,))
                    self.conn.execute("DELETE FROM memories WHERE id = ?", (old_id,))
                    removed += 1
            self.set_meta("last_synced_at", now_iso(), commit=False)

        return {
            "ok": len(parse_errors) == 0,
            "full": bool(full),
            "memory_md_dir": str(memory_md_dir),
            "scanned": len(found),
            "added": added,
            "updated": updated,
            "skipped": skipped,
            "removed": removed,
            "errors": parse_errors,
            "message": f"记忆索引同步完成：新增 {added}，更新 {updated}，未变 {skipped}，清理 {removed}"
            + (f"（解析失败 {len(parse_errors)} 个）" if parse_errors else ""),
        }


def open_existing_readonly(db_path: Path) -> MemoryDB | None:
    if not db_path.exists():
        return None
    return MemoryDB(db_path, readonly=True)
