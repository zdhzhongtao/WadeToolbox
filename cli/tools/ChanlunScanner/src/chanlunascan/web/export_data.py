"""原始行情记录导出：CSV 文本与结构化导出载荷（仅标准库 ``csv``）。

导出内容为本地缓存的技术分析候选数据；不联网，不产生交易委托。
"""

from __future__ import annotations

import csv
import io
from typing import Any, Sequence

CSV_COLUMNS = (
    "date",
    "dt",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "turnover",
    "avg_price",
)


def records_to_csv(records: Sequence[dict[str, Any]]) -> str:
    """把行情记录列表渲染为 CSV 文本；缺失字段留空，表头一行。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for record in records or []:
        row = []
        for column in CSV_COLUMNS:
            value = record.get(column)
            row.append("" if value is None else value)
        writer.writerow(row)
    return buffer.getvalue()


def build_export(records: list[dict[str, Any]], code: str, period: str) -> dict[str, Any]:
    """组装结构化导出载荷：``{code, period, count, records}``。"""
    return {
        "code": code,
        "period": period,
        "count": len(records or []),
        "records": list(records or []),
    }
