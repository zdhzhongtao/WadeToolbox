"""多策略选优对比报告生成器（离线纯函数，不读文件、不联网）。

输出 Markdown 与单文件 HTML 对比报告。HTML 内联 CSS / SVG 折线，不引用任何外部
http/https/cdn/字体资源。所有缺字段 / ``None`` 指标展示 ``-``，不报错。
"""

from __future__ import annotations

import html
from typing import Any, Optional

DISCLAIMER = (
    "风险免责声明：本报告为历史行情离线模拟回测结果，历史表现不代表未来收益；"
    "所有成交均为本地模拟记账，不接入交易账户、不产生真实委托；报告不构成任何"
    "证券买卖建议、投资咨询或收益承诺。投资者应自行独立判断并承担交易风险。"
)

_COLUMNS = (
    ("name", "策略"),
    ("score", "综合分"),
    ("recommended", "推荐"),
    ("trade_count", "交易笔数"),
    ("win_rate", "胜率"),
    ("profit_factor", "盈亏因子"),
    ("max_drawdown", "最大回撤"),
    ("total_return", "总收益"),
    ("final_equity", "期末净值"),
)


def _none_dash(value: Any) -> str:
    return "-" if value is None else str(value)


def _fmt_score(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return _none_dash(value)


def _fmt_count(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{int(float(value))}"
    except (TypeError, ValueError):
        return _none_dash(value)


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value) * 100:.2f}%"
    except (TypeError, ValueError):
        return _none_dash(value)


