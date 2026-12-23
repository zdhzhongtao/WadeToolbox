"""Export a single indexed chat session to Markdown (default under `reports\\`)."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from ..paths import AppPaths
from .config import load_chat_config
from .search import get_session_detail

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ROLE_LABELS = {
    "user": "用户",
    "assistant": "助手",
    "thinking": "思考",
}


def _short_id(session_id: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("-", session_id).strip("-")
    return (cleaned[:12] or "session")


def _atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def export_session_markdown(
    paths: AppPaths,
    session_target: str,
    *,
    out_path: Path | None = None,
) -> dict[str, object]:
    cfg = load_chat_config(paths.config_path)
    detail = get_session_detail(paths, cfg, target=session_target, full=True)
    if not detail.get("ok"):
        return {"ok": False, "error": str(detail.get("error") or "导出失败")}

    sess = detail["session"]
    turns = detail["turns"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = out_path if out_path is not None else (paths.reports_dir / f"chat-{_short_id(sess['session_id'])}-{stamp}.md")

    lines: list[str] = [
        f"# 会话导出：{sess['session_id']}",
        "",
        f"- **工具**：{sess['tool']}",
        f"- **项目**：{sess['project']}",
        f"- **工作目录**：`{sess['cwd'] or '-'}`",
        f"- **模型**：`{sess['model'] or '-'}`",
        f"- **开始时间**：{sess['started_at'] or '-'}",
        f"- **更新时间**：{sess['updated_at'] or '-'}",
        f"- **轮次数**：{sess['turn_count']}",
        f"- **源文件**：`{sess['source_file']}`",
        "",
        "> 提示：导出内容已按本机 `[chat].mask_sensitive` 策略脱敏（普通 UUID/GUID 保留）。",
        "",
    ]

    for turn in turns:
        lines.append(f"## Turn {turn['turn_index']}")
        lines.append("")
        for msg in turn["messages"]:
            label = _ROLE_LABELS.get(msg["role"], msg["role"])
            ts_suffix = f"（{msg['time']}）" if msg.get("time") else ""
            lines.append(f"### {label}{ts_suffix}")
            lines.append("")
            lines.append(msg["text"])
            lines.append("")

    _atomic_write_text(dest, "\n".join(lines).rstrip() + "\n")
    return {
        "ok": True,
        "path": str(dest),
        "session_id": sess["session_id"],
        "tool": sess["tool"],
        "project": sess["project"],
        "turn_count": sess["turn_count"],
        "message": f"已导出会话 Markdown：{dest}",
    }
