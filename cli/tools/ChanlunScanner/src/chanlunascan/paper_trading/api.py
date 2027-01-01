"""模拟盘 HTTP API 分发（纯标准库，由 ``web.server`` 挂载）。

所有路由位于 ``/api/paper/*``，复用 Web 的会话鉴权；不连接真实行情库、
不自动下单。运行行情默认使用内置合成数据（研究/演示），真实只读 SQLite
流式取数请走 CLI ``stream --sqlite``。

返回统一为 ``{"ok": true, "data": ...}`` / ``{"ok": false, "error": ...}``。
"""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs

from . import db as db_mod
from .market import SqliteDayStream, market_meta
from .service import PaperService
from .synthetic import generate_synthetic_panel, normalize_code

_RUN_THREADS: dict[str, threading.Thread] = {}
_RUN_STATUS: dict[str, dict[str, Any]] = {}
_RUN_LOCK = threading.Lock()
_EXEC_LOCK = threading.Lock()


def _db_path(config: Optional[dict[str, Any]] = None) -> Path:
    cfg = (config or {}).get("paper_trading", {}) if isinstance(config, dict) else {}
    explicit = os.environ.get("PAPER_TRADING_DB") or cfg.get("db_path")
    return db_mod.resolve_db_path(explicit)


def _notify_config(config: Optional[dict[str, Any]]) -> dict[str, Optional[str]]:
    cfg = config if isinstance(config, dict) else {}
    notify = cfg.get("notify", {}) if isinstance(cfg.get("notify"), dict) else {}
    paper = cfg.get("paper_trading", {}) if isinstance(cfg.get("paper_trading"), dict) else {}
    url = (
        paper.get("alert_webhook_url")
        or notify.get("alert_webhook_url")
        or os.environ.get("PAPER_ALERT_WEBHOOK_URL")
    )
    alert_on = (
        paper.get("alert_on")
        or notify.get("paper_alert_on")
        or os.environ.get("PAPER_ALERT_ON", "failure")
    )
    state_dir = (
        paper.get("notify_state_dir")
        or os.environ.get("PAPER_NOTIFY_STATE_DIR")
    )
    return {
        "url": str(url) if url else None,
        "alert_on": str(alert_on or "failure"),
        "state_dir": str(state_dir) if state_dir else None,
    }


