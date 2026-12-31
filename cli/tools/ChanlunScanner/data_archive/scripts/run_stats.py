#!/usr/bin/env python3
"""入库统计与数据缺口报告: 成功/失败/缺失字段、覆盖区间、数据源快照登记。

产出:
- logs/stats_report.json
- archive/stats_report.md（最新一份；每次运行覆盖）

用法:
    python3 run_stats.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
LOG_DIR = BASE_DIR / "logs"
ARCHIVE_DIR = BASE_DIR / "archive"

SOURCE_SNAPSHOTS = [
    {
        "source": "wind_mcp",
        "tool_or_endpoint": "Wind Alice MCP: get_stock_basicinfo / get_stock_kline / get_stock_quote / get_stock_technicals 等",
        "coverage_note": "主数据源；日/周/月聚合 K 线、分钟线、档案、快照指标、事件；字段含成交额、换手率、均价；前复权(aftype=0)默认。",
        "license_note": "经已授权连接器访问；仅留存行情与档案数据，不保存账号/密钥；批量拉取受供应商频次与配额限制。",
        "fields_note": "K线: TIME/OPEN/MATCH(收盘)/HIGH/LOW/TURNOVER(成交额)/VOLUME(成交量)/CHANGEHANDRATE(换手率)/AVPRICE(均价)",
    },
    {
        "source": "sina_public",
        "tool_or_endpoint": "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData (scale=240 日K)",
        "coverage_note": "备用公开行情源；仅日 K OHLCV；无成交额、换手率、均价；不复权；历史深度约 1023 个交易日。",
        "license_note": "公开报价页面数据；不抓取登录后或付费私有内容；缺口字段以 NULL 记录，不做填充。",
        "fields_note": "day/open/high/low/close/volume；amount、turnover_rate、avg_price 为 NULL 缺口",
    },
]


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(args.db, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    ts = now()

    # 登记/更新数据源快照
    for s in SOURCE_SNAPSHOTS:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM kline_agg WHERE source=?", (s["source"],)
        ).fetchone()[0]
        conn.execute(
            """INSERT INTO data_source_snapshot
               (source, tool_or_endpoint, coverage_note, record_count, fetched_at,
                license_note, fields_note)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source) DO UPDATE SET
                 tool_or_endpoint=excluded.tool_or_endpoint,
                 coverage_note=excluded.coverage_note, record_count=excluded.record_count,
                 fetched_at=excluded.fetched_at, license_note=excluded.license_note,
                 fields_note=excluded.fields_note""",
            (s["source"], s["tool_or_endpoint"], s["coverage_note"], cnt, ts,
             s["license_note"], s["fields_note"]),
        )
    conn.commit()

    # 主数据分布
    master_by_ex = dict(conn.execute(
        "SELECT exchange, COUNT(*) FROM stock_master GROUP BY exchange"
    ).fetchall())
    master_total = conn.execute("SELECT COUNT(*) FROM stock_master").fetchone()[0]

    # K 线按来源统计
    kline_by_source = {}
    for source, in conn.execute("SELECT DISTINCT source FROM kline_agg").fetchall():
        total = conn.execute("SELECT COUNT(*) FROM kline_agg WHERE source=?", (source,)).fetchone()[0]
        codes = conn.execute("SELECT COUNT(DISTINCT wind_code) FROM kline_agg WHERE source=?", (source,)).fetchone()[0]
        min_d, max_d = conn.execute(
            "SELECT MIN(trade_date), MAX(trade_date) FROM kline_agg WHERE source=?", (source,)
        ).fetchone()
        amt_null = conn.execute(
            "SELECT COUNT(*) FROM kline_agg WHERE source=? AND amount IS NULL", (source,)
        ).fetchone()[0]
        tr_null = conn.execute(
            "SELECT COUNT(*) FROM kline_agg WHERE source=? AND turnover_rate IS NULL", (source,)
        ).fetchone()[0]
        kline_by_source[source] = {
            "records": total, "codes": codes, "date_from": min_d, "date_to": max_d,
            "amount_null": amt_null, "turnover_null": tr_null,
        }

    # 批次与错误
    batches = [
        dict(zip(["batch_id", "source", "status", "total", "success", "failed", "note"], r))
        for r in conn.execute(
            """SELECT batch_id, source, status, total_count, success_count, failed_count, note
               FROM ingest_batch ORDER BY started_at"""
        ).fetchall()
    ]
    errors = [
        dict(zip(["wind_code", "source", "error_type", "reason", "retry_status"], r))
        for r in conn.execute(
            """SELECT wind_code, source, error_type, reason, retry_status
               FROM ingest_error ORDER BY source, wind_code"""
        ).fetchall()
    ]
    error_by_status = dict(conn.execute(
        "SELECT retry_status, COUNT(*) FROM ingest_error GROUP BY retry_status"
    ).fetchall())

    stats = {
        "generated_at": ts,
        "master_total": master_total,
        "master_by_exchange": master_by_ex,
        "kline_by_source": kline_by_source,
        "batches": batches,
        "error_total": len(errors),
        "error_by_status": error_by_status,
        "errors": errors[:500],
    }

    (LOG_DIR / "stats_report.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Markdown 报告
    lines = [
        "# 行情存档入库统计报告",
        f"生成时间: {ts}",
        "",
        f"## 一、股票主数据（共 {master_total} 只）",
        "",
        "| 市场 | 数量 |",
        "| --- | ---: |",
    ]
    for ex in ("SH", "SZ", "BJ"):
        lines.append(f"| {ex} | {master_by_ex.get(ex, 0)} |")
    lines += ["", "## 二、K 线覆盖（按数据源）", "",
              "| 数据源 | 标的数 | 记录数 | 起始 | 截止 | 成交额缺失 | 换手率缺失 |",
              "| --- | ---: | ---: | --- | --- | ---: | ---: |"]
    for source, k in kline_by_source.items():
        lines.append(
            f"| {source} | {k['codes']} | {k['records']} | {k['date_from']} | {k['date_to']} "
            f"| {k['amount_null']} | {k['turnover_null']} |"
        )
    lines += ["", "## 三、批次记录", "",
              "| 批次 | 数据源 | 状态 | 总数 | 成功 | 失败 | 备注 |",
              "| --- | --- | --- | ---: | ---: | ---: | --- |"]
    for b in batches:
        lines.append(
            f"| {b['batch_id']} | {b['source']} | {b['status']} | {b['total']} "
            f"| {b['success']} | {b['failed']} | {b['note'] or ''} |"
        )
    lines += ["", f"## 四、错误与缺口（共 {len(errors)} 条，状态分布 {error_by_status}）", ""]
    if errors:
        lines += ["| 标的 | 数据源 | 类型 | 原因 | 重试状态 |", "| --- | --- | --- | --- | --- |"]
        for e in errors[:200]:
            lines.append(
                f"| {e['wind_code']} | {e['source']} | {e['error_type']} "
                f"| {(e['reason'] or '')[:120]} | {e['retry_status']} |"
            )
    else:
        lines.append("当前无失败标的记录。")
    lines += [
        "",
        "## 五、缺口说明",
        "",
        "- `sina_public` 不提供成交额、换手率、成交均价，对应字段为 NULL；回测如需这些因子，应以 `wind_mcp` 入库序列为准。",
        "- 分钟线表 `minute_kline` 已建好但默认不批量下载；全市场分钟线体积大，按需按标的/时段补拉。",
        "- 周 K / 月 K 仅 Wind MCP 提供；公开备用源当前只覆盖日 K。",
        "- 失败标的保留在 `ingest_error`，修复网络或代码后可重跑对应批次，脚本按主键 upsert、不会重复计数冲突。",
        "",
        "## 六、边界",
        "",
        "- 本存档仅用于技术候选研究、历史复测与模拟盘；不连接下单通道，不构成收益承诺或投资建议。",
    ]
    report_md = ARCHIVE_DIR / "stats_report.md"
    report_md.write_text("\n".join(lines), encoding="utf-8")

    print(json.dumps({k: stats[k] for k in ("master_total", "master_by_exchange", "kline_by_source", "error_total")}, ensure_ascii=False, indent=2))
    conn.close()


if __name__ == "__main__":
    main()
