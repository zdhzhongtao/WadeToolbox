"""某日证券宇宙快照（只读、离线、不补造行情）。

数据来源：行情库 ``stock_master``（主数据）+ ``kline_agg`` period='10'
（日 K 覆盖）。快照逐代码给出：

- 主数据字段：name/exchange/board/industry/list_date/is_st/trade_status/
  active_flag/source；
- 行情代理字段：latest_bar_date/bar_age_days/has_bar/gap_proxy/
  tradability_proxy/is_short_history。

**口径限制（必须随报告保留）**：

- 全市场最新交易日仍有 bar 的代码标记为 ``quoted_tradable_proxy``
  （仅“最新会话有报价”的代理，不等同于可成交承诺）；
- 最新 bar 早于全市场最新交易日的代码，停牌/退市/抓取失败三类原因
  无法区分，统一为
  ``stale_quote_suspension_or_delisting_or_fetch_failed_unconfirmed``；
- 无任何日 K 的代码再按 ``list_date`` 区分：
  ``listing_date_missing``（上市日缺失）、``not_yet_listed``（未到上市日）、
  ``no_bar_after_listing_unconfirmed``（已过上市日但无 bar，原因待确认）；
- 短历史（有 bar 但交易日数显著少于全市场）用 ``is_short_history`` 标记，
  可能是次新、停牌或抓取缺口，不直接定性。

输出为机器可读 JSON 报告或固定列 CSV；可选写入**独立下游 SQLite** 的
``universe_status`` 表（按 snapshot_date+wind_code 幂等 upsert）。
默认只写文件/ stdout，**绝不写源行情库**。
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from .coverage import (
    COMP_OK,
    COMP_PARTIAL,
    COMP_UNAVAILABLE,
    DAILY_PERIOD,
    _connect_readonly,
    _table_exists,
)

#: 快照行固定列（CSV 与下游表一致）。
SNAPSHOT_FIELDS: tuple[str, ...] = (
    "wind_code",
    "name",
    "exchange",
    "board",
    "industry",
    "list_date",
    "is_st",
    "trade_status",
    "active_flag",
    "latest_bar_date",
    "bar_age_days",
    "has_bar",
    "gap_proxy",
    "missing_session_count_proxy",
    "is_short_history",
    "tradability_proxy",
    "snapshot_date",
    "source",
)

#: 有报价（最新会话有日 K）的可交易代理。
PROXY_QUOTED = "quoted_tradable_proxy"
#: 最新 bar 滞后：停牌/退市/抓取失败不可区分。
PROXY_STALE = "stale_quote_suspension_or_delisting_or_fetch_failed_unconfirmed"
#: 无 bar 且上市日缺失。
PROXY_LIST_DATE_MISSING = "listing_date_missing"
#: 无 bar 且尚未到上市日。
PROXY_NOT_LISTED_YET = "not_yet_listed"
#: 已过上市日但无 bar：停牌/退市/抓取失败不可区分。
PROXY_NO_BAR_AFTER_LISTING = "no_bar_after_listing_unconfirmed"

#: 质量样本上限。
_MAX_SAMPLE = 20

#: 短历史判定：代码日 K 交易日数低于全市场交易日数的该比例时标记。
SHORT_HISTORY_RATIO = 0.5
#: 短历史最少交易日数（避免把只有 1~2 根 bar 的代码误标为“正常”）。
SHORT_HISTORY_MIN_SESSIONS = 20

_MASTER_COLUMNS = (
    "wind_code", "name", "exchange", "board", "industry", "list_date",
    "is_st", "trade_status", "active_flag", "source",
)


def _today_str() -> str:
    return dt.date.today().isoformat()


def _parse_date(value: Any) -> Optional[dt.date]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _resolve_snapshot_date(
    conn: sqlite3.Connection,
    requested: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """返回 (snapshot_date, market_latest_date)。

    未显式指定时取 ``kline_agg`` 中不晚于今天的最大交易日；无日 K 时
    返回 None（调用方按 unavailable/partial 处理）。
    """
    if requested:
        return requested, None
    if not _table_exists(conn, "kline_agg"):
        return None, None
    row = conn.execute(
        """
        SELECT MAX(trade_date) FROM kline_agg
        WHERE period=? AND trade_date <= COALESCE(
            (SELECT MAX(trade_date) FROM kline_agg WHERE period=?), ?
        )
        """,
        (DAILY_PERIOD, DAILY_PERIOD, _today_str()),
    ).fetchone()
    latest = row[0] if row else None
    return latest, latest


def _bar_stats(conn: sqlite3.Connection, snapshot_date: str,
               source: Optional[str]) -> dict[str, dict[str, Any]]:
    """每代码在快照日（含）之前的最新 bar 与交易日数。"""
    if not _table_exists(conn, "kline_agg"):
        return {}
    sql = """
        SELECT wind_code,
               MAX(trade_date) AS latest_date,
               COUNT(DISTINCT trade_date) AS sessions
        FROM kline_agg
        WHERE period=? AND trade_date <= ?
    """
    params: list[Any] = [DAILY_PERIOD, snapshot_date]
    if source:
        sql += " AND source=?"
        params.append(source)
    sql += " GROUP BY wind_code"
    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return {}
    return {
        code: {"latest_date": latest, "sessions": int(sessions)}
        for code, latest, sessions in rows
    }


def _market_sessions(conn: sqlite3.Connection, snapshot_date: str,
                     source: Optional[str]) -> int:
    if not _table_exists(conn, "kline_agg"):
        return 0
    sql = """
        SELECT COUNT(DISTINCT trade_date) FROM kline_agg
        WHERE period=? AND trade_date <= ?
    """
    params: list[Any] = [DAILY_PERIOD, snapshot_date]
    if source:
        sql += " AND source=?"
        params.append(source)
    try:
        return int(conn.execute(sql, params).fetchone()[0] or 0)
    except sqlite3.Error:
        return 0


def _classify(
    *,
    master: dict[str, Any],
    stats: Optional[dict[str, Any]],
    market_latest: Optional[str],
    market_sessions: int,
    snapshot_date: str,
) -> tuple[str, bool, Optional[int], Optional[int]]:
    """返回 (tradability_proxy, is_short_history, gap_days, missing_sessions)。"""
    list_date = _parse_date(master.get("list_date"))
    snap = _parse_date(snapshot_date)

    if stats is None or not stats.get("latest_date"):
        # 无 bar：先看上市日，再决定是否属于“未上市/上市日缺失/已上市无行情”。
        if list_date is None:
            return PROXY_LIST_DATE_MISSING, False, None, None
        if snap is not None and list_date > snap:
            return PROXY_NOT_LISTED_YET, False, None, None
        return PROXY_NO_BAR_AFTER_LISTING, False, None, None

    latest = str(stats["latest_date"])
    sessions = int(stats.get("sessions") or 0)
    gap_days: Optional[int] = None
    missing_sessions: Optional[int] = None

    if market_latest and latest < market_latest:
        latest_d = _parse_date(latest)
        market_d = _parse_date(market_latest)
        if latest_d and market_d:
            gap_days = (market_d - latest_d).days
        tradability = PROXY_STALE
    else:
        # 最新 bar 即全市场最新交易日（或无市场日历可比）：缺口为 0。
        tradability = PROXY_QUOTED
        gap_days = 0

    if market_sessions > 0:
        missing_sessions = max(0, market_sessions - sessions)

    is_short = False
    if (
        0 < sessions < market_sessions
        and sessions < max(SHORT_HISTORY_MIN_SESSIONS,
                            int(market_sessions * SHORT_HISTORY_RATIO))
    ):
        # 已上市且有 bar，但交易日数明显偏少；次新/停牌/抓取缺口均可能。
        if list_date is None or (snap is not None and list_date <= snap):
            is_short = True

    return tradability, is_short, gap_days, missing_sessions


def build_universe_snapshot(
    db_path: Optional[str | Path],
    snapshot_date: Optional[str] = None,
    *,
    source: Optional[str] = None,
    active_only: bool = False,
) -> dict[str, Any]:
    """生成宇宙快照报告 dict。

    :param db_path: 只读行情库；不存在/不可打开时整体 ``unavailable``。
    :param snapshot_date: 快照日（YYYY-MM-DD）；缺省取库内不晚于今天的最新
        交易日。
    :param source: 可选 kline_agg.source 过滤（默认不过滤）。
    :param active_only: 仅保留 active_flag=1 的主数据（默认保留全部）。
    """
    generated_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": generated_at,
        "snapshot_date": snapshot_date,
        "source_filter": source,
        "active_only": bool(active_only),
        "status": COMP_UNAVAILABLE,
        "quality": {},
        "rows": [],
        "reasons": [],
        "note": (
            "tradability_proxy 为数据代理标签而非交易所状态；"
            "停牌/退市/抓取失败在无公司事件表时不可区分，不得据此判定退市。"
        ),
    }

    def _reason(code: str, severity: str, message: str, **extra: Any) -> None:
        item = {"code": code, "severity": severity, "message": message}
        item.update(extra)
        report["reasons"].append(item)

    if not db_path:
        _reason("universe_db_not_configured", "error",
                "未配置行情库路径（data.sqlite_path），无法生成宇宙快照")
        report["quality"] = {"stock_master_total": 0, "rows": 0}
        return report

    path = Path(db_path).expanduser()
    if not path.exists():
        _reason("universe_db_missing", "error", f"行情库不存在: {path}")
        report["quality"] = {"stock_master_total": 0, "rows": 0,
                              "db_path": str(path)}
        return report

    conn = _connect_readonly(path)
    if conn is None:
        _reason("universe_db_unreadable", "error",
                f"行情库无法以只读方式打开: {path}")
        report["quality"] = {"stock_master_total": 0, "rows": 0,
                              "db_path": str(path)}
        return report

    try:
        master_exists = _table_exists(conn, "stock_master")
        daily_exists = _table_exists(conn, "kline_agg")
        master_cols = (
            _column_names(conn, "stock_master") if master_exists else set()
        )

        if snapshot_date is None:
            resolved_date, market_latest = _resolve_snapshot_date(
                conn, None
            )
            if resolved_date is None:
                _reason("universe_date_unresolved", "error",
                        "未指定 --date 且 kline_agg 无可用日K日期，"
                        "无法确定快照日；不臆造日期")
                report["quality"] = {
                    "stock_master_table_exists": master_exists,
                    "daily_table_exists": daily_exists,
                    "stock_master_total": (
                        int(conn.execute(
                            "SELECT COUNT(*) FROM stock_master"
                        ).fetchone()[0]) if master_exists else 0
                    ),
                    "rows": 0,
                }
                return report
            snapshot_date = resolved_date
        else:
            market_latest = None
            if daily_exists:
                try:
                    market_latest = conn.execute(
                        """
                        SELECT MAX(trade_date) FROM kline_agg
                        WHERE period=? AND trade_date <= ?
                        """,
                        (DAILY_PERIOD, snapshot_date),
                    ).fetchone()[0]
                except sqlite3.Error:
                    market_latest = None

        market_sessions = _market_sessions(conn, snapshot_date, source)
        stats = _bar_stats(conn, snapshot_date, source)

        missing_master_fields = [
            col for col in _MASTER_COLUMNS if col not in master_cols
        ]

        if not master_exists:
            _reason("stock_master_missing", "error",
                    "stock_master 表不存在；无法输出代码名称/上市日等主数据，"
                    "快照行不可用")
            report["quality"] = {
                "stock_master_table_exists": False,
                "daily_table_exists": daily_exists,
                "market_latest_date": market_latest,
                "market_sessions": market_sessions,
                "rows": 0,
            }
            return report

        select_cols = [c for c in _MASTER_COLUMNS if c in master_cols]
        sql = f"SELECT {', '.join(select_cols)} FROM stock_master"
        params: list[Any] = []
        if active_only and "active_flag" in master_cols:
            sql += " WHERE active_flag=1"
        sql += " ORDER BY wind_code"
        master_rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    # K 线侧独立质量统计：滞后代码（含主数据缺失的孤儿代码）。
    master_codes = {
        str(dict(zip(select_cols, raw)).get("wind_code") or "")
        for raw in master_rows
    }
    lagging_kline: list[dict[str, Any]] = []
    if market_latest:
        for code, stat in stats.items():
            latest = stat.get("latest_date")
            if latest and str(latest) < market_latest:
                lagging_kline.append({
                    "wind_code": code,
                    "latest_bar_date": latest,
                    "sessions": stat.get("sessions"),
                    "in_stock_master": code in master_codes,
                    "status_proxy": (
                        "stale_quote_suspension_or_delisting_or_fetch_failed_"
                        "unconfirmed"
                    ),
                })
    lagging_kline.sort(key=lambda x: (x["latest_bar_date"], x["wind_code"]))
    orphan_kline = sorted(set(stats.keys()) - master_codes)

    rows: list[dict[str, Any]] = []
    counts = {
        "with_bar": 0,
        "without_bar": 0,
        PROXY_QUOTED: 0,
        PROXY_STALE: 0,
        PROXY_LIST_DATE_MISSING: 0,
        PROXY_NOT_LISTED_YET: 0,
        PROXY_NO_BAR_AFTER_LISTING: 0,
        "short_history": 0,
        "inactive": 0,
    }

    for raw in master_rows:
        master = dict(zip(select_cols, raw))
        code = str(master.get("wind_code") or "")
        if not code:
            continue
        stat = stats.get(code)
        latest = stat.get("latest_date") if stat else None
        sessions = stat.get("sessions") if stat else 0
        proxy, is_short, gap_days, missing_sessions = _classify(
            master=master,
            stats=stat,
            market_latest=market_latest,
            market_sessions=market_sessions,
            snapshot_date=snapshot_date,
        )

        bar_age: Optional[int] = None
        if latest:
            latest_d = _parse_date(latest)
            snap_d = _parse_date(snapshot_date)
            if latest_d and snap_d:
                bar_age = (snap_d - latest_d).days

        active = master.get("active_flag")
        if active is not None and int(active) == 0:
            counts["inactive"] += 1
        if latest:
            counts["with_bar"] += 1
        else:
            counts["without_bar"] += 1
        counts[proxy] = counts.get(proxy, 0) + 1
        if is_short:
            counts["short_history"] += 1

        row = {
            "wind_code": code,
            "name": master.get("name"),
            "exchange": master.get("exchange"),
            "board": master.get("board"),
            "industry": master.get("industry"),
            "list_date": master.get("list_date"),
            "is_st": master.get("is_st"),
            "trade_status": master.get("trade_status"),
            "active_flag": active,
            "latest_bar_date": latest,
            "bar_age_days": bar_age,
            "has_bar": bool(latest),
            "gap_proxy": gap_days,
            "missing_session_count_proxy": missing_sessions,
            "is_short_history": bool(is_short),
            "tradability_proxy": proxy,
            "snapshot_date": snapshot_date,
            "source": master.get("source"),
        }
        rows.append(row)

    quality = {
        "status": COMP_OK,
        "snapshot_date": snapshot_date,
        "market_latest_date": market_latest,
        "market_sessions": market_sessions,
        "stock_master_table_exists": True,
        "daily_table_exists": daily_exists,
        "stock_master_total": len(rows),
        "missing_master_fields": missing_master_fields,
        "kline_distinct_codes": len(stats),
        "kline_codes_without_master": len(orphan_kline),
        "kline_codes_without_master_sample": orphan_kline[:_MAX_SAMPLE],
        "lagging_kline_codes": len(lagging_kline),
        "lagging_kline_sample": lagging_kline[:_MAX_SAMPLE],
        **counts,
    }

    if orphan_kline:
        _reason(
            "universe_kline_orphan_codes", "warning",
            f"{len(orphan_kline)} 个有日K的代码不在 stock_master 中；"
            "宇宙快照按主数据生成，这些代码仅计入质量统计，"
            "名称/上市日等主数据缺失",
            count=len(orphan_kline), sample=orphan_kline[:_MAX_SAMPLE],
        )
    if lagging_kline:
        _reason(
            "universe_lagging_kline_codes", "warning",
            f"{len(lagging_kline)} 个代码最新日K早于全市场最新交易日 "
            f"{market_latest}；停牌/退市/抓取失败不可区分，不判定退市",
            count=len(lagging_kline),
            sample=lagging_kline[:_MAX_SAMPLE],
        )

    if missing_master_fields:
        quality["status"] = COMP_PARTIAL
        _reason(
            "stock_master_fields_missing", "warning",
            f"stock_master 缺少字段: {', '.join(missing_master_fields)}；"
            "相关列输出为 null，不补造主数据",
            fields=missing_master_fields,
        )
    if not daily_exists:
        quality["status"] = COMP_PARTIAL
        _reason(
            "daily_table_missing", "warning",
            "kline_agg 表不存在；全部代码标记为无 bar，"
            "停牌/退市/抓取失败不可区分",
        )
    elif counts[PROXY_STALE]:
        quality["status"] = COMP_PARTIAL
        _reason(
            "universe_stale_quotes", "warning",
            f"{counts[PROXY_STALE]} 只代码最新日K早于全市场最新交易日；"
            "停牌/退市/抓取失败待确认，不判定退市",
            count=counts[PROXY_STALE],
        )
    if counts[PROXY_NO_BAR_AFTER_LISTING]:
        quality["status"] = COMP_PARTIAL
        _reason(
            "universe_no_bar_after_listing", "warning",
            f"{counts[PROXY_NO_BAR_AFTER_LISTING]} 只已过上市日但无日K；"
            "停牌/退市/抓取失败待确认",
            count=counts[PROXY_NO_BAR_AFTER_LISTING],
        )
    if counts[PROXY_LIST_DATE_MISSING]:
        quality["status"] = COMP_PARTIAL
        _reason(
            "universe_list_date_missing", "warning",
            f"{counts[PROXY_LIST_DATE_MISSING]} 只代码上市日缺失，"
            "无法区分未上市与已上市无行情",
            count=counts[PROXY_LIST_DATE_MISSING],
        )
    if orphan_kline or lagging_kline:
        quality["status"] = COMP_PARTIAL
    if counts["short_history"]:
        _reason(
            "universe_short_history", "info",
            f"{counts['short_history']} 只代码日K交易日数明显偏少"
            "（次新/停牌/抓取缺口均可能）",
            count=counts["short_history"],
        )

    report["snapshot_date"] = snapshot_date
    report["quality"] = quality
    report["rows"] = rows
    report["status"] = quality["status"]
    return report


# --------------------------------------------------------------------------- #
# 输出：JSON / CSV / 独立下游 SQLite
# --------------------------------------------------------------------------- #

def write_snapshot_json(report: dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return out_path


def write_snapshot_csv(report: dict[str, Any], out_path: Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(SNAPSHOT_FIELDS))
        writer.writeheader()
        for row in report.get("rows", []):
            writer.writerow({k: row.get(k) for k in SNAPSHOT_FIELDS})
    return out_path


def _ensure_output_db_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS universe_status (
            snapshot_date TEXT NOT NULL,
            wind_code TEXT NOT NULL,
            name TEXT,
            exchange TEXT,
            board TEXT,
            industry TEXT,
            list_date TEXT,
            is_st TEXT,
            trade_status TEXT,
            active_flag INTEGER,
            latest_bar_date TEXT,
            bar_age_days INTEGER,
            has_bar INTEGER,
            gap_proxy INTEGER,
            missing_session_count_proxy INTEGER,
            is_short_history INTEGER,
            tradability_proxy TEXT,
            source TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (snapshot_date, wind_code)
        )
        """
    )


