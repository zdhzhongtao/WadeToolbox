"""新闻背景因子聚合：标签映射为因子值，多条取平均，范围 [-1, 1]。

情绪标签只能来自外部导出文件；本模块不调用模型、不做文本打分。
无新闻或开关关闭时因子为 0，不影响技术评分。
"""

from __future__ import annotations

from typing import Any, Optional

from .base import NewsItem, NewsProvider

LABEL_FACTOR: dict[str, float] = {"positive": 1.0, "neutral": 0.0, "negative": -1.0}


def label_factor(label: Any) -> float:
    """单条标签映射：positive=+1，neutral=0，negative=-1；未知标签记 0。"""
    return LABEL_FACTOR.get(str(label or "").strip().lower(), 0.0)


def aggregate_factor(news_items: list[NewsItem]) -> float:
    """多条新闻因子取平均并裁剪到 [-1, 1]；空列表返回 0.0。"""
    if not news_items:
        return 0.0
    factors = [label_factor(item.get("label")) for item in news_items]
    average = sum(factors) / len(factors)
    return max(-1.0, min(1.0, average))


def build_news_context(
    provider: Optional[NewsProvider],
    code: str,
    begin_date: str | None,
    end_date: str | None,
    enabled: bool,
) -> dict[str, Any]:
    """聚合单只代码的新闻上下文；禁用或无 Provider 时因子为 0、条目为空。"""
    if not enabled or provider is None:
        return {"code": code, "factor": 0.0, "items": []}
    items = provider.fetch_news(code, begin_date, end_date) or []
    return {
        "code": code,
        "factor": round(aggregate_factor(items), 4),
        "items": items,
    }
