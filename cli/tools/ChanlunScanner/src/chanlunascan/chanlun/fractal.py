"""分型识别。

顶分型：中间合并 K 线高点最高、且低点最高；
底分型：中间合并 K 线低点最低、且高点最低。
"""

from __future__ import annotations

from .engine_types import Bar


def detect_fractals(merged_bars: list[Bar]) -> list[dict]:
    """在合并后的 K 线序列上识别顶 / 底分型。

    返回列表元素为字典：
    - ``index``：在合并 K 线序列中的下标；
    - ``direction``：``top``（顶）或 ``bottom``（底）；
    - ``price``：顶取高点，底取低点；
    - ``high`` / ``low`` / ``dt``：对应 K 线信息。
    """
    fractals: list[dict] = []
    n = len(merged_bars)
    if n < 3:
        return fractals

    for i in range(1, n - 1):
        prev = merged_bars[i - 1]
        mid = merged_bars[i]
        nxt = merged_bars[i + 1]

        is_top = (
            mid.high > prev.high
            and mid.high > nxt.high
            and mid.low > prev.low
            and mid.low > nxt.low
        )
        is_bottom = (
            mid.low < prev.low
            and mid.low < nxt.low
            and mid.high < prev.high
            and mid.high < nxt.high
        )

        if is_top:
            fractals.append(
                {
                    "index": i,
                    "direction": "top",
                    "price": mid.high,
                    "high": mid.high,
                    "low": mid.low,
                    "dt": mid.dt,
                }
            )
        elif is_bottom:
            fractals.append(
                {
                    "index": i,
                    "direction": "bottom",
                    "price": mid.low,
                    "high": mid.high,
                    "low": mid.low,
                    "dt": mid.dt,
                }
            )

    return fractals