def _service(handler: Any) -> PaperService:
    config = getattr(handler, "handler_config", {}) or {}
    notify = _notify_config(config)
    return PaperService(
        _db_path(config),
        alert_webhook_url=notify["url"],
        alert_on=notify["alert_on"],
        notify_state_dir=notify["state_dir"],
    )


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
    # 事件留空，由服务层按任务不可变策略版本生成；避免 API 层固定覆盖用户选择。
    return df, None, start, end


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
            if route == "/api/paper/overview":
                limit = int(query.get("limit", ["10"])[0])
                force_refresh = query.get("refresh", ["0"])[0] in {"1", "true", "yes"}
                return _ok(handler, _overview(handler, svc, limit, force_refresh))
            if route == "/api/paper/jobs":
                return _ok(handler, [j for j in svc.list_jobs()])
            if route == "/api/paper/strategy-leaderboard":
                return _ok(handler, svc.strategy_leaderboard(
                    int(query.get("limit", ["20"])[0])))
            if route == "/api/paper/strategies":
                include_disabled = query.get("include_disabled", ["1"])[0] not in {"0", "false"}
                return _ok(handler, svc.list_strategies(include_disabled=include_disabled))
            if route == "/api/paper/strategy-fit":
                return _ok(handler, svc.list_fit_scores(
                    snapshot_date=query.get("date", [None])[0],
                    code=query.get("code", [None])[0],
                    strategy=query.get("strategy", [None])[0],
                    limit=int(query.get("limit", ["100"])[0]),
                ))
            if route == "/api/paper/logs":
                return _ok(handler, svc.list_app_logs(
                    limit=int(query.get("limit", ["100"])[0]),
                    level=query.get("level", [None])[0],
                    job_id=query.get("job_id", [None])[0],
                    component=query.get("component", [None])[0],
                    event_type=query.get("event_type", [None])[0],
                ))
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
                if len(parts) == 5 and parts[4] == "run-status":
                    with _RUN_LOCK:
                        status = dict(_RUN_STATUS.get(job_id, {"state": "idle"}))
                    return _ok(handler, status)
                if len(parts) == 5 and parts[4] == "records":
                    table = query.get("table", ["fills"])[0]
                    page = int(query.get("page", ["1"])[0])
                    page_size = int(query.get("page_size", ["50"])[0])
                    filters = {
                        k: v[0] for k, v in query.items()
                        if k not in {"table", "page", "page_size"} and v
                    }
                    return _ok(handler, svc.query_records(
                        job_id, table, page=page, page_size=page_size,
                        filters=filters))
                if len(parts) == 5 and parts[4] == "chart":
                    code = query.get("code", [""])[0]
                    if not code:
                        return _fail(handler, 400, "缺少 code")
                    market_db = (
                        (getattr(handler, "handler_config", {}) or {})
                        .get("data", {}).get("sqlite_path")
                    )
                    return _ok(handler, svc.job_chart(
                        job_id,
                        code,
                        date_from=query.get("date_from", [None])[0],
                        date_to=query.get("date_to", [None])[0],
                        around_date=query.get("around_date", [None])[0],
                        window_days=int(query.get("window_days", ["365"])[0]),
                        market_db=market_db,
                    ))
            return _fail(handler, 404, "未知模拟盘 GET 路由")

        # ---------------- POST ----------------
        if method == "POST":
            body = body or {}
            if route == "/api/paper/jobs":
                return _create(handler, svc, body)
            if route == "/api/paper/strategy-fit/score":
                config = getattr(handler, "handler_config", {}) or {}
                raw_codes = body.get("codes") or body.get("universe") or []
                if isinstance(raw_codes, str):
                    raw_codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
                result = svc.score_stock_fit(
                    codes=raw_codes,
                    snapshot_date=body.get("snapshot_date") or body.get("date"),
                    limit_codes=int(body.get("limit_codes") or 100),
                    lookback=int(body.get("lookback") or 180),
                    market_db=_market_db(config),
                    persist=bool(body.get("persist", True)),
                    strategy_name=body.get("strategy") or body.get("strategy_name"),
                )
                return _ok(handler, result)
            if len(parts) >= 4 and parts[2] == "strategies":
                strategy_id = parts[3]
                if len(parts) == 5 and parts[4] == "enabled":
                    return _ok(handler, svc.set_strategy_enabled(
                        strategy_id, bool(body.get("enabled", True))))
                if len(parts) == 5 and parts[4] == "versions":
                    params = body.get("params") or body.get("strategy_params") or {}
                    if isinstance(params, str):
                        params = json.loads(params)
                    risk = body.get("risk_config") or body.get("risk")
                    if isinstance(risk, str):
                        risk = json.loads(risk)
                    return _ok(handler, svc.create_strategy_version(
                        strategy_id, params, risk_config=risk,
                        note=str(body.get("note") or "")))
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


def _codes_from_body(body: dict[str, Any]) -> list[str]:
    raw = body.get("universe") or body.get("codes") or []
    if isinstance(raw, str):
        raw = raw.replace("\n", ",").split(",")
    codes = [normalize_code(c) for c in raw if str(c).strip()]
    return sorted(set(codes))


