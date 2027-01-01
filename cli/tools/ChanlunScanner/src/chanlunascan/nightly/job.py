"""每晚定时扫描任务编排（仅本地计算与通知，不自动交易）。

流程：

1. 可选的数据更新命令（无头环境无法直接调用 Wind MCP；配额恢复后可配置
   导出脚本，把 Wind period=3 的 5m JSON 落到本地）；失败只记录不中断。
2. 数据新鲜度/质量校验；数据缺失时在产物中显式标注，不编造行情。
3. 日 K 全市场扫描（复用 :func:`chanlunascan.cli.run_scan`）。
4. 分钟级别：5m 原始 bar -> 15/30/60m 聚合落库 -> 多级别联立引擎，
   输出带级别、触发时间、价格、状态、失效条件的信号信封。
5. 信号写台账（分钟级别带级别后缀去重）、导出 CSV/JSON/HTML 日报。
6. 幂等推送：同一交易日重复运行不重复推送 webhook；文件产物覆盖写。

所有产物均为技术候选，不构成收益承诺或下单指令。
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import json
import logging
import resource
import shlex
import subprocess
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from ..chanlun.multilevel import (
    LEVEL_PRIORITY,
    MINUTE_LEVELS,
    analyze_multi_level,
    envelope_to_candidate,
)
from ..data.calendar import (
    CalendarConfigError,
    TradingCalendar,
    load_trading_calendar,
)
from ..data.coverage import build_coverage_report
from ..data.minutes import FREQ_5M, TARGET_FREQS, aggregate_minutes
from ..data.minute_store import MinuteStore
from ..data.quality import check_minute_bars, freshness_status
from ..data.sqlite_provider import SqliteKlineProvider
from ..nightly.runstate import (
    STATUS_SKIPPED,
    NightlyRunStore,
    RunLocked,
    file_entry,
    write_artifacts_manifest,
)
from ..notify.manifest import (
    attachment_status,
    build_manifest,
    write_manifest,
)
from ..notify.webhook import WebhookDelivery
from ..tracking.ledger import SignalLedger

DISCLAIMER = (
    "本报告由本地缠论引擎自动生成，所列信号均为技术分析候选，"
    "不构成任何证券买卖建议、投资咨询或收益承诺；系统不连接交易通道、"
    "不自动下单。市场有风险，决策需独立判断。"
)


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #

def _now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )


logger = logging.getLogger("chanlunascan.nightly")


def _record_nightly_app_log(
    config: dict[str, Any],
    *,
    level: str,
    message: str,
    summary: Optional[dict[str, Any]] = None,
    error: Optional[str] = None,
) -> None:
    """可选把夜间运行结果/异常写入模拟盘业务库 ``app_logs``。

    未配置 ``paper_trading.db_path`` 时只保留 runstate/JSON 产物，不伪造写入。
    日志旁路失败不得影响夜间主流程。
    """
    db_path = ((config.get("paper_trading") or {}).get("db_path")
               if isinstance(config, dict) else None)
    if not db_path:
        return
    try:
        from ..paper_trading.service import PaperService

        details: dict[str, Any] = {
            "run_date": (summary or {}).get("run_date"),
            "run_id": (summary or {}).get("run_id"),
            "status": (summary or {}).get("status"),
            "skip_reason": (summary or {}).get("skip_reason"),
            "counts": (summary or {}).get("counts"),
            "data_quality": (summary or {}).get("data_quality"),
            "freshness": (summary or {}).get("freshness"),
            "files": (summary or {}).get("files"),
        }
        if error:
            details["error"] = error[-4000:]
        PaperService(db_path).add_app_log(
            level=level,
            component="nightly",
            event_type="nightly_run",
            message=message,
            run_id=(summary or {}).get("run_id"),
            details=details,
        )
    except Exception as exc:  # noqa: BLE001 - 观测旁路失败不掩盖主结果
        logger.warning("write nightly app_log failed: %s", exc)


def _deliver_nightly_alert(
    config: dict[str, Any],
    *,
    state_dir: Path,
    run_date: str,
    run_id: Optional[str],
    status: str,
    summary: Optional[dict[str, Any]] = None,
    error: Optional[str] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """可选投递夜间 partial/failed 告警。

    仅使用显式配置的 ``notify.alert_webhook_url``；未配置时返回 skipped，
    不伪造外发成功。告警投递失败只记录机器可读结果，不覆盖夜间主流程。
    """
    notify = (config or {}).get("notify", {}) if isinstance(config, dict) else {}
    url = str(notify.get("alert_webhook_url") or "").strip()
    payload = {
        "event_type": "nightly_alert",
        "run_date": run_date,
        "run_id": run_id,
        "status": status,
        "error": (error or "")[:2000],
        "counts": (summary or {}).get("counts"),
        "data_quality": (summary or {}).get("data_quality"),
        "freshness": (summary or {}).get("freshness"),
    }
    if dry_run:
        return {"status": "skipped", "reason": "dry_run", "payload": payload}
    if not url:
        return {
            "status": "skipped",
            "reason": "alert_webhook_url_not_configured",
            "payload": payload,
        }
    try:
        night_cfg = (config or {}).get("nightly", {}) or {}
        delivery = WebhookDelivery(
            url,
            state_dir=state_dir,
            max_attempts=int(night_cfg.get("alert_max_attempts", 2)),
            backoff=tuple(night_cfg.get("alert_backoff", [0.5, 1.0])),
            poster=_post_webhook,
        )
        return delivery.deliver(
            payload,
            run_date=run_date,
            fingerprint=f"nightly-alert:{run_date}:{run_id or 'unknown'}:{status}",
        )
    except Exception as exc:  # noqa: BLE001 - 告警旁路失败不掩盖主结果
        logger.warning("deliver nightly alert failed: %s", exc)
        return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"}


def _fingerprint(env: dict[str, Any]) -> str:
    return "|".join([
        str(env.get("code", "")),
        str(env.get("level", "")),
        str(env.get("kind", "")),
        str(env.get("direction", "")),
        str(env.get("signal_dt", "")),
    ])


def _run_fetch_command(command: str, cwd: str, timeout: int) -> dict[str, Any]:
    """执行配置的无头数据更新命令；任何失败都收敛为状态记录。"""
    if not command or not command.strip():
        return {
            "status": "skipped",
            "reason": "未配置 nightly.fetch_command；无头环境不直接调用 Wind MCP，"
                      "可在配额恢复后由 Agent 导出 5m JSON 并配置导入命令",
        }
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            shlex.split(command),
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return {
            "status": "ok" if proc.returncode == 0 else "failed",
            "returncode": proc.returncode,
            "elapsed_seconds": round(time.perf_counter() - started, 2),
            "stdout_tail": (proc.stdout or "")[-2000:],
            "stderr_tail": (proc.stderr or "")[-2000:],
        }
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "elapsed_seconds": timeout,
                "reason": f"数据更新命令超过 {timeout}s 被终止"}
    except FileNotFoundError as exc:
        return {"status": "failed", "reason": f"命令不存在: {exc.filename}"}
    except Exception as exc:  # noqa: BLE001 - 收敛为状态
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}


def _post_webhook(url: str, payload: dict[str, Any], timeout: float = 8.0) -> bool:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def _candidate_row(row: dict[str, Any], level: str = "10") -> dict[str, Any]:
    return {
        "code": row.get("code", ""),
        "level": level,
        "kind": row.get("signal_kind", row.get("kind", "")),
        "direction": row.get("direction", ""),
        "signal_dt": row.get("signal_dt", ""),
        "signal_price": row.get("signal_price", 0.0),
        "strength": row.get("strength", 0.0),
        "score": row.get("score", 0.0),
        "status": "active",
        "invalidation_price": "",
        "confirmed_levels": "",
        "conflict": "",
        "note": row.get("summary", row.get("note", "")),
    }


def _env_row(env: dict[str, Any]) -> dict[str, Any]:
    inv = env.get("invalidation") or {}
    confirmed = ",".join(
        f"{c.get('level')}@{c.get('signal_dt', '')}" for c in env.get("confirmed_levels", [])
    )
    conflict = ";".join(
        f"{c.get('level', '')}:{c.get('reason', '')}" for c in env.get("conflict_with", [])
    )
    return {
        "code": env.get("code", ""),
        "level": env.get("level", ""),
        "kind": env.get("kind", ""),
        "direction": env.get("direction", ""),
        "signal_dt": env.get("signal_dt", ""),
        "signal_price": env.get("signal_price", 0.0),
        "strength": env.get("strength", 0.0),
        "score": env.get("strength", 0.0),
        "status": env.get("status", ""),
        "invalidation_price": inv.get("price") if inv.get("price") is not None else "",
        "confirmed_levels": confirmed,
        "conflict": conflict,
        "note": env.get("note", ""),
    }


CSV_FIELDS = [
    "code", "level", "kind", "direction", "signal_dt", "signal_price",
    "strength", "score", "status", "invalidation_price",
    "confirmed_levels", "conflict", "note",
]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _render_html(summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else ""))

    counts = summary.get("counts", {})
    data_status = summary.get("data_update", {})
    freshness = summary.get("freshness", {})
    cards = "".join(
        f'<div class="card"><div class="num">{esc(counts.get(k, 0))}</div>'
        f'<div class="lbl">{esc(label)}</div></div>'
        for k, label in [
            ("daily_buy", "日K买点"), ("daily_sell", "日K卖点"),
            ("minute_active", "分钟活跃信号"), ("minute_filtered", "逆趋势过滤"),
            ("minute_invalidated", "已失效"), ("errors", "异常标的"),
        ]
    )

    table_rows = []
    for row in rows[:500]:
        table_rows.append(
            "<tr>" + "".join(
                f"<td>{esc(row.get(k, ''))}</td>" for k in CSV_FIELDS
            ) + "</tr>"
        )
    table = (
        '<table><thead><tr>' + "".join(f"<th>{esc(k)}</th>" for k in CSV_FIELDS)
        + "</tr></thead><tbody>" + "".join(table_rows) + "</tbody></table>"
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>缠论夜间扫描 {esc(summary.get('run_date', ''))}</title>
<style>
body{{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;margin:24px;color:#1f2937;background:#f8fafc}}
h1{{font-size:22px;margin-bottom:4px}} .meta{{color:#6b7280;font-size:13px;margin-bottom:16px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 18px;min-width:120px}}
.num{{font-size:24px;font-weight:700}} .lbl{{color:#6b7280;font-size:12px;margin-top:2px}}
.box{{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin:12px 0;font-size:13px}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:12px;margin-top:12px}}
th,td{{border:1px solid #e5e7eb;padding:6px 8px;text-align:left;white-space:nowrap}}
th{{background:#f1f5f9;position:sticky;top:0}}
.note{{color:#92400e;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;padding:10px 14px;font-size:13px;margin:12px 0}}
</style></head><body>
<h1>缠论夜间扫描日报（{esc(summary.get('run_date', ''))}）</h1>
<div class="meta">生成时间：{esc(summary.get('generated_at', ''))}　数据截止：{esc(freshness.get('latest_date') or '未知')}　耗时：{esc(summary.get('elapsed_seconds'))}s</div>
<div class="cards">{cards}</div>
<div class="box"><b>数据更新：</b>{esc(data_status.get('status', '-'))}　{esc(data_status.get('reason', ''))}</div>
<div class="box"><b>新鲜度：</b>{esc(freshness.get('note', ''))}</div>
<div class="note">{esc(DISCLAIMER)}</div>
{table}
</body></html>"""


