"""绩效统计纯函数：交易记录 + 净值曲线 -> 汇总指标（便于单元测试）。

交易记录约定为字典，单笔已实现收益百分比取 ``pct``（兼容 ``return_pct``），
单位为小数（如 0.05 表示 5%）。空序列给出安全默认值：计数 0，比率 / 均值为
``None``，最大回撤与总收益为 0。
"""

from __future__ import annotations

from typing import Any, Sequence


def _realized_pct(trade: dict[str, Any]) -> float:
    value = trade.get("pct", trade.get("return_pct", 0.0))
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _max_drawdown(equity: Sequence[float]) -> float:
    """基于净值曲线的最大回撤（峰值到其后谷值的最大跌幅比例）。"""
    if not equity:
        return 0.0
    peak = float(equity[0])
    worst = 0.0
    for raw in equity:
        value = float(raw)
        if value > peak:
            peak = value
        if peak > 0:
            drawdown = (peak - value) / peak
            if drawdown > worst:
                worst = drawdown
    return worst


def compute_stats(
    trades: Sequence[dict[str, Any]],
    equity_curve: Sequence[float],
    initial_cash: float,
) -> dict[str, Any]:
    """汇总胜率、盈亏比、盈亏因子、最大回撤、总收益与期末净值。"""
    trade_list = list(trades)
    equity = [float(value) for value in equity_curve]
    cash = float(initial_cash)

    wins = [trade for trade in trade_list if _realized_pct(trade) > 0]
    losses = [trade for trade in trade_list if _realized_pct(trade) < 0]
    trade_count = len(trade_list)

    win_rate = len(wins) / trade_count if trade_count else 0.0
    avg_win = sum(_realized_pct(t) for t in wins) / len(wins) if wins else None
    avg_loss = sum(_realized_pct(t) for t in losses) / len(losses) if losses else None

    gross_profit = sum(_realized_pct(t) for t in wins)
    gross_loss = sum(-_realized_pct(t) for t in losses)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None

    max_drawdown = _max_drawdown(equity)
    final_equity = equity[-1] if equity else cash
    total_return = (final_equity / cash - 1.0) if cash > 0 else 0.0

    return {
        "trade_count": trade_count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(win_rate, 6),
        "avg_win_pct": round(avg_win, 6) if avg_win is not None else None,
        "avg_loss_pct": round(avg_loss, 6) if avg_loss is not None else None,
        "profit_factor": round(profit_factor, 6) if profit_factor is not None else None,
        "max_drawdown": round(max_drawdown, 6),
        "total_return": round(total_return, 6),
        "final_equity": round(final_equity, 4),
        "initial_cash": cash,
    }
