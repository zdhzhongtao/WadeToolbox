"""Wind 导出缓存读取 Provider。

与 Wind MCP 工具 ``mcp__wind_alice__get_stock_kline`` 的参数映射（供代理侧导出缓存时对照）：

- ``windcode``：对应本 Provider 的 ``code``（如 ``600000.SH``）。
- ``begin_date`` / ``end_date``：对应取数日期窗口（``YYYY-MM-DD``）。
- ``period``：``10`` = 日K，``11`` = 周K，``12`` = 月K；对应本模块 ``period``。
- ``aftype``：``0`` = 前复权；导出缓存时价格应已按前复权处理。
- ``issusp``：是否剔除停牌标的；由导出侧决定，缓存记录反映导出结果。

返回列到缓存记录字段的映射（实测 ``get_stock_kline`` 返回列均为字符串，导出侧需转数值）：

| Wind 返回列 | 含义 | 缓存记录键 |
| --- | --- | --- |
| ``TIME`` | 交易时间（ISO 带时区） | ``date`` / ``dt``（取 ``YYYY-MM-DD`` 日期部分） |
| ``OPEN`` | 开盘价 | ``open`` |
| ``MATCH`` | 收盘价 | ``close`` |
| ``HIGH`` | 最高价 | ``high`` |
| ``LOW`` | 最低价 | ``low`` |
| ``VOLUME`` | 成交量（股） | ``volume`` |
| ``TURNOVER`` | 成交额（元） | ``amount`` |
| ``CHANGEHANDRATE`` | 换手率 | ``turnover`` |
| ``AVPRICE`` | 成交均价 | ``avg_price``（可选，当前引擎记录未使用） |

边界说明（重要）：

- 本 CLI **本身不调用** MCP 工具，也不发起任何网络请求；只读取代理侧预先导出、
  落地为本地 JSON 的缓存文件（schema 见 :mod:`chanlunascan.data.cache`）。
- 缓存文件中**不得保存**账号、密钥、token、cookie 等任何敏感信息。
- 若缓存缺失或为空，:meth:`fetch_records` 返回空列表，由上层记录为数据缺口。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import Provider, Record
from .cache import CacheStore, record_date

PERIOD_LABELS: dict[str, str] = {"10": "日K", "11": "周K", "12": "月K"}


def _in_window(bar: Record, begin_date: str | None, end_date: str | None) -> bool:
    # 分钟 bar 的 date/dt 可能是完整 ISO 时间戳，窗口按日期部分比较，
    # 否则 end_date 当天的分钟 bar 会被误判为“晚于 end_date”而全部排除。
    day = record_date(bar)[:10]
    if not day:
        return False
    if begin_date and day < begin_date[:10]:
        return False
    if end_date and day > end_date[:10]:
        return False
    return True


class WindExportProvider(Provider):
    """读取代理侧导出的 Wind K 线缓存 JSON。"""

    name = "wind_export"

    def __init__(self, cache_dir: str | Path, source: str = "wind_export"):
        self.store = CacheStore(cache_dir)
        self.source = source

    def fetch_records(
        self,
        code: str,
        period: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[Record]:
        bars = self.store.load(code, period)
        return [bar for bar in bars if _in_window(bar, begin_date, end_date)]
