"""统一回测 / 模拟盘复用适配层（研究用途，不自动下单）。

本层把严格事件驱动引擎 :mod:`chanlunascan.strategy_lab.bt.engine` 包装为
与未来模拟盘服务、任务对比、持久化落库对齐的稳定接口：

* :class:`BacktestRequest` / :class:`BacktestResult`：一次回测的输入输出；
* :func:`run_backtest`：接受已构造的 :class:`~chanlunascan.strategy_lab.bt.data.PanelData`
  或长表 DataFrame（合成/离线数据均可，不连真实数据库）；
* :class:`PaperRecordBundle`：把引擎成交/拒单/权益映射为
  ``paper_trading_schema.sql`` 的 orders/fills/positions/cash_ledger/
  equity_snapshots 记录字典（只生成记录，不写数据库）；
* :class:`Checkpoint`：checkpoint 序列化 DTO；
* :class:`PortfolioStepper` / :class:`DailyEngine`：**后续逐日推进的接口边界**。

已知缺口（本轮不实现，禁止伪装成已完成）
------------------------------------------
1. **真·逐日推进 / 流式批处理未抽取**：``bt.engine.run_portfolio`` 目前是
   封闭的 ``for today in dates`` 批量循环，``cash`` / ``positions`` /
   ``pending_entries`` / ``pending_exits`` / ``equity_rows`` 等是函数内局部
   状态，无法在两个交易日之间暂停、恢复或插入盘中风控。
   :class:`DailyEngine.advance_day` 因此显式抛出 ``NotImplementedError``。
   抽取方案：把上述闭包状态收敛为 ``PortfolioState``（或复用
   ``chanlunascan.portfolio.book.PortfolioBook`` 的账本语义），将日循环的
   四个阶段（开盘退出 / 开盘入场 / 盘中风控 / 收盘信号 / 盯市）拆成
   ``_open_exits``、``_open_entries``、``_intraday_risk``、
   ``_close_signals``、``_mark_to_market`` 方法，``advance_day`` 只编排
   单日；``run_portfolio`` 退化为循环调用。抽取后必须保持现有合成测试与
   280 条基线测试全绿。
2. **checkpoint 仅为期末快照**：:class:`Checkpoint` 可序列化引擎产出的
   期末现金/持仓/权益尾部，但**不能**恢复批量引擎的挂单/尝试计数等中途
   状态；真正的断点续跑依赖缺口 1 完成。
3. **完整模拟盘服务未实现**：无 HTTP/WebSocket、任务调度、订单状态机
   （partial/canceled）、部分成交、撤单、T+1 交收、真实行情推送与盘中
   估值。``schema/migrations/paper_trading_schema.sql`` 是持久化 DDL 草案，
   本层不创建生产数据库、不执行迁移写入。
4. **费用拆分是近似重算**：引擎成交行只保存买入佣金与“卖出佣金+印花税”
   合计；:class:`PaperRecordBundle` 按请求费率重算 commission/stamp，
   滑点成本按成交价相对开盘价的近似口径估算，精确拆分需引擎在成交时
   分别落字段（见 TODO）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import pandas as pd

from .bt.data import (
    DATE_COL,
    CODE_COL,
    PanelData,
    _normalize_frame,
    _split_series,
    add_liquidity,
    master_lookup,
)
from .bt.engine import build_market_index, run_portfolio

SCHEMA_VERSION = 1
_NS = uuid.UUID("1b5c7a9e-3f2d-4a6b-8c1e-9d0f2a4b6c8d")


def _id(prefix: str, key: str) -> str:
    """确定性 UUID（同一幂等键重复生成同一 ID），便于重跑对账。"""
    return f"{prefix}_{uuid.uuid5(_NS, key).hex}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 请求 / 结果
# ---------------------------------------------------------------------------


@dataclass
class BacktestRequest:
    """一次严格回测的统一输入。

    费用/组合/流动性/风控字段与 ``bt/config.json`` 的同名段落一致；
    未提供时使用引擎默认值（与原工程 base 情景一致）。
    """

    events: pd.DataFrame | None = None
    """信号事件长表：code/date/side(entry|exit)/strength/reason/signal_price。"""

    panel: PanelData | None = None
    """已构造的行情面板（与 ``df`` 二选一；优先使用）。"""

    df: pd.DataFrame | None = None
    """原始行情长表（wind_code/trade_date/open/high/low/close/volume/...）。"""

    master: pd.DataFrame | None = None
    """证券主数据（name/exchange/is_st/board）；为空时按代码前缀推断板块。"""

    start: str | None = None
    end: str | None = None
    initial_cash: float = 10_000_000.0
    initial_state: dict[str, Any] | None = None
    """跨窗口续跑时的期末现金、持仓、挂单状态；None 表示从空组合开始。"""
    max_positions: int = 20
    target_weight: float = 0.05
    lot_size: int = 100
    entry_valid_days: int = 5
    exit_max_wait_days: int = 15
    costs: dict[str, float] = field(default_factory=lambda: {
        "buy_commission": 0.00025,
        "sell_commission": 0.00025,
        "stamp_sell": 0.0005,
        "slippage": 0.0005,
        "min_commission": 5.0,
    })
    liquidity: dict[str, Any] = field(default_factory=lambda: {
        "amount_window": 20,
        "min_amount": 20_000_000,
        "max_turnover": 30.0,
        "use_volume_proxy": True,
        "require_liquidity": True,
    })
    risk: dict[str, Any] = field(default_factory=lambda: {
        "stop_loss": None, "take_profit": None,
        "trailing_pct": None, "max_hold_bars": None,
    })
    strategy_name: str = "adapter"
    scenario: str = "base"
    signal_source: str = "strategy"
    job_id: str = "research"
    """可选：关联模拟盘任务 ID，仅用于记录幂等键/外键映射，不写库。"""
    compute_metrics: bool = False
    """是否额外调用 ``bt.metrics`` 计算汇总指标（需要权益/成交数据）。"""

    def portfolio_cfg(self) -> dict[str, Any]:
        return {
            "initial_cash": self.initial_cash,
            "max_positions": self.max_positions,
            "target_weight": self.target_weight,
            "lot_size": self.lot_size,
            "entry_valid_days": self.entry_valid_days,
            "exit_max_wait_days": self.exit_max_wait_days,
        }


@dataclass
class BacktestResult:
    """统一回测结果；``raw`` 保留引擎原始返回，避免信息丢失。"""

    equity: pd.DataFrame
    trades: pd.DataFrame
    rejects: pd.DataFrame
    outcomes: dict[str, int]
    positions_end: list[dict[str, Any]]
    raw: dict[str, Any]
    metrics: dict[str, Any] | None = None
    paper: "PaperRecordBundle | None" = None

    @property
    def final_cash(self) -> float:
        if self.equity.empty:
            return float("nan")
        return float(self.equity.iloc[-1]["cash"])

    @property
    def final_equity(self) -> float:
        if self.equity.empty:
            return float("nan")
        return float(self.equity.iloc[-1]["equity"])


# ---------------------------------------------------------------------------
# 面板构造
# ---------------------------------------------------------------------------


def panel_from_dataframe(
    df: pd.DataFrame,
    master: pd.DataFrame | None = None,
    *,
    adjustment_type: str = "0",
    liquidity_cfg: dict | None = None,
    source: str = "adapter_dataframe",
) -> PanelData:
    """把离线长表构造成引擎可用的 :class:`PanelData`。

    会执行列名标准化、按代码/复权拆分，并逐序列计算流动性字段
    （``eff_amount_ma`` / ``liq_status`` / ``liquidity_ok`` /
    ``turnover_abnormal``）。不访问任何数据库或网络。
    """
    if df is None or df.empty:
        raise ValueError("panel_from_dataframe 需要非空 DataFrame")
    norm = _normalize_frame(df)
    if norm.empty:
        raise ValueError("标准化后行情为空（检查 open/high/low/close/trade_date/wind_code）")
    norm["adjustment_type"] = str(adjustment_type)
    series = _split_series(norm)
    liq_cfg = liquidity_cfg or {}
    enriched: dict[tuple[str, str], pd.DataFrame] = {}
    for key, g in series.items():
        enriched[key] = add_liquidity(g, liq_cfg)
    dates = sorted(norm[DATE_COL].astype(str).unique().tolist())
    if master is None or master.empty:
        master = pd.DataFrame(
            columns=["wind_code", "name", "exchange", "is_st", "board"])
    else:
        master = master.copy()
        master["wind_code"] = master["wind_code"].astype(str)
    return PanelData(
        series=enriched,
        master=master,
        dates=dates,
        primary_adj=str(adjustment_type),
        source=source,
        quality={"rows": int(len(norm)), "n_codes": norm[CODE_COL].nunique(),
                 "date_min": dates[0] if dates else None,
                 "date_max": dates[-1] if dates else None},
    )


def _resolve_panel(req: BacktestRequest) -> PanelData:
    if req.panel is not None:
        return req.panel
    if req.df is not None:
        return panel_from_dataframe(
            req.df, req.master, liquidity_cfg=req.liquidity)
    raise ValueError("BacktestRequest 需要 panel 或 df 之一")


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def run_backtest(req: BacktestRequest) -> BacktestResult:
    """运行一次严格引擎回测（批量），返回统一结果与 paper 记录映射。

    本函数不连数据库/网络、不写源 SQLite、不自动下单。
    """
    panel = _resolve_panel(req)
    bars, idx_of = build_market_index(panel)
    lookup = master_lookup(panel)

    events = req.events
    if events is None:
        events = pd.DataFrame(
            columns=["code", "date", "side", "strength", "reason", "signal_price"])

    raw = run_portfolio(
        panel, bars, idx_of, events,
        risk=req.risk,
        costs=req.costs,
        portfolio_cfg=req.portfolio_cfg(),
        liq_cfg=req.liquidity,
        master_lookup=lookup,
        start=req.start,
        end=req.end,
        strategy_name=req.strategy_name,
        scenario=req.scenario,
        signal_source=req.signal_source,
        initial_state=req.initial_state,
    )

    metrics = None
    if req.compute_metrics and not raw["equity"].empty:
        try:
            from .bt.metrics import equity_metrics  # 延迟导入（matplotlib 非必需）
            metrics = equity_metrics(
                raw["equity"],
                raw["trades"],
                req.initial_cash,
                label=req.strategy_name,
            )
        except Exception as exc:  # noqa: BLE001 - 指标失败不影响主结果
            metrics = {"error": f"metrics unavailable: {exc}"}

    result = BacktestResult(
        equity=raw["equity"], trades=raw["trades"], rejects=raw["rejects"],
        outcomes=raw["outcomes"], positions_end=raw["positions_end"],
        raw=raw, metrics=metrics,
    )
    result.paper = PaperRecordBundle.from_result(req, result)
    return result


# ---------------------------------------------------------------------------
# 持久化记录映射（对齐 schema/migrations/paper_trading_schema.sql）
# ---------------------------------------------------------------------------


class PaperRecordBundle:
    """引擎结果 -> 模拟盘业务表记录（纯字典，不执行 INSERT）。

    字段名与 DDL 对齐；``id`` 为确定性 UUID，``idempotency_key`` 与
    orders 表唯一约束一致，便于重跑幂等。金额单位为元，应用层落库时
    建议用 Decimal/分 做精度兜底（schema 注释同样建议）。
    """

    def __init__(self, orders: list[dict], fills: list[dict],
                 positions: list[dict], cash_ledger: list[dict],
                 equity_snapshots: list[dict], rejects: list[dict]):
        self.orders = orders
        self.fills = fills
        self.positions = positions
        self.cash_ledger = cash_ledger
        self.equity_snapshots = equity_snapshots
        self.rejects = rejects

    @classmethod
    def from_result(cls, req: BacktestRequest, res: BacktestResult) -> "PaperRecordBundle":
        job = req.job_id
        ts = _now()
        orders: list[dict] = []
        fills: list[dict] = []
        ledger: list[dict] = []

        costs = req.costs
        sell_comm_rate = float(costs.get("sell_commission", 0.00025))
        buy_comm_rate = float(costs.get("buy_commission", 0.00025))
        stamp_rate = float(costs.get("stamp_sell", 0.0005))
        slip = float(costs.get("slippage", 0.0005))
        min_comm = float(costs.get("min_commission", 5.0))

        def _commission(notional: float, rate: float) -> float:
            c = notional * rate
            return max(c, min_comm) if min_comm > 0 else c

        tr = res.trades
        if tr is not None and not tr.empty:
            for r in tr.itertuples(index=False):
                code = str(r.code)
                sig = str(getattr(r, "entry_signal_date", "") or "")
                # ---- 入场腿 ----
                buy_notional = int(r.shares) * float(r.entry_price)
                buy_comm = _commission(buy_notional, buy_comm_rate)
                buy_key = f"{job}:{code}:{sig}:buy:{r.entry_date}"
                buy_order_id = _id("ord", buy_key)
                buy_fill_id = _id("fill", buy_key)
                orders.append({
                    "id": buy_order_id, "job_id": job, "signal_event_id": None,
                    "wind_code": code, "side": "buy",
                    "order_type": "market_open",
                    "intended_date": r.entry_date, "submit_date": r.entry_date,
                    "fill_date": r.entry_date, "status": "filled",
                    "reject_reason": None,
                    "requested_shares": int(r.shares), "filled_shares": int(r.shares),
                    "limit_price": None, "avg_fill_price": float(r.entry_price),
                    "fees": round(buy_comm, 2),
                    "idempotency_key": buy_key,
                    "created_at": ts, "updated_at": ts,
                })
                fills.append({
                    "id": buy_fill_id, "order_id": buy_order_id, "job_id": job,
                    "wind_code": code, "fill_date": r.entry_date,
                    "fill_price": float(r.entry_price), "shares": int(r.shares),
                    "gross_amount": round(buy_notional, 2),
                    "commission": round(buy_comm, 2), "stamp_tax": 0.0,
                    "slippage_cost": round(
                        buy_notional * slip / (1.0 + slip), 2),
                    "net_amount": round(-(buy_notional + buy_comm), 2),
                    "liquidity_status": getattr(r, "liquidity_status", None),
                    "created_at": ts,
                })
                ledger.append({
                    "id": _id("cash", buy_key), "job_id": job,
                    "trade_date": r.entry_date, "change_type": "buy",
                    "amount": round(-(buy_notional + buy_comm), 2),
                    "balance_after": None,
                    "ref_order_id": buy_order_id,
                    "note": "买入成交（含佣金；滑点成本为近似估算）",
                    "created_at": ts,
                })

                # ---- 出场腿 ----
                sell_notional = int(r.shares) * float(r.exit_price)
                sell_comm = _commission(sell_notional, sell_comm_rate)
                stamp = sell_notional * stamp_rate
                sell_key = f"{job}:{code}:{sig}:sell:{r.exit_date}"
                sell_order_id = _id("ord", sell_key)
                orders.append({
                    "id": sell_order_id, "job_id": job, "signal_event_id": None,
                    "wind_code": code, "side": "sell",
                    "order_type": "market_open",
                    "intended_date": r.exit_date, "submit_date": r.exit_date,
                    "fill_date": r.exit_date, "status": "filled",
                    "reject_reason": None,
                    "requested_shares": int(r.shares), "filled_shares": int(r.shares),
                    "limit_price": None, "avg_fill_price": float(r.exit_price),
                    "fees": round(sell_comm + stamp, 2),
                    "idempotency_key": sell_key,
                    "created_at": ts, "updated_at": ts,
                })
                fills.append({
                    "id": _id("fill", sell_key), "order_id": sell_order_id,
                    "job_id": job, "wind_code": code,
                    "fill_date": r.exit_date, "fill_price": float(r.exit_price),
                    "shares": int(r.shares),
                    "gross_amount": round(sell_notional, 2),
                    "commission": round(sell_comm, 2),
                    "stamp_tax": round(stamp, 2),
                    "slippage_cost": round(
                        sell_notional * slip / (1.0 - slip), 2),
                    "net_amount": round(sell_notional - sell_comm - stamp, 2),
                    "liquidity_status": getattr(r, "liquidity_status", None),
                    "created_at": ts,
                })
                ledger.append({
                    "id": _id("cash", sell_key), "job_id": job,
                    "trade_date": r.exit_date, "change_type": "sell",
                    "amount": round(sell_notional - sell_comm - stamp, 2),
                    "balance_after": None,
                    "ref_order_id": sell_order_id,
                    "note": "卖出成交（佣金+印花税；滑点成本为近似估算）",
                    "created_at": ts,
                })

        # 拒单 -> rejected orders（不含成交）
        rejects: list[dict] = []
        rj = res.rejects
        if rj is not None and not rj.empty:
            for r in rj.itertuples(index=False):
                intended = getattr(r, "attempt_date", None) or getattr(r, "signal_date", None)
                key = (f"{job}:{r.code}:{r.signal_date}:{r.side}:"
                       f"{intended}:{getattr(r, 'attempt', 0)}")
                orders.append({
                    "id": _id("ord", key), "job_id": job, "signal_event_id": None,
                    "wind_code": str(r.code), "side": str(r.side),
                    "order_type": "market_open",
                    "intended_date": str(intended) if intended else None,
                    "submit_date": str(r.signal_date), "fill_date": None,
                    "status": "rejected",
                    "reject_reason": str(r.reason),
                    "requested_shares": None, "filled_shares": 0,
                    "limit_price": None, "avg_fill_price": None, "fees": 0.0,
                    "idempotency_key": key,
                    "created_at": ts, "updated_at": ts,
                })
                rejects.append({
                    "id": _id("rej", key), "job_id": job,
                    "wind_code": str(r.code), "signal_date": str(r.signal_date),
                    "attempt_date": str(intended) if intended else None,
                    "side": str(r.side), "reason": str(r.reason),
                    "detail": getattr(r, "detail", None),
                    "attempt": int(getattr(r, "attempt", 0) or 0),
                })

        # 期末仍持仓：引擎的 trades 只含已平仓往返，因此未平仓的买入腿不会出现在
        # 上面的循环里。这里补写其 order/fill/cash_ledger，保证资金流水与权益现金
        # 口径一致；键确定性，重跑幂等。
        for p in res.positions_end:
            code = str(p["code"])
            shares = int(p["shares"])
            entry_price = float(p["entry_price"])
            entry_date = str(p.get("entry_date") or "")
            notional = shares * entry_price
            entry_cost = float(p.get("entry_cost", notional))
            buy_comm = round(max(entry_cost - notional, 0.0), 2)
            open_key = f"{job}:{code}:open:{entry_date}"
            open_order_id = _id("ord", open_key)
            orders.append({
                "id": open_order_id, "job_id": job, "signal_event_id": None,
                "wind_code": code, "side": "buy", "order_type": "market_open",
                "intended_date": entry_date, "submit_date": entry_date,
                "fill_date": entry_date, "status": "filled",
                "reject_reason": None,
                "requested_shares": shares, "filled_shares": shares,
                "limit_price": None, "avg_fill_price": entry_price,
                "fees": buy_comm,
                "idempotency_key": open_key,
                "created_at": ts, "updated_at": ts,
            })
            fills.append({
                "id": _id("fill", open_key), "order_id": open_order_id,
                "job_id": job, "wind_code": code, "fill_date": entry_date,
                "fill_price": entry_price, "shares": shares,
                "gross_amount": round(notional, 2), "commission": buy_comm,
                "stamp_tax": 0.0,
                "slippage_cost": round(notional * slip / (1.0 + slip), 2),
                "net_amount": round(-entry_cost, 2),
                "liquidity_status": p.get("liquidity_status"),
                "created_at": ts,
            })
            ledger.append({
                "id": _id("cash", open_key), "job_id": job,
                "trade_date": entry_date, "change_type": "buy",
                "amount": round(-entry_cost, 2),
                "balance_after": None,
                "ref_order_id": open_order_id,
                "note": "未平仓买入成交（含佣金；滑点成本为近似估算）",
                "created_at": ts,
            })

        # 期末持仓（引擎口径：未平仓，按最后可得收盘盯市）
        positions: list[dict] = []
        for p in res.positions_end:
            code = str(p["code"])
            shares = int(p["shares"])
            entry_price = float(p["entry_price"])
            entry_cost = float(p.get("entry_cost", shares * entry_price))
            positions.append({
                "id": _id("pos", f"{job}:{code}"), "job_id": job,
                "wind_code": code, "shares": shares,
                # A 股 T+1：引擎未逐日跟踪可卖数量，保守置 0，待缺口 1 完成后修正
                "available_shares": 0,
                "avg_cost": round(entry_cost / shares, 4) if shares else 0.0,
                "cost_amount": round(entry_cost, 2),
                "last_price": None,
                "market_value": None,
                "unrealized_pnl": None,
                "realized_pnl": 0.0,
                "first_entry_date": p.get("entry_date"),
                "last_update_date": p.get("last_date"),
                "updated_at": ts,
            })

        # 每日权益快照（唯一键 job+trade_date）
        equity_snapshots: list[dict] = []
        eq = res.equity
        if eq is not None and not eq.empty:
            running_peak = 0.0
            for r in eq.itertuples(index=False):
                equity = float(r.equity)
                running_peak = max(running_peak, equity)
                drawdown = equity / running_peak - 1.0 if running_peak > 0 else 0.0
                equity_snapshots.append({
                    "id": _id("eq", f"{job}:{r.date}"),
                    "job_id": job, "trade_date": str(r.date),
                    "cash": round(float(r.cash), 2),
                    "market_value": round(float(r.position_value), 2),
                    "equity": round(equity, 2),
                    "total_pnl": round(equity - req.initial_cash, 2),
                    "daily_return": float(getattr(r, "daily_return", 0.0) or 0.0),
                    "drawdown": round(drawdown, 6),
                    "position_count": int(r.n_positions),
                    "gross_exposure": float(r.gross_exposure),
                    "benchmark_equity": None,
                    "created_at": ts,
                })

        return cls(orders, fills, positions, ledger, equity_snapshots, rejects)

    def as_tables(self) -> dict[str, list[dict]]:
        """返回与 schema 表名对应的字典：orders/fills/positions/cash_ledger/
        equity_snapshots（rejects 为引擎扩展审计表，schema 无对应表）。"""
        return {
            "orders": self.orders,
            "fills": self.fills,
            "positions": self.positions,
            "cash_ledger": self.cash_ledger,
            "equity_snapshots": self.equity_snapshots,
        }


# ---------------------------------------------------------------------------
# Checkpoint（期末快照；真正断点续跑待缺口 1）
# ---------------------------------------------------------------------------


@dataclass
class Checkpoint:
    """引擎期末状态的可序列化快照。

    .. warning::
        当前仅保存结果级字段（现金、持仓、权益尾部、成交/拒单计数）。
        批量引擎的挂单与尝试计数等中途状态未暴露，因此
        :meth:`from_dict` 重建的是 DTO 而非可续跑引擎；真正的
        checkpoint/resume 依赖 ``DailyEngine`` 抽取（见模块文档缺口 1）。
    """

    job_id: str
    last_date: str | None
    cash: float
    positions: list[dict[str, Any]]
    equity_tail: list[dict[str, Any]]
    trades_count: int
    rejects_count: int
    updated_at: str
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "last_date": self.last_date,
            "cash": self.cash,
            "positions": self.positions,
            "equity_tail": self.equity_tail,
            "trades_count": self.trades_count,
            "rejects_count": self.rejects_count,
            "updated_at": self.updated_at,
        }

    def to_json(self, path: str | Path) -> Path:
        import json
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                     encoding="utf-8")
        return p

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Checkpoint":
        return cls(
            job_id=str(data["job_id"]),
            last_date=data.get("last_date"),
            cash=float(data.get("cash", 0.0)),
            positions=list(data.get("positions", [])),
            equity_tail=list(data.get("equity_tail", [])),
            trades_count=int(data.get("trades_count", 0)),
            rejects_count=int(data.get("rejects_count", 0)),
            updated_at=str(data.get("updated_at", "")),
            schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
        )

    @classmethod
    def from_result(cls, req: BacktestRequest, res: BacktestResult,
                    tail: int = 20) -> "Checkpoint":
        eq_tail = []
        if not res.equity.empty:
            eq_tail = res.equity.tail(tail).to_dict("records")
        return cls(
            job_id=req.job_id,
            last_date=str(res.equity.iloc[-1]["date"]) if not res.equity.empty else None,
            cash=res.final_cash if not res.equity.empty else req.initial_cash,
            positions=res.positions_end,
            equity_tail=eq_tail,
            trades_count=int(len(res.trades)),
            rejects_count=int(len(res.rejects)),
            updated_at=_now(),
        )


# ---------------------------------------------------------------------------
# 逐日推进接口边界（本轮不实现真流式）
# ---------------------------------------------------------------------------


class PortfolioStepper(Protocol):
    """逐日推进协议：模拟盘日终结算 / 流式批处理的目标接口。

    实现方需保证：

    * ``advance_day`` 只处理一个交易日（T 日信号 -> T+1 开盘成交的口径
      由内部状态机保证），可被调度器按交易日串行调用；
    * 每日推进后可 :meth:`checkpoint` 落盘（订单/成交/持仓/权益/挂单/
      尝试次数），重启后 :meth:`restore` 续跑；
    * 成交记录与 ``paper_trading_schema.sql`` 对齐，幂等键防重复入账。
    """

    def advance_day(self, trade_date: str, signals: pd.DataFrame | None = None) -> dict:
        """推进单个交易日，返回当日成交/拒单/权益摘要。"""
        ...

    def checkpoint(self) -> Checkpoint:
        """导出可持久化 checkpoint。"""
        ...

    def restore(self, checkpoint: Checkpoint) -> None:
        """从 checkpoint 恢复内部状态（含未成交挂单）。"""
        ...


class DailyEngine:
    """逐日推进引擎的**预留边界**。

    当前 :meth:`advance_day` 明确不可用：严格引擎仍是一次性批量循环，
    尚未抽取单日状态机（见模块文档“已知缺口 1”）。调用会得到
    ``NotImplementedError``，而不是被伪装成已支持的逐日回测。

    抽取完成后，本类将持有与 ``run_portfolio`` 相同的费用/组合/流动性
    配置和 ``PortfolioState``，并实现 :class:`PortfolioStepper`；
    ``run_backtest`` 可保持“循环调用 advance_day 直至结束”的等价行为。
    """

    def __init__(self, request: BacktestRequest):
        self.request = request
        self._state: dict[str, Any] | None = None

    def advance_day(self, trade_date: str,
                   signals: pd.DataFrame | None = None) -> dict:
        raise NotImplementedError(
            "DailyEngine.advance_day 尚未实现：bt.engine.run_portfolio 仍是"
            "封闭批量循环，需先抽取 PortfolioState 与单日四阶段方法。"
            "本轮请使用 run_backtest 做整段历史回测；详见 adapter.py 文档"
            "“已知缺口 1”与 docs/strategy-backtest/IMPORT_MANIFEST.md。"
        )

    def checkpoint(self) -> Checkpoint:
        raise NotImplementedError("逐日状态未抽取，暂无可续跑 checkpoint。")

    def restore(self, checkpoint: Checkpoint) -> None:
        raise NotImplementedError("逐日状态未抽取，暂不支持 restore。")
