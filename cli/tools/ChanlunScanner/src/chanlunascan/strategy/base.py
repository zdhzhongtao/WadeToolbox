"""策略协议：把候选收集与排序封装为可替换对象。

策略只产出技术分析候选（:class:`Candidate`），不生成委托指令，不构成买卖建议。
"""

from __future__ import annotations

from typing import Any, Optional, Protocol, runtime_checkable

from chanlunascan.screening.scoring import Candidate


@runtime_checkable
class Strategy(Protocol):
    """策略接口：``select`` 收集候选，``rank`` 按数量截断主榜单。"""

    name: str

    def select(
        self,
        results: list[Any],
        screening: dict[str, Any],
        news_factors: Optional[dict[str, float]] = None,
        news_weight: float = 0.0,
    ) -> list[Candidate]:
        """从引擎分析结果中收集通过过滤的候选信号。"""
        ...

    def rank(self, candidates: list[Candidate], max_results: int) -> list[Candidate]:
        """按 ``max_results`` 截断主榜单；其余进入观察名单。"""
        ...
