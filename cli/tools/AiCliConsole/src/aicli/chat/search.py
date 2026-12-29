"""FTS5 tokenization, query builder, search, session listing, stats, and failures."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..paths import AppPaths
from . import CHAT_TOOLS
from .config import ChatConfig, load_chat_config
from .db import ChatDB, open_existing_readonly
from .redact import redact_chat_text

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
_ASCII_RUN_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_QUERY_TOKEN_RE = re.compile(r'(-?"[^"]+"|-?\S+)')
_WS_RE = re.compile(r"\s+")

PRIVACY_NOTICE = (
    "chat.db 仅保存在本机 %LOCALAPPDATA%\\AiCliConsole\\ 目录（与 usage.db 严格分库），"
    "切勿复制到网盘、邮件或共享目录；可随时删除并重建。"
)


def _split_identifier(word: str) -> list[str]:
    out: list[str] = []
    low = word.lower()
    if low:
        out.append(low)
    for part in word.split("_"):
        if not part:
            continue
        plow = part.lower()
        if plow != low:
            out.append(plow)
        subparts = _CAMEL_BOUNDARY_RE.split(part)
        if len(subparts) > 1:
            for sp in subparts:
                slow = sp.lower()
                if slow and slow != plow and slow != low:
                    out.append(slow)
    return out


def tokenize_terms(text: str) -> list[str]:
    """Produce CJK bigram + ASCII/camelCase/snake_case subword tokens."""
    if not text:
        return []
    tokens: list[str] = []
    for m in _CJK_RUN_RE.finditer(text):
        run = m.group(0)
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
            tokens.append(run[-1])
    for m in _ASCII_RUN_RE.finditer(text):
        tokens.extend(_split_identifier(m.group(0)))
    return tokens


def tokenize_text(text: str) -> str:
    """Return space-delimited token string suitable for FTS5 unicode61 indexing."""
    return " ".join(tokenize_terms(text))


def _fts_quote(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _term_to_fts_clause(raw_term: str, *, phrase: bool = False) -> str | None:
    if phrase:
        # For a quoted phrase, keep tokens in contiguous order for CJK runs and ASCII runs
        seq: list[str] = []
        for m in re.finditer(r"[\u4e00-\u9fff\u3400-\u4dbf]+|[A-Za-z0-9_]+", raw_term):
            seg = m.group(0)
            if _CJK_RUN_RE.fullmatch(seg):
                if len(seg) == 1:
                    seq.append(seg)
                else:
                    seq.extend(seg[i : i + 2] for i in range(len(seg) - 1))
            else:
                seq.append(seg.lower())
        if not seq:
            return None
        return " AND ".join(_fts_quote(t) for t in seq)

    toks: list[str] = []
    seen: set[str] = set()
    for m in _CJK_RUN_RE.finditer(raw_term):
        run = m.group(0)
        if len(run) == 1:
            if run not in seen:
                seen.add(run)
                toks.append(run)
        else:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in seen:
                    seen.add(bg)
                    toks.append(bg)
    for m in _ASCII_RUN_RE.finditer(raw_term):
        low = m.group(0).lower()
        if low and low not in seen:
            seen.add(low)
            toks.append(low)
    if not toks:
        return None
    if len(toks) == 1:
        return _fts_quote(toks[0])
    return "(" + " AND ".join(_fts_quote(t) for t in toks) + ")"


def parse_search_query(raw_query: str) -> tuple[str, list[str], list[str], list[str]]:
    """Parse user query into `(fts_match_expr, positive_terms, negative_terms, phrase_terms)`."""
    q = (raw_query or "").strip()
    if not q:
        return "", [], [], []
    pos_clauses: list[str] = []
    neg_clauses: list[str] = []
    positive_terms: list[str] = []
    negative_terms: list[str] = []
    phrase_terms: list[str] = []

    for m in _QUERY_TOKEN_RE.finditer(q):
        token = m.group(1)
        is_neg = False
        if token.startswith("-") and len(token) > 1:
            is_neg = True
            token = token[1:]
        is_phrase = False
        if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
            is_phrase = True
            inner = token[1:-1].strip()
        else:
            inner = token.strip()
        if not inner:
            continue

        clause = _term_to_fts_clause(inner, phrase=is_phrase)
        if is_neg:
            negative_terms.append(inner)
            if clause:
                neg_clauses.append(clause)
        else:
            positive_terms.append(inner)
            if is_phrase:
                phrase_terms.append(inner)
            if clause:
                pos_clauses.append(clause)

    if not pos_clauses:
        return "", positive_terms, negative_terms, phrase_terms
    fts_expr = " AND ".join(pos_clauses)
    if neg_clauses:
        fts_expr = f"{fts_expr} NOT " + " NOT ".join(neg_clauses)
    return fts_expr, positive_terms, negative_terms, phrase_terms


def _utc_ts_to_local_date(ts: str) -> str:
    if not ts:
        return ""
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return ts[:10] if len(ts) >= 10 else ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d")


def _utc_ts_to_local_display(ts: str) -> str:
    if not ts:
        return ""
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return ts
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _date_matches(ts: str, date_from: str | None, date_to: str | None) -> bool:
    if not date_from and not date_to:
        return True
    ld = _utc_ts_to_local_date(ts)
    if not ld:
        return False
    if date_from and ld < date_from:
        return False
    if date_to and ld > date_to:
        return False
    return True


def make_snippet(text: str, terms: list[str], *, window: int = 220, mask_sensitive: bool = True) -> str:
    """Build a compact redacted snippet centered around the first matched term."""
    redacted = redact_chat_text(text, enabled=mask_sensitive)
    flat = _WS_RE.sub(" ", redacted).strip()
    if len(flat) <= window:
        return flat
    lower_flat = flat.lower()
    hit_pos = -1
    for term in terms:
        pos = lower_flat.find(term.lower())
        if pos >= 0 and (hit_pos < 0 or pos < hit_pos):
            hit_pos = pos
    if hit_pos < 0:
        return flat[:window] + "…"
    half = max(40, window // 3)
    start = max(0, hit_pos - half)
    end = min(len(flat), start + window)
    if end - start < window:
        start = max(0, end - window)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return f"{prefix}{flat[start:end]}{suffix}"


def _write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, indent=2))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_chat_last(paths: AppPaths, query: str, results: list[dict[str, Any]]) -> None:
    """Persist metadata-only result mapping for `aicli chat open <index>`."""
    entries = [
        {
            "index": r["index"],
            "tool": r["tool"],
            "session_id": r["session_id"],
            "session_pk": r["session_pk"],
            "project": r["project"],
            "cwd": r["cwd"],
            "source_file": r.get("source_file", ""),
            "turn_index": r["turn_index"],
            "role": r["role"],
            "time": r["time"],
        }
        for r in results
    ]
    _write_json_atomic(
        paths.chat_last_path,
        {
            "query": query,
            "count": len(entries),
            "results": entries,
        },
    )


def search_messages(
    paths: AppPaths,
    config: ChatConfig | None = None,
    *,
    query: str,
    tool: str | None = None,
    project: str | None = None,
    role: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    path_substr: str | None = None,
    sort: str = "relevance",
    limit: int = 20,
    write_last: bool = True,
) -> dict[str, Any]:
    cfg = config if config is not None else load_chat_config(paths.config_path)
    safe_limit = max(1, min(int(limit or 20), 200))
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "query": query,
            "count": 0,
            "highlight_terms": [],
            "results": [],
            "message": "尚未建立会话索引（chat.db 不存在），请先执行 `aicli chat index`。",
        }

    try:
        fts_expr, pos_terms, neg_terms, phrase_terms = parse_search_query(query)
        if not fts_expr:
            return {
                "ok": True,
                "indexed": True,
                "query": query,
                "count": 0,
                "highlight_terms": [],
                "results": [],
                "message": "请输入至少一个有效检索词。",
            }

        where_parts = ["messages_fts MATCH ?"]
        params: list[Any] = [fts_expr]
        if tool:
            where_parts.append("s.tool = ?")
            params.append(tool)
        if project:
            where_parts.append("s.project = ?")
            params.append(project)
        if role:
            where_parts.append("m.role = ?")
            params.append(role)
        if path_substr:
            like = f"%{path_substr.lower()}%"
            where_parts.append("(LOWER(s.cwd) LIKE ? OR LOWER(s.source_file) LIKE ?)")
            params.extend([like, like])

        order_map = {
            "relevance": "bm25(messages_fts) ASC, m.ts DESC",
            "recent": "m.ts DESC, bm25(messages_fts) ASC",
            "oldest": "m.ts ASC, bm25(messages_fts) ASC",
            "agent": "s.tool ASC, m.ts DESC, bm25(messages_fts) ASC",
            "project": "s.project ASC, m.ts DESC, bm25(messages_fts) ASC",
        }
        order_sql = order_map.get(sort, order_map["relevance"])
        # Over-fetch slightly so local-date/phrase/negation post-filters preserve requested limit
        fetch_limit = min(max(safe_limit * 5, 100), 1000)

        sql = f"""
            SELECT
                m.id AS msg_id,
                m.session_pk AS session_pk,
                m.session_id AS session_id,
                m.turn_index AS turn_index,
                m.role AS role,
                m.ts AS ts,
                m.text AS text,
                s.tool AS tool,
                s.project AS project,
                s.cwd AS cwd,
                s.workspace AS workspace,
                s.source_file AS source_file,
                s.model AS model,
                bm25(messages_fts) AS score
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.doc_id
            JOIN sessions s ON s.id = m.session_pk
            WHERE {" AND ".join(where_parts)}
            ORDER BY {order_sql}
            LIMIT ?
        """
        params.append(fetch_limit)

        rows = db.conn.execute(sql, tuple(params)).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            ts = str(r["ts"] or "")
            if not _date_matches(ts, date_from, date_to):
                continue
            raw_text = str(r["text"] or "")
            lower_text = raw_text.lower()
            if phrase_terms and any(pt.lower() not in lower_text for pt in phrase_terms):
                continue
            if neg_terms and any(nt.lower() in lower_text for nt in neg_terms):
                continue
            snippet = make_snippet(raw_text, pos_terms, mask_sensitive=cfg.mask_sensitive)
            results.append(
                {
                    "index": len(results) + 1,
                    "tool": str(r["tool"]),
                    "session_id": str(r["session_id"]),
                    "session_pk": int(r["session_pk"]),
                    "project": str(r["project"] or "其他"),
                    "cwd": str(r["cwd"] or ""),
                    "source_file": str(r["source_file"] or ""),
                    "model": str(r["model"] or ""),
                    "turn_index": int(r["turn_index"]),
                    "role": str(r["role"]),
                    "time": _utc_ts_to_local_display(ts),
                    "ts_utc": ts,
                    "score": round(float(r["score"] or 0.0), 4),
                    "snippet": snippet,
                }
            )
            if len(results) >= safe_limit:
                break

        if write_last:
            write_chat_last(paths, query, results)

        return {
            "ok": True,
            "indexed": True,
            "query": query,
            "count": len(results),
            "highlight_terms": pos_terms,
            "results": results,
        }
    finally:
        db.close()


def list_sessions(
    paths: AppPaths,
    config: ChatConfig | None = None,
    *,
    tool: str | None = None,
    project: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    path_substr: str | None = None,
    sort: str = "recent",
    limit: int = 30,
) -> dict[str, Any]:
    cfg = config if config is not None else load_chat_config(paths.config_path)
    safe_limit = max(1, min(int(limit or 30), 200))
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "count": 0,
            "sessions": [],
            "message": "尚未建立会话索引（chat.db 不存在），请先执行 `aicli chat index`。",
        }
    try:
        where_parts: list[str] = []
        params: list[Any] = []
        if tool:
            where_parts.append("s.tool = ?")
            params.append(tool)
        if project:
            where_parts.append("s.project = ?")
            params.append(project)
        if path_substr:
            like = f"%{path_substr.lower()}%"
            where_parts.append("(LOWER(s.cwd) LIKE ? OR LOWER(s.source_file) LIKE ?)")
            params.extend([like, like])
        where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        fetch_limit = min(max(safe_limit * 3, 60), 600)
        params.append(fetch_limit)

        session_order_map = {
            "recent": "s.updated_at DESC, s.id DESC",
            "relevance": "s.updated_at DESC, s.id DESC",
            "oldest": "s.updated_at ASC, s.id ASC",
            "agent": "s.tool ASC, s.updated_at DESC, s.id DESC",
            "project": "s.project ASC, s.updated_at DESC, s.id DESC",
        }
        session_order_sql = session_order_map.get(sort, session_order_map["recent"])
        rows = db.conn.execute(
            f"""
            SELECT
                s.id,
                s.session_id,
                s.tool,
                s.workspace,
                s.project,
                s.cwd,
                s.source_file,
                s.started_at,
                s.updated_at,
                s.turn_count,
                s.model,
                s.git_branch,
                (
                    SELECT m.text FROM messages m
                    WHERE m.session_pk = s.id AND m.role = 'user'
                    ORDER BY m.turn_index ASC, m.id ASC
                    LIMIT 1
                ) AS first_prompt,
                (
                    SELECT COUNT(*) FROM messages m WHERE m.session_pk = s.id
                ) AS message_count
            FROM sessions s
            {where_sql}
            ORDER BY {session_order_sql}
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()

        sessions: list[dict[str, Any]] = []
        for r in rows:
            upd = str(r["updated_at"] or "")
            if not _date_matches(upd, date_from, date_to):
                continue
            fp = str(r["first_prompt"] or "")
            summary = make_snippet(fp, [], window=120, mask_sensitive=cfg.mask_sensitive) if fp else ""
            sessions.append(
                {
                    "session_pk": int(r["id"]),
                    "session_id": str(r["session_id"]),
                    "tool": str(r["tool"]),
                    "workspace": str(r["workspace"] or ""),
                    "project": str(r["project"] or "其他"),
                    "cwd": str(r["cwd"] or ""),
                    "source_file": str(r["source_file"] or ""),
                    "started_at": _utc_ts_to_local_display(str(r["started_at"] or "")),
                    "updated_at": _utc_ts_to_local_display(upd),
                    "ts_utc": upd,
                    "turn_count": int(r["turn_count"] or 0),
                    "message_count": int(r["message_count"] or 0),
                    "model": str(r["model"] or ""),
                    "git_branch": str(r["git_branch"] or ""),
                    "summary": summary,
                }
            )
            if len(sessions) >= safe_limit:
                break

        return {
            "ok": True,
            "indexed": True,
            "count": len(sessions),
            "sessions": sessions,
        }
    finally:
        db.close()


