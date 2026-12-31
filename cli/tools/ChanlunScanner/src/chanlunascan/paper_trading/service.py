"""模拟盘任务服务：创建、运行、暂停/停止/续跑、幂等落库、清理审计。

设计要点
---------
* 所有业务表写入在单个 SQLite 事务内完成；订单/成交/资金/权益/持仓均使用
  确定性主键与 ``idempotency_key`` 唯一约束，重复运行同一窗口不会重复成交或记账。
* ``job_runs.trade_date`` 作为窗口级 checkpoint；``last_run_id`` 记录最近一次运行。
* 受当前严格引擎限制，**真正的逐日状态机/挂单恢复尚未实现**（见
  ``strategy_lab/adapter.py`` 文档“已知缺口 1”）。因此“续跑”采用
  “从 checkpoint 重算已配置窗口 + 幂等去重”的安全语义，而不是恢复引擎内部
  挂单状态；该限制在返回值与文档中显式标注，不伪装成增量状态续跑。
* 清理默认软删除（``paper_jobs.deleted_at``）；物理删除必须显式二次确认，
  且只删除指定 job 的派生数据，写 ``cleanup_audit``，并在连接层拒绝行情库。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from ..strategy_lab.adapter import BacktestRequest, run_backtest
from . import db as db_mod
from .reports import build_reports, metrics_json

_NS = uuid.UUID("1b5c7a9e-3f2d-4a6b-8c1e-9d0f2a4b6c8d")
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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _uid(prefix: str, key: str) -> str:
    return f"{prefix}_{uuid.uuid5(_NS, key).hex}"


class PaperService:
    """模拟盘任务服务。一个实例对应一个运行时 SQLite 库。"""

    def __init__(self, db_path: Optional[str | Path] = None,
                 *, report_dir: Optional[str | Path] = None,
                 operator: str = "local"):
        self.db_path = Path(db_mod.resolve_db_path(db_path))
        self.report_dir = Path(report_dir) if report_dir else self.db_path.parent / "reports"
        self.operator = operator
        self.con = db_mod.connect(self.db_path)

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

    def _job_counts(self, job_id: str) -> dict[str, int]:
        out = {}
        for table, col in [("orders", "id"), ("fills", "id"), ("positions", "id"),
                           ("cash_ledger", "id"), ("equity_snapshots", "id"),
                           ("job_runs", "id"), ("signal_events", "id")]:
            out[table] = self.con.execute(
                f"SELECT COUNT(*) FROM {table} WHERE job_id=?", (job_id,)).fetchone()[0]
        return out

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
        ]
        for section, sql, params in sections:
            rows = self.con.execute(sql, params).fetchall()
            job[section] = [dict(r) for r in rows]
        return job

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
        benchmark_code: Optional[str] = None,
        universe_mode: str = "multi",
    ) -> dict[str, Any]:
        if not name or not str(name).strip():
            raise ValueError("任务名称不能为空")
        if not universe:
            raise ValueError("股票池不能为空")
        costs = {**DEFAULT_COSTS, **(costs or {})}
        liquidity = {**DEFAULT_LIQUIDITY, **(liquidity or {})}
        risk = {**DEFAULT_RISK, **(risk or {})}
        ts = _now()
        job_id = _uid("job", f"{name}:{ts}:{uuid.uuid4().hex}")
        version_id = _uid("ver", f"{STRATEGY_ID}:{STRATEGY_VERSION}")

        with self.con:
            self.con.execute(
                "INSERT INTO strategies(id,name,description,created_at,updated_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                (STRATEGY_ID, strategy_name, "严格事件驱动策略实验引擎", ts, ts),
            )
            params_snapshot = {
                "strategy": strategy_name,
                "costs": costs, "liquidity": liquidity, "risk": risk,
                "portfolio": {
                    "initial_cash": initial_cash, "max_positions": max_positions,
                    "target_weight": target_weight, "lot_size": lot_size,
                    "entry_valid_days": entry_valid_days,
                    "exit_max_wait_days": exit_max_wait_days,
                },
                "date_range": {"start": start_date, "end": end_date},
            }
            self.con.execute(
                "INSERT INTO strategy_versions(id,strategy_id,version,params_json,created_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET params_json=excluded.params_json",
                (version_id, STRATEGY_ID, STRATEGY_VERSION,
                 json.dumps(params_snapshot, ensure_ascii=False), ts),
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
        return self.get_job(job_id)

    def start_job(self, job_id: str, *, df: Optional[pd.DataFrame] = None,
                  events: Optional[pd.DataFrame] = None,
                  master: Optional[pd.DataFrame] = None,
                  start: Optional[str] = None, end: Optional[str] = None,
                  trigger: str = "manual",
                  data_source: Optional[Any] = None) -> dict[str, Any]:
        """启动/重跑任务。``data_source`` 为可选可调用对象，返回 ``(df, events)``。"""
        job = self._job_or_raise(job_id)
        if job["status"] == "paused":
            raise ValueError("任务处于 paused，请先 resume 或 stop")
        return self._run(job, df=df, events=events, master=master,
                         start=start, end=end, trigger=trigger,
                         data_source=data_source, resume=False)

    def resume_job(self, job_id: str, *, df: Optional[pd.DataFrame] = None,
                   events: Optional[pd.DataFrame] = None,
                   master: Optional[pd.DataFrame] = None,
                   start: Optional[str] = None, end: Optional[str] = None,
                   data_source: Optional[Any] = None) -> dict[str, Any]:
        """续跑：从最近 checkpoint 窗口重算并幂等去重。

        注意：不是恢复引擎内部挂单状态（见模块文档）；已成交/已入账数据不会重复。
        """
        job = self._job_or_raise(job_id)
        if job["status"] not in ("paused", "stopped", "error", "completed", "draft"):
            raise ValueError(f"当前状态 {job['status']} 不可续跑")
        return self._run(job, df=df, events=events, master=master,
                         start=start, end=end, trigger="resume",
                         data_source=data_source, resume=True)

    # ------------------------------------------------------------------ #
    # 运行与幂等持久化
    # ------------------------------------------------------------------ #

    def _resolve_data(self, job: sqlite3.Row, df, events, master,
                      start, end, data_source):
        params = {r["param_key"]: json.loads(r["param_value"])
                  for r in self.con.execute(
                      "SELECT param_key,param_value FROM job_parameters WHERE job_id=?",
                      (job["id"],))}
        dr = params.get("date_range", {}) if isinstance(params.get("date_range"), dict) else {}
        start = start or dr.get("start")
        end = end or dr.get("end")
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
            req = BacktestRequest(
                events=events, df=df, master=master, start=start, end=end,
                initial_cash=float(job["initial_cash"]),
                max_positions=int(job["max_positions"]),
                target_weight=float(job["target_weight"]),
                lot_size=int(job["lot_size"]),
                entry_valid_days=int(job["entry_valid_days"]),
                exit_max_wait_days=int(job["exit_max_wait_days"]),
                costs=costs, liquidity=liquidity, risk=risk,
                strategy_name="strict-lab", scenario="paper", job_id=job_id,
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
                    "processed_codes=?,success_count=?,failed_count=0,heartbeat_at=? "
                    "WHERE id=?",
                    (_now(), last_date, counts["codes"], counts["codes"],
                     _now(), run_id))
            return {
                "run_id": run_id, "job_id": job_id, "status": "completed",
                "last_trade_date": last_date,
                "trades": int(len(result.trades)),
                "rejects": int(len(result.rejects)),
                "counts": counts,
                "resume": resume,
                "checkpoint_note": (
                    "窗口级 checkpoint 已更新；真正逐日状态机/挂单恢复尚未实现，"
                    "续跑采用幂等重算去重。"),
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
            raise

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
                        "reason,first_seen_at) VALUES(?,?,?,?,?,?,?,?,'1','1',?,?,?,?)",
                        (sid, job_id, version_id, str(ev.code),
                         kind, direction, str(ev.date), str(ev.date),
                         float(getattr(ev, "signal_price", 0.0) or 0.0),
                         float(getattr(ev, "strength", 0.0) or 0.0),
                         str(getattr(ev, "reason", "") or ""), ts))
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

    def _audit(self, scope: str, job_id: str, job_name: str,
               deleted: dict, retained: dict, confirm: str) -> None:
        self.con.execute(
            "INSERT INTO cleanup_audit(id,operated_at,operator,scope,job_id,"
            "job_name_snapshot,deleted_counts_json,retained_counts_json,confirm_text,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (_uid("audit", f"{scope}:{job_id}:{_now()}"), _now(), self.operator,
             scope, job_id, job_name, json.dumps(deleted, ensure_ascii=False),
             json.dumps(retained, ensure_ascii=False), confirm,
             "模拟盘清理；未触碰行情库/备份/源码/其他任务"),
        )

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.con.execute(
            "SELECT * FROM cleanup_audit ORDER BY operated_at DESC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]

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
