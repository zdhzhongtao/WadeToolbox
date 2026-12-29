"""K 线数据装载与标准化。

仅依赖 Python 标准库。记录字典键：
- 必需：``open`` / ``high`` / ``low`` / ``close``
- 日期：``date`` 或 ``dt``
- 可选：``volume`` / ``amount`` / ``turnover``
"""

from __future__ import annotations

from typing import Any

from .engine_types import Bar


def _to_float(value: Any) -> float | None:
    """安全转换为 float，失败或空值返回 None。"""
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:  # NaN 检查
        return None
    return result


def from_records(records: list[dict]) -> list[Bar]:
    """把原始记录字典列表转换为 :class:`Bar` 列表。

    - 缺少 OHLC 任一数值的行会被剔除；
    - 按日期（``date`` / ``dt``）升序排序；
    - 日期缺失或无法比较时保持原相对顺序，排在可解析日期之后。
    """
    bars: list[Bar] = []
    raw: list[tuple[str, Bar]] = []

    for record in records or []:
        if not isinstance(record, dict):
            continue
        open_ = _to_float(record.get("open"))
        high = _to_float(record.get("high"))
        low = _to_float(record.get("low"))
        close = _to_float(record.get("close"))
        if open_ is None or high is None or low is None or close is None:
            continue
        if high < low:
            # 高低点倒置视为脏数据，剔除
            continue

        dt = record.get("date")
        if dt is None:
            dt = record.get("dt")
        dt = "" if dt is None else str(dt)

        volume = _to_float(record.get("volume"))
        amount = _to_float(record.get("amount"))
        turnover_raw = record.get("turnover")
        turnover: float | None = None
        if turnover_raw is not None:
            turnover = _to_float(turnover_raw)

        bar = Bar(
            dt=dt,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=volume if volume is not None else 0.0,
            amount=amount if amount is not None else 0.0,
            turnover=turnover,
        )
        raw.append((dt, bar))

    # 日期升序；无法解析的空日期排在最后，保持稳定排序。
    raw.sort(key=lambda item: item[0])
    bars = [bar for _, bar in raw]
    return bars