# --------------------------------------------------------------------------- #
# 分钟聚合 + 扫描
# --------------------------------------------------------------------------- #

def aggregate_minutes_to_store(
    store: MinuteStore,
    codes: list[str],
    targets: list[str],
    since: Optional[str] = None,
) -> dict[str, Any]:
    """把库内 5m bar 聚合为目标级别并回写 ``kline_min``。返回处理统计。"""
    stats = {"codes": len(codes), "aggregated_bars": 0, "skipped_codes": 0,
             "write_errors": 0, "per_level": {t: 0 for t in targets}}
    for code in codes:
        raw = store.fetch_bars(code, "5m", begin=since)
        if not raw:
            stats["skipped_codes"] += 1
            continue
        for target in targets:
            bars, _ = aggregate_minutes(raw, target)
            try:
                written = store.upsert_bars(code, target, bars, source="local_agg")
            except Exception:  # 只读库/磁盘异常不阻断扫描
                stats["write_errors"] += 1
                continue
            stats["aggregated_bars"] += written
            stats["per_level"][target] += written
    return stats


def scan_minute_levels(
    config: dict[str, Any],
    pool: list[str],
    store: Optional[MinuteStore],
    levels: list[str],
    run_date: str,
    params: dict[str, Any],
    analyzer: Optional[Any] = None,
) -> dict[str, Any]:
    """对全池（或配置上限内）执行分钟级别聚合与多级别联立。"""
    if store is None:
        return {
            "status": "unavailable",
            "reason": "分钟库未配置或不存在；5m 数据需在 Wind 配额恢复后导出导入",
            "levels": levels, "envelopes": [], "quality": {}, "aggregate": None,
        }
    if store.count("5m") <= 0:
        return {
            "status": "empty",
            "reason": "kline_min 中没有 5m 原始 bar（当前 Wind 分钟额度已用尽，"
                      "配额恢复并导入后本步骤自动生效）",
            "levels": levels, "envelopes": [], "quality": {}, "aggregate": None,
        }

    night_cfg = config.get("nightly", {}) or {}
    max_codes = int(night_cfg.get("max_minute_codes", 0) or 0)
    since_days = int(night_cfg.get("minute_history_days", 15))
    since = (
        dt.date.fromisoformat(run_date) - dt.timedelta(days=since_days)
    ).isoformat()
    # 聚合目标仅包含 15/30/60m；5m 作为原始级别直接参与扫描。
    aggregate_targets = [lv for lv in levels if lv in TARGET_FREQS]
    analyze_levels = [
        lv for lv in levels if lv == FREQ_5M or lv in TARGET_FREQS
    ]

    codes = pool
    if max_codes > 0:
        codes = codes[:max_codes]

    try:
        agg_stats = aggregate_minutes_to_store(store, codes, aggregate_targets, since=since)
    except Exception as exc:  # 聚合落库失败不阻断只读扫描
        agg_stats = {"error": f"{type(exc).__name__}: {exc}"}

    envelopes: list[dict[str, Any]] = []
    quality_summary: dict[str, Any] = {}
    errors: list[dict[str, str]] = []
    for code in codes:
        records_by_level: dict[str, list[dict[str, Any]]] = {}
        raw_5m = store.fetch_bars(code, FREQ_5M, begin=since)
        if raw_5m:
            qc = check_minute_bars(raw_5m, FREQ_5M)
            if qc["issues"]:
                quality_summary[code] = {
                    "valid": qc["valid"], "missing_slots": qc["missing_slots"],
                    "issues": qc["issues"][:5],
                }
        for level in analyze_levels:
            if level == FREQ_5M:
                records_by_level[level] = raw_5m
            else:
                records_by_level[level] = store.fetch_bars(code, level, begin=since)
        # 日K作为最高优先级级别；由调用方在 daily 扫描中已覆盖，这里只补分钟。
        try:
            result = analyze_multi_level(
                code, records_by_level, params, analyzer=analyzer
            )
            envelopes.extend(result["signals"])
            for lv, err in result["level_errors"].items():
                errors.append({"code": code, "level": lv, "error": err})
        except Exception as exc:  # 单标的失败隔离
            errors.append({"code": code, "level": "*",
                           "error": f"{type(exc).__name__}: {exc}"})

    status_counts = {"active": 0, "filtered": 0, "invalidated": 0}
    for env in envelopes:
        status_counts[env.get("status", "active")] = (
            status_counts.get(env.get("status", "active"), 0) + 1
        )

    return {
        "status": "ok",
        "levels": levels,
        "aggregate_targets": aggregate_targets,
        "analyze_levels": analyze_levels,
        "codes_scanned": len(codes),
        "aggregate": agg_stats,
        "envelopes": envelopes,
        "status_counts": status_counts,
        "quality": quality_summary,
        "errors": errors[:100],
    }


