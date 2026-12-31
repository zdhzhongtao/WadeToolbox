"""单文件离线 HTML 报告渲染。

仅使用标准库 ``html`` 转义；内联 CSS，不引用任何外部 CDN、字体或脚本。
"""

from __future__ import annotations

import html
from typing import Any


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _fmt_price(value: Any) -> str:
    if value is None or float(value) <= 0.0:
        return "-"
    return f"{float(value):.2f}"


VERDICT_CN = {"buy": "偏多候选", "sell": "偏空候选", "watch": "观察"}


def _rows_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<p class="empty">本期无满足条件的记录。</p>'
    cells = []
    for row in rows:
        verdict_cn = VERDICT_CN.get(row.get("verdict", "watch"), "观察")
        cells.append(
            "<tr>"
            f"<td>{_esc(row['code'])}</td>"
            f"<td>{_esc(verdict_cn)}</td>"
            f"<td>{_esc(row['signal_kind'])}</td>"
            f"<td>{_esc(row.get('signal_dt') or '-')}</td>"
            f"<td>{_esc(_fmt_price(row.get('signal_price', 0.0)))}</td>"
            f"<td>{_esc(f'{row['strength']:.2f}')}</td>"
            f"<td>{_esc(f'{row['score']:.2f}')}</td>"
            f"<td>{_esc(row.get('verdict_reason') or '-')}</td>"
            f"<td>{_esc(row['summary'])}</td>"
            "</tr>"
        )
    header = (
        "<tr><th>代码</th><th>裁决</th><th>类别</th><th>信号日</th><th>信号价</th>"
        "<th>强度</th><th>评分</th><th>裁决依据</th><th>摘要</th></tr>"
    )
    return f"<table><thead>{header}</thead><tbody>{''.join(cells)}</tbody></table>"


def _fmt_outcome(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.2f}%"


def _ledger_open_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<p class="empty">暂无开放记录。</p>'
    header = (
        "<tr><th>代码</th><th>类别</th><th>方向</th><th>信号日期</th><th>信号价</th>"
        "<th>强度</th><th>评分</th><th>摘要</th></tr>"
    )
    cells = []
    for row in rows:
        cells.append(
            "<tr>"
            f"<td>{_esc(row.get('code'))}</td>"
            f"<td>{_esc(row.get('kind'))}</td>"
            f"<td>{_esc(row.get('direction'))}</td>"
            f"<td>{_esc(row.get('signal_dt') or '-')}</td>"
            f"<td>{_esc(row.get('signal_price', 0.0))}</td>"
            f"<td>{_esc(f'{row.get('strength', 0.0):.2f}')}</td>"
            f"<td>{_esc(f'{row.get('score', 0.0):.2f}')}</td>"
            f"<td>{_esc(row.get('note'))}</td>"
            "</tr>"
        )
    return f"<table><thead>{header}</thead><tbody>{''.join(cells)}</tbody></table>"


