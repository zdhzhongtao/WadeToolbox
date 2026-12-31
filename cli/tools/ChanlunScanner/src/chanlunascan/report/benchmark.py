"""基准指数对照（离线纯函数，仅标准库）。

把策略净值曲线与基准指数收盘归一化净值按日期对齐，并汇总总收益、超额收益与
期末净值。所有函数对空记录 / 缺字段保持健壮，不抛异常出栈。
"""

from __future__ import annotations

from typing import Any, Optional


def _close(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:
        return None
    return result


def _equity_value(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:
        return None
    return result


def benchmark_equity(records: list[dict], initial_cash: float) -> list[dict]:
    """按收盘归一化基准净值曲线。

    首日 close 为基准，``equity = initial_cash * close / close0``；输出
    ``{date, equity}``。空记录或无 close 返回 ``[]``。
    """
    if not records:
        return []

    curve: list[dict[str, Any]] = []
    base_close: Optional[float] = None
    initial = _safe_cash(initial_cash)

    for record in records:
        if not isinstance(record, dict):
            continue
        close = _close(record.get("close"))
        if close is None:
            continue
        date = record.get("date")
        if date is None:
            date = record.get("dt")
        date = "" if date is None else str(date)
        if base_close is None:
            base_close = close
        equity = None
        if base_close:
            equity = initial * close / base_close
        curve.append({"date": date, "equity": equity})

    return curve


def _safe_cash(initial_cash: Any) -> float:
    cash = _equity_value(initial_cash)
    return cash if cash is not None else 0.0


def align_equity(
    strategy_curve: list[dict], benchmark_curve: list[dict]
) -> list[dict]:
    """按 date 内连接两条净值曲线。

    输出 ``{date, strategy, benchmark}``；任一侧缺该日期则跳过。
    """
    bench_by_date: dict[str, Any] = {}
    for record in benchmark_curve or []:
        if not isinstance(record, dict):
            continue
        date = record.get("date")
        if date is None:
            date = record.get("dt")
        date = "" if date is None else str(date)
        if date:
            bench_by_date[date] = record.get("equity")

    aligned: list[dict[str, Any]] = []
    for record in strategy_curve or []:
        if not isinstance(record, dict):
            continue
        date = record.get("date")
        if date is None:
            date = record.get("dt")
        date = "" if date is None else str(date)
        if date not in bench_by_date:
            continue
        aligned.append(
            {
                "date": date,
                "strategy": record.get("equity"),
                "benchmark": bench_by_date[date],
            }
        )
    return aligned


def benchmark_summary(aligned: list[dict], initial_cash: float) -> dict:
    """汇总基准与策略总收益、超额收益及期末净值。

    返回 ``{benchmark_total_return, strategy_total_return, excess_return,
    benchmark_final_equity, strategy_final_equity}``（``benchmark_code`` 由调用方
    另传，本函数不负责）。``aligned`` 为空时各收益字段为 ``None``，不抛异常。
    收益按首尾净值 / 初始现金口径计算。
    """
    summary: dict[str, Any] = {
        "benchmark_total_return": None,
        "strategy_total_return": None,
        "excess_return": None,
        "benchmark_final_equity": None,
        "strategy_final_equity": None,
    }
    if not aligned:
        return summary

    cash = _safe_cash(initial_cash)
    first = aligned[0]
    last = aligned[-1]

    bench_first = _equity_value(first.get("benchmark"))
    bench_last = _equity_value(last.get("benchmark"))
    strat_first = _equity_value(first.get("strategy"))
    strat_last = _equity_value(last.get("strategy"))

    summary["benchmark_final_equity"] = bench_last
    summary["strategy_final_equity"] = strat_last

    bench_return = _return_from_equity(bench_first, bench_last, cash)
    strat_return = _return_from_equity(strat_first, strat_last, cash)
    summary["benchmark_total_return"] = bench_return
    summary["strategy_total_return"] = strat_return
    if bench_return is not None and strat_return is not None:
        summary["excess_return"] = strat_return - bench_return
    else:
        summary["excess_return"] = None
    return summary


def _return_from_equity(first: Optional[float], last: Optional[float], cash: float) -> Optional[float]:
    if first is None or last is None or cash == 0:
        return None
    # 收益口径：(期末净值 - 初始现金) / 初始现金；首尾净值均可复算为相对初始现金。
    return (last - cash) / cash