# --------------------------------------------------------------------------- #
# 交易日闸门
# --------------------------------------------------------------------------- #

def _evaluate_trading_calendar(
    config: dict[str, Any],
    run_date: str,
    *,
    force: bool = False,
) -> tuple[dict[str, Any], Optional[TradingCalendar]]:
    """评估夜间任务是否应跳过；显式手动开关优先于所有日历规则。"""
    night_cfg = config.get("nightly", {}) or {}
    holiday_cfg = config.get("holidays", {}) or {}
    gate_enabled = bool(night_cfg.get("skip_non_trading_days", True))
    info: dict[str, Any] = {
        "enabled": gate_enabled,
        "forced": bool(force),
        "calendar_source": None,
        "warnings": [],
        "decision": None,
    }

    if not gate_enabled:
        info["decision"] = {
            "is_trading_day": True,
            "reason": "calendar_gate_disabled",
            "date": run_date,
        }
        return info, None

    if force:
        info["decision"] = {
            "is_trading_day": True,
            "reason": "manual_force",
            "date": run_date,
        }
        return info, None

    on_error = str(
        holiday_cfg.get("on_error")
        or night_cfg.get("calendar_on_error")
        or "fail_closed"
    ).strip().lower()
    warn_run = on_error in {
        "warn", "warn_run", "warn_and_run", "allow", "continue", "run",
    }
    strict = not warn_run

    try:
        calendar = load_trading_calendar(config, strict=strict)
    except CalendarConfigError as exc:
        info.update({
            "calendar_source": "unavailable",
            "load_error": str(exc),
            "warnings": [str(exc)],
            "decision": {
                "is_trading_day": False,
                "reason": "calendar_unavailable",
                "date": run_date,
                "error": str(exc),
            },
        })
        return info, None

    decision = calendar.decide(run_date)
    info.update({
        "calendar_source": calendar.source,
        "source_path": str(calendar.source_path) if calendar.source_path else None,
        "loaded_at": calendar.loaded_at,
        "warnings": list(calendar.warnings),
        "load_error": calendar.load_error,
        "holiday_count": len(calendar.holidays),
        "workday_count": len(calendar.workdays),
        "weekend_closed": calendar.weekend_closed,
        "decision": decision,
    })
    return info, calendar


