"""新闻 Provider 抽象基类。

新闻记录约定键：``date``、``title``、``source``、``url``（可选）、
``label``（``positive`` / ``negative`` / ``neutral``，只能来自导出文件自带标签）、
``summary``。CLI 内部不做 LLM / NLP 情绪打分。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

NewsItem = dict[str, Any]


class NewsProvider(ABC):
    """新闻背景信息提供者抽象接口（只读本地缓存，不联网）。"""

    name: str = "news_base"

    @abstractmethod
    def fetch_news(
        self,
        code: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[NewsItem]:
        """返回指定代码、日期窗口内的新闻条目列表。"""
