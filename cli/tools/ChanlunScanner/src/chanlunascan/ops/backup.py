"""SQLite 在线一致性备份与本地 manifest（离线、显式人工执行）。

- 使用 SQLite 原生 online backup API（``Connection.backup``），备份过程
  不锁死源库、不执行 VACUUM/迁移/删除；源库以只读 URI 打开。
- 每个备份产物附带不可变 sidecar manifest
  ``<backup_file>.manifest.json``，目标目录另维护聚合 ``manifest.json``
  （仅在至少一个备份成功后写入；失败不会覆盖既有成功 manifest）。
- ``--keep N`` 只记录保留策略；**只有同时显式传 ``--prune`` 时**才删除
  同前缀旧备份，默认永不删除。
- 不调用旧的 ``data_archive/scripts/export_archive.py``（它会回写源
  archive_manifest），也不向源库写任何内容。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Optional

#: 备份文件名时间戳格式。
TIMESTAMP_FMT = "%Y%m%dT%H%M%S"
_MANIFEST_SUFFIX = ".manifest.json"
_INDEX_NAME = "manifest.json"
#: 仅清理本模块命名规则产生的同前缀备份，避免误删其他文件。
_BACKUP_NAME_RE = re.compile(
    r"^(?P<stem>.+)_(?P<ts>\d{8}T\d{6})(?:_(?P<label>[A-Za-z0-9_\-]+))?\.sqlite$"
)


class BackupError(RuntimeError):
    """备份失败（源不可读、目标不可写、校验失败等）。"""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _connect_source_readonly(source: Path) -> sqlite3.Connection:
    try:
        conn = sqlite3.connect(
            f"file:{source}?mode=ro", uri=True, timeout=30
        )
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn
    except sqlite3.Error as exc:
        raise BackupError(f"无法以只读方式打开源库 {source}: {exc}") from exc


def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [str(r[0]) for r in rows]


def _row_counts(conn: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in tables:
        # 表名来自 sqlite_master，仅允许安全标识符字符。
        if not re.fullmatch(r"[A-Za-z0-9_]+", table):
            continue
        try:
            counts[table] = int(
                conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
        except sqlite3.Error:
            counts[table] = -1
    return counts


def _unique_dest(target_dir: Path, stem: str, stamp: str,
                 label: Optional[str]) -> Path:
    suffix = f"_{label}" if label else ""
    base = f"{stem}_{stamp}{suffix}.sqlite"
    dest = target_dir / base
    if not dest.exists():
        return dest
    counter = 1
    while True:
        dest = target_dir / f"{stem}_{stamp}{suffix}_{counter}.sqlite"
        if not dest.exists():
            return dest
        counter += 1


def backup_sqlite(
    source: str | Path,
    target_dir: str | Path,
    *,
    label: Optional[str] = None,
    include_row_counts: bool = True,
    now: Optional[dt.datetime] = None,
) -> dict[str, Any]:
    """把单个 SQLite 库在线备份到 ``target_dir`` 并写 sidecar manifest。

    成功返回 manifest dict；失败抛 :class:`BackupError`，且**不写**成功
    manifest（目标文件可能残留半成品，由调用方决定是否清理；本函数不
    删除任何文件）。
    """
    source_path = Path(source).expanduser()
    target_path_dir = Path(target_dir).expanduser()
    if not source_path.exists() or not source_path.is_file():
        raise BackupError(f"源数据库不存在或不是文件: {source_path}")

    target_path_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or dt.datetime.now()).strftime(TIMESTAMP_FMT)
    dest = _unique_dest(target_path_dir, source_path.stem, stamp, label)

    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    source_conn = _connect_source_readonly(source_path)
    dest_conn: Optional[sqlite3.Connection] = None
    tables: list[str] = []
    try:
        tables = _table_names(source_conn)
        # 目标是新文件，普通读写连接即可；backup 只从源读取。
        dest_conn = sqlite3.connect(dest, timeout=60)
        source_conn.backup(dest_conn)
        dest_conn.close()
        dest_conn = None

        # 备份可打开且表结构存在；不做全量 integrity_check（大库成本高）。
        verify = sqlite3.connect(dest, timeout=30)
        try:
            backed_tables = _table_names(verify)
            missing = set(tables) - set(backed_tables)
            if missing:
                raise BackupError(
                    f"备份校验失败：缺少表 {sorted(missing)}"
                )
            counts = (
                _row_counts(verify, tables) if include_row_counts else {}
            )
        finally:
            verify.close()
    except BackupError:
        raise
    except sqlite3.Error as exc:
        raise BackupError(f"在线备份失败: {exc}") from exc
    finally:
        source_conn.close()
        if dest_conn is not None:
            dest_conn.close()

    finished_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    stat = dest.stat()
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "status": "success",
        "label": label,
        "started_at": started_at,
        "finished_at": finished_at,
        "source_path": str(source_path.resolve()),
        "source_size_bytes": source_path.stat().st_size,
        "target_path": str(dest.resolve()),
        "target_size_bytes": stat.st_size,
        "sha256": _sha256_file(dest),
        "tables": tables,
        "row_counts": counts,
        "row_counts_included": bool(include_row_counts),
    }

    sidecar = dest.with_name(dest.name + _MANIFEST_SUFFIX)
    sidecar.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def _same_prefix_files(target_dir: Path, stem: str) -> list[Path]:
    files: list[Path] = []
    for path in target_dir.glob(f"{stem}_*.sqlite"):
        match = _BACKUP_NAME_RE.match(path.name)
        if match and match.group("stem") == stem:
            files.append(path)
    # 时间戳在文件名中，按名排序即可；同名冲突序号也在尾部，mtime 兜底。
    files.sort(key=lambda p: (p.name, p.stat().st_mtime), reverse=True)
    return files


def prune_backups(target_dir: str | Path, stem: str, keep: int) -> list[str]:
    """仅在显式调用时删除同前缀旧备份，保留最新 ``keep`` 个。"""
    if keep < 0:
        raise BackupError("keep 必须是非负整数")
    if keep == 0:
        raise BackupError("keep=0 会删除全部备份；如确需请显式确认后手动执行")
    target = Path(target_dir).expanduser()
    files = _same_prefix_files(target, stem)
    removed: list[str] = []
    for old in files[keep:]:
        old.unlink(missing_ok=True)
        sidecar = old.with_name(old.name + _MANIFEST_SUFFIX)
        if sidecar.exists():
            sidecar.unlink(missing_ok=True)
        removed.append(str(old))
    return removed


def write_index_manifest(
    target_dir: str | Path, manifests: list[dict[str, Any]]
) -> Path:
    """写目录级聚合 manifest；仅在全部备份成功后由 CLI 调用。"""
    target = Path(target_dir).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    index = {
        "schema_version": 1,
        "generated_at": dt.datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "status": "success",
        "backup_count": len(manifests),
        "backups": manifests,
    }
    path = target / _INDEX_NAME
    path.write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path


def backup_many(
    sources: list[tuple[str, Optional[str]]],
    target_dir: str | Path,
    *,
    keep: Optional[int] = None,
    prune: bool = False,
    include_row_counts: bool = True,
) -> dict[str, Any]:
    """顺序备份多个源库（``(source, label)``），返回聚合结果。

    任一源失败即抛 :class:`BackupError`；已成功的备份与 sidecar 保留，
    但不写目录级成功 ``manifest.json``（避免误报整体成功）。
    ``prune=True`` 时仅在所有备份成功后按各自前缀清理旧备份。
    """
    if not sources:
        raise BackupError("至少需要一个备份源")

    target = Path(target_dir).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    manifests: list[dict[str, Any]] = []
    pruned: dict[str, list[str]] = {}

    for source, label in sources:
        manifest = backup_sqlite(
            source,
            target,
            label=label,
            include_row_counts=include_row_counts,
        )
        manifests.append(manifest)
        if prune and keep is not None:
            removed = prune_backups(target, Path(source).stem, keep)
            if removed:
                pruned[Path(source).stem] = removed

    index_path = write_index_manifest(target, manifests)
    return {
        "status": "success",
        "target_dir": str(target.resolve()),
        "manifest_path": str(index_path.resolve()),
        "backups": manifests,
        "pruned": pruned,
    }
