"""真实只读行情加载（历史/仿真研究）。

* 以 ``file:<path>?mode=ro`` 打开迁移后的行情库，**绝不写入/删除**；
* 默认日K ``period='10'``、Wind 前复权 ``adjustment_type='0'``；新浪源
  ``adjustment_type='2'`` 的 ``amount`` 为 NULL，这里用 ``volume*close``
  代理成交额并显式标记 ``amount_proxy=True`` / ``liquidity_status``；
* 支持按代码限量、固定日期窗口读取；keyset 分页（与 ``streaming.py`` 一致），
  不一次性把全市场载入内存；
* ``SqliteDayStream`` 按日期批次读取，服务层逐日推进，避免全量 concat/groupby。

本模块不连网络、不自动下单。
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

import pandas as pd

from .synthetic import normalize_code

# 迁移后的唯一主库位置（旧路径 /home/user/Doubao/... 保留为软链/只读副本）。
DEFAULT_MARKET_DB = Path(
    "/home/user/.doubao/agent_mode/workspace/data/market/data-archive/db/"
    "market_archive.sqlite"
)
LEGACY_MARKET_DB = Path(
    "/home/user/Doubao/chats/38457040031163906/work/data-archive/db/"
    "market_archive.sqlite"
)
ENV_MARKET_DB = "PAPER_MARKET_DB"

DAILY_PERIOD = "10"
WIND_ADJUSTMENT = "0"
SINA_ADJUSTMENT = "2"

_COLUMNS = [
    "wind_code", "trade_date", "open", "high", "low", "close",
    "volume", "amount", "turnover_rate", "avg_price",
    "adjustment_type", "source",
]


def resolve_market_db(explicit: Optional[str | Path] = None) -> Path:
    """优先级：显式参数 > ``PAPER_MARKET_DB`` > 迁移后默认 > 旧路径兜底。"""
    raw = explicit or os.environ.get(ENV_MARKET_DB)
    if raw:
        p = Path(raw)
        if not p.exists():
            raise FileNotFoundError(f"指定的行情库不存在：{p}")
        return p
    if DEFAULT_MARKET_DB.exists():
        return DEFAULT_MARKET_DB
    if LEGACY_MARKET_DB.exists():
        return LEGACY_MARKET_DB
    raise FileNotFoundError(
        "未找到行情库：既无 PAPER_MARKET_DB，也不存在迁移后路径 "
        f"{DEFAULT_MARKET_DB}（旧路径 {LEGACY_MARKET_DB} 亦不可用）。"
    )


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def resolve_codes(
    con: sqlite3.Connection,
    codes: Optional[list[str]],
    limit_codes: Optional[int] = None,
    *,
    period: str = DAILY_PERIOD,
    adjustment_type: str = WIND_ADJUSTMENT,
) -> Optional[list[str]]:
    """解析股票池；未显式给 codes 时，可用 limit_codes 从库内取前 N 只。"""
    if codes:
        norm = sorted({normalize_code(c) for c in codes if str(c).strip()})
        if limit_codes:
            norm = norm[: int(limit_codes)]
        return norm or None
    if limit_codes:
        rows = con.execute(
            "SELECT DISTINCT wind_code FROM kline_agg "
            "WHERE period=? AND adjustment_type=? ORDER BY wind_code LIMIT ?",
            (period, adjustment_type, int(limit_codes)),
        ).fetchall()
        return [str(r[0]) for r in rows] or None
    return None


def _date_filters(
    where: list[str], params: list, start: Optional[str], end: Optional[str]
) -> None:
    if start:
        where.append("trade_date>=?")
        params.append(str(start))
    if end:
        where.append("trade_date<=?")
        params.append(str(end))


def _normalize_panel(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=_COLUMNS + ["amount_proxy", "liquidity_status"])
    for c in ["open", "high", "low", "close", "volume", "amount",
              "turnover_rate", "avg_price"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # 新浪等源 amount 缺失：用 volume*close 代理（显式标记，不等同真实成交额）。
    proxy_mask = df["amount"].isna() | (df["amount"] <= 0)
    df["amount_proxy"] = False
    if "volume" in df.columns and "close" in df.columns:
        proxy = df["volume"] * df["close"]
        df.loc[proxy_mask, "amount"] = proxy[proxy_mask]
        df.loc[proxy_mask, "amount_proxy"] = True
    df["liquidity_status"] = "wind_amount"
    df.loc[df["amount_proxy"], "liquidity_status"] = "proxy_volume_price"
    df["trade_date"] = df["trade_date"].astype(str)
    return df


def load_daily_panel(
    db_path: Optional[str | Path] = None,
    *,
    codes: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    adjustment_type: str = WIND_ADJUSTMENT,
    period: str = DAILY_PERIOD,
    limit_codes: Optional[int] = None,
    limit_rows: Optional[int] = None,
    page_size: int = 200000,
) -> pd.DataFrame:
    """只读读取日K长表。

    ``codes`` 为 6 位或带后缀代码；返回列与严格引擎/合成面板对齐，并增加
    ``amount_proxy``、``liquidity_status`` 标记。按 (code, date) 排序。
    """
    path = resolve_market_db(db_path)
    con = _connect_ro(path)
    try:
        norm_codes = resolve_codes(
            con, codes, limit_codes, period=period,
            adjustment_type=adjustment_type,
        )
        where = ["period=?", "adjustment_type=?"]
        params: list = [str(period), str(adjustment_type)]
        _date_filters(where, params, start, end)
        if norm_codes:
            where.append(
                "wind_code IN (" + ",".join("?" for _ in norm_codes) + ")"
            )
            params.extend(norm_codes)

        select_sql = (
            "SELECT wind_code,trade_date,period,open,high,low,close,volume,amount,"
            "turnover_rate,avg_price,adjustment_type,source "
            "FROM kline_agg WHERE " + " AND ".join(where)
        )
        order_sql = " ORDER BY wind_code,trade_date,period,source"
        # 日期窗口内单代码行数有限；分页主要用于避免超大结果集一次性物化。
        frames: list[pd.DataFrame] = []
        last_code = last_date = last_period = last_source = None
        remaining_rows = int(limit_rows) if limit_rows else None
        while True:
            current_page_size = page_size
            if remaining_rows is not None:
                current_page_size = min(page_size, remaining_rows)
            page_params = list(params)
            page_sql = select_sql
            if last_code is not None:
                page_sql += (
                    " AND (wind_code,trade_date,period,source) > "
                    "(?,?,?,?)"
                )
                page_params.extend([
                    last_code, last_date, last_period, last_source])
            page_sql += order_sql + " LIMIT ?"
            page_params.append(current_page_size)
            rows = con.execute(page_sql, page_params).fetchall()
            if not rows:
                break
            frames.append(pd.DataFrame([dict(r) for r in rows], columns=_COLUMNS))
            if remaining_rows is not None:
                remaining_rows -= len(rows)
                if remaining_rows <= 0:
                    break
            last = dict(rows[-1])
            last_code, last_date = last["wind_code"], last["trade_date"]
            last_period, last_source = last["period"], last["source"]
            if len(rows) < current_page_size:
                break
    finally:
        con.close()

    if not frames:
        return pd.DataFrame(columns=_COLUMNS + ["amount_proxy", "liquidity_status"])
    return _normalize_panel(pd.concat(frames, ignore_index=True))


def market_meta(
    db_path: Optional[str | Path] = None,
    *,
    codes: Optional[list[str]] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    period: str = DAILY_PERIOD,
    adjustment_type: str = WIND_ADJUSTMENT,
) -> dict[str, str]:
    """返回只读行情源元信息（写入运行记录/报表，便于复现）。"""
    path = resolve_market_db(db_path)
    con = _connect_ro(path)
    try:
        norm_codes = resolve_codes(
            con, codes, None, period=period, adjustment_type=adjustment_type)
        where = ["period=?", "adjustment_type=?"]
        params: list = [period, adjustment_type]
        _date_filters(where, params, start, end)
        if norm_codes:
            where.append("wind_code IN (" + ",".join("?" for _ in norm_codes) + ")")
            params.extend(norm_codes)
        row = con.execute(
            "SELECT COUNT(*) n, COUNT(DISTINCT wind_code) c, "
            "MIN(trade_date) mn, MAX(trade_date) mx "
            "FROM kline_agg WHERE " + " AND ".join(where),
            params,
        ).fetchone()
        return {
            "db_path": str(path),
            "mode": "ro",
            "period": period,
            "adjustment_type": adjustment_type,
            "daily_rows": str(row["n"]),
            "daily_codes": str(row["c"]),
            "date_min": str(row["mn"]),
            "date_max": str(row["mx"]),
            "start": str(start or ""),
            "end": str(end or ""),
            "codes_filtered": str(len(norm_codes) if norm_codes else 0),
        }
    finally:
        con.close()


@dataclass
class StreamDay:
    """一个交易日的有界行情批次。"""

    trade_date: str
    df: pd.DataFrame
    next_date: Optional[str] = None


class DataFrameDayStream:
    """测试/离线 DataFrame 的按日流式适配器，接口与 ``SqliteDayStream`` 对齐。"""

    def __init__(self, df: pd.DataFrame, *, start: Optional[str] = None,
                 end: Optional[str] = None, after_date: Optional[str] = None):
        self.df = df
        self.start = start
        self.end = end
        self.after_date = after_date
        self.code_count = int(df["wind_code"].nunique()) if not df.empty else 0
        dates = sorted(df["trade_date"].astype(str).unique().tolist())
        if start:
            dates = [d for d in dates if d >= str(start)]
        if end:
            dates = [d for d in dates if d <= str(end)]
        if after_date:
            dates = [d for d in dates if d > str(after_date)]
        self._dates = dates

    def dates(self) -> list[str]:
        return list(self._dates)

    def previous_closes(self, before_date: str, *, inclusive: bool = True) -> dict[str, float]:
        if self.df.empty:
            return {}
        date_series = self.df["trade_date"].astype(str)
        mask = date_series <= str(before_date) if inclusive else date_series < str(before_date)
        dates = self.df.loc[mask, "trade_date"].astype(str)
        if dates.empty:
            return {}
        latest = dates.max()
        g = self.df[self.df["trade_date"].astype(str) == latest]
        return {str(r.wind_code): float(r.close) for r in g.itertuples(index=False)}

    def iter_days(self) -> Iterator[StreamDay]:
        grouped = {d: g for d, g in self.df.groupby("trade_date")}
        for i, date in enumerate(self._dates):
            g = grouped.get(date)
            if g is None:
                continue
            yield StreamDay(
                str(date), g.copy(),
                self._dates[i + 1] if i + 1 < len(self._dates) else None,
            )

    def set_after_date(self, after_date: Optional[str]) -> None:
        self.after_date = str(after_date) if after_date else None
        if self.after_date:
            self._dates = [d for d in self._dates if d > self.after_date]

    def warmup_days(
        self, before_date: str, *, lookback_days: int = 10
    ) -> Iterator[StreamDay]:
        """只用于恢复时重建均线状态；返回 checkpoint 当日及之前的最近 N 个交易日。"""
        grouped = {d: g for d, g in self.df.groupby("trade_date")}
        dates = sorted(
            d for d in grouped if str(d) <= str(before_date)
        )[-int(lookback_days):]
        for date in dates:
            yield StreamDay(str(date), grouped[date].copy(), None)


class CodeFilteredDayStream:
    """只向服务层暴露任务股票池内的日行情批次。

    真实 SQLite 源可能按日期窗口读取全市场；CLI/API 已尽量在 SQL 层过滤，
    这里作为服务层兜底，避免自定义 stream_source 或遗漏参数时把池外代码
    送入信号生成与成交引擎。
    """

    def __init__(self, inner: Any, codes: list[str] | set[str]):
        self._inner = inner
        self._codes = {normalize_code(str(c)) for c in codes if str(c).strip()}
        self.code_count = len(self._codes)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def _filter_df(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty or "wind_code" not in df.columns:
            return df
        normalized = df["wind_code"].map(lambda value: normalize_code(str(value)))
        return df[normalized.isin(self._codes)].copy()

    def iter_days(self) -> Iterator[StreamDay]:
        for day in self._inner.iter_days():
            yield StreamDay(
                day.trade_date,
                self._filter_df(day.df),
                day.next_date,
            )

    def previous_closes(self, before_date: str, *, inclusive: bool = True) -> dict[str, float]:
        rows = self._inner.previous_closes(before_date, inclusive=inclusive)
        return {code: price for code, price in rows.items() if code in self._codes}

    def warmup_days(
        self, before_date: str, *, lookback_days: int = 10
    ) -> Iterator[StreamDay]:
        for day in self._inner.warmup_days(
            before_date, lookback_days=lookback_days
        ):
            yield StreamDay(
                day.trade_date,
                self._filter_df(day.df),
                day.next_date,
            )


class SqliteDayStream:
    """按日期批次从只读 SQLite 读取日行情。

    每个日期块默认 20 个交易日；SQL 只做日期范围扫描和代码过滤，返回后按日
    yield。服务层无需把全市场 1000 万行 concat 成一个 DataFrame。
    """

    def __init__(
        self,
        db_path: Optional[str | Path] = None,
        *,
        codes: Optional[list[str]] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        after_date: Optional[str] = None,
        batch_days: int = 20,
        period: str = DAILY_PERIOD,
        adjustment_type: str = WIND_ADJUSTMENT,
    ):
        self.db_path = resolve_market_db(db_path)
        self.start = start
        self.end = end
        self.after_date = after_date
        self.batch_days = max(1, int(batch_days))
        self.period = period
        self.adjustment_type = adjustment_type
        self._codes = codes
        self._resolved_codes: Optional[list[str]] = None
        self.code_count = 0
        self._date_cache: Optional[list[str]] = None

    def _connect(self) -> sqlite3.Connection:
        return _connect_ro(self.db_path)

    def _where(self, *, start: Optional[str] = None, end: Optional[str] = None,
               after_date: Optional[str] = None) -> tuple[str, list]:
        where = ["period=?", "adjustment_type=?"]
        params: list = [self.period, self.adjustment_type]
        _date_filters(where, params, start, end)
        if after_date:
            where.append("trade_date>?")
            params.append(str(after_date))
        if self._resolved_codes:
            where.append(
                "wind_code IN (" + ",".join("?" for _ in self._resolved_codes) + ")"
            )
            params.extend(self._resolved_codes)
        return " AND ".join(where), params

    def dates(self, *, after_date: Optional[str] = None) -> list[str]:
        after = after_date if after_date is not None else self.after_date
        con = self._connect()
        try:
            where, params = self._where(start=self.start, end=self.end, after_date=after)
            rows = con.execute(
                f"SELECT DISTINCT trade_date FROM kline_agg WHERE {where} "
                "ORDER BY trade_date",
                params,
            ).fetchall()
            return [str(r[0]) for r in rows]
        finally:
            con.close()

    def prepare(self) -> "SqliteDayStream":
        if self._date_cache is not None:
            return self
        con = self._connect()
        try:
            self._resolved_codes = resolve_codes(
                con, self._codes, None,
                period=self.period, adjustment_type=self.adjustment_type,
            )
            where, params = self._where(start=self.start, end=self.end)
            row = con.execute(
                f"SELECT COUNT(DISTINCT wind_code) FROM kline_agg WHERE {where}",
                params,
            ).fetchone()
            self.code_count = int(row[0])
            self._date_cache = self.dates()
            return self
        finally:
            con.close()

    def previous_closes(self, before_date: str, *, inclusive: bool = True) -> dict[str, float]:
        con = self._connect()
        try:
            end_date = str(before_date) if inclusive else None
            where, params = self._where(end=end_date)
            if not inclusive:
                where += " AND trade_date < ?"
                params.append(str(before_date))
            row = con.execute(
                f"SELECT MAX(trade_date) FROM kline_agg WHERE {where}", params
            ).fetchone()
            latest = row[0]
            if not latest:
                return {}
            where, params = self._where(start=str(latest), end=str(latest))
            rows = con.execute(
                f"SELECT wind_code,close FROM kline_agg WHERE {where}", params
            ).fetchall()
            return {str(r["wind_code"]): float(r["close"]) for r in rows}
        finally:
            con.close()

    def iter_days(self) -> Iterator[StreamDay]:
        if self._date_cache is None:
            self.prepare()
        dates = list(self._date_cache or [])
        con = self._connect()
        try:
            for chunk_start in range(0, len(dates), self.batch_days):
                chunk_dates = dates[chunk_start:chunk_start + self.batch_days]
                first, last = chunk_dates[0], chunk_dates[-1]
                where, params = self._where(start=first, end=last)
                rows = con.execute(
                    "SELECT wind_code,trade_date,open,high,low,close,volume,amount,"
                    "turnover_rate,avg_price,adjustment_type,source "
                    f"FROM kline_agg WHERE {where} ORDER BY trade_date,wind_code",
                    params,
                ).fetchall()
                if not rows:
                    continue
                df = _normalize_panel(pd.DataFrame(
                    [dict(r) for r in rows], columns=_COLUMNS))
                grouped = {d: g for d, g in df.groupby("trade_date")}
                for i, date in enumerate(chunk_dates):
                    if date not in grouped:
                        continue
                    next_date = (
                        chunk_dates[i + 1] if i + 1 < len(chunk_dates)
                        else (dates[chunk_start + len(chunk_dates)]
                              if chunk_start + len(chunk_dates) < len(dates)
                              else None)
                    )
                    yield StreamDay(date, grouped[date].copy(), next_date)
        finally:
            con.close()

    def set_after_date(self, after_date: Optional[str]) -> None:
        self.after_date = str(after_date) if after_date else None
        self._date_cache = None

    def warmup_days(
        self, before_date: str, *, lookback_days: int = 10
    ) -> Iterator[StreamDay]:
        """读取 checkpoint 前最近 N 个交易日，供增量均线信号恢复滚动窗口。"""
        if self._resolved_codes is None:
            con = self._connect()
            try:
                self._resolved_codes = resolve_codes(
                    con, self._codes, None,
                    period=self.period, adjustment_type=self.adjustment_type,
                )
            finally:
                con.close()
        con = self._connect()
        try:
            where, params = self._where(end=str(before_date))
            date_rows = con.execute(
                f"SELECT DISTINCT trade_date FROM kline_agg WHERE {where} "
                "ORDER BY trade_date DESC LIMIT ?",
                params + [int(lookback_days)],
            ).fetchall()
            dates = sorted(str(r[0]) for r in date_rows)
            for chunk_start in range(0, len(dates), self.batch_days):
                chunk = dates[chunk_start:chunk_start + self.batch_days]
                first, last = chunk[0], chunk[-1]
                chunk_where, chunk_params = self._where(
                    start=first, end=last, after_date=None)
                rows = con.execute(
                    "SELECT wind_code,trade_date,open,high,low,close,volume,amount,"
                    "turnover_rate,avg_price,adjustment_type,source "
                    f"FROM kline_agg WHERE {chunk_where} "
                    "ORDER BY trade_date,wind_code",
                    chunk_params,
                ).fetchall()
                grouped = {
                    d: g for d, g in _normalize_panel(pd.DataFrame(
                        [dict(r) for r in rows], columns=_COLUMNS)
                    ).groupby("trade_date")
                }
                for date in chunk:
                    if date in grouped:
                        yield StreamDay(date, grouped[date].copy(), None)
        finally:
            con.close()
