"""Archive workflow: session scoring, scan, save, ledger listing, status, and jot."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..chat.config import load_chat_config
from ..chat.db import open_existing_readonly
from ..chat.redact import redact_chat_text
from ..chat.search import _utc_ts_to_local_display, get_session_detail
from ..chat.sync import sync_chat_index
from ..paths import AppPaths
from .ledger import (
    find_entry,
    load_ledger,
    save_ledger,
    saved_entries,
    source_label,
    upsert_entry,
)
from .render import (
    first_line_title,
    jot_note_id,
    render_jot_markdown,
    render_session_markdown,
    sanitize_filename,
    unique_md_path,
)
from .vault import (
    INBOX_DIR,
    KbError,
    atomic_write_text,
    ensure_skeleton,
    inbox_dir,
    ledger_path,
    now_iso,
    today_str,
)

TOOL_SOURCE = {"claude": "cc", "codex": "codex", "kimi": "kimi"}
TOOL_LABEL = {"claude": "CC", "codex": "Codex", "kimi": "Kimi"}

RECOMMEND_THRESHOLD = 7

# 会话类型词表：(kind, 中文标签, 关键词)。判定"主题"而不是只认排障，各类会话都能拿分；
# 列表顺序即主导类型的平局优先级（越靠前越优先，最后才是排障）。
_TYPE_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "design",
        "方案设计",
        (
            "设计", "架构", "方案", "规划", "选型", "对比", "取舍", "拆分", "重构", "表结构",
            "建模", "蓝图", "模块", "流程", "梳理", "评估下",
        ),
    ),
    (
        "data",
        "数据分析",
        ("分析", "统计", "报表", "指标", "汇总", "趋势", "口径", "对账", "图表", "数据"),
    ),
    (
        "opt",
        "优化性能",
        ("优化", "性能", "加速", "简化", "清理", "瘦身", "提速", "变慢", "耗时", "精简"),
    ),
    (
        "decision",
        "决策评估",
        ("要不要", "选哪个", "哪个好", "建议", "推荐", "评估", "决策", "优先级", "值得", "风险", "取舍"),
    ),
    (
        "config",
        "配置环境",
        (
            "配置", "环境变量", "安装", "权限", "证书", "代理", "端口", "登录", "插件", "依赖",
            "密钥", "凭证", "账号", "连接器",
        ),
    ),
    (
        "dev",
        "实现开发",
        (
            "实现", "开发", "写一个", "脚本", "函数", "组件", "页面", "集成", "接入", "部署",
            "上线", "发布", "自动化", "pipeline", "sql", "接口", "分支", "提交", "重构代码",
        ),
    ),
    (
        "learn",
        "知识学习",
        ("原理", "区别", "是什么", "为什么", "教程", "学习", "规范", "约定", "最佳实践", "概念", "机制", "作用", "用途", "怎么用", "如何"),
    ),
    (
        "fix",
        "排障",
        (
            "报错", "错误", "失败", "异常", "根因", "排查", "踩坑", "error", "exception",
            "traceback", "failed", "denied", "timeout", "超时", "无法", "不生效", "不执行", "crash", "bug",
        ),
    ),
)
# 助手回复里出现这些词，视为有落地产出（结论/方案/步骤/改法…），与主题无关。
_OUTCOME_TERMS = (
    "结论", "方案", "建议", "步骤", "总结", "根因", "原因", "修复", "改成", "改为", "实现",
    "推荐", "workaround", "fix", "resolved", "最佳实践", "注意事项", "应该", "可以这样",
)


def _detect_topic(low: str) -> tuple[str, str, int]:
    """Return `(kind, label, matched_group_count)`; dominant group wins by hit count."""
    best_kind, best_label, best_hits = "chat", "", 0
    groups = 0
    for kind, label, terms in _TYPE_GROUPS:
        hits = sum(1 for t in terms if t in low)
        if not hits:
            continue
        groups += 1
        if hits > best_hits:
            best_kind, best_label, best_hits = kind, label, hits
    return best_kind, best_label, groups


def _score_session(
    turn_count: int,
    text: str,
    has_code: bool,
    *,
    assistant_text: str = "",
    total_chars: int | None = None,
) -> tuple[int, list[str], str, str]:
    """Topic-agnostic value score: 主题 + 深度 + 内容量 + 产物/结论。

    Returns `(score, reasons, kind, topic_label)`.
    """
    low = (text or "").lower()
    alow = (assistant_text or "").lower()
    chars = int(total_chars if total_chars is not None else len(text or ""))
    score = 0
    reasons: list[str] = []

    kind, topic, groups = _detect_topic(low)
    if topic:
        score += 2
        reasons.append(f"主题：{topic}")
        if groups >= 2:
            score += 1
            reasons.append(f"跨主题（{groups} 类）")
    if turn_count >= 3:
        score += 1
        reasons.append(f"多轮对话（{turn_count} 轮）")
    if turn_count >= 8:
        score += 1
        reasons.append("长会话")
    if chars >= 800:
        score += 1
        reasons.append("内容充实")
    if chars >= 4000:
        score += 1
        reasons.append("长内容")
    if has_code:
        score += 1
        reasons.append("含代码块")
    if any(term in alow for term in _OUTCOME_TERMS):
        score += 1
        reasons.append("有结论产出")
    if chars < 400:
        score -= 2
        reasons.append("内容过短")
    return score, reasons, kind, topic


def load_sessions(paths: AppPaths) -> tuple[bool, list[dict[str, Any]]]:
    """Return `(indexed, sessions)` from chat.db enriched with recommendation score."""
    db = open_existing_readonly(paths.chat_db_path)
    if db is None:
        return False, []
    try:
        cfg = load_chat_config(paths.config_path)
        rows = db.conn.execute(
            """
            SELECT
                s.id, s.session_id, s.tool, s.workspace, s.project, s.cwd, s.source_file,
                s.started_at, s.updated_at, s.turn_count, s.model, s.git_branch,
                (
                    SELECT m.text FROM messages m
                    WHERE m.session_pk = s.id AND m.role = 'user'
                    ORDER BY m.turn_index ASC, m.id ASC
                    LIMIT 1
                ) AS first_prompt,
                (SELECT COUNT(*) FROM messages m WHERE m.session_pk = s.id) AS message_count
            FROM sessions s
            ORDER BY s.updated_at DESC, s.id DESC
            """
        ).fetchall()

        agg: dict[int, dict[str, Any]] = {}
        cursor = db.conn.execute("SELECT session_pk, role, text FROM messages ORDER BY session_pk ASC, id ASC")
        for row in cursor:
            pk = int(row["session_pk"])
            role = str(row["role"] or "")
            txt = str(row["text"] or "")
            bucket = agg.setdefault(
                pk,
                {"parts": [], "chars": 0, "has_code": False, "total_chars": 0, "asst_parts": [], "asst_chars": 0},
            )
            if "```" in txt:
                bucket["has_code"] = True
            bucket["total_chars"] += len(txt)
            if bucket["chars"] < 60000:
                chunk = txt[:4000]
                bucket["parts"].append(chunk)
                bucket["chars"] += len(chunk)
            if role == "assistant" and bucket["asst_chars"] < 30000:
                asst_chunk = txt[:4000]
                bucket["asst_parts"].append(asst_chunk)
                bucket["asst_chars"] += len(asst_chunk)

        sessions: list[dict[str, Any]] = []
        for r in rows:
            pk = int(r["id"])
            bucket = agg.get(
                pk,
                {"parts": [], "chars": 0, "has_code": False, "total_chars": 0, "asst_parts": [], "asst_chars": 0},
            )
            text = "\n".join(bucket["parts"])
            assistant_text = "\n".join(bucket["asst_parts"])
            turn_count = int(r["turn_count"] or 0)
            score, reasons, kind, topic = _score_session(
                turn_count,
                text,
                bool(bucket["has_code"]),
                assistant_text=assistant_text,
                total_chars=int(bucket["total_chars"]),
            )
            fp = str(r["first_prompt"] or "")
            title = first_line_title(fp) or f"会话 {str(r['session_id'])[:8]}"
            title = redact_chat_text(title, enabled=cfg.mask_sensitive)
            if len(title) > 80:
                title = title[:79] + "…"
            tool = str(r["tool"] or "")
            upd = str(r["updated_at"] or "")
            sessions.append(
                {
                    "session_pk": pk,
                    "session_id": str(r["session_id"]),
                    "tool": tool,
                    "source": TOOL_SOURCE.get(tool, tool),
                    "workspace": str(r["workspace"] or ""),
                    "project": str(r["project"] or "其他"),
                    "cwd": str(r["cwd"] or ""),
                    "source_file": str(r["source_file"] or ""),
                    "started_at": _utc_ts_to_local_display(str(r["started_at"] or "")),
                    "updated_at": _utc_ts_to_local_display(upd),
                    "ts_utc": upd,
                    "turn_count": turn_count,
                    "message_count": int(r["message_count"] or 0),
                    "model": str(r["model"] or ""),
                    "title": title,
                    "score": score,
                    "recommended": score >= RECOMMEND_THRESHOLD,
                    "reasons": reasons,
                    "kind": kind,
                    "topic": topic,
                    "chars": int(bucket["total_chars"]),
                }
            )
        return True, sessions
    finally:
        db.close()


def _enrich(session: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
    source = str(session.get("source") or "")
    sid = str(session.get("session_id") or "")
    entry = find_entry(ledger, source, sid)
    saved = entry is not None and entry.get("decision") == "saved"
    evaluated = entry is not None and entry.get("decision") == "evaluated"
    if saved:
        state = "archived"
    elif session.get("recommended"):
        state = "recommended"
    else:
        state = "unsaved"
    item = dict(session)
    item.update(
        {
            "state": state,
            "archived": saved,
            "evaluated": evaluated,
            "note_path": str(entry.get("note_path") or "") if saved else "",
            "note_file": str(entry.get("note_file") or "") if saved else "",
            "archived_at": str(entry.get("archived_at") or "") if saved else "",
        }
    )
    return item


def _pending_sorted(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recs = [s for s in items if s["state"] == "recommended"]
    unsaved = [s for s in items if s["state"] == "unsaved"]
    # stable time-desc within equal score: pre-sort by time desc then by score desc
    recs.sort(key=lambda s: s["ts_utc"], reverse=True)
    recs.sort(key=lambda s: int(s["score"]), reverse=True)
    unsaved.sort(key=lambda s: s["ts_utc"], reverse=True)
    return recs + unsaved


def archive_scan(
    paths: AppPaths,
    *,
    vault: Path,
    tool: str | None = None,
    limit: int = 50,
    include_archived: bool = False,
) -> dict[str, Any]:
    indexed, sessions = load_sessions(paths)
    ledger = load_ledger(vault)
    items = [_enrich(s, ledger) for s in sessions]
    if tool:
        items = [s for s in items if s["tool"] == tool]
    archived_items = [s for s in items if s["state"] == "archived"]
    pending = _pending_sorted([s for s in items if s["state"] != "archived"])
    out_items = pending + (archived_items if include_archived else [])
    safe_limit = max(1, min(int(limit or 50), 500))
    out: list[dict[str, Any]] = []
    for idx, s in enumerate(out_items[:safe_limit], start=1):
        row = dict(s)
        row["index"] = idx
        out.append(row)
    return {
        "ok": True,
        "indexed": indexed,
        "vault": str(vault),
        "ledger_path": str(ledger_path(vault)),
        "pending_count": len(pending),
        "recommended_count": sum(1 for s in pending if s["state"] == "recommended"),
        "evaluated_count": sum(1 for s in pending if s.get("evaluated")),
        "archived_count": len(archived_items),
        "count": len(out),
        "candidates": out,
        "message": (
            f"候选 {len(pending)} 条（推荐存 {sum(1 for s in pending if s['state'] == 'recommended')} 条），已归档 {len(archived_items)} 条"
            if indexed
            else "尚未建立会话索引（chat.db 不存在），请先执行 `aicli chat index`。"
        ),
    }


def _norm_path(raw: str | Path) -> str:
    return str(raw).replace("\\", "/").rstrip("/").lower()


def _peek_cwd(path: Path, tool: str) -> str:
    try:
        if tool == "kimi":
            state_file = path.parent.parent / "state.json"
            if state_file.is_file():
                import json

                raw = json.loads(state_file.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict) and isinstance(raw.get("cwd"), str):
                    return raw["cwd"]
    except Exception:
        pass
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(60):
                line = fh.readline()
                if not line:
                    break
                if "cwd" not in line:
                    continue
                import json

                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    for key in ("cwd",):
                        if isinstance(obj.get(key), str) and obj.get(key):
                            return obj[key]
                    payload = obj.get("payload")
                    if isinstance(payload, dict) and isinstance(payload.get("cwd"), str):
                        return payload["cwd"]
    except OSError:
        pass
    return ""


def find_current_source_file(paths: AppPaths, tool: str = "claude") -> Path | None:
    files: list[Path] = []
    if tool == "claude":
        root = paths.claude_projects
        if root.exists():
            for p in root.rglob("*.jsonl"):
                if not p.is_file():
                    continue
                parts_low = {part.lower() for part in p.parts}
                if "subagents" in parts_low or "tool-results" in parts_low:
                    continue
                files.append(p)
    elif tool == "codex":
        root = paths.codex_sessions
        if root.exists():
            files = [p for p in root.rglob("rollout-*.jsonl") if p.is_file()]
    elif tool == "kimi":
        root = paths.kimi_sessions
        if root.exists():
            files = [p for p in root.rglob("wire.jsonl") if p.is_file()]
    if not files:
        return None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    cwd_norm = _norm_path(os.getcwd())
    for p in files[:40]:
        if _norm_path(_peek_cwd(p, tool)) == cwd_norm:
            return p
    return files[0]


def _archive_result(vault: Path) -> dict[str, Any]:
    return {
        "ok": True,
        "vault": str(vault),
        "ledger_path": str(ledger_path(vault)),
        "saved": [],
        "skipped": [],
    }


def _finish_result(result: dict[str, Any]) -> dict[str, Any]:
    saved = result["saved"]
    skipped = result["skipped"]
    parts = [f"已归档 {len(saved)} 篇到收件箱"]
    if skipped:
        parts.append(f"跳过 {len(skipped)} 条")
    result["message"] = "，".join(parts)
    return result


def save_archive(
    paths: AppPaths,
    *,
    vault: Path,
    targets: list[str] | None = None,
    ids: list[str] | None = None,
    rec: bool = False,
    current: bool = False,
    auto: bool = False,
    title: str | None = None,
    tool: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_skeleton(vault)
    ledger = load_ledger(vault)
    result = _archive_result(vault)
    result["ok"] = True

    indexed, sessions = load_sessions(paths)
    all_items = [_enrich(s, ledger) for s in sessions]

    if current:
        src_tool = tool or "claude"
        source = TOOL_SOURCE.get(src_tool, src_tool)
        hook = payload or {}
        sid = str(hook.get("session_id") or "").strip()
        if sid:
            existing = find_entry(ledger, source, sid)
            if existing is not None and (existing.get("decision") == "saved" or auto):
                result["skipped"].append(
                    {
                        "session_id": sid,
                        "reason": "already_archived" if existing.get("decision") == "saved" else "evaluated",
                        "message": "当前会话已归档，跳过" if existing.get("decision") == "saved" else "当前会话已评估为不推荐，跳过",
                    }
                )
                result["ok"] = True
                result["message"] = result["skipped"][0]["message"]
                return result
        tpath = str(hook.get("transcript_path") or "").strip()
        src_file: Path | None = Path(tpath) if tpath and Path(tpath).is_file() else None
        if src_file is None:
            src_file = find_current_source_file(paths, src_tool)
        if src_file is None:
            raise KbError(f"未找到当前会话的 {src_tool} 日志文件（cwd={os.getcwd()}）")
        sync_chat_index(paths, tool=src_tool)
        indexed, sessions = load_sessions(paths)
        all_items = [_enrich(s, ledger) for s in sessions]
        src_norm = _norm_path(src_file)
        match: dict[str, Any] | None = None
        for s in sessions:
            if s["tool"] == src_tool and _norm_path(s["source_file"]) == src_norm:
                match = _enrich(s, ledger)
                break
        if match is None and sid:
            for s in sessions:
                if s["tool"] == src_tool and s["session_id"] == sid:
                    match = _enrich(s, ledger)
                    break
        if match is None:
            raise KbError(f"当前会话尚未建立索引或没有可归档消息：{src_file}")
        chosen = [match]
    elif rec:
        chosen = [s for s in all_items if s["state"] == "recommended"]
    elif ids or targets:
        chosen = []
        pending = _pending_sorted([s for s in all_items if s["state"] != "archived"])
        request_list: list[str] = []
        if ids:
            request_list.extend(ids)
        if targets:
            request_list.extend(targets)
        for raw_target in request_list:
            t = str(raw_target or "").strip()
            if not t:
                continue
            found: dict[str, Any] | None = None
            if not ids and t.isdigit():
                idx = int(t) - 1
                if 0 <= idx < len(pending):
                    found = pending[idx]
            if found is None:
                for cand in all_items:
                    if cand["session_id"] == t:
                        found = cand
                        break
            if found is None and len(t) >= 6:
                for cand in all_items:
                    if cand["session_id"].startswith(t):
                        found = cand
                        break
            if found is None:
                result["skipped"].append({"target": t, "reason": "not_found", "message": f"未找到会话: {t}"})
                continue
            chosen.append(found)
        if not chosen and not result["saved"]:
            if not result["skipped"]:
                raise KbError("请指定要归档的会话序号/会话ID，或使用 --rec / --current")
            result["ok"] = False
            result["error"] = f"未找到可归档的会话: {', '.join(str(x) for x in request_list)}"
            return result
    else:
        raise KbError("请指定要归档的会话序号/会话ID，或使用 --rec / --current")

    # de-duplicate chosen by session_pk
    seen_pks: set[int] = set()
    unique_chosen: list[dict[str, Any]] = []
    for item in chosen:
        pk = int(item["session_pk"])
        if pk in seen_pks:
            continue
        seen_pks.add(pk)
        unique_chosen.append(item)

    inbox = inbox_dir(vault)
    created_date = today_str()
    for item in unique_chosen:
        source = str(item["source"])
        sid = str(item["session_id"])
        existing = find_entry(ledger, source, sid)
        if existing is not None and existing.get("decision") == "saved":
            result["skipped"].append(
                {
                    "session_id": sid,
                    "title": item["title"],
                    "reason": "already_archived",
                    "message": "已归档，自动跳过",
                    "note_path": existing.get("note_path", ""),
                }
            )
            continue
        if auto and not item.get("recommended"):
            if existing is None:
                upsert_entry(
                    ledger,
                    {
                        "source": source,
                        "session_id": sid,
                        "title": item["title"],
                        "note_path": "",
                        "note_file": "",
                        "decision": "evaluated",
                        "tool": item["tool"],
                        "project": item["project"],
                        "turn_count": item["turn_count"],
                        "archived_at": "",
                        "evaluated_at": now_iso(),
                        "created": created_date,
                    },
                )
            result["skipped"].append(
                {
                    "session_id": sid,
                    "title": item["title"],
                    "reason": "not_recommended",
                    "message": f"未达推荐阈值（score={item['score']}），仅记台账已评估",
                }
            )
            continue
        detail = get_session_detail(paths, target=str(item["session_pk"]), full=True)
        if not detail.get("ok"):
            result["skipped"].append(
                {
                    "session_id": sid,
                    "title": item["title"],
                    "reason": "detail_error",
                    "message": str(detail.get("error") or "读取会话详情失败"),
                }
            )
            continue
        use_title = title.strip() if (title and len(unique_chosen) == 1) else item["title"]
        use_title = use_title or item["title"]
        archived_at = now_iso()
        md_text = render_session_markdown(
            detail,
            title=use_title,
            archived_date=created_date,
            archived_at=archived_at,
            source_key=source,
        )
        label = TOOL_LABEL.get(item["tool"], item["tool"])
        dest = unique_md_path(inbox, f"{created_date}-{label}对话-{sanitize_filename(use_title)}")
        atomic_write_text(dest, md_text)
        note_path = f"{INBOX_DIR}/{dest.name}"
        upsert_entry(
            ledger,
            {
                "source": source,
                "session_id": sid,
                "title": use_title,
                "note_path": note_path,
                "note_file": dest.name,
                "decision": "saved",
                "tool": item["tool"],
                "project": item["project"],
                "turn_count": item["turn_count"],
                "kind": item.get("kind") or "chat",
                "archived_at": archived_at,
                "created": created_date,
            },
        )
        result["saved"].append(
            {
                "session_id": sid,
                "title": use_title,
                "source": source,
                "tool": item["tool"],
                "project": item["project"],
                "kind": item.get("kind") or "chat",
                "topic": item.get("topic") or "",
                "note_path": note_path,
                "path": str(dest),
                "archived_at": archived_at,
                "score": item["score"],
            }
        )

    save_ledger(vault, ledger)
    return _finish_result(result)


def archive_list(vault: Path, *, limit: int = 100) -> dict[str, Any]:
    ledger = load_ledger(vault)
    entries = sorted(saved_entries(ledger), key=lambda e: str(e.get("archived_at") or ""), reverse=True)
    safe_limit = max(1, min(int(limit or 100), 1000))
    out_entries = [
        {
            "source": str(e.get("source") or ""),
            "source_label": source_label(str(e.get("source") or "")),
            "session_id": str(e.get("session_id") or ""),
            "title": str(e.get("title") or ""),
            "project": str(e.get("project") or ""),
            "tool": str(e.get("tool") or ""),
            "turn_count": int(e.get("turn_count") or 0),
            "archived_at": str(e.get("archived_at") or ""),
            "created": str(e.get("created") or ""),
            "note_path": str(e.get("note_path") or e.get("note_file") or ""),
        }
        for e in entries[:safe_limit]
    ]
    return {
        "ok": True,
        "vault": str(vault),
        "ledger_path": str(ledger_path(vault)),
        "count": len(out_entries),
        "total_saved": len(entries),
        "entries": out_entries,
        "message": f"台账共 {len(entries)} 条已归档记录" if entries else "台账暂无归档记录",
    }


def archive_status(paths: AppPaths, *, vault: Path) -> dict[str, Any]:
    from .report import inbox_stats

    indexed, sessions = load_sessions(paths)
    ledger = load_ledger(vault)
    items = [_enrich(s, ledger) for s in sessions]
    archived = sum(1 for s in items if s["state"] == "archived")
    pending = len(items) - archived
    recommended = sum(1 for s in items if s["state"] == "recommended")
    evaluated = sum(1 for s in items if s.get("evaluated"))
    inb = inbox_stats(vault)
    return {
        "ok": True,
        "indexed": indexed,
        "vault": str(vault),
        "ledger_path": str(ledger_path(vault)),
        "archived": archived,
        "pending": pending,
        "recommended": recommended,
        "evaluated": evaluated,
        "inbox_untriaged": inb["untriaged"],
        "inbox_total": inb["total"],
        "inbox_tagged": inb["tagged"],
        "message": f"已归档 {archived} / 待评估 {pending}（推荐存 {recommended}） / 收件箱未整理 {inb['untriaged']}",
    }


# ---------------------------------------------------------------------------
# Jot
# ---------------------------------------------------------------------------


def read_clipboard_text() -> str:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            cf_unicode = 13
            user32.OpenClipboard.argtypes = [wintypes.HWND]
            user32.GetClipboardData.argtypes = [wintypes.UINT]
            user32.GetClipboardData.restype = wintypes.HANDLE
            kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
            kernel32.GlobalLock.restype = wintypes.LPVOID
            kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
            user32.CloseClipboard.argtypes = []
            if not user32.OpenClipboard(None):
                raise KbError("无法打开系统剪贴板")
            try:
                handle = user32.GetClipboardData(cf_unicode)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
        except KbError:
            raise
        except Exception as exc:
            raise KbError(f"读取剪贴板失败: {exc}") from exc
    return ""


def jot_note(
    paths: AppPaths,
    *,
    vault: Path,
    title: str,
    body: str = "",
    kind: str = "inbox",
) -> dict[str, Any]:
    clean_title = first_line_title(title, max_len=80)
    clean_body = body or ""
    if not clean_title and clean_body.strip():
        clean_title = first_line_title(clean_body, max_len=80)
    if not clean_title:
        raise KbError("请提供速记标题（或通过 -c / -p 提供正文以自动取首行作标题）")

    ensure_skeleton(vault)
    ledger = load_ledger(vault)
    created = today_str()
    inbox = inbox_dir(vault)
    dest = unique_md_path(inbox, f"{created}-{sanitize_filename(clean_title)}")
    note_id = jot_note_id(created, dest.stem)
    md_text = render_jot_markdown(
        note_id=note_id,
        title=clean_title,
        kind=(kind or "inbox").strip() or "inbox",
        body=clean_body,
        created=created,
    )
    atomic_write_text(dest, md_text)
    note_path = f"{INBOX_DIR}/{dest.name}"
    archived_at = now_iso()
    upsert_entry(
        ledger,
        {
            "source": "jot",
            "session_id": dest.stem,
            "title": clean_title,
            "note_path": note_path,
            "note_file": dest.name,
            "decision": "saved",
            "tool": "jot",
            "project": "",
            "turn_count": 0,
            "archived_at": archived_at,
            "created": created,
        },
    )
    save_ledger(vault, ledger)
    return {
        "ok": True,
        "id": note_id,
        "path": str(dest),
        "note_path": note_path,
        "title": clean_title,
        "kind": kind or "inbox",
        "ledger_path": str(ledger_path(vault)),
        "message": f"已速记到收件箱：{note_path}",
    }
