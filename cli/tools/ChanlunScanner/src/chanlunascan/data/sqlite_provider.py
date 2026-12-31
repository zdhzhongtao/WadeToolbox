"""直接读取本地 SQLite 存档库的行情 Provider。

- 日/周/月 K（``kline_agg``，period 10/11/12）：Wind 前复权优先，
  缺失字段由新浪序列补齐，口径与 ``export_cache_for_scanner.py`` 一致。
- 分钟 K（``kline_min``，freq 5m/15m/30m/60m）：按时间窗口读取，
  ``date`` 取日期部分、``dt``/``ts`` 保留完整时间戳。
- 数据库不可用或查询异常时返回空列表，由上层记录数据缺口，不抛栈。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional

from .base import Provider, Record
from .cache import record_date
from .minutes import TARGET_FREQS, FREQ_5M

#: 扫描器周期标识 -> kline_agg.period
AGG_PERIODS = {"10": "10", "11": "11", "12": "12"}
#: 分钟级别标识（与配置/CLI 保持一致）
MINUTE_PERIODS = {FREQ_5M, *TARGET_FREQS.keys()}


class SqliteKlineProvider(Provider):
    """只读 SQLite 行情源；可与 JSON 缓存 Provider 串联做兜底。"""

    name = "sqlite_archive"

    def __init__(self, db_path: str | Path, timeout: float = 30.0):
        self.db_path = Path(db_path).expanduser()
        self.timeout = timeout
        self._available = self.db_path.exists()

    def _connect(self) -> Optional[sqlite3.Connection]:
        if not self._available:
            return None
        try:
            conn = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=self.timeout
            )
            conn.execute("PRAGMA busy_timeout = 30000")
            return conn
        except sqlite3.Error:
            return None

    def fetch_records(
        self,
        code: str,
        period: str,
        begin_date: str | None,
        end_date: str | None,
    ) -> list[Record]:
        period = str(period or "")
        if period in MINUTE_PERIODS:
            return self._fetch_minute(code, period, begin_date, end_date)
        if period in AGG_PERIODS:
            return self._fetch_agg(code, period, begin_date, end_date)
        return []

    def _fetch_agg(
        self, code: str, period: str, begin: str | None, end: str | None
    ) -> list[Record]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            rows = conn.execute(
                """
                SELECT trade_date, open, close, high, low, volume, amount,
                       turnover_rate, avg_price, source
                FROM kline_agg
                WHERE wind_code=? AND period=?
                  AND (? IS NULL OR trade_date >= ?)
                  AND (? IS NULL OR trade_date <= ?)
                ORDER BY trade_date ASC
                """,
                (code, period, begin, begin, end, end),
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            conn.close()

        # 同一日期 Wind 字段更全；新浪仅补 NULL 字段（与导出脚本一致）。
        by_date: dict[str, dict[str, Any]] = {}
        for day, o, c, h, lo, vol, amt, tr, avg, source in rows:
            bar = {
                "date": day,
                "dt": day,
                "open": o,
                "close": c,
                "high": h,
                "low": lo,
                "volume": vol,
                "amount": amt,
                "turnover": tr,
                "avg_price": avg,
                "source": source,
            }
            existing = by_date.get(day)
            if existing is None or _source_rank(source) > _source_rank(existing.get("source")):
                if existing is not None:
                    for key, value in bar.items():
                        if value is None and existing.get(key) is not None:
                            bar[key] = existing[key]
                by_date[day] = bar
            else:
                for key, value in bar.items():
                    if existing.get(key) is None and value is not None:
                        existing[key] = value
        return [by_date[d] for d in sorted(by_date)]

    def _fetch_minute(
        self, code: str, freq: str, begin: str | None, end: str | None
    ) -> list[Record]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            rows = conn.execute(
                """
                SELECT ts, trade_date, open, high, low, close, volume, amount,
                       turnover_rate, avg_price
                FROM kline_min
                WHERE wind_code=? AND freq=?
                  AND (? IS NULL OR trade_date >= ?)
                  AND (? IS NULL OR trade_date <= ?)
                ORDER BY ts ASC
                """,
                (code, freq, begin, begin, end, end),
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            conn.close()
        return [
            {
                "date": day,
                "dt": ts,
                "ts": ts,
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": vol,
                "amount": amt,
                "turnover": tr,
                "avg_price": avg,
            }
            for ts, day, o, h, lo, c, vol, amt, tr, avg in rows
        ]

    def latest_trade_date(self, period: str = "10") -> Optional[str]:
        conn = self._connect()
        if conn is None:
            return None
        try:
            row = conn.execute(
                "SELECT MAX(trade_date) FROM kline_agg WHERE period=?", (period,)
            ).fetchone()
            return row[0] if row and row[0] else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()


def _source_rank(source: Any) -> int:
    text = str(source or "")
    if "wind" in text.lower():
        return 2
    return 1
