"""事件驱动组合回测引擎。

统一口径（与任务要求一致）：

* 信号在 T 日收盘后生成，T+1 开盘价成交；T+1 无行情、开盘涨停无法买入、
  开盘跌停无法卖出时记录拒单原因；涨停/跌停为基于前收的**近似阈值**。
* 费用：买入佣金、卖出佣金+印花税、双边滑点；支持最小佣金（可关闭）。
* 组合：初始资金、最大持仓数、单票目标权重（按权益）、100 股整数手；
  事件驱动——入场分配、出场清仓，持仓期间不按漂移强制再平衡；不杠杆、
  不做空。
* 流动性：信号日近 20 日均成交额阈值、换手率异常过滤；Sina 缺失字段使用
  volume*close 代理并单独标记。
* 风控：硬止损/止盈/移动止盈/超时（均为可选，由策略 risk 配置）；
  止损在持仓日盘中按 high/low 触发，跳空低开且开盘即跌停时无法成交并重试。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .config import limit_pct, market_of, board_of


@dataclass
class Position:
    code: str
    shares: int
    entry_date: str
    entry_idx: int
    entry_price: float
    entry_fee: float
    entry_cost: float
    signal_strength: float
    liquidity_status: str
    highest_close: float
    bars_held: int = 0
    stop_price: float | None = None
    trailing_pct: float | None = None
    tp_price: float | None = None
    pending_exit_reason: str | None = None
    entry_signal_date: str = ""


def _round_lot(shares: float, lot: int) -> int:
    return int(math.floor(shares / lot) * lot)


def build_market_index(panel) -> tuple[dict[str, pd.DataFrame], dict[str, dict[str, int]]]:
    """构建一次、多次回测复用的行情 DataFrame 与日期->行号索引。"""
    bars: dict[str, pd.DataFrame] = {}
    idx_of: dict[str, dict[str, int]] = {}
    for code, df in panel.series.items():
        if code[1] != panel.primary_adj:
            continue
        bars[code[0]] = df
        idx_of[code[0]] = {dt: i for i, dt in enumerate(df.index)}
    return bars, idx_of


def run_portfolio(
    panel,
    bars: dict[str, pd.DataFrame],
    idx_of: dict[str, dict[str, int]],
    events: pd.DataFrame,
    risk: dict,
    costs: dict,
    portfolio_cfg: dict,
    liq_cfg: dict,
    master_lookup: dict,
    start: str | None = None,
    end: str | None = None,
    strategy_name: str = "",
    scenario: str = "base",
    signal_source: str = "strategy",
    initial_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """运行一个策略×费用情景×时间段的组合回测。

    返回 dict：equity(daily), trades, rejects, outcomes, positions_end。
    """
    dates_all = panel.dates
    dates = [d for d in dates_all if (start is None or d >= start) and (end is None or d <= end)]
    if not dates:
        return {"equity": pd.DataFrame(), "trades": pd.DataFrame(),
                "rejects": pd.DataFrame(), "outcomes": {}, "positions_end": []}

    # 事件按信号日分组（避免对全量事件额外 copy + iterrows 的高内存开销）
    ev = events
    if "date" in ev.columns and ev["date"].dtype != object:
        ev = ev.assign(date=ev["date"].astype(str))  # 仅在日期非字符串时复制，避免原地修改
    if start:
        ev = ev[ev["date"] >= start]
    if end:
        ev = ev[ev["date"] <= end]
    entries_by_date: dict[str, list[dict]] = {}
    exits_by_date: dict[str, list[dict]] = {}
    for r in ev.itertuples(index=False):
        side = getattr(r, "side", "entry")
        bucket = entries_by_date if side == "entry" else exits_by_date
        bucket.setdefault(r.date, []).append({
            "code": r.code,
            "strength": float(getattr(r, "strength", 0.5) or 0.5),
            "reason": getattr(r, "reason", "") or "",
            "signal_price": getattr(r, "signal_price", None),
        })

    # 费用参数
    buy_comm = float(costs.get("buy_commission", 0.00025))
    sell_comm = float(costs.get("sell_commission", 0.00025))
    stamp = float(costs.get("stamp_sell", 0.0005))
    slip = float(costs.get("slippage", 0.0005))
    min_comm = float(costs.get("min_commission", 5.0))

    init_cash = float(portfolio_cfg.get("initial_cash", 10_000_000))
    max_pos = int(portfolio_cfg.get("max_positions", 20))
    target_w = float(portfolio_cfg.get("target_weight", 0.05))
    lot = int(portfolio_cfg.get("lot_size", 100))
    entry_valid = int(portfolio_cfg.get("entry_valid_days", 5))
    exit_max_wait = int(portfolio_cfg.get("exit_max_wait_days", 15))

    cash = init_cash
    positions: dict[str, Position] = {}
    pending_entries: dict[str, dict] = {}   # code -> {strength,reason,signal_date,attempts}
    pending_exits: dict[str, dict] = {}     # code -> {reason,signal_date,attempts}
    if initial_state:
        cash = float(initial_state.get("cash", init_cash))
        for code, pos_data in (initial_state.get("positions") or {}).items():
            positions[str(code)] = Position(**dict(pos_data))
        pending_entries = dict(initial_state.get("pending_entries") or {})
        pending_exits = dict(initial_state.get("pending_exits") or {})

    equity_rows: list[dict] = []
    trades: list[dict] = []
    rejects: list[dict] = []
    outcomes: dict[str, int] = {}

    def bump(key: str, n: int = 1):
        outcomes[key] = outcomes.get(key, 0) + n

    def log_reject(code, sig_date, attempt_date, side, reason, detail="", attempt=1):
        rejects.append({
            "strategy": strategy_name, "scenario": scenario,
            "code": code, "signal_date": sig_date, "attempt_date": attempt_date,
            "side": side, "reason": reason, "detail": detail, "attempt": attempt,
        })
        bump(f"reject_{reason}")

    def fee(notional: float, rate: float) -> float:
        c = notional * rate
        if min_comm > 0:
            c = max(c, min_comm)
        return c

    def prev_close(code: str, today: str) -> float | None:
        d = bars.get(code)
        if d is None or today not in idx_of[code]:
            return None
        i = idx_of[code][today]
        if i == 0:
            return None
        return float(d["close"].iloc[i - 1])

    def _limit_blocked(pc, open_px, lim, side, tol=0.001):
        chg = open_px / pc - 1.0
        if side == "buy" and chg >= lim - tol:
            return True, "limit_up_open"
        if side == "sell" and chg <= -lim + tol:
            return True, "limit_down_open"
        return False, ""

    # 逐日循环
    for today in dates:
        # ---------- 1. 开盘：先处理待成交退出，再处理入场 ----------
        # 1a. 退出挂单
        for code in list(pending_exits.keys()):
            d = bars.get(code)
            if d is None or today not in idx_of[code]:
                # 停牌/无行情：等待，不计数为拒单（数据缺失），仅记录尝试
                pe = pending_exits[code]
                pe["attempts"] += 1
                if pe["attempts"] == 1:
                    log_reject(code, pe["signal_date"], today, "sell",
                               "no_quote_suspended", "T+1无行情/停牌", pe["attempts"])
                continue
            row = d.loc[today]
            open_px = float(row["open"])
            blocked, reason = _limit_blocked(
                prev_close(code, today), open_px,
                limit_pct(code, master_lookup.get(code, {}).get("name"),
                          master_lookup.get(code, {}).get("is_st")),
                "sell")
            pe = pending_exits[code]
            pe["attempts"] += 1
            if blocked:
                log_reject(code, pe["signal_date"], today, "sell", reason,
                           f"open={open_px:.3f}", pe["attempts"])
                if pe["attempts"] >= exit_max_wait:
                    # 长期跌停无法卖出：保留持仓并标记，不伪造成交
                    bump("exit_unfilled_limit_down")
                    pending_exits.pop(code, None)
                continue
            # 成交
            pos = positions.get(code)
            if pos is None:
                pending_exits.pop(code, None)
                continue
            fill = open_px * (1 - slip)
            notional = pos.shares * fill
            comm = fee(notional, sell_comm)
            stamp_fee = notional * stamp
            cash += notional - comm - stamp_fee
            exit_idx = idx_of[code][today]
            hold_bars = exit_idx - pos.entry_idx
            gross = (fill - pos.entry_price) * pos.shares
            net = gross - pos.entry_fee - comm - stamp_fee
            trades.append(_trade_row(
                strategy_name, scenario, code, pos, today, exit_idx, fill,
                comm + stamp_fee, gross, net, hold_bars, pe.get("reason", "exit_signal"),
                master_lookup, signal_source))
            positions.pop(code, None)
            pending_exits.pop(code, None)

        # 1b. 入场挂单（按强度/流动性排序）
        candidate_codes = []
        for code, pe in pending_entries.items():
            if code in positions:
                pending_entries.pop(code, None)
                continue
            d = bars.get(code)
            if d is None or today not in idx_of[code]:
                pe["attempts"] += 1
                if pe["attempts"] == 1:
                    log_reject(code, pe["signal_date"], today, "buy",
                               "no_quote_suspended", "T+1无行情/停牌", pe["attempts"])
                if pe["attempts"] > entry_valid:
                    bump("entry_expired")
                    pending_entries.pop(code, None)
                continue
            candidate_codes.append(code)

        # 排序：信号强度降序，其次近20日成交额降序
        def _rank_key(code):
            pe = pending_entries[code]
            d = bars[code]
            amt = float(d["eff_amount_ma"].iloc[idx_of[code][today]]) if "eff_amount_ma" in d else 0.0
            return (pe["strength"], amt or 0.0)

        candidate_codes.sort(key=_rank_key, reverse=True)

        # 开盘前权益（用今日开盘价估值持仓）
        eq_open = cash
        for c, p in positions.items():
            d = bars.get(c)
            if d is not None and today in idx_of[c]:
                eq_open += p.shares * float(d.loc[today, "open"])
            else:
                eq_open += p.shares * p.highest_close  # 停牌沿用最近收盘

        for code in candidate_codes:
            pe = pending_entries[code]
            pe["attempts"] += 1
            d = bars[code]
            row = d.loc[today]
            open_px = float(row["open"])
            blocked, reason = _limit_blocked(
                prev_close(code, today), open_px,
                limit_pct(code, master_lookup.get(code, {}).get("name"),
                          master_lookup.get(code, {}).get("is_st")),
                "buy")
            if blocked:
                log_reject(code, pe["signal_date"], today, "buy", reason,
                           f"open={open_px:.3f}", pe["attempts"])
                if pe["attempts"] >= entry_valid:
                    bump("entry_expired")
                    pending_entries.pop(code, None)
                continue

            if len(positions) >= max_pos:
                log_reject(code, pe["signal_date"], today, "buy",
                           "max_positions", "持仓数已达上限", pe["attempts"])
                if pe["attempts"] >= entry_valid:
                    pending_entries.pop(code, None)
                continue

            target_value = target_w * eq_open
            fill = open_px * (1 + slip)
            shares = _round_lot(target_value / fill, lot)
            if shares < lot:
                log_reject(code, pe["signal_date"], today, "buy",
                           "insufficient_cash", f"目标市值{target_value:.0f}不足1手",
                           pe["attempts"])
                if pe["attempts"] >= entry_valid:
                    pending_entries.pop(code, None)
                continue
            notional = shares * fill
            comm = fee(notional, buy_comm)
            if cash < notional + comm:
                # 现金不足则缩减手数
                shares = _round_lot((cash - comm) / fill, lot)
                notional = shares * fill
                comm = fee(notional, buy_comm)
                if shares < lot or cash < notional + comm:
                    log_reject(code, pe["signal_date"], today, "buy",
                               "insufficient_cash", "现金不足", pe["attempts"])
                    pending_entries.pop(code, None)
                    continue
            cash -= notional + comm
            i = idx_of[code][today]
            stop_px = None
            if risk.get("stop_loss"):
                stop_px = fill * (1 - float(risk["stop_loss"]))
            tp_px = None
            if risk.get("take_profit"):
                tp_px = fill * (1 + float(risk["take_profit"]))
            positions[code] = Position(
                code=code, shares=shares, entry_date=today, entry_idx=i,
                entry_price=fill, entry_fee=comm, entry_cost=notional + comm,
                signal_strength=pe["strength"],
                liquidity_status=str(row.get("liq_status", "unknown")),
                highest_close=float(row["close"]),
                stop_price=stop_px,
                trailing_pct=risk.get("trailing_pct"),
                tp_price=tp_px,
                entry_signal_date=pe["signal_date"],
            )
            bump("filled")
            pending_entries.pop(code, None)

        # ---------- 2. 盘中风控：止损/止盈/移动止盈 ----------
        for code, pos in list(positions.items()):
            d = bars.get(code)
            if d is None or today not in idx_of[code]:
                continue
            row = d.loc[today]
            high, low, close = float(row["high"]), float(row["low"]), float(row["close"])
            pos.bars_held = idx_of[code][today] - pos.entry_idx

            # 移动止盈：用截至昨日的最高收盘更新（今日收盘才确认），
            # 这里用盘中 high 做保守触发判断时，止损价以昨日收盘计算。
            exit_px = None
            exit_reason = None
            # 若开盘已低于止损（跳空），且未跌停（开盘处理已过），按开盘成交
            if pos.stop_price is not None and low <= pos.stop_price:
                if float(row["open"]) <= pos.stop_price:
                    exit_px = float(row["open"])
                else:
                    exit_px = pos.stop_price
                exit_reason = "stop_loss"
            elif pos.tp_price is not None and high >= pos.tp_price:
                exit_px = pos.tp_price
                exit_reason = "take_profit"
            # 同日同时触及止盈止损，保守假设止损先成交

            if exit_px is not None:
                # 跌停开盘无法卖出的情形已在 1a 处理；此处若开盘跌停则跳过
                pc = prev_close(code, today)
                blocked, reason = _limit_blocked(
                    pc, float(row["open"]),
                    limit_pct(code, master_lookup.get(code, {}).get("name"),
                              master_lookup.get(code, {}).get("is_st")), "sell")
                if blocked and float(row["open"]) <= pos.stop_price:
                    log_reject(code, pos.entry_date, today, "sell", reason,
                               "止损日开盘跌停无法成交", 1)
                    continue
                fill = exit_px * (1 - slip)
                notional = pos.shares * fill
                comm = fee(notional, sell_comm)
                stamp_fee = notional * stamp
                cash += notional - comm - stamp_fee
                gross = (fill - pos.entry_price) * pos.shares
                net = gross - pos.entry_fee - comm - stamp_fee
                trades.append(_trade_row(
                    strategy_name, scenario, code, pos, today, idx_of[code][today],
                    fill, comm + stamp_fee, gross, net, pos.bars_held, exit_reason,
                    master_lookup, signal_source))
                positions.pop(code, None)
                continue

            # 收盘更新最高收盘 / 移动止损 / 超时
            pos.highest_close = max(pos.highest_close, close)
            if pos.trailing_pct:
                trail_stop = pos.highest_close * (1 - float(pos.trailing_pct))
                pos.stop_price = max(pos.stop_price or 0, trail_stop)
            max_hold = risk.get("max_hold_bars")
            if max_hold and pos.bars_held >= int(max_hold):
                pending_exits[code] = {
                    "reason": "timeout", "signal_date": today, "attempts": 0,
                }

        # ---------- 3. 收盘处理当日信号（T 日信号 -> 次日开盘） ----------
        for ev_row in entries_by_date.get(today, []):
            code = ev_row["code"]
            if code in positions or code in pending_entries:
                bump("duplicate_entry_ignored")
                continue
            d = bars.get(code)
            if d is None or today not in idx_of[code]:
                bump("signal_no_bar")
                continue
            row = d.loc[today]
            if not bool(row.get("liquidity_ok", False)):
                reason = "liquidity_filtered"
                if bool(row.get("turnover_abnormal", False)):
                    reason = "turnover_abnormal"
                log_reject(code, today, None, "buy", reason,
                           f"liq={row.get('liq_status')}", 0)
                continue
            pending_entries[code] = {
                "strength": ev_row["strength"], "reason": ev_row["reason"],
                "signal_date": today, "attempts": 0,
            }
            bump("entry_signal")

        for ev_row in exits_by_date.get(today, []):
            code = ev_row["code"]
            if code not in positions:
                bump("exit_without_position_ignored")
                continue
            if code in pending_exits:
                continue
            pending_exits[code] = {
                "reason": ev_row["reason"], "signal_date": today, "attempts": 0,
            }
            bump("exit_signal")

        # ---------- 4. 收盘盯市 ----------
        mv = 0.0
        for c, p in positions.items():
            d = bars.get(c)
            if d is not None and today in idx_of[c]:
                mv += p.shares * float(d.loc[today, "close"])
            else:
                mv += p.shares * p.highest_close
        equity = cash + mv
        equity_rows.append({
            "date": today, "equity": equity, "cash": cash,
            "position_value": mv, "n_positions": len(positions),
            "gross_exposure": mv / equity if equity > 0 else 0.0,
        })

    # 期末仍持仓：按最后可得收盘盯市（不平仓，计入权益），记录未平仓
    positions_end = []
    last_date = dates[-1] if dates else None
    for code, p in positions.items():
        positions_end.append({
            "code": code, "shares": p.shares, "entry_date": p.entry_date,
            "entry_price": p.entry_price, "last_date": last_date,
            "bars_held": p.bars_held, "unrealized": None,
            "entry_fee": round(float(p.entry_fee), 2),
            "entry_cost": round(float(p.entry_cost), 2),
        })

    final_equity = float(equity_rows[-1]["equity"]) if equity_rows else cash
    final_state = {
        "cash": cash,
        "equity": final_equity,
        "date": dates[-1] if dates else None,
        "positions": {code: asdict(pos) for code, pos in positions.items()},
        "pending_entries": pending_entries,
        "pending_exits": pending_exits,
    }

    eq = pd.DataFrame(equity_rows)
    if not eq.empty:
        eq["daily_return"] = eq["equity"].pct_change().fillna(0.0)
    tr = pd.DataFrame(trades)
    rj = pd.DataFrame(rejects)

    # 信号总数核对
    outcomes.setdefault("entry_signal", 0)
    outcomes.setdefault("exit_signal", 0)
    outcomes.setdefault("filled", 0)
    outcomes.setdefault("reject_liquidity_filtered", 0)
    outcomes.setdefault("reject_turnover_abnormal", 0)
    return {
        "equity": eq, "trades": tr, "rejects": rj,
        "outcomes": outcomes, "positions_end": positions_end,
        "final_state": final_state,
    }


def _trade_row(strategy, scenario, code, pos: Position, exit_date, exit_idx,
               exit_price, exit_fee, gross, net, hold_bars, reason,
               master_lookup, signal_source) -> dict:
    meta = master_lookup.get(code, {})
    return {
        "strategy": strategy,
        "scenario": scenario,
        "signal_source": signal_source,
        "code": code,
        "market": meta.get("exchange") or market_of(code),
        "board": meta.get("board") or board_of(code),
        "name": meta.get("name"),
        "entry_signal_date": pos.entry_signal_date,
        "entry_date": pos.entry_date,
        "entry_price": round(pos.entry_price, 4),
        "shares": pos.shares,
        "entry_fee": round(pos.entry_fee, 2),
        "exit_date": exit_date,
        "exit_idx": exit_idx,
        "exit_price": round(exit_price, 4),
        "exit_fee": round(exit_fee, 2),
        "gross_pnl": round(gross, 2),
        "net_pnl": round(net, 2),
        "return_pct": net / pos.entry_cost if pos.entry_cost else np.nan,
        "holding_bars": hold_bars,
        "exit_reason": reason,
        "signal_strength": pos.signal_strength,
        "liquidity_status": pos.liquidity_status,
    }