def _costs_from_body(body: dict[str, Any]) -> Optional[dict[str, float]]:
    costs = body.get("costs")
    if not isinstance(costs, dict):
        costs = {}
    mapping = {
        "commission_rate": "buy_commission",
        "buy_commission": "buy_commission",
        "sell_commission": "sell_commission",
        "stamp_tax": "stamp_sell",
        "stamp_sell": "stamp_sell",
        "slippage": "slippage",
        "min_commission": "min_commission",
    }
    out: dict[str, float] = {}
    for src, dst in mapping.items():
        value = body.get(src, costs.get(src))
        if value not in (None, ""):
            out[dst] = float(value)
    return out or None


def _create(handler: Any, svc: PaperService, body: dict[str, Any]) -> bool:
    codes = _codes_from_body(body)
    universe_mode = str(body.get("universe_mode") or ("all_active" if not codes else "manual"))
    if not codes and universe_mode != "all_active":
        raise ValueError("请填写股票池，或选择全部活跃代码")
    strategy_params = body.get("strategy_params")
    if isinstance(strategy_params, str):
        strategy_params = json.loads(strategy_params)
    risk_config = body.get("risk_config") or body.get("risk")
    if isinstance(risk_config, str):
        risk_config = json.loads(risk_config)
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
        costs=_costs_from_body(body),
        start_date=body.get("start_date"), end_date=body.get("end_date"),
        strategy_name=str(body.get("strategy_name") or body.get("strategy") or "strict-lab"),
        strategy_params=strategy_params,
        risk_config=risk_config,
        benchmark_code=body.get("benchmark_code") or None,
        universe_mode=universe_mode,
    )
    return _ok(handler, job)


def _float(body: dict[str, Any], key: str, default: Optional[float] = None) -> Optional[float]:
    raw = body.get(key)
    if raw is None or raw == "":
        return default
    return float(raw)


def _market_db(config: Optional[dict[str, Any]]) -> Optional[str]:
    data_cfg = (config or {}).get("data", {}) if isinstance(config, dict) else {}
    return os.environ.get("PAPER_MARKET_DB") or data_cfg.get("sqlite_path")


_OVERVIEW_CACHE: dict[str, Any] = {"at": 0.0, "payload": None}
_OVERVIEW_CACHE_TTL_SECONDS = 60.0


def _latest_walk_forward(config: Optional[dict[str, Any]]) -> dict[str, Any]:
    scanner_root = Path(__file__).resolve().parents[3]
    research_cfg = (config or {}).get("research", {}) if isinstance(config, dict) else {}
    configured = research_cfg.get("walk_forward_dir") or research_cfg.get("output_dir")
    roots = []
    if configured:
        roots.append(Path(str(configured)))
    roots.extend([
        scanner_root / "data_archive" / "research" / "walk_forward",
        scanner_root / ".scratch" / "optimization",
    ])

    candidates: list[Path] = []
    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        candidates.extend(root.glob("*/walk_forward_summary.json"))
    if not candidates:
        return {
            "available": False,
            "reason": "尚未生成 Walk-forward 汇总；运行 strategy_lab --walk-forward 后会在输出目录显示。",
            "candidate_roots": [str(r) for r in roots],
        }

    summary_path = max(candidates, key=lambda p: p.stat().st_mtime)
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "available": False,
            "path": str(summary_path),
            "reason": f"汇总文件无法读取：{exc}",
        }

    aggregate = summary.get("aggregate") or {}
    continuous = summary.get("continuous_portfolio") or {}
    return {
        "available": True,
        "path": str(summary_path),
        "generated_at": summary_path.stat().st_mtime,
        "strategy": summary.get("strategy"),
        "mode": summary.get("mode"),
        "fold_count": summary.get("fold_count"),
        "selected_fold_count": summary.get("selected_fold_count"),
        "no_selection_fold_count": summary.get("no_selection_fold_count"),
        "parameter_stability": summary.get("parameter_stability"),
        "robustness_gate": summary.get("robustness_gate"),
        "selected_parameter_frequency": summary.get("selected_parameter_frequency"),
        "aggregate": aggregate,
        "continuous_portfolio": continuous,
        "warnings": summary.get("warnings") or [],
        "disclaimer": summary.get("disclaimer"),
    }


