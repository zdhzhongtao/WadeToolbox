"""个股-策略适配评分（离线规则模型，不预测收益、不自动交易）。

评分只使用本地日 K 的趋势、波动、流动性、数据长度与当前位置等可观测特征，
输出 0..100 的适配度和可解释原因。它不是胜率/收益承诺，也不替代回测与
策略版本的真实成交结果。
"""

from __future__ import annotations

import math
from typing import Any, Optional

import pandas as pd

from .strategies import STRATEGY_CATALOG, canonical_strategy_name

FIT_STRATEGIES = ("ema", "macd", "donchian", "rsi", "pullback")


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _clamp(x: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(x)))


def features_from_panel(df: pd.DataFrame, *, lookback: int = 180) -> dict[str, Any]:
    """从单只股票日 K 计算评分特征；数据不足时返回 data_status=insufficient。"""
    if df is None or df.empty:
        return {"data_status": "empty", "rows": 0, "reasons": ["无日K数据"]}
    g = df.sort_values("trade_date").tail(int(lookback)).copy()
    close = pd.to_numeric(g["close"], errors="coerce")
    high = pd.to_numeric(g.get("high"), errors="coerce")
    low = pd.to_numeric(g.get("low"), errors="coerce")
    volume = pd.to_numeric(g.get("volume"), errors="coerce")
    amount = pd.to_numeric(g.get("amount"), errors="coerce")
    rows = int(len(g))
    latest = _finite(close.iloc[-1]) if rows else 0.0
    if rows < 60 or latest <= 0:
        return {
            "data_status": "insufficient", "rows": rows, "latest_close": latest,
            "reasons": [f"有效日K仅{rows}行，少于60行，评分仅作数据不足提示"],
        }

    ma20 = close.rolling(20, min_periods=20).mean().iloc[-1]
    ma60 = close.rolling(60, min_periods=60).mean().iloc[-1]
    ma20_prev = close.rolling(20, min_periods=20).mean().iloc[-6] if rows >= 25 else ma20
    ma60_prev = close.rolling(60, min_periods=60).mean().iloc[-6] if rows >= 65 else ma60
    slope20 = (ma20 / ma20_prev - 1.0) if ma20_prev and ma20_prev > 0 else 0.0
    slope60 = (ma60 / ma60_prev - 1.0) if ma60_prev and ma60_prev > 0 else 0.0
    trend_strength = abs(ma20 - ma60) / latest if ma60 > 0 else 0.0
    alignment = 1.0 if ma20 > ma60 else (-1.0 if ma20 < ma60 else 0.0)
    returns = close.pct_change().dropna()
    volatility = float(returns.tail(20).std() * math.sqrt(252)) if len(returns) >= 10 else 0.0
    amount_ma20 = float(amount.tail(20).mean()) if amount.notna().any() else 0.0
    volume_ma20 = float(volume.tail(20).mean()) if volume.notna().any() else 0.0
    latest_volume = float(volume.iloc[-1]) if len(volume) else 0.0
    drawdown60 = latest / float(high.tail(60).max()) - 1.0 if high.tail(60).max() > 0 else 0.0
    range_position = (
        (latest - float(low.tail(60).min())) /
        (float(high.tail(60).max()) - float(low.tail(60).min()))
        if float(high.tail(60).max()) > float(low.tail(60).min()) else 0.5
    )
    rsi14 = _rsi(close, 14)
    touch_pullback = bool(
        low.tail(1).iloc[0] <= ma20 * 1.02 and latest >= ma20 * 0.98
        and latest <= ma20 * 1.03
    ) if ma20 > 0 else False
    shrink_volume = bool(
        latest_volume < 0.7 * volume_ma20 and volume_ma20 > 0
    )

    return {
        "data_status": "ok",
        "rows": rows,
        "latest_close": round(latest, 4),
        "ma20": round(float(ma20), 4),
        "ma60": round(float(ma60), 4),
        "slope20": round(slope20, 6),
        "slope60": round(slope60, 6),
        "trend_strength": round(trend_strength, 6),
        "alignment": alignment,
        "volatility_annualized": round(volatility, 6),
        "amount_ma20": round(amount_ma20, 2),
        "volume_ma20": round(volume_ma20, 2),
        "drawdown60": round(drawdown60, 6),
        "range_position": round(range_position, 4),
        "rsi14": round(rsi14, 2),
        "touch_pullback": touch_pullback,
        "shrink_volume": shrink_volume,
    }


def _rsi(close: pd.Series, period: int) -> float:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).rolling(period, min_periods=period).mean()
    if loss.iloc[-1] == 0:
        return 100.0 if gain.iloc[-1] > 0 else 50.0
    rs = gain.iloc[-1] / loss.iloc[-1]
    return float(100 - 100 / (1 + rs))


