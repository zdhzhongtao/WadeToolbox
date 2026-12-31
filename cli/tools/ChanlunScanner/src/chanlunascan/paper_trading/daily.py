"""逐日推进的本地历史/仿真执行引擎（研究用途，不自动下单）。

与一次性批量的 ``strategy_lab.bt.engine`` 不同，本引擎以**交易日为步长**维护
可重建的组合状态（现金、持仓、可卖数量、冻结、挂单），并把每个交易日的结果以
确定性幂等键返回给服务层落库，因此支持：

* A 股 T+1：买入当日 ``available_shares=0``，下一交易日开盘结算后转为可卖；
* 卖出冻结：挂卖单时冻结对应可卖数量（``positions.frozen_shares``），
  成交/拒单/部分成交终态后释放冻结，防止同一持仓被重复挂卖；
* 卖出按可卖数量校验，支持**部分成交**（``status='partial'``，剩余数量作废）；
* 涨跌停：优先按前收与板块规则精确到分计算；缺少 ST/板块/退市主数据时使用
  可审计近似口径（见 ``data_notices`` 与 ``limit_audit``），不声称精确；
* 停牌/缺 bar：当日无行情的已到期挂单不伪造成交，保持 pending 并记录
  ``last_wait_date/wait_reason``，跨日继续等待；
* 挂单跨日恢复：``intended_date`` 已到但未处理的 pending 订单，在首个有行情的
  交易日按日期顺序撮合；成交/拒单/部分成交均为终态；
* 所有记录使用 uuid5 确定性 ID 与 ``idempotency_key``，重放不重复记账。

引擎本身不写数据库、不连行情库；状态由服务层从 SQLite 重建后注入，结果由
服务层在每个交易日事务内提交（checkpoint）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

import pandas as pd

_NS = uuid.UUID("1b5c7a9e-3f2d-4a6b-8c1e-9d0f2a4b6c8d")

# 可审计的静态数据缺口声明；服务层会写入 job_parameters.data_quality 并在
# API/前端展示。任何时候都不得把这些近似口径表述为精确交易规则。
DATA_NOTICES: list[str] = [
    "ST/退市风险警示/板块归属缺少权威证券主数据：涨跌停按代码前缀近似"
    "（主板10%、创业板/科创板20%、北交所30%；主板ST 5%仅在显式提供 st_codes "
    "时生效）。未识别 ST 时可能误判涨跌停，结果标记为“近似/待主数据”。",
    "无停牌/退市/公司行动历史：停牌或当日无 bar 时挂单保持等待并记录原因，"
    "不伪造成交；退市、分红送转、配股等公司行动未做复权/调整，遇长期无行情"
    "仅保守等待或拒绝，不声称已支持。",
    "行情成交额为代理字段（amount_proxy），流动性过滤使用代理成交额；"
    "未做幸存者偏差校正（退市代码可能不在样本内）。",
    "成交为开盘价加滑点的近似撮合：无分钟线、真实封单量与成交概率，"
    "涨跌停判定以开盘价触及近似停板作为保守拒单口径，不代表真实可成交。",
]


def _uid(prefix: str, key: str) -> str:
    return f"{prefix}_{uuid.uuid5(_NS, key).hex}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def signal_event_id(job_id: str, code: str, signal_date: str,
                    side_kind: str) -> str:
    """与服务层 ``_persist_signal_events`` 保持同一确定性信号 ID。"""
    return _uid("sig", f"{job_id}:{code}:{signal_date}:{str(side_kind).lower()}")


def _round_price(value: float) -> float:
    """A 股涨跌幅价格按四舍五入到分（最小报价单位 0.01 元）。"""
    return float(Decimal(str(float(value))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP))


def board_of(code: str) -> str:
    """按代码前缀推断板块（近似；无权威板块主数据）。"""
    c = str(code).upper().split(".")[0]
    if c.startswith(("300", "301")):
        return "chinext"  # 创业板
    if c.startswith(("688", "689")):
        return "star"  # 科创板
    if c.startswith(("43", "83", "87", "88", "920")):
        return "bse"  # 北交所
    return "main"  # 沪深主板（含 60/00 系列）


def limit_pct(code: str, *, is_st: bool = False) -> float:
    """涨跌幅比例近似值。

    创业板/科创板/北交所不适用主板 ST 的 5% 限制（创业板、科创板 ST 仍为 20%，
    北交所通常为 30%）；仅主板 ST 降为 5%。
    """
    board = board_of(code)
    if board in ("chinext", "star"):
        return 0.20
    if board == "bse":
        return 0.30
    return 0.05 if is_st else 0.10


def limit_prices(prev_close: Optional[float], code: str, *,
                 is_st: bool = False) -> tuple[Optional[float], Optional[float],
                                               float]:
    """返回 ``(涨停价, 跌停价, 涨跌幅)``；无前收时返回 ``(None, None, pct)``。"""
    pct = limit_pct(code, is_st=is_st)
    if not prev_close or prev_close <= 0:
        return None, None, pct
    up = _round_price(float(prev_close) * (1 + pct))
    down = _round_price(float(prev_close) * (1 - pct))
    return up, down, pct


def round_lot(shares: float, lot: int = 100) -> int:
    return int(max(0, shares // lot) * lot)


@dataclass
class PositionState:
    shares: int = 0
    available: int = 0
    frozen: int = 0  # 未成交卖出挂单冻结数量
    avg_cost: float = 0.0
    cost_amount: float = 0.0
    realized_pnl: float = 0.0
    first_entry_date: Optional[str] = None
    last_price: Optional[float] = None
    highest_price: Optional[float] = None
    bars_held: int = 0


@dataclass
class DayResult:
    date: str
    orders: list[dict[str, Any]] = field(default_factory=list)
    fills: list[dict[str, Any]] = field(default_factory=list)
    cash_ledger: list[dict[str, Any]] = field(default_factory=list)
    positions: list[dict[str, Any]] = field(default_factory=list)
    equity: Optional[dict[str, Any]] = None
    new_pending: list[dict[str, Any]] = field(default_factory=list)
    processed_orders: list[str] = field(default_factory=list)
    waiting: list[dict[str, Any]] = field(default_factory=list)
    limit_audit: list[dict[str, Any]] = field(default_factory=list)
    rejected_count: int = 0
    filled_count: int = 0


class DailyPaperEngine:
    """逐日撮合引擎。

    构造参数与任务 ``job_parameters`` 中的 costs/liquidity/portfolio 对齐。
    ``cash`` 与 ``positions`` 可由服务层从账本/持仓表重建；``pending_orders``
    为当前仍为 ``pending`` 的订单（崩溃恢复/续跑用）。

    ``st_codes`` 为可选的 ST 代码集合（来自权威主数据）；当前系统无该主数据，
    默认 ``None`` 表示“未知 ST”，所有涨跌停判定均为近似并在 data_quality 标注。
    """

    def __init__(
        self,
        job_id: str,
        *,
        initial_cash: float,
        max_positions: int = 20,
        target_weight: float = 0.05,
        lot_size: int = 100,
        costs: Optional[dict[str, float]] = None,
        liquidity: Optional[dict[str, Any]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        st_codes: Optional[set[str]] = None,
        risk_config: Optional[dict[str, Any]] = None,
    ):
        self.job_id = job_id
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.max_positions = int(max_positions)
        self.target_weight = float(target_weight)
        self.lot = int(lot_size)
        # None 表示未提供权威 ST 主数据（未知）；空集合表示显式提供但无 ST。
        self.st_codes: Optional[set[str]] = (
            {str(c).upper() for c in st_codes} if st_codes is not None else None)
        self.st_data_status = "provided" if st_codes is not None else "missing_approx"
        costs = costs or {}
        self.buy_comm = float(costs.get("buy_commission", 0.00025))
        self.sell_comm = float(costs.get("sell_commission", 0.00025))
        self.stamp_rate = float(costs.get("stamp_sell", 0.0005))
        self.slip = float(costs.get("slippage", 0.0005))
        self.min_comm = float(costs.get("min_commission", 5.0))
        liq = liquidity or {}
        self.min_amount = float(liq.get("min_amount", 20_000_000))
        self.require_liquidity = bool(liq.get("require_liquidity", True))
        risk = risk_config or {}
        self.risk_config = {
            "stop_loss": risk.get("stop_loss"),
            "take_profit": risk.get("take_profit"),
            "trailing_pct": risk.get("trailing_pct"),
            "max_hold_bars": risk.get("max_hold_bars"),
        }
        self.start = start
        self.end = end
        self.positions: dict[str, PositionState] = {}
        self.pending: list[dict[str, Any]] = []
        self.realized_total = 0.0
        self._prev_close: dict[str, float] = {}
        self._prev_equity: Optional[float] = None
        # 本进程内累计的等待/近似审计（服务层汇总进 data_quality/metrics）。
        self.waiting_total = 0
        self.limit_reject_total = 0

    # ------------------------------------------------------------------ #
    # 状态重建
    # ------------------------------------------------------------------ #

    def load_state(self, cash: float, positions: list[dict[str, Any]],
                   pending_orders: list[dict[str, Any]]) -> None:
        self.cash = float(cash)
        self.positions = {}
        for p in positions:
            shares = int(p.get("shares", 0))
            frozen = int(p.get("frozen_shares", 0) or 0)
            available = int(p.get("available_shares", 0) or 0)
            # 一致性保护：冻结不得超过持仓；可卖以持久化值与
            # shares-frozen 两者的较小者为准（T+1 锁定部分不可卖）。
            frozen = max(0, min(frozen, shares))
            available = max(0, min(available, shares - frozen))
            self.positions[p["wind_code"]] = PositionState(
                shares=shares,
                available=available,
                frozen=frozen,
                avg_cost=float(p.get("avg_cost", 0.0)),
                cost_amount=float(p.get("cost_amount", 0.0)),
                realized_pnl=float(p.get("realized_pnl", 0.0)),
                first_entry_date=p.get("first_entry_date"),
                last_price=p.get("last_price"),
                highest_price=(
                    float(p["highest_price"]) if p.get("highest_price") is not None
                    else float(p.get("last_price") or 0.0) or None
                ),
                bars_held=int(p.get("bars_held") or 0),
            )
        self.pending = [dict(o) for o in pending_orders]

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #

    def _is_st(self, code: str) -> bool:
        return self.st_codes is not None and str(code).upper() in self.st_codes

    def _commission(self, notional: float, rate: float) -> float:
        c = notional * rate
        return max(c, self.min_comm) if self.min_comm > 0 else c

    def _buy_total_cost(self, shares: int, price: float) -> float:
        gross = shares * price
        return gross + self._commission(gross, self.buy_comm)

    def _order_key(self, code: str, signal_date: str, side: str,
                    intended: str) -> str:
        return f"{self.job_id}:{code}:{signal_date}:{side}:{intended}"

    def _make_order(self, *, key: str, code: str, side: str, intended: str,
                    submit_date: str, requested: int, status: str,
                    fill_date: Optional[str] = None,
                    filled: int = 0, price: Optional[float] = None,
                    fees: float = 0.0, reason: Optional[str] = None,
                    signal_event_id: Optional[str] = None,
                    frozen_shares: int = 0,
                    last_wait_date: Optional[str] = None,
                    wait_reason: Optional[str] = None) -> dict[str, Any]:
        oid = _uid("ord", key)
        ts = _now()
        return {
            "id": oid, "job_id": self.job_id,
            "signal_event_id": signal_event_id,
            "wind_code": code, "side": side, "order_type": "market_open",
            "intended_date": intended, "submit_date": submit_date,
            "fill_date": fill_date, "status": status,
            "reject_reason": reason,
            "requested_shares": int(requested), "filled_shares": int(filled),
            "limit_price": None, "avg_fill_price": price, "fees": round(fees, 2),
            "frozen_shares": int(frozen_shares or 0),
            "last_wait_date": last_wait_date, "wait_reason": wait_reason,
            "idempotency_key": key, "created_at": ts, "updated_at": ts,
        }

    def _fill_record(self, *, order_id: str, key: str, code: str, date: str,
                     price: float, shares: int, commission: float,
                     stamp: float, slippage_cost: float, net: float,
                     liquidity_status: Optional[str]) -> dict[str, Any]:
        return {
            "id": _uid("fill", key), "order_id": order_id,
            "job_id": self.job_id, "wind_code": code, "fill_date": date,
            "fill_price": round(price, 4), "shares": int(shares),
            "gross_amount": round(shares * price, 2),
            "commission": round(commission, 2), "stamp_tax": round(stamp, 2),
            "slippage_cost": round(slippage_cost, 2),
            "net_amount": round(net, 2),
            "liquidity_status": liquidity_status, "created_at": _now(),
        }

    def _cash(self, *, key: str, date: str, change_type: str, amount: float,
              order_id: str, note: str) -> dict[str, Any]:
        self.cash = round(self.cash + amount, 2)
        return {
            "id": _uid("cash", key), "job_id": self.job_id,
            "trade_date": date, "change_type": change_type,
            "amount": round(amount, 2), "balance_after": self.cash,
            "ref_order_id": order_id, "note": note, "created_at": _now(),
        }

    def _release_freeze(self, pos: Optional[PositionState],
                        frozen_qty: int) -> None:
        if pos is None or frozen_qty <= 0:
            return
        pos.frozen = max(0, pos.frozen - int(frozen_qty))
        pos.available = max(0, pos.shares - pos.frozen)

    def _risk_exit_decision(
        self, code: str, pos: PositionState, bar: dict[str, float],
    ) -> Optional[tuple[str, float]]:
        """按“止损/移动止盈优先于固定止盈，开盘跳空按开盘价”的保守口径判定。

        无权威日内分时/封单数据，盘中触发价仅为规则近似；若开盘已越过阈值，
        以开盘价（再计滑点）成交，不假设能在更优阈值成交。
        """
        if pos.available <= 0 or pos.avg_cost <= 0:
            return None
        open_ = float(bar.get("open") or 0.0)
        if open_ <= 0:
            return None
        high = float(bar.get("high") or open_)
        low = float(bar.get("low") or open_)
        prev_close = self._prev_close.get(code)
        highest = max(
            pos.highest_price or pos.avg_cost,
            float(prev_close or 0.0),
        )
        risk = self.risk_config

        def positive(value: Any) -> Optional[float]:
            try:
                num = float(value)
            except (TypeError, ValueError):
                return None
            return num if num > 0 else None

        stop = positive(risk.get("stop_loss"))
        if stop is not None:
            stop_price = pos.avg_cost * (1.0 - stop)
            if open_ <= stop_price or low <= stop_price:
                exec_price = min(open_, stop_price) if open_ <= stop_price else stop_price
                return "risk_stop_loss", exec_price

        trailing = positive(risk.get("trailing_pct"))
        if trailing is not None and highest > 0:
            trail_price = highest * (1.0 - trailing)
            if open_ <= trail_price or low <= trail_price:
                exec_price = min(open_, trail_price) if open_ <= trail_price else trail_price
                return "risk_trailing_stop", exec_price

        take_profit = positive(risk.get("take_profit"))
        if take_profit is not None:
            target_price = pos.avg_cost * (1.0 + take_profit)
            if open_ >= target_price or high >= target_price:
                exec_price = max(open_, target_price) if open_ >= target_price else target_price
                return "risk_take_profit", exec_price

        max_hold = positive(risk.get("max_hold_bars"))
        if max_hold is not None and pos.bars_held >= int(max_hold):
            return "risk_max_hold", open_
        return None

    def _submit_risk_exit(
        self, *, date: str, code: str, pos: PositionState,
        bar: dict[str, float], res: DayResult,
    ) -> None:
        decision = self._risk_exit_decision(code, pos, bar)
        if decision is None:
            return
        reason, raw_price = decision
        key = f"{self.job_id}:{code}:{date}:{reason}"
        if any(o.get("idempotency_key") == key for o in self.pending):
            return
        requested = round_lot(pos.available, self.lot)
        if requested < self.lot:
            return

        open_ = float(bar["open"])
        prev_close = self._prev_close.get(code)
        is_st = self._is_st(code)
        _, down_limit, _ = limit_prices(prev_close, code, is_st=is_st)
        amount = float(bar.get("amount") or 0.0)
        liq_status = bar.get("liquidity_status") or "wind_amount"
        blocked_reason = None
        if down_limit is not None and open_ <= down_limit + 1e-6:
            blocked_reason = "limit_down"
        elif self.require_liquidity and self.min_amount > 0 and amount < self.min_amount:
            blocked_reason = f"illiquid amount={amount:.0f}<{self.min_amount:.0f}"

        if blocked_reason:
            order = self._make_order(
                key=key, code=code, side="sell", intended=date, submit_date=date,
                requested=requested, status="pending",
                reason=f"{reason}_waiting_{blocked_reason}",
                frozen_shares=pos.available,
                wait_reason=f"风控退出被{blocked_reason}阻断，保留挂单等待",
            )
            res.orders.append(order)
            self.pending.append(order)
            pos.frozen += requested
            pos.available = max(0, pos.shares - pos.frozen)
            res.waiting.append({
                "order_id": order["id"], "key": key, "code": code,
                "intended_date": date, "wait_date": date,
                "reason": f"risk_exit_wait:{blocked_reason}",
            })
            return

        price = raw_price * (1 - self.slip)
        gross = requested * price
        comm = self._commission(gross, self.sell_comm)
        stamp = gross * self.stamp_rate
        net = gross - comm - stamp
        slip_cost = gross * self.slip / (1 - self.slip)
        order_id = _uid("ord", key)
        fill = self._fill_record(
            order_id=order_id, key=key + ":fill", code=code, date=date,
            price=price, shares=requested, commission=comm, stamp=stamp,
            slippage_cost=slip_cost, net=net, liquidity_status=liq_status)
        ledger = self._cash(
            key=key + ":cash", date=date, change_type="sell", amount=net,
            order_id=order_id,
            note=f"{reason}：风控规则卖出（佣金+印花税；滑点近似）")
        avg_cost = pos.avg_cost
        cost_basis = requested * avg_cost
        realized = net - cost_basis
        pos.shares -= requested
        # 风控卖出只使用当前可卖数量；其他未到期卖单的冻结量保持不变。
        pos.available = max(0, pos.shares - pos.frozen)
        pos.cost_amount = max(0.0, pos.cost_amount - cost_basis)
        pos.realized_pnl += realized
        pos.last_price = price
        self.realized_total += realized
        order = self._make_order(
            key=key, code=code, side="sell", intended=date, submit_date=date,
            requested=requested, status="filled", fill_date=date,
            filled=requested, price=price, fees=comm + stamp, reason=reason,
            frozen_shares=requested)
        res.orders.append(order)
        res.fills.append(fill)
        res.cash_ledger.append(ledger)
        res.filled_count += 1

    # ------------------------------------------------------------------ #
    # 单日推进
    # ------------------------------------------------------------------ #

    def step(self, date: str, bars: dict[str, dict[str, float]],
             events_today: pd.DataFrame, next_date: Optional[str]) -> DayResult:
        """推进一个交易日。``bars`` 为当日各代码行情；``events_today`` 为收盘
        产生的信号（次日开盘成交）。"""
        res = DayResult(date=date)

        # 1) T+1 结算：昨日及更早买入的股份，今日开盘转为可卖；
        #    已被未成交卖单冻结的部分继续保持冻结。
        for pos in self.positions.values():
            pos.available = max(0, pos.shares - pos.frozen)

        # 2) 等待扫描：已到期但当日无 bar（停牌/缺数）的挂单不成交、不拒单，
        #    记录等待原因并保留 pending，跨日继续。
        for o in self.pending:
            # 缺 status 的内存挂单按 pending 处理（load_state 仅载入 pending）。
            if o.get("status") not in (None, "pending"):
                continue
            intended = str(o.get("intended_date") or "")
            if intended > date:
                continue
            code = o["wind_code"]
            bar = bars.get(code)
            if not bar or bar.get("open") is None:
                reason = ("no_quote_suspended_or_missing_bar：当日无行情"
                          "（停牌/退市/数据缺失待确认），挂单继续等待")
                o["last_wait_date"] = date
                o["wait_reason"] = reason
                self.waiting_total += 1
                res.waiting.append({
                    "order_id": o["id"], "key": o["idempotency_key"],
                    "code": code, "intended_date": intended,
                    "wait_date": date, "reason": reason,
                })

        # 3) 开盘撮合：先卖后买（同日买入不能用于当日卖出，T+1）。
        due = [o for o in self.pending
               if str(o.get("intended_date")) <= date
               and o["wind_code"] in bars
               and bars[o["wind_code"]].get("open") is not None]
        # 确定性顺序：日期、代码、方向（卖先于买）、幂等键。
        due.sort(key=lambda o: (str(o["intended_date"]), o["wind_code"],
                                0 if o["side"] == "sell" else 1,
                                o["idempotency_key"]))

        for o in due:
            code = o["wind_code"]
            bar = bars[code]
            side = o["side"]
            intended = str(o["intended_date"])
            submit = str(o.get("submit_date") or intended)
            requested = int(o.get("requested_shares") or 0)
            frozen_qty = int(o.get("frozen_shares") or 0)
            key = o["idempotency_key"]
            oid = o["id"]
            prev_close = self._prev_close.get(code)
            open_ = float(bar["open"])
            amount = float(bar.get("amount") or 0.0)
            liq_status = bar.get("liquidity_status") or "wind_amount"
            is_st = self._is_st(code)
            up_limit, down_limit, pct = limit_prices(
                prev_close, code, is_st=is_st)

            if side == "sell":
                pos = self.positions.get(code)
                # 该挂单今日到期撮合：先释放其创建时冻结的额度，使本单可卖；
                # 若当日无 bar（停牌）则不会进入 due，冻结继续保留。
                if pos is not None and frozen_qty > 0:
                    pos.frozen = max(0, pos.frozen - frozen_qty)
                    pos.available = max(0, pos.shares - pos.frozen)
                avail = pos.available if pos else 0
                # 跌停无法卖出（近似口径：开盘价 <= 精确跌停价）。
                if down_limit is not None and open_ <= down_limit + 1e-6:
                    self.limit_reject_total += 1
                    res.limit_audit.append({
                        "date": date, "code": code, "side": "sell",
                        "open": open_, "prev_close": prev_close,
                        "limit_price": down_limit, "pct": pct, "is_st": is_st,
                        "basis": ("exact_board_approx" if is_st or
                                  self.st_codes is not None
                                  else "board_prefix_approx_no_st_master"),
                    })
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason="limit_down",
                        signal_event_id=o.get("signal_event_id"),
                        frozen_shares=frozen_qty)
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue
                qty = round_lot(min(requested, avail), self.lot)
                if qty <= 0:
                    reason = ("T+1：买入当日不可卖/无可卖持仓"
                              if (pos and pos.shares > 0) else "无持仓可卖")
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason=reason,
                        signal_event_id=o.get("signal_event_id"),
                        frozen_shares=frozen_qty)
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue

                price = open_ * (1 - self.slip)
                gross = qty * price
                comm = self._commission(gross, self.sell_comm)
                stamp = gross * self.stamp_rate
                net = gross - comm - stamp
                slip_cost = gross * self.slip / (1 - self.slip)
                fill = self._fill_record(
                    order_id=oid, key=key + ":fill", code=code, date=date,
                    price=price, shares=qty, commission=comm, stamp=stamp,
                    slippage_cost=slip_cost, net=net,
                    liquidity_status=liq_status)
                ledger = self._cash(
                    key=key + ":cash", date=date, change_type="sell",
                    amount=net, order_id=oid,
                    note="卖出成交（佣金+印花税；滑点近似）")
                # 平均成本法结转成本与已实现盈亏。
                avg_cost = pos.avg_cost if pos else 0.0
                cost_basis = qty * avg_cost
                realized = net - cost_basis
                if pos:
                    pos.shares -= qty
                    # 本单冻结已在撮合前释放，此处按剩余持仓/冻结重算可卖。
                    pos.available = max(0, pos.shares - pos.frozen)
                    pos.cost_amount = max(0.0, pos.cost_amount - cost_basis)
                    pos.realized_pnl += realized
                    pos.last_price = price
                    self.realized_total += realized
                status = "filled" if qty >= requested else "partial"
                order = self._make_order(
                    key=key, code=code, side=side, intended=intended,
                    submit_date=submit, requested=requested, status=status,
                    fill_date=date, filled=qty, price=price, fees=comm + stamp,
                    reason=None if status == "filled"
                    else f"部分成交{qty}股，剩余{requested-qty}股作废（T+1/流动性约束）",
                    signal_event_id=o.get("signal_event_id"),
                    frozen_shares=frozen_qty)
                res.orders.append(order)
                res.fills.append(fill)
                res.cash_ledger.append(ledger)
                res.filled_count += 1
                res.processed_orders.append(oid)

            else:  # buy
                pos = self.positions.get(code)
                if pos and pos.shares > 0:
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason="already_holding",
                        signal_event_id=o.get("signal_event_id"))
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue
                if up_limit is not None and open_ >= up_limit - 1e-6:
                    self.limit_reject_total += 1
                    res.limit_audit.append({
                        "date": date, "code": code, "side": "buy",
                        "open": open_, "prev_close": prev_close,
                        "limit_price": up_limit, "pct": pct, "is_st": is_st,
                        "basis": ("exact_board_approx" if is_st or
                                  self.st_codes is not None
                                  else "board_prefix_approx_no_st_master"),
                    })
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason="limit_up",
                        signal_event_id=o.get("signal_event_id"))
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue
                if self.require_liquidity and self.min_amount > 0 and amount < self.min_amount:
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected",
                        reason=f"illiquid amount={amount:.0f}<{self.min_amount:.0f}",
                        signal_event_id=o.get("signal_event_id"))
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue

                price = open_ * (1 + self.slip)
                # 资金约束：先按比例佣金估算整数手，再用最低佣金逐手回退，
                # 避免小金额成交时实际佣金超过估算导致现金为负。
                per_share = price * (1 + self.buy_comm)
                affordable = round_lot(self.cash / per_share, self.lot) if per_share > 0 else 0
                qty = min(requested, affordable)
                while qty >= self.lot and self._buy_total_cost(qty, price) > self.cash + 1e-6:
                    qty -= self.lot
                if qty < self.lot:
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason="insufficient_cash_or_lot",
                        signal_event_id=o.get("signal_event_id"))
                    res.orders.append(order)
                    res.rejected_count += 1
                    res.processed_orders.append(oid)
                    continue

                gross = qty * price
                comm = self._commission(gross, self.buy_comm)
                net = -(gross + comm)
                slip_cost = gross * self.slip / (1 + self.slip)
                fill = self._fill_record(
                    order_id=oid, key=key + ":fill", code=code, date=date,
                    price=price, shares=qty, commission=comm, stamp=0.0,
                    slippage_cost=slip_cost, net=net,
                    liquidity_status=liq_status)
                ledger = self._cash(
                    key=key + ":cash", date=date, change_type="buy",
                    amount=net, order_id=oid,
                    note="买入成交（含佣金；滑点近似）")
                cost_amount = gross + comm
                self.positions[code] = PositionState(
                    shares=qty, available=0, frozen=0,  # T+1：今日买入次日才可卖
                    avg_cost=cost_amount / qty, cost_amount=cost_amount,
                    realized_pnl=0.0, first_entry_date=date, last_price=price)
                status = "filled" if qty >= requested else "partial"
                order = self._make_order(
                    key=key, code=code, side=side, intended=intended,
                    submit_date=submit, requested=requested, status=status,
                    fill_date=date, filled=qty, price=price, fees=comm,
                    reason=None if status == "filled"
                    else f"资金不足，部分成交{qty}股，剩余作废",
                    signal_event_id=o.get("signal_event_id"))
                res.orders.append(order)
                res.fills.append(fill)
                res.cash_ledger.append(ledger)
                res.filled_count += 1
                res.processed_orders.append(oid)

        # 从挂单集合移除已处理（终态）订单；等待中的订单保留。
        done = set(res.processed_orders)
        self.pending = [o for o in self.pending if o["id"] not in done]

        # 3.5) 风控退出：止损/移动止盈/固定止盈/最大持有天数。
        # 已到期普通卖单优先撮合；本步只处理仍可卖且未被冻结的持仓。
        for code in sorted(self.positions):
            pos = self.positions[code]
            if pos.shares <= 0:
                continue
            pos.bars_held += 1
            bar = bars.get(code)
            if bar and bar.get("open") is not None:
                self._submit_risk_exit(date=date, code=code, pos=pos,
                                       bar=bar, res=res)

        # 4) 收盘盯市 + 权益快照。
        market_value = 0.0
        for code, pos in self.positions.items():
            close = bars[code]["close"] if code in bars else pos.last_price
            if close is None:
                continue
            pos.last_price = float(close)
            pos.highest_price = max(
                pos.highest_price or float(close), float(close))
            mv = pos.shares * float(close)
            market_value += mv
        equity = round(self.cash + market_value, 2)
        daily_ret = 0.0
        if self._prev_equity:
            daily_ret = equity / self._prev_equity - 1.0
        res.equity = {
            "id": _uid("eq", f"{self.job_id}:{date}"),
            "job_id": self.job_id, "trade_date": date,
            "cash": round(self.cash, 2), "market_value": round(market_value, 2),
            "equity": equity, "total_pnl": round(equity - self.initial_cash, 2),
            "daily_return": round(daily_ret, 6),
            "drawdown": 0.0,  # 服务层按历史峰值回填（见 run_daily）
            "position_count": sum(1 for p in self.positions.values() if p.shares > 0),
            "gross_exposure": round(market_value, 2),
            "benchmark_equity": None, "created_at": _now(),
        }

        # 5) 收盘信号 -> 次日挂单（T+1 开盘成交）。
        if next_date:
            for ev in events_today.itertuples(index=False):
                code = str(ev.code)
                side = "sell" if str(ev.side).lower() in ("exit", "sell") else "buy"
                sig_id = getattr(ev, "signal_event_id", None) or signal_event_id(
                    self.job_id, code, date, str(ev.side))
                key = self._order_key(code, date, side, next_date)
                if any(o["idempotency_key"] == key for o in self.pending):
                    continue
                pos = self.positions.get(code)
                if side == "buy":
                    if pos and pos.shares > 0:
                        continue
                    if sum(1 for p in self.positions.values() if p.shares > 0) >= self.max_positions:
                        continue
                    close = bars[code]["close"] if code in bars else None
                    if close is None:
                        # 当日无 bar（停牌/缺数）：不生成次日买单，记录等待由
                        # 信号侧缺口统计承担；不伪造挂单。
                        continue
                    target_value = equity * self.target_weight
                    qty = round_lot(target_value / float(close), self.lot)
                    if qty < self.lot:
                        continue
                    order = self._make_order(
                        key=key, code=code, side="buy", intended=next_date,
                        submit_date=date, requested=qty, status="pending",
                        signal_event_id=sig_id)
                else:
                    if not pos or pos.shares <= 0:
                        continue
                    qty = pos.shares
                    # 冻结当前可卖数量；T+1 锁定部分（available=0）虽在持仓中，
                    # 但次日开盘结算后才释放，冻结只针对已可卖部分。
                    freeze = min(qty, pos.available)
                    pos.available -= freeze
                    pos.frozen += freeze
                    order = self._make_order(
                        key=key, code=code, side="sell", intended=next_date,
                        submit_date=date, requested=qty, status="pending",
                        signal_event_id=sig_id, frozen_shares=freeze)
                res.new_pending.append(order)
                self.pending.append(order)

        # 6) 期末持仓快照（含正确 available/frozen）；已清仓也回写零仓行，
        # 避免数据库残留旧股数（realized_pnl 保留累计）。
        for code, pos in sorted(self.positions.items()):
            close = pos.last_price or 0.0
            mv = pos.shares * close
            unreal = (close - pos.avg_cost) * pos.shares if pos.avg_cost else 0.0
            avg_cost = pos.avg_cost if pos.shares > 0 else 0.0
            res.positions.append({
                "id": _uid("pos", f"{self.job_id}:{code}"),
                "job_id": self.job_id, "wind_code": code,
                "shares": pos.shares,
                "available_shares": pos.available,
                "frozen_shares": pos.frozen,
                "avg_cost": round(avg_cost, 4),
                "cost_amount": round(pos.cost_amount, 2),
                "last_price": round(close, 4) if close else None,
                "market_value": round(mv, 2),
                "unrealized_pnl": round(unreal, 2),
                "realized_pnl": round(pos.realized_pnl, 2),
                "first_entry_date": pos.first_entry_date,
                "highest_price": (round(pos.highest_price, 4)
                                  if pos.highest_price is not None else None),
                "bars_held": int(pos.bars_held),
                "last_update_date": date, "updated_at": _now(),
            })

        # 记录前收（供下一交易日涨跌停判断）；停牌/缺收盘价的行不覆盖前收。
        for code, bar in bars.items():
            close = bar.get("close")
            if close is not None:
                self._prev_close[code] = float(close)
        self._prev_equity = equity
        return res
