"""规范化缓存 JSON 读写：按日期增量合并去重。

缓存文件 schema::

    {
      "code": "600000.SH",
      "period": "10",
      "source": "wind_export",
      "bars": [ {记录...}, ... ]
    }

读取失败（文件缺失、JSON 损坏）时返回空列表，不抛出异常。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

Record = dict[str, Any]
DATE_KEYS = ("date", "dt")


def record_date(rec: Record) -> str:
    """取记录日期标识；优先 ``date``，其次 ``dt``。"""
    for key in DATE_KEYS:
        value = rec.get(key)
        if value:
            return str(value)
    return ""


def _safe_name(code: str, period: str) -> str:
    raw = f"{code}_{period}"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)


class CacheStore:
    """按代码 + 周期组织的 JSON 缓存读写器。"""

    def __init__(self, cache_dir: str | Path):
        self.cache_dir = Path(cache_dir).expanduser()

    def _path(self, code: str, period: str) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        return self.cache_dir / f"{_safe_name(code, period)}.json"

    def load(self, code: str, period: str) -> list[Record]:
        """读取缓存记录；读不到或损坏时返回空列表。"""
        path = self._path(code, period)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return []
        bars = data.get("bars") if isinstance(data, dict) else None
        if not isinstance(bars, list):
            return []
        return [dict(bar) for bar in bars if isinstance(bar, dict)]

    @staticmethod
    def merge_bars(existing: list[Record], new: list[Record]) -> list[Record]:
        """增量合并：同一日期新记录覆盖旧记录，结果按日期升序去重。"""
        index: dict[str, Record] = {}
        for bar in existing:
            day = record_date(bar)
            if day:
                index[day] = dict(bar)
        for bar in new:
            day = record_date(bar)
            if day:
                index[day] = dict(bar)
        return [index[day] for day in sorted(index)]

    def save(self, code: str, period: str, source: str, bars: Iterable[Record]) -> None:
        """合并现有缓存后整体落盘。"""
        merged = self.merge_bars(self.load(code, period), list(bars))
        payload = {
            "code": code,
            "period": period,
            "source": source,
            "bars": merged,
        }
        self._path(code, period).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def cached_codes(self, period: str) -> list[str]:
        """列出缓存目录下属于指定周期的全部代码（文件名解析，供 report 命令使用）。"""
        if not self.cache_dir.exists():
            return []
        suffix = f"_{period}.json"
        codes: list[str] = []
        for path in sorted(self.cache_dir.glob("*.json")):
            stem = path.stem
            if stem.endswith(suffix):
                codes.append(stem[: -len(suffix)])
        return codes