def _ledger_closed_html(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<p class="empty">暂无已了结记录。</p>'
    header = (
        "<tr><th>代码</th><th>类别</th><th>方向</th><th>了结类别</th><th>信号日期</th>"
        "<th>了结日期</th><th>信号价</th><th>了结价</th><th>outcome</th></tr>"
    )
    cells = []
    for row in rows:
        cells.append(
            "<tr>"
            f"<td>{_esc(row.get('code'))}</td>"
            f"<td>{_esc(row.get('kind'))}</td>"
            f"<td>{_esc(row.get('direction'))}</td>"
            f"<td>{_esc(row.get('close_kind') or '-')}</td>"
            f"<td>{_esc(row.get('signal_dt') or '-')}</td>"
            f"<td>{_esc(row.get('close_dt') or '-')}</td>"
            f"<td>{_esc(row.get('signal_price', 0.0))}</td>"
            f"<td>{_esc(row.get('close_price', 0.0))}</td>"
            f"<td>{_esc(_fmt_outcome(row.get('outcome_pct')))}</td>"
            "</tr>"
        )
    return f"<table><thead>{header}</thead><tbody>{''.join(cells)}</tbody></table>"


def _news_html(items: list[dict[str, Any]]) -> str:
    if not items:
        return '<p class="empty">本期无可用新闻背景条目。</p>'
    header = "<tr><th>日期</th><th>代码</th><th>来源</th><th>标题</th><th>标签</th><th>摘要</th></tr>"
    cells = []
    for item in items:
        cells.append(
            "<tr>"
            f"<td>{_esc(item.get('date') or '-')}</td>"
            f"<td>{_esc(item.get('code'))}</td>"
            f"<td>{_esc(item.get('source') or '-')}</td>"
            f"<td>{_esc(item.get('title') or '-')}</td>"
            f"<td>{_esc(item.get('label') or '-')}</td>"
            f"<td>{_esc(item.get('summary') or '-')}</td>"
            "</tr>"
        )
    return f"<table><thead>{header}</thead><tbody>{''.join(cells)}</tbody></table>"


def render_html(report: dict[str, Any]) -> str:
    """将日报数据结构渲染为离线 HTML 字符串。"""
    window = report["window"]
    buy = report["buy_candidates"]
    sell = report["sell_candidates"]
    watchlist = report["watchlist"]
    errors = report["errors"]

    error_html = ""
    if errors:
        items = "".join(
            f"<li>{_esc(error.get('code', '-'))}：{_esc(error.get('error', '未知错误'))}</li>"
            for error in errors
        )
        error_html = f"<section><h2>数据与分析异常</h2><ul>{items}</ul></section>"
    else:
        error_html = "<section><h2>数据与分析异常</h2><p class='empty'>无异常记录。</p></section>"

    ledger = report["ledger"]
    ledger_summary = ledger.get("summary")
    ledger_summary_html = ""
    if ledger_summary:
        avg = ledger_summary["avg_outcome_pct"]
        avg_text = _fmt_outcome(avg) if avg is not None else "-"
        ledger_summary_html = (
            f"<p class='meta'>开放 {_esc(ledger_summary['open'])}　已了结 {_esc(ledger_summary['closed'])}　"
            f"盈利 {_esc(ledger_summary['wins'])}　亏损 {_esc(ledger_summary['losses'])}　"
            f"平均 outcome {_esc(avg_text)}　（{_esc(ledger_summary['note'])}）</p>"
        )
    ledger_html = (
        "<section><h2>台账跟踪（历史候选记录，复盘参考）</h2>"
        f"{ledger_summary_html}"
        "<h3>开放记录</h3>"
        f"{_ledger_open_html(ledger['open'])}"
        "<h3>近期已了结记录</h3>"
        f"{_ledger_closed_html(ledger['closed'])}"
        "</section>"
    )

    news = report["news"]
    news_html_block = (
        "<section><h2>新闻背景（外部信息，非技术信号）</h2>"
        "<p class='notice'>情绪标签来自外部导出文件，仅供上下文参考，不构成买卖依据。</p>"
        f"{_news_html(news['items'])}"
        "</section>"
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>缠论买卖点扫描日报 {_esc(report['report_date'])}</title>
<style>
  body {{ font-family: -apple-system, "Microsoft YaHei", sans-serif; margin: 0; padding: 24px; color: #222; background: #f7f7f5; }}
  main {{ max-width: 960px; margin: 0 auto; background: #fff; padding: 24px; border-radius: 12px; }}
  h1 {{ font-size: 22px; margin: 0 0 12px; }}
  h2 {{ font-size: 17px; margin: 24px 0 10px; border-left: 4px solid #4a6fa5; padding-left: 8px; }}
  h3 {{ font-size: 15px; margin: 14px 0 8px; color: #444; }}
  .meta {{ color: #555; font-size: 13px; line-height: 1.8; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
  th {{ background: #f0f3f7; }}
  .empty {{ color: #777; }}
  .risk {{ margin-top: 24px; padding: 14px; background: #fdf3f3; border: 1px solid #ecc; border-radius: 8px; font-size: 13px; line-height: 1.8; }}
  .notice {{ font-size: 12px; color: #777; }}
</style>
</head>
<body>
<main>
  <h1>缠论买卖点扫描日报（{_esc(report['report_date'])}）</h1>
  <p class="meta">周期：{_esc(window.get('period', '-'))}　数据窗口：{_esc(window.get('begin_date', '-'))} ~ {_esc(window.get('end_date', '-'))}　历史天数：{_esc(window.get('history_days', '-'))}<br>
  {f"最新 K 线日期：{_esc(window.get('available_data_end_date'))}<br>" if window.get('available_data_end_date') else ""}
  {f"信号时效：仅列 {_esc(window.get('signal_cutoff_date'))} 起最近 {_esc(str(window.get('recent_signal_trading_days', 3)))} 个交易日的新候选；台账仍保留全量历史信号。<br>" if window.get('signal_cutoff_date') else ""}
  生成时间：{_esc(report['generated_at'])}<br>
  <span class="notice">以下均为技术分析候选信号，不构成投资建议。</span></p>

  <section>
    <h2>买点候选</h2>
    <h3>buy1</h3>
    {_rows_html(buy['buy1'])}
    <h3>buy2</h3>
    {_rows_html(buy['buy2'])}
  </section>

  <section>
    <h2>卖点候选</h2>
    <h3>sell1</h3>
    {_rows_html(sell['sell1'])}
    <h3>sell2</h3>
    {_rows_html(sell['sell2'])}
  </section>

  <section>
    <h2>观察名单</h2>
    {_rows_html(watchlist)}
  </section>

  {ledger_html}

  {news_html_block}

  {error_html}

  <section class="risk">
    <h2>风险提示</h2>
    <p>{_esc(report['disclaimer'])}</p>
  </section>
</main>
</body>
</html>"""
    return html_doc