def score_strategy(code: str, strategy: str, features: dict[str, Any]) -> dict[str, Any]:
    """返回单只股票对单个策略的适配评分与原因。"""
    name = canonical_strategy_name(strategy)
    if features.get("data_status") != "ok":
        return {
            "wind_code": code, "strategy_name": name, "score": 0.0,
            "tier": "insufficient_data", "confidence": 0.2,
            "reasons": features.get("reasons", ["数据不足"]),
            "features": features,
        }

    score = 45.0
    reasons: list[str] = []
    trend = float(features.get("trend_strength", 0.0))
    slope20 = float(features.get("slope20", 0.0))
    slope60 = float(features.get("slope60", 0.0))
    align = float(features.get("alignment", 0.0))
    vol = float(features.get("volatility_annualized", 0.0))
    amount = float(features.get("amount_ma20", 0.0))
    range_pos = float(features.get("range_position", 0.5))
    rsi = float(features.get("rsi14", 50))
    liquidity_ok = amount >= 20_000_000
    if liquidity_ok:
        score += 8
        reasons.append("20日均成交额满足流动性代理阈值")
    else:
        score -= 10
        reasons.append("20日均成交额偏低，滑点/冲击成本可能较高")

    if name in ("ema", "macd"):
        trend_score = min(28, trend * 900)
        slope_score = min(12, abs(slope20) * 900 + abs(slope60) * 500)
        score += trend_score + slope_score
        if align != 0 and slope20 * align > 0:
            score += 7
            reasons.append("均线排列与短期斜率方向一致")
        if vol > 0.45:
            score -= 5
            reasons.append("波动率较高，震荡市金叉/死叉可能反复")
        else:
            reasons.append("趋势强度与斜率可用于均线/动量规则")
    elif name == "donchian":
        breakout_room = max(0.0, 1.0 - range_pos)
        score += min(18, trend * 700) + (8 if range_pos > 0.75 else 0)
        if vol > 0.35:
            score += 5
            reasons.append("波动弹性较高，通道突破空间相对更大")
        if range_pos < 0.35:
            score -= 5
            reasons.append("接近区间下沿，突破策略缺少当前位置证据")
        reasons.append("唐奇安规则依赖有效突破与假突破过滤")
    elif name == "rsi":
        range_bound = max(0.0, 1.0 - min(1.0, trend * 1200))
        score += 16 * range_bound
        if 0.25 <= range_pos <= 0.75:
            score += 7
            reasons.append("价格位于区间中部，均值回归环境更有利")
        if rsi < 35:
            score += 8
            reasons.append("RSI处于超卖区域附近")
        elif rsi > 65:
            score += 5
            reasons.append("RSI处于偏高区域，等待回落/退出信号")
        if align != 0 and trend > 0.08:
            score -= 8
            reasons.append("强趋势中逆势均值回归可能接飞刀")
    elif name == "pullback":
        if slope60 > 0 and align > 0:
            score += 18
            reasons.append("中期均线向上且多头排列")
        else:
            score -= 8
            reasons.append("中期趋势未确认向上")
        if features.get("touch_pullback"):
            score += 12
            reasons.append("当前价格接近20日回踩带")
        if features.get("shrink_volume"):
            score += 8
            reasons.append("回踩伴随缩量，符合缩量回踩口径")
        if float(features.get("drawdown60", 0)) < -0.18:
            score -= 6
            reasons.append("距60日高点回撤较大，需警惕趋势破坏")
    else:
        score += 5

    score = _clamp(score)
    tier = "strong" if score >= 75 else ("moderate" if score >= 55 else "weak")
    confidence = 0.45 if features.get("rows", 0) < 120 else 0.65
    if not liquidity_ok:
        tier = "weak" if tier == "strong" else tier
    reasons.append("评分为离线规则适配度，不代表未来收益或成交概率")
    return {
        "wind_code": code,
        "strategy_name": name,
        "score": round(score, 2),
        "tier": tier,
        "confidence": confidence,
        "reasons": reasons,
        "features": features,
    }


def score_panel(df: pd.DataFrame, *, snapshot_date: Optional[str] = None,
                 strategies: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """对多股票长表批量评分；每只股票输出所有目标策略。"""
    names = strategies or list(FIT_STRATEGIES)
    if df is None or df.empty:
        return []
    result: list[dict[str, Any]] = []
    for code, group in df.groupby("wind_code", sort=True):
        features = features_from_panel(group)
        date = snapshot_date or str(group.sort_values("trade_date")["trade_date"].iloc[-1])
        for strategy in names:
            row = score_strategy(str(code), strategy, features)
            row["snapshot_date"] = str(date)
            result.append(row)
    return result


def catalog_summary() -> list[dict[str, Any]]:
    return [
        {
            "strategy_name": key,
            "title": entry["title"],
            "strategy_type": entry["strategy_type"],
            "default_params": entry["default_params"],
            "risk_config": entry["risk_config"],
            "lookback_days": entry["lookback_days"],
            "streaming": entry["streaming"],
        }
        for key, entry in STRATEGY_CATALOG.items()
    ]
