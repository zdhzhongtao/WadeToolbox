"""缠论技术分析引擎主入口。

流水线：原始 K 线 -> 包含关系合并 -> 分型 -> 笔 -> 线段 -> 中枢 ->
MACD 背驰 -> 候选信号 -> 走势状态。

本模块只输出技术分析候选结构与信号，不下单、不构成买卖建议、不承诺收益。
仅使用 Python 标准库。
"""

from __future__ import annotations

from .bars import from_records  # noqa: F401  (对外再导出)
from .divergence import detect_divergence
from .engine_types import Bar, ChanlunResult, Signal
from .fractal import detect_fractals
from .pivot import build_pivots
from .segment import build_segments
from .signals import build_signals
from .stroke import build_strokes

DEFAULT_PARAMS: dict[str, object] = {
    "stroke_min_merged_bars": 4,
    "pivot_min_strokes": 3,
    "divergence_lookback": 2,
    "segment_enabled": True,
}


def _merge_direction(merged: list[Bar], prev: Bar) -> str:
    """判断当前合并方向：``up`` 或 ``down``。"""
    if len(merged) >= 2:
        prior = merged[-2]
        return "up" if prev.high > prior.high else "down"
    return "up" if prev.close >= prev.open else "down"


def _merge_included(prev: Bar, bar: Bar) -> bool:
    """判断两根 K 线是否存在包含关系。"""
    return (bar.high <= prev.high and bar.low >= prev.low) or (
        prev.high <= bar.high and prev.low >= bar.low
    )


def merge_bars(bars: list[Bar]) -> list[Bar]:
    """K 线包含关系处理。

    向上方向合并取高高、低高；向下方向合并取高低、低低。
    成交量、成交额求和；换手率保留首条非空值（口径见规则文档）。
    """
    merged: list[Bar] = []
    for bar in bars:
        if not merged:
            merged.append(
                Bar(
                    dt=bar.dt,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    amount=bar.amount,
                    turnover=bar.turnover,
                )
            )
            continue

        prev = merged[-1]
        if not _merge_included(prev, bar):
            merged.append(
                Bar(
                    dt=bar.dt,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    amount=bar.amount,
                    turnover=bar.turnover,
                )
            )
            continue

        direction = _merge_direction(merged, prev)
        if direction == "up":
            high = max(prev.high, bar.high)
            low = max(prev.low, bar.low)
        else:
            high = min(prev.high, bar.high)
            low = min(prev.low, bar.low)

        turnover = prev.turnover if prev.turnover is not None else bar.turnover
        merged[-1] = Bar(
            dt=prev.dt,
            open=prev.open,
            high=high,
            low=low,
            close=bar.close,
            volume=prev.volume + bar.volume,
            amount=prev.amount + bar.amount,
            turnover=turnover,
        )
    return merged


def _classify_trend(strokes: list[dict], pivots: list[dict]) -> str:
    if len(strokes) < 2:
        return "unknown"
    last_two = strokes[-2:]
    all_up = all(s["direction"] == "up" for s in last_two)
    all_down = all(s["direction"] == "down" for s in last_two)
    if all_up and last_two[-1]["high"] > last_two[0]["high"]:
        return "uptrend"
    if all_down and last_two[-1]["low"] < last_two[0]["low"]:
        return "downtrend"
    if pivots:
        return "consolidation"
    return "consolidation"


def analyze(bars: list[Bar], params: dict | None = None) -> ChanlunResult:
    """对 K 线序列执行缠论结构分析。

    参数:
        bars: :class:`Bar` 列表（建议已按日期升序）。
        params: 可选参数覆盖，键见 :data:`DEFAULT_PARAMS`。
    """
    effective = dict(DEFAULT_PARAMS)
    if params:
        effective.update(params)

    result = ChanlunResult(
        code="",
        period="",
        bars=list(bars or []),
        merged_bars=[],
        fractals=[],
        strokes=[],
        pivots=[],
        signals=[],
        divergence_notes=[],
        trend_state="unknown",
        error=None,
    )

    try:
        source = list(bars or [])
        if len(source) < 2:
            result.trend_state = "unknown"
            return result

        merged = merge_bars(source)
        result.merged_bars = merged

        fractals = detect_fractals(merged)
        result.fractals = fractals

        strokes = build_strokes(
            fractals, int(effective["stroke_min_merged_bars"])
        )
        result.strokes = strokes

        segments = build_segments(
            strokes,
            bool(effective["segment_enabled"]),
        )
        # 线段作为结构备注附在结果中（契约字段未单独列线段，挂到中枢旁的扩展信息）
        result.pivots = build_pivots(strokes, int(effective["pivot_min_strokes"]))

        closes = [bar.close for bar in merged]
        notes, flags = detect_divergence(
            strokes, closes, int(effective["divergence_lookback"])
        )
        result.divergence_notes = notes

        result.signals = build_signals(strokes, flags, result.pivots)
        result.trend_state = _classify_trend(strokes, result.pivots)

        # 线段信息并入相关备注，便于上层读取，不破坏契约字段。
        if segments:
            result.divergence_notes.append(
                f"共识别 {len(segments)} 条保守线段（线段细化已启用）"
            )
    except Exception as exc:  # noqa: BLE001 - 引擎需保证不抛异常出栈
        result.error = f"分析过程出错：{type(exc).__name__}: {exc}"
        result.trend_state = "unknown"

    return result
