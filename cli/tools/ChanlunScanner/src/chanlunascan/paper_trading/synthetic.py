"""离线合成行情与简单均线信号（测试、CLI 冒烟、API 演示）。

不访问网络、不连接行情库；生成的是带周期性的确定性随机游走，仅用于验证
模拟盘流水线，**不代表任何真实证券走势，不构成投资建议**。
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Optional

import numpy as np
import pandas as pd


def _business_days(n: int, start: str) -> list[str]:
    d0 = pd.Timestamp(start)
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range(d0, periods=n)]


def normalize_code(code: str) -> str:
    """把 6 位代码归一化为带交易所后缀的 Wind 风格代码（仅演示口径）。"""
    c = str(code).strip().upper()
    if "." in c:
        return c
    if len(c) == 6 and c.isdigit():
        if c.startswith(("60", "68", "9")):
            return f"{c}.SH"
        if c.startswith(("00", "30", "20")):
            return f"{c}.SZ"
        if c.startswith(("43", "83", "87", "88")):
            return f"{c}.BJ"
    return c


def generate_synthetic_panel(
    n_codes: int = 3,
    n_days: int = 60,
    start_date: str = "2024-01-02",
    *,
    seed: int = 7,
    base_price: float = 10.0,
    codes: Optional[list[str]] = None,
) -> pd.DataFrame:
    """生成多只股票的日 K 长表（含流动性/换手代理字段）。

    价格由正弦周期 + 小幅噪声构成，确保会出现均线金叉/死叉；成交量与成交额
    恒定在较高水平，避免触发流动性过滤（个别代码可通过参数制造低流动性）。

    ``codes`` 给定时代码数量以其为准（自动补 ``.SH/.SZ/.BJ`` 后缀），
    ``n_codes`` 仅在未指定时使用。
    """
    rng = np.random.default_rng(seed)
    dates = _business_days(n_days, start_date)
    if codes:
        code_list = [normalize_code(c) for c in codes]
    else:
        code_list = [f"6000{ci:02d}.SH" for ci in range(n_codes)]
    n_codes = len(code_list)
    rows: list[dict] = []
    for ci, code in enumerate(code_list):
        # 每只股票不同周期/相位，制造交错的涨跌段。
        period = 18 + 4 * (ci % 3)
        phase = ci * 0.9
        price = base_price * (1 + 0.02 * ci)
        for di, d in enumerate(dates):
            wave = math.sin(2 * math.pi * di / period + phase)
            drift = 0.0015 * wave
            shock = float(rng.normal(0, 0.004))
            ret = drift + shock
            open_ = price
            close = max(2.0, open_ * (1 + ret))
            high = max(open_, close) * 1.004
            low = min(open_, close) * 0.996
            # 成交额代理 = volume*close，默认高于 2000 万流动性阈值；
            # 需要构造低流动性拒单时由测试显式传小成交量/低 amount。
            volume = float(8_000_000 + 200_000 * (ci % 2))
            amount = volume * close  # 代理成交额（与新浪口径一致，标记 proxy）
            rows.append({
                "wind_code": code,
                "trade_date": d,
                "open": round(open_, 4),
                "high": round(high, 4),
                "low": round(low, 4),
                "close": round(close, 4),
                "volume": volume,
                "amount": round(amount, 2),
                "turnover_rate": 1.0,
                "avg_price": round(close, 4),
                "adjustment_type": "0",
                "liquidity_ok": True,
                "turnover_abnormal": False,
                "liq_status": "proxy_volume_price",
                "eff_amount_ma": round(amount, 2),
            })
            price = close
    return pd.DataFrame(rows)


def ma_cross_events(
    df: pd.DataFrame,
    *,
    fast: int = 5,
    slow: int = 10,
) -> pd.DataFrame:
    """按收盘价计算快/慢均线，金叉产生 entry、死叉产生 exit 信号。

    信号在收盘日生成，由引擎按 T+1 开盘成交；与严格引擎口径一致。
    """
    events: list[dict] = []
    for code, g in df.groupby("wind_code", sort=True):
        g = g.sort_values("trade_date")
        close = g["close"].to_numpy(dtype="float64")
        dates = g["trade_date"].to_numpy()
        price = close
        ma_f = np.full(len(close), np.nan, dtype="float64")
        ma_s = np.full(len(close), np.nan, dtype="float64")
        if len(close) >= fast:
            ma_f[fast - 1:] = np.lib.stride_tricks.sliding_window_view(
                close, fast).mean(axis=1)
        if len(close) >= slow:
            ma_s[slow - 1:] = np.lib.stride_tricks.sliding_window_view(
                close, slow).mean(axis=1)
        diff = ma_f - ma_s
        for i in range(1, len(diff)):
            if pd.isna(diff[i]) or pd.isna(diff[i - 1]):
                continue
            if diff[i - 1] <= 0 < diff[i]:
                events.append({
                    "code": code, "date": str(dates[i]), "side": "entry",
                    "strength": 0.8, "reason": f"ma{fast}_cross_ma{slow}_golden",
                    "signal_price": float(price[i]),
                })
            elif diff[i - 1] >= 0 > diff[i]:
                events.append({
                    "code": code, "date": str(dates[i]), "side": "exit",
                    "strength": 0.8, "reason": f"ma{fast}_cross_ma{slow}_dead",
                    "signal_price": float(price[i]),
                })
    return pd.DataFrame(events, columns=[
        "code", "date", "side", "strength", "reason", "signal_price"])
