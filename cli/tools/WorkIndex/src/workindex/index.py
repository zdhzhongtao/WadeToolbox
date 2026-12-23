"""SQLite FTS5 index schema, incremental sync, batch commits, and stats/failures queries."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from .config import Config, get_db_path, get_log_path
from .extract import ExtractionError, extract_for_index
from .ocr import (
    OCR_IMAGE_EXTS,
    UPGRADE_GUIDE,
    SnapViewError,
    discover_snapview_exe,
    ocr_batch,
    probe_engine,
)
from .scanner import CandidateFile, scan_directory
from .tokenizer import tokenize_to_text

SCHEMA_VERSION = "1"
MAX_LOG_BYTES = 2 * 1024 * 1024

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    project TEXT NOT NULL,
    source TEXT,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    indexed_at TEXT NOT NULL,
    line_count INTEGER NOT NULL,
    title TEXT
);

CREATE INDEX IF NOT EXISTS idx_docs_project ON docs(project);
CREATE INDEX IF NOT EXISTS idx_docs_source ON docs(source);
CREATE INDEX IF NOT EXISTS idx_docs_ext ON docs(ext);
CREATE INDEX IF NOT EXISTS idx_docs_mtime_ns ON docs(mtime_ns);

CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    doc_id UNINDEXED,
    tokens,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS failures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    reason TEXT NOT NULL,
    size INTEGER NOT NULL,
    seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ocr_cache (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    lang TEXT NOT NULL DEFAULT '',
    req_lang TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    char_count INTEGER NOT NULL DEFAULT 0,
    line_count INTEGER NOT NULL DEFAULT 0,
    ocr_at TEXT NOT NULL,
    engine_key TEXT NOT NULL,
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ocr_lines (
    path TEXT NOT NULL REFERENCES ocr_cache(path) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    text TEXT NOT NULL,
    x INTEGER NOT NULL DEFAULT 0,
    y INTEGER NOT NULL DEFAULT 0,
    w INTEGER NOT NULL DEFAULT 0,
    h INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (path, line_no)
);
"""


@dataclass(slots=True)
class IndexSummary:
    root: str
    db_path: str
    full: bool
    scanned_files: int
    candidates: int
    added: int
    updated: int
    deleted: int
    unchanged: int
    meta_updated: int
    skipped_dirs: int
    skipped_ignored: int
    skipped_ext: int
    skipped_symlinks: int
    failures: int
    duration_ms: float
    db_size_bytes: int
    finished_at: str
    ocr_candidates: int = 0
    ocr_cache_hits: int = 0
    ocr_called: int = 0
    ocr_ok: int = 0
    ocr_no_text: int = 0
    ocr_failed: int = 0
    ocr_engine_version: str = ""
    ocr_warning: str = ""


@dataclass(slots=True)
class FailureRow:
    path: str
    reason: str
    size: int
    seen_at: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def open_db(db_path: Path | None = None, *, ensure_schema: bool = True) -> sqlite3.Connection:
    target = db_path or get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        if ensure_schema:
            conn.executescript(_SCHEMA_SQL)
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO NOTHING",
                (SCHEMA_VERSION,),
            )
            conn.commit()
        _check_schema_version(conn, target)
    except BaseException:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


def _check_schema_version(conn: sqlite3.Connection, target: Path) -> None:
    """Refuse to operate on an index built by an incompatible schema version."""
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.Error:
        row = None
    if row is None:
        # 旧库/外部库没有元数据：由调用方的 SQL 错误或重建流程处理。
        return
    found = str(row[0] if isinstance(row, (tuple, list)) else row["value"])
    if found != SCHEMA_VERSION:
        raise sqlite3.DataError(
            f"索引库 schema 版本不兼容（库内 v{found}，当前程序 v{SCHEMA_VERSION}），"
            f"请运行 `wi index --full` 重建索引（{target}）。"
        )


