"""行情数据 Provider 抽象基类。

所有实现只读取本地缓存文件或本地合成数据，**不直接访问网络**。
记录字典约定键：``date``/``dt``、``open``、``high``、``low``、``close``、
``volume``、``amount``、``turnover``。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

Record = dict[str, Any]


class Provider(ABC):
    """行情数据提供者抽象接口。"""

    name: str = "base"

    @abstractmethod
    def fetch_records(
        self,
        code: str,
        period: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[Record]:
        """返回指定代码、周期、日期窗口内的行情记录列表。

        :param code: 证券代码（如 ``600000.SH``）。
        :param period: 周期标识（10 日K / 11 周K / 12 月K）。
        :param begin_date: 起始日期 ``YYYY-MM-DD``，可为 ``None``。
        :param end_date: 结束日期 ``YYYY-MM-DD``，可为 ``None``。
        """
