"""绩效指标计算。无风险利率固定为 0（任务口径）。"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _years_between(dates: pd.Series) -> float:
    if len(dates) < 2:
        return 1.0
    try:
        d0 = pd.Timestamp(str(dates.iloc[0]))
        d1 = pd.Timestamp(str(dates.iloc[-1]))
        return max((d1 - d0).days / 365.25, 1e-9)
    except Exception:
        return len(dates) / 252


def equity_metrics(eq: pd.DataFrame, trades: pd.DataFrame,
                   initial_cash: float, label: str = "") -> dict:
    """从日权益与成交记录计算核心指标。"""
    if eq is None or eq.empty:
        return {"label": label, "n_days": 0}
    eq = eq.sort_values("date").reset_index(drop=True)
    equity = eq["equity"].astype(float)
    rets = eq["daily_return"].fillna(0.0).astype(float)
    n = len(eq)
    years = _years_between(eq["date"])

    total_ret = equity.iloc[-1] / initial_cash - 1
    ann_ret = (equity.iloc[-1] / initial_cash) ** (1 / years) - 1 if years > 0 else np.nan
    ann_vol = rets.std(ddof=0) * np.sqrt(252)
    running_max = equity.cummax()
    dd = equity / running_max - 1
    max_dd = float(dd.min())
    sharpe = (rets.mean() * 252) / (rets.std(ddof=0) * np.sqrt(252)) if rets.std(ddof=0) > 0 else np.nan
    calmar = ann_ret / abs(max_dd) if max_dd < 0 else np.nan

    avg_exposure = float(eq["gross_exposure"].mean()) if "gross_exposure" in eq else np.nan
    avg_pos = float(eq["n_positions"].mean()) if "n_positions" in eq else np.nan

    # 换手：双边成交额 / 平均权益 / 年数
    turnover_ann = np.nan
    turnover_cum = np.nan
    if trades is not None and not trades.empty:
        buy_notional = (trades["shares"] * trades["entry_price"]).sum()
        sell_notional = (trades["shares"] * trades["exit_price"]).sum()
        total_notional = float(buy_notional + sell_notional)
        avg_equity = float(equity.mean())
        turnover_cum = total_notional / avg_equity if avg_equity > 0 else np.nan
        turnover_ann = turnover_cum / years if years > 0 else np.nan

    win_rate = pl_ratio = avg_hold = avg_trade_ret = np.nan
    n_trades = 0
    if trades is not None and not trades.empty:
        closed = trades[trades["exit_date"].notna()]
        n_trades = len(closed)
        if n_trades:
            wins = closed[closed["net_pnl"] > 0]
            losses = closed[closed["net_pnl"] <= 0]
            win_rate = len(wins) / n_trades
            avg_win = wins["return_pct"].mean() if len(wins) else np.nan
            avg_loss = abs(losses["return_pct"].mean()) if len(losses) else np.nan
            pl_ratio = avg_win / avg_loss if avg_loss and avg_loss > 0 else np.nan
            avg_hold = float(closed["holding_bars"].mean())
            avg_trade_ret = float(closed["return_pct"].mean())

    return {
        "label": label,
        "n_days": n,
        "years": round(years, 3),
        "final_equity": round(float(equity.iloc[-1]), 2),
        "total_return": total_ret,
        "annual_return": ann_ret,
        "annual_volatility": ann_vol,
        "max_drawdown": max_dd,
        "sharpe_rf0": sharpe,
        "calmar": calmar,
        "win_rate": win_rate,
        "profit_loss_ratio": pl_ratio,
        "avg_holding_bars": avg_hold,
        "avg_trade_return": avg_trade_ret,
        "n_trades": n_trades,
        "turnover_annual": turnover_ann,
        "turnover_cumulative": turnover_cum,
        "avg_exposure": avg_exposure,
        "avg_n_positions": avg_pos,
    }


def annual_returns(eq: pd.DataFrame) -> pd.DataFrame:
    if eq is None or eq.empty:
        return pd.DataFrame(columns=["year", "annual_return"])
    d = eq.copy()
    d["year"] = d["date"].astype(str).str[:4]
    rows = []
    for y, g in d.groupby("year"):
        g = g.sort_values("date")
        # 年初基准：用上一年末权益；此处用当年首日开盘前权益近似=首日 equity/ (1+ret)
        first_eq = g["equity"].iloc[0] / (1 + g["daily_return"].iloc[0])
        last_eq = g["equity"].iloc[-1]
        rows.append({"year": y, "annual_return": last_eq / first_eq - 1,
                     "n_days": len(g)})
    return pd.DataFrame(rows)


def drawdown_series(eq: pd.DataFrame) -> pd.DataFrame:
    if eq is None or eq.empty:
        return pd.DataFrame(columns=["date", "equity", "drawdown"])
    d = eq.sort_values("date").copy()
    d["drawdown"] = d["equity"] / d["equity"].cummax() - 1
    return d[["date", "equity", "drawdown"]]


def market_breakdown(trades: pd.DataFrame) -> pd.DataFrame:
    if trades is None or trades.empty:
        return pd.DataFrame(columns=["market", "n_trades", "win_rate",
                                     "avg_return", "median_return",
                                     "sum_return_pct", "sum_net_pnl"])
    rows = []
    for m, g in trades.groupby("market"):
        closed = g[g["exit_date"].notna()]
        rows.append({
            "market": m,
            "n_trades": len(closed),
            "win_rate": (closed["net_pnl"] > 0).mean() if len(closed) else np.nan,
            "avg_return": closed["return_pct"].mean() if len(closed) else np.nan,
            "median_return": closed["return_pct"].median() if len(closed) else np.nan,
            "sum_return_pct": closed["return_pct"].sum() if len(closed) else 0.0,
            "sum_net_pnl": closed["net_pnl"].sum() if len(closed) else 0.0,
        })
    return pd.DataFrame(rows)


def excess_vs_benchmark(eq: pd.DataFrame, bench: pd.DataFrame) -> dict:
    """相对内部等权基准的累计/年化超额（非指数基准）。"""
    if eq is None or eq.empty or bench is None or bench.empty:
        return {"excess_total": np.nan, "excess_annual": np.nan,
                "bench_total": np.nan, "bench_annual": np.nan}
    m = eq.merge(bench[["date", "bench_ret", "bench_equity"]], on="date", how="left")
    m["bench_ret"] = m["bench_ret"].fillna(0.0)
    m["bench_equity"] = (1 + m["bench_ret"]).cumprod()
    years = _years_between(m["date"])
    strat_total = m["equity"].iloc[-1] / m["equity"].iloc[0] - 1
    bench_total = m["bench_equity"].iloc[-1] / m["bench_equity"].iloc[0] - 1
    return {
        "excess_total": strat_total - bench_total,
        "excess_annual": (1 + strat_total) ** (1 / years) - (1 + bench_total) ** (1 / years),
        "bench_total": bench_total,
        "bench_annual": (1 + bench_total) ** (1 / years) - 1,
    }