def db_total_size_bytes(db_path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def _append_run_log(summary: IndexSummary, log_path: Path) -> None:
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
            backup = log_path.with_suffix(".log.1")
            if backup.exists():
                backup.unlink()
            log_path.replace(backup)
        line = (
            f"[{summary.finished_at}] mode={'full' if summary.full else 'inc'} "
            f"root={summary.root} scanned={summary.scanned_files} "
            f"cand={summary.candidates} added={summary.added} updated={summary.updated} "
            f"deleted={summary.deleted} unchanged={summary.unchanged} "
            f"meta_upd={summary.meta_updated} ignored={summary.skipped_ignored} "
            f"symlinks={summary.skipped_symlinks} "
            f"ocr_cand={summary.ocr_candidates} ocr_hit={summary.ocr_cache_hits} "
            f"ocr_called={summary.ocr_called} ocr_ok={summary.ocr_ok} "
            f"ocr_no_text={summary.ocr_no_text} ocr_failed={summary.ocr_failed} "
            f"failures={summary.failures} duration_ms={summary.duration_ms:.1f} "
            f"db_bytes={summary.db_size_bytes}\n"
        )
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        # Logging failure must never break indexing.
        pass


def _remove_db_files(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


def _commit_full_db(temp_db: Path, target_db: Path) -> None:
    """用重建完成的临时库原子替换正式库。

    不预先删除正式库的 -wal/-shm：其它 wi 进程可能仍有已提交但尚未 checkpoint
    的 WAL 内容，提前删除会导致数据丢失。先尽力对旧库做 checkpoint，再替换，
    只有替换成功后才清理旧侧车文件；替换失败时原索引保持原样。
    """
    if target_db.exists():
        try:
            old = sqlite3.connect(str(target_db), timeout=10.0)
            try:
                old.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                old.close()
        except sqlite3.Error:
            pass
    for suffix in ("-wal", "-shm"):
        p = Path(f"{temp_db}{suffix}")
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
    try:
        os.replace(temp_db, target_db)
    except OSError as exc:
        raise OSError(
            f"无法替换索引库（可能有其它 wi 进程正在使用 {target_db}）：{exc}"
        ) from exc
    for suffix in ("-wal", "-shm"):
        p = Path(f"{target_db}{suffix}")
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass


class _IndexLock:
    """同一索引库的单写锁（文件锁），防止计划任务与手工 index 并发改写。"""

    def __init__(self, lock_path: Path) -> None:
        self._path = lock_path
        self._fd: int | None = None

    def __enter__(self) -> "_IndexLock":
        self._path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            try:
                fd = os.open(str(self._path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("ascii"))
                self._fd = fd
                return self
            except FileExistsError:
                if attempt == 0 and not _lock_holder_alive(self._path):
                    # 上次进程异常退出留下的陈旧锁
                    try:
                        self._path.unlink()
                    except OSError:
                        pass
                    continue
                holder = ""
                try:
                    holder = self._path.read_text(encoding="ascii", errors="ignore").strip()
                except OSError:
                    pass
                raise OSError(
                    f"另一个 wi index 进程正在运行（锁文件 {self._path}"
                    + (f"，PID {holder}" if holder else "")
                    + "）。请等待其完成后再执行。"
                )
        raise OSError(f"无法获取索引写锁：{self._path}")

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        try:
            if self._path.exists():
                self._path.unlink()
        except OSError:
            pass


def _lock_holder_alive(lock_path: Path) -> bool:
    try:
        pid = int(lock_path.read_text(encoding="ascii", errors="ignore").strip() or "0")
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        # Windows 上 os.kill(pid, 0) 对已退出进程可能抛 OSError
        return False


def _under_any_prefix(rel_path: str, prefixes: list[str]) -> bool:
    lower = rel_path.lower()
    for raw in prefixes:
        prefix = raw.replace("\\", "/").strip("/").lower()
        if not prefix or prefix == ".":
            return True
        if lower == prefix or lower.startswith(prefix + "/"):
            return True
    return False


def _preload_ocr_cache(db_path: Path) -> tuple[dict[str, dict[str, object]], dict[str, list[tuple[int, str, int, int, int, int]]]]:
    """Preload existing ocr_cache + ocr_lines from target DB before a --full rebuild."""
    cache_map: dict[str, dict[str, object]] = {}
    lines_map: dict[str, list[tuple[int, str, int, int, int, int]]] = {}
    if not db_path.is_file():
        return cache_map, lines_map
    try:
        old = sqlite3.connect(str(db_path), timeout=10.0)
        old.row_factory = sqlite3.Row
        try:
            has_cache = old.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_cache'"
            ).fetchone()
            if not has_cache:
                return cache_map, lines_map
            for r in old.execute("SELECT * FROM ocr_cache").fetchall():
                cache_map[str(r["path"])] = dict(r)
            has_lines = old.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_lines'"
            ).fetchone()
            if has_lines:
                for lr in old.execute(
                    "SELECT path, line_no, text, x, y, w, h FROM ocr_lines ORDER BY path ASC, line_no ASC"
                ).fetchall():
                    lines_map.setdefault(str(lr["path"]), []).append(
                        (int(lr["line_no"]), str(lr["text"]), int(lr["x"]), int(lr["y"]), int(lr["w"]), int(lr["h"]))
                    )
        finally:
            old.close()
    except sqlite3.Error:
        return {}, {}
    return cache_map, lines_map


def _upsert_ocr_doc(
    conn: sqlite3.Connection,
    cand: CandidateFile,
    prev: tuple[int, int, int, str, str | None] | None,
    *,
    lines: list[tuple[int, str, int, int, int, int]],
    now_iso: str,
) -> tuple[bool, bool]:
    """Insert or update an OCR-sourced image document in docs + docs_fts.
    Returns (added_flag, updated_flag).
    """
    full_text = "\n".join(ln[1] for ln in lines)
    content_hash = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
    first_non_empty = next((ln[1].strip() for ln in lines if ln[1].strip()), "")
    title = first_non_empty[:80] if first_non_empty else None
    tokens_str = tokenize_to_text(f"{cand.rel_path.rsplit('/', 1)[-1]}\n{full_text}")

    if prev is None:
        cur = conn.execute(
            """
            INSERT INTO docs(
                path, project, source, ext, size, mtime_ns,
                content_hash, indexed_at, line_count, title
            ) VALUES (?, ?, 'ocr', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cand.rel_path,
                cand.project,
                cand.ext,
                cand.size,
                cand.mtime_ns,
                content_hash,
                now_iso,
                len(lines),
                title,
            ),
        )
        doc_id = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO docs_fts(rowid, doc_id, tokens) VALUES (?, ?, ?)",
            (doc_id, doc_id, tokens_str),
        )
        return True, False

    doc_id = prev[0]
    conn.execute(
        """
        UPDATE docs SET
            project = ?, source = 'ocr', ext = ?, size = ?, mtime_ns = ?,
            content_hash = ?, indexed_at = ?, line_count = ?, title = ?
        WHERE id = ?
        """,
        (
            cand.project,
            cand.ext,
            cand.size,
            cand.mtime_ns,
            content_hash,
            now_iso,
            len(lines),
            title,
            doc_id,
        ),
    )
    conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
    conn.execute(
        "INSERT INTO docs_fts(rowid, doc_id, tokens) VALUES (?, ?, ?)",
        (doc_id, doc_id, tokens_str),
    )
    return False, True


def run_index(
    cfg: Config,
    *,
    full: bool = False,
    no_ocr: bool = False,
    retry_no_text: bool = False,
    ocr_strict: bool = False,
    cancel_event: threading.Event | None = None,
    db_path: Path | None = None,
    log_path: Path | None = None,
) -> IndexSummary:
    """Scan cfg.root read-only and build/update the SQLite FTS5 index (including optional image OCR).

    --full 先在临时库完整重建，扫描与建库全部成功后再原子替换正式库；
    根目录失效、扫描中断或建库异常都不会破坏既有索引。
    """
    target_db = db_path or get_db_path()
    target_log = log_path or get_log_path()
    started = time.perf_counter()
    now_iso = utc_now_iso()
    batch_size = max(1, cfg.batch_size)

    lock_path = target_db.with_name(target_db.name + ".lock")
    with _IndexLock(lock_path):
        return _run_index_locked(
            cfg,
            full=full,
            no_ocr=no_ocr,
            retry_no_text=retry_no_text,
            ocr_strict=ocr_strict,
            cancel_event=cancel_event,
            target_db=target_db,
            target_log=target_log,
            started=started,
            now_iso=now_iso,
            batch_size=batch_size,
        )


def _run_index_locked(
    cfg: Config,
    *,
    full: bool,
    no_ocr: bool,
    retry_no_text: bool,
    ocr_strict: bool,
    cancel_event: threading.Event | None,
    target_db: Path,
    target_log: Path,
    started: float,
    now_iso: str,
    batch_size: int,
) -> IndexSummary:
    preloaded_ocr_cache: dict[str, dict[str, object]] = {}
    preloaded_ocr_lines: dict[str, list[tuple[int, str, int, int, int, int]]] = {}
    if full and cfg.ocr_enabled and not no_ocr:
        preloaded_ocr_cache, preloaded_ocr_lines = _preload_ocr_cache(target_db)

    temp_db: Path | None = None
    work_db = target_db
    if full:
        target_db.parent.mkdir(parents=True, exist_ok=True)
        temp_db = target_db.with_name(f"{target_db.name}.new-{os.getpid()}")
        work_db = temp_db
        _remove_db_files(temp_db)

    conn: sqlite3.Connection | None = None
    try:
        conn = open_db(work_db, ensure_schema=True)
        if full:
            existing: dict[str, tuple[int, int, int, str, str | None]] = {}
        else:
            existing = {
                row["path"]: (row["id"], row["size"], row["mtime_ns"], row["content_hash"], row["source"])
                for row in conn.execute("SELECT id, path, size, mtime_ns, content_hash, source FROM docs")
            }

        # 先扫描（同时校验根目录可访问），扫描成功后才开始写索引数据
        scan_res = scan_directory(cfg)

        added = 0
        updated = 0
        deleted = 0
        unchanged = 0
        meta_updated = 0
        pending_ops = 0

        ocr_candidates_count = len(scan_res.image_candidates) if (cfg.ocr_enabled and not no_ocr) else 0
        ocr_cache_hits = 0
        ocr_called = 0
        ocr_ok = 0
        ocr_no_text = 0
        ocr_failed = 0
        ocr_engine_version = ""
        ocr_warning = ""
        preserve_existing_ocr = no_ocr

        seen_paths: set[str] = set()
        current_failures: dict[str, tuple[str, int]] = {}
        failed_dirs = list(scan_res.failed_dirs)

        for fail in scan_res.failures:
            current_failures[fail.rel_path] = (fail.reason, fail.size)

        def maybe_commit(force: bool = False) -> None:
            nonlocal pending_ops
            if force or pending_ops >= batch_size:
                conn.commit()
                pending_ops = 0

        for cand in scan_res.candidates:
            seen_paths.add(cand.rel_path)
            prev = existing.get(cand.rel_path)
            if prev is not None and prev[1] == cand.size and prev[2] == cand.mtime_ns:
                unchanged += 1
                continue

            try:
                doc = extract_for_index(cand.abs_path, cand.ext)
                # 读后重新 stat：文件在索引过程中被改写时记录最新元数据，避免立刻被判过期
                try:
                    st_after = os.stat(cand.abs_path)
                    size_after, mtime_after = st_after.st_size, st_after.st_mtime_ns
                except OSError:
                    size_after, mtime_after = cand.size, cand.mtime_ns
            except ExtractionError as exc:
                current_failures[cand.rel_path] = (str(exc), cand.size)
                # Remove any stale indexed copy if an existing file turned unreadable/binary.
                if prev is not None:
                    doc_id = prev[0]
                    conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
                    conn.execute("DELETE FROM docs WHERE id = ?", (doc_id,))
                    deleted += 1
                    pending_ops += 1
                    maybe_commit()
                continue
            except Exception as exc:  # 防御：任何单文件异常都不应中断整次索引
                current_failures[cand.rel_path] = (f"extract_error: {exc}", cand.size)
                if prev is not None:
                    doc_id = prev[0]
                    conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
                    conn.execute("DELETE FROM docs WHERE id = ?", (doc_id,))
                    deleted += 1
                    pending_ops += 1
                    maybe_commit()
                continue

            if prev is not None and prev[3] == doc.content_hash:
                conn.execute(
                    "UPDATE docs SET size = ?, mtime_ns = ?, indexed_at = ? WHERE id = ?",
                    (size_after, mtime_after, now_iso, prev[0]),
                )
                meta_updated += 1
                unchanged += 1
                pending_ops += 1
                maybe_commit()
                continue

            tokens_str = tokenize_to_text(doc.index_text)

            if prev is None:
                cur = conn.execute(
                    """
                    INSERT INTO docs(
                        path, project, source, ext, size, mtime_ns,
                        content_hash, indexed_at, line_count, title
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cand.rel_path,
                        cand.project,
                        doc.source,
                        cand.ext,
                        size_after,
                        mtime_after,
                        doc.content_hash,
                        now_iso,
                        doc.line_count,
                        doc.title,
                    ),
                )
                doc_id = int(cur.lastrowid)
                conn.execute(
                    "INSERT INTO docs_fts(rowid, doc_id, tokens) VALUES (?, ?, ?)",
                    (doc_id, doc_id, tokens_str),
                )
                added += 1
            else:
                doc_id = prev[0]
                conn.execute(
                    """
                    UPDATE docs SET
                        project = ?, source = ?, ext = ?, size = ?, mtime_ns = ?,
                        content_hash = ?, indexed_at = ?, line_count = ?, title = ?
                    WHERE id = ?
                    """,
                    (
                        cand.project,
                        doc.source,
                        cand.ext,
                        size_after,
                        mtime_after,
                        doc.content_hash,
                        now_iso,
                        doc.line_count,
                        doc.title,
                        doc_id,
                    ),
                )
                conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
                conn.execute(
                    "INSERT INTO docs_fts(rowid, doc_id, tokens) VALUES (?, ?, ?)",
                    (doc_id, doc_id, tokens_str),
                )
                updated += 1

            pending_ops += 1
            maybe_commit()

        # --- Image OCR phase (via SnapView.exe ocr >= 0.0.10) ---
        if cfg.ocr_enabled and not no_ocr and scan_res.image_candidates:
            exe_path, source_label = discover_snapview_exe(cfg.ocr_snapview_path)
            engine = None
            try:
                if exe_path is None:
                    raise SnapViewError(
                        "not_found",
                        f"未找到 SnapView.exe（已检查 SNAPVIEW_EXE、[ocr].snapview_path、安装目录、stage 与开发构建目录）。{UPGRADE_GUIDE}",
                    )
                if not exe_path.is_file():
                    raise SnapViewError(
                        "not_found",
                        f"指定的 SnapView 可执行文件不存在（来源 {source_label}）：{exe_path}。{UPGRADE_GUIDE}",
                    )
                engine = probe_engine(
                    exe_path,
                    probe_timeout=cfg.ocr_probe_timeout,
                    skip_version_check=cfg.ocr_skip_version_check,
                )
            except SnapViewError as exc:
                if ocr_strict:
                    raise
                ocr_warning = exc.message
                preserve_existing_ocr = True

            if engine is not None and exe_path is not None:
                ocr_engine_version = engine.version
                req_lang = cfg.ocr_lang.strip()

                # Record oversized image failures and drop any stale OCR records for them.
                for img_fail in scan_res.image_failures:
                    current_failures[img_fail.rel_path] = (img_fail.reason, img_fail.size)
                    prev_ov = existing.get(img_fail.rel_path)
                    if prev_ov is not None and prev_ov[4] == "ocr":
                        conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (prev_ov[0],))
                        conn.execute("DELETE FROM docs WHERE id = ?", (prev_ov[0],))
                        deleted += 1
                    conn.execute("DELETE FROM ocr_cache WHERE path = ?", (img_fail.rel_path,))

                # Load current OCR cache (from live DB or preloaded --full snapshot).
                if full:
                    cache_by_path = preloaded_ocr_cache
                    lines_by_path = preloaded_ocr_lines
                else:
                    cache_by_path = {
                        str(r["path"]): dict(r)
                        for r in conn.execute("SELECT * FROM ocr_cache").fetchall()
                    }
                    lines_by_path = {}
                    for lr in conn.execute(
                        "SELECT path, line_no, text, x, y, w, h FROM ocr_lines ORDER BY path ASC, line_no ASC"
                    ).fetchall():
                        lines_by_path.setdefault(str(lr["path"]), []).append(
                            (int(lr["line_no"]), str(lr["text"]), int(lr["x"]), int(lr["y"]), int(lr["w"]), int(lr["h"]))
                        )

                pending_ocr: list[CandidateFile] = []
                pending_by_abs_key: dict[str, CandidateFile] = {}
                for img_cand in scan_res.image_candidates:
                    seen_paths.add(img_cand.rel_path)
                    cached = cache_by_path.get(img_cand.rel_path)
                    is_hit = (
                        cached is not None
                        and int(cached["size"]) == img_cand.size
                        and int(cached["mtime_ns"]) == img_cand.mtime_ns
                        and str(cached["req_lang"]) == req_lang
                        and str(cached["engine_key"]) == engine.engine_key
                        and (
                            str(cached["status"]) == "ok"
                            or (str(cached["status"]) == "no_text" and not retry_no_text)
                        )
                    )
                    if is_hit:
                        assert cached is not None
                        ocr_cache_hits += 1
                        cached_status = str(cached["status"])
                        if cached_status == "ok":
                            ocr_ok += 1
                        else:
                            ocr_no_text += 1

                        prev_doc = existing.get(img_cand.rel_path)
                        if full or (cached_status == "ok" and prev_doc is None):
                            # Restore cache + docs/docs_fts on --full rebuild with zero OCR calls!
                            conn.execute(
                                "INSERT OR REPLACE INTO ocr_cache "
                                "(path, size, mtime_ns, width, height, lang, req_lang, status, "
                                "char_count, line_count, ocr_at, engine_key, error_code, error_message) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (
                                    img_cand.rel_path,
                                    img_cand.size,
                                    img_cand.mtime_ns,
                                    int(cached["width"]),
                                    int(cached["height"]),
                                    str(cached["lang"]),
                                    req_lang,
                                    cached_status,
                                    int(cached["char_count"]),
                                    int(cached["line_count"]),
                                    str(cached["ocr_at"]),
                                    engine.engine_key,
                                    str(cached["error_code"]),
                                    str(cached["error_message"]),
                                ),
                            )
                            conn.execute("DELETE FROM ocr_lines WHERE path = ?", (img_cand.rel_path,))
                            cached_lines = lines_by_path.get(img_cand.rel_path, [])
                            if cached_status == "ok" and cached_lines:
                                conn.executemany(
                                    "INSERT INTO ocr_lines (path, line_no, text, x, y, w, h) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    [(img_cand.rel_path, *ln) for ln in cached_lines],
                                )
                                was_add, was_upd = _upsert_ocr_doc(
                                    conn, img_cand, prev_doc, lines=cached_lines, now_iso=str(cached["ocr_at"])
                                )
                                if was_add:
                                    added += 1
                                elif was_upd:
                                    updated += 1
                            pending_ops += 1
                            maybe_commit()
                        else:
                            unchanged += 1
                        continue

                    pending_ocr.append(img_cand)
                    pending_by_abs_key[os.path.normcase(os.path.normpath(img_cand.abs_path))] = img_cand

                # Execute pending OCR in serial batches (single SnapView process per batch).
                ocr_bs = max(1, int(cfg.ocr_batch_size))
                for start in range(0, len(pending_ocr), ocr_bs):
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    chunk = pending_ocr[start : start + ocr_bs]
                    chunk_paths = [c.abs_path for c in chunk]
                    ocr_called += len(chunk_paths)
                    res = ocr_batch(
                        exe_path,
                        chunk_paths,
                        lang=req_lang,
                        max_edge=cfg.ocr_max_edge,
                        per_image_timeout=cfg.ocr_per_image_timeout,
                        cancel_event=cancel_event,
                    )
                    batch_iso = utc_now_iso()
                    for succ in res.successes:
                        c = pending_by_abs_key.get(os.path.normcase(os.path.normpath(succ.path)))
                        if c is None:
                            continue
                        clean_lines = [
                            (idx, ln.text, ln.x, ln.y, ln.w, ln.h)
                            for idx, ln in enumerate((l for l in succ.lines if l.text.strip()), start=1)
                        ]
                        status = "ok" if clean_lines else "no_text"
                        char_count = sum(len(ln[1]) for ln in clean_lines)
                        conn.execute(
                            "INSERT OR REPLACE INTO ocr_cache "
                            "(path, size, mtime_ns, width, height, lang, req_lang, status, "
                            "char_count, line_count, ocr_at, engine_key, error_code, error_message) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '')",
                            (
                                c.rel_path,
                                c.size,
                                c.mtime_ns,
                                succ.width,
                                succ.height,
                                succ.lang,
                                req_lang,
                                status,
                                char_count,
                                len(clean_lines),
                                batch_iso,
                                engine.engine_key,
                            ),
                        )
                        conn.execute("DELETE FROM ocr_lines WHERE path = ?", (c.rel_path,))
                        prev_doc = existing.get(c.rel_path)
                        if status == "ok":
                            conn.executemany(
                                "INSERT INTO ocr_lines (path, line_no, text, x, y, w, h) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                [(c.rel_path, *ln) for ln in clean_lines],
                            )
                            was_add, was_upd = _upsert_ocr_doc(
                                conn, c, prev_doc, lines=clean_lines, now_iso=batch_iso
                            )
                            if was_add:
                                added += 1
                            elif was_upd:
                                updated += 1
                            ocr_ok += 1
                        else:
                            if prev_doc is not None and prev_doc[4] == "ocr":
                                conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (prev_doc[0],))
                                conn.execute("DELETE FROM docs WHERE id = ?", (prev_doc[0],))
                                deleted += 1
                            ocr_no_text += 1

                    for fail in res.failures:
                        c = pending_by_abs_key.get(os.path.normcase(os.path.normpath(fail.path)))
                        if c is None:
                            continue
                        conn.execute(
                            "INSERT OR REPLACE INTO ocr_cache "
                            "(path, size, mtime_ns, width, height, lang, req_lang, status, "
                            "char_count, line_count, ocr_at, engine_key, error_code, error_message) "
                            "VALUES (?, ?, ?, 0, 0, '', ?, 'failed', 0, 0, ?, ?, ?, ?)",
                            (
                                c.rel_path,
                                c.size,
                                c.mtime_ns,
                                req_lang,
                                batch_iso,
                                engine.engine_key,
                                fail.error_code,
                                fail.message,
                            ),
                        )
                        conn.execute("DELETE FROM ocr_lines WHERE path = ?", (c.rel_path,))
                        prev_doc = existing.get(c.rel_path)
                        if prev_doc is not None and prev_doc[4] == "ocr":
                            conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (prev_doc[0],))
                            conn.execute("DELETE FROM docs WHERE id = ?", (prev_doc[0],))
                            deleted += 1
                        current_failures[c.rel_path] = (f"ocr_{fail.error_code}: {fail.message}", c.size)
                        ocr_failed += 1

                    conn.commit()
                    if res.cancelled:
                        break

                # Remove deleted images from ocr_cache (CASCADE cleans ocr_lines).
                if not full:
                    for cpath in list(cache_by_path.keys()):
                        if cpath in seen_paths:
                            continue
                        if failed_dirs and _under_any_prefix(cpath, failed_dirs):
                            continue
                        conn.execute("DELETE FROM ocr_cache WHERE path = ?", (cpath,))

                conn.executemany(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    [
                        ("ocr_engine_version", engine.version),
                        ("ocr_engine_key", engine.engine_key),
                    ],
                )
        elif cfg.ocr_enabled and not no_ocr and not scan_res.image_candidates and not full:
            # No image candidates left: clean up stale ocr_cache entries (respecting failed_dirs).
            for img_fail in scan_res.image_failures:
                current_failures[img_fail.rel_path] = (img_fail.reason, img_fail.size)
            for row in conn.execute("SELECT path FROM ocr_cache").fetchall():
                cpath = str(row["path"])
                if failed_dirs and _under_any_prefix(cpath, failed_dirs):
                    continue
                conn.execute("DELETE FROM ocr_cache WHERE path = ?", (cpath,))

        # Delete orphan docs that vanished or became excluded/ignored.
        # 目录访问失败的子树保留原文档：临时权限/占用错误不能把整棵子树清出索引。
        # 当 --no-ocr 或 SnapView 探测失败（非 strict）时，保留已有 OCR 图片文档不被误删。
        for rel_path, (doc_id, _, _, _, doc_source) in existing.items():
            if rel_path in seen_paths:
                continue
            if preserve_existing_ocr and doc_source == "ocr":
                continue
            if failed_dirs and _under_any_prefix(rel_path, failed_dirs):
                continue
            conn.execute("DELETE FROM docs_fts WHERE rowid = ?", (doc_id,))
            conn.execute("DELETE FROM docs WHERE id = ?", (doc_id,))
            deleted += 1
            pending_ops += 1
            maybe_commit()

        maybe_commit(force=True)

        # Synchronize failures table accurately (only current run failures remain).
        # DELETE 与全部 INSERT 放在同一事务中提交，中途崩溃不会留下缺失/半截 failures。
        conn.execute("DELETE FROM failures")
        if current_failures:
            fail_rows = [
                (path, reason, size, now_iso)
                for path, (reason, size) in sorted(current_failures.items())
            ]
            conn.executemany(
                "INSERT INTO failures(path, reason, size, seen_at) VALUES (?, ?, ?, ?)",
                fail_rows,
            )
        conn.commit()

        if full:
            conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('optimize')")
            conn.commit()
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        duration_ms = (time.perf_counter() - started) * 1000.0
        finished_at = utc_now_iso()
        db_size = db_total_size_bytes(work_db)
        summary = IndexSummary(
            root=str(Path(cfg.root).resolve()),
            db_path=str(target_db),
            full=full,
            scanned_files=scan_res.scanned_files,
            candidates=len(scan_res.candidates),
            added=added,
            updated=updated,
            deleted=deleted,
            unchanged=unchanged,
            meta_updated=meta_updated,
            skipped_dirs=scan_res.skipped_dirs,
            skipped_ignored=scan_res.skipped_ignored,
            skipped_ext=scan_res.skipped_ext,
            skipped_symlinks=scan_res.skipped_symlinks,
            failures=len(current_failures),
            duration_ms=duration_ms,
            db_size_bytes=db_size,
            finished_at=finished_at,
            ocr_candidates=ocr_candidates_count,
            ocr_cache_hits=ocr_cache_hits,
            ocr_called=ocr_called,
            ocr_ok=ocr_ok,
            ocr_no_text=ocr_no_text,
            ocr_failed=ocr_failed,
            ocr_engine_version=ocr_engine_version,
            ocr_warning=ocr_warning,
        )

        meta_items = {
            "schema_version": SCHEMA_VERSION,
            "root_dir": summary.root,
            "last_indexed_at": finished_at,
            "last_index_duration_ms": f"{duration_ms:.1f}",
            "last_index_stats": json.dumps(asdict(summary), ensure_ascii=False),
        }
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            list(meta_items.items()),
        )
        conn.commit()
        conn.close()
        conn = None

        if full and temp_db is not None:
            _commit_full_db(temp_db, target_db)
            temp_db = None

        _append_run_log(summary, target_log)
        return summary
    except BaseException:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if temp_db is not None:
            _remove_db_files(temp_db)
        raise


