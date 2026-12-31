"""常用技术指标（全部为只使用 T 日及以前数据的向量化实现）。"""

from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, period: int) -> pd.Series:
    return s.ewm(span=period, adjust=False, min_periods=period).mean()


def sma(s: pd.Series, period: int) -> pd.Series:
    return s.rolling(period, min_periods=period).mean()


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder RSI。avg_loss=0 且 avg_gain>0 时为 100；avg_gain=0 时为 0。"""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - 100 / (1 + rs)
    rsi = rsi.where(~(avg_loss == 0), 100.0)
    rsi = rsi.where(~(avg_gain == 0), 0.0)
    return rsi


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
         ) -> tuple[pd.Series, pd.Series, pd.Series]:
    dif = ema(close, fast) - ema(close, slow)
    dea = dif.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = 2 * (dif - dea)
    return dif, dea, hist


def donchian(high: pd.Series, low: pd.Series, entry_w: int, exit_w: int
             ) -> tuple[pd.Series, pd.Series]:
    # 突破通道使用“前 N 日”高低点（不含当日），避免当日高低点未来函数
    upper = high.rolling(entry_w, min_periods=entry_w).max().shift(1)
    lower = low.rolling(exit_w, min_periods=exit_w).min().shift(1)
    return upper, lower


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    return true_range(high, low, close).ewm(
        alpha=1 / period, adjust=False, min_periods=period).mean()
