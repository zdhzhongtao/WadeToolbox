"""多周期级别联立（大周期定方向、小周期找买卖点）。

仅依赖 Python 标准库。本模块为离线纯分析能力：
- :func:`aggregate_higher` 把日 K 记录聚合为周 / 月大周期 K 线；
- :func:`higher_trend_state` 在大周期 K 线上跑引擎，返回趋势状态；
- :func:`filter_signals_by_trend` 按大周期方向就地过滤小周期信号；
- :func:`make_linked_analyzer` 返回可替换默认引擎 analyzer 的闭包。

所有函数对空数据 / 缺字段 / 异常输入保持健壮，不抛异常出栈。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Optional

# 大周期标识：11 周K，12 月K。
_WEEKLY = "11"
_MONTHLY = "12"

_VALID_HIGHER_PERIODS = (_WEEKLY, _MONTHLY)


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:  # NaN
        return None
    return result


def _record_date(record: dict[str, Any]) -> str:
    value = record.get("date")
    if value is None:
        value = record.get("dt")
    return "" if value is None else str(value)


def _parse_date(record: dict[str, Any]) -> Optional[dt.date]:
    raw = _record_date(record)
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            continue
    return None


def _group_key(record: dict[str, Any], period: str) -> Optional[str]:
    date_obj = _parse_date(record)
    if date_obj is None:
        return None
    if period == _WEEKLY:
        iso_year, iso_week, _ = date_obj.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"
    if period == _MONTHLY:
        return f"{date_obj.year}-{date_obj.month:02d}"
    return None


def aggregate_higher(records: list[dict], period: str = "11") -> list[dict]:
    """把日 K 记录聚合为大周期 K 线。

    :param records: 日 K 记录列表，键同日 K Record（date/dt/open/high/low/close/
        volume/amount/turnover/avg_price 等）。
    :param period: ``"11"`` 周 K（ISO 周键 年-W周）或 ``"12"`` 月 K（年-月）。
    :return: 聚合后的大周期 K 线列表，分组内 open=首条 open、high=max high、
        low=min low、close=末条 close、volume/amount 求和、turnover 取末条非空值、
        avg_price 取末条；date/dt 取该组最后一条交易日。记录不足或 ``period`` 非
        11/12 时返回空列表，不抛异常。
    """
    if period not in _VALID_HIGHER_PERIODS:
        return []
    if not records:
        return []

    ordered = sorted(records, key=_record_date)
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in ordered:
        if not isinstance(record, dict):
            continue
        key = _group_key(record, period)
        if key is None:
            continue
        groups.setdefault(key, []).append(record)

    result: list[dict[str, Any]] = []
    for group in groups.values():
        first = group[0]
        last = group[-1]

        open_ = _to_float(first.get("open"))
        close = _to_float(last.get("close"))
        high_values = [_to_float(r.get("high")) for r in group]
        low_values = [_to_float(r.get("low")) for r in group]
        highs = [v for v in high_values if v is not None]
        lows = [v for v in low_values if v is not None]
        if open_ is None or close is None or not highs or not lows:
            continue

        volume_sum = 0.0
        amount_sum = 0.0
        for r in group:
            volume_sum += _to_float(r.get("volume")) or 0.0
            amount_sum += _to_float(r.get("amount")) or 0.0

        turnover: Any = None
        for r in reversed(group):
            if r.get("turnover") is not None:
                turnover = r.get("turnover")
                break

        aggregated: dict[str, Any] = {
            "date": _record_date(last),
            "dt": last.get("dt", last.get("date")),
            "open": open_,
            "high": max(highs),
            "low": min(lows),
            "close": close,
            "volume": volume_sum,
            "amount": amount_sum,
            "turnover": turnover,
        }
        avg_price = last.get("avg_price")
        if avg_price is not None:
            aggregated["avg_price"] = avg_price
        result.append(aggregated)

    result.sort(key=_record_date)
    return result


def higher_trend_state(
    records: list[dict], params: dict | None, higher_period: str
) -> str:
    """在大周期聚合 K 线上运行引擎，返回趋势状态。

    聚合为空或分析出错时返回 ``"unknown"``。
    """
    try:
        from chanlunascan.chanlun.bars import from_records
        from chanlunascan.chanlun.engine import analyze

        higher_records = aggregate_higher(records, higher_period)
        if not higher_records:
            return "unknown"
        bars = from_records(higher_records)
        if not bars:
            return "unknown"
        result = analyze(bars, params)
        return getattr(result, "trend_state", "unknown") or "unknown"
    except Exception:
        return "unknown"


def filter_signals_by_trend(result: Any, higher_trend: str) -> None:
    """按大周期方向就地过滤 ``result.signals``。

    - ``uptrend``：只保留 ``direction == "buy"``；
    - ``downtrend``：只保留 ``direction == "sell"``；
    - ``consolidation`` / ``unknown``：全部保留。

    被保留信号的 ``related`` 写入 ``{"higher_trend": higher_trend, "linked": True}``；
    不修改 Signal 其他字段。
    """
    signals = getattr(result, "signals", None)
    if not isinstance(signals, list):
        return

    kept: list[Any] = []
    for signal in signals:
        direction = getattr(signal, "direction", None)
        keep = True
        if higher_trend == "uptrend":
            keep = direction == "buy"
        elif higher_trend == "downtrend":
            keep = direction == "sell"
        else:
            keep = True

        if keep:
            related = getattr(signal, "related", None)
            if not isinstance(related, dict):
                related = {}
                signal.related = related
            related["higher_trend"] = higher_trend
            related["linked"] = True
            kept.append(signal)

    result.signals = kept


def _default_base_analyzer(records: list[dict[str, Any]], params: dict[str, Any]) -> Any:
    """缺省 analyzer：延迟导入缠论引擎（与 CLI 默认实现一致）。"""
    from chanlunascan.chanlun.bars import from_records
    from chanlunascan.chanlun.engine import analyze

    bars = from_records(records)
    return analyze(bars, params)


def make_linked_analyzer(
    enabled: bool,
    higher_period: str,
    base_analyzer: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], Any]] = None,
) -> Callable[[list[dict[str, Any]], dict[str, Any]], Any]:
    """返回联立分析闭包 ``(records, params) -> result``。

    - ``enabled=False``：直接委托 base，不做趋势计算；
    - ``enabled=True``：先跑 base 得日 K result；再算大周期趋势，挂到
      ``result.higher_trend``；调 :func:`filter_signals_by_trend` 按趋势过滤信号。
    - 任何一步异常都回退为原样返回 base 结果，不得抛异常出栈。
    """
    base = base_analyzer or _default_base_analyzer

    def _analyze(records: list[dict[str, Any]], params: dict[str, Any]) -> Any:
        result = base(records, params)
        if not enabled:
            return result

        try:
            trend = higher_trend_state(records, params, higher_period)
            try:
                result.higher_trend = trend  # ChanlunResult 非 frozen，可动态挂属性
            except Exception:
                pass
            filter_signals_by_trend(result, trend)
        except Exception:
            return result
        return result

    return _analyze