def get_stats(db_path: Path | None = None, *, top_n: int = 20) -> dict[str, object]:
    target_db = db_path or get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Index database not found: {target_db}. Run `wi index --full` first.")

    conn = open_db(target_db, ensure_schema=False)
    try:
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
        doc_count = int(conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
        failure_count = int(conn.execute("SELECT COUNT(*) FROM failures").fetchone()[0])
        total_source_bytes = int(conn.execute("SELECT COALESCE(SUM(size), 0) FROM docs").fetchone()[0])

        by_ext = [
            {"ext": row["ext"], "count": int(row["cnt"]), "bytes": int(row["total_bytes"])}
            for row in conn.execute(
                "SELECT ext, COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS total_bytes "
                "FROM docs GROUP BY ext ORDER BY cnt DESC, ext ASC LIMIT ?",
                (top_n,),
            )
        ]
        by_project = [
            {"project": row["project"], "count": int(row["cnt"]), "bytes": int(row["total_bytes"])}
            for row in conn.execute(
                "SELECT project, COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS total_bytes "
                "FROM docs GROUP BY project ORDER BY cnt DESC, project ASC LIMIT ?",
                (top_n,),
            )
        ]
        by_source = [
            {"source": row["source"], "count": int(row["cnt"])}
            for row in conn.execute(
                "SELECT source, COUNT(*) AS cnt FROM docs "
                "WHERE source IS NOT NULL AND source != '' "
                "GROUP BY source ORDER BY cnt DESC, source ASC"
            )
        ]

        ocr_summary: dict[str, object] = {
            "ok_count": 0,
            "no_text_count": 0,
            "failed_count": 0,
            "line_count": 0,
            "engine_version": meta.get("ocr_engine_version", ""),
            "engine_key": meta.get("ocr_engine_key", ""),
        }
        has_ocr_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_cache'"
        ).fetchone()
        if has_ocr_table:
            s_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM ocr_cache GROUP BY status").fetchall()
            s_map = {str(r["status"]): int(r["cnt"]) for r in s_rows}
            line_sum = conn.execute("SELECT COALESCE(SUM(line_count), 0) FROM ocr_cache").fetchone()[0]
            ocr_summary["ok_count"] = s_map.get("ok", 0)
            ocr_summary["no_text_count"] = s_map.get("no_text", 0)
            ocr_summary["failed_count"] = s_map.get("failed", 0)
            ocr_summary["line_count"] = int(line_sum or 0)

        return {
            "db_path": str(target_db),
            "db_size_bytes": db_total_size_bytes(target_db),
            "root_dir": meta.get("root_dir", ""),
            "schema_version": meta.get("schema_version", ""),
            "last_indexed_at": meta.get("last_indexed_at", ""),
            "last_index_duration_ms": float(meta["last_index_duration_ms"])
            if "last_index_duration_ms" in meta
            else None,
            "doc_count": doc_count,
            "total_source_bytes": total_source_bytes,
            "failure_count": failure_count,
            "by_ext": by_ext,
            "by_project": by_project,
            "by_source": by_source,
            "ocr": ocr_summary,
        }
    finally:
        conn.close()


def get_failures(
    db_path: Path | None = None,
    *,
    limit: int = 100,
) -> list[FailureRow]:
    target_db = db_path or get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Index database not found: {target_db}. Run `wi index --full` first.")

    conn = open_db(target_db, ensure_schema=False)
    try:
        rows = conn.execute(
            "SELECT path, reason, size, seen_at FROM failures "
            "ORDER BY path ASC LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [
            FailureRow(
                path=row["path"],
                reason=row["reason"],
                size=int(row["size"]),
                seen_at=row["seen_at"],
            )
            for row in rows
        ]
    finally:
        conn.close()
