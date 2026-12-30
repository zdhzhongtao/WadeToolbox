"""多策略 profile 离线回测对比。

对 :func:`list_profiles` 列出的每个参数集分别调用回测引擎，汇总绩效统计、
净值曲线、交易记录与异常；结果按 :func:`score_strategy` 综合分降序排列（``None`` 排末尾）。

边界：

- 单个 profile 异常只记入该项 ``errors``，不中断其余 profile。
- 回测基于本地缓存行情，不联网；成交为本地模拟记账，不产生真实委托。
"""

from __future__ import annotations

import math
from typing import Any, Optional

from chanlunascan.backtest.engine import run_backtest
from chanlunascan.strategy import get_strategy
from chanlunascan.strategy.profiles import list_profiles, resolve_profile


def _safe_float(value: Any) -> Optional[float]:
    """把指标值安全转为 float；缺失 / 非法返回 ``None``。"""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def score_strategy(stats: dict[str, Any]) -> Optional[float]:
    """风险调整综合分纯函数；指标不足或缺收益返回 ``None``（不参与排名推荐）。

    公式（确定性，便于单测）：

    - 主项：收益回撤比 ``total_return / (1 + max_drawdown)``；
    - 温和加成：胜率 ``win_rate`` 与盈亏因子 ``profit_factor``；
    - 所有缺失指标按中性处理，不抛异常。

    :param stats: 键含 ``trade_count, wins, losses, win_rate, profit_factor,
        max_drawdown, total_return, final_equity``；缺失允许 ``None``。
    :return: 综合分；交易笔数不足（< 3）或无 ``total_return`` 时返回 ``None``。
    """
    if not isinstance(stats, dict):
        return None

    trade_count = _safe_float(stats.get("trade_count"))
    if trade_count is None or trade_count < 3:
        return None

    total_return = _safe_float(stats.get("total_return"))
    if total_return is None:
        return None

    max_drawdown = _safe_float(stats.get("max_drawdown")) or 0.0
    win_rate = _safe_float(stats.get("win_rate"))
    profit_factor = _safe_float(stats.get("profit_factor"))

    # 主项：收益 / (1 + 回撤)，回撤非负；分子可为负（亏损方案得分偏低）。
    main = total_return / (1.0 + max_drawdown)

    # 温和加成：胜率（0~1）乘小系数；盈亏因子超出 1 的部分截断后乘小系数。
    bonus = 0.0
    if win_rate is not None:
        bonus += 0.10 * max(0.0, min(win_rate, 1.0))
    if profit_factor is not None and profit_factor > 0.0:
        bonus += 0.05 * min(profit_factor, 2.0)

    return main + bonus


def _empty_result(profile: dict[str, Any], exc: Exception) -> dict[str, Any]:
    return {
        "profile_id": profile["id"],
        "name": profile["name"],
        "description": profile["description"],
        "builtin": bool(profile.get("builtin", False)),
        "stats": {},
        "equity_curve": [],
        "trades": [],
        "config_summary": {},
        "errors": [{"error": f"{type(exc).__name__}: {exc}"}],
    }


def _annotate_results(results: list[dict[str, Any]]) -> None:
    """为结果列表计算 ``score`` 与 ``recommended``，并按综合分降序（``None`` 排末尾）。"""
    for item in results:
        stats = item.get("stats") or {}
        item["score"] = score_strategy(stats)

    def _sort_key(item: dict[str, Any]) -> tuple[float, float]:
        score = item.get("score")
        if score is None:
            return (1.0, -math.inf)
        return (0.0, score)

    results.sort(key=_sort_key, reverse=True)

    # recommended 仅给 score 非 None 的第一名；其余 False。
    first_recommended = False
    for item in results:
        if item.get("score") is not None and not first_recommended:
            item["recommended"] = True
            first_recommended = True
        else:
            item["recommended"] = False


def run_compare(
    records_by_code: dict[str, list[dict[str, Any]]],
    base_config: dict[str, Any],
    book: Optional[Any] = None,
    analyzer: Optional[Any] = None,
) -> list[dict[str, Any]]:
    """逐 profile 运行离线回测并汇总；按综合分降序返回（``None`` 排末尾）。"""
    strategy_name = (base_config.get("strategy") or {}).get("name", "default")
    strategy = get_strategy(strategy_name)

    results: list[dict[str, Any]] = []
    for profile in list_profiles(base_config):
        resolved = resolve_profile(base_config, profile["id"])
        try:
            result = run_backtest(
                records_by_code,
                strategy,
                resolved["screening"],
                resolved["backtest"],
                book=book,
                engine_params=resolved["engine"],
                analyzer=analyzer,
            )
            results.append(
                {
                    "profile_id": profile["id"],
                    "name": profile["name"],
                    "description": profile["description"],
                    "builtin": bool(profile.get("builtin", False)),
                    "stats": result.stats,
                    "equity_curve": result.equity_curve,
                    "trades": result.trades,
                    "config_summary": result.config_summary,
                    "errors": list(result.errors),
                }
            )
        except Exception as exc:  # 单 profile 失败不中断对比
            results.append(_empty_result(profile, exc))

    _annotate_results(results)
    return results


def compare_table(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """精简对比表：绩效指标取自各结果的 ``stats``；缺失置 ``None``。

    每行额外带 ``score``（float|None）与 ``recommended``（bool），与 results 同序。
    """
    table: list[dict[str, Any]] = []
    for item in results:
        stats = item.get("stats") or {}
        table.append(
            {
                "profile_id": item.get("profile_id"),
                "name": item.get("name"),
                "description": item.get("description"),
                "trade_count": stats.get("trade_count"),
                "wins": stats.get("wins"),
                "losses": stats.get("losses"),
                "win_rate": stats.get("win_rate"),
                "profit_factor": stats.get("profit_factor"),
                "max_drawdown": stats.get("max_drawdown"),
                "total_return": stats.get("total_return"),
                "final_equity": stats.get("final_equity"),
                "score": item.get("score"),
                "recommended": bool(item.get("recommended", False)),
            }
        )
    return table
