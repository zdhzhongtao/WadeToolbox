"""模拟盘任务服务：创建、运行、暂停/停止/续跑、幂等落库、清理审计。

设计要点
---------
* 所有业务表写入在单个 SQLite 事务内完成；订单/成交/资金/权益/持仓均使用
  确定性主键与 ``idempotency_key`` 唯一约束，重复运行同一窗口不会重复成交或记账。
* ``job_runs.trade_date`` 作为逐日引擎的窗口级 checkpoint（水位）；
  ``last_run_id`` 记录最近一次运行。
* 默认运行链路为 ``engine_name="daily"`` 的逐日状态机（``daily.py``）：按交易日
  推进，每交易日单事务提交；崩溃后续跑从水位之后增量处理，并从
  orders/fills/positions/cash_ledger 重建现金、持仓、可卖/冻结数量与未决挂单，
  确定性幂等键保证重复运行/崩溃重跑不重复成交或记账。
* ``engine_name="strict"`` 仅保留第一阶段批量窗口重放适配器
  （``strategy_lab/adapter.py``）：它不做逐日挂单/可卖数量状态恢复，续跑语义是
  “从 checkpoint 重算已配置窗口 + 幂等去重”。API/CLI 必须显式标注其用途，
  不得让用户误以为它等同于逐日恢复。
* 清理默认软删除（``paper_jobs.deleted_at``）；物理删除必须显式二次确认，
  且只删除指定 job 的派生数据，写 ``cleanup_audit``，并在连接层拒绝行情库。
"""

from __future__ import annotations

import json
import logging
import resource
import sqlite3
import threading
import time
import uuid
from datetime import date as dt_date
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from ..strategy_lab.adapter import BacktestRequest, run_backtest
from ..notify.webhook import WebhookDelivery
from . import db as db_mod
from .daily import DATA_NOTICES, DailyPaperEngine, signal_event_id
from .market import (
    CodeFilteredDayStream,
    DAILY_PERIOD,
    WIND_ADJUSTMENT,
    DataFrameDayStream,
    resolve_market_db,
)
from .fit import catalog_summary as fit_catalog_summary
from .fit import score_panel
from .reports import build_reports, job_metrics, metrics_json
from .signals import IncrementalMaCrossSignals
from .strategies import (
    STRATEGY_CATALOG,
    RollingStrategySignals,
    canonical_strategy_name,
    catalog_entry,
    generate_strategy_events,
    normalize_params,
    params_fingerprint,
    strategy_version_id,
)
from .synthetic import ma_cross_events, normalize_code

_NS = uuid.UUID("1b5c7a9e-3f2d-4a6b-8c1e-9d0f2a4b6c8d")
logger = logging.getLogger("chanlunascan.paper")
STRATEGY_ID = "strat_strict_lab"
STRATEGY_VERSION = 1

DEFAULT_COSTS = {
    "buy_commission": 0.00025,
    "sell_commission": 0.00025,
    "stamp_sell": 0.0005,
    "slippage": 0.0005,
    "min_commission": 5.0,
}
DEFAULT_LIQUIDITY = {
    "amount_window": 20,
    "min_amount": 20_000_000,
    "max_turnover": 30.0,
    "use_volume_proxy": True,
    "require_liquidity": True,
}
DEFAULT_RISK = {
    "stop_loss": None,
    "take_profit": None,
    "trailing_pct": None,
    "max_hold_bars": None,
}
# 预览时统计的子表（含 job_runs）。
_CHILD_TABLES = [
    "cash_ledger", "fills", "orders", "equity_snapshots", "positions",
    "signal_events", "job_parameters", "job_universe", "job_runs",
]
# 物理删除时按外键依赖顺序清理的派生表。job_runs 按 schema 约定保留为系统审计
# （paper_jobs 删除时其 job_id 由 ON DELETE SET NULL 置空），不在这里 DELETE。
_HARD_DELETE_TABLES = [
    "cash_ledger", "fills", "orders", "equity_snapshots", "positions",
    "signal_events", "job_parameters", "job_universe",
]

