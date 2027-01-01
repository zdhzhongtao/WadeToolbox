"""数据新鲜度与覆盖质量报告（只读、离线、不补造数据）。

设计原则（与 ``docs/strategy-backtest/DATA_AND_REPRODUCTION.md`` 对齐）：

- 所有结论来自对行情库的只读查询（``mode=ro``）与本地状态文件；
  数据库不可读、表缺失、分钟为空时显式给出 ``unavailable`` / ``partial``
  与机器可读原因码，**绝不补造 K 线或分钟 bar**。
- “最新日 K 早于全市场最新日”的代码只能标记为
  ``suspension_or_delist_or_fetch_failed_unconfirmed``：当前库没有
  公司事件/停牌日历，三类原因无法区分，报告中必须保留这一限制。
- Wind 额度状态优先读账户侧状态文件（``wind_fetch_state.json``）与
  可选的额度清单；没有凭据/清单时为 ``unknown``，不臆测额度已恢复。
- 输出纯 JSON 可序列化 dict，供夜间任务、CLI 与通知 manifest 复用。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .calendar import is_trading_day
from .quality import freshness_status
from .master_data import classify_lagging_codes, load_master_events

#: 整体状态。
STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_UNAVAILABLE = "unavailable"

#: 组件状态。
COMP_OK = "ok"
COMP_PARTIAL = "partial"
COMP_UNAVAILABLE = "unavailable"
COMP_UNKNOWN = "unknown"

#: 日 K 周期标识（kline_agg.period）。
DAILY_PERIOD = "10"
#: 完整 5m 交易日的标准槽位数（半日市需交易所日历，当前无法识别）。
EXPECTED_5M_SLOTS = 48

_MAX_SAMPLE = 20


def _today_str(today: Optional[str]) -> str:
    return today or dt.date.today().isoformat()


def _unavailable_component(reason: str, code: str, message: str,
                           **extra: Any) -> dict[str, Any]:
    component: dict[str, Any] = {
        "status": COMP_UNAVAILABLE,
        "reason": reason,
        "reasons": [{
            "code": code, "severity": "error", "message": message,
        }],
    }
    component.update(extra)
    return component


def _connect_readonly(db_path: Path) -> Optional[sqlite3.Connection]:
    try:
        conn = sqlite3.connect(
            f"file:{db_path}?mode=ro", uri=True, timeout=30
        )
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn
    except sqlite3.Error:
        return None


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _sha256_file(path: Path) -> Optional[str]:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _add_reason(reasons: list[dict[str, Any]], code: str, severity: str,
                message: str, **extra: Any) -> None:
    item = {"code": code, "severity": severity, "message": message}
    item.update(extra)
    reasons.append(item)


# --------------------------------------------------------------------------- #
# 交易日历
# --------------------------------------------------------------------------- #

def calendar_report(
    today: str,
    holidays: Optional[set[str]] = None,
    workdays: Optional[set[str]] = None,
) -> dict[str, Any]:
    """当日是否为交易日（周末/节假日/调休补班口径见 :mod:`data.calendar`）。"""
    trading = is_trading_day(today, holidays or set(), True, workdays or set())
    return {
        "date": today,
        "is_trading_day": bool(trading),
        "calendar_source": "config_holidays_only",
        "note": (
            "节假日来自配置；未配置时周末以外的日期均按交易日处理，"
            "不内置未经核实的交易所日历"
        ),
    }


# --------------------------------------------------------------------------- #
# 日 K 覆盖
# --------------------------------------------------------------------------- #

def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _daily_value_quality(
    conn: sqlite3.Connection, period: str = DAILY_PERIOD
) -> dict[str, Any]:
    """检查可由 OHLC 规则直接判定的脏数据与自然键重复。

    这里不尝试推断停牌/退市/抓取失败；那些需要公司行动或停牌日历。
    不同复权口径（``adjustment_type``）和来源的同日期行属于预期多版本，
    因此重复检查必须把复权类型纳入自然键。
    """
    result: dict[str, Any] = {
        "status": COMP_OK,
        "invalid_ohlc_count": 0,
        "invalid_ohlc_sample": [],
        "duplicate_natural_key_groups": 0,
        "duplicate_natural_key_rows": 0,
        "duplicate_natural_key_sample": [],
        "error": None,
    }
    columns = _table_columns(conn, "kline_agg")
    core = ("open", "high", "low", "close")
    if not all(col in columns for col in core):
        result["status"] = COMP_UNAVAILABLE
        result["error"] = "kline_agg 缺少 OHLC 列，无法执行数值质量检查"
        return result

    bad_ohlc = [
        "(open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL"
        " OR open <= 0 OR high <= 0 OR low <= 0 OR close <= 0"
        " OR high < low OR high < open OR high < close"
        " OR low > open OR low > close)"
    ]
    for col in ("volume", "amount"):
        if col in columns:
            bad_ohlc.append(f"{col} < 0")
    where = "period = ? AND (" + " OR ".join(bad_ohlc) + ")"
    params: list[Any] = [period]

    sample_cols = [
        col for col in ("wind_code", "trade_date", "open", "high", "low", "close",
                        "volume", "amount", "source", "adjustment_type")
        if col in columns
    ]
    try:
        result["invalid_ohlc_count"] = int(conn.execute(
            f"SELECT COUNT(*) FROM kline_agg WHERE {where}", params
        ).fetchone()[0])
        sample_rows = conn.execute(
            f"SELECT {', '.join(sample_cols)} FROM kline_agg WHERE {where} LIMIT ?",
            [*params, _MAX_SAMPLE],
        ).fetchall()
        result["invalid_ohlc_sample"] = [
            dict(zip(sample_cols, row)) for row in sample_rows
        ]

        group_cols = [
            col for col in (
                "wind_code", "trade_date", "period", "source", "adjustment_type",
            )
            if col in columns
        ]
        group_sql = ", ".join(group_cols)
        dup_row = conn.execute(
            f"""
            SELECT COUNT(*), COALESCE(SUM(c - 1), 0)
            FROM (
                SELECT {group_sql}, COUNT(*) AS c
                FROM kline_agg
                WHERE period = ?
                GROUP BY {group_sql}
                HAVING COUNT(*) > 1
            )
            """,
            (period,),
        ).fetchone()
        result["duplicate_natural_key_groups"] = int(dup_row[0] or 0)
        result["duplicate_natural_key_rows"] = int(dup_row[1] or 0)

        dup_sample = conn.execute(
            f"""
            SELECT {group_sql}, COUNT(*) AS row_count
            FROM kline_agg
            WHERE period = ?
            GROUP BY {group_sql}
            HAVING COUNT(*) > 1
            ORDER BY row_count DESC, wind_code, trade_date
            LIMIT ?
            """,
            (period, _MAX_SAMPLE),
        ).fetchall()
        result["duplicate_natural_key_sample"] = [
            dict(zip([*group_cols, "row_count"], row)) for row in dup_sample
        ]
    except sqlite3.Error as exc:
        result["status"] = COMP_PARTIAL
        result["error"] = f"日K数值质量检查失败: {exc}"
    return result


def _daily_coverage(conn: sqlite3.Connection, today: str,
                    holidays: Optional[set[str]],
                    workdays: Optional[set[str]]) -> dict[str, Any]:
    component: dict[str, Any] = {
        "status": COMP_UNAVAILABLE,
        "period": DAILY_PERIOD,
        "total_rows": 0,
        "distinct_codes": 0,
        "date_min": None,
        "date_max": None,
        "market_trading_dates": 0,
        "sources": {},
        "lagging_codes": [],
        "lagging_count": 0,
        "short_history_codes": [],
        "short_history_count": 0,
        "universe_codes_without_daily": [],
        "universe_total": 0,
        "invalid_ohlc_count": 0,
        "invalid_ohlc_sample": [],
        "duplicate_natural_key_groups": 0,
        "duplicate_natural_key_rows": 0,
        "duplicate_natural_key_sample": [],
        "value_quality": None,
        "freshness": None,
        "reasons": [],
    }
    if not _table_exists(conn, "kline_agg"):
        component["reason"] = "kline_agg 表不存在"
        return component

    try:
        source_rows = conn.execute(
            """
            SELECT source, COUNT(*), COUNT(DISTINCT wind_code),
                   MIN(trade_date), MAX(trade_date)
            FROM kline_agg
            WHERE period=?
            GROUP BY source
            """,
            (DAILY_PERIOD,),
        ).fetchall()
    except sqlite3.Error as exc:
        component["reason"] = f"日K来源统计失败: {exc}"
        return component

    sources: dict[str, dict[str, Any]] = {}
    total_rows = 0
    date_min = None
    date_max = None
    for source, rows, codes, dmin, dmax in source_rows:
        sources[str(source or "unknown")] = {
            "rows": int(rows),
            "distinct_codes": int(codes),
            "date_min": dmin,
            "date_max": dmax,
        }
        total_rows += int(rows)
        if dmin and (date_min is None or dmin < date_min):
            date_min = dmin
        if dmax and (date_max is None or dmax > date_max):
            date_max = dmax

    if total_rows == 0 or date_max is None:
        component["reason"] = "kline_agg 无 period=10 日K行"
        component["sources"] = sources
        component["total_rows"] = 0
        return component

    try:
        market_dates = conn.execute(
            "SELECT COUNT(DISTINCT trade_date) FROM kline_agg WHERE period=?",
            (DAILY_PERIOD,),
        ).fetchone()[0]
        code_rows = conn.execute(
            """
            SELECT wind_code, COUNT(*), COUNT(DISTINCT trade_date),
                   MIN(trade_date), MAX(trade_date)
            FROM kline_agg
            WHERE period=?
            GROUP BY wind_code
            """,
            (DAILY_PERIOD,),
        ).fetchall()
    except sqlite3.Error as exc:
        component["reason"] = f"日K个股覆盖统计失败: {exc}"
        component["sources"] = sources
        component["total_rows"] = total_rows
        component["date_min"] = date_min
        component["date_max"] = date_max
        return component

    lagging: list[dict[str, Any]] = []
    short_history: list[dict[str, Any]] = []
    for code, rows, distinct_dates, dmin, dmax in code_rows:
        if dmax and dmax < date_max:
            lagging.append({
                "code": code,
                "latest_date": dmax,
                "rows": int(rows),
                "missing_to_market_date": (
                    (dt.date.fromisoformat(date_max) - dt.date.fromisoformat(dmax)).days
                ),
                "status_proxy": "suspension_or_delist_or_fetch_failed_unconfirmed",
                "note": "无公司事件/停牌日历，停牌、退市、抓取失败三类原因不可区分",
            })
        if market_dates and int(distinct_dates) < int(market_dates):
            short_history.append({
                "code": code,
                "distinct_dates": int(distinct_dates),
                "market_dates": int(market_dates),
                "missing_session_count_proxy": int(market_dates) - int(distinct_dates),
                "latest_date": dmax,
                "status_proxy": "missing_sessions_or_suspended_unconfirmed",
            })

    lagging.sort(key=lambda x: (-x["missing_to_market_date"], x["code"]))
    short_history.sort(
        key=lambda x: (-x["missing_session_count_proxy"], x["code"])
    )
    value_quality = _daily_value_quality(conn, DAILY_PERIOD)

    universe_total = 0
    missing_universe: list[str] = []
    if _table_exists(conn, "stock_master"):
        try:
            universe_total = int(conn.execute(
                "SELECT COUNT(*) FROM stock_master"
            ).fetchone()[0])
            have_codes = {row[0] for row in code_rows}
            master_rows = conn.execute(
                "SELECT wind_code FROM stock_master"
            ).fetchall()
            missing_universe = [
                code for (code,) in master_rows if code not in have_codes
            ]
            missing_universe.sort()
        except sqlite3.Error:
            universe_total = 0

    freshness = freshness_status(
        date_max, today, set(holidays or set())
    )

    component.update({
        "status": COMP_OK,
        "total_rows": total_rows,
        "distinct_codes": len(code_rows),
        "date_min": date_min,
        "date_max": date_max,
        "market_trading_dates": int(market_dates),
        "sources": sources,
        "lagging_codes": lagging[:_MAX_SAMPLE],
        "lagging_count": len(lagging),
        "short_history_codes": short_history[:_MAX_SAMPLE],
        "short_history_count": len(short_history),
        "universe_codes_without_daily": missing_universe[:_MAX_SAMPLE],
        "universe_codes_without_daily_count": len(missing_universe),
        "universe_total": universe_total,
        "invalid_ohlc_count": value_quality.get("invalid_ohlc_count", 0),
        "invalid_ohlc_sample": value_quality.get("invalid_ohlc_sample", []),
        "duplicate_natural_key_groups": value_quality.get(
            "duplicate_natural_key_groups", 0
        ),
        "duplicate_natural_key_rows": value_quality.get(
            "duplicate_natural_key_rows", 0
        ),
        "duplicate_natural_key_sample": value_quality.get(
            "duplicate_natural_key_sample", []
        ),
        "value_quality": value_quality,
        "freshness": freshness,
    })

    if freshness.get("is_stale"):
        _add_reason(
            component["reasons"], "daily_stale_workday_gap", "warning",
            freshness.get("note", "最新日K存在工作日缺口"),
            latest_date=date_max, age_calendar_days=freshness.get("age_calendar_days"),
        )
    if lagging:
        _add_reason(
            component["reasons"], "daily_lagging_codes", "warning",
            f"{len(lagging)} 只代码最新日K早于全市场最新日 {date_max}；"
            "停牌/退市/抓取失败待确认，不补造行情",
            count=len(lagging), sample=lagging[:5],
        )
    if short_history:
        _add_reason(
            component["reasons"], "daily_missing_sessions_proxy", "info",
            f"{len(short_history)} 只代码的覆盖交易日少于全市场交易日；"
            "可能为停牌、次新或抓取缺口，需公司事件/停牌日历才能定性",
            count=len(short_history), sample=short_history[:5],
        )
    if missing_universe:
        _add_reason(
            component["reasons"], "daily_universe_without_kline", "warning",
            f"{len(missing_universe)} 只 stock_master 代码没有日K行",
            count=len(missing_universe), sample=missing_universe[:5],
        )
    if value_quality.get("invalid_ohlc_count"):
        _add_reason(
            component["reasons"], "daily_invalid_ohlc", "warning",
            f"{value_quality['invalid_ohlc_count']} 行日K OHLC/成交量字段缺失、非正或高低价关系异常；"
            "原始数据保留，不自动修正或删除",
            count=value_quality["invalid_ohlc_count"],
            sample=value_quality.get("invalid_ohlc_sample", [])[:5],
        )
    if value_quality.get("duplicate_natural_key_groups"):
        _add_reason(
            component["reasons"], "daily_duplicate_natural_key", "warning",
            f"{value_quality['duplicate_natural_key_groups']} 个日K自然键存在重复行；"
            "若来源/复权口径不同则属于预期多版本，需结合 source/adjustment_type 判定",
            count=value_quality["duplicate_natural_key_groups"],
            duplicate_rows=value_quality.get("duplicate_natural_key_rows", 0),
            sample=value_quality.get("duplicate_natural_key_sample", [])[:5],
        )
    if value_quality.get("status") == COMP_PARTIAL and value_quality.get("error"):
        _add_reason(
            component["reasons"], "daily_value_quality_check_failed", "warning",
            value_quality["error"],
        )
    return component


# --------------------------------------------------------------------------- #
# 分钟覆盖
# --------------------------------------------------------------------------- #

def _minute_coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    component: dict[str, Any] = {
        "status": COMP_UNAVAILABLE,
        "kline_min_table_exists": False,
        "legacy_minute_kline_rows": 0,
        "by_freq": {},
        "five_m_rows": 0,
        "five_m_codes": 0,
        "five_m_latest_ts": None,
        "incomplete_slot_dates": [],
        "incomplete_slot_date_count": 0,
        "reasons": [],
    }
    if _table_exists(conn, "minute_kline"):
        try:
            component["legacy_minute_kline_rows"] = int(conn.execute(
                "SELECT COUNT(*) FROM minute_kline"
            ).fetchone()[0])
        except sqlite3.Error:
            pass

    if not _table_exists(conn, "kline_min"):
        component["reason"] = "kline_min 表不存在；分钟数据未导入"
        _add_reason(
            component["reasons"], "minute_unavailable", "warning",
            "分钟库 kline_min 不存在，分钟级别信号不可用（不补造 bar）",
        )
        return component

    component["kline_min_table_exists"] = True
    try:
        freq_rows = conn.execute(
            """
            SELECT freq, COUNT(*), COUNT(DISTINCT wind_code), MAX(ts)
            FROM kline_min GROUP BY freq
            """
        ).fetchall()
    except sqlite3.Error as exc:
        component["reason"] = f"分钟统计失败: {exc}"
        _add_reason(component["reasons"], "minute_unavailable", "warning",
                    f"分钟表查询失败: {exc}")
        return component

    by_freq: dict[str, dict[str, Any]] = {}
    for freq, rows, codes, latest in freq_rows:
        by_freq[str(freq)] = {
            "rows": int(rows),
            "distinct_codes": int(codes),
            "latest_ts": latest,
        }
    component["by_freq"] = by_freq

    five = by_freq.get("5m")
    if not five or five["rows"] == 0:
        component["status"] = COMP_UNAVAILABLE
        component["reason"] = "kline_min 中没有 5m 原始 bar"
        _add_reason(
            component["reasons"], "minute_empty", "warning",
            "5m 分钟 bar 为空（Wind 月度额度耗尽或尚未导入）；"
            "分钟聚合与分钟信号降级为不可用，不声称分钟信号已就绪",
        )
        return component

    component["five_m_rows"] = five["rows"]
    component["five_m_codes"] = five["distinct_codes"]
    component["five_m_latest_ts"] = five["latest_ts"]

    try:
        incomplete = conn.execute(
            """
            SELECT wind_code, trade_date, COUNT(*) AS slots
            FROM kline_min
            WHERE freq='5m'
            GROUP BY wind_code, trade_date
            HAVING COUNT(*) < ?
            ORDER BY slots ASC, wind_code
            LIMIT ?
            """,
            (EXPECTED_5M_SLOTS, _MAX_SAMPLE),
        ).fetchall()
        total_incomplete = conn.execute(
            """
            SELECT COUNT(*) FROM (
                SELECT 1 FROM kline_min
                WHERE freq='5m'
                GROUP BY wind_code, trade_date
                HAVING COUNT(*) < ?
            )
            """,
            (EXPECTED_5M_SLOTS,),
        ).fetchone()[0]
    except sqlite3.Error:
        incomplete, total_incomplete = [], 0

    component["incomplete_slot_dates"] = [
        {"code": code, "trade_date": day, "slots": int(slots),
         "expected_slots": EXPECTED_5M_SLOTS,
         "note": "槽位少于完整交易日；半日市/停牌/缺 bar 均可能，"
                 "无半日市日历前仅作代理标记"}
        for code, day, slots in incomplete
    ]
    component["incomplete_slot_date_count"] = int(total_incomplete)

    component["status"] = COMP_OK
    if component["incomplete_slot_date_count"]:
        _add_reason(
            component["reasons"], "minute_incomplete_slots", "info",
            f"{component['incomplete_slot_date_count']} 个 代码-日期 的 5m 槽位"
            "少于 48（可能为半日市、停牌或缺 bar）",
            count=component["incomplete_slot_date_count"],
            sample=component["incomplete_slot_dates"][:5],
        )
    return component


# --------------------------------------------------------------------------- #
# 入库批次 / 错误
# --------------------------------------------------------------------------- #

def _ingest_coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    component: dict[str, Any] = {
        "status": COMP_UNKNOWN,
        "latest_batch": None,
        "recent_batches": [],
        "ingest_error_total": 0,
        "errors_by_retry_status": {},
        "errors_by_type": {},
        "reasons": [],
    }
    if not _table_exists(conn, "ingest_batch"):
        component["reason"] = "ingest_batch 表不存在"
        return component

    try:
        rows = conn.execute(
            """
            SELECT batch_id, source, scope_desc, started_at, finished_at,
                   status, total_count, success_count, failed_count, note
            FROM ingest_batch
            ORDER BY started_at DESC
            LIMIT 5
            """
        ).fetchall()
    except sqlite3.Error as exc:
        component["reason"] = f"批次查询失败: {exc}"
        return component

    batches = [
        {
            "batch_id": r[0], "source": r[1], "scope_desc": r[2],
            "started_at": r[3], "finished_at": r[4], "status": r[5],
            "total_count": r[6], "success_count": r[7],
            "failed_count": r[8], "note": r[9],
        }
        for r in rows
    ]
    component["recent_batches"] = batches
    if not batches:
        component["status"] = COMP_UNKNOWN
        component["reason"] = "无 ingest_batch 记录"
        return component

    latest = batches[0]
    component["latest_batch"] = latest
    status = str(latest.get("status") or "").lower()
    if status == "success":
        component["status"] = COMP_OK
    elif status in ("partial", "running"):
        component["status"] = COMP_PARTIAL
    elif status == "failed":
        component["status"] = COMP_PARTIAL
    else:
        component["status"] = COMP_UNKNOWN

    if status == "failed":
        _add_reason(
            component["reasons"], "ingest_batch_failed", "error",
            f"最近入库批次 {latest['batch_id']} 状态 failed："
            f"{latest.get('note') or '见批次记录'}",
            batch_id=latest["batch_id"],
        )
    elif status == "partial" or (latest.get("failed_count") or 0) > 0:
        _add_reason(
            component["reasons"], "ingest_batch_partial", "warning",
            f"最近入库批次 {latest['batch_id']} 状态 {latest['status']}，"
            f"失败 {latest.get('failed_count')} 只",
            batch_id=latest["batch_id"],
        )
    elif status == "running":
        _add_reason(
            component["reasons"], "ingest_batch_running", "warning",
            f"最近入库批次 {latest['batch_id']} 仍为 running；"
            "若长时间未结束需检查是否为僵尸批次（本报告不自动改库）",
            batch_id=latest["batch_id"],
        )

    if _table_exists(conn, "ingest_error"):
        try:
            retry_rows = conn.execute(
                "SELECT retry_status, COUNT(*) FROM ingest_error GROUP BY retry_status"
            ).fetchall()
            type_rows = conn.execute(
                "SELECT error_type, COUNT(*) FROM ingest_error GROUP BY error_type"
            ).fetchall()
            total = sum(int(c) for _, c in retry_rows)
            component["ingest_error_total"] = total
            component["errors_by_retry_status"] = {
                str(k): int(v) for k, v in retry_rows
            }
            component["errors_by_type"] = {
                str(k): int(v) for k, v in type_rows
            }
            pending = component["errors_by_retry_status"].get("pending", 0)
            if pending:
                _add_reason(
                    component["reasons"], "ingest_errors_pending", "warning",
                    f"{pending} 条 ingest_error 尚未重试/解决",
                    count=pending,
                )
        except sqlite3.Error:
            pass
    return component


# --------------------------------------------------------------------------- #
# Wind 额度/抓取状态
# --------------------------------------------------------------------------- #

def _load_json_file(path: Optional[Path]) -> Optional[dict[str, Any]]:
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


def _wind_quota_coverage(
    state_path: Optional[str | Path],
    quota_manifest_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    component: dict[str, Any] = {
        "status": COMP_UNKNOWN,
        "state_file": str(state_path) if state_path else None,
        "state_exists": bool(state_path and Path(state_path).exists()),
        "total_codes": 0,
        "status_counts": {},
        "pending": 0,
        "failed": 0,
        "ok": 0,
        "quota_manifest": None,
        "quota_exhausted": None,
        "reasons": [],
    }

    state = _load_json_file(Path(state_path) if state_path else None)
    if state is not None:
        codes = state.get("codes") or {}
        counter = Counter()
        if isinstance(codes, dict):
            for value in codes.values():
                if isinstance(value, dict):
                    counter[str(value.get("status") or "unknown")] += 1
                else:
                    counter[str(value or "unknown")] += 1
        elif isinstance(codes, list):
            for value in codes:
                if isinstance(value, dict):
                    counter[str(value.get("status") or "unknown")] += 1
                else:
                    counter[str(value or "unknown")] += 1
        component["total_codes"] = sum(counter.values())
        component["status_counts"] = dict(counter)
        component["pending"] = counter.get("pending", 0)
        component["failed"] = counter.get("failed", 0)
        component["ok"] = counter.get("ok", 0)
        component["batch_id"] = state.get("batch_id")
        component["period"] = state.get("period")
        component["end_date"] = state.get("end_date")

        if component["pending"] or component["failed"]:
            component["status"] = COMP_PARTIAL
            _add_reason(
                component["reasons"], "wind_fetch_incomplete", "warning",
                f"Wind 抓取状态：pending={component['pending']}，"
                f"failed={component['failed']}（状态来自 wind_fetch_state.json；"
                "额度耗尽需账户侧恢复，代码不假设补数完成）",
                pending=component["pending"], failed=component["failed"],
            )
        else:
            component["status"] = COMP_OK

    # 可选额度清单（文件名形如 wind_remaining_manifest_YYYYMMDD.json）。
    manifest_path: Optional[Path] = None
    if quota_manifest_path:
        manifest_path = Path(quota_manifest_path)
    elif state_path and Path(state_path).exists():
        candidates = sorted(
            Path(state_path).parent.glob("wind_remaining_manifest*.json"),
            key=lambda p: p.stat().st_mtime, reverse=True,
        )
        manifest_path = candidates[0] if candidates else None

    manifest = _load_json_file(manifest_path)
    if manifest is not None:
        component["quota_manifest"] = manifest
        component["quota_manifest_file"] = str(manifest_path)
        exhausted = _detect_quota_exhausted(manifest)
        component["quota_exhausted"] = exhausted
        if exhausted is True:
            component["status"] = COMP_PARTIAL
            _add_reason(
                component["reasons"], "wind_quota_exhausted", "error",
                "额度清单显示 Wind 月度额度已耗尽/剩余为 0；"
                "恢复依赖账户额度重置，不伪造分钟数据",
            )
        elif exhausted is False:
            component["status"] = (
                COMP_OK if component["status"] != COMP_PARTIAL else COMP_PARTIAL
            )
    elif state is None:
        component["reason"] = "未提供 Wind 抓取状态文件"
        _add_reason(
            component["reasons"], "wind_state_unknown", "info",
            "未找到 wind_fetch_state.json，Wind 额度/抓取进度无法确认",
        )

    return component


def _detect_quota_exhausted(manifest: dict[str, Any]) -> Optional[bool]:
    """从额度清单中保守识别“耗尽”；无法判断返回 None。"""
    text = json.dumps(manifest, ensure_ascii=False).lower()
    if any(word in text for word in ("exhausted", "额度耗尽", "已耗尽", "用完")):
        return True
    remaining = _find_numeric(manifest, ("remaining", "remain", "left", "剩余"))
    if remaining is not None and remaining <= 0:
        return True
    used = _find_numeric(manifest, ("used", "consumed", "已用"))
    total = _find_numeric(manifest, ("total", "quota", "总额"))
    if used is not None and total is not None and total > 0 and used >= total:
        return True
    return None


def _find_numeric(data: Any, keys: tuple[str, ...]) -> Optional[float]:
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, (int, float)) and any(
                token in str(key).lower() for token in keys
            ):
                return float(value)
            found = _find_numeric(value, keys)
            if found is not None:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find_numeric(value, keys)
            if found is not None:
                return found
    return None


# --------------------------------------------------------------------------- #
# 数据版本
# --------------------------------------------------------------------------- #

def _data_version(db_path: Path, include_hash: bool) -> dict[str, Any]:
    version: dict[str, Any] = {
        "path": str(db_path),
        "exists": db_path.exists(),
    }
    if not db_path.exists():
        return version
    stat = db_path.stat()
    version.update({
        "size_bytes": stat.st_size,
        "mtime": dt.datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
    })
    if include_hash:
        version["sha256"] = _sha256_file(db_path)
    return version


def _attach_master_events(
    daily: dict[str, Any], master_events_path: Optional[str | Path], today: str
) -> dict[str, Any]:
    """把可选权威主数据快照匹配到滞后代码；缺失/损坏不阻断行情报告。"""
    if not master_events_path:
        return {
            "status": COMP_UNKNOWN,
            "available": False,
            "reason": "未提供权威主数据/公司行动快照；停牌、退市、复权和涨跌停仍不能自动定性。",
        }
    try:
        master = load_master_events(master_events_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return {
            "status": COMP_PARTIAL,
            "available": False,
            "path": str(master_events_path),
            "reason": f"权威主数据快照读取失败：{exc}",
        }

    lagging_rows = daily.get("lagging_codes") or []
    lagging_codes = []
    for row in lagging_rows:
        if isinstance(row, dict):
            code = row.get("wind_code") or row.get("code")
        else:
            code = row
        if code:
            lagging_codes.append(str(code))
    classifications = classify_lagging_codes(
        lagging_codes, master, as_of=today
    )
    counts = Counter(
        item["classification"] for item in classifications.values()
    )
    daily["master_event_classification"] = classifications
    return {
        "status": COMP_OK if master["error_count"] == 0 else COMP_PARTIAL,
        "available": True,
        "path": master["path"],
        "total_rows": master["total_rows"],
        "valid_events": master["valid_events"],
        "error_count": master["error_count"],
        "codes": len(master["codes"]),
        "lagging_sample_classified": len(classifications),
        "classification_counts": dict(counts),
        "errors": master["errors"][:_MAX_SAMPLE],
        "note": "仅匹配报告中的滞后代码样本；未匹配项仍为 unconfirmed，不推断停牌/退市。",
    }


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #

def build_coverage_report(
    db_path: Optional[str | Path],
    *,
    today: Optional[str] = None,
    holidays: Optional[set[str]] = None,
    workdays: Optional[set[str]] = None,
    wind_state_path: Optional[str | Path] = None,
    quota_manifest_path: Optional[str | Path] = None,
    master_events_path: Optional[str | Path] = None,
    include_hash: bool = False,
) -> dict[str, Any]:
    """生成机器可读的数据新鲜度/覆盖报告。

    :param db_path: 只读行情库路径；不存在或无法打开时整体 ``unavailable``。
    :param today: 覆盖判断日期（默认本机今天）。
    :param holidays/workdays: 交易日历配置（与 scheduler 同一口径）。
    :param wind_state_path: ``wind_fetch_state.json`` 路径。
    :param quota_manifest_path: 可选 Wind 额度清单路径。
    :param include_hash: 是否计算整库 SHA256（2.33GB 库有读盘成本，默认关）。
    """
    today_str = _today_str(today)
    holidays = set(holidays or set())
    workdays = set(workdays or set())

    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "today": today_str,
        "status": STATUS_UNAVAILABLE,
        "calendar": calendar_report(today_str, holidays, workdays),
        "daily": None,
        "minute": None,
        "ingest": None,
        "wind_quota": None,
        "master_data": None,
        "data_version": None,
        "reasons": [],
        "summary": {},
    }

    unavailable_summary = {
        "daily": COMP_UNAVAILABLE, "minute": COMP_UNKNOWN,
        "ingest": COMP_UNKNOWN, "wind_quota": COMP_UNKNOWN,
        "latest_daily_date": None, "daily_rows": 0, "daily_codes": 0,
        "lagging_codes": 0, "short_history_codes": 0,
        "invalid_ohlc_rows": 0, "duplicate_natural_key_groups": 0,
        "minute_5m_rows": 0, "minute_5m_codes": 0,
        "minute_5m_latest_ts": None, "incomplete_slot_code_dates": 0,
        "wind_pending": 0, "wind_failed": 0, "ingest_errors_pending": 0,
        "master_events_valid": 0, "master_events_errors": 0,
        "confirmed_suspension_codes": 0, "confirmed_delisting_codes": 0,
    }

    def _attach_wind() -> None:
        wind = _wind_quota_coverage(wind_state_path, quota_manifest_path)
        report["wind_quota"] = wind
        report["reasons"].extend(wind.get("reasons", []))

    if not db_path:
        report["daily"] = _unavailable_component(
            "未配置行情库路径", "daily_db_not_configured",
            "未配置行情库路径（data.sqlite_path / nightly.minute_db）；"
            "无法校验新鲜度，不补造行情",
        )
        report["reasons"].extend(report["daily"]["reasons"])
        _attach_wind()
        report["summary"] = unavailable_summary
        return report

    path = Path(db_path).expanduser()
    report["data_version"] = _data_version(path, include_hash)
    if not path.exists():
        report["daily"] = _unavailable_component(
            f"行情库不存在: {path}", "daily_db_missing",
            f"行情库不存在: {path}",
        )
        report["reasons"].extend(report["daily"]["reasons"])
        _attach_wind()
        report["summary"] = unavailable_summary
        return report

    conn = _connect_readonly(path)
    if conn is None:
        report["daily"] = _unavailable_component(
            f"行情库无法以只读方式打开: {path}", "daily_db_unreadable",
            f"行情库无法以只读方式打开: {path}",
        )
        report["reasons"].extend(report["daily"]["reasons"])
        _attach_wind()
        report["summary"] = unavailable_summary
        return report

    try:
        daily = _daily_coverage(conn, today_str, holidays, workdays)
        minute = _minute_coverage(conn)
        ingest = _ingest_coverage(conn)
    finally:
        conn.close()

    master_data = _attach_master_events(daily, master_events_path, today_str)
    if master_data.get("status") == COMP_PARTIAL:
        _add_reason(
            report["reasons"],
            "master_data_partial",
            "warning",
            master_data.get("reason") or "权威主数据快照存在错误或不可读",
            path=master_data.get("path"),
            error_count=master_data.get("error_count"),
        )

    if wind_state_path is None:
        # 常规布局：<archive>/db/market_archive.sqlite -> <archive>/logs/wind_fetch_state.json
        logs_state = path.resolve().parent.parent / "logs" / "wind_fetch_state.json"
        if logs_state.exists():
            wind_state_path = logs_state
    wind_quota = _wind_quota_coverage(wind_state_path, quota_manifest_path)

    report["daily"] = daily
    report["minute"] = minute
    report["ingest"] = ingest
    report["wind_quota"] = wind_quota
    report["master_data"] = master_data

    reasons: list[dict[str, Any]] = []
    for block in (daily, minute, ingest, wind_quota):
        # 组件自带 warning/error 原因时，状态不应停留在 ok（unavailable 优先）
        if block.get("status") == COMP_OK and any(
            r.get("severity") in ("warning", "error")
            for r in block.get("reasons", [])
        ):
            block["status"] = COMP_PARTIAL
        reasons.extend(block.get("reasons", []))
    report["reasons"] = reasons

    summary = {
        "daily": daily["status"],
        "minute": minute["status"],
        "ingest": ingest["status"],
        "wind_quota": wind_quota["status"],
        "latest_daily_date": daily.get("date_max"),
        "daily_rows": daily.get("total_rows", 0),
        "daily_codes": daily.get("distinct_codes", 0),
        "lagging_codes": daily.get("lagging_count", 0),
        "short_history_codes": daily.get("short_history_count", 0),
        "invalid_ohlc_rows": daily.get("invalid_ohlc_count", 0),
        "duplicate_natural_key_groups": daily.get(
            "duplicate_natural_key_groups", 0
        ),
        "minute_5m_rows": minute.get("five_m_rows", 0),
        "minute_5m_codes": minute.get("five_m_codes", 0),
        "minute_5m_latest_ts": minute.get("five_m_latest_ts"),
        "incomplete_slot_code_dates": minute.get("incomplete_slot_date_count", 0),
        "wind_pending": wind_quota.get("pending", 0),
        "wind_failed": wind_quota.get("failed", 0),
        "master_events_valid": master_data.get("valid_events", 0),
        "master_events_errors": master_data.get("error_count", 0),
        "confirmed_suspension_codes": master_data.get(
            "classification_counts", {}
        ).get("confirmed_suspension", 0),
        "confirmed_delisting_codes": master_data.get(
            "classification_counts", {}
        ).get("confirmed_delisting", 0),
        "ingest_errors_pending": ingest.get("errors_by_retry_status", {}).get("pending", 0),
    }
    report["summary"] = summary

    if daily["status"] == COMP_UNAVAILABLE:
        report["status"] = STATUS_UNAVAILABLE
    elif any(
        r["severity"] in ("warning", "error") for r in reasons
    ) or daily["status"] != COMP_OK:
        report["status"] = STATUS_PARTIAL
    else:
        report["status"] = STATUS_OK

    return report


def format_coverage_summary(report: dict[str, Any]) -> str:
    """生成一行人类可读摘要（CLI 用）。"""
    s = report.get("summary", {})
    return (
        f"status={report.get('status')} "
        f"daily={s.get('daily')} latest={s.get('latest_daily_date')} "
        f"rows={s.get('daily_rows')} codes={s.get('daily_codes')} "
        f"lagging={s.get('lagging_codes')} invalid_ohlc={s.get('invalid_ohlc_rows')} "
        f"dup_key={s.get('duplicate_natural_key_groups')} "
        f"minute5m={s.get('minute_5m_rows')} "
        f"wind_pending={s.get('wind_pending')} wind_failed={s.get('wind_failed')} "
        f"reasons={len(report.get('reasons', []))}"
    )
