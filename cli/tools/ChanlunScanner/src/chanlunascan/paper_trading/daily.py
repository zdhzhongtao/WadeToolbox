"""逐日推进的本地历史/仿真执行引擎（研究用途，不自动下单）。

与一次性批量的 ``strategy_lab.bt.engine`` 不同，本引擎以**交易日为步长**维护
可重建的组合状态（现金、持仓、可卖数量、挂单），并把每个交易日的结果以
确定性幂等键返回给服务层落库，因此支持：

* A 股 T+1：买入当日 ``available_shares=0``，下一交易日开盘结算后转为可卖；
* 卖出按可卖数量校验，支持**部分成交**（``status='partial'``，剩余数量作废）；
* 涨跌停、流动性（含新浪代理成交额）、整数手、佣金/印花税/滑点、资金不足处理；
* 挂单跨日/停牌恢复：``intended_date`` 已到但未处理的 pending 订单，在首个
  有行情的交易日按日期顺序撮合；成交/拒单/部分成交均为终态，不长期悬挂；
* 所有记录使用 uuid5 确定性 ID 与 ``idempotency_key``，重放不重复记账。

引擎本身不写数据库、不连行情库；状态由服务层从 SQLite 重建后注入，结果由
服务层在每个交易日事务内提交（checkpoint）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import pandas as pd

_NS = uuid.UUID("1b5c7a9e-3f2d-4a6b-8c1e-9d0f2a4b6c8d")


def _uid(prefix: str, key: str) -> str:
    return f"{prefix}_{uuid.uuid5(_NS, key).hex}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def limit_pct(code: str) -> float:
    """按代码前缀近似涨跌停幅度；ST 需证券主数据，当前无主数据时不识别。"""
    c = str(code).upper()
    if c.startswith(("300", "301", "688", "689")):
        return 0.198
    if c.startswith(("43", "83", "87", "88", "920")):
        return 0.298
    return 0.098


def round_lot(shares: float, lot: int = 100) -> int:
    return int(max(0, shares // lot) * lot)


@dataclass
class PositionState:
    shares: int = 0
    available: int = 0
    avg_cost: float = 0.0
    cost_amount: float = 0.0
    realized_pnl: float = 0.0
    first_entry_date: Optional[str] = None
    last_price: Optional[float] = None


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
    rejected_count: int = 0
    filled_count: int = 0


class DailyPaperEngine:
    """逐日撮合引擎。

    构造参数与任务 ``job_parameters`` 中的 costs/liquidity/portfolio 对齐。
    ``cash`` 与 ``positions`` 可由服务层从账本/持仓表重建；``pending_orders``
    为当前仍为 ``pending`` 的订单（崩溃恢复/续跑用）。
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
    ):
        self.job_id = job_id
        self.initial_cash = float(initial_cash)
        self.cash = float(initial_cash)
        self.max_positions = int(max_positions)
        self.target_weight = float(target_weight)
        self.lot = int(lot_size)
        costs = costs or {}
        self.buy_comm = float(costs.get("buy_commission", 0.00025))
        self.sell_comm = float(costs.get("sell_commission", 0.00025))
        self.stamp_rate = float(costs.get("stamp_sell", 0.0005))
        self.slip = float(costs.get("slippage", 0.0005))
        self.min_comm = float(costs.get("min_commission", 5.0))
        liq = liquidity or {}
        self.min_amount = float(liq.get("min_amount", 20_000_000))
        self.require_liquidity = bool(liq.get("require_liquidity", True))
        self.start = start
        self.end = end
        self.positions: dict[str, PositionState] = {}
        self.pending: list[dict[str, Any]] = []
        self.realized_total = 0.0
        self._prev_close: dict[str, float] = {}
        self._prev_equity: Optional[float] = None

    # ------------------------------------------------------------------ #
    # 状态重建
    # ------------------------------------------------------------------ #

    def load_state(self, cash: float, positions: list[dict[str, Any]],
                   pending_orders: list[dict[str, Any]]) -> None:
        self.cash = float(cash)
        self.positions = {}
        for p in positions:
            self.positions[p["wind_code"]] = PositionState(
                shares=int(p.get("shares", 0)),
                # 重建时可卖数量以持久化值为准；跨日结算在开盘时再执行一次。
                available=int(p.get("available_shares", 0)),
                avg_cost=float(p.get("avg_cost", 0.0)),
                cost_amount=float(p.get("cost_amount", 0.0)),
                realized_pnl=float(p.get("realized_pnl", 0.0)),
                first_entry_date=p.get("first_entry_date"),
                last_price=p.get("last_price"),
            )
        self.pending = [dict(o) for o in pending_orders]

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #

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
                    signal_event_id: Optional[str] = None) -> dict[str, Any]:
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

    # ------------------------------------------------------------------ #
    # 单日推进
    # ------------------------------------------------------------------ #

    def step(self, date: str, bars: dict[str, dict[str, float]],
             events_today: pd.DataFrame, next_date: Optional[str]) -> DayResult:
        """推进一个交易日。``bars`` 为当日各代码行情；``events_today`` 为收盘
        产生的信号（次日开盘成交）。"""
        res = DayResult(date=date)

        # 1) T+1 结算：昨日及更早买入的股份，今日开盘转为可卖。
        for pos in self.positions.values():
            pos.available = pos.shares

        # 2) 开盘撮合：先卖后买（同日买入不能用于当日卖出，T+1）。
        due = [o for o in self.pending
               if str(o.get("intended_date")) <= date
               and o["wind_code"] in bars]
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
            key = o["idempotency_key"]
            oid = o["id"]
            prev_close = self._prev_close.get(code)
            open_ = float(bar["open"])
            amount = float(bar.get("amount") or 0.0)
            liq_status = bar.get("liquidity_status") or "wind_amount"

            if side == "sell":
                pos = self.positions.get(code)
                avail = pos.available if pos else 0
                # 跌停无法卖出（近似）。
                if prev_close and open_ <= prev_close * (1 - limit_pct(code)) + 1e-3:
                    order = self._make_order(
                        key=key, code=code, side=side, intended=intended,
                        submit_date=submit, requested=requested,
                        status="rejected", reason="limit_down",
                        signal_event_id=o.get("signal_event_id"))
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
                        signal_event_id=o.get("signal_event_id"))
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
                    pos.available = max(0, pos.available - qty)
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
                    signal_event_id=o.get("signal_event_id"))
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
                if prev_close and open_ >= prev_close * (1 + limit_pct(code)) - 1e-3:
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
                    shares=qty, available=0,  # T+1：今日买入次日才可卖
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

        # 从挂单集合移除已处理（终态）订单。
        done = set(res.processed_orders)
        self.pending = [o for o in self.pending if o["id"] not in done]

        # 3) 收盘盯市 + 权益快照。
        market_value = 0.0
        for code, pos in self.positions.items():
            close = bars[code]["close"] if code in bars else pos.last_price
            if close is None:
                continue
            pos.last_price = float(close)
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

        # 4) 收盘信号 -> 次日挂单（T+1 开盘成交）。
        if next_date:
            for ev in events_today.itertuples(index=False):
                code = str(ev.code)
                side = "sell" if str(ev.side).lower() in ("exit", "sell") else "buy"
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
                        continue
                    target_value = equity * self.target_weight
                    qty = round_lot(target_value / float(close), self.lot)
                    if qty < self.lot:
                        continue
                    order = self._make_order(
                        key=key, code=code, side="buy", intended=next_date,
                        submit_date=date, requested=qty, status="pending",
                        signal_event_id=None)
                else:
                    if not pos or pos.shares <= 0:
                        continue
                    qty = pos.shares
                    order = self._make_order(
                        key=key, code=code, side="sell", intended=next_date,
                        submit_date=date, requested=qty, status="pending",
                        signal_event_id=None)
                res.new_pending.append(order)
                self.pending.append(order)

        # 5) 期末持仓快照（含正确 available_shares）；已清仓也回写零仓行，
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
                "avg_cost": round(avg_cost, 4),
                "cost_amount": round(pos.cost_amount, 2),
                "last_price": round(close, 4) if close else None,
                "market_value": round(mv, 2),
                "unrealized_pnl": round(unreal, 2),
                "realized_pnl": round(pos.realized_pnl, 2),
                "first_entry_date": pos.first_entry_date,
                "last_update_date": date, "updated_at": _now(),
            })

        # 记录前收（供下一交易日涨跌停判断）。
        for code, bar in bars.items():
            self._prev_close[code] = float(bar["close"])
        self._prev_equity = equity
        return res
