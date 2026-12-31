"""多级别联立扫描：大周期定方向、小周期找触发，输出统一信号信封。

级别优先级（高 -> 低）：

``10`` 日K > ``60m`` > ``30m`` > ``15m`` > ``5m``。

冲突处理（确定性规则，不做收益承诺）：

- 高一级别趋势为 ``uptrend`` 时，低级别 ``sell`` 信号标记为 ``filtered``
  （逆大周期方向），保留在完整输出中但不进入活跃候选；
- 高一级别趋势为 ``downtrend`` 时，低级别 ``buy`` 同理过滤；
- ``consolidation`` / ``unknown`` 不过滤。
- 同一代码、同一信号类别（buy1/buy2/sell1/sell2）跨级别出现时，以最高
  优先级的活跃级别为主信号，其余级别写入 ``confirmed_levels``。
- 信号失效条件：以信号对应 K 线的极值为参考（买点看最低价、卖点看最高价），
  若最新收盘价已越过该极值，标记 ``invalidated``。

所有函数对缺字段、空数据、引擎异常保持健壮：单级别失败不影响其他级别，
错误写入 ``level_errors``。
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from typing import Any, Callable, Optional

from ..chanlun.engine import analyze
from ..chanlun.bars import from_records

#: 高 -> 低优先级。日 K 沿用既有 period 标识。
LEVEL_PRIORITY: tuple[str, ...] = ("10", "60m", "30m", "15m", "5m")
MINUTE_LEVELS = ("60m", "30m", "15m", "5m")

TREND_UP = "uptrend"
TREND_DOWN = "downtrend"


def default_analyzer(records: list[dict[str, Any]], params: dict[str, Any]) -> Any:
    """与 CLI 默认一致的缠论引擎入口。"""
    bars = from_records(records)
    return analyze(bars, params)


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
        if result != result:
            return None
        return result
    except (TypeError, ValueError):
        return None


def _level_trend(result: Any) -> str:
    trend = str(getattr(result, "trend_state", "") or "unknown").lower()
    if trend in ("uptrend", "up", "bull", "rising"):
        return TREND_UP
    if trend in ("downtrend", "down", "bear", "falling"):
        return TREND_DOWN
    return "unknown"


def _invalidation(signal: Any, result: Any) -> dict[str, Any]:
    """计算信号失效参考位与当前是否已失效。"""
    bars = getattr(result, "bars", []) or []
    idx_raw = getattr(signal, "bar_index", None)
    try:
        idx = int(idx_raw) if idx_raw is not None else -1
    except (TypeError, ValueError):
        idx = -1
    extreme: Optional[float] = None
    if 0 <= idx < len(bars):
        bar = bars[idx]
        if signal.direction == "buy":
            extreme = _to_float(getattr(bar, "low", None))
        else:
            extreme = _to_float(getattr(bar, "high", None))
    if extreme is None:
        return {"rule": "signal_bar_extreme", "price": None,
                "status": "unknown", "detail": "无法定位信号 K 线极值"}

    last_close = _to_float(getattr(bars[-1], "close", None)) if bars else None
    invalidated = False
    if last_close is not None:
        if signal.direction == "buy" and last_close < extreme:
            invalidated = True
        elif signal.direction == "sell" and last_close > extreme:
            invalidated = True
    return {
        "rule": "close_break_signal_bar_extreme",
        "price": round(extreme, 4),
        "status": "invalidated" if invalidated else "active",
        "detail": (
            "收盘价跌破信号K线最低价" if signal.direction == "buy"
            else "收盘价涨破信号K线最高价"
        ),
        "last_close": last_close,
    }


def analyze_level(
    code: str,
    level: str,
    records: list[dict[str, Any]],
    params: dict[str, Any],
    analyzer: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """分析单个级别，返回 ``{"level", "trend", "signals", "error"}``。"""
    analyzer = analyzer or default_analyzer
    if not records:
        return {"level": level, "trend": "unknown", "signals": [],
                "error": "no_bars"}
    # 分钟级记录的 date 只有日期部分；引擎按 date 排序/取信号时间，
    # 这里把完整时间戳提升到 date，保证触发时间可追溯（日K口径不变）。
    normalized: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        bar = dict(record)
        full_ts = bar.get("ts") or bar.get("dt")
        if full_ts and len(str(full_ts)) > 10:
            bar["date"] = str(full_ts)
        normalized.append(bar)
    try:
        result = analyzer(normalized, params)
    except Exception as exc:  # 单级别失败隔离
        return {"level": level, "trend": "unknown", "signals": [],
                "error": f"{type(exc).__name__}: {exc}"}

    trend = _level_trend(result)
    envelopes: list[dict[str, Any]] = []
    for signal in getattr(result, "signals", []) or []:
        inv = _invalidation(signal, result)
        envelopes.append({
            "code": code,
            "level": level,
            "period": level,
            "kind": getattr(signal, "kind", ""),
            "direction": getattr(signal, "direction", ""),
            "signal_dt": str(getattr(signal, "dt", "") or ""),
            "signal_price": _to_float(getattr(signal, "price", 0.0)) or 0.0,
            "strength": round(float(getattr(signal, "strength", 0.0) or 0.0), 4),
            "note": getattr(signal, "note", "") or "",
            "trend_state": trend,
            "status": "active" if inv.get("status") != "invalidated" else "invalidated",
            "invalidation": inv,
            "confirmed_levels": [],
            "conflict_with": [],
        })
    return {"level": level, "trend": trend, "signals": envelopes, "error": None}


def resolve_conflicts(
    level_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按级别优先级做趋势冲突过滤与跨级别聚类。

    输入为 :func:`analyze_level` 的结果列表（顺序任意），输出全部信号信封，
    其中：

    - ``status`` 被更新为 ``filtered`` / ``invalidated`` / ``active``；
    - 同代码同类别跨级别聚类后，主信号 ``confirmed_levels`` 记录其余级别；
    - 被高周期趋势反向过滤的信号写入 ``conflict_with``。
    """
    by_level = {item["level"]: item for item in level_results if item.get("level")}
    ordered_levels = [lv for lv in LEVEL_PRIORITY if lv in by_level]

    all_signals: list[dict[str, Any]] = []
    for level in ordered_levels:
        item = by_level[level]
        higher_level, higher_trend = _higher_trend(level, ordered_levels, by_level)
        for env in item.get("signals", []):
            env["trend_state"] = item.get("trend", "unknown")
            if env["status"] == "invalidated":
                pass
            elif higher_trend == TREND_UP and env["direction"] == "sell":
                env["status"] = "filtered"
                env["conflict_with"].append(
                    {"level": higher_level, "trend": TREND_UP,
                     "reason": "高一级别上行趋势中过滤反向卖点"}
                )
            elif higher_trend == TREND_DOWN and env["direction"] == "buy":
                env["status"] = "filtered"
                env["conflict_with"].append(
                    {"level": higher_level, "trend": TREND_DOWN,
                     "reason": "高一级别下行趋势中过滤反向买点"}
                )
            all_signals.append(env)

    # 跨级别同类别聚类：最高优先级的 active 信号为主，其余写入确认级别。
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for env in all_signals:
        key = (env["code"], env["kind"])
        groups.setdefault(key, []).append(env)

    for envs in groups.values():
        envs.sort(key=lambda e: _priority_index(e["level"]))
        primary = next((e for e in envs if e["status"] == "active"), envs[0])
        confirmed = [
            {"level": e["level"], "signal_dt": e["signal_dt"],
             "status": e["status"], "signal_price": e["signal_price"]}
            for e in envs if e is not primary
        ]
        primary["confirmed_levels"] = confirmed
        # 同组内被过滤/失效的级别仍保留在各自记录上，不删除。

    return all_signals


