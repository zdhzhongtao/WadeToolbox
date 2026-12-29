"""候选信号生成（技术分析，非投资建议）。

- ``buy1``：下跌段结束且出现向下背驰后的第一类买点；
- ``buy2``：buy1 之后首个回调笔不跌破 buy1 低点；
- ``sell1``：上涨段结束且出现向上背驰后的第一类卖点；
- ``sell2``：sell1 之后首个反弹笔不突破 sell1 高点。

信号必须挂在已确认的笔 / 分型上；结构未确认时 strength ≤ 0.5，并在 note 注明。
strength 为内部保守评分 0..1，不代表胜率。
"""

from __future__ import annotations

from .divergence import detect_divergence  # noqa: F401  (保持模块内可引用)
from .engine_types import Signal


def _pivot_near(pivots: list[dict], stroke: dict) -> int | None:
    for p_idx, pivot in enumerate(pivots):
        if pivot["end_index"] >= stroke["start_index"] and pivot["start_index"] <= stroke["end_index"]:
            return p_idx
    return None


def _confirmed_turn(strokes: list[dict], idx: int, direction: str) -> bool:
    """判断 idx 之后是否出现反方向笔（结构转向确认）。"""
    for k in range(idx + 1, len(strokes)):
        if strokes[k]["direction"] != direction:
            return True
    return False


def build_signals(
    strokes: list[dict],
    flags: dict[int, dict],
    pivots: list[dict],
) -> list[Signal]:
    """根据笔、背驰标记与中枢生成候选信号。"""
    signals: list[Signal] = []
    buy1_refs: list[Signal] = []
    sell1_refs: list[Signal] = []

    for idx, stroke in enumerate(strokes):
        flag = flags.get(idx)
        if not flag or not flag["divergence"]:
            continue

        pivot_idx = _pivot_near(pivots, stroke)
        turning = _confirmed_turn(strokes, idx, stroke["direction"])

        if flag["type"] == "down":
            confirmed = turning
            strength = 0.5 if not confirmed else 0.75
            if pivot_idx is not None:
                strength = min(0.9, strength + 0.1)
            note = "下跌背驰第一类买点候选"
            if not confirmed:
                strength = min(0.5, strength)
                note += "；结构待确认"
            signal = Signal(
                kind="buy1",
                bar_index=stroke["end_index"],
                price=stroke["end_price"],
                dt=stroke["dt_end"],
                direction="buy",
                strength=round(strength, 2),
                note=note,
                related={
                    "stroke_index": idx,
                    "compare_stroke": flag.get("compare_stroke"),
                    "pivot_index": pivot_idx,
                },
            )
            signals.append(signal)
            buy1_refs.append(signal)
        else:
            confirmed = turning
            strength = 0.5 if not confirmed else 0.75
            if pivot_idx is not None:
                strength = min(0.9, strength + 0.1)
            note = "上涨背驰第一类卖点候选"
            if not confirmed:
                strength = min(0.5, strength)
                note += "；结构待确认"
            signal = Signal(
                kind="sell1",
                bar_index=stroke["end_index"],
                price=stroke["end_price"],
                dt=stroke["dt_end"],
                direction="sell",
                strength=round(strength, 2),
                note=note,
                related={
                    "stroke_index": idx,
                    "compare_stroke": flag.get("compare_stroke"),
                    "pivot_index": pivot_idx,
                },
            )
            signals.append(signal)
            sell1_refs.append(signal)

    # 二买：buy1 之后首个回调（向下）笔不跌破 buy1 低点
    for ref in buy1_refs:
        ref_stroke = ref.related["stroke_index"]
        for k in range(ref_stroke + 1, len(strokes)):
            stroke = strokes[k]
            if stroke["direction"] != "down":
                continue
            if stroke["low"] >= ref.price:
                pivot_idx = _pivot_near(pivots, stroke)
                strength = 0.6 if pivot_idx is not None else 0.5
                signals.append(
                    Signal(
                        kind="buy2",
                        bar_index=stroke["end_index"],
                        price=stroke["end_price"],
                        dt=stroke["dt_end"],
                        direction="buy",
                        strength=round(strength, 2),
                        note="二买候选：回调笔未跌破一买低点",
                        related={"stroke_index": k, "ref_signal": ref.kind, "pivot_index": pivot_idx},
                    )
                )
            break

    # 二卖：sell1 之后首个反弹（向上）笔不突破 sell1 高点
    for ref in sell1_refs:
        ref_stroke = ref.related["stroke_index"]
        for k in range(ref_stroke + 1, len(strokes)):
            stroke = strokes[k]
            if stroke["direction"] != "up":
                continue
            if stroke["high"] <= ref.price:
                pivot_idx = _pivot_near(pivots, stroke)
                strength = 0.6 if pivot_idx is not None else 0.5
                signals.append(
                    Signal(
                        kind="sell2",
                        bar_index=stroke["end_index"],
                        price=stroke["end_price"],
                        dt=stroke["dt_end"],
                        direction="sell",
                        strength=round(strength, 2),
                        note="二卖候选：反弹笔未突破一卖高点",
                        related={"stroke_index": k, "ref_signal": ref.kind, "pivot_index": pivot_idx},
                    )
                )
            break

    return signals
