"""Wind 新闻导出缓存读取 Provider。

与 Wind MCP 工具 ``mcp__wind_alice__get_financial_news`` 的映射（供代理侧导出缓存时对照）：

- MCP 入参为**自然语言问句** + 时间范围（起始 / 结束日期）；对应本 Provider 的
  ``code`` 与 ``begin_date`` / ``end_date`` 窗口。
- 新闻条目由导出侧落地为本地缓存 JSON；情绪标签 ``label`` 必须来自导出文件自带标签，
  本 Provider 与 CLI 内部不做 LLM / NLP 情绪推断。

边界说明（重要）：

- 本 CLI **不调用** MCP 工具，也不发起网络请求；只读取代理侧预先导出的本地缓存。
- 缓存文件中**不得保存**账号、密钥、token、cookie 等敏感信息。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .base import NewsItem, NewsProvider


def _safe_name(code: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", code)


def _in_window(item: NewsItem, begin_date: str | None, end_date: str | None) -> bool:
    day = str(item.get("date") or "")[:10]
    if not day:
        return False
    if begin_date and day < begin_date[:10]:
        return False
    if end_date and day > end_date[:10]:
        return False
    return True


class NewsWindExportProvider(NewsProvider):
    """读取代理侧导出的新闻缓存 JSON。"""

    name = "news_wind_export"

    def __init__(self, cache_dir: str | Path, source: str = "wind_export"):
        self.cache_dir = Path(cache_dir).expanduser()
        self.source = source

    def _path(self, code: str) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        return self.cache_dir / f"{_safe_name(code)}_news.json"

    def fetch_news(
        self,
        code: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[NewsItem]:
        path = self._path(code)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return []
        items = data.get("news") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict) and _in_window(item, begin_date, end_date)]
