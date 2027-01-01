"""分钟级 K 线本地存储（SQLite，标准库）。

设计要点：

- 新表 ``kline_min`` 同时承载原始 5m 与本地聚合的 15/30/60m；
  主键 ``(wind_code, freq, ts, source)`` 保证重复导入幂等。
- 旧表 ``minute_kline`` 保留不动（历史存档）；首次初始化时尝试把其中
  可解析的 5m 行幂等搬迁到新表，失败不影响主流程。
- 所有写入使用事务 + 批量 ``executemany``；连接默认开启 WAL 与
  ``busy_timeout``，适合全市场增量更新。
- 不发起网络请求；数据由 Wind 导出 JSON 或本地聚合器写入。
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

from .minutes import FREQ_5M, parse_ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS kline_min (
    wind_code     TEXT NOT NULL,
    freq          TEXT NOT NULL,
    ts            TEXT NOT NULL,
    trade_date    TEXT NOT NULL,
    open          REAL,
    high          REAL,
    low           REAL,
    close         REAL,
    volume        REAL,
    amount        REAL,
    turnover_rate REAL,
    avg_price     REAL,
    source        TEXT NOT NULL,
    fetched_at    TEXT NOT NULL,
    PRIMARY KEY (wind_code, freq, ts, source)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_kline_min_code_freq_ts
    ON kline_min(wind_code, freq, ts);
CREATE INDEX IF NOT EXISTS idx_kline_min_date
    ON kline_min(trade_date);
"""

#: Wind 导出列 -> 存储列（与 data_archive/scripts/ingest_wind_export.py 对齐）。
#: Wind MCP ``period=3`` 为 5 分钟 K 线；日 K 为 ``period=10``。
WIND_5M_PERIOD = "3"

WIND_COL_MAP = {
    "TIME": "ts",
    "OPEN": "open",
    "MATCH": "close",
    "HIGH": "high",
    "LOW": "low",
    "VOLUME": "volume",
    "TURNOVER": "amount",
    "CHANGEHANDRATE": "turnover_rate",
    "AVPRICE": "avg_price",
}


def parse_wind_kline_payload(
    payload: dict[str, Any],
    expected_period: Optional[str] = WIND_5M_PERIOD,
) -> tuple[list[dict[str, Any]], str]:
    """解析 Wind MCP 落盘 envelope，返回 ``(列名记录, period)``。

    MCP 行可能是 ``[TIME, OPEN, ...]`` 数组（配合 ``data.columns``），也可能
    已经是列名字典；两种形态均支持。``expected_period`` 非空时会拒绝日 K
    等错误周期，避免把日 K 误写入 5m 表。
    """
    if not isinstance(payload, dict):
        raise ValueError("Wind K 线 payload 必须是 JSON 对象")
    data = payload.get("data") or {}
    meta = payload.get("meta") or {}
    period = str(meta.get("period") or expected_period or "")
    if expected_period and period != str(expected_period):
        raise ValueError(
            f"期望 Wind period={expected_period}，实际为 {period or 'missing'}"
        )

    columns = [
        str(col.get("name"))
        for col in data.get("columns", [])
        if isinstance(col, dict) and col.get("name")
    ]
    rows_raw = data.get("rows", []) or []
    records: list[dict[str, Any]] = []
    for raw in rows_raw:
        if isinstance(raw, dict):
            records.append(raw)
        elif isinstance(raw, (list, tuple)):
            if not columns:
                continue
            records.append(dict(zip(columns, raw)))
    return records, period


