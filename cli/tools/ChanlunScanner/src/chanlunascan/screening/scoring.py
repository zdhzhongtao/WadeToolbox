"""信号评分、过滤与排序（纯函数，便于单元测试解耦引擎）。

评分构成：

- 类别权重（buy1/sell1 与 buy2/sell2 可在 ``screening.weights`` 配置）：50%
- 信号强度 ``strength``：35%
- 趋势方向一致性：10%
- 结构完整度（分型 / 笔 / 中枢数量覆盖）：15%

过滤规则：信号类别开关（``enable_buy1`` 等）、强度下限 ``min_strength``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

KIND_SWITCH: dict[str, str] = {
    "buy1": "enable_buy1",
    "buy2": "enable_buy2",
    "sell1": "enable_sell1",
    "sell2": "enable_sell2",
}

DEFAULT_WEIGHTS: dict[str, float] = {"buy1": 1.0, "sell1": 1.0, "buy2": 0.8, "sell2": 0.8}


@dataclass
class Candidate:
    """单个技术分析候选信号。"""

    code: str
    name: str
    signal_kind: str
    direction: str
    strength: float
    score: float
    summary: str
    result: Any = None
    signal_dt: str = ""
    signal_price: float = 0.0
    news_factor: float = 0.0
    technical_score: float = 0.0
    verdict: str = "watch"
    verdict_reason: str = ""


def _weights(screening: dict[str, Any]) -> dict[str, float]:
    weights = dict(DEFAULT_WEIGHTS)
    override = screening.get("weights") or {}
    weights.update({key: float(value) for key, value in override.items()})
    return weights


def kind_enabled(kind: str, screening: dict[str, Any]) -> bool:
    switch = KIND_SWITCH.get(kind)
    if switch is None:
        return False
    return bool(screening.get(switch, True))


def trend_consistency(direction: str, trend_state: Any) -> float:
    """方向与趋势状态的一致性评分：1.0 一致，0.2 相反，0.6 中性。"""
    state = str(trend_state or "").lower()
    if state in ("uptrend", "up", "bull", "rising"):
        state = "up"
    elif state in ("downtrend", "down", "bear", "falling"):
        state = "down"
    else:
        state = "neutral"
    if direction == "buy":
        if state == "up":
            return 1.0
        if state == "down":
            return 0.2
        return 0.6
    if direction == "sell":
        if state == "down":
            return 1.0
        if state == "up":
            return 0.2
        return 0.6
    return 0.5


def structure_completeness(result: Any) -> float:
    """结构完整度：笔 40%、中枢 30%、分型 30%，数量越多越接近 1.0。"""
    parts = (("strokes", 0.4), ("pivots", 0.3), ("fractals", 0.3))
    score = 0.0
    for attr, share in parts:
        sequence = getattr(result, attr, None) or []
        score += share * min(1.0, len(sequence) / 5.0)
    return score


def score_signal(result: Any, signal: Any, screening: dict[str, Any]) -> Optional[Candidate]:
    """对单个信号评分；未通过开关或强度下限则返回 ``None``。"""
    kind = getattr(signal, "kind", None)
    if not kind or not kind_enabled(kind, screening):
        return None

    strength = float(getattr(signal, "strength", 0.0) or 0.0)
    min_strength = float(screening.get("min_strength", 0.0))
    if strength < min_strength:
        return None

    weights = _weights(screening)
    weight = float(weights.get(kind, 0.8))
    direction = getattr(signal, "direction", "") or ""
    consistency = trend_consistency(direction, getattr(result, "trend_state", None))
    structure = structure_completeness(result)
    score = round(
        weight * 0.5 + strength * 0.35 + consistency * 0.10 + structure * 0.15,
        4,
    )

    code = getattr(result, "code", "") or ""
    note = getattr(signal, "note", "") or ""
    signal_dt = getattr(signal, "dt", "") or ""
    signal_price = float(getattr(signal, "price", 0.0) or 0.0)
    summary = f"{kind} 候选信号，强度 {strength:.2f}，综合评分 {score:.2f}"
    if note:
        summary += f"。{note}"

    return Candidate(
        code=code,
        name=code,
        signal_kind=kind,
        direction=direction,
        strength=strength,
        score=score,
        summary=summary,
        result=result,
        signal_dt=signal_dt,
        signal_price=signal_price,
        technical_score=score,
    )


def apply_news_factors(
    candidates: list[Candidate],
    news_factors: dict[str, float],
    news_weight: float,
) -> list[Candidate]:
    """按新闻因子与权重调整最终评分；裁剪到 0..1。权重为 0 时技术评分不变。"""
    weight = float(news_weight or 0.0)
    for candidate in candidates:
        factor = float(news_factors.get(candidate.code, 0.0) or 0.0)
        candidate.news_factor = round(factor, 4)
        if weight == 0.0:
            candidate.score = round(candidate.technical_score, 4)
            continue
        adjusted = candidate.technical_score + weight * factor
        candidate.score = round(max(0.0, min(1.0, adjusted)), 4)
    return candidates


def _dedup_candidates(candidates: list[Candidate]) -> list[Candidate]:
    """同一代码同一类别只保留一条：优先综合评分最高，平分时取信号日最新。

    一只标的在一段行情里可能产生多条同类背驰信号；日报按"每股每类最新一条"
    口径去重，避免重复候选挤占主榜单。
    """
    best: dict[tuple[str, str], Candidate] = {}
    for candidate in candidates:
        key = (candidate.code, candidate.signal_kind)
        current = best.get(key)
        if current is None:
            best[key] = candidate
            continue
        if (candidate.score, candidate.signal_dt) > (current.score, current.signal_dt):
            best[key] = candidate
    return list(best.values())


dedupe_candidates = _dedup_candidates


TREND_CN: dict[str, str] = {"up": "上行", "down": "下行", "neutral": "震荡", "unknown": "未知"}


def _normalize_trend(state: Any) -> str:
    s = str(state or "").lower()
    if s in ("uptrend", "up", "bull", "rising"):
        return "up"
    if s in ("downtrend", "down", "bear", "falling"):
        return "down"
    return "neutral"


def resolve_verdicts(candidates: list[Candidate]) -> list[Candidate]:
    """对每只标的给出单一裁决方向：``buy`` / ``sell`` / ``watch``。

    口径：取该标的最新一条有效信号为基准，结合当前趋势状态——
    信号方向与趋势一致则给出对应倾向；信号与趋势背离则降级 ``watch``；
    其余历史反向信号随同一裁决口径标注，但不进入对应主榜单。
    裁决仅为技术候选倾向，不构成买卖建议。
    """
    grouped: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        grouped.setdefault(candidate.code, []).append(candidate)

    for code, group in grouped.items():
        latest = max(group, key=lambda c: c.signal_dt)
        trend = _normalize_trend(getattr(latest.result, "trend_state", ""))
        trend_cn = TREND_CN.get(trend, TREND_CN["unknown"])
        base = f"最新信号 {latest.signal_kind}（{latest.signal_dt or '日期缺失'}），当前趋势：{trend_cn}"

        if latest.direction == "buy":
            if trend == "down":
                verdict, reason = "watch", f"{base}；买点信号与下跌趋势不一致，列入观察等待结构确认"
            else:
                verdict, reason = "buy", f"{base}；偏多候选"
        elif latest.direction == "sell":
            if trend == "up":
                verdict, reason = "watch", f"{base}；卖点信号与上涨趋势不一致，列入观察等待结构确认"
            else:
                verdict, reason = "sell", f"{base}；偏空候选"
        else:
            verdict, reason = "watch", f"{base}；方向不明确，列入观察"

        for candidate in group:
            candidate.verdict = verdict
            candidate.verdict_reason = reason
    return candidates


def latest_trading_dates(available_dates: Iterable[str], limit: int) -> list[str]:
    """取数据中最近的 N 个交易日；按字符串日期排序（YYYY-MM-DD 可直接比较）。"""
    count = int(limit)
    if count <= 0:
        return []
    dates = sorted({str(date) for date in available_dates if date})
    return dates[-count:]


def filter_recent_candidates(
    candidates: Iterable[Candidate],
    available_dates: Iterable[str],
    lookback_trading_days: int = 3,
) -> list[Candidate]:
    """只保留最近 N 个交易日出现的信号。

    日线数据可能因停牌、节假日产生自然日缺口，因此时效口径使用实际出现的交易日，
    而不是 ``today - N 个自然日``。缺少信号日期的历史记录不进入每日日报。
    """
    count = int(lookback_trading_days)
    items = list(candidates)
    if count <= 0:
        return items

    dates = latest_trading_dates(available_dates, count)
    if not dates:
        dates = latest_trading_dates(
            (candidate.signal_dt for candidate in items if candidate.signal_dt),
            count,
        )
    if not dates:
        return []

    cutoff = dates[0]
    return [candidate for candidate in items if candidate.signal_dt and candidate.signal_dt >= cutoff]


def collect_candidates(
    results: Iterable[Any],
    screening: dict[str, Any],
    news_factors: Optional[dict[str, float]] = None,
    news_weight: float = 0.0,
    dedupe: bool = True,
) -> list[Candidate]:
    """收集全部通过过滤的候选（未截断），按评分降序、强度次之排序。"""
    candidates: list[Candidate] = []
    for result in results:
        if getattr(result, "error", None):
            continue
        for signal in getattr(result, "signals", []) or []:
            candidate = score_signal(result, signal, screening)
            if candidate:
                candidates.append(candidate)
    apply_news_factors(candidates, news_factors or {}, news_weight)
    if dedupe:
        candidates = _dedup_candidates(candidates)
        resolve_verdicts(candidates)
    candidates.sort(key=lambda c: (-c.score, -c.strength, c.code, c.signal_kind))
    return candidates


def rank_candidates(candidates: list[Candidate], max_results: int) -> list[Candidate]:
    """按 ``max_results`` 截断主榜单；其余进入观察名单。"""
    limit = max(int(max_results), 0)
    return candidates[:limit]
