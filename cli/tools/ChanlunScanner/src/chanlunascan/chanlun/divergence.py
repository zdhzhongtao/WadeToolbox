"""MACD 计算与背驰识别。

MACD 仅用标准库列表计算：
- EMA12 / EMA26；
- DIF = EMA12 - EMA26；
- DEA = EMA9(DIF)；
- MACD 柱 = 2 * (DIF - DEA)。

背驰口径（保守）：
- 向下背驰：价格创新低，但向下动能（绿柱面积或 DIF 低点）未创新低；
- 向上背驰：价格创新高，但向上动能（红柱面积或 DIF 高点）未创新高。
柱面积 = 区间内柱值绝对值之和。
"""

from __future__ import annotations


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    factor = 2.0 / (period + 1.0)
    result: list[float] = [values[0]]
    for value in values[1:]:
        result.append(result[-1] * (1.0 - factor) + value * factor)
    return result


def compute_macd(closes: list[float]) -> tuple[list[float], list[float], list[float]]:
    """返回 (DIF, DEA, MACD 柱) 三个等长列表。"""
    if not closes:
        return [], [], []
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = _ema(dif, 9)
    hist = [2.0 * (d - e) for d, e in zip(dif, dea)]
    return dif, dea, hist


def _interval_area(hist: list[float], start: int, end: int) -> float:
    lo = max(0, start)
    hi = min(len(hist) - 1, end)
    if hi < lo:
        return 0.0
    return sum(abs(hist[k]) for k in range(lo, hi + 1))


def _interval_extreme(values: list[float], start: int, end: int, take_max: bool) -> float:
    lo = max(0, start)
    hi = min(len(values) - 1, end)
    if hi < lo:
        return 0.0
    segment = values[lo : hi + 1]
    return max(segment) if take_max else min(segment)


def detect_divergence(
    strokes: list[dict],
    closes: list[float],
    lookback: int,
) -> tuple[list[str], dict[int, dict]]:
    """识别笔级别背驰。

    返回:
        notes: 中文背驰说明列表；
        flags: ``{笔下标: {"type": "down"/"up", "divergence": bool,
                "note": str, "compare_stroke": int}}``。
    """
    notes: list[str] = []
    flags: dict[int, dict] = {}
    dif, _dea, hist = compute_macd(closes)
    if not strokes or not dif:
        return notes, flags

    same_dir: dict[str, list[int]] = {"up": [], "down": []}
    for idx, stroke in enumerate(strokes):
        same_dir[stroke["direction"]].append(idx)

    for direction, indices in same_dir.items():
        for pos, idx in enumerate(indices):
            stroke = strokes[idx]
            prev_pool = indices[max(0, pos - lookback) : pos]
            if not prev_pool:
                continue
            prev_idx = prev_pool[-1]
            prev = strokes[prev_idx]

            start = min(stroke["start_index"], prev["start_index"])
            end = max(stroke["end_index"], prev["end_index"])
            curr_area = _interval_area(hist, stroke["start_index"], stroke["end_index"])
            prev_area = _interval_area(hist, prev["start_index"], prev["end_index"])
            curr_dif_extreme = _interval_extreme(dif, start, end, take_max=(direction == "up"))
            prev_dif_extreme = _interval_extreme(
                dif, prev["start_index"], prev["end_index"], take_max=(direction == "up")
            )

            if direction == "down":
                price_new_extreme = stroke["low"] < prev["low"]
                momentum_weaker = curr_area < prev_area or curr_dif_extreme > prev_dif_extreme
                divergence = price_new_extreme and momentum_weaker
                note = (
                    "向下背驰：价格创新低而向下动能未创新低"
                    if divergence
                    else "下跌段未形成向下背驰"
                )
            else:
                price_new_extreme = stroke["high"] > prev["high"]
                momentum_weaker = curr_area < prev_area or curr_dif_extreme < prev_dif_extreme
                divergence = price_new_extreme and momentum_weaker
                note = (
                    "向上背驰：价格创新高而向上动能未创新高"
                    if divergence
                    else "上涨段未形成向上背驰"
                )

            flags[idx] = {
                "type": direction,
                "divergence": divergence,
                "note": note,
                "compare_stroke": prev_idx,
                "curr_area": curr_area,
                "prev_area": prev_area,
            }
            if divergence:
                notes.append(f"第 {idx + 1} 笔相对第 {prev_idx + 1} 笔：{note}")

    return notes, flags
