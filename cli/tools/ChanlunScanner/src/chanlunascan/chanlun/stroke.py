"""笔的构建。

相邻顶底分型交替构成一笔；同方向分型保留更极端者；
两端分型之间必须满足最少合并 K 线间隔。
"""

from __future__ import annotations


def build_strokes(fractals: list[dict], min_gap: int) -> list[dict]:
    """把分型列表转换为笔列表。

    参数:
        fractals: :mod:`fractal` 输出的分型列表。
        min_gap: 两端分型之间至少间隔的合并 K 线数（含端点距离要求）。

    笔字典字段:
        - ``start_index`` / ``end_index``：合并 K 线下标；
        - ``direction``：``up``（底到顶）或 ``down``（顶到底）；
        - ``start_price`` / ``end_price``：起止分型价格；
        - ``high`` / ``low``：整笔高低点；
        - ``start_fractal`` / ``end_fractal``：起止分型下标；
        - ``dt_start`` / ``dt_end``：起止日期。
    """
    if not fractals:
        return []

    accepted: list[dict] = [fractals[0]]
    for fractal in fractals[1:]:
        last = accepted[-1]
        if fractal["direction"] == last["direction"]:
            # 同方向：保留更极端的分型
            if fractal["direction"] == "top" and fractal["price"] > last["price"]:
                accepted[-1] = fractal
            elif fractal["direction"] == "bottom" and fractal["price"] < last["price"]:
                accepted[-1] = fractal
            continue
        # 反方向：间隔不足则放弃该分型
        if abs(fractal["index"] - last["index"]) < min_gap:
            continue
        accepted.append(fractal)

    strokes: list[dict] = []
    for prior, current in zip(accepted, accepted[1:]):
        up = prior["direction"] == "bottom" and current["direction"] == "top"
        down = prior["direction"] == "top" and current["direction"] == "bottom"
        if not (up or down):
            continue
        strokes.append(
            {
                "start_index": prior["index"],
                "end_index": current["index"],
                "direction": "up" if up else "down",
                "start_price": prior["price"],
                "end_price": current["price"],
                "high": max(prior["high"], current["high"]),
                "low": min(prior["low"], current["low"]),
                "start_fractal": prior["index"],
                "end_fractal": current["index"],
                "dt_start": prior["dt"],
                "dt_end": current["dt"],
            }
        )
    return strokes