def _resolve_session_row(db: ChatDB, target: str) -> Any | None:
    raw = str(target or "").strip()
    if not raw:
        return None
    # Exact session_id match
    row = db.conn.execute(
        "SELECT * FROM sessions WHERE session_id = ? ORDER BY updated_at DESC, id DESC LIMIT 1",
        (raw,),
    ).fetchone()
    if row is not None:
        return row
    # Numeric session_pk match
    if raw.isdigit():
        row = db.conn.execute(
            "SELECT * FROM sessions WHERE id = ? LIMIT 1",
            (int(raw),),
        ).fetchone()
        if row is not None:
            return row
    # Prefix match on session_id
    if len(raw) >= 4:
        row = db.conn.execute(
            "SELECT * FROM sessions WHERE session_id LIKE ? ORDER BY updated_at DESC, id DESC LIMIT 1",
            (raw + "%",),
        ).fetchone()
        if row is not None:
            return row
    return None


def parse_show_target(target: str) -> tuple[str, int | None]:
    raw = (target or "").strip()
    if ":" in raw:
        head, tail = raw.rsplit(":", 1)
        if tail.isdigit() and head:
            return head, int(tail)
    return raw, None


def get_session_detail(
    paths: AppPaths,
    config: ChatConfig | None = None,
    *,
    target: str,
    turn: int | None = None,
    full: bool = False,
    preview_chars: int = 2000,
) -> dict[str, Any]:
    cfg = config if config is not None else load_chat_config(paths.config_path)
    sid_target, parsed_turn = parse_show_target(target)
    effective_turn = turn if turn is not None else parsed_turn

    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return {
            "ok": False,
            "error": "尚未建立会话索引（chat.db 不存在），请先执行 `aicli chat index`。",
        }
    try:
        sess = _resolve_session_row(db, sid_target)
        if sess is None:
            return {"ok": False, "error": f"未找到会话: {sid_target}"}
        sess_pk = int(sess["id"])
        if effective_turn is not None:
            rows = db.conn.execute(
                """
                SELECT id, turn_index, role, ts, text, char_count
                FROM messages
                WHERE session_pk = ? AND turn_index = ?
                ORDER BY id ASC
                """,
                (sess_pk, int(effective_turn)),
            ).fetchall()
        else:
            rows = db.conn.execute(
                """
                SELECT id, turn_index, role, ts, text, char_count
                FROM messages
                WHERE session_pk = ?
                ORDER BY turn_index ASC, id ASC
                """,
                (sess_pk,),
            ).fetchall()

        turns_map: dict[int, list[dict[str, Any]]] = {}
        any_truncated = False
        for r in rows:
            raw_text = redact_chat_text(str(r["text"] or ""), enabled=cfg.mask_sensitive)
            truncated = False
            display_text = raw_text
            if not full and len(raw_text) > preview_chars:
                display_text = raw_text[:preview_chars] + "\n[...内容已截断，加 --full 或点击「显示全文」查看完整内容]"
                truncated = True
                any_truncated = True
            t_idx = int(r["turn_index"])
            turns_map.setdefault(t_idx, []).append(
                {
                    "id": int(r["id"]),
                    "turn_index": t_idx,
                    "role": str(r["role"]),
                    "time": _utc_ts_to_local_display(str(r["ts"] or "")),
                    "ts_utc": str(r["ts"] or ""),
                    "text": display_text,
                    "char_count": int(r["char_count"] or len(raw_text)),
                    "truncated": truncated,
                }
            )

        turns = [
            {"turn_index": idx, "messages": turns_map[idx]}
            for idx in sorted(turns_map.keys())
        ]

        return {
            "ok": True,
            "session": {
                "session_pk": sess_pk,
                "session_id": str(sess["session_id"]),
                "tool": str(sess["tool"]),
                "workspace": str(sess["workspace"] or ""),
                "project": str(sess["project"] or "其他"),
                "cwd": str(sess["cwd"] or ""),
                "source_file": str(sess["source_file"] or ""),
                "started_at": _utc_ts_to_local_display(str(sess["started_at"] or "")),
                "updated_at": _utc_ts_to_local_display(str(sess["updated_at"] or "")),
                "turn_count": int(sess["turn_count"] or 0),
                "model": str(sess["model"] or ""),
                "git_branch": str(sess["git_branch"] or ""),
            },
            "selected_turn": effective_turn,
            "full": bool(full),
            "has_truncated": any_truncated,
            "turns": turns,
        }
    finally:
        db.close()


