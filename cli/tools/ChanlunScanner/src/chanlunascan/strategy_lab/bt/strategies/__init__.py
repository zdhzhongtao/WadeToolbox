"""策略注册表。每个策略返回 (events, risk)。

events 列：date, side(entry/exit), strength(0..1), reason, signal_price。
risk 字段（由组合引擎执行）：stop_loss / take_profit / trailing_pct /
max_hold_bars；None 表示不启用该规则。趋势类策略无硬止损/超时，
这是明确的策略设计选择，不是遗漏。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ..indicators import ema, sma, rsi, macd, donchian

REGISTRY: dict[str, dict] = {}


def register(name: str, title: str, func, risk: dict, description: str):
    REGISTRY[name] = {
        "name": name, "title": title, "func": func,
        "risk": risk, "description": description,
    }


def _cross_up(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a > b) & (a.shift(1) <= b.shift(1))


def _cross_down(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a < b) & (a.shift(1) >= b.shift(1))


def _events_from_mask(df: pd.DataFrame, mask: pd.Series, side: str,
                      reason: str, strength: pd.Series | float = 0.7
                      ) -> pd.DataFrame:
    idx = df.index[mask.fillna(False)]
    if len(idx) == 0:
        return pd.DataFrame(columns=["date", "side", "strength", "reason", "signal_price"])
    if np.isscalar(strength):
        st = pd.Series(float(strength), index=df.index)
    else:
        st = strength
    out = pd.DataFrame({
        "date": idx,
        "side": side,
        "strength": st.loc[idx].clip(0, 1).values,
        "reason": reason,
        "signal_price": df["close"].loc[idx].values,
    })
    return out


def _concat_events(entries: pd.DataFrame, exits: pd.DataFrame) -> pd.DataFrame:
    """合并买卖事件；空 DataFrame 不参与 concat，避免 pandas 未来行为警告。"""
    frames = [
        frame for frame in (entries, exits)
        if frame is not None and not frame.empty
    ]
    if not frames:
        return pd.DataFrame(columns=["date", "side", "strength", "reason", "signal_price"])
    return pd.concat(frames, ignore_index=True)


# ---------------------------------------------------------------------------
# 1. 双均线 EMA / SMA 变体
# ---------------------------------------------------------------------------
def ema_strategy(df: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, dict]:
    fast_n = int(p.get("fast", 12))
    slow_n = int(p.get("slow", 26))
    use_sma = bool(p.get("use_sma", False))
    ma_f = sma(df["close"], fast_n) if use_sma else ema(df["close"], fast_n)
    ma_s = sma(df["close"], slow_n) if use_sma else ema(df["close"], slow_n)
    strength = (ma_f - ma_s).abs() / df["close"] * 50
    entries = _events_from_mask(
        df, _cross_up(ma_f, ma_s), "entry",
        f"{ 'SMA' if use_sma else 'EMA'}{fast_n}/{slow_n}金叉", strength)
    exits = _events_from_mask(
        df, _cross_down(ma_f, ma_s), "exit",
        f"{ 'SMA' if use_sma else 'EMA'}{fast_n}/{slow_n}死叉", strength)
    return _concat_events(entries, exits), REGISTRY["ema"]["risk"]


register(
    "ema", "双均线 EMA12/26（可选 SMA20/60）", ema_strategy,
    {"stop_loss": None, "take_profit": None, "trailing_pct": None, "max_hold_bars": None},
    "金叉入场、死叉出场；无硬止损/超时，趋势反转前可能长期持有并承受回撤。"
    "参数仅可在训练段选择或使用固定常见值。",
)


# ---------------------------------------------------------------------------
# 2. MACD 动量
# ---------------------------------------------------------------------------
def macd_strategy(df: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, dict]:
    fast, slow, sig = int(p.get("fast", 12)), int(p.get("slow", 26)), int(p.get("signal", 9))
    dif, dea, hist = macd(df["close"], fast, slow, sig)
    cross_up = _cross_up(dif, dea) & (hist > 0)
    cross_down = _cross_down(dif, dea)
    hist_turn_neg = (hist.shift(1) >= 0) & (hist < 0)
    strength = (dif - dea).abs() / df["close"] * 100
    entries = _events_from_mask(df, cross_up, "entry", "MACD金叉且柱体为正", strength)
    exits = _events_from_mask(
        df, cross_down | hist_turn_neg, "exit",
        "MACD死叉或柱体转负", strength)
    return _concat_events(entries, exits), REGISTRY["macd"]["risk"]


register(
    "macd", "MACD(12,26,9) 动量", macd_strategy,
    {"stop_loss": None, "take_profit": None, "trailing_pct": None, "max_hold_bars": None},
    "DIF 上穿 DEA 且红柱入场；死叉或绿柱出现出场。震荡市可能反复止损（whipsaw），"
    "无硬止损。",
)


# ---------------------------------------------------------------------------
# 3. 唐奇安通道突破 + 移动止盈
# ---------------------------------------------------------------------------
def donchian_strategy(df: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, dict]:
    ew, xw = int(p.get("entry_window", 20)), int(p.get("exit_window", 10))
    upper, lower = donchian(df["high"], df["low"], ew, xw)
    entries = _events_from_mask(
        df, df["close"] > upper, "entry", f"突破{ew}日高点", 0.7)
    exits = _events_from_mask(
        df, df["close"] < lower, "exit", f"跌破{xw}日低点", 0.7)
    return _concat_events(entries, exits), REGISTRY["donchian"]["risk"]


register(
    "donchian", "唐奇安通道突破（20日高/10日低）", donchian_strategy,
    {"stop_loss": None, "take_profit": None,
     "trailing_pct": 0.10,
     "max_hold_bars": 60},
    "收盘突破前 20 日高点入场；跌破前 10 日低点或自持仓最高价回撤 10% "
    "（移动止盈）或持有满 60 个交易日出场。突破失败（假突破）风险较高。",
)


# ---------------------------------------------------------------------------
# 4. RSI 均值回归
# ---------------------------------------------------------------------------
def rsi_strategy(df: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, dict]:
    period = int(p.get("period", 14))
    oversold = float(p.get("oversold", 30))
    recover = float(p.get("recover", 30))
    exit_rsi = float(p.get("exit_rsi", 50))
    r = rsi(df["close"], period)
    # 前一日处于超卖区，当日回升上穿 recover
    entry_mask = (r.shift(1) < oversold) & (r > recover)
    exit_mask = r >= exit_rsi
    strength = (oversold - r.shift(1)).clip(lower=0) / 30
    entries = _events_from_mask(df, entry_mask, "entry", f"RSI{period}自超卖回升", strength)
    exits = _events_from_mask(df, exit_mask, "exit", f"RSI回到{exit_rsi:.0f}", 0.6)
    return _concat_events(entries, exits), REGISTRY["rsi"]["risk"]


register(
    "rsi", "RSI14 超卖回升均值回归", rsi_strategy,
    {"stop_loss": 0.07, "take_profit": 0.10, "trailing_pct": None, "max_hold_bars": 20},
    "RSI<30 后重新上穿 30 入场；RSI>=50 或 +10% 止盈 / -7% 止损 / 20 日超时出场。"
    "逆势接飞刀风险：强趋势中 RSI 可长期低位，止损为必要约束但不保证成交。",
)


# ---------------------------------------------------------------------------
# 5. 缩量回踩中期均线
# ---------------------------------------------------------------------------
def pullback_strategy(df: pd.DataFrame, p: dict) -> tuple[pd.DataFrame, dict]:
    ma_p = int(p.get("ma_period", 60))
    pull_p = int(p.get("pull_ma", 20))
    vol_w = int(p.get("vol_window", 20))
    vol_ratio = float(p.get("vol_ratio", 0.7))
    band = float(p.get("touch_band", 0.02))
    slope_w = int(p.get("slope_window", 5))

    ma_long = sma(df["close"], ma_p)
    ma_pull = sma(df["close"], pull_p)
    vol_ma = df["volume"].rolling(vol_w, min_periods=vol_w).mean()
    slope_up = ma_long > ma_long.shift(slope_w)

    touch = (df["low"] <= ma_pull * (1 + band)) & (df["close"] >= ma_pull * (1 - band))
    shrink = df["volume"] < vol_ratio * vol_ma
    entries = _events_from_mask(
        df, slope_up & touch & shrink, "entry",
        f"中期均线上行+回踩{pull_p}日线+缩量<{vol_ratio:.0%}", 0.7)

    trend_break = (df["close"] < ma_long) | (ma_long < ma_long.shift(slope_w))
    exits = _events_from_mask(df, trend_break, "exit", "跌破中期均线或均线走平下拐", 0.6)
    return _concat_events(entries, exits), REGISTRY["pullback"]["risk"]


register(
    "pullback", "缩量回踩均线（趋势延续）", pullback_strategy,
    {"stop_loss": 0.08, "take_profit": None, "trailing_pct": None, "max_hold_bars": 30},
    "MA60 斜率向上、价格回踩 MA20（±2% 带内）且成交量低于 20 日均量 70% 时入场；"
    "收盘跌破 MA60、MA60 走平下拐、-8% 止损或 30 日超时出场。"
    "若回踩后继续破位，止损可能因跳空/跌停无法及时成交。",
)


def get_strategy(name: str):
    if name not in REGISTRY:
        raise KeyError(f"未知策略 {name}，已注册：{list(REGISTRY)}")
    return REGISTRY[name]


def run_strategy(name: str, df: pd.DataFrame, params: dict | None = None
                 ) -> tuple[pd.DataFrame, dict]:
    """生成单只股票的信号事件。返回 (events, risk)。"""
    spec = get_strategy(name)
    params = params or {}
    return spec["func"](df, params)