# 网页端动态查询白名单：表名、日期列、代码列、可精确过滤列。
RECORD_TABLES: dict[str, dict[str, Optional[str]]] = {
    "orders": {
        "date_col": "intended_date", "code_col": "wind_code",
        "exact_cols": "side,status",
    },
    "fills": {
        "date_col": "fill_date", "code_col": "wind_code",
        "exact_cols": "",
    },
    "cash_ledger": {
        "date_col": "trade_date", "code_col": None,
        "exact_cols": "change_type",
    },
    "signal_events": {
        "date_col": "signal_date", "code_col": "wind_code",
        "exact_cols": "direction,kind,confirmed,executable",
    },
    "equity_snapshots": {
        "date_col": "trade_date", "code_col": None,
        "exact_cols": "",
    },
    "positions": {
        "date_col": "last_update_date", "code_col": "wind_code",
        "exact_cols": "",
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _uid(prefix: str, key: str) -> str:
    return f"{prefix}_{uuid.uuid5(_NS, key).hex}"


class PaperAppLogHandler(logging.Handler):
    """把 ``chanlunascan`` 标准日志双写到业务库 ``app_logs``。

    独立 SQLite 连接避免在 PaperService 外层事务提交前嵌套写入；emit 自身
    异常只走 logging.Handler.handleError，不递归写库。
    """

    _installed: dict[str, "PaperAppLogHandler"] = {}
    _install_lock = threading.Lock()

    def __init__(self, db_path: str | Path, component: str = "paper"):
        super().__init__(level=logging.INFO)
        self.db_path = Path(db_path)
        self.component = component
        self._con: Optional[sqlite3.Connection] = None
        self._context = threading.local()

    @classmethod
    def install(cls, db_path: str | Path, component: str = "paper") -> "PaperAppLogHandler":
        key = str(Path(db_path).expanduser().resolve())
        with cls._install_lock:
            existing = cls._installed.get(key)
            if existing is not None:
                return existing
            handler = cls(key, component)
            logger = logging.getLogger("chanlunascan")
            logger.addHandler(handler)
            if logger.level == logging.NOTSET:
                logger.setLevel(logging.INFO)
            cls._installed[key] = handler
            return handler

    def set_context(self, *, job_id: Optional[str] = None,
                    run_id: Optional[str] = None) -> None:
        self._context.job_id = job_id
        self._context.run_id = run_id

    def clear_context(self) -> None:
        self._context.job_id = None
        self._context.run_id = None

    def _connection(self) -> sqlite3.Connection:
        if self._con is None:
            self._con = sqlite3.connect(str(self.db_path), timeout=30)
            self._con.row_factory = sqlite3.Row
        return self._con

    def emit(self, record: logging.LogRecord) -> None:
        try:
            con = self._connection()
            ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
            log_id = f"log_{uuid.uuid4().hex}"
            details = {
                "logger": record.name,
                "module": record.module,
                "function": record.funcName,
                "line": record.lineno,
            }
            if record.exc_info:
                details["exception"] = self.format(record)
            con.execute(
                """
                INSERT INTO app_logs(id,created_at,level,component,event_type,
                    job_id,run_id,message,details_json)
                VALUES(?,?,?,?,?,?,?,?,?)
                """,
                (
                    log_id, ts, record.levelname, self.component,
                    getattr(record, "event_type", None),
                    getattr(self._context, "job_id", None),
                    getattr(self._context, "run_id", None),
                    record.getMessage()[:4000],
                    json.dumps(details, ensure_ascii=False),
                ),
            )
            con.commit()
        except Exception:  # noqa: BLE001 - 日志旁路不能影响业务主流程
            self.handleError(record)


class PaperService:
    """模拟盘任务服务。一个实例对应一个运行时 SQLite 库。"""

    def __init__(self, db_path: Optional[str | Path] = None,
                 *, report_dir: Optional[str | Path] = None,
                 operator: str = "local",
                 alert_webhook_url: Optional[str] = None,
                 alert_on: str = "failure",
                 notify_state_dir: Optional[str | Path] = None,
                 webhook_poster: Optional[Any] = None,
                 webhook_delivery: Optional[WebhookDelivery] = None):
        self.db_path = Path(db_mod.resolve_db_path(db_path))
        self.report_dir = Path(report_dir) if report_dir else self.db_path.parent / "reports"
        self.operator = operator
        self.alert_webhook_url = (alert_webhook_url or "").strip()
        normalized_alert_on = (alert_on or "failure").strip().lower()
        self.alert_on = normalized_alert_on if normalized_alert_on in {
            "failure", "all", "none"
        } else "failure"
        self.notify_state_dir = (
            Path(notify_state_dir) if notify_state_dir
            else self.db_path.parent / "notify"
        )
        self._webhook_poster = webhook_poster
        self._webhook_delivery = webhook_delivery
        self.con = db_mod.connect(self.db_path)
        self.log_handler = PaperAppLogHandler.install(self.db_path, component="paper")

    # ------------------------------------------------------------------ #
    # 基础查询
    # ------------------------------------------------------------------ #

    def _job_or_raise(self, job_id: str) -> sqlite3.Row:
        row = self.con.execute(
            "SELECT * FROM paper_jobs WHERE id=? AND deleted_at IS NULL",
            (job_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"任务不存在或已删除：{job_id}")
        return row

    def list_jobs(self, include_deleted: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM paper_jobs"
        if not include_deleted:
            sql += " WHERE deleted_at IS NULL"
        sql += " ORDER BY created_at DESC"
        rows = self.con.execute(sql).fetchall()
        jobs = []
        for r in rows:
            d = dict(r)
            d["counts"] = self._job_counts(r["id"])
            d["universe"] = [u["wind_code"] for u in self.con.execute(
                "SELECT wind_code FROM job_universe WHERE job_id=? ORDER BY wind_code",
                (r["id"],))]
            jobs.append(d)
        return jobs

    def overview(self, limit: int = 10) -> dict[str, Any]:
        """聚合最近任务、运行耗时、错误、成交/拒单和任务级数据质量。"""
        limit = max(1, min(int(limit or 10), 50))
        rows = self.con.execute(
            """
            SELECT j.id, j.name, j.status AS job_status, j.updated_at,
                   j.last_trade_date, j.initial_cash,
                   r.status AS run_status, r.started_at AS run_started_at,
                   r.finished_at AS run_finished_at,
                   r.trade_date AS run_trade_date,
                   r.duration_seconds, r.peak_rss_mb, r.rows_per_second,
                   r.processed_codes, r.success_count, r.failed_count,
                   r.error_summary, r.metrics_json
            FROM paper_jobs j
            LEFT JOIN job_runs r ON r.id = (
                SELECT id FROM job_runs
                WHERE job_id = j.id
                ORDER BY started_at DESC, id DESC
                LIMIT 1
            )
            WHERE j.deleted_at IS NULL
            ORDER BY j.updated_at DESC, j.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        jobs: list[dict[str, Any]] = []
        status_counts: dict[str, int] = {}
        run_status_counts: dict[str, int] = {}
        errors: list[dict[str, Any]] = []
        durations: list[float] = []
        total_fills = 0
        total_rejects = 0
        latest_data_quality: dict[str, Any] = {}

        for row in rows:
            item = dict(row)
            counts = self._job_counts(item["id"])
            item["counts"] = counts
            total_fills += int(counts.get("fills") or 0)
            total_rejects += int(counts.get("rejected") or 0)
            status_counts[item["job_status"]] = status_counts.get(item["job_status"], 0) + 1
            if item.get("run_status"):
                run_status_counts[item["run_status"]] = (
                    run_status_counts.get(item["run_status"], 0) + 1
                )
            if item.get("duration_seconds") is not None:
                durations.append(float(item["duration_seconds"]))
            metrics = {}
            if item.get("metrics_json"):
                try:
                    metrics = json.loads(item["metrics_json"])
                except (TypeError, json.JSONDecodeError):
                    metrics = {}
            item["metrics"] = {
                "data_quality": metrics.get("data_quality") or {},
                "performance": metrics.get("performance") or {},
                "counts": metrics.get("counts") or {},
            }
            dq = metrics.get("data_quality") or {}
            if dq and not latest_data_quality:
                latest_data_quality = dq
            if item.get("error_summary"):
                errors.append({
                    "job_id": item["id"],
                    "job_name": item["name"],
                    "status": item.get("run_status") or item.get("job_status"),
                    "finished_at": item.get("run_finished_at"),
                    "error": str(item["error_summary"])[:500],
                })
            jobs.append(item)

        avg_duration = round(sum(durations) / len(durations), 3) if durations else None
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "job_count": len(jobs),
            "status_counts": status_counts,
            "run_status_counts": run_status_counts,
            "total_fills": total_fills,
            "total_rejects": total_rejects,
            "average_duration_seconds": avg_duration,
            "max_duration_seconds": round(max(durations), 3) if durations else None,
            "failed_runs": errors[:10],
            "latest_data_quality": latest_data_quality,
            "jobs": jobs,
        }

    def strategy_leaderboard(self, limit: int = 20) -> list[dict[str, Any]]:
        """按不可变策略版本聚合模拟盘表现，供后台做策略横向比较。

        只统计已完成且样本不少于 20 个交易日的任务；排序默认用 Sharpe，
        同时保留收益、回撤、胜率、成交数和最佳单任务。结果是历史研究统计，
        不构成收益承诺或自动下单建议。
        """
        rows = self.con.execute(
            """
            SELECT j.id AS job_id, j.name AS job_name, j.status,
                   j.strategy_version_id, j.initial_cash, j.created_at,
                   sv.version AS strategy_version, sv.params_json AS params_json,
                   s.name AS strategy_name, s.title AS strategy_title
            FROM paper_jobs j
            LEFT JOIN strategy_versions sv ON sv.id = j.strategy_version_id
            LEFT JOIN strategies s ON s.id = sv.strategy_id
            WHERE j.deleted_at IS NULL
            ORDER BY j.created_at DESC
            """
        ).fetchall()
        groups: dict[str, dict[str, Any]] = {}
        for row in rows:
            job = dict(row)
            metrics = job_metrics(self.con, job["job_id"])
            eligible = (
                job["status"] == "completed"
                and int(metrics.get("trading_days") or 0) >= 20
                and int(metrics.get("fills") or 0) > 0
            )
            key = job["strategy_version_id"] or "unversioned"
            group = groups.setdefault(key, {
                "strategy_version_id": key,
                "strategy_name": job.get("strategy_name") or "unknown",
                "strategy_title": job.get("strategy_title") or job.get("strategy_name") or "未命名策略",
                "strategy_version": job.get("strategy_version"),
                "params": json.loads(job.get("params_json") or "{}"),
                "job_count": 0,
                "completed_count": 0,
                "eligible_count": 0,
                "total_fills": 0,
                "returns": [],
                "drawdowns": [],
                "sharpes": [],
                "win_rates": [],
                "best_job": None,
                "jobs": [],
            })
            group["job_count"] += 1
            if job["status"] == "completed":
                group["completed_count"] += 1
            if eligible:
                group["eligible_count"] += 1
                group["total_fills"] += int(metrics.get("fills") or 0)
                group["returns"].append(float(metrics.get("total_return") or 0))
                group["drawdowns"].append(float(metrics.get("max_drawdown") or 0))
                if metrics.get("sharpe") is not None:
                    group["sharpes"].append(float(metrics["sharpe"]))
                if metrics.get("win_rate") is not None:
                    group["win_rates"].append(float(metrics["win_rate"]))
                score = float(metrics.get("sharpe") or 0.0)
                candidate = {
                    "job_id": job["job_id"], "name": job["job_name"],
                    "score": round(score, 4), **metrics,
                }
                if group["best_job"] is None or score > group["best_job"]["score"]:
                    group["best_job"] = candidate
            group["jobs"].append({
                "job_id": job["job_id"], "name": job["job_name"],
                "status": job["status"], "eligible": eligible, **metrics,
            })

        def avg(values: list[float]) -> Optional[float]:
            return round(sum(values) / len(values), 6) if values else None

        result = []
        for group in groups.values():
            if not group["eligible_count"]:
                continue
            result.append({
                "strategy_version_id": group["strategy_version_id"],
                "strategy_name": group["strategy_name"],
                "strategy_title": group["strategy_title"],
                "strategy_version": group["strategy_version"],
                "params": group["params"],
                "job_count": group["job_count"],
                "completed_count": group["completed_count"],
                "eligible_count": group["eligible_count"],
                "total_fills": group["total_fills"],
                "avg_total_return": avg(group["returns"]),
                "avg_max_drawdown": avg(group["drawdowns"]),
                "avg_sharpe": avg(group["sharpes"]),
                "avg_win_rate": avg(group["win_rates"]),
                "best_job": group["best_job"],
                "jobs": sorted(
                    group["jobs"],
                    key=lambda x: (x.get("sharpe") or 0, x.get("total_return") or 0),
                    reverse=True,
                )[:10],
            })
        result.sort(
            key=lambda x: (x["avg_sharpe"] or 0, x["avg_total_return"] or 0),
            reverse=True,
        )
        return result[:max(1, min(50, int(limit)))]

    def _job_counts(self, job_id: str) -> dict[str, int]:
        out = {}
        for table, col in [("orders", "id"), ("fills", "id"), ("positions", "id"),
                           ("cash_ledger", "id"), ("equity_snapshots", "id"),
                           ("job_runs", "id"), ("signal_events", "id")]:
            out[table] = self.con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE job_id=?", (job_id,)).fetchone()[0]
        out["rejected"] = self.con.execute(
            "SELECT COUNT(*) FROM orders WHERE job_id=? AND status='rejected'",
            (job_id,)).fetchone()[0]
        out["pending_orders"] = self.con.execute(
            "SELECT COUNT(*) FROM orders WHERE job_id=? AND status='pending'",
            (job_id,)).fetchone()[0]
        out["waiting_orders"] = self.con.execute(
            "SELECT COUNT(*) FROM orders "
            "WHERE job_id=? AND status='pending' AND last_wait_date IS NOT NULL",
            (job_id,)).fetchone()[0]
        return out

    def _daily_watermark(self, job_id: str) -> Optional[str]:
        """最近一个已提交逐日结算日；崩溃恢复只处理其后的交易日。"""
        row = self.con.execute(
            "SELECT MAX(trade_date) FROM equity_snapshots WHERE job_id=?",
            (job_id,)).fetchone()
        value = row[0] if row else None
        return str(value) if value else None

    def _supersede_stale_runs(self, job_id: str) -> None:
        """把该任务残留的 running job_runs 标记为被新运行接管。

        进程崩溃/手动重启后，旧 run 可能永远停在 running（心跳超时接管此前
        未实现）。新运行开始时做保守接管：旧 run 记 failed 并写原因，避免
        前端一直显示“运行中”；账本幂等保证不重复成交。
        """
        ts = _now()
        self.con.execute(
            "UPDATE job_runs SET status='failed',finished_at=?,"
            "error_summary='superseded_by_new_run：检测到未结束的旧运行，"
            "由新运行接管；账本以幂等键与水位恢复',heartbeat_at=? "
            "WHERE job_id=? AND status='running'",
            (ts, ts, job_id))

    def _upsert_parameter(self, job_id: str, key: str, value: Any,
                          effective_from: str = "1970-01-01") -> None:
        pid = _uid("jpar", f"{job_id}:{key}")
        self.con.execute(
            "INSERT INTO job_parameters(id,job_id,param_key,param_value,"
            "effective_from,created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET param_value=excluded.param_value,"
            "effective_from=excluded.effective_from",
            (pid, job_id, key, json.dumps(value, ensure_ascii=False),
             effective_from, _now()))

    @staticmethod
    def _coverage_from_df(df: Optional[pd.DataFrame]) -> dict[str, Any]:
        """统计代码/日期覆盖与代码内缺失交易日（停牌或数据缺口）。"""
        if df is None or df.empty or "trade_date" not in df.columns:
            return {"codes": 0, "rows": 0, "first_date": None,
                    "last_date": None, "missing_code_dates": 0,
                    "per_code_missing": {}}
        dates = sorted(df["trade_date"].astype(str).unique().tolist())
        first, last = dates[0], dates[-1]
        per_code: dict[str, dict[str, int]] = {}
        for code, g in df.groupby("wind_code"):
            seen = set(g["trade_date"].astype(str))
            span = [d for d in dates if first <= d <= last]
            missing = sum(1 for d in span if d not in seen)
            per_code[str(code)] = {
                "rows": int(len(g)), "first_date": str(g["trade_date"].min()),
                "last_date": str(g["trade_date"].max()),
                "missing_dates": missing,
            }
        missing_total = sum(v["missing_dates"] for v in per_code.values())
        return {
            "codes": int(df["wind_code"].nunique()),
            "rows": int(len(df)), "first_date": first, "last_date": last,
            "calendar_days": len(dates),
            "missing_code_dates": missing_total,
            "per_code_missing": per_code,
        }

    @staticmethod
    def _accumulate_stream_coverage(coverage: dict[str, Any],
                                   date: str, df: Optional[pd.DataFrame]) -> None:
        if df is None or df.empty or "wind_code" not in df.columns:
            return
        coverage["rows"] = int(coverage.get("rows", 0)) + len(df)
        coverage["first_date"] = min(
            [d for d in [coverage.get("first_date"), date] if d])
        coverage["last_date"] = max(
            [d for d in [coverage.get("last_date"), date] if d])
        seen = coverage.setdefault("_seen", {})
        for code in df["wind_code"].astype(str).unique():
            item = seen.setdefault(code, {"first_date": date,
                                          "last_date": date, "rows": 0})
            item["first_date"] = min(item["first_date"], date)
            item["last_date"] = max(item["last_date"], date)
            item["rows"] += int((df["wind_code"].astype(str) == code).sum())

    @staticmethod
    def _finalize_stream_coverage(coverage: dict[str, Any],
                                 dates: list[str]) -> dict[str, Any]:
        seen = coverage.pop("_seen", {})
        calendar = sorted(set(dates))
        per_code: dict[str, dict[str, int]] = {}
        missing_total = 0
        for code, item in seen.items():
            span = [d for d in calendar
                    if item["first_date"] <= d <= item["last_date"]]
            missing = len(span) - int(item["rows"])
            missing = max(0, missing)
            missing_total += missing
            per_code[code] = {
                "rows": item["rows"], "first_date": item["first_date"],
                "last_date": item["last_date"], "missing_dates": missing,
            }
        coverage.update({
            "codes": len(seen),
            "calendar_days": len(calendar),
            "missing_code_dates": missing_total,
            "per_code_missing": per_code,
        })
        return coverage

    def _build_data_quality(
        self, *, job_id: str, engine: DailyPaperEngine,
        coverage: dict[str, Any], market_meta: Optional[dict[str, Any]],
        totals: dict[str, Any], last_date: Optional[str],
    ) -> dict[str, Any]:
        """汇总静态近似口径、行情覆盖、等待/拒单与外部数据缺口。"""
        pending = self.con.execute(
            "SELECT COUNT(*) FROM orders WHERE job_id=? AND status='pending'",
            (job_id,)).fetchone()[0]
        waiting = self.con.execute(
            "SELECT COUNT(*) FROM orders "
            "WHERE job_id=? AND status='pending' AND last_wait_date IS NOT NULL",
            (job_id,)).fetchone()[0]
        limit_items = totals.get("limit_audit") or []
        if len(limit_items) > 200:
            limit_items = limit_items[:200]
        return {
            "schema_version": 3,
            "generated_at": _now(),
            "approximate": True,
            "disclaimer": (
                "模拟盘为研究/仿真，不自动下单、不承诺收益；"
                "涨跌停、流动性、成交滑点与公司行动均为近似或保守口径。"),
            "static_notices": DATA_NOTICES,
            "st_master": {
                "status": engine.st_data_status,
                "st_codes": sorted(engine.st_codes or []),
                "note": ("未提供权威 ST 主数据，主板 ST 5% 规则未生效；"
                         "创业板/科创板 20%、北交所 30% 按代码前缀近似。"),
            },
            "corporate_actions": {
                "status": "unsupported_no_adjustment",
                "note": "无分红送转/配股/拆股/退市公司行动历史，未做复权与调整；"
                         "遇到公司行动或长期无行情仅保守等待/拒绝。",
            },
            "survivorship_bias": {
                "status": "not_corrected",
                "note": "样本可能仅含当前存续代码，退市代码与退市前行情缺失，"
                        "幸存者偏差未校正。",
            },
            "suspension": {
                "status": "wait_without_fill",
                "note": "停牌或当日无 bar 不伪造成交；挂单保留并记录"
                        "last_wait_date/wait_reason，复牌后继续撮合。",
            },
            "coverage": coverage,
            "waiting_orders": int(waiting),
            "pending_orders_end": int(pending),
            "limit_rejects": int(totals.get("limit_rejected", 0)),
            "limit_audit_sample": limit_items,
            "market_source": market_meta or {},
            "last_trade_date": last_date,
        }

    def get_job(self, job_id: str) -> dict[str, Any]:
        job = dict(self._job_or_raise(job_id))
        job["counts"] = self._job_counts(job_id)
        job["universe"] = [r["wind_code"] for r in self.con.execute(
            "SELECT wind_code FROM job_universe WHERE job_id=? ORDER BY wind_code",
            (job_id,))]
        job["parameters"] = {
            r["param_key"]: json.loads(r["param_value"])
            for r in self.con.execute(
                "SELECT param_key,param_value FROM job_parameters WHERE job_id=?",
                (job_id,))
        }
        job["events"] = self.list_job_events(job_id, limit=50)
        return job

    def job_detail(self, job_id: str, limit: int = 500) -> dict[str, Any]:
        job = self.get_job(job_id)
        sections = [
            ("orders",
             "SELECT * FROM orders WHERE job_id=? ORDER BY intended_date,id LIMIT ?",
             (job_id, limit)),
            ("fills",
             "SELECT * FROM fills WHERE job_id=? ORDER BY fill_date,id LIMIT ?",
             (job_id, limit)),
            ("positions",
             "SELECT * FROM positions WHERE job_id=? ORDER BY wind_code",
             (job_id,)),
            ("equity",
             "SELECT * FROM equity_snapshots WHERE job_id=? ORDER BY trade_date",
             (job_id,)),
            ("runs",
             "SELECT * FROM job_runs WHERE job_id=? ORDER BY started_at DESC LIMIT ?",
             (job_id, limit)),
            ("signals",
             "SELECT * FROM signal_events WHERE job_id=? "
             "ORDER BY signal_date DESC,id DESC LIMIT ?",
             (job_id, limit)),
        ]
        for section, sql, params in sections:
            rows = self.con.execute(sql, params).fetchall()
            job[section] = [dict(r) for r in rows]
        dq = job.get("parameters", {}).get("data_quality")
        job["data_quality"] = dq if isinstance(dq, dict) else None
        return job

    def query_records(
        self,
        job_id: str,
        table: str,
        *,
        page: int = 1,
        page_size: int = 50,
        filters: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """按任务分页查询账本表；表名/列名均走白名单，不接受原始 SQL。"""
        self._job_or_raise(job_id)
        if table not in RECORD_TABLES:
            raise ValueError(f"不支持的记录表：{table}")
        spec = RECORD_TABLES[table]
        page = max(1, int(page or 1))
        page_size = min(500, max(1, int(page_size or 50)))
        filters = filters or {}

        columns = [r[1] for r in self.con.execute(f"PRAGMA table_info({table})")]
        where = ["job_id = ?"]
        params: list[Any] = [job_id]

        date_col = spec.get("date_col")
        code_col = spec.get("code_col")
        if date_col and date_col in columns:
            date_from = filters.get("date_from")
            date_to = filters.get("date_to")
            if date_from:
                where.append(f"{date_col} >= ?")
                params.append(str(date_from))
            if date_to:
                where.append(f"{date_col} <= ?")
                params.append(str(date_to))
        if code_col and code_col in columns and filters.get("code"):
            where.append(f"{code_col} = ?")
            params.append(str(filters["code"]).strip())

        exact_cols = (spec.get("exact_cols") or "").split(",")
        for col in exact_cols:
            col = col.strip()
            if col and col in columns and filters.get(col):
                where.append(f"{col} = ?")
                params.append(str(filters[col]).strip())

        q = filters.get("q")
        if q:
            text_cols = [
                c for c in columns
                if c in {"wind_code", "side", "status", "reject_reason", "note",
                         "change_type", "kind", "reason", "liquidity_status"}
            ]
            if text_cols:
                where.append("(" + " OR ".join(f"{c} LIKE ?" for c in text_cols) + ")")
                params.extend([f"%{q.strip()}%"] * len(text_cols))

        where_sql = " AND ".join(where)
        total = int(self.con.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {where_sql}", params).fetchone()[0])
        order_col = date_col if date_col and date_col in columns else "id"
        rows = self.con.execute(
            f"SELECT * FROM {table} WHERE {where_sql} "
            f"ORDER BY {order_col} DESC, id DESC LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
        return {
            "items": [dict(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size,
            "columns": columns,
        }

    def job_chart(
        self,
        job_id: str,
        code: str,
        *,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        around_date: Optional[str] = None,
        window_days: int = 365,
        market_db: Optional[str | Path] = None,
    ) -> dict[str, Any]:
        """读取真实只读日行情并生成缠论图表，同时叠加该任务的成交/信号。"""
        job = self._job_or_raise(job_id)
        code = normalize_code(code)
        end = str(date_to or around_date or job["end_date"] or "")
        if not date_from:
            if around_date:
                start = str(dt_date.fromisoformat(end) - timedelta(days=int(window_days)))
            else:
                start = str(job["start_date"] or "")
        else:
            start = str(date_from)

        db_path = resolve_market_db(market_db)
        con = sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            market_where = ["period=?", "adjustment_type=?", "wind_code=?"]
            market_params: list[Any] = [DAILY_PERIOD, WIND_ADJUSTMENT, code]
            if start:
                market_where.append("trade_date >= ?")
                market_params.append(start)
            if end:
                market_where.append("trade_date <= ?")
                market_params.append(end)
            rows = con.execute(
                """
                SELECT trade_date AS date, open, high, low, close, volume, amount,
                       turnover_rate AS turnover, avg_price, source
                FROM kline_agg
                WHERE {where}
                ORDER BY trade_date
                """.format(where=" AND ".join(market_where)),
                market_params,
            ).fetchall()
        finally:
            con.close()

        from chanlunascan.chanlun.bars import from_records
        from chanlunascan.chanlun.engine import analyze
        from chanlunascan.web.chart_data import build_chart_payload

        bars = from_records([dict(r) for r in rows])
        result = analyze(bars)
        result.code = code
        result.period = DAILY_PERIOD
        chart = build_chart_payload(result, period=DAILY_PERIOD)

        fill_where = ["f.job_id=?", "f.wind_code=?"]
        fill_params: list[Any] = [job_id, code]
        if start:
            fill_where.append("f.fill_date >= ?")
            fill_params.append(start)
        if end:
            fill_where.append("f.fill_date <= ?")
            fill_params.append(end)
        fill_rows = self.con.execute(
            """
            SELECT f.fill_date AS date, f.fill_price AS price, f.shares,
                   o.side, f.commission, f.stamp_tax, f.net_amount, f.order_id
            FROM fills f JOIN orders o ON o.id=f.order_id
            WHERE {where}
            ORDER BY f.fill_date, f.id
            """.format(where=" AND ".join(fill_where)),
            fill_params,
        ).fetchall()
        signal_where = ["job_id=?", "wind_code=?"]
        signal_params: list[Any] = [job_id, code]
        if start:
            signal_where.append("signal_date >= ?")
            signal_params.append(start)
        if end:
            signal_where.append("signal_date <= ?")
            signal_params.append(end)
        signal_rows = self.con.execute(
            """
            SELECT signal_date AS date, signal_price AS price, direction, kind,
                   confirmed, executable, reason
            FROM signal_events
            WHERE {where}
            ORDER BY signal_date, id
            """.format(where=" AND ".join(signal_where)),
            signal_params,
        ).fetchall()
        return {
            "chart": chart,
            "fills": [dict(r) for r in fill_rows],
            "signals": [dict(r) for r in signal_rows],
            "range": {"start": start, "end": end, "rows": len(rows)},
        }

    # ------------------------------------------------------------------ #
    # 策略目录、不可变版本、适配评分与应用日志
    # ------------------------------------------------------------------ #

    def _strategy_fingerprint(
        self,
        canonical: str,
        strategy_params: dict[str, Any],
        costs: dict[str, Any],
        liquidity: dict[str, Any],
        risk: dict[str, Any],
    ) -> str:
        return params_fingerprint({
            "strategy": canonical,
            "strategy_params": strategy_params,
            "costs": costs,
            "liquidity": liquidity,
            "risk": risk,
        })

    def _create_strategy_version(
        self,
        strategy_id: str,
        params_snapshot: dict[str, Any],
        *,
        risk_config: Optional[dict[str, Any]] = None,
        costs: Optional[dict[str, Any]] = None,
        liquidity: Optional[dict[str, Any]] = None,
        fingerprint: Optional[str] = None,
        note: Optional[str] = None,
        engine_code_version: Optional[str] = None,
        ts: Optional[str] = None,
    ) -> str:
        """新增不可变策略版本；同参数指纹复用已有版本。"""
        ts = ts or _now()
        canonical = str(params_snapshot.get("strategy") or strategy_id)
        strategy_params = params_snapshot.get("strategy_params") or {}
        costs = costs or params_snapshot.get("costs") or {}
        liquidity = liquidity or params_snapshot.get("liquidity") or {}
        risk = risk_config if risk_config is not None else params_snapshot.get("risk") or {}
        fp = fingerprint or self._strategy_fingerprint(
            canonical, strategy_params, costs, liquidity, risk)

        existing = self.con.execute(
            "SELECT id FROM strategy_versions "
            "WHERE strategy_id=? AND fingerprint=? ORDER BY version DESC LIMIT 1",
            (strategy_id, fp),
        ).fetchone()
        if existing:
            return str(existing["id"])

        row = self.con.execute(
            "SELECT COALESCE(MAX(version),0) AS v FROM strategy_versions WHERE strategy_id=?",
            (strategy_id,),
        ).fetchone()
        version = int(row["v"]) + 1
        version_id = strategy_version_id(strategy_id, version)
        self.con.execute(
            """
            INSERT INTO strategy_versions(
                id,strategy_id,version,params_json,cost_config_json,
                risk_config_json,engine_code_version,fingerprint,note,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO NOTHING
            """,
            (version_id, strategy_id, version,
             json.dumps(params_snapshot, ensure_ascii=False),
             json.dumps(costs, ensure_ascii=False),
             json.dumps(risk, ensure_ascii=False),
             engine_code_version, fp, note, ts),
        )
        return version_id

    def list_strategies(self, *, include_disabled: bool = True) -> list[dict[str, Any]]:
        sql = """
            SELECT s.*, sv.version AS latest_version, sv.id AS latest_version_id,
                   sv.params_json AS latest_params_json, sv.fingerprint AS latest_fingerprint
            FROM strategies s
            LEFT JOIN strategy_versions sv ON sv.id = (
                SELECT id FROM strategy_versions
                WHERE strategy_id=s.id ORDER BY version DESC LIMIT 1
            )
            WHERE s.deleted_at IS NULL
        """
        if not include_disabled:
            sql += " AND s.enabled=1"
        sql += " ORDER BY s.created_at"
        rows = self.con.execute(sql).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            for key in ("param_schema", "default_params", "latest_params_json"):
                raw = item.get(key)
                item[key.replace("_json", "") if key.endswith("_json") else key] = (
                    json.loads(raw) if raw else None)
            result.append(item)
        return result

    def set_strategy_enabled(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        row = self.con.execute(
            "SELECT * FROM strategies WHERE id=? AND deleted_at IS NULL",
            (strategy_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"策略不存在：{strategy_id}")
        with self.con:
            self.con.execute(
                "UPDATE strategies SET enabled=?, updated_at=? WHERE id=?",
                (1 if enabled else 0, _now(), strategy_id),
            )
        return self.list_strategies(include_disabled=True)

    def create_strategy_version(
        self,
        strategy_name: str,
        params: dict[str, Any],
        *,
        risk_config: Optional[dict[str, Any]] = None,
        note: str = "",
    ) -> dict[str, Any]:
        canonical = canonical_strategy_name(strategy_name)
        entry = catalog_entry(canonical)
        strategy_id = f"strat_{entry['canonical_id']}"
        clean_params = normalize_params(canonical, params)
        risk = {**DEFAULT_RISK, **(risk_config or {})}
        ts = _now()
        with self.con:
            self.con.execute(
                """
                INSERT INTO strategies(id,name,title,description,strategy_type,
                    param_schema,default_params,enabled,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,1,?,?)
                ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at
                """,
                (strategy_id, entry["title"], entry["title"],
                 entry.get("description") or "", entry.get("strategy_type", "custom"),
                 json.dumps(entry.get("params_schema") or {}, ensure_ascii=False),
                 json.dumps(clean_params, ensure_ascii=False), ts, ts),
            )
            snapshot = {
                "strategy": canonical,
                "strategy_name": entry["title"],
                "strategy_params": clean_params,
                "costs": DEFAULT_COSTS,
                "liquidity": DEFAULT_LIQUIDITY,
                "risk": risk,
            }
            version_id = self._create_strategy_version(
                strategy_id, snapshot, risk_config=risk, note=note, ts=ts)
        versions = self.con.execute(
            "SELECT * FROM strategy_versions WHERE id=?", (version_id,)).fetchone()
        return dict(versions)

    def add_app_log(
        self,
        level: str = "INFO",
        component: str = "paper",
        message: str = "",
        *,
        event_type: Optional[str] = None,
        job_id: Optional[str] = None,
        run_id: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> str:
        ts = _now()
        log_id = _uid("log", f"{ts}:{uuid.uuid4().hex}")
        with self.con:
            self.con.execute(
                """
                INSERT INTO app_logs(id,created_at,level,component,event_type,
                    job_id,run_id,message,details_json)
                VALUES(?,?,?,?,?,?,?,?,?)
                """,
                (log_id, ts, str(level).upper(), component, event_type,
                 job_id, run_id, str(message)[:4000],
                 json.dumps(details or {}, ensure_ascii=False) if details is not None else None),
            )
        return log_id

    def list_app_logs(
        self,
        *,
        limit: int = 100,
        level: Optional[str] = None,
        job_id: Optional[str] = None,
        component: Optional[str] = None,
        event_type: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        where, params = [], []
        if level:
            where.append("level=?")
            params.append(str(level).upper())
        if job_id:
            where.append("job_id=?")
            params.append(job_id)
        if component:
            where.append("component=?")
            params.append(str(component))
        if event_type:
            where.append("event_type=?")
            params.append(str(event_type))
        sql = "SELECT * FROM app_logs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC,id DESC LIMIT ?"
        params.append(min(500, max(1, int(limit))))
        rows = self.con.execute(sql, params).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["details"] = json.loads(item.pop("details_json") or "null")
            result.append(item)
        return result

    def score_stock_fit(
        self,
        *,
        codes: Optional[list[str]] = None,
        snapshot_date: Optional[str] = None,
        limit_codes: int = 100,
        lookback: int = 180,
        market_db: Optional[str | Path] = None,
        persist: bool = True,
        strategy_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """读取本地只读日K并生成个股-策略适配评分；不联网、不补造行情。"""
        from .fit import score_panel

        db_path = resolve_market_db(market_db)
        con = sqlite3.connect(f"file:{Path(db_path).resolve()}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        try:
            if not codes:
                rows = con.execute(
                    """
                    SELECT DISTINCT wind_code FROM kline_agg
                    WHERE period=? AND adjustment_type=?
                    ORDER BY wind_code LIMIT ?
                    """,
                    (DAILY_PERIOD, WIND_ADJUSTMENT, max(1, int(limit_codes))),
                ).fetchall()
                codes = [str(r["wind_code"]) for r in rows]
            else:
                codes = [normalize_code(c) for c in codes if str(c).strip()]
            frames = []
            for code in codes[: max(1, int(limit_codes))]:
                rows = con.execute(
                    """
                    SELECT trade_date,open,high,low,close,volume,amount,
                           turnover_rate,avg_price,source,adjustment_type
                    FROM kline_agg
                    WHERE period=? AND adjustment_type=? AND wind_code=?
                      AND trade_date <= COALESCE(?, '9999-12-31')
                    ORDER BY trade_date DESC LIMIT ?
                    """,
                    (DAILY_PERIOD, WIND_ADJUSTMENT, code, snapshot_date, int(lookback)),
                ).fetchall()
                if rows:
                    frames.append(pd.DataFrame([dict(r) for r in rows]))
            df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        finally:
            con.close()

        scores = score_panel(df, snapshot_date=snapshot_date)
        if strategy_name:
            target_strategy = canonical_strategy_name(strategy_name)
            scores = [
                row for row in scores
                if canonical_strategy_name(row.get("strategy_name")) == target_strategy
            ]
        # list_strategies 的 name 可能是中文标题；用 canonical id 映射最新版本。
        canonical_versions: dict[str, str] = {}
        for item in self.list_strategies():
            raw_id = str(item.get("id") or "")
            canonical = raw_id[len("strat_"):] if raw_id.startswith("strat_") else str(
                item.get("name") or item.get("title"))
            canonical = canonical_strategy_name(canonical)
            if item.get("latest_version_id"):
                canonical_versions[canonical] = item["latest_version_id"]

        ts = _now()
        if persist and scores:
            with self.con:
                for row in scores:
                    sid = _uid(
                        "fit",
                        f"{row['snapshot_date']}:{row['wind_code']}:{row['strategy_name']}",
                    )
                    self.con.execute(
                        """
                        INSERT INTO stock_strategy_fit(
                            id,snapshot_date,wind_code,strategy_name,
                            strategy_version_id,score,tier,confidence,
                            reasons_json,features_json,data_status,created_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT(snapshot_date,wind_code,strategy_name) DO UPDATE SET
                            score=excluded.score,tier=excluded.tier,
                            confidence=excluded.confidence,reasons_json=excluded.reasons_json,
                            features_json=excluded.features_json,
                            data_status=excluded.data_status,created_at=excluded.created_at
                        """,
                        (sid, row["snapshot_date"], row["wind_code"], row["strategy_name"],
                         canonical_versions.get(row["strategy_name"]),
                         float(row["score"]), row["tier"], float(row["confidence"]),
                         json.dumps(row["reasons"], ensure_ascii=False),
                         json.dumps(row["features"], ensure_ascii=False),
                         row["features"].get("data_status", "unknown"), ts),
                    )
        top: dict[str, list[dict[str, Any]]] = {}
        for row in scores:
            top.setdefault(row["wind_code"], []).append(row)
        recommendations = []
        for code, items in top.items():
            best = max(items, key=lambda x: x["score"])
            recommendations.append({
                "wind_code": code,
                "strategy_name": best["strategy_name"],
                "score": best["score"],
                "tier": best["tier"],
                "reasons": best["reasons"],
            })
        recommendations.sort(key=lambda x: x["score"], reverse=True)
        return {
            "snapshot_date": snapshot_date or (
                scores[0]["snapshot_date"] if scores else None),
            "codes": len(codes),
            "rows": len(scores),
            "scores": scores,
            "recommendations": recommendations[:50],
            "catalog": fit_catalog_summary(),
        }

    def list_fit_scores(
        self,
        *,
        snapshot_date: Optional[str] = None,
        code: Optional[str] = None,
        strategy: Optional[str] = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        where, params = [], []
        if snapshot_date:
            where.append("snapshot_date=?")
            params.append(snapshot_date)
        if code:
            where.append("wind_code=?")
            params.append(normalize_code(code))
        if strategy:
            where.append("strategy_name=?")
            params.append(canonical_strategy_name(strategy))
        sql = """
            SELECT * FROM stock_strategy_fit
        """
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY snapshot_date DESC,score DESC,wind_code LIMIT ?"
        params.append(min(500, max(1, int(limit))))
        rows = self.con.execute(sql, params).fetchall()
        items = []
        for r in rows:
            item = dict(r)
            item["reasons"] = json.loads(item.pop("reasons_json") or "[]")
            item["features"] = json.loads(item.pop("features_json") or "{}")
            items.append(item)
        dates = [r["snapshot_date"] for r in self.con.execute(
            "SELECT DISTINCT snapshot_date FROM stock_strategy_fit ORDER BY snapshot_date DESC LIMIT 10"
        ).fetchall()]
        return {"items": items, "total": len(items), "dates": dates}

    def export_database(
        self,
        out_dir: Optional[str | Path] = None,
        *,
        formats: tuple[str, ...] = ("csv", "jsonl", "sql"),
    ) -> dict[str, Any]:
        """导出全部业务表为 CSV/JSONL，并可选生成 SQLite SQL dump。

        导出的是当前运行时业务库的一致性只读快照；不访问行情库。
        """
        import csv
        import hashlib
        import json as json_mod

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = Path(out_dir) if out_dir else (
            Path(self.report_dir) / "exports" / timestamp)
        base.mkdir(parents=True, exist_ok=True)
        formats = {f.lower() for f in formats}
        tables = [
            r[0] for r in self.con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        manifest: dict[str, Any] = {
            "exported_at": _now(), "database": str(self.db_path),
            "schema_version": db_mod.SCHEMA_VERSION,
            "tables": {}, "files": [],
        }
        for table in tables:
            rows = [dict(r) for r in self.con.execute(
                f'SELECT * FROM "{table}"').fetchall()]
            manifest["tables"][table] = {"rows": len(rows)}
            if "csv" in formats:
                path = base / f"{table}.csv"
                with path.open("w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else [])
                    writer.writeheader()
                    writer.writerows(rows)
                manifest["files"].append(str(path))
            if "jsonl" in formats:
                path = base / f"{table}.jsonl"
                with path.open("w", encoding="utf-8") as f:
                    for row in rows:
                        f.write(json_mod.dumps(row, ensure_ascii=False, default=str) + "\n")
                manifest["files"].append(str(path))
        if "sql" in formats:
            sql_path = base / "paper_trading_dump.sql"
            with sql_path.open("w", encoding="utf-8") as f:
                for line in self.con.iterdump():
                    f.write(line + "\n")
            manifest["files"].append(str(sql_path))
        manifest_path = base / "manifest.json"
        manifest_path.write_text(
            json_mod.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest["manifest"] = str(manifest_path)
        return manifest

    # ------------------------------------------------------------------ #
    # 创建任务
    # ------------------------------------------------------------------ #

    def create_job(
        self,
        name: str,
        *,
        universe: list[str],
        description: str = "",
        initial_cash: float = 1_000_000.0,
        max_positions: int = 20,
        target_weight: float = 0.05,
        lot_size: int = 100,
        entry_valid_days: int = 5,
        exit_max_wait_days: int = 15,
        costs: Optional[dict[str, float]] = None,
        liquidity: Optional[dict[str, Any]] = None,
        risk: Optional[dict[str, Any]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        strategy_name: str = "strict-lab",
        strategy_params: Optional[dict[str, Any]] = None,
        risk_config: Optional[dict[str, Any]] = None,
        benchmark_code: Optional[str] = None,
        universe_mode: str = "multi",
    ) -> dict[str, Any]:
        if not name or not str(name).strip():
            raise ValueError("任务名称不能为空")
        if not universe and universe_mode != "all_active":
            raise ValueError("股票池不能为空；若要全市场请选择“全部活跃代码”")
        costs = {**DEFAULT_COSTS, **(costs or {})}
        liquidity = {**DEFAULT_LIQUIDITY, **(liquidity or {})}
        risk = {**DEFAULT_RISK, **(risk_config or risk or {})}
        canonical = canonical_strategy_name(strategy_name)
        strategy_params = normalize_params(canonical, strategy_params)
        entry = catalog_entry(canonical)
        strategy_id = f"strat_{entry['canonical_id']}"
        strategy_title = entry["title"] if canonical in STRATEGY_CATALOG else str(
            strategy_name or entry["title"])
        existing_strategy = self.con.execute(
            "SELECT enabled FROM strategies WHERE id=? AND deleted_at IS NULL",
            (strategy_id,),
        ).fetchone()
        if existing_strategy and not int(existing_strategy["enabled"] or 0):
            raise ValueError(f"策略已停用，不能新建任务：{strategy_title}")
        ts = _now()
        job_id = _uid("job", f"{name}:{ts}:{uuid.uuid4().hex}")

        with self.con:
            self.con.execute(
                """
                INSERT INTO strategies(id,name,title,description,strategy_type,
                    param_schema,default_params,enabled,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,1,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    title=COALESCE(strategies.title, excluded.title),
                    description=COALESCE(NULLIF(excluded.description,''),
                                         strategies.description),
                    strategy_type=excluded.strategy_type,
                    param_schema=excluded.param_schema,
                    default_params=excluded.default_params,
                    updated_at=excluded.updated_at
                """,
                (strategy_id, strategy_title, strategy_title,
                 entry.get("description") or "", entry.get("strategy_type", "custom"),
                 json.dumps(entry.get("params_schema") or {}, ensure_ascii=False),
                 json.dumps(strategy_params, ensure_ascii=False), ts, ts),
            )
            params_snapshot = {
                "strategy": canonical,
                "strategy_name": strategy_title,
                "strategy_params": strategy_params,
                "costs": costs, "liquidity": liquidity, "risk": risk,
                "portfolio": {
                    "initial_cash": initial_cash, "max_positions": max_positions,
                    "target_weight": target_weight, "lot_size": lot_size,
                    "entry_valid_days": entry_valid_days,
                    "exit_max_wait_days": exit_max_wait_days,
                },
                "date_range": {"start": start_date, "end": end_date},
            }
            version_id = self._create_strategy_version(
                strategy_id,
                params_snapshot,
                risk_config=risk,
                note=f"create_job:{name.strip()}",
                ts=ts,
            )
            self.con.execute(
                "INSERT INTO paper_jobs(id,name,description,strategy_version_id,"
                "universe_mode,benchmark_code,initial_cash,max_positions,target_weight,"
                "lot_size,entry_valid_days,exit_max_wait_days,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, name.strip(), description, version_id, universe_mode,
                 benchmark_code, float(initial_cash), int(max_positions),
                 float(target_weight), int(lot_size), int(entry_valid_days),
                 int(exit_max_wait_days), "draft", ts, ts),
            )
            for code in universe:
                code = str(code).strip()
                if not code:
                    continue
                uid = _uid("uni", f"{job_id}:{code}")
                self.con.execute(
                    "INSERT INTO job_universe(id,job_id,wind_code,added_at,source) "
                    "VALUES(?,?,?,?,'manual') ON CONFLICT(id) DO NOTHING",
                    (uid, job_id, code, ts),
                )
            for key, value in [
                ("strategy", canonical),
                ("strategy_name", strategy_title),
                ("strategy_params", strategy_params),
                ("costs", costs), ("liquidity", liquidity), ("risk", risk),
                ("date_range", {"start": start_date, "end": end_date}),
            ]:
                pid = _uid("jpar", f"{job_id}:{key}")
                self.con.execute(
                    "INSERT INTO job_parameters(id,job_id,param_key,param_value,"
                    "effective_from,created_at) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET param_value=excluded.param_value",
                    (pid, job_id, key, json.dumps(value, ensure_ascii=False),
                     start_date or "1970-01-01", ts),
                )
        self._record_job_event(
            job_id, "created", status="draft",
            message=f"任务创建：{name.strip()}",
            metrics={"universe_count": len(universe), "universe_mode": universe_mode},
        )
        return self.get_job(job_id)

    # ------------------------------------------------------------------ #
    # 生命周期
    # ------------------------------------------------------------------ #

    def pause_job(self, job_id: str) -> dict[str, Any]:
        job = self._job_or_raise(job_id)
        if job["status"] != "running":
            raise ValueError(f"仅 running 任务可暂停，当前状态：{job['status']}")
        with self.con:
            self.con.execute(
                "UPDATE paper_jobs SET status='paused',updated_at=? WHERE id=?",
                (_now(), job_id))
        self._record_job_event(job_id, "paused", status="paused")
        return self.get_job(job_id)

    def stop_job(self, job_id: str) -> dict[str, Any]:
        job = self._job_or_raise(job_id)
        if job["status"] not in ("running", "paused"):
            raise ValueError(f"仅 running/paused 任务可停止，当前状态：{job['status']}")
        ts = _now()
        with self.con:
            self.con.execute(
                "UPDATE paper_jobs SET status='stopped',stopped_at=?,updated_at=? "
                "WHERE id=?", (ts, ts, job_id))
        self._record_job_event(job_id, "stopped", status="stopped")
        return self.get_job(job_id)

    def start_job(self, job_id: str, *, df: Optional[pd.DataFrame] = None,
                  events: Optional[pd.DataFrame] = None,
                  master: Optional[pd.DataFrame] = None,
                  start: Optional[str] = None, end: Optional[str] = None,
                  trigger: str = "manual",
                  data_source: Optional[Any] = None,
                  engine_name: str = "daily",
                  market_meta: Optional[dict[str, str]] = None,
                  crash_after_days: Optional[int] = None,
                  stream_source: Optional[Any] = None) -> dict[str, Any]:
        """启动/重跑任务。``data_source`` 为可选可调用对象，返回 ``(df, events)``。

        默认 ``engine_name="daily"`` 使用逐日状态机（T+1/卖出冻结/部分成交/
        停牌等待/挂单跨日恢复/崩溃水位续跑），适合真实只读行情。
        ``engine_name="strict"`` 仅保留第一阶段批量窗口重放适配器：它不恢复
        引擎内部挂单/可卖状态，续跑依赖窗口 checkpoint + 账本幂等去重，
        不能替代逐日状态机。
        """
        job = self._job_or_raise(job_id)
        if job["status"] == "paused":
            raise ValueError("任务处于 paused，请先 resume 或 stop")
        if engine_name == "daily":
            return self._run_daily(
                job, df=df, events=events, start=start, end=end,
                trigger=trigger, data_source=data_source, resume=False,
                market_meta=market_meta, crash_after_days=crash_after_days,
                stream_source=stream_source)
        return self._run(job, df=df, events=events, master=master,
                         start=start, end=end, trigger=trigger,
                         data_source=data_source, resume=False)

    def resume_job(self, job_id: str, *, df: Optional[pd.DataFrame] = None,
                   events: Optional[pd.DataFrame] = None,
                   master: Optional[pd.DataFrame] = None,
                   start: Optional[str] = None, end: Optional[str] = None,
                   trigger: str = "resume",
                   data_source: Optional[Any] = None,
                   engine_name: str = "daily",
                   market_meta: Optional[dict[str, str]] = None,
                   crash_after_days: Optional[int] = None,
                   stream_source: Optional[Any] = None) -> dict[str, Any]:
        """续跑。daily 引擎从账本/持仓/冻结/挂单重建状态并按水位之后的交易日
        幂等重放；strict 仅沿用窗口级 checkpoint + 幂等去重，不恢复挂单。"""
        job = self._job_or_raise(job_id)
        if job["status"] not in ("paused", "stopped", "error", "completed", "draft"):
            raise ValueError(f"当前状态 {job['status']} 不可续跑")
        if engine_name == "daily":
            return self._run_daily(
                job, df=df, events=events, start=start, end=end,
                trigger=trigger, data_source=data_source, resume=True,
                market_meta=market_meta, crash_after_days=crash_after_days,
                stream_source=stream_source)
        return self._run(job, df=df, events=events, master=master,
                         start=start, end=end, trigger=trigger,
                         data_source=data_source, resume=True)

    # ------------------------------------------------------------------ #
    # 运行与幂等持久化
    # ------------------------------------------------------------------ #

    def _job_parameters(self, job_id: str) -> dict[str, Any]:
        return {r["param_key"]: json.loads(r["param_value"])
                for r in self.con.execute(
                    "SELECT param_key,param_value FROM job_parameters WHERE job_id=?",
                    (job_id,))}

    def _job_universe_codes(self, job_id: str) -> list[str]:
        return [
            normalize_code(str(r["wind_code"]))
            for r in self.con.execute(
                "SELECT wind_code FROM job_universe WHERE job_id=? "
                "ORDER BY wind_code",
                (job_id,),
            )
        ]

    def _resolve_range(self, job: sqlite3.Row, start: Optional[str],
                        end: Optional[str]) -> tuple[Optional[str], Optional[str], dict]:
        params = self._job_parameters(job["id"])
        dr = params.get("date_range", {}) if isinstance(params.get("date_range"), dict) else {}
        start = start or dr.get("start")
        end = end or dr.get("end")
        return start, end, params

    def _resolve_data(self, job: sqlite3.Row, df, events, master,
                      start, end, data_source):
        start, end, params = self._resolve_range(job, start, end)
        if data_source is not None:
            df, events = data_source(job, start, end)
        if df is None or len(df) == 0:
            raise ValueError("运行需要行情数据（df 或 data_source）；本轮不连接真实行情库写入")
        if events is None:
            events = pd.DataFrame(
                columns=["code", "date", "side", "strength", "reason", "signal_price"])
        return df, events, master, start, end, params

    def _run(self, job: sqlite3.Row, *, df, events, master, start, end,
             trigger: str, data_source, resume: bool) -> dict[str, Any]:
        job_id = job["id"]
        ts = _now()
        run_id = _uid("run", f"{job_id}:{ts}:{uuid.uuid4().hex}")
        lock_token = uuid.uuid4().hex
        last_run_id = job["last_run_id"]
        self.con.execute(
            "INSERT INTO job_runs(id,job_id,run_type,status,lock_token,trigger,"
            "started_at,heartbeat_at,retry_of_run_id,created_at) "
            "VALUES(?,?, 'daily_settle','running',?, ?, ?, ?, ?, ?)",
            (run_id, job_id, lock_token, trigger, ts, ts, last_run_id, ts),
        )
        self.con.execute(
            "UPDATE paper_jobs SET status='running',started_at=COALESCE(started_at,?),"
            "updated_at=? WHERE id=?", (ts, ts, job_id))
        self.con.commit()

        try:
            df, events, master, start, end, params = self._resolve_data(
                job, df, events, master, start, end, data_source)
            costs = params.get("costs", DEFAULT_COSTS)
            liquidity = params.get("liquidity", DEFAULT_LIQUIDITY)
            risk = params.get("risk", DEFAULT_RISK)
            strategy_name = canonical_strategy_name(params.get("strategy", "strict-lab"))
            strategy_params = params.get("strategy_params") or {}
            if not isinstance(strategy_params, dict):
                strategy_params = {}
            if events is None or events.empty:
                events = generate_strategy_events(df, strategy_name, strategy_params)
            req = BacktestRequest(
                events=events, df=df, master=master, start=start, end=end,
                initial_cash=float(job["initial_cash"]),
                max_positions=int(job["max_positions"]),
                target_weight=float(job["target_weight"]),
                lot_size=int(job["lot_size"]),
                entry_valid_days=int(job["entry_valid_days"]),
                exit_max_wait_days=int(job["exit_max_wait_days"]),
                costs=costs, liquidity=liquidity, risk=risk,
                strategy_name=strategy_name, scenario="paper", job_id=job_id,
            )
            result = run_backtest(req)
            bundle = result.paper
            counts = self._persist_bundle(job_id, bundle, events, run_id, ts)

            last_date = None
            if not result.equity.empty:
                last_date = str(result.equity.iloc[-1]["date"])
            with self.con:
                self.con.execute(
                    "UPDATE paper_jobs SET status='completed',last_trade_date=?,"
                    "last_run_id=?,stopped_at=NULL,updated_at=? WHERE id=?",
                    (last_date, run_id, _now(), job_id))
                self.con.execute(
                    "UPDATE job_runs SET status='success',finished_at=?,trade_date=?,"
                    "processed_codes=?,success_count=?,failed_count=0,heartbeat_at=?,"
                    "error_summary=NULL "
                    "WHERE id=?",
                    (_now(), last_date, counts["codes"], counts["codes"],
                     _now(), run_id))
            notification = self._notify_run_terminal(
                job, run_id, "success", metrics=counts, trade_date=last_date)
            return {
                "run_id": run_id, "job_id": job_id, "status": "completed",
                "last_trade_date": last_date,
                "trades": int(len(result.trades)),
                "rejects": int(len(result.rejects)),
                "counts": counts,
                "notification": notification,
                "resume": resume,
                "checkpoint_note": (
                    "strict 为旧版批量窗口重放路径：窗口级 checkpoint 已更新，"
                    "续跑采用幂等重算去重；不恢复逐日挂单/可卖/冻结状态，"
                    "需要崩溃续跑与跨日挂单请使用 engine_name=daily。"),
            }
        except Exception as exc:  # noqa: BLE001 - 失败隔离：记录 error，任务置 error
            err = f"{type(exc).__name__}: {exc}"
            with self.con:
                self.con.execute(
                    "UPDATE paper_jobs SET status='error',updated_at=? WHERE id=?",
                    (_now(), job_id))
                self.con.execute(
                    "UPDATE job_runs SET status='failed',finished_at=?,heartbeat_at=?,"
                    "error_summary=? WHERE id=?",
                    (_now(), _now(), err[:2000], run_id))
            self._notify_run_terminal(
                job, run_id, "failed", error=err,
                trade_date=locals().get("last_date"))
            raise

    # ------------------------------------------------------------------ #
    # 逐日状态机引擎（T+1 / 部分成交 / 挂单跨日恢复）
    # ------------------------------------------------------------------ #

    @staticmethod
    def _signal_id(job_id: str, code: str, date: str, kind: str) -> str:
        return signal_event_id(job_id, str(code), str(date), str(kind))

    def _attach_signal_ids(self, job_id: str,
                           events: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
        """给信号 DataFrame 补确定性 ``signal_event_id`` 列，供订单关联。"""
        if events is None or events.empty:
            return events
        out = events.copy()
        if "signal_event_id" not in out.columns:
            out["signal_event_id"] = [
                self._signal_id(job_id, c, d, k)
                for c, d, k in zip(out["code"], out["date"], out["side"])
            ]
        return out

    def _persist_signal_events(
        self, job_id: str, version_id: str, events: pd.DataFrame, ts: str,
        *, signal_source: str = "ma_cross_close_approx",
        exec_note: Optional[str] = None,
    ) -> int:
        count = 0
        if events is None or events.empty:
            return count
        default_note = (
            "收盘研究信号（合成/代理口径）；次日开盘按 T+1 撮合，"
            "无权威确认与公司行动主数据，成交约束为近似口径")
        for ev in events.itertuples(index=False):
            kind = str(ev.side).lower()
            direction = "sell" if kind in ("exit", "sell") else "buy"
            sid = str(getattr(ev, "signal_event_id", None)
                      or self._signal_id(job_id, ev.code, ev.date, kind))
            confirm_mode = str(
                getattr(ev, "confirm_mode", None) or signal_source)
            note = str(getattr(ev, "exec_note", None) or exec_note or default_note)
            cur = self.con.execute(
                "INSERT OR IGNORE INTO signal_events(id,job_id,"
                "strategy_version_id,wind_code,kind,direction,signal_date,"
                "confirm_date,confirmed,executable,signal_price,strength,"
                "reason,first_seen_at,confirm_mode,exec_note) "
                "VALUES(?,?,?,?,?,?,?,?,'1','1',?,?,?,?,?,?)",
                (sid, job_id, version_id, str(ev.code), kind, direction,
                 str(ev.date), str(ev.date),
                 float(getattr(ev, "signal_price", 0.0) or 0.0),
                 float(getattr(ev, "strength", 0.0) or 0.0),
                 str(getattr(ev, "reason", "") or ""), ts,
                 confirm_mode, note))
            count += cur.rowcount
        return count

    def _persist_day(self, job_id: str, day, ts: str,
                     engine: Optional["DailyPaperEngine"] = None) -> dict[str, int]:
        """单交易日事务：订单状态流转 + 成交/资金/持仓/净值。"""
        c = {"orders": 0, "fills": 0, "cash_ledger": 0,
             "positions": 0, "equity": 0}
        with self.con:
            for o in day.orders + day.new_pending:
                existed = self.con.execute(
                    "SELECT 1 FROM orders WHERE id=?", (o["id"],)).fetchone()
                self.con.execute(
                    "INSERT INTO orders(id,job_id,signal_event_id,wind_code,side,"
                    "order_type,intended_date,submit_date,fill_date,status,"
                    "reject_reason,requested_shares,filled_shares,limit_price,"
                    "avg_fill_price,fees,idempotency_key,frozen_shares,"
                    "last_wait_date,wait_reason,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET status=excluded.status,"
                    "fill_date=excluded.fill_date,"
                    "filled_shares=excluded.filled_shares,"
                    "avg_fill_price=excluded.avg_fill_price,fees=excluded.fees,"
                    "reject_reason=excluded.reject_reason,"
                    "signal_event_id=COALESCE(excluded.signal_event_id,"
                    "orders.signal_event_id),frozen_shares=excluded.frozen_shares,"
                    "last_wait_date=COALESCE(excluded.last_wait_date,"
                    "orders.last_wait_date),wait_reason=COALESCE(excluded.wait_reason,"
                    "orders.wait_reason),updated_at=excluded.updated_at",
                    (o["id"], job_id, o.get("signal_event_id"),
                     o["wind_code"], o["side"], o["order_type"],
                     o["intended_date"], o["submit_date"], o["fill_date"],
                     o["status"], o["reject_reason"], o["requested_shares"],
                     o["filled_shares"], o["limit_price"], o["avg_fill_price"],
                     o["fees"], o["idempotency_key"],
                     int(o.get("frozen_shares") or 0),
                     o.get("last_wait_date"), o.get("wait_reason"),
                     o["created_at"], o["updated_at"]))
                if not existed:
                    c["orders"] += 1
            # 停牌/缺 bar 等待：pending 订单不进入终态，仅记录最近等待日与原因。
            for w in getattr(day, "waiting", []) or []:
                self.con.execute(
                    "UPDATE orders SET last_wait_date=?,wait_reason=?,"
                    "updated_at=? WHERE id=? AND job_id=? AND status='pending'",
                    (w["wait_date"], w["reason"], ts, w["order_id"], job_id))
            for f in day.fills:
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO fills(id,order_id,job_id,wind_code,"
                    "fill_date,fill_price,shares,gross_amount,commission,"
                    "stamp_tax,slippage_cost,net_amount,liquidity_status,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f["id"], f["order_id"], job_id, f["wind_code"], f["fill_date"],
                     f["fill_price"], f["shares"], f["gross_amount"],
                     f["commission"], f["stamp_tax"], f["slippage_cost"],
                     f["net_amount"], f["liquidity_status"], f["created_at"]))
                c["fills"] += cur.rowcount
            # 与 strict 批量路径一致：同一交易日的现金流水按确定性 id 排序后
            # 再落库并回填 balance_after。引擎内部按撮合顺序记账，可能与 id
            # 字典序不同；当日净额与日终现金不受排序影响。按 id 序插入可同时满足
            # ``ORDER BY trade_date,id`` 与 ``ORDER BY rowid`` 的链式连续性校验。
            cash_rows = sorted(day.cash_ledger, key=lambda x: x["id"])
            if cash_rows and engine is not None:
                net_day = round(
                    sum(float(x["amount"]) for x in cash_rows), 2)
                running = round(float(engine.cash) - net_day, 2)
                for led in cash_rows:
                    running = round(running + float(led["amount"]), 2)
                    led["balance_after"] = running
            for led in cash_rows:
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO cash_ledger(id,job_id,trade_date,"
                    "change_type,amount,balance_after,ref_order_id,note,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (led["id"], job_id, led["trade_date"], led["change_type"],
                     led["amount"], led["balance_after"], led["ref_order_id"],
                     led["note"], led["created_at"]))
                c["cash_ledger"] += cur.rowcount
            for p in day.positions:
                self.con.execute(
                    "INSERT INTO positions(id,job_id,wind_code,shares,"
                    "available_shares,frozen_shares,avg_cost,cost_amount,last_price,"
                    "market_value,unrealized_pnl,realized_pnl,first_entry_date,"
                    "highest_price,bars_held,last_update_date,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(job_id,wind_code) DO UPDATE SET "
                    "shares=excluded.shares,available_shares=excluded.available_shares,"
                    "frozen_shares=excluded.frozen_shares,"
                    "avg_cost=excluded.avg_cost,cost_amount=excluded.cost_amount,"
                    "last_price=excluded.last_price,market_value=excluded.market_value,"
                    "unrealized_pnl=excluded.unrealized_pnl,"
                    "realized_pnl=excluded.realized_pnl,"
                    "first_entry_date=excluded.first_entry_date,"
                    "highest_price=excluded.highest_price,"
                    "bars_held=excluded.bars_held,"
                    "last_update_date=excluded.last_update_date,"
                    "updated_at=excluded.updated_at",
                    (p["id"], job_id, p["wind_code"], p["shares"],
                     p["available_shares"], int(p.get("frozen_shares") or 0),
                     p["avg_cost"], p["cost_amount"],
                     p["last_price"], p["market_value"], p["unrealized_pnl"],
                     p["realized_pnl"], p["first_entry_date"],
                     p.get("highest_price"), int(p.get("bars_held") or 0),
                     p["last_update_date"], p["updated_at"]))
                c["positions"] += 1
            if day.equity:
                e = day.equity
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO equity_snapshots(id,job_id,trade_date,"
                    "cash,market_value,equity,total_pnl,daily_return,drawdown,"
                    "position_count,gross_exposure,benchmark_equity,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (e["id"], job_id, e["trade_date"], e["cash"], e["market_value"],
                     e["equity"], e["total_pnl"], e["daily_return"], e["drawdown"],
                     e["position_count"], e["gross_exposure"], e["benchmark_equity"],
                     e["created_at"]))
                c["equity"] += cur.rowcount
        return c

    def _settle_daily_day(
        self, *, job_id: str, run_id: str, ts: str, engine: DailyPaperEngine,
        date: str, bars_df: Optional[pd.DataFrame], next_date: Optional[str],
        events_today: pd.DataFrame, totals: dict[str, int], peak_equity: float,
        crash_after_days: Optional[int], day_index: int,
    ) -> float:
        bars: dict[str, dict[str, float]] = {}
        if bars_df is not None and not bars_df.empty:
            for row in bars_df.itertuples(index=False):
                bars[row.wind_code] = {
                    "open": float(row.open),
                    "high": float(getattr(row, "high", row.open) or row.open),
                    "low": float(getattr(row, "low", row.open) or row.open),
                    "close": float(row.close),
                    "amount": float(getattr(row, "amount", 0.0) or 0.0),
                    "liquidity_status": getattr(
                        row, "liquidity_status", "wind_amount"),
                }
        day = engine.step(date, bars, events_today, next_date)
        peak_equity = max(
            peak_equity, day.equity["equity"] if day.equity else 0.0)
        if day.equity and peak_equity > 0:
            day.equity["drawdown"] = round(
                day.equity["equity"] / peak_equity - 1.0, 6)
        c = self._persist_day(job_id, day, ts, engine=engine)
        for k in ("orders", "fills", "cash_ledger", "positions", "equity"):
            totals[k] += c[k]
        totals["rejected"] += day.rejected_count
        totals["filled"] += day.filled_count
        totals["waiting"] = totals.get("waiting", 0) + len(day.waiting)
        totals["limit_rejected"] = totals.get("limit_rejected", 0) + len(day.limit_audit)
        if day.limit_audit:
            totals.setdefault("limit_audit", []).extend(day.limit_audit)
        self.con.execute(
            "UPDATE job_runs SET heartbeat_at=?,trade_date=?,success_count=?,"
            "failed_count=? WHERE id=?",
            (_now(), date, totals["filled"], totals["rejected"], run_id))
        self.con.commit()
        if crash_after_days and (day_index + 1) >= int(crash_after_days):
            raise RuntimeError(
                f"[crash-sim] 已提交 {day_index + 1} 个交易日后模拟进程崩溃")
        return peak_equity

    def _run_daily(self, job: sqlite3.Row, *, df: Optional[pd.DataFrame],
                   events: Optional[pd.DataFrame], start: Optional[str],
                   end: Optional[str], trigger: str, data_source: Optional[Any],
                   resume: bool, market_meta: Optional[dict[str, str]],
                   crash_after_days: Optional[int],
                   stream_source: Optional[Any] = None) -> dict[str, Any]:
        job_id = job["id"]
        requested_start = start
        # 必须在插入本次 run 之前接管旧运行，否则会把当前 running 行误标为
        # superseded；成功收尾时也会清空 error_summary 作为防御。
        self._supersede_stale_runs(job_id)
        ts = _now()
        run_id = _uid("run", f"{job_id}:{ts}:{uuid.uuid4().hex}")
        lock_token = uuid.uuid4().hex
        last_run_id = job["last_run_id"]
        self.con.execute(
            "INSERT INTO job_runs(id,job_id,run_type,status,lock_token,trigger,"
            "started_at,heartbeat_at,retry_of_run_id,created_at) "
            "VALUES(?,?, 'daily_settle','running',?, ?, ?, ?, ?, ?)",
            (run_id, job_id, lock_token, trigger, ts, ts, last_run_id, ts))
        self.con.execute(
            "UPDATE paper_jobs SET status='running',"
            "started_at=COALESCE(started_at,?),updated_at=? WHERE id=?",
            (ts, ts, job_id))
        self.con.commit()
        perf_start = time.perf_counter()
        coverage: dict[str, Any] = {}
        dq_saved = False
        self._record_job_event(
            job_id, "run_started", run_id=run_id, status="running",
            message=f"{trigger} 开始执行", metrics={"trigger": trigger, "resume": resume},
        )
        self.log_handler.set_context(job_id=job_id, run_id=run_id)
        logger.info("paper run started job=%s run=%s trigger=%s resume=%s",
                    job_id, run_id, trigger, resume)

        try:
            # 先解析任务参数与不可变策略版本，供流式/非流式两条路径生成信号。
            start, end, params = self._resolve_range(job, start, end)
            version_row = self.con.execute(
                """
                SELECT sv.params_json, sv.risk_config_json, s.id AS strategy_id,
                       s.name AS strategy_name
                FROM strategy_versions sv
                JOIN strategies s ON s.id=sv.strategy_id
                WHERE sv.id=?
                """,
                (job["strategy_version_id"],),
            ).fetchone()
            version_config = {}
            if version_row and version_row["params_json"]:
                version_config = json.loads(version_row["params_json"])
            strategy_name = canonical_strategy_name(
                params.get("strategy")
                or version_config.get("strategy")
                or (version_row["strategy_name"] if version_row else "strict-lab"))
            strategy_params = (
                params.get("strategy_params")
                or version_config.get("strategy_params")
                or {}
            )
            if not isinstance(strategy_params, dict):
                strategy_params = {}
            risk = params.get("risk") or {}
            if not risk and version_row and version_row["risk_config_json"]:
                risk = json.loads(version_row["risk_config_json"])
            signal_source = (
                "ma_cross_close_approx" if strategy_name == "strict-lab"
                else f"{strategy_name}_research_close_approx"
            )
            signal_note = (
                "收盘均线金叉/死叉信号（合成/代理口径）；次日开盘按 T+1 撮合，"
                "无权威确认与公司行动主数据，成交约束为近似口径"
                if strategy_name == "strict-lab"
                else f"{strategy_name} 研究策略收盘信号；次日开盘按 T+1 近似撮合，"
                     "未含权威确认、公司行动、封单与真实冲击成本"
            )

            streaming = stream_source is not None
            if streaming:
                start, end, params = self._resolve_range(job, start, end)
                df = None
                events = None
                coverage = {
                    "codes": 0, "rows": 0, "first_date": None, "last_date": None,
                    "calendar_days": 0, "missing_code_dates": 0,
                    "per_code_missing": {}, "streaming": True,
                }
            else:
                df, events, _master, start, end, params = self._resolve_data(
                    job, df, events, None, start, end, data_source)
                if df is None or df.empty:
                    raise ValueError("daily 引擎需要非空行情 DataFrame")
                if events is None or events.empty:
                    events = generate_strategy_events(
                        df, strategy_name, strategy_params)
                events = self._attach_signal_ids(job_id, events)
                coverage = self._coverage_from_df(df)

            # 服务层兜底：真实数据源可能由 CLI/API 外部构造，必须按任务持久化
            # 的 job_universe 限池；all_active 或空池不做过滤。
            universe_codes = self._job_universe_codes(job_id)
            if job["universe_mode"] != "all_active" and universe_codes:
                allowed_codes = set(universe_codes)
                if streaming:
                    stream_source = CodeFilteredDayStream(
                        stream_source, allowed_codes
                    )
                else:
                    if df is not None and not df.empty and "wind_code" in df.columns:
                        normalized_codes = df["wind_code"].map(
                            lambda value: normalize_code(str(value))
                        )
                        df = df[normalized_codes.isin(allowed_codes)].copy()
                    if events is not None and not events.empty and "code" in events.columns:
                        normalized_event_codes = events["code"].map(
                            lambda value: normalize_code(str(value))
                        )
                        events = events[normalized_event_codes.isin(allowed_codes)].copy()

            watermark = self._daily_watermark(job_id)
            if watermark and not resume:
                raise ValueError(
                    "daily 引擎不能从已结算账本从头重放；请使用 resume 做增量续跑，"
                    "或先重置/新建模拟任务。")
            # resume 时日期列表在下方统一按 ``> watermark`` 过滤，显式传入的
            # start 早于水位不会导致重复处理；若窗口已全部结算，本次为幂等空跑。
            if streaming and resume and watermark:
                set_after = getattr(stream_source, "set_after_date", None)
                if callable(set_after):
                    set_after(watermark)

            costs = params.get("costs", DEFAULT_COSTS)
            liquidity = params.get("liquidity", DEFAULT_LIQUIDITY)
            portfolio = params.get("portfolio", {})

            # 行情源元信息（可复现）。
            if market_meta:
                self.con.execute(
                    "INSERT INTO job_parameters(id,job_id,param_key,param_value,"
                    "effective_from,created_at) VALUES(?,?, 'market_source',?,'1970-01-01',?) "
                    "ON CONFLICT(id) DO UPDATE SET param_value=excluded.param_value",
                    (_uid("jpar", f"{job_id}:market_source"), job_id,
                     json.dumps(market_meta, ensure_ascii=False), ts))

            # 从账本/持仓/挂单重建状态（崩溃恢复与幂等重放）。
            initial_cash = float(job["initial_cash"])
            cash = initial_cash + sum(
                float(r["amount"]) for r in self.con.execute(
                    "SELECT amount FROM cash_ledger WHERE job_id=?", (job_id,)))
            positions = [dict(r) for r in self.con.execute(
                "SELECT * FROM positions WHERE job_id=?", (job_id,))]
            pending = [dict(r) for r in self.con.execute(
                "SELECT * FROM orders WHERE job_id=? AND status='pending' "
                "ORDER BY intended_date,id", (job_id,))]

            engine = DailyPaperEngine(
                job_id, initial_cash=initial_cash,
                max_positions=int(portfolio.get("max_positions", job["max_positions"])),
                target_weight=float(portfolio.get("target_weight", job["target_weight"])),
                lot_size=int(portfolio.get("lot_size", job["lot_size"])),
                costs=costs, liquidity=liquidity, start=start, end=end,
                risk_config=risk)
            engine.load_state(cash, positions, pending)
            preclose_date = (
                watermark if resume and watermark
                else (str(start) if start and not resume else None)
            )
            if preclose_date:
                inclusive = bool(resume and watermark)
                if streaming:
                    engine._prev_close = stream_source.previous_closes(
                        preclose_date, inclusive=inclusive)
                elif not df.empty:
                    if inclusive:
                        wm = df[df["trade_date"].astype(str) == preclose_date]
                    else:
                        prior_dates = df.loc[
                            df["trade_date"].astype(str) < preclose_date,
                            "trade_date"].astype(str)
                        latest = prior_dates.max() if not prior_dates.empty else None
                        wm = df[df["trade_date"].astype(str) == latest] if latest else None
                    engine._prev_close = {
                        str(r.wind_code): float(r.close)
                        for r in (wm.itertuples(index=False) if wm is not None else [])
                    }

            version_id = job["strategy_version_id"]
            signal_generator = None
            if streaming:
                if hasattr(stream_source, "prepare"):
                    stream_source.prepare()
                if strategy_name == "strict-lab":
                    signal_generator = IncrementalMaCrossSignals(
                        fast=int(strategy_params.get("fast", 5)),
                        slow=int(strategy_params.get("slow", 10)))
                else:
                    signal_generator = RollingStrategySignals(
                        strategy_name, strategy_params)
                if resume and watermark:
                    warmup = getattr(stream_source, "warmup_days", None)
                    if callable(warmup):
                        for warm_day in warmup(
                                watermark,
                                lookback_days=signal_generator.slow):
                            signal_generator.update(
                                warm_day.df, warm_day.trade_date)
                initial_signals = 0
                code_count = int(getattr(stream_source, "code_count", 0) or 0)
            else:
                initial_signals = self._persist_signal_events(
                    job_id, version_id, events, ts,
                    signal_source=signal_source, exec_note=signal_note)
                code_count = int(df["wind_code"].nunique())

            totals = {"orders": 0, "fills": 0, "cash_ledger": 0,
                      "positions": 0, "equity": 0, "signals": initial_signals,
                      "codes": code_count,
                      "rejected": 0, "filled": 0,
                      "waiting": 0, "limit_rejected": 0, "limit_audit": []}
            peak_equity = 0.0
            last_date = watermark if resume and watermark else None

            stream_dates: list[str] = []
            if streaming:
                for i, stream_day in enumerate(stream_source.iter_days()):
                    date = stream_day.trade_date
                    stream_dates.append(date)
                    self._accumulate_stream_coverage(
                        coverage, date, stream_day.df)
                    if signal_generator is not None:
                        ev_today = signal_generator.update(stream_day.df, date)
                        ev_today = self._attach_signal_ids(job_id, ev_today)
                        totals["signals"] += self._persist_signal_events(
                            job_id, version_id, ev_today, ts,
                            signal_source=signal_source, exec_note=signal_note)
                    else:
                        ev_today = pd.DataFrame(columns=[
                            "code", "date", "side", "strength", "reason",
                            "signal_price"])
                    peak_equity = self._settle_daily_day(
                        job_id=job_id, run_id=run_id, ts=ts, engine=engine,
                        date=date, bars_df=stream_day.df,
                        next_date=stream_day.next_date,
                        events_today=ev_today, totals=totals,
                        peak_equity=peak_equity,
                        crash_after_days=crash_after_days, day_index=i)
                    last_date = date
            else:
                dates = sorted(df["trade_date"].astype(str).unique().tolist())
                if start:
                    dates = [d for d in dates if d >= str(start)]
                if end:
                    dates = [d for d in dates if d <= str(end)]
                if resume and watermark:
                    dates = [d for d in dates if d > watermark]
                grouped = {d: g for d, g in df.groupby("trade_date")}
                ev_by_date = {
                    d: g for d, g in events.groupby("date")
                } if not events.empty else {}
                for i, date in enumerate(dates):
                    g = grouped.get(date)
                    ev_today = ev_by_date.get(date, pd.DataFrame(
                        columns=["code", "date", "side", "strength", "reason",
                                 "signal_price"]))
                    next_date = dates[i + 1] if i + 1 < len(dates) else None
                    peak_equity = self._settle_daily_day(
                        job_id=job_id, run_id=run_id, ts=ts, engine=engine,
                        date=date, bars_df=g, next_date=next_date,
                        events_today=ev_today, totals=totals,
                        peak_equity=peak_equity,
                        crash_after_days=crash_after_days, day_index=i)
                    last_date = date

            if streaming:
                coverage = self._finalize_stream_coverage(coverage, stream_dates)
            data_quality = self._build_data_quality(
                job_id=job_id, engine=engine, coverage=coverage,
                market_meta=market_meta, totals=totals, last_date=last_date)
            self._upsert_parameter(
                job_id, "data_quality", data_quality,
                effective_from=last_date or "1970-01-01")
            dq_saved = True
            duration = round(time.perf_counter() - perf_start, 3)
            peak_rss = self._process_peak_rss_mb()
            market_rows = int((market_meta or {}).get("daily_rows") or 0)
            metrics = {
                **{k: v for k, v in totals.items() if k != "limit_audit"},
                "duration_seconds": duration,
                "peak_rss_mb": peak_rss,
                "market_rows": market_rows,
                "rows_per_second": round(market_rows / duration, 2) if duration and market_rows else None,
                "codes_per_second": round(totals["codes"] / duration, 2) if duration and totals["codes"] else None,
                "market": market_meta or {},
                "data_quality": {
                    "approximate": True,
                    "waiting_orders": data_quality["waiting_orders"],
                    "pending_orders_end": data_quality["pending_orders_end"],
                    "limit_rejects": data_quality["limit_rejects"],
                    "missing_code_dates": coverage.get("missing_code_dates"),
                },
            }
            with self.con:
                self.con.execute(
                    "UPDATE paper_jobs SET status='completed',last_trade_date=?,"
                    "last_run_id=?,stopped_at=NULL,updated_at=? WHERE id=?",
                    (last_date, run_id, _now(), job_id))
                self.con.execute(
                    "UPDATE job_runs SET status='success',finished_at=?,"
                    "trade_date=?,processed_codes=?,success_count=?,failed_count=0,"
                    "duration_seconds=?,peak_rss_mb=?,rows_per_second=?,"
                    "metrics_json=?,heartbeat_at=?,error_summary=NULL WHERE id=?",
                    (_now(), last_date, totals["codes"], totals["filled"],
                     duration, peak_rss, metrics["rows_per_second"],
                     json.dumps(metrics, ensure_ascii=False), _now(), run_id))
            self._record_job_event(
                job_id, "run_completed", run_id=run_id, status="completed",
                message=f"执行完成，结算至 {last_date}", metrics=metrics)
            logger.info("paper run completed job=%s run=%s last_date=%s filled=%s",
                        job_id, run_id, last_date, totals.get("filled", 0))
            notification = self._notify_run_terminal(
                job, run_id, "success", metrics=metrics, trade_date=last_date)
            return {
                "run_id": run_id, "job_id": job_id, "status": "completed",
                "engine": "daily", "last_trade_date": last_date,
                "notification": notification,
                "counts": totals, "performance": {
                    "duration_seconds": duration,
                    "peak_rss_mb": peak_rss,
                    "rows_per_second": metrics["rows_per_second"],
                },
                "resume": resume,
                "streaming": streaming,
                "watermark": last_date,
                "market": market_meta or {},
                "waiting": totals.get("waiting", 0),
                "rejects": totals.get("rejected", 0),
                "filled": totals.get("filled", 0),
                "limit_rejected": totals.get("limit_rejected", 0),
                "data_quality": data_quality,
                "checkpoint_note": (
                    "逐日状态机：按交易日提交 checkpoint；流式行情按日期批次读取，"
                    "resume 从最近已结算日之后增量处理，并从 orders/fills/positions/"
                    "cash_ledger 重建现金、持仓、可卖/冻结数量与 pending 挂单，"
                    "停牌/缺 bar 挂单保留并记录等待原因，幂等键防重复成交/记账。"),
            }
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
            # 崩溃/失败前尽力落盘已观测到的数据缺口与等待统计，供前端展示。
            if not dq_saved:
                try:
                    dq_totals = locals().get("totals") or {}
                    dq_engine = locals().get("engine")
                    dq_coverage = locals().get("coverage") or {}
                    dq_last = locals().get("last_date")
                    if dq_engine is not None:
                        dq = self._build_data_quality(
                            job_id=job_id, engine=dq_engine,
                            coverage=dq_coverage, market_meta=market_meta,
                            totals=dq_totals, last_date=dq_last)
                        self._upsert_parameter(job_id, "data_quality", dq)
                        dq_saved = True
                except Exception:  # noqa: BLE001 - 审计旁路失败不掩盖主异常
                    pass
            duration = round(time.perf_counter() - perf_start, 3)
            peak_rss = self._process_peak_rss_mb()
            with self.con:
                self.con.execute(
                    "UPDATE paper_jobs SET status='error',updated_at=? WHERE id=?",
                    (_now(), job_id))
                self.con.execute(
                    "UPDATE job_runs SET status='failed',finished_at=?,"
                    "duration_seconds=?,peak_rss_mb=?,heartbeat_at=?,error_summary=? "
                    "WHERE id=?",
                    (_now(), duration, peak_rss, _now(), err[:2000], run_id))
            self._record_job_event(
                job_id, "run_failed", run_id=run_id, status="error",
                message=err[:500],
                metrics={"duration_seconds": duration, "peak_rss_mb": peak_rss})
            self._notify_run_terminal(
                job, run_id, "failed", error=err,
                metrics={
                    "duration_seconds": duration,
                    "peak_rss_mb": peak_rss,
                },
                trade_date=locals().get("last_date"))
            logger.error("paper run failed job=%s run=%s: %s",
                         job_id, run_id, err, exc_info=True)
            raise
        finally:
            self.log_handler.clear_context()

    def _persist_bundle(self, job_id: str, bundle, events: pd.DataFrame,
                        run_id: str, ts: str) -> dict[str, int]:
        """事务内幂等写入；返回写入/去重计数。"""
        counts = {"orders": 0, "fills": 0, "cash_ledger": 0, "equity": 0,
                  "positions": 0, "signals": 0, "codes": 0}
        existing_cash = {
            r["id"] for r in self.con.execute(
                "SELECT id FROM cash_ledger WHERE job_id=?", (job_id,))
        }
        # 资金余额：已有流水余额 + 本次新增按日期累计。
        job_row = self.con.execute(
            "SELECT initial_cash,strategy_version_id FROM paper_jobs WHERE id=?",
            (job_id,)).fetchone()
        initial_cash = job_row["initial_cash"]
        version_id = job_row["strategy_version_id"]
        base_balance = float(initial_cash)
        base_balance += sum(
            float(r["amount"]) for r in self.con.execute(
                "SELECT amount FROM cash_ledger WHERE job_id=?", (job_id,)))

        with self.con:
            # 信号审计（可空字段以 NULL 落库）。
            if events is not None and not events.empty:
                for ev in events.itertuples(index=False):
                    kind = str(ev.side).lower()
                    direction = "sell" if kind in ("exit", "sell") else "buy"
                    sid = _uid("sig", f"{job_id}:{ev.code}:{ev.date}:{kind}")
                    cur = self.con.execute(
                        "INSERT OR IGNORE INTO signal_events(id,job_id,"
                        "strategy_version_id,wind_code,kind,direction,signal_date,"
                        "confirm_date,confirmed,executable,signal_price,strength,"
                        "reason,first_seen_at,confirm_mode,exec_note) "
                        "VALUES(?,?,?,?,?,?,?,?,'1','1',?,?,?,?,?,?)",
                        (sid, job_id, version_id, str(ev.code),
                         kind, direction, str(ev.date), str(ev.date),
                         float(getattr(ev, "signal_price", 0.0) or 0.0),
                         float(getattr(ev, "strength", 0.0) or 0.0),
                         str(getattr(ev, "reason", "") or ""), ts,
                         "strict_window_replay",
                         "旧版批量窗口重放路径（strict）：信号确认口径以策略适配器"
                         "为准；订单-信号关联在 daily 状态机路径完整保留。"))
                    counts["signals"] += cur.rowcount

            for o in bundle.orders:
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO orders(id,job_id,signal_event_id,"
                    "wind_code,side,order_type,intended_date,submit_date,fill_date,"
                    "status,reject_reason,requested_shares,filled_shares,limit_price,"
                    "avg_fill_price,fees,idempotency_key,created_at,updated_at) "
                    "VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (o["id"], job_id, o["wind_code"], o["side"], o["order_type"],
                     o["intended_date"], o["submit_date"], o["fill_date"], o["status"],
                     o["reject_reason"], o["requested_shares"], o["filled_shares"],
                     o["limit_price"], o["avg_fill_price"], o["fees"],
                     o["idempotency_key"], o["created_at"], o["updated_at"]))
                counts["orders"] += cur.rowcount

            for f in bundle.fills:
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO fills(id,order_id,job_id,wind_code,fill_date,"
                    "fill_price,shares,gross_amount,commission,stamp_tax,slippage_cost,"
                    "net_amount,liquidity_status,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f["id"], f["order_id"], job_id, f["wind_code"], f["fill_date"],
                     f["fill_price"], f["shares"], f["gross_amount"], f["commission"],
                     f["stamp_tax"], f["slippage_cost"], f["net_amount"],
                     f["liquidity_status"], f["created_at"]))
                counts["fills"] += cur.rowcount

            # 新增资金流水（计算 balance_after）。
            new_ledger = [c for c in bundle.cash_ledger if c["id"] not in existing_cash]
            new_ledger.sort(key=lambda c: (c["trade_date"], c["id"]))
            balance = base_balance
            for c in new_ledger:
                balance += float(c["amount"])
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO cash_ledger(id,job_id,trade_date,change_type,"
                    "amount,balance_after,ref_order_id,note,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (c["id"], job_id, c["trade_date"], c["change_type"], c["amount"],
                     round(balance, 2), c["ref_order_id"], c["note"], c["created_at"]))
                counts["cash_ledger"] += cur.rowcount

            for p in bundle.positions:
                cur = self.con.execute(
                    "INSERT INTO positions(id,job_id,wind_code,shares,available_shares,"
                    "avg_cost,cost_amount,last_price,market_value,unrealized_pnl,"
                    "realized_pnl,first_entry_date,last_update_date,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(job_id,wind_code) DO UPDATE SET shares=excluded.shares,"
                    "available_shares=excluded.available_shares,avg_cost=excluded.avg_cost,"
                    "cost_amount=excluded.cost_amount,last_price=excluded.last_price,"
                    "market_value=excluded.market_value,"
                    "unrealized_pnl=excluded.unrealized_pnl,"
                    "realized_pnl=excluded.realized_pnl,"
                    "first_entry_date=excluded.first_entry_date,"
                    "last_update_date=excluded.last_update_date,updated_at=excluded.updated_at",
                    (p["id"], job_id, p["wind_code"], p["shares"], p["available_shares"],
                     p["avg_cost"], p["cost_amount"], p["last_price"], p["market_value"],
                     p["unrealized_pnl"], p["realized_pnl"], p["first_entry_date"],
                     p["last_update_date"], p["updated_at"]))
                counts["positions"] += cur.rowcount

            for e in bundle.equity_snapshots:
                cur = self.con.execute(
                    "INSERT OR IGNORE INTO equity_snapshots(id,job_id,trade_date,cash,"
                    "market_value,equity,total_pnl,daily_return,drawdown,position_count,"
                    "gross_exposure,benchmark_equity,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (e["id"], job_id, e["trade_date"], e["cash"], e["market_value"],
                     e["equity"], e["total_pnl"], e["daily_return"], e["drawdown"],
                     e["position_count"], e["gross_exposure"], e["benchmark_equity"],
                     e["created_at"]))
                counts["equity"] += cur.rowcount

            counts["codes"] = len({o["wind_code"] for o in bundle.orders})
        return counts

    # ------------------------------------------------------------------ #
    # 清理（预览 / 软删除 / 物理删除 + 审计）
    # ------------------------------------------------------------------ #

    def preview_cleanup(self, job_id: str) -> dict[str, Any]:
        self._job_or_raise(job_id)
        counts = {t: self.con.execute(
            f"SELECT COUNT(*) FROM {t} WHERE job_id=?", (job_id,)).fetchone()[0]
            for t in _CHILD_TABLES}
        job = self.con.execute(
            "SELECT name,status,deleted_at FROM paper_jobs WHERE id=?", (job_id,)).fetchone()
        return {
            "job_id": job_id, "job_name": job["name"], "status": job["status"],
            "deleted_at": job["deleted_at"],
            "child_counts": counts,
            "soft_delete": "设置 deleted_at，列表默认隐藏；数据保留，可由管理员恢复。",
            "hard_delete": "物理删除该 job 的全部派生记录与任务行（策略版本保留）；"
                           "需 confirm_text 精确等于任务名，并写 cleanup_audit。",
            "protected": "不会删除只读行情库、原始数据、备份、源码或其他任务。",
        }

    def soft_delete_job(self, job_id: str) -> dict[str, Any]:
        job = self._job_or_raise(job_id)
        ts = _now()
        with self.con:
            self.con.execute("UPDATE paper_jobs SET deleted_at=?,updated_at=? WHERE id=?",
                             (ts, ts, job_id))
            # schema 约定作用域 job_derived；软删不物理删除任何行，仅置 deleted_at。
            self._audit("job_derived", job_id, job["name"], {},
                        {"soft_hidden": 1}, "soft-delete (no rows removed)")
        return {"ok": True, "job_id": job_id, "deleted_at": ts, "mode": "soft"}

    def hard_delete_job(self, job_id: str, confirm_text: str) -> dict[str, Any]:
        job = self._job_or_raise(job_id)
        expected = job["name"].strip()
        if confirm_text != expected and confirm_text != "DELETE":
            raise ValueError(
                f"物理删除需二次确认：confirm_text 必须精确等于任务名「{expected}」"
                "或大写 DELETE；已拒绝执行。")
        if db_mod.is_market_archive_path(self.db_path):
            raise PermissionError("禁止对只读行情库执行删除。")
        before = {t: self.con.execute(
            f"SELECT COUNT(*) FROM {t} WHERE job_id=?", (job_id,)).fetchone()[0]
            for t in _CHILD_TABLES}
        ts = _now()
        with self.con:
            for table in _HARD_DELETE_TABLES:
                self.con.execute(f"DELETE FROM {table} WHERE job_id=?", (job_id,))
            # job_runs 保留：外键 ON DELETE SET NULL，删除 paper_jobs 后 job_id 置空。
            self.con.execute("DELETE FROM paper_jobs WHERE id=?", (job_id,))
            self._audit("job_hard_delete", job_id, job["name"],
                        {t: before[t] for t in _HARD_DELETE_TABLES},
                        {"job_runs_retained_set_null": before.get("job_runs", 0)},
                        f"confirm={confirm_text}")
        return {"ok": True, "job_id": job_id, "mode": "hard",
                "deleted_counts": {t: before[t] for t in _HARD_DELETE_TABLES},
                "job_runs_retained": before.get("job_runs", 0), "audited": True}

    def reset_job_ledger(
        self, job_id: str, confirm_text: str, *,
        archive_dir: Optional[str | Path] = None,
    ) -> dict[str, Any]:
        """归档并清空单任务成交/资金/持仓/净值/信号，保留任务配置与运行审计。

        重置后任务回到 draft，可从 job 配置的完整日期窗口重新全量运行；
        历史派生数据先通过 SQLite online backup 归档，避免误删无法追溯。
        """
        job = self._job_or_raise(job_id)
        if job["status"] == "running":
            raise ValueError("任务正在运行，不能重置；请先停止或等待运行结束")
        expected = job["name"].strip()
        if confirm_text != expected and confirm_text != "RESET":
            raise ValueError(
                f"重置需二次确认：confirm_text 必须精确等于任务名「{expected}」"
                "或大写 RESET；已拒绝执行。")

        reset_tables = [
            "cash_ledger", "fills", "orders", "positions",
            "equity_snapshots", "signal_events",
        ]
        before = {
            t: self.con.execute(
                f"SELECT COUNT(*) FROM {t} WHERE job_id=?", (job_id,)).fetchone()[0]
            for t in reset_tables
        }
        runs_before = self.con.execute(
            "SELECT COUNT(*) FROM job_runs WHERE job_id=?", (job_id,)).fetchone()[0]

        ts = _now()
        archive_root = Path(archive_dir) if archive_dir else self.report_dir / "archives"
        archive_root.mkdir(parents=True, exist_ok=True)
        archive_path = archive_root / f"{job_id}-reset-{ts.replace(':', '-')}.sqlite"
        with sqlite3.connect(str(archive_path)) as dest:
            self.con.backup(dest)

        with self.con:
            for table in reset_tables:
                self.con.execute(f"DELETE FROM {table} WHERE job_id=?", (job_id,))
            # 数据缺口/近似口径属于本轮运行产物，重置后一并清除，避免旧报告误导。
            self.con.execute(
                "DELETE FROM job_parameters WHERE job_id=? "
                "AND param_key='data_quality'", (job_id,))
            self.con.execute(
                "UPDATE paper_jobs SET status='draft',started_at=NULL,"
                "stopped_at=NULL,last_trade_date=NULL,last_run_id=NULL,"
                "updated_at=? WHERE id=?",
                (ts, job_id))
        self._audit(
            "job_ledger_reset", job_id, job["name"], before,
            {"job_runs_retained": runs_before, "archive_path": str(archive_path)},
            confirm_text, backup_path=str(archive_path),
        )
        self._record_job_event(
            job_id, "ledger_reset", status="draft",
            message=f"账本已归档重置：{archive_path}",
            metrics={"deleted_counts": before, "archive_path": str(archive_path)},
        )
        return {
            "ok": True,
            "job_id": job_id,
            "mode": "reset_archive",
            "status": "draft",
            "archive_path": str(archive_path),
            "deleted_counts": before,
            "job_runs_retained": runs_before,
            "audited": True,
        }

    def _audit(self, scope: str, job_id: str, job_name: str,
               deleted: dict, retained: dict, confirm: str,
               *, backup_path: Optional[str] = None) -> None:
        self.con.execute(
            "INSERT INTO cleanup_audit(id,operated_at,operator,scope,job_id,"
            "job_name_snapshot,backup_path,deleted_counts_json,"
            "retained_counts_json,confirm_text,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (_uid("audit", f"{scope}:{job_id}:{_now()}"), _now(), self.operator,
             scope, job_id, job_name, backup_path,
             json.dumps(deleted, ensure_ascii=False),
             json.dumps(retained, ensure_ascii=False), confirm,
             "模拟盘账本重置/清理；未触碰行情库/备份/源码/其他任务"),
        )

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.con.execute(
            "SELECT * FROM cleanup_audit ORDER BY operated_at DESC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

    def _notify_run_terminal(
        self,
        job: sqlite3.Row,
        run_id: str,
        status: str,
        *,
        metrics: Optional[dict[str, Any]] = None,
        error: Optional[str] = None,
        trade_date: Optional[str] = None,
    ) -> dict[str, Any]:
        """投递模拟盘运行终态；未配置/未启用/投递失败都不影响主流程。"""
        if self.alert_on == "none":
            return {"status": "skipped", "reason": "paper_alerts_disabled"}
        if not self.alert_webhook_url:
            return {"status": "skipped", "reason": "alert_webhook_url_not_configured"}
        if status == "success" and self.alert_on != "all":
            return {"status": "skipped", "reason": "success_notify_disabled"}

        try:
            if self._webhook_delivery is None:
                self._webhook_delivery = WebhookDelivery(
                    self.alert_webhook_url,
                    state_dir=self.notify_state_dir,
                    poster=self._webhook_poster,
                )
            payload = {
                "event_type": "paper_job_run_terminal",
                "job_id": job["id"],
                "job_name": job["name"],
                "run_id": run_id,
                "status": status,
                "trade_date": trade_date,
                "metrics": metrics or {},
            }
            if error:
                payload["error_summary"] = str(error)[:2000]
            result = self._webhook_delivery.deliver(
                payload,
                fingerprint=f"paper-run:{run_id}:{status}",
                run_date=trade_date,
            )
            if result.get("status") in {"delivered", "failed", "skipped_duplicate"}:
                try:
                    self._record_job_event(
                        job["id"], "run_notification", run_id=run_id,
                        status=result.get("status"),
                        message=f"终态通知：{result.get('status')}",
                        metrics={"delivery": result},
                    )
                except Exception:  # noqa: BLE001 - 审计事件失败不掩盖投递结果
                    pass
            return result
        except Exception as exc:  # noqa: BLE001 - 通知是旁路能力
            logger.warning("paper terminal notification failed: %s", exc)
            return {
                "status": "failed",
                "reason": "notification_dispatch_error",
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }

    def _record_job_event(
        self, job_id: str, event_type: str, *, run_id: Optional[str] = None,
        status: Optional[str] = None, message: Optional[str] = None,
        metrics: Optional[dict[str, Any]] = None, commit: bool = True,
    ) -> str:
        event_id = _uid("jev", f"{job_id}:{event_type}:{_now()}:{uuid.uuid4().hex}")
        self.con.execute(
            "INSERT INTO job_events(id,job_id,run_id,event_type,status,message,"
            "metrics_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (event_id, job_id, run_id, event_type, status, message,
             json.dumps(metrics or {}, ensure_ascii=False), _now()))
        if commit:
            self.con.commit()
        return event_id

    @staticmethod
    def _process_peak_rss_mb() -> Optional[float]:
        try:
            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
        except Exception:  # noqa: BLE001 - 非 Linux/受限环境不影响主流程
            return None

    def list_job_events(self, job_id: str, limit: int = 100) -> list[dict[str, Any]]:
        self._job_or_raise(job_id)
        rows = self.con.execute(
            "SELECT * FROM job_events WHERE job_id=? "
            "ORDER BY created_at DESC,id DESC LIMIT ?",
            (job_id, min(500, max(1, int(limit))))).fetchall()
        return [dict(r) for r in rows]

    def annotate_run_performance(
        self, run_id: str, *, peak_rss_mb: Optional[float] = None,
        duration_seconds: Optional[float] = None,
        extra_metrics: Optional[dict[str, Any]] = None,
    ) -> None:
        row = self.con.execute(
            "SELECT metrics_json FROM job_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return
        try:
            metrics = json.loads(row["metrics_json"] or "{}")
        except json.JSONDecodeError:
            metrics = {}
        if peak_rss_mb is not None:
            metrics["sampled_peak_rss_mb"] = round(float(peak_rss_mb), 2)
        if duration_seconds is not None:
            metrics["wall_duration_seconds"] = round(float(duration_seconds), 3)
        if extra_metrics:
            metrics.update(extra_metrics)
        self.con.execute(
            "UPDATE job_runs SET peak_rss_mb=COALESCE(?,peak_rss_mb),"
            "duration_seconds=COALESCE(?,duration_seconds),metrics_json=? "
            "WHERE id=?",
            (peak_rss_mb, duration_seconds,
             json.dumps(metrics, ensure_ascii=False), run_id))
        self.con.commit()

    # ------------------------------------------------------------------ #
    # 报表
    # ------------------------------------------------------------------ #

    def build_report(self, job_ids: Optional[list[str]] = None) -> dict[str, Any]:
        if job_ids is None:
            job_ids = [r["id"] for r in self.con.execute(
                "SELECT id FROM paper_jobs WHERE deleted_at IS NULL ORDER BY created_at")]
        if not job_ids:
            raise ValueError("没有可生成报表的任务")
        paths = build_reports(self.con, job_ids, self.report_dir)
        return {"paths": {k: str(v) for k, v in paths.items()},
                "metrics": metrics_json(self.con, job_ids),
                "disclaimer": "历史/仿真研究，不自动下单，不承诺收益。"}

    def close(self) -> None:
        self.con.close()
