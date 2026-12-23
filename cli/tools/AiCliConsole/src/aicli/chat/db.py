"""SQLite FTS5 storage layer for independent `chat.db`."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import ChatMessage, SessionRecord

SCHEMA_VERSION = "1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    indexed_at TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    workspace TEXT NOT NULL DEFAULT '',
    project TEXT NOT NULL DEFAULT '其他',
    cwd TEXT NOT NULL DEFAULT '',
    source_file TEXT NOT NULL UNIQUE,
    started_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    turn_count INTEGER NOT NULL DEFAULT 0,
    model TEXT NOT NULL DEFAULT '',
    git_branch TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_sessions_tool_sid ON sessions(tool, session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_pk INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    turn_index INTEGER NOT NULL,
    role TEXT NOT NULL,
    ts TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    char_count INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session_turn ON messages(session_pk, turn_index, id);
CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts DESC);
CREATE INDEX IF NOT EXISTS idx_messages_role ON messages(role);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    doc_id UNINDEXED,
    tokens,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS failures (
    path TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    seen_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class ChatDB:
    """Context-managed SQLite connection wrapper for `chat.db`."""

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
            self.conn.execute("PRAGMA foreign_keys=ON;")
            self.conn.executescript(SCHEMA_SQL)
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                ("schema_version", SCHEMA_VERSION),
            )
            self.conn.commit()

    def __enter__(self) -> "ChatDB":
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

    def get_file_state(self, source_file: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM files WHERE path = ?",
            (source_file,),
        ).fetchone()

    def list_tracked_files(self, tools: Sequence[str]) -> list[str]:
        if not tools:
            return []
        placeholders = ",".join("?" for _ in tools)
        rows = self.conn.execute(
            f"SELECT path FROM files WHERE tool IN ({placeholders})",
            tuple(tools),
        ).fetchall()
        return [str(r["path"]) for r in rows]

    def _delete_session_rows_in_tx(self, source_file: str) -> bool:
        existing = self.conn.execute(
            "SELECT id FROM sessions WHERE source_file = ?",
            (source_file,),
        ).fetchone()
        if existing is None:
            return False
        sess_pk = int(existing["id"])
        self.conn.execute(
            "DELETE FROM messages_fts WHERE doc_id IN (SELECT id FROM messages WHERE session_pk = ?)",
            (sess_pk,),
        )
        self.conn.execute("DELETE FROM messages WHERE session_pk = ?", (sess_pk,))
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (sess_pk,))
        return True

    def replace_session_atomic(
        self,
        *,
        session: SessionRecord,
        messages: Sequence[ChatMessage],
        size: int,
        mtime_ns: int,
        content_hash: str,
        tokenizer: Callable[[str], str],
    ) -> str:
        """Atomically replace one session, its messages, FTS entries, and file record.

        Returns `"added"` or `"updated"`.
        """
        with self.conn:
            existed = self._delete_session_rows_in_tx(session.source_file)
            cur = self.conn.execute(
                """
                INSERT INTO sessions(
                    session_id, tool, workspace, project, cwd, source_file,
                    started_at, updated_at, turn_count, model, git_branch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session.session_id,
                    session.tool,
                    session.workspace,
                    session.project,
                    session.cwd,
                    session.source_file,
                    session.started_at,
                    session.updated_at,
                    session.turn_count,
                    session.model,
                    session.git_branch,
                ),
            )
            sess_pk = int(cur.lastrowid)
            for msg in messages:
                mcur = self.conn.execute(
                    """
                    INSERT INTO messages(
                        session_pk, session_id, turn_index, role, ts, text, content_hash, char_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sess_pk,
                        session.session_id,
                        msg.turn_index,
                        msg.role,
                        msg.ts,
                        msg.text,
                        msg.content_hash,
                        msg.char_count,
                    ),
                )
                doc_id = int(mcur.lastrowid)
                tokens = tokenizer(msg.text)
                if tokens:
                    self.conn.execute(
                        "INSERT INTO messages_fts(doc_id, tokens) VALUES (?, ?)",
                        (doc_id, tokens),
                    )
            self.conn.execute(
                """
                INSERT OR REPLACE INTO files(path, tool, size, mtime_ns, content_hash, indexed_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'ok')
                """,
                (session.source_file, session.tool, size, mtime_ns, content_hash, now_iso()),
            )
            self.conn.execute("DELETE FROM failures WHERE path = ?", (session.source_file,))
        return "updated" if existed else "added"

    def touch_file_state(
        self,
        *,
        source_file: str,
        tool: str,
        size: int,
        mtime_ns: int,
        content_hash: str,
        status: str = "ok",
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO files(path, tool, size, mtime_ns, content_hash, indexed_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (source_file, tool, size, mtime_ns, content_hash, now_iso(), status),
            )
            if status == "ok":
                self.conn.execute("DELETE FROM failures WHERE path = ?", (source_file,))

    def delete_source_file_atomic(self, source_file: str, *, clear_failure: bool = True) -> bool:
        with self.conn:
            removed_session = self._delete_session_rows_in_tx(source_file)
            cur = self.conn.execute("DELETE FROM files WHERE path = ?", (source_file,))
            if clear_failure:
                self.conn.execute("DELETE FROM failures WHERE path = ?", (source_file,))
        return removed_session or cur.rowcount > 0

    def record_failure(
        self,
        *,
        source_file: str,
        tool: str,
        reason: str,
        size: int = 0,
        mtime_ns: int = 0,
        status: str = "failed",
        drop_existing_session: bool = False,
    ) -> None:
        with self.conn:
            if drop_existing_session:
                self._delete_session_rows_in_tx(source_file)
            self.conn.execute(
                """
                INSERT OR REPLACE INTO failures(path, reason, size, seen_at)
                VALUES (?, ?, ?, ?)
                """,
                (source_file, reason, size, now_iso()),
            )
            self.conn.execute(
                """
                INSERT OR REPLACE INTO files(path, tool, size, mtime_ns, content_hash, indexed_at, status)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (source_file, tool, size, mtime_ns, now_iso(), status),
            )

    def clear_tools(self, tools: Iterable[str]) -> None:
        tool_list = list(tools)
        if not tool_list:
            return
        placeholders = ",".join("?" for _ in tool_list)
        with self.conn:
            sess_rows = self.conn.execute(
                f"SELECT id, source_file FROM sessions WHERE tool IN ({placeholders})",
                tuple(tool_list),
            ).fetchall()
            for r in sess_rows:
                sess_pk = int(r["id"])
                self.conn.execute(
                    "DELETE FROM messages_fts WHERE doc_id IN (SELECT id FROM messages WHERE session_pk = ?)",
                    (sess_pk,),
                )
                self.conn.execute("DELETE FROM messages WHERE session_pk = ?", (sess_pk,))
            file_rows = self.conn.execute(
                f"SELECT path FROM files WHERE tool IN ({placeholders})",
                tuple(tool_list),
            ).fetchall()
            for r in file_rows:
                self.conn.execute("DELETE FROM failures WHERE path = ?", (str(r["path"]),))
            self.conn.execute(f"DELETE FROM sessions WHERE tool IN ({placeholders})", tuple(tool_list))
            self.conn.execute(f"DELETE FROM files WHERE tool IN ({placeholders})", tuple(tool_list))


def open_existing_readonly(db_path: Path) -> ChatDB | None:
    """Open `chat.db` in read-only mode if it exists; return None without creating it otherwise."""
    if not db_path.exists():
        return None
    return ChatDB(db_path, readonly=True)