def _write_skip_artifact(
    out_dir: Path,
    summary: dict[str, Any],
) -> tuple[Path, Path]:
    """写入明确标注 skipped 的机器可读结果；不生成扫描日报/信号产物。"""
    skip_path = out_dir / f"nightly_{summary['run_date']}.skipped.json"
    _write_json(skip_path, summary)
    manifest = write_artifacts_manifest(
        out_dir,
        {
            "run_date": summary["run_date"],
            "run_id": summary.get("run_id"),
            "status": STATUS_SKIPPED,
            "generated_at": summary.get("finished_at"),
            "skip_reason": summary.get("skip_reason"),
            "artifacts": {
                "skip_json": file_entry(skip_path),
            },
        },
    )
    return skip_path, manifest


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #

def run_nightly(
    config: dict[str, Any],
    *,
    provider: Optional[Any] = None,
    minute_store: Optional[MinuteStore] = None,
    analyzer: Optional[Any] = None,
    run_date: Optional[str] = None,
    dry_run: bool = False,
    fetch_command: Optional[str] = None,
    ignore_trading_calendar: bool = False,
) -> dict[str, Any]:
    """执行一次夜间任务。返回汇总 dict（含产物路径与状态）。

    运行状态（锁/心跳/僵尸接管/失败摘要/产物清单）持久化到
    ``nightly.run_state_file`` 同目录的 ``nightly.lock`` 与 ``runs/`` 下；
    数据缺失只显式标注，不补造行情。
    """
    started = time.perf_counter()
    now = _now()
    run_date = run_date or now.date().isoformat()
    night_cfg = config.get("nightly", {}) or {}

    report_root = Path(config["report"]["out_dir"]).expanduser()
    out_dir = report_root / night_cfg.get("out_subdir", "nightly") / run_date
    out_dir.mkdir(parents=True, exist_ok=True)

    state_file = Path(
        night_cfg.get("run_state_file")
        or (report_root / "nightly" / "run_state.json")
    ).expanduser()
    run_store = NightlyRunStore(
        state_file.parent,
        stale_seconds=float(night_cfg.get("stale_run_seconds", 2 * 3600)),
    )
    try:
        run_record = run_store.acquire(run_date, trigger="nightly")
    except RunLocked as locked:
        return {
            "status": "skipped",
            "reason": str(locked),
            "holder": locked.holder,
            "run_date": run_date,
        }

    summary: dict[str, Any] = {
        "run_id": run_record["run_id"],
        "rerun_of": run_record.get("rerun_of"),
        "takeover_of": run_record.get("takeover_of"),
        "run_date": run_date,
        "started_at": run_record["started_at"],
        "generated_at": now.isoformat(timespec="seconds"),
        "dry_run": bool(dry_run),
        "config": {
            "period": config.get("period"),
            "levels": night_cfg.get("levels"),
            "pool_external": (config.get("pool", {}) or {}).get("external_list_file"),
        },
        "files": {},
    }

    try:
        # 0) 交易日闸门：非交易日只记录 skipped 心跳/结果，不抓取、不扫描、不生成信号日报。
        run_store.heartbeat("trading_calendar")
        calendar_info, _calendar = _evaluate_trading_calendar(
            config, run_date, force=ignore_trading_calendar
        )
        summary["calendar"] = calendar_info
        decision = calendar_info.get("decision") or {}
        if calendar_info.get("enabled") and not decision.get("is_trading_day", True):
            skip_reason = str(decision.get("reason") or "non_trading_day")
            finished_at = now.isoformat(timespec="seconds")
            counts = {
                "skipped": 1,
                "daily_buy": 0,
                "daily_sell": 0,
                "daily_watch": 0,
                "daily_errors": 0,
                "minute_active": 0,
                "minute_filtered": 0,
                "minute_invalidated": 0,
                "errors": 0,
                "csv_rows": 0,
            }
            skip_summary = {
                **summary,
                "status": STATUS_SKIPPED,
                "skipped": True,
                "skip_reason": skip_reason,
                "finished_at": finished_at,
                "elapsed_seconds": round(time.perf_counter() - started, 2),
                "counts": counts,
                "data_update": {
                    "status": "skipped",
                    "reason": "trading_calendar_gate",
                },
                "freshness": None,
                "files": {},
                "notify": {
                    "webhook": "skipped",
                    "reason": skip_reason,
                    "new_signals": 0,
                },
            }
            skip_path, manifest_path = _write_skip_artifact(out_dir, skip_summary)
            skip_summary["files"] = {
                "skip_json": str(skip_path),
                "artifacts_manifest": str(manifest_path),
            }
            run_store.finish(
                STATUS_SKIPPED,
                counts=counts,
                files=skip_summary["files"],
                notify=skip_summary["notify"],
                elapsed_seconds=skip_summary["elapsed_seconds"],
                extra={
                    "skip_reason": skip_reason,
                    "calendar": calendar_info,
                    "finished_at": finished_at,
                },
            )
            logger.info(
                "nightly run skipped date=%s reason=%s source=%s",
                run_date,
                skip_reason,
                calendar_info.get("calendar_source"),
            )
            _record_nightly_app_log(
                config,
                level="INFO",
                message=f"夜间任务跳过：{skip_reason}",
                summary=skip_summary,
            )
            return skip_summary

        # 1) 数据更新（可选，失败不中断）
        command = fetch_command if fetch_command is not None else night_cfg.get("fetch_command", "")
        fetch_result = _run_fetch_command(
            command or "",
            str(Path(__file__).resolve().parents[2]),
            int(night_cfg.get("fetch_timeout_seconds", 3600)),
        )
        summary["data_update"] = fetch_result
        run_store.heartbeat("data_update")

        # 2) 数据新鲜度 + 质量报告（SQLite 不可用也会落 unavailable 报告）
        data_cfg = config.get("data", {}) or {}
        sqlite_path = data_cfg.get("sqlite_path")
        sqlite_provider: Optional[SqliteKlineProvider] = None
        if sqlite_path and Path(sqlite_path).expanduser().exists():
            sqlite_provider = SqliteKlineProvider(sqlite_path)
        latest_daily = sqlite_provider.latest_trade_date("10") if sqlite_provider else None
        holidays = (config.get("holidays", {}) or {}).get("dates") or []
        workdays = (config.get("holidays", {}) or {}).get("workdays") or []
        summary["freshness"] = freshness_status(latest_daily, run_date, set(holidays))

        wind_state_path = (
            night_cfg.get("wind_fetch_state") or data_cfg.get("wind_fetch_state")
        )
        try:
            coverage = build_coverage_report(
                sqlite_path,
                today=run_date,
                holidays=holidays,
                workdays=workdays,
                wind_state_path=wind_state_path,
            )
        except Exception as exc:  # noqa: BLE001 - 质量报告本身不得拖垮扫描
            coverage = {
                "status": "unavailable",
                "summary": {"status": "unavailable"},
                "reasons": [f"coverage_build_failed: {type(exc).__name__}: {exc}"],
                "data_version": None,
            }
        quality_path = out_dir / "data_quality.json"
        _write_json(quality_path, coverage)
        summary["data_quality"] = {
            "status": coverage.get("status"),
            "summary": coverage.get("summary"),
            "reasons": (coverage.get("reasons") or [])[:20],
            "generated_at": coverage.get("generated_at"),
        }
        summary["data_version"] = coverage.get("data_version")
        run_store.heartbeat("data_quality")

        # 3) 日 K 扫描（复用既有流水线；推送由本函数幂等控制）
        # 延迟导入避免 CLI 模块循环依赖。
        from ..cli import run_scan, _default_provider

        scan_config = json.loads(json.dumps(config, ensure_ascii=False))
        scan_config["report"]["out_dir"] = str(out_dir)
        scan_config["notify"]["mode"] = "file"  # 夜间统一去重后推送
        scan_provider = provider or (
            sqlite_provider if sqlite_provider is not None else _default_provider(scan_config)
        )

        daily_result = run_scan(
            scan_config,
            provider=scan_provider,
            analyzer=analyzer,
            report_mode="scan",
            tracking_enabled=not dry_run,
        )
        daily_report = daily_result["report"]
        daily_rows: list[dict[str, Any]] = []
        for section in ("buy_candidates", "sell_candidates"):
            block = daily_report.get(section, {}) or {}
            for rows in block.values():
                daily_rows.extend(_candidate_row(r, "10") for r in rows)
        for row in daily_report.get("watchlist", []) or []:
            daily_rows.append(_candidate_row(row, "10"))
        run_store.heartbeat("daily_scan")

        # 4) 分钟级别
        levels = list(night_cfg.get("levels") or MINUTE_LEVELS)
        if minute_store is None:
            minute_db = night_cfg.get("minute_db") or sqlite_path
            writable = bool(night_cfg.get("minute_writable", False))
            db_path = Path(minute_db).expanduser() if minute_db else None
            # 只读模式要求库已存在；可写模式允许自动建库（父目录需存在）。
            if db_path and (writable or db_path.exists()):
                minute_store = MinuteStore(db_path, read_only=not writable)
        pool = list(daily_result.get("pool", []))
        minute_result = scan_minute_levels(
            scan_config, pool, minute_store, levels, run_date,
            scan_config.get("engine", {}), analyzer=analyzer,
        )
        summary["minute_scan"] = {
            k: v for k, v in minute_result.items()
            if k not in ("envelopes", "quality", "errors")
        }
        summary["minute_scan"]["quality_codes"] = len(minute_result.get("quality", {}))
        summary["minute_scan"]["error_count"] = len(minute_result.get("errors", []))
        run_store.heartbeat("minute_scan")

        # 5) 分钟信号台账（仅活跃信号；filtered/invalidated 留档不进台账）
        envelopes = minute_result.get("envelopes", [])
        active_envs = [e for e in envelopes if e.get("status") == "active"]
        if not dry_run and active_envs:
            ledger = SignalLedger(
                scan_config["tracking"]["ledger_file"],
                enabled=bool(scan_config.get("tracking", {}).get("enabled", True)),
            )
            for level in levels:
                level_envs = [e for e in active_envs if e.get("level") == level]
                if level_envs:
                    ledger.record_candidates(
                        [envelope_to_candidate(e) for e in level_envs], level
                    )

        # 6) 合并 CSV 行
        csv_rows = list(daily_rows)
        csv_rows.extend(_env_row(e) for e in envelopes)
        csv_path = out_dir / f"nightly_{run_date}.csv"
        _write_csv(csv_path, csv_rows)

        # 7) 计数
        counts = {
            "daily_buy": sum(
                len(v) for v in daily_report.get("buy_candidates", {}).values()
            ),
            "daily_sell": sum(
                len(v) for v in daily_report.get("sell_candidates", {}).values()
            ),
            "daily_watch": len(daily_report.get("watchlist", [])),
            "daily_errors": len(daily_report.get("errors", [])),
            "minute_active": minute_result.get("status_counts", {}).get("active", 0),
            "minute_filtered": minute_result.get("status_counts", {}).get("filtered", 0),
            "minute_invalidated": minute_result.get("status_counts", {}).get("invalidated", 0),
            "errors": len(daily_report.get("errors", [])) + minute_result.get("error_count", 0),
            "csv_rows": len(csv_rows),
        }
        summary["counts"] = counts

        # 8) JSON 产物（完整信号 + 日K报告摘要）
        manifest = {
            **summary,
            "daily_report": {
                "window": daily_report.get("window"),
                "buy_candidates": daily_report.get("buy_candidates"),
                "sell_candidates": daily_report.get("sell_candidates"),
                "watchlist": daily_report.get("watchlist"),
                "errors": daily_report.get("errors", [])[:100],
            },
            "minute_signals": envelopes,
            "minute_quality": minute_result.get("quality", {}),
            "minute_errors": minute_result.get("errors", []),
            "files": {
                "daily_json": daily_result["written"].get("json"),
                "daily_md": daily_result["written"].get("markdown"),
                "daily_html": daily_result["written"].get("html"),
                "csv": str(csv_path),
            },
            "disclaimer": DISCLAIMER,
        }
        json_path = out_dir / f"nightly_{run_date}.json"
        _write_json(json_path, manifest)

        html_path = out_dir / f"nightly_{run_date}.html"
        html_path.write_text(
            _render_html(summary, csv_rows), encoding="utf-8"
        )
        summary["files"] = {
            "json": str(json_path), "html": str(html_path), "csv": str(csv_path),
            "data_quality": str(quality_path),
            **manifest["files"],
        }

        # 运行状态：数据质量降级/存在隔离错误 -> partial（仍正常产出）
        run_status = "success"
        if summary.get("data_quality", {}).get("status") != "ok":
            run_status = "partial"
        if counts.get("errors"):
            run_status = "partial"
        summary["status"] = run_status
        summary["finished_at"] = now.isoformat(timespec="seconds")

        # 产物清单：绝对路径、大小、sha256（缺失文件显式 exists=false）
        artifact_paths = {
            "report_json": summary["files"].get("json"),
            "report_html": summary["files"].get("html"),
            "report_csv": summary["files"].get("csv"),
            "data_quality": summary["files"].get("data_quality"),
            "daily_json": summary["files"].get("daily_json"),
            "daily_md": summary["files"].get("daily_md"),
            "daily_html": summary["files"].get("daily_html"),
        }
        artifact_paths = {k: v for k, v in artifact_paths.items() if v}
        artifact_entries = {
            name: file_entry(path) for name, path in artifact_paths.items()
        }
        artifacts_manifest = {
            "run_date": run_date,
            "run_id": summary["run_id"],
            "status": run_status,
            "generated_at": summary["generated_at"],
            "artifacts": artifact_entries,
        }
        artifacts_manifest_path = write_artifacts_manifest(
            out_dir, artifacts_manifest
        )
        summary["files"]["artifacts_manifest"] = str(artifacts_manifest_path)

        # 9) 幂等推送（同一交易日新指纹才推 webhook；失败重试且不记已推）
        state = _load_json(state_file, {"pushed": {}})
        pushed_day = state.setdefault("pushed", {}).setdefault(run_date, [])
        pushed_set = set(pushed_day)
        new_fps = [_fingerprint(e) for e in active_envs]
        new_daily_fps = [
            f"{r['code']}|10|{r['kind']}|{r['signal_dt']}" for r in daily_rows
        ]
        new_fps_all = [f for f in new_fps + new_daily_fps if f not in pushed_set]
        webhook_url = (config.get("notify", {}) or {}).get("webhook_url")
        delivery_info: dict[str, Any]
        if webhook_url and new_fps_all and not dry_run:
            payload = {
                "run_date": run_date, "counts": counts,
                "freshness": summary["freshness"],
                "data_quality": summary.get("data_quality"),
                "data_update_status": fetch_result.get("status"),
                "new_signal_count": len(new_fps_all),
                "files": summary["files"],
            }

            def _poster(url: str, body: dict[str, Any], timeout: float) -> tuple[bool, str]:
                # 保留模块级 _post_webhook 以便既有测试/定制替换
                ok = _post_webhook(url, body, timeout=timeout)
                return ok, "ok" if ok else "post_failed"

            delivery = WebhookDelivery(
                webhook_url,
                state_dir=state_file.parent,
                max_attempts=int(night_cfg.get("webhook_max_attempts", 3)),
                backoff=tuple(night_cfg.get("webhook_backoff", [0.5, 1.0, 2.0])),
                poster=_poster,
            )
            delivery_info = delivery.deliver(payload, run_date=run_date)
            if delivery_info.get("status") in ("delivered", "skipped_duplicate"):
                pushed_day.extend(new_fps_all)
                state["last_run_date"] = run_date
                _write_json(state_file, state)
                summary["notify"] = {
                    "webhook": "sent",
                    "new_signals": len(new_fps_all),
                    "attempts": delivery_info.get("attempts"),
                    "fingerprint": delivery_info.get("fingerprint"),
                }
            else:
                summary["notify"] = {
                    "webhook": "failed",
                    "new_signals": len(new_fps_all),
                    "attempts": delivery_info.get("attempts"),
                    "last_error": delivery_info.get("last_error"),
                    "fingerprint": delivery_info.get("fingerprint"),
                }
        else:
            reason = (
                "dry_run" if dry_run
                else "无新信号指纹" if not new_fps_all
                else "未配置 webhook"
            )
            delivery_info = {
                "status": "skipped", "reason": reason,
                "new_signals": len(new_fps_all),
            }
            summary["notify"] = {
                "webhook": "skipped", "reason": reason,
                "new_signals": len(new_fps_all),
            }
            if not dry_run:
                state["last_run_date"] = run_date
                _write_json(state_file, state)

        # 10) 本地通知 manifest；附件无可用渠道时显式 skipped，不声称上传完成
        try:
            notify_manifest = build_manifest(
                run_date=run_date,
                status=run_status,
                summary=counts,
                started_at=summary.get("started_at"),
                finished_at=summary.get("finished_at"),
                data_version=summary.get("data_version"),
                freshness=summary.get("freshness"),
                data_quality=summary.get("data_quality"),
                artifacts=artifact_paths,
                ledger_path=scan_config["tracking"]["ledger_file"],
                idempotency_key=f"nightly:{run_date}",
                delivery={
                    "local_manifest": {"status": "written"},
                    "webhook": delivery_info,
                    "attachments": attachment_status(artifact_entries),
                },
            )
            notify_path = write_manifest(out_dir, notify_manifest)
            summary["files"]["notification_manifest"] = str(notify_path)
            summary["notify"]["manifest"] = str(notify_path)
        except Exception as exc:  # noqa: BLE001 - 清单失败不影响主产物
            summary["notify"]["manifest_error"] = (
                f"{type(exc).__name__}: {exc}"
            )

        summary["elapsed_seconds"] = round(time.perf_counter() - started, 2)
        try:
            summary["max_rss_mb"] = round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
            )
        except Exception:  # noqa: BLE001
            pass
        if run_status == "partial":
            alert_delivery = _deliver_nightly_alert(
                config,
                state_dir=state_file.parent,
                run_date=run_date,
                run_id=summary.get("run_id"),
                status=run_status,
                summary=summary,
                dry_run=bool(dry_run),
            )
            summary["alert"] = alert_delivery
            if isinstance(summary.get("notify"), dict):
                summary["notify"]["alert"] = alert_delivery
        run_store.finish(
            run_status,
            counts=counts,
            files=summary["files"],
            data_quality=summary.get("data_quality"),
            data_version=summary.get("data_version"),
            freshness=summary.get("freshness"),
            notify=summary.get("notify"),
            elapsed_seconds=summary["elapsed_seconds"],
        )
        logger.info("nightly run finished status=%s date=%s counts=%s",
                    run_status, run_date, counts)
        _record_nightly_app_log(
            config,
            level="WARNING" if run_status == "partial" else "INFO",
            message=(f"夜间任务{run_status}："
                     f"{counts.get('errors', 0)} 个错误，"
                     f"数据质量={summary.get('data_quality', {}).get('status')}"),
            summary=summary,
        )
        return summary

    except Exception as exc:  # noqa: BLE001 - 失败落盘并以 failed 状态返回
        error_summary = (
            f"{type(exc).__name__}: {exc}\n"
            f"{traceback.format_exc()[-1500:]}"
        )
        summary["status"] = "failed"
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["error_summary"] = error_summary
        summary["finished_at"] = now.isoformat(timespec="seconds")
        try:
            error_path = out_dir / f"nightly_{run_date}.error.json"
            _write_json(error_path, {
                "run_date": run_date,
                "run_id": summary.get("run_id"),
                "status": "failed",
                "error_summary": error_summary,
                "generated_at": summary["finished_at"],
            })
            summary["files"]["error_json"] = str(error_path)
        except Exception:  # noqa: BLE001
            pass
        alert_delivery = _deliver_nightly_alert(
            config,
            state_dir=state_file.parent,
            run_date=run_date,
            run_id=summary.get("run_id"),
            status="failed",
            summary=summary,
            error=error_summary,
            dry_run=bool(dry_run),
        )
        summary["alert"] = alert_delivery
        if isinstance(summary.get("notify"), dict):
            summary["notify"]["alert"] = alert_delivery
        try:
            run_store.fail(
                error_summary,
                counts=summary.get("counts"),
                files=summary.get("files"),
                data_quality=summary.get("data_quality"),
                data_version=summary.get("data_version"),
                freshness=summary.get("freshness"),
                notify=summary.get("notify"),
            )
        except Exception:  # noqa: BLE001
            pass
        logger.error("nightly run failed date=%s run=%s: %s",
                     run_date, summary.get("run_id"), exc, exc_info=True)
        _record_nightly_app_log(
            config,
            level="ERROR",
            message=f"夜间任务失败：{summary.get('error') or exc}",
            summary=summary,
            error=error_summary,
        )
        return summary

    finally:
        run_store.release()
        if minute_store is not None:
            minute_store.close()


def aggregate_minutes_cli(
    db_path: str | Path,
    codes: Optional[list[str]] = None,
    since: Optional[str] = None,
    targets: Optional[list[str]] = None,
) -> dict[str, Any]:
    """供 ``aggregate-minutes`` CLI 调用：5m -> 15/30/60m 并回写。"""
    targets = targets or list(TARGET_FREQS.keys())
    with MinuteStore(db_path) as store:
        if codes:
            pool = codes
        else:
            pool = store.codes("5m")
        return aggregate_minutes_to_store(store, pool, targets, since)
