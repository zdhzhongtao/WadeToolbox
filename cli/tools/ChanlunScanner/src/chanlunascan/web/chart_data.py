"""缠论结构图表数据导出层。

把引擎结果 :class:`chanlunascan.chanlun.engine_types.ChanlunResult` 转换为网页
K 线图可直接消费的纯 dict 结构。模块为纯函数实现：无网络访问、无文件 I/O、
仅依赖 Python 标准库。

导出规则要点：

- K 线取自 ``result.bars``（原始 K 线，而非合并后的 ``merged_bars``）；
- 结构对象（信号 / 中枢 / 笔 / 分型）只暴露日期与价格字段，**不导出任何数组
  下标**（``bar_index`` / ``start_index`` / ``end_index`` 等），前端按日期定位，
  避免原始 K 线与合并 K 线下标错位；
- 价格与量能字段使用安全浮点转换：``None`` 或非法值兜底为 ``0.0``，不抛异常；
  ``turnover`` 字段保留 ``None`` 语义。

输出内容为技术分析候选结构，不构成投资建议。
"""

from __future__ import annotations

from typing import Any

from ..chanlun.divergence import compute_macd
from ..chanlun.engine_types import Bar, ChanlunResult, Signal

__all__ = ["build_chart_payload"]


def _safe_float(value: Any) -> float:
    """把任意值安全转换为 float；空值 / 非法值 / NaN 兜底为 ``0.0``。"""
    if value is None:
        return 0.0
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    if result != result:  # NaN 检查
        return 0.0
    return result


def _safe_optional_float(value: Any) -> float | None:
    """换手率字段：``None`` 原样保留，其余按安全浮点转换。"""
    if value is None:
        return None
    return _safe_float(value)


def _candle(bar: Bar) -> dict:
    """单根原始 K 线导出结构。"""
    return {
        "date": bar.dt,
        "open": _safe_float(bar.open),
        "high": _safe_float(bar.high),
        "low": _safe_float(bar.low),
        "close": _safe_float(bar.close),
        "volume": _safe_float(bar.volume),
        "amount": _safe_float(bar.amount),
        "turnover": _safe_optional_float(bar.turnover),
    }


def _signal(signal: Signal) -> dict:
    """候选信号导出结构（不含 ``bar_index`` 下标）。"""
    related = signal.related if isinstance(signal.related, dict) else {}
    return {
        "kind": signal.kind,
        "direction": signal.direction,
        "date": signal.dt,
        "price": _safe_float(signal.price),
        "strength": _safe_float(signal.strength),
        "note": signal.note,
        "related": dict(related),
    }


def _pivot(pivot: dict) -> dict:
    """中枢导出结构（不含 ``start_index`` / ``end_index`` 下标）。"""
    return {
        "date_start": pivot.get("dt_start"),
        "date_end": pivot.get("dt_end"),
        "upper_edge": _safe_float(pivot.get("upper_edge")),
        "lower_edge": _safe_float(pivot.get("lower_edge")),
        "high": _safe_float(pivot.get("high")),
        "low": _safe_float(pivot.get("low")),
    }


def _stroke(stroke: dict) -> dict:
    """笔导出结构（不含 ``start_index`` / ``end_index`` / 分型下标）。"""
    return {
        "direction": stroke.get("direction"),
        "date_start": stroke.get("dt_start"),
        "date_end": stroke.get("dt_end"),
        "start_price": _safe_float(stroke.get("start_price")),
        "end_price": _safe_float(stroke.get("end_price")),
        "high": _safe_float(stroke.get("high")),
        "low": _safe_float(stroke.get("low")),
    }


def _fractal(fractal: dict) -> dict:
    """分型导出结构（不含 ``index`` 下标）。"""
    return {
        "date": fractal.get("dt"),
        "direction": fractal.get("direction"),
        "price": _safe_float(fractal.get("price")),
        "high": _safe_float(fractal.get("high")),
        "low": _safe_float(fractal.get("low")),
    }


def build_chart_payload(result: ChanlunResult, period: str | None = None) -> dict:
    """把 :class:`ChanlunResult` 打包为前端 K 线图消费的 dict。

    参数:
        result: 引擎分析结果。
        period: 周期标识；缺省取 ``result.period``，传入时覆盖。

    返回:
        结构见模块契约 ``candles`` / ``signals`` / ``pivots`` / ``strokes`` /
        ``fractals`` / ``divergence_notes`` 等键。空输入对应列表为空，函数不抛异常。
    """
    candles = [_candle(bar) for bar in (result.bars or [])]
    signals = [_signal(signal) for signal in (result.signals or [])]
    pivots = [_pivot(pivot) for pivot in (result.pivots or [])]
    strokes = [_stroke(stroke) for stroke in (result.strokes or [])]
    fractals = [_fractal(fractal) for fractal in (result.fractals or [])]
    dif, dea, hist = compute_macd([c["close"] for c in candles])
    macd = [
        {
            "date": candle["date"],
            "dif": _safe_float(dif_value),
            "dea": _safe_float(dea_value),
            "hist": _safe_float(hist_value),
        }
        for candle, dif_value, dea_value, hist_value in zip(
            candles, dif, dea, hist
        )
    ]

    return {
        "code": result.code,
        "period": period if period is not None else result.period,
        "trend_state": result.trend_state,
        "error": result.error,
        "candles": candles,
        "signals": signals,
        "pivots": pivots,
        "strokes": strokes,
        "fractals": fractals,
        "macd": macd,
        "divergence_notes": list(result.divergence_notes or []),
    }
