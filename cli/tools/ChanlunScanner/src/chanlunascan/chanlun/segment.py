"""线段识别（保守口径）。

线段由至少三笔构成，且首尾笔方向相同；规则不足以确认时不强行划段。
"""

from __future__ import annotations


def build_segments(strokes: list[dict], enabled: bool, min_strokes: int = 3) -> list[dict]:
    """把笔序列切分为线段。

    参数:
        strokes: 笔列表。
        enabled: 是否启用线段细化；关闭时返回空列表。
        min_strokes: 构成一条线段所需的最少笔数，默认 3。

    线段字典字段:
        - ``start_stroke`` / ``end_stroke``：笔序列下标；
        - ``direction``：``up`` / ``down``；
        - ``high`` / ``low`` / ``start_index`` / ``end_index`` /
          ``dt_start`` / ``dt_end``；
        - ``note``：结构确认说明。
    """
    segments: list[dict] = []
    if not enabled or len(strokes) < min_strokes:
        return segments

    i = 0
    while i <= len(strokes) - min_strokes:
        window = strokes[i : i + min_strokes]
        first = window[0]
        last = window[-1]
        if first["direction"] != last["direction"]:
            i += 1
            continue

        high = max(item["high"] for item in window)
        low = min(item["low"] for item in window)
        segments.append(
            {
                "start_stroke": i,
                "end_stroke": i + min_strokes - 1,
                "direction": first["direction"],
                "high": high,
                "low": low,
                "start_index": first["start_index"],
                "end_index": last["end_index"],
                "dt_start": first["dt_start"],
                "dt_end": last["dt_end"],
                "note": "首尾笔同向且至少三笔，保守确认线段",
            }
        )
        i += min_strokes

    return segments