def _market_quality(config: Optional[dict[str, Any]]) -> dict[str, Any]:
    db_path = _market_db(config)
    if not db_path or not Path(str(db_path)).exists():
        return {
            "available": False,
            "reason": "未配置或找不到只读行情库；Wind/5m 导入状态需在数据恢复后核对。",
            "db_path": db_path,
        }
    try:
        from ..data.coverage import build_coverage_report

        report = build_coverage_report(db_path)
        summary = report.get("summary") or {}
        reasons = []
        for component in (report.get("daily"), report.get("minute"),
                          report.get("ingest"), report.get("wind_quota")):
            if isinstance(component, dict):
                reasons.extend(component.get("reasons") or [])
        return {
            "available": True,
            "status": report.get("status"),
            "generated_at": report.get("generated_at"),
            "summary": summary,
            "reasons": reasons[:20],
            "db_path": str(db_path),
        }
    except Exception as exc:  # noqa: BLE001 - 质量聚合失败不应拖垮后台总览
        return {"available": False, "reason": f"行情质量汇总失败：{exc}", "db_path": db_path}


def _overview(handler: Any, svc: PaperService, limit: int, force_refresh: bool = False) -> dict[str, Any]:
    now = time.monotonic()
    cached = _OVERVIEW_CACHE.get("payload")
    if not force_refresh and cached is not None and now - float(_OVERVIEW_CACHE.get("at") or 0) < _OVERVIEW_CACHE_TTL_SECONDS:
        jobs_summary = svc.overview(limit=limit)
        recent_jobs = jobs_summary.pop("jobs", [])
        return {**cached, **jobs_summary, "jobs": recent_jobs, "cached": True}

    config = getattr(handler, "handler_config", {}) or {}
    market_quality = _market_quality(config)
    walk_forward = _latest_walk_forward(config)
    payload = {
        "market_data_quality": market_quality,
        "walk_forward": walk_forward,
    }
    _OVERVIEW_CACHE["payload"] = payload
    _OVERVIEW_CACHE["at"] = now
    jobs_summary = svc.overview(limit=limit)
    recent_jobs = jobs_summary.pop("jobs", [])
    return {**payload, **jobs_summary, "jobs": recent_jobs, "cached": False}


