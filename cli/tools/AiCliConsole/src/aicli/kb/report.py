"""Knowledge base weekly report, inbox stats, and read-only WebUI view aggregator."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..memory.markdown_store import parse_frontmatter
from ..paths import AppPaths
from .archive import _enrich, load_sessions
from .ledger import load_ledger, saved_entries, source_label
from .render import yaml_quote
from .vault import (
    atomic_write_text,
    ensure_skeleton,
    inbox_dir,
    ledger_path,
    weekly_dir,
)

WEEKLY_REPORT_DIR_REL = "02-知识库/_周报"
_TAGGED_STATUSES = ("tagged", "organized", "active")


def _safe_date(raw: str) -> date | None:
    text = str(raw or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _week_bounds(today: date) -> tuple[str, date, date]:
    iso = today.isocalendar()
    week = f"{iso.year}-W{iso.week:02d}"
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=6)
    return week, start, end


def inbox_stats(vault: Path, *, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    week, start, end = _week_bounds(today)
    base = inbox_dir(vault)
    files = sorted(base.glob("*.md")) if base.exists() else []
    total = 0
    untriaged = 0
    tagged = 0
    this_week = 0
    for path in files:
        if not path.is_file() or path.name.startswith("."):
            continue
        total += 1
        status = ""
        created_raw = ""
        try:
            text = path.read_text(encoding="utf-8-sig")
            fm, _body = parse_frontmatter(text)
            status = str(fm.get("status") or "").strip().lower()
            created_raw = str(fm.get("created") or "").strip()
        except (OSError, UnicodeDecodeError):
            pass
        if status in _TAGGED_STATUSES:
            tagged += 1
        else:
            untriaged += 1
        created = _safe_date(created_raw)
        if created is None:
            try:
                created = datetime.fromtimestamp(path.stat().st_mtime).date()
            except OSError:
                created = None
        if created is not None and start <= created <= end:
            this_week += 1
    return {
        "week": week,
        "total": total,
        "untriaged": untriaged,
        "tagged": tagged,
        "this_week": this_week,
    }


def _by_source(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for entry in entries:
        src = str(entry.get("source") or "其他")
        counts[src] = counts.get(src, 0) + 1
    total = sum(counts.values())
    out = []
    for src, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(
            {
                "source": src,
                "label": source_label(src),
                "count": cnt,
                "share": round(cnt * 100.0 / total, 1) if total else 0.0,
            }
        )
    return out


def _entry_date(entry: dict[str, Any]) -> date | None:
    return _safe_date(str(entry.get("archived_at") or entry.get("created") or ""))


def build_report(
    paths: AppPaths,
    vault: Path,
    *,
    write: bool = True,
    today: date | None = None,
) -> dict[str, Any]:
    del paths  # kept in signature for symmetry with other KB entry points
    today = today or date.today()
    week, start, end = _week_bounds(today)
    ledger = load_ledger(vault)
    entries = ledger.get("entries") or []
    saved = saved_entries(ledger)
    weekly = [e for e in saved if (d := _entry_date(e)) is not None and start <= d <= end]
    inb = inbox_stats(vault, today=today)
    recent_sorted = sorted(saved, key=lambda e: str(e.get("archived_at") or ""), reverse=True)
    recent = [
        {
            "source": str(e.get("source") or ""),
            "source_label": source_label(str(e.get("source") or "")),
            "title": str(e.get("title") or ""),
            "archived_at": str(e.get("archived_at") or ""),
            "note_path": str(e.get("note_path") or e.get("note_file") or ""),
            "project": str(e.get("project") or ""),
            "tool": str(e.get("tool") or ""),
        }
        for e in recent_sorted[:10]
    ]
    report_path = weekly_dir(vault) / f"{week}.md"
    report: dict[str, Any] = {
        "ok": True,
        "week": week,
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "vault": str(vault),
        "report_path": str(report_path),
        "report_rel": f"{WEEKLY_REPORT_DIR_REL}/{week}.md",
        "report_written": False,
        "blocks": {
            "inbox": {"untriaged": inb["untriaged"], "total": inb["total"], "tagged": inb["tagged"]},
            "captures": {
                "week": week,
                "this_week": len(weekly),
                "inbox_this_week": inb["this_week"],
                "by_source": _by_source(weekly),
            },
            "recent": recent,
        },
        "totals": {
            "archived": len(saved),
            "evaluated": sum(1 for e in entries if e.get("decision") == "evaluated"),
            "entries": len(entries),
            "by_source": _by_source(saved),
        },
    }
    if write:
        ensure_skeleton(vault)
        atomic_write_text(report_path, render_report_markdown(report))
        report["report_written"] = True
    return report


def render_report_markdown(report: dict[str, Any]) -> str:
    week = report["week"]
    blocks = report["blocks"]
    inbox = blocks["inbox"]
    captures = blocks["captures"]
    totals = report["totals"]
    lines: list[str] = [
        "---",
        f"title: {yaml_quote(f'知识库周报 {week}')}",
        'kind: "report"',
        'source: "aicli"',
        f"week: {yaml_quote(week)}",
        f"created: {yaml_quote(str(report['generated_at'])[:10])}",
        "---",
        f"# 知识库周报 {week}",
        "",
        f"> 生成时间：{report['generated_at']} · 周期：{report['week_start']} ~ {report['week_end']}",
        "> 本文件由 `aicli archive report` 生成（每周五 17:00 自动刷新），仅供回看。",
        "",
        "## 一、收件箱待整理",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 收件箱总数 | {inbox['total']} |",
        f"| 待整理（status 非 tagged） | {inbox['untriaged']} |",
        f"| 已打标 | {inbox['tagged']} |",
        "",
        "## 二、本周捕获",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 本周归档入收件箱（台账） | {captures['this_week']} |",
        f"| 本周新增收件箱文件 | {captures['inbox_this_week']} |",
        "",
    ]
    if captures["by_source"]:
        lines.extend(["| 来源 | 数量 |", "| --- | --- |"])
        for row in captures["by_source"]:
            lines.append(f"| {row['label']} | {row['count']} |")
        lines.append("")
    lines.extend(["## 三、最近归档清单", ""])
    if blocks["recent"]:
        lines.extend(["| 标题 | 来源 | 归档时间 | 落盘文件 |", "| --- | --- | --- | --- |"])
        for row in blocks["recent"]:
            title = str(row["title"]).replace("|", "\\|")
            lines.append(f"| {title} | {row['source_label']} | {row['archived_at']} | `{row['note_path']}` |")
        lines.append("")
    else:
        lines.extend(["暂无归档记录。", ""])
    lines.extend(["## 总量与来源占比", "", f"已归档总量：**{totals['archived']}**", ""])
    if totals["by_source"]:
        lines.extend(["| 来源 | 数量 | 占比 |", "| --- | --- | --- |"])
        for row in totals["by_source"]:
            lines.append(f"| {row['label']} | {row['count']} | {row['share']}% |")
        lines.append("")
    else:
        lines.extend(["暂无来源数据。", ""])
    return "\n".join(lines).rstrip() + "\n"


def build_archive_view(
    paths: AppPaths,
    *,
    vault: Path,
    status: str = "all",
    limit: int = 100,
    tab: str = "sessions",
) -> dict[str, Any]:
    indexed, sessions = load_sessions(paths)
    ledger = load_ledger(vault)
    items = [_enrich(s, ledger) for s in sessions]

    recs = [s for s in items if s["state"] == "recommended"]
    recs.sort(key=lambda s: s["ts_utc"], reverse=True)
    recs.sort(key=lambda s: int(s["score"]), reverse=True)
    unsaved = [s for s in items if s["state"] == "unsaved"]
    unsaved.sort(key=lambda s: s["ts_utc"], reverse=True)
    archived = [s for s in items if s["state"] == "archived"]
    archived.sort(key=lambda s: str(s.get("archived_at") or ""), reverse=True)
    ordered = recs + unsaved + archived

    clean_status = str(status or "all").strip().lower()
    if clean_status in ("saved", "archived"):
        clean_status = "archived"
        filtered = archived
    elif clean_status == "recommended":
        filtered = recs
    elif clean_status == "unsaved":
        filtered = unsaved
    else:
        clean_status = "all"
        filtered = ordered
    safe_limit = max(1, min(int(limit or 100), 500))
    shown = filtered[:safe_limit]

    report = build_report(paths, vault, write=False)
    report["report_exists"] = Path(report["report_path"]).is_file()

    stats = {
        "total": len(items),
        "archived": len(archived),
        "recommended": len(recs),
        "unsaved": len(items) - len(archived),
        "evaluated": sum(1 for s in items if s.get("evaluated")),
        "inbox_untriaged": report["blocks"]["inbox"]["untriaged"],
        "inbox_total": report["blocks"]["inbox"]["total"],
        "this_week": report["blocks"]["captures"]["this_week"],
    }
    clean_tab = str(tab or "sessions").strip().lower()
    if clean_tab not in ("sessions", "report"):
        clean_tab = "sessions"
    return {
        "ok": True,
        "indexed": indexed,
        "vault": str(vault),
        "ledger_path": str(ledger_path(vault)),
        "inbox_dir": str(inbox_dir(vault)),
        "filters": {"status": clean_status, "limit": safe_limit, "tab": clean_tab},
        "stats": stats,
        "sessions": shown,
        "report": report,
        "message": (
            f"候选 {len(items)} 个会话（推荐存 {len(recs)}，已存 {len(archived)}），收件箱待整理 {stats['inbox_untriaged']}"
            if indexed
            else "尚未建立会话索引（chat.db 不存在），请先执行 `aicli chat index`。"
        ),
    }