def code_from_wind_export_path(path: str | Path) -> str:
    """从 ``600519.SH.period3.kline.json`` 等暂存文件名恢复 Wind 代码。"""
    name = Path(path).name
    for suffix in (".period3.kline.json", ".5m.kline.json", ".kline.json"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name.split(".", 1)[0]


def ingest_wind_export_file(
    store: "MinuteStore",
    path: str | Path,
    code: Optional[str] = None,
    *,
    expected_period: Optional[str] = WIND_5M_PERIOD,
    source: str = "wind_mcp",
) -> dict[str, Any]:
    """读取单个 Wind 5m JSON envelope 并幂等写入 ``kline_min``。"""
    file_path = Path(path)
    payload = json.loads(file_path.read_text(encoding="utf-8"))
    records, period = parse_wind_kline_payload(payload, expected_period)
    resolved_code = code or code_from_wind_export_path(file_path)
    written = store.ingest_wind_records(resolved_code, records, source=source)
    return {
        "code": resolved_code,
        "period": period,
        "rows": len(records),
        "written": written,
        "path": str(file_path),
    }


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class MinuteStore:
    """分钟 K 线读写器；数据库文件不存在时自动建表。"""

    def __init__(self, db_path: str | Path, read_only: bool = False):
        self.db_path = Path(db_path).expanduser()
        self.read_only = bool(read_only)
        if not self.read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        uri = self.db_path.exists()
        self.conn = sqlite3.connect(
            f"file:{self.db_path}?mode={'ro' if read_only else 'rwc'}",
            uri=True,
            timeout=30,
        )
        self.conn.execute("PRAGMA busy_timeout = 30000")
        if not read_only:
            self.conn.execute("PRAGMA journal_mode = WAL")
            self.conn.execute("PRAGMA synchronous = NORMAL")
            self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._migrate_legacy()

    def _migrate_legacy(self) -> None:
        """把旧 ``minute_kline`` 表的 5m 数据 best-effort 迁入新表。"""
        row = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='minute_kline'"
        ).fetchone()
        if not row:
            return
        try:
            exists = self.conn.execute(
                "SELECT 1 FROM kline_min WHERE freq=? LIMIT 1", (FREQ_5M,)
            ).fetchone()
            if exists:
                return
            self.conn.execute(
                """
                INSERT OR IGNORE INTO kline_min
                    (wind_code, freq, ts, trade_date, open, high, low, close,
                     volume, amount, turnover_rate, avg_price, source, fetched_at)
                SELECT wind_code, ?, ts, substr(ts,1,10), open, high, low, close,
                       volume, amount, turnover_rate, NULL,
                       COALESCE(source,'legacy_minute_kline'), ?
                FROM minute_kline
                WHERE ts IS NOT NULL AND length(ts) >= 10
                """,
                (FREQ_5M, now_iso()),
            )
            self.conn.commit()
        except sqlite3.Error:
            self.conn.rollback()

    # ------------------------------------------------------------------ #
    # 写入
    # ------------------------------------------------------------------ #

    def upsert_bars(
        self,
        code: str,
        freq: str,
        bars: Iterable[dict[str, Any]],
        source: str,
        fetched_at: Optional[str] = None,
    ) -> int:
        """批量 upsert 分钟 bar；返回写入条数。坏行（无 ts/OHLC）跳过。"""
        fetched_at = fetched_at or now_iso()
        rows = []
        for bar in bars or []:
            ts = str(bar.get("ts") or bar.get("dt") or bar.get("date") or "").strip()
            if not ts or parse_ts(ts) is None:
                continue
            trade_date = ts[:10]
            rows.append((
                code, freq, ts, trade_date,
                _f(bar.get("open")), _f(bar.get("high")), _f(bar.get("low")),
                _f(bar.get("close")), _f(bar.get("volume")), _f(bar.get("amount")),
                _f(bar.get("turnover_rate") or bar.get("turnover")),
                _f(bar.get("avg_price")), source, fetched_at,
            ))
        if not rows:
            return 0
        self.conn.executemany(
            """
            INSERT INTO kline_min
                (wind_code, freq, ts, trade_date, open, high, low, close,
                 volume, amount, turnover_rate, avg_price, source, fetched_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(wind_code, freq, ts, source) DO UPDATE SET
                open=excluded.open, high=excluded.high, low=excluded.low,
                close=excluded.close, volume=excluded.volume, amount=excluded.amount,
                turnover_rate=excluded.turnover_rate, avg_price=excluded.avg_price,
                fetched_at=excluded.fetched_at
            """,
            rows,
        )
        self.conn.commit()
        return len(rows)

    def ingest_wind_records(
        self, code: str, records: Iterable[dict[str, Any]], source: str = "wind_mcp"
    ) -> int:
        """把 Wind MCP 导出记录（TIME/OPEN/... 列或已规范化字段）写入 5m 表。"""
        normalized = []
        for rec in records or []:
            if not isinstance(rec, dict):
                continue
            bar = {}
            for wind_key, target in WIND_COL_MAP.items():
                if wind_key in rec and rec[wind_key] is not None:
                    bar[target] = rec[wind_key]
            # 兼容已经是扫描器 schema 的记录
            for key in ("ts", "dt", "date"):
                if rec.get(key) is not None:
                    bar.setdefault("ts", rec[key])
            for key in ("open", "high", "low", "close", "volume", "amount",
                        "turnover_rate", "avg_price"):
                if rec.get(key) is not None:
                    bar.setdefault(key, rec[key])
            normalized.append(bar)
        return self.upsert_bars(code, FREQ_5M, normalized, source)

    # ------------------------------------------------------------------ #
    # 读取
    # ------------------------------------------------------------------ #

    def fetch_bars(
        self,
        code: str,
        freq: str,
        begin: Optional[str] = None,
        end: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """按时间窗口读取某级别 bar（窗口按日期前缀比较，支持完整 ISO 时间）。"""
        sql = """
            SELECT ts, trade_date, open, high, low, close, volume, amount,
                   turnover_rate, avg_price, source
            FROM kline_min
            WHERE wind_code=? AND freq=?
        """
        params: list[Any] = [code, freq]
        if begin:
            sql += " AND trade_date >= ?"
            params.append(str(begin)[:10])
        if end:
            sql += " AND trade_date <= ?"
            params.append(str(end)[:10])
        sql += " ORDER BY ts ASC"
        try:
            rows = self.conn.execute(sql, params).fetchall()
        except sqlite3.Error:
            # 旧版归档库可能只有 minute_kline、没有 kline_min；按空数据降级。
            return []
        return [
            {
                "ts": r[0], "date": r[1], "dt": r[0],
                "open": r[2], "high": r[3], "low": r[4], "close": r[5],
                "volume": r[6], "amount": r[7], "turnover": r[8],
                "turnover_rate": r[8], "avg_price": r[9], "source": r[10],
            }
            for r in rows
        ]

    def latest_ts(self, code: str, freq: str) -> Optional[str]:
        try:
            row = self.conn.execute(
                "SELECT MAX(ts) FROM kline_min WHERE wind_code=? AND freq=?",
                (code, freq),
            ).fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row and row[0] else None

    def codes(self, freq: str = FREQ_5M) -> list[str]:
        try:
            rows = self.conn.execute(
                "SELECT DISTINCT wind_code FROM kline_min WHERE freq=? ORDER BY wind_code",
                (freq,),
            ).fetchall()
        except sqlite3.Error:
            return []
        return [r[0] for r in rows]

    def count(self, freq: Optional[str] = None) -> int:
        sql = "SELECT COUNT(*) FROM kline_min"
        params: tuple[Any, ...] = ()
        if freq:
            sql += " WHERE freq=?"
            params = (freq,)
        try:
            return int(self.conn.execute(sql, params).fetchone()[0])
        except sqlite3.Error:
            return 0

    def close(self) -> None:
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def __enter__(self) -> "MinuteStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _f(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result