def _run_background(job_id: str, action: str, body: dict[str, Any],
                    config: Optional[dict[str, Any]]) -> None:
    """后台执行长任务，避免 HTTP 连接被全市场回测占住。"""
    with _RUN_LOCK:
        prev = _RUN_STATUS.get(job_id, {})
        if prev.get("state") == "running":
            return
        _RUN_STATUS[job_id] = {
            "state": "running", "action": action, "started_at": None,
            "result": None, "error": None,
        }

    def worker() -> None:
        svc: Optional[PaperService] = None
        result: Optional[dict[str, Any]] = None
        stop_sampler = threading.Event()
        peak_rss_mb = 0.0

        def sample_rss() -> None:
            nonlocal peak_rss_mb
            while not stop_sampler.wait(0.5):
                try:
                    for line in Path("/proc/self/status").read_text().splitlines():
                        if line.startswith("VmRSS:"):
                            kb = int(line.split()[1])
                            peak_rss_mb = max(peak_rss_mb, kb / 1024.0)
                            break
                except Exception:  # noqa: BLE001 - 采样失败不影响任务
                    pass

        sampler = threading.Thread(target=sample_rss, name=f"paper-rss-{job_id}", daemon=True)
        sampler.start()
        _EXEC_LOCK.acquire()
        try:
            db_path = _db_path(config)
            svc = PaperService(db_path)
            job = svc.get_job(job_id)
            date_range = (job.get("parameters") or {}).get("date_range") or {}
            start = body.get("start") or job.get("start_date") or date_range.get("start")
            end = body.get("end") or job.get("end_date") or date_range.get("end")
            use_real = body.get("data_source", "real") != "synthetic"
            common = {
                "start": start, "end": end, "trigger": "web",
                "engine_name": str(body.get("engine_name") or "daily"),
            }
            if body.get("crash_after_days") not in (None, ""):
                common["crash_after_days"] = int(body["crash_after_days"])
            if use_real and _market_db(config):
                codes = job.get("universe") or None
                stream = SqliteDayStream(
                    _market_db(config), codes=codes, start=start, end=end,
                    batch_days=int(body.get("batch_days") or 20),
                ).prepare()
                meta = market_meta(_market_db(config), codes=codes,
                                   start=start, end=end)
                # 真实流式行情仅逐日引擎支持；strict 为旧批量窗口重放，不接受
                # stream_source，这里与 paper CLI 的强制口径保持一致。
                common["engine_name"] = "daily"
                common.update({
                    "stream_source": stream,
                    "market_meta": meta,
                })
            else:
                df, events, start, end = _synthetic_inputs(body, job)
                common.update({"df": df, "events": events})
            if action == "resume":
                result = svc.resume_job(job_id, **common)
            else:
                result = svc.start_job(job_id, **common)
            with _RUN_LOCK:
                _RUN_STATUS[job_id] = {
                    "state": "completed", "action": action, "result": result,
                    "error": None,
                }
        except Exception as exc:  # noqa: BLE001 - 后台错误落状态，供页面轮询展示
            err = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
            with _RUN_LOCK:
                _RUN_STATUS[job_id] = {
                    "state": "error", "action": action, "result": None,
                    "error": err,
                }
        finally:
            stop_sampler.set()
            sampler.join(timeout=1)
            if svc is not None:
                try:
                    if result and result.get("run_id") and peak_rss_mb > 0:
                        svc.annotate_run_performance(
                            result["run_id"], peak_rss_mb=peak_rss_mb,
                            duration_seconds=(result.get("performance") or {}).get("duration_seconds"),
                        )
                except Exception:  # noqa: BLE001 - 性能补写失败不覆盖主结果
                    traceback.print_exc()
                svc.close()
            _EXEC_LOCK.release()

    thread = threading.Thread(target=worker, name=f"paper-run-{job_id}", daemon=True)
    with _RUN_LOCK:
        _RUN_THREADS[job_id] = thread
    thread.start()


def _action(handler: Any, svc: PaperService, job_id: str,
            action: Optional[str], body: dict[str, Any]) -> bool:
    config = getattr(handler, "handler_config", {}) or {}
    if action in ("run", "resume"):
        if body.get("background"):
            _run_background(job_id, action, body, config)
            return _ok(handler, {"started": True, "job_id": job_id, "action": action})
        job = svc.get_job(job_id)
        df, events, start, end = _synthetic_inputs(body, job)
        engine_name = str(body.get("engine_name") or "daily")
        crash_after = body.get("crash_after_days")
        crash_after = int(crash_after) if crash_after not in (None, "") else None
        common = {
            "df": df, "events": events, "start": start, "end": end,
            "trigger": "api", "engine_name": engine_name,
            "crash_after_days": crash_after,
        }
        # 与后台 worker 共用串行锁，避免同一运行时库并发跑两个回测。
        with _EXEC_LOCK:
            try:
                if action == "resume":
                    result = svc.resume_job(job_id, **common)
                else:
                    result = svc.start_job(job_id, **common)
            except RuntimeError as exc:
                # 崩溃模拟钩子或运行期可恢复错误：返回 500 供测试/前端展示，
                # 已提交的日 checkpoint 保留，可随后 resume。
                return _fail(handler, 500, str(exc))
        return _ok(handler, result)
    if action == "reset":
        confirm = str(body.get("confirm") or body.get("confirm_text") or "RESET")
        return _ok(handler, svc.reset_job_ledger(job_id, confirm))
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
