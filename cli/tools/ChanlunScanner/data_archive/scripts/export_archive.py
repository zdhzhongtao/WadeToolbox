#!/usr/bin/env python3
"""导出可复制存档: SQLite 备份 + 分表 CSV + SHA256 校验清单 + tar.gz 打包。

产出目录: archive/<时间戳>/
- market_archive.sqlite          数据库备份（可直接复制到另一台机器离线复测）
- csv/<table>.csv                 各表 CSV，便于表格工具/其他程序读取
- manifest.json                   文件清单、记录数、SHA256、生成时间
- market_archive_<时间戳>.tar.gz  整包压缩（可选 --no-tar 关闭）

用法:
    python3 export_archive.py [--no-tar]
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import sqlite3
import tarfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
ARCHIVE_ROOT = BASE_DIR / "archive"

KNOWN_TABLES = [
    "stock_master", "kline_agg", "minute_kline", "kline_min", "adjustment_meta",
    "snapshot_indicator", "corporate_event", "ingest_batch", "ingest_error",
    "data_source_snapshot", "archive_manifest", "schema_migrations",
]


def resolve_tables(conn: sqlite3.Connection) -> list[str]:
    """导出已知表，并自动纳入后续新增的普通业务表（排除 SQLite 内部表）。"""
    existing = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")
    }
    ordered = [t for t in KNOWN_TABLES if t in existing]
    for name in sorted(existing):
        if name not in ordered:
            ordered.append(name)
    return ordered


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--no-tar", action="store_true")
    args = ap.parse_args()

    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = ARCHIVE_ROOT / ts
    csv_dir = out_dir / "csv"
    csv_dir.mkdir(parents=True, exist_ok=True)

    src = sqlite3.connect(args.db, timeout=10)
    src.execute("PRAGMA busy_timeout = 10000")
    backup_db = out_dir / "market_archive.sqlite"
    dst = sqlite3.connect(backup_db)
    src.backup(dst)
    dst.close()

    record_counts: dict[str, int] = {}
    files: list[dict[str, str]] = []
    tables = resolve_tables(src)

    for table in tables:
        rows = src.execute(f"SELECT * FROM {table}").fetchall()
        cols = [d[0] for d in src.execute(f"SELECT * FROM {table} LIMIT 1").description]
        csv_path = csv_dir / f"{table}.csv"
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(cols)
            writer.writerows(rows)
        record_counts[table] = len(rows)
        files.append({
            "file": f"csv/{table}.csv",
            "bytes": csv_path.stat().st_size,
            "sha256": sha256_file(csv_path),
        })

    db_sha = sha256_file(backup_db)
    files.append({
        "file": "market_archive.sqlite",
        "bytes": backup_db.stat().st_size,
        "sha256": db_sha,
    })

    manifest = {
        "archive_id": f"archive-{ts}",
        "created_at": now(),
        "db_file": "market_archive.sqlite",
        "record_counts": record_counts,
        "files": files,
        "note": "本地 SQLite 行情存档；仅作技术研究、回测与模拟盘数据基础，不含交易下单。",
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    files.append({
        "file": "manifest.json",
        "bytes": manifest_path.stat().st_size,
        "sha256": sha256_file(manifest_path),
    })

    # 回写清单到源库
    src.execute(
        """INSERT INTO archive_manifest
           (archive_id, created_at, db_file, file_list_json, record_counts_json,
            sha256_db, note) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (manifest["archive_id"], manifest["created_at"], manifest["db_file"],
         json.dumps(files, ensure_ascii=False), json.dumps(record_counts, ensure_ascii=False),
         db_sha, manifest["note"]),
    )
    src.commit()

    tar_path = ARCHIVE_ROOT / f"market_archive_{ts}.tar.gz"
    if not args.no_tar:
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(out_dir, arcname=ts)
        print(f"打包: {tar_path}")

    print(f"存档目录: {out_dir}")
    print(f"数据库: {backup_db} ({backup_db.stat().st_size/1024/1024:.1f} MB)")
    print("记录数:")
    for t, n in record_counts.items():
        print(f"  {t}: {n}")
    src.close()


if __name__ == "__main__":
    main()