def _higher_trend(
    level: str,
    ordered_levels: list[str],
    by_level: dict[str, dict[str, Any]],
) -> tuple[Optional[str], str]:
    """返回最近的、趋势明确的更高级别 ``(级别, 趋势)``；没有则 ``(None, "unknown")``。"""
    idx = _priority_index(level)
    for higher in ordered_levels:
        if _priority_index(higher) >= idx:
            continue
        trend = by_level[higher].get("trend", "unknown")
        if trend in (TREND_UP, TREND_DOWN):
            return higher, trend
    return None, "unknown"


def _priority_index(level: str) -> int:
    try:
        return LEVEL_PRIORITY.index(level)
    except ValueError:
        return len(LEVEL_PRIORITY)


def analyze_multi_level(
    code: str,
    records_by_level: dict[str, list[dict[str, Any]]],
    params: dict[str, Any],
    analyzer: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """便捷入口：``records_by_level`` 为 {级别: bars}，返回汇总结构。"""
    results = []
    level_errors: dict[str, str] = {}
    for level, records in records_by_level.items():
        item = analyze_level(code, level, records or [], params, analyzer)
        results.append(item)
        if item.get("error"):
            level_errors[level] = item["error"]
    signals = resolve_conflicts(results)
    active = [s for s in signals if s["status"] == "active"]
    return {
        "code": code,
        "signals": signals,
        "active_signals": active,
        "level_trends": {item["level"]: item.get("trend", "unknown") for item in results},
        "level_errors": level_errors,
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def envelope_to_candidate(env: dict[str, Any]) -> SimpleNamespace:
    """把信号信封转成台账/评分流水线兼容的 Candidate 形状。"""
    return SimpleNamespace(
        code=env.get("code", ""),
        name=env.get("code", ""),
        signal_kind=env.get("kind", ""),
        direction=env.get("direction", ""),
        strength=env.get("strength", 0.0),
        score=env.get("score", env.get("strength", 0.0)),
        summary=env.get("note", ""),
        result=None,
        signal_dt=env.get("signal_dt", ""),
        signal_price=env.get("signal_price", 0.0),
        level=env.get("level", ""),
        status=env.get("status", "active"),
        invalidation=env.get("invalidation", {}),
        confirmed_levels=env.get("confirmed_levels", []),
        conflict_with=env.get("conflict_with", []),
    )