def get_stats(paths: AppPaths) -> dict[str, Any]:
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "db_path": str(paths.chat_db_path),
            "db_size_bytes": 0,
            "session_count": 0,
            "message_count": 0,
            "file_count": 0,
            "failure_count": 0,
            "by_tool": {t: 0 for t in CHAT_TOOLS},
            "by_project": [],
            "last_indexed_at": "",
            "last_duration_ms": 0,
            "privacy_notice": PRIVACY_NOTICE,
        }
    try:
        sess_count = int(db.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
        msg_count = int(db.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        file_count = int(db.conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
        fail_count = int(db.conn.execute("SELECT COUNT(*) FROM failures").fetchone()[0])

        by_tool = {t: 0 for t in CHAT_TOOLS}
        for r in db.conn.execute("SELECT tool, COUNT(*) AS cnt FROM sessions GROUP BY tool").fetchall():
            by_tool[str(r["tool"])] = int(r["cnt"])

        by_project = [
            {"project": str(r["project"] or "其他"), "sessions": int(r["cnt"])}
            for r in db.conn.execute(
                "SELECT project, COUNT(*) AS cnt FROM sessions GROUP BY project ORDER BY cnt DESC, project ASC"
            ).fetchall()
        ]

        last_at = db.get_meta("last_indexed_at", "") or ""
        last_dur_raw = db.get_meta("last_duration_ms", "0") or "0"
        try:
            last_dur = int(last_dur_raw)
        except ValueError:
            last_dur = 0

        try:
            db_size = int(paths.chat_db_path.stat().st_size)
        except OSError:
            db_size = 0

        return {
            "ok": True,
            "indexed": True,
            "db_path": str(paths.chat_db_path),
            "db_size_bytes": db_size,
            "session_count": sess_count,
            "message_count": msg_count,
            "file_count": file_count,
            "failure_count": fail_count,
            "by_tool": by_tool,
            "by_project": by_project,
            "last_indexed_at": last_at,
            "last_duration_ms": last_dur,
            "privacy_notice": PRIVACY_NOTICE,
        }
    finally:
        db.close()


def list_failures(paths: AppPaths, *, limit: int = 50) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 50), 500))
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return {
            "ok": True,
            "indexed": False,
            "count": 0,
            "failures": [],
        }
    try:
        rows = db.conn.execute(
            "SELECT path, reason, size, seen_at FROM failures ORDER BY seen_at DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
        failures = [
            {
                "path": str(r["path"]),
                "reason": str(r["reason"]),
                "size": int(r["size"] or 0),
                "seen_at": str(r["seen_at"] or ""),
            }
            for r in rows
        ]
        return {
            "ok": True,
            "indexed": True,
            "count": len(failures),
            "failures": failures,
        }
    finally:
        db.close()


def list_projects(paths: AppPaths) -> list[str]:
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return []
    try:
        rows = db.conn.execute(
            "SELECT DISTINCT project FROM sessions WHERE project != '' ORDER BY project ASC"
        ).fetchall()
        return [str(r["project"]) for r in rows]
    finally:
        db.close()
