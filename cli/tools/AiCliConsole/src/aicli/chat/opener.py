"""Resume an indexed chat session via its CLI (no `shell=True`) with safe fallback."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

from ..paths import AppPaths
from .config import load_chat_config
from .db import open_existing_readonly
from .search import _resolve_session_row


def resolve_open_target(paths: AppPaths, target: str) -> dict[str, Any] | None:
    """Resolve a result index (from `chat_last.json`) or session ID (from `chat.db`)."""
    raw = str(target or "").strip()
    if not raw:
        return None

    # 1. Try chat_last.json when target is a positive integer
    if raw.isdigit() and paths.chat_last_path.exists():
        try:
            last_data = json.loads(paths.chat_last_path.read_text(encoding="utf-8", errors="replace"))
            for item in last_data.get("results") or []:
                if int(item.get("index", -1)) == int(raw):
                    resolved = {
                        "tool": str(item.get("tool") or ""),
                        "session_id": str(item.get("session_id") or ""),
                        "cwd": str(item.get("cwd") or ""),
                        "source_file": str(item.get("source_file") or ""),
                        "project": str(item.get("project") or ""),
                    }
                    # Enrich missing source_file/cwd from chat.db if available
                    if (not resolved["source_file"] or not resolved["cwd"]) and paths.chat_db_path.exists():
                        db = open_existing_readonly(paths.chat_db_path)
                        if db is not None:
                            try:
                                row = _resolve_session_row(db, resolved["session_id"])
                                if row is not None:
                                    resolved["source_file"] = resolved["source_file"] or str(row["source_file"] or "")
                                    resolved["cwd"] = resolved["cwd"] or str(row["cwd"] or "")
                            finally:
                                db.close()
                    return resolved
        except Exception:
            pass

    # 2. Fall back to chat.db lookup by session_id / session_pk / prefix
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return None
    try:
        row = _resolve_session_row(db, raw)
        if row is None:
            return None
        return {
            "tool": str(row["tool"] or ""),
            "session_id": str(row["session_id"] or ""),
            "cwd": str(row["cwd"] or ""),
            "source_file": str(row["source_file"] or ""),
            "project": str(row["project"] or ""),
        }
    finally:
        db.close()


def _default_fallback_open(target_path: Path) -> None:
    if hasattr(os, "startfile"):
        os.startfile(str(target_path))  # type: ignore[attr-defined]
    elif os.name == "posix":
        subprocess.Popen(["xdg-open", str(target_path)], shell=False)


def _pick_fallback_path(source_file: str, cwd: str) -> Path | None:
    if source_file:
        sf = Path(source_file)
        if sf.exists():
            return sf
        if sf.parent.exists():
            return sf.parent
    if cwd:
        cp = Path(cwd)
        if cp.exists():
            return cp
    return None


def _open_fallback(
    *,
    tool: str,
    session_id: str,
    source_file: str,
    cwd: str,
    reason: str,
    command: list[str] | None,
    fallback_opener: Callable[[Path], None] | None,
) -> dict[str, Any]:
    fb_path = _pick_fallback_path(source_file, cwd)
    opened = False
    if fb_path is not None:
        try:
            opener_fn = fallback_opener if fallback_opener is not None else _default_fallback_open
            opener_fn(fb_path)
            opened = True
        except Exception as exc:
            reason = f"{reason}；回退打开也失败：{exc}"
    if fb_path is not None and opened:
        msg = f"{reason}。已回退打开：{fb_path}"
    elif fb_path is not None:
        msg = f"{reason}。请手动打开：{fb_path}"
    else:
        msg = f"{reason}，且未找到可打开的源文件或目录。"
    return {
        "ok": True,
        "fallback": True,
        "opened": opened,
        "tool": tool,
        "session_id": session_id,
        "command": command or [],
        "cwd": cwd or "",
        "fallback_target": str(fb_path) if fb_path is not None else "",
        "message": msg,
    }


def open_session(
    paths: AppPaths,
    target: str,
    *,
    detach: bool = False,
    runner: Callable[..., Any] | None = None,
    fallback_opener: Callable[[Path], None] | None = None,
) -> dict[str, Any]:
    """Open a session by result index or session ID using configured CLI argv (never `shell=True`)."""
    resolved = resolve_open_target(paths, target)
    if resolved is None:
        return {
            "ok": False,
            "error": f"未找到会话或搜索结果序号: {target}（请先执行 `aicli chat search` 或确认 session-id）",
        }

    cfg = load_chat_config(paths.config_path)
    tool = resolved["tool"]
    session_id = resolved["session_id"]
    cwd = resolved["cwd"]
    source_file = resolved["source_file"]
    effective_cwd = cwd if (cwd and Path(cwd).is_dir()) else None

    template = cfg.open_commands.get(tool)
    if not template:
        return _open_fallback(
            tool=tool,
            session_id=session_id,
            source_file=source_file,
            cwd=cwd,
            reason=f"未配置 {tool} 的会话恢复命令模板",
            command=None,
            fallback_opener=fallback_opener,
        )

    argv = [part.replace("{session_id}", session_id) for part in template]
    exe = shutil.which(argv[0])
    if exe is None and runner is None:
        return _open_fallback(
            tool=tool,
            session_id=session_id,
            source_file=source_file,
            cwd=cwd,
            reason=f"未在本机 PATH 中找到 {argv[0]} 命令",
            command=argv,
            fallback_opener=fallback_opener,
        )

    if exe is not None:
        argv[0] = exe

    try:
        if runner is not None:
            proc = runner(argv, cwd=effective_cwd, shell=False)
            if proc is None:
                rc = 0
            elif hasattr(proc, "returncode"):
                rc = int(proc.returncode)
            else:
                rc = int(proc)
            if rc != 0:
                return _open_fallback(
                    tool=tool,
                    session_id=session_id,
                    source_file=source_file,
                    cwd=cwd,
                    reason=f"恢复命令退出码非零 ({rc})",
                    command=argv,
                    fallback_opener=fallback_opener,
                )
        elif detach and os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            subprocess.Popen(argv, cwd=effective_cwd, shell=False, creationflags=creationflags)
        else:
            proc = subprocess.run(argv, cwd=effective_cwd, shell=False, check=False)
            if proc.returncode != 0:
                return _open_fallback(
                    tool=tool,
                    session_id=session_id,
                    source_file=source_file,
                    cwd=cwd,
                    reason=f"恢复命令退出码非零 ({proc.returncode})",
                    command=argv,
                    fallback_opener=fallback_opener,
                )
    except OSError as exc:
        return _open_fallback(
            tool=tool,
            session_id=session_id,
            source_file=source_file,
            cwd=cwd,
            reason=f"调用 {argv[0]} 失败：{exc}",
            command=argv,
            fallback_opener=fallback_opener,
        )

    cwd_note = f"（工作目录：{effective_cwd}）" if effective_cwd else ""
    return {
        "ok": True,
        "fallback": False,
        "opened": True,
        "tool": tool,
        "session_id": session_id,
        "command": argv,
        "cwd": effective_cwd or "",
        "message": f"已启动 {tool} 恢复会话 {session_id}{cwd_note}",
    }
