"""多策略 profile 离线回测对比。

对 :func:`list_profiles` 列出的每个参数集分别调用回测引擎，汇总绩效统计、
净值曲线、交易记录与异常；结果按 ``stats.total_return`` 降序排列。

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


def run_compare(
    records_by_code: dict[str, list[dict[str, Any]]],
    base_config: dict[str, Any],
    book: Optional[Any] = None,
    analyzer: Optional[Any] = None,
) -> list[dict[str, Any]]:
    """逐 profile 运行离线回测并汇总；按总收益降序返回。"""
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

    def _total_return(item: dict[str, Any]) -> float:
        stats = item.get("stats") or {}
        value = stats.get("total_return")
        if value is None:
            return -math.inf
        try:
            return float(value)
        except (TypeError, ValueError):
            return -math.inf

    results.sort(key=_total_return, reverse=True)
    return results


def compare_table(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """精简对比表：绩效指标取自各结果的 ``stats``；缺失置 ``None``。"""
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
            }
        )
    return table
