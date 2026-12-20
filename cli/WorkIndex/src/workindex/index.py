"""SQLite FTS5 index schema, incremental sync, batch commits, and stats/failures queries."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import time

from .config import Config, get_db_path, get_log_path
from .extract import ExtractionError, extract_for_index
from .scanner import scan_directory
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


def run_index(
    cfg: Config,
    *,
    full: bool = False,
    db_path: Path | None = None,
    log_path: Path | None = None,
) -> IndexSummary:
    """Scan cfg.root read-only and build/update the SQLite FTS5 index.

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
    target_db: Path,
    target_log: Path,
    started: float,
    now_iso: str,
    batch_size: int,
) -> IndexSummary:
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
            existing: dict[str, tuple[int, int, int, str]] = {}
        else:
            existing = {
                row["path"]: (row["id"], row["size"], row["mtime_ns"], row["content_hash"])
                for row in conn.execute("SELECT id, path, size, mtime_ns, content_hash FROM docs")
            }

        # 先扫描（同时校验根目录可访问），扫描成功后才开始写索引数据
        scan_res = scan_directory(cfg)

        added = 0
        updated = 0
        deleted = 0
        unchanged = 0
        meta_updated = 0
        pending_ops = 0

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

        # Delete orphan docs that vanished or became excluded/ignored.
        # 目录访问失败的子树保留原文档：临时权限/占用错误不能把整棵子树清出索引。
        for rel_path, (doc_id, _, _, _) in existing.items():
            if rel_path in seen_paths:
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
