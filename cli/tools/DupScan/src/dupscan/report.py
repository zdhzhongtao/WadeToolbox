"""Report assembly: JSON findings plus a self-contained offline HTML report."""

from __future__ import annotations

import html
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .scanner import ScanResult


def human_size(num_bytes: int) -> str:
    """Format a byte count as a readable size (binary units)."""
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} TiB"


def build_report(result: ScanResult) -> dict[str, Any]:
    """Convert a :class:`ScanResult` into a JSON-serializable dict."""
    groups_payload: list[dict[str, Any]] = []
    for group in result.groups:
        files_payload = [
            {
                "path": record.rel_path,
                "abs_path": str(record.abs_path),
                "size": record.size,
                "mtime_ns": record.mtime_ns,
            }
            for record in group.files
        ]
        groups_payload.append(
            {
                "digest": group.digest,
                "size": group.size,
                "file_count": group.file_count,
                "wasted_bytes": group.wasted_bytes,
                "files": files_payload,
            }
        )

    return {
        "meta": {
            "tool": "dupscan",
            "version": __version__,
            "root": str(result.root),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "read_only": True,
        },
        "summary": {
            "scanned_files": result.scanned_files,
            "skipped_empty": result.skipped_empty,
            "skipped_symlinks": result.skipped_symlinks,
            "skipped_excluded": result.skipped_excluded,
            "skipped_unreadable": result.skipped_unreadable,
            "candidate_files": result.candidate_files,
            "duplicate_groups": result.duplicate_groups,
            "duplicate_files": result.duplicate_files,
            "wasted_bytes": result.wasted_bytes,
        },
        "groups": groups_payload,
    }


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text via a temporary file next to the target, then atomically replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        Path(tmp_name).replace(path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def render_html_report(report: dict[str, Any]) -> str:
    """Render a self-contained, offline HTML report (no external requests)."""
    summary = report["summary"]
    root = html.escape(str(report["meta"]["root"]))
    version = html.escape(str(report["meta"]["version"]))

    def row(text: str, size: int) -> str:
        return (
            "<tr>"
            f'<td>{html.escape(text)}</td>'
            f'<td class="num">{human_size(size)}</td>'
            "</tr>"
        )

    group_blocks: list[str] = []
    for index, group in enumerate(report["groups"], start=1):
        file_rows = "".join(row(record["path"], record["size"]) for record in group["files"])
        group_blocks.append(
            "<section class=\"group\">"
            f"<h3>重复组 {index} · {group['file_count']} 份 · 可节省 {human_size(group['wasted_bytes'])}</h3>"
            f'<p class="digest">SHA-256: <code>{html.escape(group["digest"])}</code></p>'
            "<table><thead><tr><th>相对路径</th><th>大小</th></tr></thead>"
            f"<tbody>{file_rows}</tbody></table>"
            "</section>"
        )

    if not group_blocks:
        group_blocks.append("<p class=\"empty\">未发现重复文件。</p>")

    cards = "".join(
        f'<div class="card"><span class="num">{value}</span><span class="label">{label}</span></div>'
        for label, value in (
            ("扫描文件", summary["scanned_files"]),
            ("重复分组", summary["duplicate_groups"]),
            ("重复文件", summary["duplicate_files"]),
            ("可节省", human_size(summary["wasted_bytes"])),
        )
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DupScan 重复文件报告</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; background: #f5f6f8; color: #1f2933; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 24px; }}
  h1 {{ font-size: 22px; margin: 0 0 4px; }}
  .meta {{ color: #6b7280; font-size: 13px; margin-bottom: 20px; }}
  .cards {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 24px; }}
  .card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px; display: flex; flex-direction: column; gap: 4px; }}
  .card .num {{ font-size: 20px; font-weight: 700; }}
  .card .label {{ color: #6b7280; font-size: 12px; }}
  .group {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
  .group h3 {{ margin: 0 0 6px; font-size: 15px; }}
  .digest {{ color: #6b7280; font-size: 12px; margin: 0 0 12px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-top: 1px solid #eef0f2; }}
  th {{ color: #6b7280; font-weight: 600; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .empty {{ color: #6b7280; }}
  footer {{ margin-top: 24px; color: #6b7280; font-size: 12px; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background: #111827; color: #e5e7eb; }}
    .card, .group {{ background: #1f2937; border-color: #374151; }}
    th, td {{ border-top-color: #374151; }}
    .meta, .digest, footer, th {{ color: #9ca3af; }}
  }}
</style>
</head>
<body>
<main>
  <h1>DupScan 重复文件报告</h1>
  <p class="meta">根目录：{root} · 版本 {version} · 只读扫描，未删除或修改任何文件</p>
  <div class="cards">{cards}</div>
  {''.join(group_blocks)}
  <footer>报告由 DupScan 离线生成；哈希算法 SHA-256。</footer>
</main>
</body>
</html>
"""


def write_reports(out_dir: Path | str, report: dict[str, Any]) -> dict[str, str]:
    """Write ``findings.json`` and the HTML report; return their output paths."""
    out_path = Path(out_dir).expanduser().resolve()
    out_path.mkdir(parents=True, exist_ok=True)

    json_path = out_path / "findings.json"
    html_path = out_path / "dupscan-report.html"

    _atomic_write_text(json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    _atomic_write_text(html_path, render_html_report(report))

    return {"json": str(json_path), "html": str(html_path)}