def write_snapshot_db(
    report: dict[str, Any],
    output_db: Path,
    source_db: Optional[str | Path] = None,
) -> dict[str, int]:
    """幂等写入独立派生库 ``universe_status``（不写源行情库）。

    同一 (snapshot_date, wind_code) 重复执行时更新而非新增。
    ``source_db`` 与 ``output_db`` 解析为同一路径时拒绝写入，避免误写
    2.33GB 主行情库。
    """
    output_db = Path(output_db)
    if source_db is not None:
        ensure_distinct_db(source_db, output_db)
    output_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(output_db, timeout=30)
    try:
        _ensure_output_db_schema(conn)
        now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        rows = report.get("rows", [])
        conn.executemany(
            """
            INSERT INTO universe_status (
                snapshot_date, wind_code, name, exchange, board, industry,
                list_date, is_st, trade_status, active_flag, latest_bar_date,
                bar_age_days, has_bar, gap_proxy, missing_session_count_proxy,
                is_short_history, tradability_proxy, source, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(snapshot_date, wind_code) DO UPDATE SET
                name=excluded.name,
                exchange=excluded.exchange,
                board=excluded.board,
                industry=excluded.industry,
                list_date=excluded.list_date,
                is_st=excluded.is_st,
                trade_status=excluded.trade_status,
                active_flag=excluded.active_flag,
                latest_bar_date=excluded.latest_bar_date,
                bar_age_days=excluded.bar_age_days,
                has_bar=excluded.has_bar,
                gap_proxy=excluded.gap_proxy,
                missing_session_count_proxy=excluded.missing_session_count_proxy,
                is_short_history=excluded.is_short_history,
                tradability_proxy=excluded.tradability_proxy,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            [
                (
                    r.get("snapshot_date"), r.get("wind_code"), r.get("name"),
                    r.get("exchange"), r.get("board"), r.get("industry"),
                    r.get("list_date"), r.get("is_st"), r.get("trade_status"),
                    r.get("active_flag"), r.get("latest_bar_date"),
                    r.get("bar_age_days"),
                    1 if r.get("has_bar") else 0,
                    r.get("gap_proxy"), r.get("missing_session_count_proxy"),
                    1 if r.get("is_short_history") else 0,
                    r.get("tradability_proxy"), r.get("source"), now,
                )
                for r in rows
            ],
        )
        conn.commit()
        total = int(conn.execute(
            "SELECT COUNT(*) FROM universe_status WHERE snapshot_date=?",
            (report.get("snapshot_date"),),
        ).fetchone()[0])
    finally:
        conn.close()
    return {"upserted": len(rows), "snapshot_rows": total}


def ensure_distinct_db(source_db: Path, output_db: Path) -> None:
    """拒绝把快照写回源行情库（避免对 2.33GB 主库做任何 DDL/写入）。"""
    try:
        if Path(source_db).resolve() == Path(output_db).resolve():
            raise ValueError(
                "output-db 不能与源行情库相同；快照只能写入独立下游 SQLite"
            )
    except ValueError:
        raise
    except OSError:
        return
