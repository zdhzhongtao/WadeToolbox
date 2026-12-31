"""模拟盘 HTTP API 分发（纯标准库，由 ``web.server`` 挂载）。

所有路由位于 ``/api/paper/*``，复用 Web 的会话鉴权；不连接真实行情库、
不自动下单。运行行情默认使用内置合成数据（研究/演示），真实只读 SQLite
流式取数请走 CLI ``stream --sqlite``。

返回统一为 ``{"ok": true, "data": ...}`` / ``{"ok": false, "error": ...}``。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

from . import db as db_mod
from .service import PaperService
from .synthetic import generate_synthetic_panel, ma_cross_events, normalize_code


def _db_path(config: Optional[dict[str, Any]] = None) -> Path:
    cfg = (config or {}).get("paper_trading", {}) if isinstance(config, dict) else {}
    explicit = os.environ.get("PAPER_TRADING_DB") or cfg.get("db_path")
    return db_mod.resolve_db_path(explicit)


def _service(handler: Any) -> PaperService:
    config = getattr(handler, "handler_config", {}) or {}
    return PaperService(_db_path(config))


def _synthetic_inputs(body: dict[str, Any], job: dict[str, Any]):
    codes = body.get("codes") or job.get("universe") or ["600000", "600001", "600002"]
    if isinstance(codes, str):
        codes = [c.strip() for c in codes.split(",") if c.strip()]
    codes = [normalize_code(c) for c in codes]
    days = int(body.get("days") or 120)
    start = body.get("start") or job.get("start_date")
    end = body.get("end") or job.get("end_date")
    df = generate_synthetic_panel(n_codes=len(codes), n_days=days,
                                 start_date=start or "2024-01-02", codes=codes)
    events = ma_cross_events(df)
    return df, events, start, end


def _split(route: str) -> list[str]:
    return [p for p in route.split("/") if p]


def _send(handler: Any, status: int, payload: dict[str, Any]) -> None:
    handler._send_json(status, payload)


def dispatch_paper(handler: Any, method: str, route: str,
                   query: dict[str, list[str]], body: Optional[dict[str, Any]]) -> bool:
    """命中 ``/api/paper/*`` 返回 True；否则 False。"""
    parts = _split(route)
    if len(parts) < 2 or parts[0] != "api" or parts[1] != "paper":
        return False

    svc = _service(handler)
    try:
        # ---------------- GET ----------------
        if method == "GET":
            if route == "/api/paper/jobs":
                return _ok(handler, [j for j in svc.list_jobs()])
            if route == "/api/paper/audit":
                return _ok(handler, svc.list_audit(
                    int(query.get("limit", ["50"])[0])))
            # /api/paper/jobs/<id> 或 /api/paper/jobs/<id>/report
            if len(parts) >= 3 and parts[2] == "jobs":
                job_id = parts[3]
                if len(parts) == 4:
                    return _ok(handler, svc.job_detail(job_id))
                if len(parts) == 5 and parts[4] == "report":
                    return _ok(handler, svc.build_report([job_id]))
            return _fail(handler, 404, "未知模拟盘 GET 路由")

        # ---------------- POST ----------------
        if method == "POST":
            body = body or {}
            if route == "/api/paper/jobs":
                return _create(handler, svc, body)
            if len(parts) >= 4 and parts[2] == "jobs":
                job_id = parts[3]
                action = parts[4] if len(parts) >= 5 else None
                return _action(handler, svc, job_id, action, body)
            if route == "/api/paper/report":
                ids = body.get("job_ids") or None
                if isinstance(ids, str):
                    ids = [ids]
                return _ok(handler, svc.build_report(ids))
            return _fail(handler, 404, "未知模拟盘 POST 路由")

        return _fail(handler, 405, "不支持的方法")
    except KeyError as exc:
        return _fail(handler, 404, f"任务不存在：{exc.args[0] if exc.args else ''}")
    except (ValueError, PermissionError) as exc:
        return _fail(handler, 400, str(exc))
    finally:
        svc.close()


def _ok(handler: Any, data: Any) -> bool:
    _send(handler, 200, {"ok": True, "data": data})
    return True


def _fail(handler: Any, status: int, error: str) -> bool:
    _send(handler, status, {"ok": False, "error": error})
    return True


def _create(handler: Any, svc: PaperService, body: dict[str, Any]) -> bool:
    codes = body.get("universe") or body.get("codes") or []
    if isinstance(codes, str):
        codes = [c.strip() for c in codes.split(",") if c.strip()]
    codes = [normalize_code(c) for c in codes]
    job = svc.create_job(
        name=str(body.get("name") or ""),
        universe=codes,
        description=str(body.get("description") or ""),
        initial_cash=float(body.get("initial_cash") or 1_000_000),
        max_positions=int(body.get("max_positions") or 20),
        target_weight=float(body.get("target_weight") or 0.05),
        lot_size=int(body.get("lot_size") or 100),
        entry_valid_days=int(body.get("entry_valid_days") or 5),
        exit_max_wait_days=int(body.get("exit_max_wait_days") or 15),
        start_date=body.get("start_date"), end_date=body.get("end_date"),
    )
    return _ok(handler, job)


def _action(handler: Any, svc: PaperService, job_id: str,
            action: Optional[str], body: dict[str, Any]) -> bool:
    if action == "run":
        job = svc.get_job(job_id)
        df, events, start, end = _synthetic_inputs(body, job)
        result = svc.start_job(job_id, df=df, events=events, start=start, end=end,
                               trigger="api")
        return _ok(handler, result)
    if action == "resume":
        job = svc.get_job(job_id)
        df, events, start, end = _synthetic_inputs(body, job)
        result = svc.resume_job(job_id, df=df, events=events, start=start, end=end,
                                trigger="api")
        return _ok(handler, result)
    if action == "pause":
        return _ok(handler, svc.pause_job(job_id))
    if action == "stop":
        return _ok(handler, svc.stop_job(job_id))
    if action == "cleanup-preview":
        return _ok(handler, svc.preview_cleanup(job_id))
    if action == "soft-delete":
        return _ok(handler, svc.soft_delete_job(job_id))
    if action == "hard-delete":
        confirm = str(body.get("confirm_text") or "")
        return _ok(handler, svc.hard_delete_job(job_id, confirm))
    return _fail(handler, 404, f"未知任务操作：{action}")
