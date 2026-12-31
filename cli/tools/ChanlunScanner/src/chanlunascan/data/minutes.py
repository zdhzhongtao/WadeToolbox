"""A 股分钟 K 线会话感知聚合器（仅标准库）。

口径与边界：

- 原始 5 分钟 K 线由 Wind 等数据源落库（``period=3``），时间戳保留数据源原值；
  本模块只做本地聚合，**不发起任何网络请求、不补造缺失 bar**。
- A 股连续竞价时段：上午 ``09:30-11:30``、下午 ``13:00-15:00``。聚合按
  "距所属时段开盘的分钟数" 分桶，午休两端不会被合并到同一根 K 线。
- 聚合规则与日线聚合保持一致：``open=组内首根 open``、``high=max``、
  ``low=min``、``close=末根 close``、``volume/amount 求和``、
  ``turnover/avg_price 取末根非空值``。
- 输出记录同时保留 ``date``（YYYY-MM-DD）、``dt``（末根原始时间字符串，
  兼容引擎 ``from_records``）与 ``ts``（规范化 ISO 时间，供分钟级台账/报表）。
- 时间戳无法解析、OHLC 缺失或 high<low 的脏行在聚合前剔除并计入
  ``skipped_rows``，不抛异常出栈。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

#: 支持的分钟级别：5 分钟原始周期与向上聚合目标。
FREQ_5M = "5m"
FREQ_15M = "15m"
FREQ_30M = "30m"
FREQ_60M = "60m"

TARGET_FREQS: dict[str, int] = {
    FREQ_15M: 15,
    FREQ_30M: 30,
    FREQ_60M: 60,
}

#: 每个交易时段的开盘时刻（本地时区，naive 比较即可）。
MORNING_OPEN = dt.time(9, 30)
AFTERNOON_OPEN = dt.time(13, 0)
MORNING_CLOSE = dt.time(11, 30)
AFTERNOON_CLOSE = dt.time(15, 0)
#: 一个完整交易日 5m bar 数（24 + 24）。半日市等特殊日期由质量模块按实际判定。
EXPECTED_5M_SLOTS = 48


def parse_ts(value: Any) -> Optional[dt.datetime]:
    """把 ``YYYY-MM-DD HH:MM:SS`` / ISO 带时区字符串解析为 datetime。

    带时区的时间统一转换为 naive 本地墙钟时间（A 股时间本身就是北京时间）；
    解析失败返回 ``None``。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y%m%d%H%M%S"):
            try:
                parsed = dt.datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _session_and_elapsed(ts: dt.datetime) -> Optional[tuple[str, int]]:
    """返回 ``("am"|"pm", 距时段开盘分钟数)``；非连续竞价时段返回 None。

    边界采用左闭右开：``09:30`` 属于上午第 0 分钟；``11:30`` 整点视为上午
    收盘（不在连续竞价内），``13:00`` 属于下午第 0 分钟。
    """
    clock = ts.time()
    if dt.time(9, 30) <= clock < dt.time(11, 30):
        open_dt = ts.replace(hour=9, minute=30, second=0, microsecond=0)
        return "am", int((ts - open_dt).total_seconds() // 60)
    if dt.time(13, 0) <= clock < dt.time(15, 0):
        open_dt = ts.replace(hour=13, minute=0, second=0, microsecond=0)
        return "pm", int((ts - open_dt).total_seconds() // 60)
    return None


def bucket_key(ts: dt.datetime, target_minutes: int) -> Optional[tuple[str, str, int]]:
    """计算某根 bar 所属聚合桶：``(日期, 时段, 桶序号)``。

    桶序号在每个时段内从 0 开始，因此午休不会跨桶；目标周期必须整除 120
    （15/30/60 均满足），否则最后一个不完整桶仍按 floor 归组（数据本身
    缺失时不补 bar）。
    """
    session = _session_and_elapsed(ts)
    if session is None:
        return None
    name, elapsed = session
    return ts.date().isoformat(), name, elapsed // target_minutes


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


def _bar_ts(record: dict[str, Any]) -> Optional[dt.datetime]:
    for key in ("ts", "dt", "date", "TIME", "time"):
        parsed = parse_ts(record.get(key))
        if parsed is not None:
            return parsed
    return None


def aggregate_minutes(
    records: list[dict[str, Any]],
    target_freq: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """把 5m（或任意更细粒度）分钟 bar 聚合为目标级别。

    :param records: 原始 bar 字典列表，需含可解析时间（``ts``/``dt``/``date``）
        与 OHLC；成交量/成交额/换手率/均价可选。
    :param target_freq: ``"15m"`` / ``"30m"`` / ``"60m"``。
    :return: ``(聚合后的 bar 列表（按时间升序）, 统计信息)``。统计包含
        ``input_rows``、``skipped_rows``、``output_bars``、``missing_sessions``
        （被剔除的非交易时段/坏行计数）。
    """
    if target_freq not in TARGET_FREQS:
        raise ValueError(f"不支持的分钟聚合目标: {target_freq}（支持 {list(TARGET_FREQS)}）")
    target_minutes = TARGET_FREQS[target_freq]

    stats = {"input_rows": len(records or []), "skipped_rows": 0, "output_bars": 0,
             "out_of_session": 0}

    groups: dict[tuple, list[tuple[dt.datetime, dict[str, Any]]]] = {}
    for record in records or []:
        if not isinstance(record, dict):
            stats["skipped_rows"] += 1
            continue
        ts = _bar_ts(record)
        open_ = _to_float(record.get("open"))
        high = _to_float(record.get("high"))
        low = _to_float(record.get("low"))
        close = _to_float(record.get("close"))
        if ts is None or open_ is None or high is None or low is None or close is None:
            stats["skipped_rows"] += 1
            continue
        if high < low:
            stats["skipped_rows"] += 1
            continue
        key = bucket_key(ts, target_minutes)
        if key is None:
            stats["out_of_session"] += 1
            continue
        groups.setdefault(key, []).append((ts, record))

    output: list[dict[str, Any]] = []
    for key, items in groups.items():
        items.sort(key=lambda pair: pair[0])
        first_ts, first = items[0]
        last_ts, last = items[-1]

        highs = [v for v in (_to_float(r.get("high")) for _, r in items) if v is not None]
        lows = [v for v in (_to_float(r.get("low")) for _, r in items) if v is not None]
        if not highs or not lows:
            continue

        first_open = _to_float(first.get("open"))
        last_close = _to_float(last.get("close"))
        if first_open is None or last_close is None:
            continue

        volume_sum = 0.0
        amount_sum = 0.0
        for _, r in items:
            volume_sum += _to_float(r.get("volume")) or 0.0
            amount_sum += _to_float(r.get("amount")) or 0.0

        turnover: Any = None
        for _, r in reversed(items):
            if r.get("turnover") is not None:
                turnover = r.get("turnover")
                break
        avg_price: Any = None
        for _, r in reversed(items):
            if r.get("avg_price") is not None:
                avg_price = r.get("avg_price")
                break

        output.append({
            "date": last_ts.date().isoformat(),
            "dt": str(last.get("dt") or last.get("date") or last_ts.isoformat()),
            "ts": last_ts.isoformat(timespec="seconds"),
            "bucket_start": _bucket_start_iso(key, target_minutes),
            "open": first_open,
            "high": max(highs),
            "low": min(lows),
            "close": last_close,
            "volume": volume_sum,
            "amount": amount_sum,
            "turnover": turnover,
            "avg_price": avg_price,
            "bar_count": len(items),
            "freq": target_freq,
        })

    output.sort(key=lambda r: r.get("ts") or r.get("dt") or "")
    stats["output_bars"] = len(output)
    return output, stats


def _bucket_start_iso(key: tuple[str, str, int], target_minutes: int) -> str:
    """由聚合桶键反推桶开始时刻（仅用于报表/校验）。"""
    date_str, session, index = key
    base = dt.datetime.fromisoformat(date_str)
    if session == "am":
        base = base.replace(hour=9, minute=30)
    else:
        base = base.replace(hour=13, minute=0)
    return (base + dt.timedelta(minutes=index * target_minutes)).isoformat(timespec="minutes")


def expected_5m_slots(date_str: str) -> int:
    """给定日期的标准 5m 槽位数（48）。半日市等特殊安排由调用方按实际日历修正。"""
    return EXPECTED_5M_SLOTS
