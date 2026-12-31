"""日报数据结构与 Markdown 渲染。

措辞一律使用"候选"，禁止出现"建议买入 / 建议卖出 / 目标价"等确定性投资建议表述。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable

from chanlunascan.screening.scoring import Candidate

DISCLAIMER = (
    "风险免责声明：本报告基于缠论技术分析生成，所列信号均为技术分析候选，"
    "不构成任何证券买卖建议、投资咨询或收益承诺；报告不含基本面分析与仓位风控。"
    "市场存在不确定性，信号可能滞后或失效，历史形态不代表未来表现。"
    "台账历史统计不代表未来表现，新闻背景不构成买卖依据。"
    "投资者应自行独立判断并承担交易风险，据此操作风险自担。"
)

BUY_KINDS = ("buy1", "buy2")
SELL_KINDS = ("sell1", "sell2")


def _candidate_dict(candidate: Candidate) -> dict[str, Any]:
    return {
        "code": candidate.code,
        "name": candidate.name,
        "signal_kind": candidate.signal_kind,
        "direction": candidate.direction,
        "verdict": candidate.verdict,
        "verdict_reason": candidate.verdict_reason,
        "strength": round(candidate.strength, 4),
        "score": round(candidate.score, 4),
        "summary": candidate.summary,
        "signal_dt": candidate.signal_dt,
        "signal_price": round(candidate.signal_price, 4),
        "news_factor": round(candidate.news_factor, 4),
    }


VERDICT_CN: dict[str, str] = {"buy": "偏多候选", "sell": "偏空候选", "watch": "观察"}


def _default_ledger() -> dict[str, Any]:
    return {"open": [], "closed": [], "summary": None}


def build_report(
    candidates: Iterable[Candidate],
    watchlist: Iterable[Candidate],
    errors: Iterable[dict[str, Any]],
    window: dict[str, Any],
    report_date: str | None = None,
    ledger: dict[str, Any] | None = None,
    news: dict[str, Any] | None = None,
    holding_codes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """组装日报数据结构：按裁决方向分买点榜、卖点榜、观察名单、台账、新闻、错误区与免责声明。

    卖点候选仅当代码属于持仓集合 ``holding_codes`` 时进入卖榜；非持仓标的只评估买点，
    其卖点候选降级至观察名单。
    """
    buy: dict[str, list[dict[str, Any]]] = {"buy1": [], "buy2": []}
    sell: dict[str, list[dict[str, Any]]] = {"sell1": [], "sell2": []}
    watch_rows: list[dict[str, Any]] = []
    holding = {code for code in (holding_codes or [])}

    ordered = list(candidates) + list(watchlist)
    for candidate in ordered:
        row = _candidate_dict(candidate)
        if candidate.direction == "buy" and candidate.verdict == "buy":
            buy[candidate.signal_kind].append(row)
        elif (
            candidate.direction == "sell"
            and candidate.verdict == "sell"
            and candidate.code in holding
        ):
            sell[candidate.signal_kind].append(row)
        else:
            watch_rows.append(row)

    return {
        "report_date": report_date or dt.date.today().isoformat(),
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": window,
        "buy_candidates": buy,
        "sell_candidates": sell,
        "watchlist": watch_rows,
        "errors": [dict(error) for error in errors],
        "ledger": ledger or _default_ledger(),
        "news": news or {"factor_by_code": {}, "items": []},
        "disclaimer": DISCLAIMER,
    }


def _fmt_price(value: Any) -> str:
    if value is None or float(value) <= 0.0:
        return "-"
    return f"{float(value):.2f}"


def _table(rows: list[dict[str, Any]]) -> str:
    headers = ["代码", "裁决", "类别", "信号日", "信号价", "强度", "评分", "裁决依据", "摘要"]
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    for row in rows:
        verdict_cn = VERDICT_CN.get(row.get("verdict", "watch"), VERDICT_CN["watch"])
        lines.append(
            "| {code} | {verdict} | {kind} | {dt} | {price} | {strength:.2f} | {score:.2f} | {reason} | {summary} |".format(
                code=row["code"],
                verdict=verdict_cn,
                kind=row["signal_kind"],
                dt=row.get("signal_dt") or "-",
                price=_fmt_price(row.get("signal_price", 0.0)),
                strength=row["strength"],
                score=row["score"],
                reason=row.get("verdict_reason") or "-",
                summary=row["summary"],
            )
        )
    return "\n".join(lines)


def _fmt_outcome(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.2f}%"


def _ledger_open_table(rows: list[dict[str, Any]]) -> str:
    headers = ["代码", "类别", "方向", "信号日期", "信号价", "强度", "评分", "摘要"]
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    for row in rows:
        lines.append(
            "| {code} | {kind} | {direction} | {dt} | {price} | {strength:.2f} | {score:.2f} | {note} |".format(
                code=row.get("code", ""),
                kind=row.get("kind", ""),
                direction=row.get("direction", ""),
                dt=row.get("signal_dt") or "-",
                price=row.get("signal_price", 0.0),
                strength=row.get("strength", 0.0),
                score=row.get("score", 0.0),
                note=row.get("note", ""),
            )
        )
    return "\n".join(lines)


def _ledger_closed_table(rows: list[dict[str, Any]]) -> str:
    headers = ["代码", "类别", "方向", "了结类别", "信号日期", "了结日期", "信号价", "了结价", "outcome"]
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    for row in rows:
        lines.append(
            "| {code} | {kind} | {direction} | {close_kind} | {dt} | {close_dt} | {price} | {close_price} | {outcome} |".format(
                code=row.get("code", ""),
                kind=row.get("kind", ""),
                direction=row.get("direction", ""),
                close_kind=row.get("close_kind") or "-",
                dt=row.get("signal_dt") or "-",
                close_dt=row.get("close_dt") or "-",
                price=row.get("signal_price", 0.0),
                close_price=row.get("close_price", 0.0),
                outcome=_fmt_outcome(row.get("outcome_pct")),
            )
        )
    return "\n".join(lines)


def _news_table(items: list[dict[str, Any]]) -> str:
    headers = ["日期", "代码", "来源", "标题", "标签", "摘要"]
    lines = ["| " + " | ".join(headers) + " |", "|" + " --- |" * len(headers)]
    for item in items:
        lines.append(
            "| {date} | {code} | {source} | {title} | {label} | {summary} |".format(
                date=item.get("date") or "-",
                code=item.get("code", ""),
                source=item.get("source") or "-",
                title=item.get("title") or "-",
                label=item.get("label") or "-",
                summary=item.get("summary") or "-",
            )
        )
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    """渲染 Markdown 日报文本。"""
    window = report["window"]
    parts: list[str] = []
    parts.append(f"# 缠论买卖点扫描日报（{report['report_date']}）")
    parts.append("")
    parts.append(
        f"- 周期：{window.get('period', '-')}　数据窗口：{window.get('begin_date', '-')} ~ "
        f"{window.get('end_date', '-')}　历史天数：{window.get('history_days', '-')}"
    )
    if window.get("available_data_end_date"):
        parts.append(f"- 最新 K 线日期：{window['available_data_end_date']}")
    if window.get("signal_cutoff_date"):
        parts.append(
            f"- 信号时效：仅列 {window.get('signal_cutoff_date')} 起最近 "
            f"{window.get('recent_signal_trading_days', 3)} 个交易日的新候选；台账仍保留全量历史信号。"
        )
    parts.append("- 说明：以下均为技术分析候选信号，不构成投资建议。")
    parts.append("")

    buy = report["buy_candidates"]
    parts.append("## 买点候选")
    if any(buy[k] for k in BUY_KINDS):
        for kind in BUY_KINDS:
            if buy[kind]:
                parts.append(f"### {kind}")
                parts.append(_table(buy[kind]))
                parts.append("")
    else:
        parts.append("本期无满足过滤条件的买点候选。")
        parts.append("")

    sell = report["sell_candidates"]
    parts.append("## 卖点候选")
    if any(sell[k] for k in SELL_KINDS):
        for kind in SELL_KINDS:
            if sell[kind]:
                parts.append(f"### {kind}")
                parts.append(_table(sell[kind]))
                parts.append("")
    else:
        parts.append("本期无满足过滤条件的卖点候选。")
        parts.append("")

    watchlist = report["watchlist"]
    parts.append("## 观察名单")
    if watchlist:
        parts.append(_table(watchlist))
    else:
        parts.append("本期无列入观察名单的候选。")
    parts.append("")

    ledger = report["ledger"]
    parts.append("## 台账跟踪（历史候选记录，复盘参考）")
    summary = ledger.get("summary")
    if summary:
        avg = summary["avg_outcome_pct"]
        avg_text = _fmt_outcome(avg) if avg is not None else "-"
        parts.append(
            f"- 开放 {summary['open']}　已了结 {summary['closed']}　盈利 {summary['wins']}　"
            f"亏损 {summary['losses']}　平均 outcome {avg_text}　（{summary['note']}）"
        )
    if ledger["open"]:
        parts.append("### 开放记录")
        parts.append(_ledger_open_table(ledger["open"]))
        parts.append("")
    if ledger["closed"]:
        parts.append("### 近期已了结记录")
        parts.append(_ledger_closed_table(ledger["closed"]))
        parts.append("")
    if not ledger["open"] and not ledger["closed"]:
        parts.append("本期暂无台账记录。")
        parts.append("")

    news = report["news"]
    parts.append("## 新闻背景（外部信息，非技术信号）")
    parts.append("情绪标签来自外部导出文件，仅供上下文参考，不构成买卖依据。")
    if news["items"]:
        parts.append(_news_table(news["items"]))
    else:
        parts.append("本期无可用新闻背景条目。")
    parts.append("")

    errors = report["errors"]
    parts.append("## 数据与分析异常")
    if errors:
        for error in errors:
            parts.append(f"- {error.get('code', '-')}：{error.get('error', '未知错误')}")
    else:
        parts.append("无异常记录。")
    parts.append("")

    parts.append("## 风险提示")
    parts.append(report["disclaimer"])
    parts.append("")
    return "\n".join(parts)
