#!/usr/bin/env python3
"""在线一致性备份 Scanner 使用的 SQLite 行情库，并执行基础完整性检查。

默认不删除任何旧备份。示例：

    python3 scripts/backup_market_db.py \
        --db /home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/market_archive.sqlite \
        --out-dir /home/user/.doubao/agent_mode/workspace/data/market/data-archive/backups

注意：备份期间允许读取和并发写入；SQLite backup API 会获得一致快照。
恢复演练请先复制到独立路径，再对副本执行 quick_check/行数核对，不要直接覆盖在用库。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _counts(conn: sqlite3.Connection) -> dict[str, object]:
    result: dict[str, object] = {}
    for label, sql in {
        "daily_rows": "SELECT COUNT(*) FROM kline_agg WHERE period='10'",
        "daily_codes": "SELECT COUNT(DISTINCT wind_code) FROM kline_agg WHERE period='10'",
        "daily_latest_date": "SELECT MAX(trade_date) FROM kline_agg WHERE period='10'",
        "minute3_rows": "SELECT COUNT(*) FROM kline_agg WHERE period='3'",
        "ingest_batches": "SELECT COUNT(*) FROM ingest_batch",
        "ingest_errors": "SELECT COUNT(*) FROM ingest_error",
    }.items():
        try:
            result[label] = conn.execute(sql).fetchone()[0]
        except sqlite3.Error as exc:
            result[label] = f"unavailable: {exc}"
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--label", default="manual")
    args = parser.parse_args()

    source: Path = args.db
    if not source.exists():
        raise FileNotFoundError(f"数据库不存在：{source}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target_dir = args.out_dir / f"{stamp}-{args.label}"
    target_dir.mkdir(parents=True, exist_ok=False)
    target = target_dir / source.name
    if target.exists():
        raise FileExistsError(f"备份目标已存在：{target}")

    source_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30)
    target_conn = sqlite3.connect(target)
    try:
        source_conn.backup(target_conn)
        target_conn.close()
        target_conn = sqlite3.connect(target)
        quick_check = target_conn.execute("PRAGMA quick_check").fetchone()[0]
        counts = _counts(target_conn)
    finally:
        target_conn.close()
        source_conn.close()

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_db": str(source.resolve()),
        "backup_db": str(target.resolve()),
        "size_bytes": target.stat().st_size,
        "quick_check": quick_check,
        "counts": counts,
        "restore_note": (
            "复制到独立恢复路径后先执行 PRAGMA quick_check 和行数核对；"
            "确认无误前不要覆盖在用数据库。"
        ),
    }
    manifest_path = target_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if quick_check != "ok":
        raise SystemExit(f"backup verification failed: {quick_check}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
