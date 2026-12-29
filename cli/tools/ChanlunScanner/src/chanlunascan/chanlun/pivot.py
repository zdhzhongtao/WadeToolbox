"""中枢识别。

连续若干笔（默认三笔）价格区间存在重叠，重叠部分构成中枢：
- 中枢下沿 = 各笔低点的最大值；
- 中枢上沿 = 各笔高点的最小值；
- 有效中枢要求上沿 > 下沿。
"""

from __future__ import annotations


def build_pivots(strokes: list[dict], min_strokes: int = 3) -> list[dict]:
    """从笔序列构建中枢列表。

    参数:
        strokes: 笔列表。
        min_strokes: 构成中枢所需的连续笔数，默认 3。

    中枢字典字段:
        - ``start_stroke`` / ``end_stroke``：覆盖的笔下标；
        - ``lower_edge`` / ``upper_edge``：中枢下沿 / 上沿；
        - ``high`` / ``low``：覆盖区间高低点；
        - ``start_index`` / ``end_index``、``dt_start`` / ``dt_end``。
    """
    pivots: list[dict] = []
    if len(strokes) < min_strokes:
        return pivots

    i = 0
    while i <= len(strokes) - min_strokes:
        window = strokes[i : i + min_strokes]
        lower_edge = max(item["low"] for item in window)
        upper_edge = min(item["high"] for item in window)
        if upper_edge > lower_edge:
            high = max(item["high"] for item in window)
            low = min(item["low"] for item in window)
            pivots.append(
                {
                    "start_stroke": i,
                    "end_stroke": i + min_strokes - 1,
                    "lower_edge": lower_edge,
                    "upper_edge": upper_edge,
                    "high": high,
                    "low": low,
                    "start_index": window[0]["start_index"],
                    "end_index": window[-1]["end_index"],
                    "dt_start": window[0]["dt_start"],
                    "dt_end": window[-1]["dt_end"],
                }
            )
            i += min_strokes
        else:
            i += 1

    return pivots
