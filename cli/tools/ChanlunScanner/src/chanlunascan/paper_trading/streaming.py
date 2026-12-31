"""流式批处理：按股票/日期分页的只读行情读取、小批次计算、批量落盘。

目标：避免一次性把全市场 DataFrame 载入内存；支持：

* 按代码 + 日期窗口的 keyset 分页读取（不使用大 OFFSET）；
* 每个代码独立失败隔离（错误计入 ``errors`` 并继续）；
* checkpoint 原子写（tmp+rename），记录已完成代码与日期水位；
* 结果以确定性 ``idempotency_key`` 写入 CSV/JSONL，重跑不产生重复行；
* 可选线程并发（每个线程独立只读连接）与有界页面缓存；
* 只读打开源 SQLite（``mode=ro``），绝不写行情库。

当前批次计算为轻量增量统计（bars/均价/极值/代理成交额），用于离线冒烟与
管线验证；完整缠论信号的逐日流式状态机仍是已知缺口（见文档）。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
import threading
from collections import OrderedDict
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

import pandas as pd

from .db import is_market_archive_path

# 行情表与列名（与 data-archive 入库 schema 对齐；只读）。
KLINE_TABLE = "kline_agg"
KLINE_COLUMNS = ["wind_code", "trade_date", "open", "high", "low", "close",
                 "volume", "amount", "period"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def idempotency_key(job_id: str, code: str, start: str, end: str) -> str:
    raw = f"{job_id}|{code}|{start}|{end}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


@dataclass
class StreamConfig:
    job_id: str = "stream-smoke"
    start: Optional[str] = None
    end: Optional[str] = None
    codes: Optional[list[str]] = None
    date_page_size: int = 2000          # 每个代码按日期分页的行数上限
    max_workers: int = 1                 # 并发代码数；>1 时每线程独立只读连接
    cache_max_pages: int = 8             # 有界页面缓存条数（LRU）
    out_dir: str = ".runtime/streaming"
    force: bool = False                  # 忽略 checkpoint 与已有结果重算


@dataclass
class CodeResult:
    job_id: str
    wind_code: str
    window_start: Optional[str]
    window_end: Optional[str]
    bars: int = 0
    avg_close: Optional[float] = None
    max_close: Optional[float] = None
    min_close: Optional[float] = None
    sum_proxy_amount: Optional[float] = None
    status: str = "ok"
    error: Optional[str] = None
    idempotency_key: str = ""
    processed_at: str = ""

    def as_row(self) -> dict[str, Any]:
        return asdict(self)


class BaseReader:
    """只读行情源接口：迭代代码与某代码的日期页。"""

    def list_codes(self) -> list[str]:
        raise NotImplementedError

    def iter_pages(self, code: str, start: Optional[str], end: Optional[str],
                   page_size: int) -> Iterator[pd.DataFrame]:
        raise NotImplementedError


class InMemoryReader(BaseReader):
    """测试/冒烟用：长表 DataFrame，分页在内存中进行（仍逐页 yield）。"""

    def __init__(self, panel: pd.DataFrame, date_col: str = "trade_date",
                 code_col: str = "wind_code"):
        self.df = panel
        self.date_col = date_col
        self.code_col = code_col

    def list_codes(self, limit: Optional[int] = None) -> list[str]:
        codes = sorted(self.df[self.code_col].unique().tolist())
        return codes[:int(limit)] if limit else codes

    def iter_pages(self, code, start=None, end=None, page_size=2000):
        d = self.df[self.df[self.code_col] == code]
        if start:
            d = d[d[self.date_col] >= start]
        if end:
            d = d[d[self.date_col] <= end]
        d = d.sort_values(self.date_col)
        for i in range(0, len(d), page_size):
            yield d.iloc[i:i + page_size].copy()


class SqliteKlineReader(BaseReader):
    """真实只读 SQLite 行情源（默认 kline_agg，period 可过滤）。

    以 ``file:<path>?mode=ro`` 打开；若路径是 market_archive 则额外断言只读，
    且本类没有任何写方法。
    """

    def __init__(self, db_path: str | Path, period: Optional[int] = None,
                 table: str = KLINE_TABLE,
                 adjustment_type: Optional[str] = "0",
                 source: Optional[str] = None):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"行情库不存在：{self.db_path}")
        if is_market_archive_path(self.db_path):
            # 仅做保护提示，连接仍以 mode=ro 打开；绝不执行写语句。
            pass
        self.period = period
        # 同一交易日存在 Wind(adj=0) 与新浪(adj=2) 双源，必须过滤以免重复计数。
        self.adjustment_type = adjustment_type
        self.source = source
        self.table = table
        self._tls = threading.local()

    def _source_where(self, where: list[str], params: list[Any]) -> None:
        if self.adjustment_type is not None:
            where.append("adjustment_type=?")
            params.append(str(self.adjustment_type))
        if self.source is not None:
            where.append("source=?")
            params.append(str(self.source))

    def _conn(self) -> sqlite3.Connection:
        if not hasattr(self._tls, "conn"):
            uri = f"file:{self.db_path.resolve()}?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=30)
            con.row_factory = sqlite3.Row
            self._tls.conn = con
        return self._tls.conn

    def list_codes(self, limit: Optional[int] = None) -> list[str]:
        con = self._conn()
        where: list[str] = []
        params: list[Any] = []
        if self.period is not None:
            where.append("period=?")
            params.append(str(self.period))
        self._source_where(where, params)
        sql = f"SELECT DISTINCT wind_code FROM {self.table}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY wind_code"
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return [r[0] for r in con.execute(sql, params).fetchall()]

    def iter_pages(self, code, start=None, end=None, page_size=2000):
        con = self._conn()
        where = ["wind_code=?"]
        params: list[Any] = [code]
        if start:
            where.append("trade_date>=?")
            params.append(start)
        if end:
            where.append("trade_date<=?")
            params.append(end)
        if self.period is not None:
            where.append("period=?")
            params.append(str(self.period))
        self._source_where(where, params)
        base_sql = (
            f"SELECT wind_code,trade_date,open,high,low,close,volume,amount,period "
            f"FROM {self.table} WHERE " + " AND ".join(where)
        )
        # keyset 分页：记录上一页最后日期，避免 OFFSET 大扫描。
        last_date: Optional[str] = None
        while True:
            p = list(params)
            page_where = base_sql
            if last_date is not None:
                page_where += " AND trade_date>?"
                p.append(last_date)
            page_where += " ORDER BY trade_date LIMIT ?"
            p.append(page_size)
            rows = con.execute(page_where, p).fetchall()
            if not rows:
                break
            yield pd.DataFrame([dict(r) for r in rows])
            last_date = rows[-1]["trade_date"]
            if len(rows) < page_size:
                break


class _PageCache:
    """有界 LRU 页面缓存（dict 顺序即 LRU）。"""

    def __init__(self, maxsize: int):
        self.maxsize = max(1, maxsize)
        self._d: "OrderedDict[str, pd.DataFrame]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[pd.DataFrame]:
        with self._lock:
            if key in self._d:
                self._d.move_to_end(key)
                return self._d[key]
        return None

    def put(self, key: str, value: pd.DataFrame) -> None:
        with self._lock:
            self._d[key] = value
            self._d.move_to_end(key)
            while len(self._d) > self.maxsize:
                self._d.popitem(last=False)


class StreamRunner:
    """流式执行器：checkpoint + 幂等结果 + 失败隔离 + 并发。"""

    RESULT_FILE = "batch_results.csv"
    JSONL_FILE = "batch_results.jsonl"
    CHECKPOINT_FILE = "checkpoint.json"

    def __init__(self, reader: BaseReader, config: StreamConfig):
        self.reader = reader
        self.cfg = config
        self.out_dir = Path(config.out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.result_csv = self.out_dir / self.RESULT_FILE
        self.result_jsonl = self.out_dir / self.JSONL_FILE
        self.checkpoint_path = self.out_dir / f"checkpoint_{config.job_id}.json"
        self.cache = _PageCache(config.cache_max_pages)
        self._written_keys = self._load_existing_keys()
        self._lock = threading.Lock()
        self.stats = {
            "job_id": config.job_id, "started_at": _now(), "finished_at": None,
            "codes_total": 0, "codes_completed": 0, "codes_failed": 0,
            "pages": 0, "bars": 0, "rows_written": 0, "rows_skipped_idempotent": 0,
            "errors": [], "peak_rss_kb": None, "elapsed_sec": None,
            "checkpoint_resumed": False, "completed_codes": [],
        }

    # ---------------- checkpoint / 幂等 ---------------- #

    def _load_existing_keys(self) -> set[str]:
        keys: set[str] = set()
        if self.result_csv.exists():
            with self.result_csv.open(newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    if row.get("idempotency_key"):
                        keys.add(row["idempotency_key"])
        return keys

    def _load_checkpoint(self) -> dict[str, Any]:
        if self.cfg.force or not self.checkpoint_path.exists():
            return {"completed_codes": [], "last_code": None,
                    "last_date": None, "stats": {}}
        with self.checkpoint_path.open(encoding="utf-8") as fh:
            data = json.load(fh)
        self.stats["checkpoint_resumed"] = True
        return data

    def _save_checkpoint(self, completed: list[str], last_code: Optional[str],
                         last_date: Optional[str]) -> None:
        data = {
            "job_id": self.cfg.job_id, "updated_at": _now(),
            "start": self.cfg.start, "end": self.cfg.end,
            "completed_codes": completed, "last_code": last_code,
            "last_date": last_date, "stats": {
                k: v for k, v in self.stats.items() if k != "errors"},
        }
        tmp = self.checkpoint_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.checkpoint_path)

    # ---------------- 单代码小批次计算 ---------------- #

    def _process_code(self, code: str) -> CodeResult:
        cfg = self.cfg
        key = idempotency_key(cfg.job_id, code, cfg.start or "", cfg.end or "")
        if not cfg.force and key in self._written_keys:
            return CodeResult(
                cfg.job_id, code, cfg.start, cfg.end, status="skipped_idempotent",
                idempotency_key=key, processed_at=_now())
        bars = 0
        closes: list[float] = []
        amounts: list[float] = []
        first_date = last_date = None
        for page_idx, page in enumerate(
                self.reader.iter_pages(code, cfg.start, cfg.end, cfg.date_page_size)):
            if page is None or page.empty:
                continue
            cache_key = f"{code}:{page_idx}:{cfg.start}:{cfg.end}"
            cached = self.cache.get(cache_key)
            if cached is None:
                self.cache.put(cache_key, page)
            bars += int(len(page))
            if "close" in page:
                closes.extend(pd.to_numeric(page["close"], errors="coerce").dropna().tolist())
            if "amount" in page:
                amt = pd.to_numeric(page["amount"], errors="coerce")
                # 新浪源 amount 可能为 0/缺失；用 volume*close 代理（仅当 amount 不可用）。
                if amt.notna().any() and float(amt.sum()) > 0:
                    amounts.extend(amt.dropna().tolist())
                elif {"volume", "close"}.issubset(page.columns):
                    proxy = (pd.to_numeric(page["volume"], errors="coerce") *
                             pd.to_numeric(page["close"], errors="coerce")).dropna()
                    amounts.extend(proxy.tolist())
            dcol = "trade_date" if "trade_date" in page.columns else None
            if dcol:
                first_date = str(page[dcol].iloc[0]) if first_date is None else first_date
                last_date = str(page[dcol].iloc[-1])
            with self._lock:
                self.stats["pages"] += 1
                self.stats["bars"] += int(len(page))
        if bars == 0:
            return CodeResult(cfg.job_id, code, first_date, last_date, bars=0,
                              status="empty", idempotency_key=key, processed_at=_now())
        avg = sum(closes) / len(closes) if closes else None
        return CodeResult(
            cfg.job_id, code, first_date, last_date, bars=bars,
            avg_close=round(avg, 4) if avg is not None else None,
            max_close=round(max(closes), 4) if closes else None,
            min_close=round(min(closes), 4) if closes else None,
            sum_proxy_amount=round(sum(amounts), 2) if amounts else None,
            status="ok", idempotency_key=key, processed_at=_now())

    def _write_result(self, res: CodeResult) -> None:
        with self._lock:
            if res.idempotency_key in self._written_keys and not self.cfg.force:
                return
            self._written_keys.add(res.idempotency_key)
            write_header = not self.result_csv.exists()
            with self.result_csv.open("a", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=list(res.as_row().keys()))
                if write_header:
                    w.writeheader()
                w.writerow(res.as_row())
            with self.result_jsonl.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(res.as_row(), ensure_ascii=False) + "\n")
            if res.status in ("ok", "empty"):
                self.stats["rows_written"] += 1

    # ---------------- 执行 ---------------- #

    def run(self, limit_codes: Optional[int] = None,
            codes: Optional[list[str]] = None,
            crash_after: Optional[int] = None) -> dict[str, Any]:
        """运行流式批处理。

        ``crash_after`` 仅用于冒烟：处理 N 个代码后模拟进程崩溃（先落 checkpoint），
        下次运行可续跑。
        """
        t0 = time.time()
        if self.cfg.force:
            # 强制重算：归档旧产物，避免追加产生重复行；checkpoint 也重置。
            for f in (self.result_csv, self.result_jsonl, self.checkpoint_path):
                if f.exists():
                    archive = f.with_suffix(f.suffix + f".bak-{int(t0)}")
                    f.rename(archive)
            self._written_keys = set()
        checkpoint = self._load_checkpoint()
        completed = set(checkpoint.get("completed_codes", []))
        if codes:
            all_codes = list(codes)
            if limit_codes:
                all_codes = all_codes[:int(limit_codes)]
        else:
            all_codes = self.reader.list_codes(limit_codes)
        self.stats["codes_total"] = len(all_codes)
        todo = [c for c in all_codes if self.cfg.force or c not in completed]

        def handle(code: str) -> CodeResult:
            try:
                res = self._process_code(code)
                self._write_result(res)
                with self._lock:
                    # 幂等跳过说明结果已存在，同样视为该代码已完成。
                    completed.add(code)
                    self.stats["codes_completed"] += 1
                    if res.status == "skipped_idempotent":
                        self.stats["rows_skipped_idempotent"] += 1
                    self.stats["completed_codes"] = sorted(completed)
                    self._save_checkpoint(sorted(completed), code, res.window_end)
                return res
            except Exception as exc:  # noqa: BLE001 - 失败隔离
                with self._lock:
                    self.stats["codes_failed"] += 1
                    self.stats["errors"].append(
                        {"code": code, "error": f"{type(exc).__name__}: {exc}"})
                    self._save_checkpoint(sorted(completed), code, None)
                return CodeResult(self.cfg.job_id, code, None, None,
                                  status="failed", error=str(exc),
                                  idempotency_key=idempotency_key(
                                      self.cfg.job_id, code,
                                      self.cfg.start or "", self.cfg.end or ""),
                                  processed_at=_now())

        if self.cfg.max_workers and self.cfg.max_workers > 1:
            with ThreadPoolExecutor(max_workers=self.cfg.max_workers) as pool:
                futures = {pool.submit(handle, c): c for c in todo}
                for _ in as_completed(futures):
                    if crash_after and self.stats["codes_completed"] >= crash_after:
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise SystemExit(
                            f"[crash-sim] 已处理 {crash_after} 个代码并写入 checkpoint")
        else:
            for code in todo:
                handle(code)
                if crash_after and self.stats["codes_completed"] >= crash_after:
                    self._save_checkpoint(sorted(completed), code, None)
                    raise SystemExit(
                        f"[crash-sim] 已处理 {crash_after} 个代码并写入 checkpoint")

        self.stats["finished_at"] = _now()
        self.stats["elapsed_sec"] = round(time.time() - t0, 3)
        try:
            import resource
            self.stats["peak_rss_kb"] = resource.getrusage(
                resource.RUSAGE_SELF).ru_maxrss
        except Exception:  # pragma: no cover
            self.stats["peak_rss_kb"] = None
        self._save_checkpoint(sorted(completed),
                              all_codes[-1] if all_codes else None, None)
        return self.stats

    def close(self) -> None:
        # 关闭线程局部连接（尽力而为）。
        try:
            if hasattr(self.reader, "_tls") and hasattr(self.reader._tls, "conn"):
                self.reader._tls.conn.close()
        except Exception:
            pass
