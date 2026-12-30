"""默认策略：包装现有 ``screening.scoring`` 的收集与排序口径。

后续新增策略时在 :data:`REGISTRY` 注册即可；配置 ``strategy.name`` 选择。
未知名策略回退 ``default`` 并记录说明，不抛出致命错误。
"""

from __future__ import annotations

from typing import Any, Optional

from chanlunascan.screening.scoring import Candidate, collect_candidates, rank_candidates


class DefaultStrategy:
    """与历史评分口径一致的默认策略。"""

    name = "default"

    def select(
        self,
        results: list[Any],
        screening: dict[str, Any],
        news_factors: Optional[dict[str, float]] = None,
        news_weight: float = 0.0,
    ) -> list[Candidate]:
        return collect_candidates(results, screening, news_factors, news_weight)

    def rank(self, candidates: list[Candidate], max_results: int) -> list[Candidate]:
        return rank_candidates(candidates, max_results)


#: 策略注册表：策略名 -> 策略实例。
REGISTRY: dict[str, DefaultStrategy] = {"default": DefaultStrategy()}

#: 未知名策略回退时记录的说明（供上层排查配置拼写，不影响运行）。
FALLBACK_NOTES: list[str] = []


def get_strategy(name: str) -> DefaultStrategy:
    """按名称取策略实例；未知名回退 ``default`` 并追加说明到 :data:`FALLBACK_NOTES`。"""
    key = (name or "default").strip()
    strategy = REGISTRY.get(key)
    if strategy is None:
        note = f"未知策略 '{key}'，回退默认策略 default"
        FALLBACK_NOTES.append(note)
        strategy = REGISTRY["default"]
    return strategy
