"""扫描报告历史归档与检索（仅标准库文件操作，不联网）。

:func:`archive_report` 把单次 ``run_scan`` 产物（报告 JSON / Markdown / HTML）落盘到
``history/<日期>/``；:func:`list_reports` 汇总各归档目录的候选计数与文件存在性；
:func:`load_report` 取回指定日期的报告 JSON。
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any, Optional

BUY_KINDS = ("buy1", "buy2")
SELL_KINDS = ("sell1", "sell2")


def _archive_date(output: dict[str, Any]) -> str:
    report = output.get("report") or {}
    window = report.get("window") or {}
    date_value = window.get("end_date") or report.get("report_date")
    if date_value:
        return str(date_value)[:10]
    return dt.date.today().isoformat()


def archive_report(output: dict[str, Any], out_dir: str | Path) -> Path:
    """归档单次扫描产物到 ``history/<日期>/``，返回归档目录 Path。"""
    base = Path(out_dir).expanduser()
    history_dir = base / "history"
    date_value = _archive_date(output)
    archive_dir = history_dir / date_value
    archive_dir.mkdir(parents=True, exist_ok=True)

    report = output.get("report") or {}
    json_path = archive_dir / "report.json"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    markdown = output.get("markdown")
    if markdown:
        (archive_dir / "report.md").write_text(str(markdown), encoding="utf-8")

    html_text = output.get("html")
    if html_text:
        (archive_dir / "report.html").write_text(str(html_text), encoding="utf-8")

    return archive_dir


def _count_report(report: dict[str, Any]) -> dict[str, int]:
    buy_candidates = report.get("buy_candidates") or {}
    sell_candidates = report.get("sell_candidates") or {}
    buy = sum(len(buy_candidates.get(kind) or []) for kind in BUY_KINDS)
    sell = sum(len(sell_candidates.get(kind) or []) for kind in SELL_KINDS)
    watchlist = len(report.get("watchlist") or [])
    errors = len(report.get("errors") or [])
    return {"buy": buy, "sell": sell, "watchlist": watchlist, "errors": errors}


def _read_report_json(archive_dir: Path) -> Optional[dict[str, Any]]:
    json_path = archive_dir / "report.json"
    if not json_path.exists():
        return None
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def list_reports(out_dir: str | Path) -> list[dict[str, Any]]:
    """扫描 ``history/`` 子目录，返回按日期降序的归档摘要列表。"""
    base = Path(out_dir).expanduser()
    history_dir = base / "history"
    if not history_dir.exists():
        return []

    summaries: list[dict[str, Any]] = []
    for child in sorted(history_dir.iterdir()):
        if not child.is_dir():
            continue
        report = _read_report_json(child)
        has_json = (child / "report.json").exists()
        has_md = (child / "report.md").exists()
        has_html = (child / "report.html").exists()
        counts = _count_report(report) if report else {
            "buy": 0,
            "sell": 0,
            "watchlist": 0,
            "errors": 0,
        }
        summaries.append(
            {
                "date": child.name,
                "has_json": has_json,
                "has_md": has_md,
                "has_html": has_html,
                "counts": counts,
            }
        )

    summaries.sort(key=lambda item: item["date"], reverse=True)
    return summaries


def load_report(out_dir: str | Path, date: str) -> Optional[dict[str, Any]]:
    """读取指定日期归档的报告 JSON；不存在或损坏返回 ``None``。"""
    archive_dir = Path(out_dir).expanduser() / "history" / str(date)
    return _read_report_json(archive_dir)
