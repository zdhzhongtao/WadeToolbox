#!/usr/bin/env python3
"""Wind 补齐结果校验：覆盖统计 + 数值合理性检查 + 缺失/失败清单导出。

产出:
- logs/wind_validation.json        机器可读统计与违规明细计数
- archive/wind_validation.md       人读报告
- exports/wind/missing_codes.csv  无 Wind 序列 / 失败标的清单
- exports/wind/violations.csv      数值合理性违规样本（上限 5000 行）

口径:
- 合并视图按 (wind_code, trade_date) 优先取 wind_mcp，缺失日期再取 sina_public。
- 成交额 amount(元)、换手率 turnover_rate(%)、均价 avg_price(元)。
- 不伪造缺失值；NULL 原样保留并计入缺口。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB = BASE_DIR / "db" / "market_archive.sqlite"
LOG_DIR = BASE_DIR / "logs"
ARCHIVE_DIR = BASE_DIR / "archive"
EXPORT_DIR = BASE_DIR / "exports" / "wind"
STATE_FILE = BASE_DIR / "logs" / "wind_fetch_state.json"

FIELDS = ("amount", "turnover_rate", "avg_price")


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def null_rate(null: int, total: int) -> float:
    return round(null / total, 6) if total else 0.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(args.db, timeout=10)
    con.execute("PRAGMA busy_timeout = 10000")
    c = con.cursor()

    report: dict = {"generated_at": now(), "by_source": {}, "merged": {}, "sanity": {}, "missing": {}}

    # 1. 分来源覆盖
    sources = [r[0] for r in c.execute("SELECT DISTINCT source FROM kline_agg")]
    for src in sources:
        total = c.execute("SELECT COUNT(*) FROM kline_agg WHERE source=?", (src,)).fetchone()[0]
        codes = c.execute("SELECT COUNT(DISTINCT wind_code) FROM kline_agg WHERE source=?", (src,)).fetchone()[0]
        min_d, max_d = c.execute(
            "SELECT MIN(trade_date), MAX(trade_date) FROM kline_agg WHERE source=?", (src,)).fetchone()
        nulls = {}
        for f in FIELDS:
            n = c.execute(f"SELECT COUNT(*) FROM kline_agg WHERE source=? AND {f} IS NULL", (src,)).fetchone()[0]
            nulls[f] = {"null": n, "null_rate": null_rate(n, total)}
        report["by_source"][src] = {"rows": total, "codes": codes, "date_from": min_d,
                                    "date_to": max_d, "fields": nulls}

    # 2. 合并视图（优先 wind_mcp）：按 code,date 聚合字段可用性
    #    先取 wind 行，再 left join sina 补 wind 缺失的日期
    merged_rows = c.execute(
        """
        WITH w AS (
            SELECT wind_code, trade_date, amount, turnover_rate, avg_price
            FROM kline_agg WHERE source='wind_mcp' AND period='10'
        ), s AS (
            SELECT wind_code, trade_date, amount, turnover_rate, avg_price
            FROM kline_agg WHERE source='sina_public' AND period='10'
        )
        SELECT COALESCE(w.wind_code, s.wind_code), COALESCE(w.trade_date, s.trade_date),
               COALESCE(w.amount, s.amount), COALESCE(w.turnover_rate, s.turnover_rate),
               COALESCE(w.avg_price, s.avg_price),
               CASE WHEN w.wind_code IS NOT NULL THEN 'wind_mcp' ELSE 'sina_public' END
        FROM w LEFT JOIN s ON w.wind_code=s.wind_code AND w.trade_date=s.trade_date
        UNION ALL
        SELECT s.wind_code, s.trade_date, s.amount, s.turnover_rate, s.avg_price, 'sina_public'
        FROM s LEFT JOIN w ON s.wind_code=w.wind_code AND s.trade_date=w.trade_date
        WHERE w.wind_code IS NULL
        """
    ).fetchall()

    m_total = len(merged_rows)
    m_null = {f: 0 for f in FIELDS}
    m_codes_wind = set()
    m_codes_all = set()
    for code, _d, amt, tr, avg, pref in merged_rows:
        m_codes_all.add(code)
        if pref == "wind_mcp":
            m_codes_wind.add(code)
        for f, v in zip(FIELDS, (amt, tr, avg)):
            if v is None:
                m_null[f] += 1
    report["merged"] = {
        "rows": m_total,
        "codes_total": len(m_codes_all),
        "codes_with_wind": len(m_codes_wind),
        "fields": {f: {"null": m_null[f], "null_rate": null_rate(m_null[f], m_total)} for f in FIELDS},
    }

    # 3. 数值合理性检查（仅 Wind 序列，字段齐备行）
    violations: list[tuple] = []
    ratio_watch: list[tuple] = []
    sanity_counts = {"negative_volume": 0, "negative_amount": 0, "turnover_out_of_range": 0,
                     "price_volume_ratio_watch": 0, "ohlc_inconsistent": 0, "rows_checked": 0}
    rows = c.execute(
        """SELECT wind_code, trade_date, open, close, high, low, volume, amount,
                  turnover_rate, avg_price
           FROM kline_agg WHERE source='wind_mcp' AND period='10'"""
    ).fetchall()
    for code, d, o, cl, h, l, vol, amt, tr, avg in rows:
        sanity_counts["rows_checked"] += 1
        if vol is not None and vol < 0:
            sanity_counts["negative_volume"] += 1
            violations.append((code, d, "negative_volume", f"volume={vol}"))
        if amt is not None and amt < 0:
            sanity_counts["negative_amount"] += 1
            violations.append((code, d, "negative_amount", f"amount={amt}"))
        if tr is not None and (tr < 0 or tr > 100):
            sanity_counts["turnover_out_of_range"] += 1
            violations.append((code, d, "turnover_out_of_range", f"turnover_rate={tr}"))
        if None not in (o, cl, h, l) and (l > min(o, cl) or h < max(o, cl)):
            sanity_counts["ohlc_inconsistent"] += 1
            violations.append((code, d, "ohlc_inconsistent", f"o={o} c={cl} h={h} l={l}"))
        if vol and vol > 0 and amt and avg:
            ratio = amt / vol / avg
            # 比例恒偏离多为服务商成交量口径（股/手等）差异；0.5~2.0 之外列为观察项，不作为脏数据判废
            if ratio < 0.5 or ratio > 2.0:
                sanity_counts["price_volume_ratio_watch"] += 1
                violations.append((code, d, "price_volume_ratio_watch", f"amount/volume/avg_price={ratio:.3f}"))
            elif ratio < 0.7 or ratio > 1.3:
                ratio_watch.append((code, d, round(ratio, 3)))
    report["sanity"] = sanity_counts

    # 4. 缺失 / 失败清单
    master_codes = [r[0] for r in c.execute("SELECT wind_code FROM stock_master ORDER BY wind_code")]
    wind_codes = {r[0] for r in c.execute(
        "SELECT DISTINCT wind_code FROM kline_agg WHERE source='wind_mcp'")}
    missing_wind = [code for code in master_codes if code not in wind_codes]

    state: dict = {}
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    failed_state = {code: e for code, e in state.get("codes", {}).items() if e.get("status") == "failed"}

    err_rows = c.execute(
        "SELECT wind_code, error_type, reason, retry_status FROM ingest_error WHERE source='wind_mcp'"
    ).fetchall()

    report["missing"] = {
        "master_codes": len(master_codes),
        "codes_without_wind": len(missing_wind),
        "failed_in_state": len(failed_state),
        "failed_in_error_table": len(err_rows),
    }

    # 导出缺失标的 CSV
    with (EXPORT_DIR / "missing_codes.csv").open("w", encoding="utf-8-sig", newline="") as f:
        wcsv = csv.writer(f)
        wcsv.writerow(["wind_code", "state_status", "error_type", "reason"])
        for code in missing_wind:
            e = failed_state.get(code, {})
            wcsv.writerow([code, e.get("status", "no_wind_rows"), e.get("error_type") or "",
                           (e.get("reason") or "")[:200]])

    # 导出违规样本 CSV
    with (EXPORT_DIR / "violations.csv").open("w", encoding="utf-8-sig", newline="") as f:
        wcsv = csv.writer(f)
        wcsv.writerow(["wind_code", "trade_date", "violation", "detail"])
        for row in violations[:5000]:
            wcsv.writerow(row)

    # 错误表明细并入报告
    report["missing"]["error_rows"] = [
        {"wind_code": r[0], "error_type": r[1], "reason": (r[2] or "")[:200], "retry_status": r[3]}
        for r in err_rows[:1000]
    ]

    (LOG_DIR / "wind_validation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    # Markdown 报告
    L: list[str] = [
        "# Wind 日 K 补齐校验报告",
        f"生成时间: {now()}", "",
        "## 一、分来源覆盖", "",
        "| 数据源 | 标的数 | 记录数 | 起始 | 截止 | 成交额缺失率 | 换手率缺失率 | 均价缺失率 |",
        "| --- | ---: | ---: | --- | --- | ---: | ---: | ---: |",
    ]
    for src, k in report["by_source"].items():
        L.append(
            f"| {src} | {k['codes']} | {k['rows']} | {k['date_from']} | {k['date_to']} "
            f"| {k['fields']['amount']['null_rate']:.2%} | {k['fields']['turnover_rate']['null_rate']:.2%} "
            f"| {k['fields']['avg_price']['null_rate']:.2%} |")
    m = report["merged"]
    L += ["", "## 二、合并视图（优先 Wind，缺日期回退新浪）", "",
          f"- 合并记录数: {m['rows']}", f"- 标的总数: {m['codes_total']}，含 Wind 序列: {m['codes_with_wind']}",
          f"- 成交额非空率: {1 - m['fields']['amount']['null_rate']:.2%}",
          f"- 换手率非空率: {1 - m['fields']['turnover_rate']['null_rate']:.2%}",
          f"- 均价非空率: {1 - m['fields']['avg_price']['null_rate']:.2%}", "",
          "## 三、数值合理性（Wind 序列）", "",
          f"- 检查行数: {sanity_counts['rows_checked']}",
          f"- 负成交量: {sanity_counts['negative_volume']}",
          f"- 负成交额: {sanity_counts['negative_amount']}",
          f"- 换手率越界(<0 或 >100%): {sanity_counts['turnover_out_of_range']}",
          f"- 价量均价比例观察项(amount/volume/avg_price 超出 0.5~2.0；口径差异，非判废): {sanity_counts['price_volume_ratio_watch']}",
          f"- 比例轻度偏离(0.7~1.3 之外、0.5~2.0 之内)样本数: {len(ratio_watch)}",
          f"- OHLC 倒置: {sanity_counts['ohlc_inconsistent']}", "",
          "## 四、缺失与失败", "",
          f"- 主清单标的: {report['missing']['master_codes']}",
          f"- 无 Wind 序列标的: {report['missing']['codes_without_wind']}",
          f"- 状态文件失败: {report['missing']['failed_in_state']}",
          f"- 错误表记录: {report['missing']['failed_in_error_table']}", "",
          "## 五、口径与边界", "",
          "- Wind 序列为前复权(aftype=0)；新浪序列为不复权原始价；回测因子（成交额/换手率/均价）以 Wind 序列为准。",
          "- 缺失字段保留 NULL，不以估算或记忆填充；未授权备用源不主动接入。",
          "- 本存档仅用于技术候选研究、历史复测与模拟盘；不连接下单通道，不构成收益承诺或投资建议。",
    ]
    (ARCHIVE_DIR / "wind_validation.md").write_text("\n".join(L), encoding="utf-8")

    print(json.dumps({"merged": report["merged"], "sanity": sanity_counts,
                      "missing": report["missing"]}, ensure_ascii=False, indent=1))
    con.close()


if __name__ == "__main__":
    main()
