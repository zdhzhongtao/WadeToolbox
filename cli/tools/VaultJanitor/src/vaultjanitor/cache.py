"""SQLite 索引、解析摘要与同大小候选 SHA-256 哈希缓存。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from .models import FrontmatterInfo, LinkRef, ParsedNote


SCHEMA_VERSION = 1


class VaultCache:
    """管理 %LOCALAPPDATA%\\VaultJanitor\\cache.db。"""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.conn.execute("PRAGMA busy_timeout=10000;")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS files (
                rel_key TEXT PRIMARY KEY,
                rel_path TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                kind TEXT NOT NULL,
                top_zone TEXT NOT NULL,
                sha256 TEXT
            );

            CREATE TABLE IF NOT EXISTS note_cache (
                rel_key TEXT PRIMARY KEY,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                payload TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS html_refs (
                rel_key TEXT PRIMARY KEY,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                refs_json TEXT NOT NULL
            );
            """
        )
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if not row or int(row["value"]) != SCHEMA_VERSION:
            self.conn.executescript(
                """
                DELETE FROM files;
                DELETE FROM note_cache;
                DELETE FROM html_refs;
                """
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> VaultCache:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value)
        )

    def reset_for_vault(self, vault_path: str) -> None:
        """若 cache.db 中记录的库路径变化，清空旧索引避免串库。"""
        norm = str(Path(vault_path).resolve()).lower()
        existing = self.get_meta("vault_path", "")
        if existing and existing != norm:
            self.conn.executescript(
                """
                DELETE FROM files;
                DELETE FROM note_cache;
                DELETE FROM html_refs;
                """
            )
        self.set_meta("vault_path", norm)
        self.conn.commit()

    def load_file_hashes(self) -> dict[str, tuple[int, int, str]]:
        """返回 {rel_key: (size, mtime_ns, sha256)}（仅含已有哈希的条目）。"""
        rows = self.conn.execute(
            "SELECT rel_key, size, mtime_ns, sha256 FROM files WHERE sha256 IS NOT NULL AND sha256 != ''"
        ).fetchall()
        return {
            str(r["rel_key"]): (int(r["size"]), int(r["mtime_ns"]), str(r["sha256"]))
            for r in rows
        }

    def save_files_snapshot(
        self,
        entries: list[tuple[str, str, int, int, str, str, str | None]],
    ) -> None:
        """用增量 upsert + 清理过期键替换 files 表（避免每次扫描全表 DELETE+INSERT）。"""
        self.conn.execute(
            "CREATE TEMP TABLE IF NOT EXISTS _scan_keys (rel_key TEXT PRIMARY KEY)"
        )
        self.conn.execute("DELETE FROM _scan_keys")
        self.conn.executemany(
            "INSERT OR IGNORE INTO _scan_keys (rel_key) VALUES (?)",
            [(e[0],) for e in entries],
        )
        self.conn.executemany(
            """
            INSERT INTO files (rel_key, rel_path, size, mtime_ns, kind, top_zone, sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(rel_key) DO UPDATE SET
                rel_path = excluded.rel_path,
                size = excluded.size,
                mtime_ns = excluded.mtime_ns,
                kind = excluded.kind,
                top_zone = excluded.top_zone,
                sha256 = excluded.sha256
            """,
            entries,
        )
        self.conn.execute(
            "DELETE FROM files WHERE rel_key NOT IN (SELECT rel_key FROM _scan_keys)"
        )
        self.conn.execute("DELETE FROM _scan_keys")
        # 同步清理过期 note_cache 和 html_refs
        self.conn.execute(
            "DELETE FROM note_cache WHERE rel_key NOT IN (SELECT rel_key FROM files WHERE kind = 'note')"
        )
        self.conn.execute(
            "DELETE FROM html_refs WHERE rel_key NOT IN (SELECT rel_key FROM files WHERE kind = 'html')"
        )
        self.conn.commit()

    def load_note_cache_map(self) -> dict[str, tuple[int, int, str]]:
        rows = self.conn.execute(
            "SELECT rel_key, size, mtime_ns, payload FROM note_cache"
        ).fetchall()
        return {
            str(r["rel_key"]): (int(r["size"]), int(r["mtime_ns"]), str(r["payload"]))
            for r in rows
        }

    def upsert_note_cache_batch(
        self, rows: list[tuple[str, int, int, str]]
    ) -> None:
        if not rows:
            return
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO note_cache (rel_key, size, mtime_ns, payload)
            VALUES (?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()

    def load_html_refs_map(self) -> dict[str, tuple[int, int, str]]:
        rows = self.conn.execute(
            "SELECT rel_key, size, mtime_ns, refs_json FROM html_refs"
        ).fetchall()
        return {
            str(r["rel_key"]): (int(r["size"]), int(r["mtime_ns"]), str(r["refs_json"]))
            for r in rows
        }

    def upsert_html_refs_batch(self, rows: list[tuple[str, int, int, str]]) -> None:
        if not rows:
            return
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO html_refs (rel_key, size, mtime_ns, refs_json)
            VALUES (?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()


def serialize_parsed_note(note: ParsedNote) -> str:
    """序列化 ParsedNote（省略完整 body_text 以控制 cache.db 体积）。"""
    fm = note.frontmatter
    data = {
        "rel_path": note.rel_path,
        "encoding": note.encoding,
        "has_bom": note.has_bom,
        "size": note.size,
        "mtime_ns": note.mtime_ns,
        "newline": note.newline,
        "frontmatter": {
            "status": fm.status,
            "raw": fm.raw,
            "start_offset": fm.start_offset,
            "end_offset": fm.end_offset,
            "keys": fm.keys,
            "duplicate_keys": fm.duplicate_keys,
            "values": fm.values,
            "tags": fm.tags,
            "tags_is_string": fm.tags_is_string,
            "has_missing_open": fm.has_missing_open,
            "date_issues": fm.date_issues,
            "line_count": fm.line_count,
            "complex_reasons": fm.complex_reasons,
        },
        "links": [
            [
                lk.kind,
                lk.raw_target,
                lk.target_path,
                lk.anchor,
                lk.alias,
                lk.line,
                lk.col,
                lk.raw_match,
                lk.start,
                lk.end,
                lk.ref_label,
            ]
            for lk in note.links
        ],
        "inline_tags": note.inline_tags,
        "norm_body_hash": note.norm_body_hash,
        "body_char_count": note.body_char_count,
        "is_empty_file": note.is_empty_file,
        "is_empty_body": note.is_empty_body,
        "is_heading_only": note.is_heading_only,
        "title": note.title,
        "body_tokens": note.body_tokens,
        "read_error": note.read_error,
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def deserialize_parsed_note(payload: str) -> ParsedNote:
    data = json.loads(payload)
    fm_d = data["frontmatter"]
    fm = FrontmatterInfo(
        status=fm_d["status"],
        raw=fm_d["raw"],
        start_offset=fm_d["start_offset"],
        end_offset=fm_d["end_offset"],
        keys=fm_d["keys"],
        duplicate_keys=fm_d["duplicate_keys"],
        values=fm_d["values"],
        tags=fm_d["tags"],
        tags_is_string=fm_d["tags_is_string"],
        has_missing_open=fm_d["has_missing_open"],
        date_issues=fm_d["date_issues"],
        line_count=fm_d["line_count"],
        complex_reasons=fm_d["complex_reasons"],
    )
    links = [
        LinkRef(
            kind=item[0],
            raw_target=item[1],
            target_path=item[2],
            anchor=item[3],
            alias=item[4],
            line=item[5],
            col=item[6],
            raw_match=item[7],
            start=item[8],
            end=item[9],
            ref_label=item[10],
        )
        for item in data["links"]
    ]
    return ParsedNote(
        rel_path=data["rel_path"],
        encoding=data["encoding"],
        has_bom=data["has_bom"],
        size=data["size"],
        mtime_ns=data["mtime_ns"],
        newline=data["newline"],
        frontmatter=fm,
        links=links,
        inline_tags=[(str(t), int(ln)) for t, ln in data["inline_tags"]],
        body_text="",
        norm_body_hash=data["norm_body_hash"],
        body_char_count=data["body_char_count"],
        is_empty_file=data["is_empty_file"],
        is_empty_body=data["is_empty_body"],
        is_heading_only=data["is_heading_only"],
        title=data["title"],
        body_tokens=data["body_tokens"],
        read_error=data["read_error"],
    )