def _fmt_factor(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return _none_dash(value)


def _fmt_equity(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return _none_dash(value)


def _stats(result: dict[str, Any]) -> dict[str, Any]:
    stats = result.get("stats")
    return stats if isinstance(stats, dict) else {}


def _row_cells(result: dict[str, Any]) -> dict[str, str]:
    stats = _stats(result)
    return {
        "name": str(result.get("name") or result.get("profile_id") or "-"),
        "score": _fmt_score(result.get("score")),
        "recommended": "★ 推荐" if result.get("recommended") else "",
        "trade_count": _fmt_count(stats.get("trade_count")),
        "win_rate": _fmt_pct(stats.get("win_rate")),
        "profit_factor": _fmt_factor(stats.get("profit_factor")),
        "max_drawdown": _fmt_pct(stats.get("max_drawdown")),
        "total_return": _fmt_pct(stats.get("total_return")),
        "final_equity": _fmt_equity(stats.get("final_equity")),
    }


def _meta_line(meta: dict[str, Any], key: str, label: str) -> str:
    value = meta.get(key)
    if value is None or value == "":
        value = "-"
    return f"{label}：{value}"


def render_compare_markdown(
    results: list[dict], meta: dict, benchmark: Optional[dict] = None
) -> str:
    """渲染 Markdown 对比报告；``results`` 已按 score 降序，保持原序。"""
    lines: list[str] = []
    lines.append("# 多策略离线回测对比报告")
    lines.append("")
    lines.append("## 样本区间")
    lines.append(_meta_line(meta, "begin_date", "起始日期"))
    lines.append(_meta_line(meta, "end_date", "结束日期"))
    lines.append(_meta_line(meta, "universe_size", "标的数量"))
    lines.append(_meta_line(meta, "period", "周期"))
    lines.append(_meta_line(meta, "generated_at", "生成时间"))
    lines.append(_meta_line(meta, "benchmark_code", "基准代码"))
    linked_enabled = meta.get("linked_enabled")
    lines.append(f"级别联立：{'开启' if linked_enabled else '关闭'}"
                 f"（大周期 {meta.get('higher_period') or '-'}）")
    data_note = meta.get("data_note")
    if data_note:
        lines.append(f"数据缺口说明：{data_note}")
    lines.append("")

    lines.append("## 策略排名")
    header = "| " + " | ".join(label for _, label in _COLUMNS) + " |"
    sep = "| " + " | ".join("---" for _ in _COLUMNS) + " |"
    lines.append(header)
    lines.append(sep)
    for result in results:
        cells = _row_cells(result)
        lines.append("| " + " | ".join(cells[key] for key, _ in _COLUMNS) + " |")
    lines.append("")

    if benchmark:
        summary = benchmark.get("summary") or {}
        strategy = benchmark.get("strategy") or {}
        lines.append("## 基准对照")
        lines.append(f"基准代码：{benchmark.get('code') or '-'}")
        if strategy.get("name"):
            lines.append(f"对照策略：{strategy['name']}")
        lines.append(f"基准总收益：{_fmt_pct(summary.get('benchmark_total_return'))}")
        lines.append(f"策略总收益：{_fmt_pct(summary.get('strategy_total_return'))}")
        lines.append(f"超额收益：{_fmt_pct(summary.get('excess_return'))}")
        lines.append(f"基准期末净值：{_fmt_equity(summary.get('benchmark_final_equity'))}")
        lines.append(f"策略期末净值：{_fmt_equity(summary.get('strategy_final_equity'))}")
        lines.append("")

    lines.append("## 策略数量")
    lines.append(str(len(results)))
    lines.append("")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# HTML 渲染
# --------------------------------------------------------------------------- #


_PALETTE = ["#2563eb", "#16a34a", "#d97706", "#7c3aed", "#0891b2", "#db2777"]


def _collect_equity_points(
    results: list[dict], benchmark: Optional[dict]
) -> tuple[list[str], dict[str, list[tuple[str, float]]]]:
    """收集日期轴与各曲线净值；返回 (dates, series)。"""
    dates: list[str] = []
    seen: set[str] = set()
    series: dict[str, list[tuple[str, float]]] = {}

    for idx, result in enumerate(results):
        curve = result.get("equity_curve") or []
        name = str(result.get("name") or result.get("profile_id") or f"策略{idx + 1}")
        points: list[tuple[str, float]] = []
        for item in curve:
            if not isinstance(item, dict):
                continue
            date = item.get("date")
            if date is None:
                date = item.get("dt")
            date = "" if date is None else str(date)
            equity = item.get("equity")
            if equity is None:
                continue
            try:
                equity_f = float(equity)
            except (TypeError, ValueError):
                continue
            points.append((date, equity_f))
            if date and date not in seen:
                seen.add(date)
                dates.append(date)
        series[name] = points

    if benchmark and isinstance(benchmark.get("curve"), list):
        points: list[tuple[str, float]] = []
        for item in benchmark["curve"]:
            if not isinstance(item, dict):
                continue
            date = item.get("date")
            if date is None:
                date = item.get("dt")
            date = "" if date is None else str(date)
            equity = item.get("equity")
            if equity is None:
                continue
            try:
                equity_f = float(equity)
            except (TypeError, ValueError):
                continue
            points.append((date, equity_f))
            if date and date not in seen:
                seen.add(date)
                dates.append(date)
        series["基准"] = points

    dates.sort()
    return dates, series


def _render_svg(
    dates: list[str], series: dict[str, list[tuple[str, float]]]
) -> str:
    width, height = 720, 280
    pad_left, pad_right, pad_top, pad_bottom = 56, 16, 16, 36
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    all_values = [value for points in series.values() for _, value in points]
    if not dates or not all_values:
        return (
            f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">'
            f'<text x="{pad_left}" y="{pad_top + 20}" fill="#64748b">暂无净值曲线数据</text></svg>'
        )

    vmin = min(all_values)
    vmax = max(all_values)
    if vmin == vmax:
        vmin -= 1.0
        vmax += 1.0
    vspan = vmax - vmin

    def x_pos(index: int) -> float:
        if len(dates) == 1:
            return pad_left + plot_w / 2
        return pad_left + plot_w * index / (len(dates) - 1)

    def y_pos(value: float) -> float:
        return pad_top + plot_h * (1.0 - (value - vmin) / vspan)

    parts: list[str] = [
        f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" '
        f'role="img" aria-label="策略净值对比折线图">'
    ]
    # 网格线与 Y 轴刻度
    for tick in range(5):
        value = vmin + vspan * tick / 4
        y = y_pos(value)
        parts.append(
            f'<line x1="{pad_left}" y1="{y:.1f}" x2="{pad_left + plot_w}" y2="{y:.1f}" '
            f'stroke="#e2e8f0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad_left - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#64748b">{value:.0f}</text>'
        )
    # X 轴日期标签（稀疏）
    label_step = max(1, len(dates) // 6)
    for idx, date in enumerate(dates):
        if idx % label_step != 0:
            continue
        parts.append(
            f'<text x="{x_pos(idx):.1f}" y="{height - 12}" text-anchor="middle" '
            f'font-size="10" fill="#64748b">{html.escape(date)}</text>'
        )

    for idx, (name, points) in enumerate(series.items()):
        color = "#94a3b8" if name == "基准" else _PALETTE[idx % len(_PALETTE)]
        dashed = ' stroke-dasharray="6,4"' if name == "基准" else ""
        ordered = sorted(points, key=lambda item: item[0])
        polyline = []
        for date, value in ordered:
            if date not in dates:
                continue
            x = x_pos(dates.index(date))
            y = y_pos(value)
            polyline.append(f"{x:.1f},{y:.1f}")
        if polyline:
            parts.append(
                f'<polyline points="{" ".join(polyline)}" fill="none" stroke="{color}" '
                f'stroke-width="2"{dashed}/>'
            )

    parts.append("</svg>")
    return "".join(parts)


def render_compare_html(
    results: list[dict], meta: dict, benchmark: Optional[dict] = None
) -> str:
    """渲染单文件 HTML 对比报告（内联 CSS / SVG，无外部资源）。"""
    dates, series = _collect_equity_points(results, benchmark)
    svg = _render_svg(dates, series)

    rows_html: list[str] = []
    for result in results:
        cells = _row_cells(result)
        recommended = bool(result.get("recommended"))
        row_class = ' class="recommended"' if recommended else ""
        badge = (
            '<span style="display:inline-block;margin-left:6px;padding:1px 8px;border-radius:999px;'
            'background:#2563eb;color:#fff;font-size:11px;">★ 推荐</span>'
            if recommended else ""
        )
        rows_html.append(
            "<tr" + row_class + ">"
            f"<td>{html.escape(cells['name'])}{badge}</td>"
            f"<td>{html.escape(cells['score'])}</td>"
            f"<td>{html.escape(cells['recommended'])}</td>"
            f"<td>{html.escape(cells['trade_count'])}</td>"
            f"<td>{html.escape(cells['win_rate'])}</td>"
            f"<td>{html.escape(cells['profit_factor'])}</td>"
            f"<td>{html.escape(cells['max_drawdown'])}</td>"
            f"<td>{html.escape(cells['total_return'])}</td>"
            f"<td>{html.escape(cells['final_equity'])}</td>"
            "</tr>"
        )

    headers = "".join(f"<th>{html.escape(label)}</th>" for _, label in _COLUMNS)

    bench_summary = benchmark.get("summary") if benchmark else None
    bench_section = ""
    if benchmark:
        summary = bench_summary or {}
        strategy = benchmark.get("strategy") or {}
        strategy_line = (
            f'<li>对照策略：{html.escape(str(strategy.get("name") or "-"))}</li>'
            if strategy.get("name") else ""
        )
        bench_section = f"""
        <section class="benchmark">
          <h2>基准对照</h2>
          <p>基准代码：{html.escape(str(benchmark.get('code') or '-'))}</p>
          <ul>
            {strategy_line}
            <li>基准总收益：{html.escape(_fmt_pct(summary.get('benchmark_total_return')))}</li>
            <li>策略总收益：{html.escape(_fmt_pct(summary.get('strategy_total_return')))}</li>
            <li>超额收益：{html.escape(_fmt_pct(summary.get('excess_return')))}</li>
            <li>基准期末净值：{html.escape(_fmt_equity(summary.get('benchmark_final_equity')))}</li>
            <li>策略期末净值：{html.escape(_fmt_equity(summary.get('strategy_final_equity')))}</li>
          </ul>
        </section>"""

    legend_items: list[str] = []
    for idx, name in enumerate(series.keys()):
        color = "#94a3b8" if name == "基准" else _PALETTE[idx % len(_PALETTE)]
        legend_items.append(
            f'<span class="legend-item"><i style="background:{color}"></i>'
            f"{html.escape(name)}</span>"
        )

    data_note = meta.get("data_note")
    data_note_html = (
        f'<p class="note">数据缺口说明：{html.escape(str(data_note))}</p>'
        if data_note else '<p class="note">数据缺口说明：-</p>'
    )

    linked_enabled = meta.get("linked_enabled")
    linked_text = (
        f"{'开启' if linked_enabled else '关闭'}（大周期 {html.escape(str(meta.get('higher_period') or '-'))}）"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>多策略离线回测对比报告</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; padding: 24px; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; background: #f8fafc; color: #0f172a; }}
  h1 {{ font-size: 22px; margin: 0 0 16px; }}
  h2 {{ font-size: 16px; margin: 20px 0 10px; }}
  section {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
  .meta p {{ margin: 4px 0; font-size: 13px; color: #334155; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 13px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #e2e8f0; text-align: right; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ color: #64748b; font-weight: 600; }}
  tr.recommended {{ background: #eff6ff; }}
  tr.recommended td:first-child {{ font-weight: 600; }}
  .chart {{ overflow-x: auto; }}
  .legend {{ margin-top: 10px; display: flex; flex-wrap: wrap; gap: 12px; }}
  .legend-item {{ font-size: 12px; color: #334155; }}
  .legend-item i {{ display: inline-block; width: 14px; height: 3px; margin-right: 6px; vertical-align: middle; }}
  .benchmark ul {{ margin: 6px 0; padding-left: 18px; }}
  .benchmark li {{ font-size: 13px; margin: 4px 0; }}
  .note {{ font-size: 12px; color: #64748b; }}
  .disclaimer {{ font-size: 12px; color: #475569; line-height: 1.7; }}
</style>
</head>
<body>
  <h1>多策略离线回测对比报告</h1>

  <section class="meta">
    <p>起始日期：{html.escape(str(meta.get('begin_date') or '-'))}</p>
    <p>结束日期：{html.escape(str(meta.get('end_date') or '-'))}</p>
    <p>标的数量：{html.escape(str(meta.get('universe_size') if meta.get('universe_size') is not None else '-'))}</p>
    <p>周期：{html.escape(str(meta.get('period') or '-'))}</p>
    <p>生成时间：{html.escape(str(meta.get('generated_at') or '-'))}</p>
    <p>基准代码：{html.escape(str(meta.get('benchmark_code') or '-'))}</p>
    <p>级别联立：{linked_text}</p>
    {data_note_html}
  </section>

  <section>
    <h2>策略排名（共 {len(results)} 个策略）</h2>
    <table>
      <thead><tr>{headers}</tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>
  </section>

  <section class="chart">
    <h2>净值对比</h2>
    {svg}
    <div class="legend">{''.join(legend_items)}</div>
  </section>

  {bench_section}

  <section>
    <p class="disclaimer">{html.escape(DISCLAIMER)}</p>
  </section>
</body>
</html>"""
