"""确定性合成序列 Provider，供演示与离线测试使用。

同一 ``code + period`` 生成完全一致的记录序列（LCG 伪随机，种子由代码哈希得到），
不依赖网络，也不读取任何外部行情文件。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
from typing import Any

from .base import Provider, Record


def _seed(code: str) -> int:
    digest = hashlib.sha1(code.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) or 1


def _lcg(seed: int):
    state = seed
    modulus = 0x7FFFFFFF
    while True:
        state = (state * 1103515245 + 12345) & modulus
        yield state / modulus


def _parse_date(value: str | None) -> dt.date | None:
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value[:10])
    except ValueError:
        return None


def _trading_days(begin: dt.date, end: dt.date) -> list[dt.date]:
    days: list[dt.date] = []
    current = begin
    while current <= end:
        if current.weekday() < 5:  # 跳过周末
            days.append(current)
        current += dt.timedelta(days=1)
    return days


class SampleProvider(Provider):
    """本地合成行情 Provider（确定性、可复现）。"""

    name = "sample"

    def __init__(self, default_days: int = 320):
        self.default_days = default_days

    def fetch_records(
        self,
        code: str,
        period: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[Record]:
        end = _parse_date(end_date) or dt.date.today()
        begin = _parse_date(begin_date) or end - dt.timedelta(days=self.default_days)
        rng = _lcg(_seed(f"{code}|{period}"))
        dates = _trading_days(begin, end)

        records: list[Record] = []
        close = 10.0
        for index, day in enumerate(dates):
            noise = (next(rng) - 0.5) * 1.2
            wave = 0.8 * math.sin(index / 7.0)
            open_price = close
            close = max(1.0, open_price + wave + noise)
            high = max(open_price, close) + next(rng) * 0.4
            low = min(open_price, close) - next(rng) * 0.4
            volume = int(50_000 + next(rng) * 200_000)
            amount = round(volume * close, 2)
            turnover = round(next(rng) * 3.0, 2)
            records.append(
                {
                    "date": day.isoformat(),
                    "dt": day.isoformat(),
                    "open": round(open_price, 3),
                    "high": round(high, 3),
                    "low": round(low, 3),
                    "close": round(close, 3),
                    "volume": volume,
                    "amount": amount,
                    "turnover": turnover,
                }
            )
        return records
