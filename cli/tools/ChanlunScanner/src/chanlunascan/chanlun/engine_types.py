"""引擎核心数据结构定义（内部类型模块）。

把数据结构单独抽出，避免 ``engine`` 与 ``bars`` 等模块之间循环引用。
对外仍可通过 ``chanlun.engine`` 直接访问 :class:`Bar` / :class:`Signal` /
:class:`ChanlunResult`（在 ``engine.py`` 中再导出）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Bar:
    """单根 K 线。"""

    dt: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    amount: float = 0.0
    turnover: float | None = None


@dataclass
class Signal:
    """技术分析候选信号（非投资建议）。

    kind: ``buy1`` / ``buy2`` / ``sell1`` / ``sell2``
    direction: ``buy`` / ``sell``
    strength: 内部保守评分 0.0..1.0，不代表胜率。
    """

    kind: str
    bar_index: int
    price: float
    dt: str
    direction: str
    strength: float
    note: str
    related: dict = field(default_factory=dict)


@dataclass
class ChanlunResult:
    """一次缠论分析的完整结果。"""

    code: str
    period: str
    bars: list[Bar]
    merged_bars: list[Bar]
    fractals: list[dict]
    strokes: list[dict]
    pivots: list[dict]
    signals: list[Signal]
    divergence_notes: list[str]
    trend_state: str
    error: str | None = None
