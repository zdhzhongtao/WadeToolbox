"""行情数据质量校验（纯函数，不抛异常）。

质量结果只做记录与告警，不修改原始数据、不补造缺失 bar；
调用方决定是否把标的排除出扫描或在日报中标注"数据不完整"。
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict
from typing import Any, Optional

from .minutes import EXPECTED_5M_SLOTS, parse_ts


def check_minute_bars(bars: list[dict[str, Any]], freq: str = "5m") -> dict[str, Any]:
    """校验分钟 bar 序列的完整性与合理性。

    返回字段：
    - ``total`` / ``valid`` / ``invalid_ohlc`` / ``duplicate_ts`` / ``out_of_session``
    - ``dates``：覆盖的交易日列表
    - ``missing_slots``：{日期: 缺失槽位数}（仅 5m 有标准 48 槽口径）
    - ``first_ts`` / ``last_ts``：首末时间
    - ``issues``：人类可读问题列表（最多保留 20 条）
    """
    result: dict[str, Any] = {
        "freq": freq,
        "total": len(bars or []),
        "valid": 0,
        "invalid_ohlc": 0,
        "duplicate_ts": 0,
        "out_of_session": 0,
        "dates": [],
        "missing_slots": {},
        "first_ts": None,
        "last_ts": None,
        "issues": [],
    }
    if not bars:
        result["issues"].append("无分钟 bar")
        return result

    seen: set[str] = set()
    date_set: set[str] = set()
    per_date: Counter[str] = Counter()
    first_ts: Optional[str] = None
    last_ts: Optional[str] = None
    issues: list[str] = []

    for bar in bars:
        if not isinstance(bar, dict):
            result["invalid_ohlc"] += 1
            continue
        ts = parse_ts(bar.get("ts") or bar.get("dt") or bar.get("date"))
        ohlc_ok = all(
            _is_number(bar.get(k)) for k in ("open", "high", "low", "close")
        ) and float(bar["high"]) >= float(bar["low"])
        if ts is None or not ohlc_ok:
            result["invalid_ohlc"] += 1
            if len(issues) < 20:
                issues.append(f"脏数据行已跳过: {bar.get('ts') or bar.get('date')}")
            continue
        key = ts.isoformat(timespec="seconds")
        if key in seen:
            result["duplicate_ts"] += 1
            continue
        seen.add(key)
        result["valid"] += 1
        day = ts.date().isoformat()
        date_set.add(day)
        per_date[day] += 1
        if first_ts is None or key < first_ts:
            first_ts = key
        if last_ts is None or key > last_ts:
            last_ts = key

    result["dates"] = sorted(date_set)
    result["first_ts"] = first_ts
    result["last_ts"] = last_ts

    if freq == "5m":
        missing: dict[str, int] = {}
        for day, count in per_date.items():
            # 半日市等特殊安排无法从静态日历识别；仅在明显少于标准槽位时告警，
            # 且不把"当日尚未收盘"误报为缺失（由调用方结合最新日期判断）。
            if count < EXPECTED_5M_SLOTS:
                missing[day] = EXPECTED_5M_SLOTS - count
        result["missing_slots"] = missing
        if missing:
            worst = max(missing.items(), key=lambda kv: kv[1])
            if len(issues) < 20:
                issues.append(
                    f"{worst[0]} 仅 {EXPECTED_5M_SLOTS - worst[1]}/"
                    f"{EXPECTED_5M_SLOTS} 个 5m 槽位"
                )

    result["issues"] = issues
    return result


def freshness_status(
    latest_date: Optional[str],
    today: Optional[str] = None,
    holidays: Optional[set[str]] = None,
    weekend_off: bool = True,
) -> dict[str, Any]:
    """根据最新数据日期判断数据新鲜度。

    返回 ``latest_date``、``age_calendar_days``、``is_stale`` 与说明。
    节假日集合为空时，周末缺口属于正常现象，不判 stale；只有工作日缺口
    （且没有节假日证据）才提示可能停更。
    """
    today_d = dt.date.fromisoformat(today) if today else dt.date.today()
    if not latest_date:
        return {
            "latest_date": None,
            "age_calendar_days": None,
            "is_stale": True,
            "note": "本地无行情数据日期，数据更新步骤未产出可用数据",
        }
    latest_d = dt.date.fromisoformat(str(latest_date)[:10])
    age = (today_d - latest_d).days
    holiday_set = {str(h)[:10] for h in (holidays or set())}

    is_stale = False
    note = "数据日期为最新"
    if age > 0:
        # 检查 (latest_d, today] 区间内的日期：含今天，不含最新数据日本身。
        gap_days = [
            latest_d + dt.timedelta(days=i)
            for i in range(1, age + 1)
        ]
        non_trading = True
        for d in gap_days:
            if d.isoformat() in holiday_set:
                continue
            if weekend_off and d.weekday() >= 5:
                continue
            non_trading = False
            break
        if non_trading:
            note = f"最新数据 {latest_d.isoformat()}，中间为周末/节假日，属正常"
        else:
            is_stale = True
            note = (
                f"最新数据 {latest_d.isoformat()} 距今 {age} 个自然日，"
                "存在工作日缺口；可能是数据源未更新、配额不足或标的停牌"
            )
    return {
        "latest_date": latest_d.isoformat(),
        "age_calendar_days": age,
        "is_stale": is_stale,
        "note": note,
    }


def _is_number(value: Any) -> bool:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return False
    return f == f  # NaN 检查
