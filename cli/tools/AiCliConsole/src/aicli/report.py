"""Self-contained offline HTML usage report generator."""

from __future__ import annotations

import html
import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .usage.pricetable import PriceTable
from .usage.store import UsageStore


def _sanitize_json_values(obj: Any) -> Any:
    """Replace non-finite floats with None so embedded JSON can never contain NaN/Infinity."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _sanitize_json_values(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json_values(v) for v in obj]
    return obj


def _safe_json_for_script(obj: Any) -> str:
    """Serialize for inline <script>: escape `<` (covers </ and <!--) and JS line separators."""
    raw = json.dumps(_sanitize_json_values(obj), ensure_ascii=False, allow_nan=False)
    return (
        raw.replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _fmt_num(n: Any) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "0"


def _render_usage_rows(rows: list[dict[str, Any]]) -> str:
    """Server-side pre-rendered day rows so the report table is readable without JavaScript."""
    if not rows:
        return '<tr><td colspan="9" class="muted">当前区间暂无记录</td></tr>'
    parts: list[str] = []
    for r in rows:
        hit = f"{float(r.get('cache_hit_rate') or 0) * 100:.1f}%"
        if r.get("cost") is None:
            cost_cell = '<span class="badge-warn">未配置价格</span>'
        else:
            cost_cell = html.escape(str(r.get("cost_label") or ""))
        parts.append(
            "<tr>"
            f"<td>{html.escape(str(r.get('key', '')))}</td>"
            f'<td class="num">{_fmt_num(r.get("events"))}</td>'
            f'<td class="num">{_fmt_num(r.get("input_tokens"))}</td>'
            f'<td class="num">{_fmt_num(r.get("cache_read_tokens"))}</td>'
            f'<td class="num">{_fmt_num(r.get("cache_write_tokens"))}</td>'
            f'<td class="num">{_fmt_num(r.get("output_tokens"))}</td>'
            f'<td class="num"><strong>{_fmt_num(r.get("total_tokens"))}</strong></td>'
            f'<td class="num">{hit}</td>'
            f'<td class="num">{cost_cell}</td>'
            "</tr>"
        )
    return "".join(parts)


def _fmt_tokens_short(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def generate_html_report(
    store: UsageStore,
    price_table: PriceTable,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    out_path: Path | None = None,
    reports_dir: Path | None = None,
) -> Path:
    views = {
        dim: store.query_summary(
            group_by=dim,
            date_from=date_from,
            date_to=date_to,
            price_table=price_table,
        )
        for dim in ("day", "tool", "model", "project")
    }
    totals = views["day"]["totals"]
    unrec_total = views["day"]["unrecognized_lines"]
    unrec_by_tool = views["day"]["unrecognized_by_tool"]
    top_project = views["project"]["rows"][0]["key"] if views["project"]["rows"] else "暂无"
    top_tool = views["tool"]["rows"][0]["key"] if views["tool"]["rows"] else "暂无"

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    range_label = f"{date_from or '全部起始'} 至 {date_to or '最新'}"
    prices_updated = price_table.updated_at or "尚未配置价格表"

    # Prepare embedded data (strictly numeric usage & metadata, zero keys or prompt text)
    payload = {
        "range": range_label,
        "generated_at": generated_at,
        "prices_updated_at": prices_updated,
        "views": views,
        "prices": [p.to_dict() for p in sorted(price_table.prices.values(), key=lambda x: x.model)],
        "unrecognized_by_tool": unrec_by_tool,
    }

    total_tokens_val = int(totals["total_tokens"])
    hit_rate_pct = f"{totals['cache_hit_rate'] * 100:.1f}%"
    cost_display = html.escape(str(totals["cost_label"]))

    # Pre-render compact SVG daily chart for no-JS readability as well
    day_rows = views["day"]["rows"][-30:]
    svg_chart = _build_daily_svg(day_rows)
    tool_bars_html = _build_tool_bars(views["tool"]["rows"], total_tokens_val)
    day_rows_html = _render_usage_rows(views["day"]["rows"])

    price_rows_html = ""
    if price_table.prices:
        for p in sorted(price_table.prices.values(), key=lambda x: x.model):
            price_rows_html += (
                f"<tr><td><code>{html.escape(p.model)}</code></td>"
                f"<td class='num'>¥{p.input_price:.4f}</td>"
                f"<td class='num'>¥{p.output_price:.4f}</td>"
                f"<td class='num'>¥{p.cache_read_price:.4f}</td>"
                f"<td class='num'>¥{p.cache_write_price:.4f}</td></tr>\n"
            )
    else:
        price_rows_html = (
            "<tr><td colspan='5' class='muted'>尚未配置任何模型单价；可使用 "
            "<code>aicli price set &lt;model&gt; --input X --output Y</code> 录入。</td></tr>"
        )

    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI CLI 用量报告 · {html.escape(range_label)}</title>
<style>
  :root {{
    --bg: #f6f7f9;
    --card: #ffffff;
    --ink: #1a202c;
    --muted: #5a6577;
    --line: #e2e6ec;
    --th-bg: #fafbfc;
    --code-bg: #f1f5f9;
    --track-bg: #edf0f5;
    --grid: #e2e8f0;
    --axis: #64748b;
    --accent: #2563eb;
    --accent-soft: #eff6ff;
    --warn: #b45309;
    --warn-bg: #fffbeb;
    --warn-border: #fde68a;
    --ok: #047857;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #0b1120;
      --card: #111827;
      --ink: #f1f5f9;
      --muted: #94a3b8;
      --line: #243247;
      --th-bg: #182235;
      --code-bg: #1e293b;
      --track-bg: #1e293b;
      --grid: #243247;
      --axis: #94a3b8;
      --accent: #60a5fa;
      --accent-soft: #1e2a5a;
      --warn: #fbbf24;
      --warn-bg: #312008;
      --warn-border: #78350f;
      --ok: #34d399;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 28px 20px 56px;
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  header {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: flex-end;
    gap: 12px;
    margin-bottom: 22px;
    border-bottom: 1px solid var(--line);
    padding-bottom: 14px;
  }}
  h1 {{ margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.01em; }}
  .subtitle {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
  .meta {{ color: var(--muted); font-size: 12px; text-align: right; }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(195px, 1fr));
    gap: 12px;
    margin-bottom: 18px;
  }}
  .kpi {{
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 14px 16px;
  }}
  .kpi-label {{ color: var(--muted); font-size: 12px; }}
  .kpi-value {{ font-size: 24px; font-weight: 700; margin-top: 4px; font-variant-numeric: tabular-nums; }}
  .kpi-sub {{ color: var(--muted); font-size: 12px; margin-top: 4px; }}
  .grid-2 {{
    display: grid;
    grid-template-columns: 2fr 1fr;
    gap: 14px;
    margin-bottom: 18px;
  }}
  @media (max-width: 820px) {{ .grid-2 {{ grid-template-columns: 1fr; }} }}
  .card {{
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 16px 18px;
    margin-bottom: 16px;
  }}
  .card h2 {{ margin: 0 0 12px; font-size: 15px; font-weight: 600; }}
  .tabs {{ display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }}
  .tab-btn {{
    border: 1px solid var(--line);
    background: var(--card);
    color: var(--ink);
    padding: 6px 14px;
    border-radius: 6px;
    font-size: 13px;
    cursor: pointer;
  }}
  .tab-btn.active {{
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: left; }}
  th {{ color: var(--muted); font-weight: 600; font-size: 12px; background: var(--th-bg); }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; font-family: var(--mono); }}
  tr:last-child td {{ border-bottom: none; }}
  .badge-warn {{
    display: inline-block;
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 11px;
    background: var(--warn-bg);
    color: var(--warn);
    border: 1px solid var(--warn-border);
  }}
  .bar-row {{ margin-bottom: 10px; }}
  .bar-head {{ display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 4px; }}
  .bar-track {{ height: 10px; background: var(--track-bg); border-radius: 999px; overflow: hidden; }}
  .bar-fill {{ height: 100%; background: var(--accent); border-radius: 999px; }}
  .note {{
    font-size: 12px;
    color: var(--muted);
    border-top: 1px solid var(--line);
    padding-top: 12px;
    margin-top: 12px;
  }}
  .muted {{ color: var(--muted); }}
  code {{ font-family: var(--mono); font-size: 12px; background: var(--code-bg); padding: 1px 5px; border-radius: 4px; }}
  svg {{ width: 100%; height: auto; display: block; }}
  svg rect.bar {{ transition: opacity 120ms ease; }}
  svg rect.bar:hover {{ opacity: 0.78; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>AI CLI 控制台 · 本地 Token 用量报告</h1>
      <div class="subtitle">统计区间：{html.escape(range_label)} ｜ 全部数据来自本机离线日志解析，不含任何密钥或对话正文</div>
    </div>
    <div class="meta">
      <div>生成时间：{html.escape(generated_at)}</div>
      <div>价格表更新：{html.escape(prices_updated)}</div>
    </div>
  </header>

  <section class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">总 Token</div>
      <div class="kpi-value">{_fmt_tokens_short(total_tokens_val)}</div>
      <div class="kpi-sub">精确值 {total_tokens_val:,} · 共 {int(totals['events']):,} 条去重事件</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">估算成本（仅供参考）</div>
      <div class="kpi-value" style="font-size:20px;">{cost_display}</div>
      <div class="kpi-sub">未配置单价的模型数：{len(totals['unpriced_models'])}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">缓存命中率</div>
      <div class="kpi-value">{hit_rate_pct}</div>
      <div class="kpi-sub">缓存读 {int(totals['cache_read_tokens']):,}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">最活跃项目</div>
      <div class="kpi-value" style="font-size:20px;">{html.escape(str(top_project))}</div>
      <div class="kpi-sub">主力工具：{html.escape(str(top_tool))}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">未识别行数</div>
      <div class="kpi-value" style="color:{'var(--warn)' if unrec_total > 0 else 'var(--ok)'};">{unrec_total:,}</div>
      <div class="kpi-sub">claude:{unrec_by_tool.get('claude', 0)} · codex:{unrec_by_tool.get('codex', 0)} · kimi:{unrec_by_tool.get('kimi', 0)}</div>
    </div>
  </section>

  <div class="grid-2">
    <div class="card">
      <h2>每日 Token 趋势（最近 30 个有记录日）</h2>
      {svg_chart}
    </div>
    <div class="card">
      <h2>按工具占比</h2>
      {tool_bars_html}
    </div>
  </div>

  <div class="card">
    <div class="tabs" role="tablist">
      <button class="tab-btn active" data-dim="day" type="button">按天</button>
      <button class="tab-btn" data-dim="tool" type="button">按工具</button>
      <button class="tab-btn" data-dim="model" type="button">按模型</button>
      <button class="tab-btn" data-dim="project" type="button">按项目</button>
    </div>
    <div style="overflow-x:auto;">
      <table id="usage-table">
        <thead>
          <tr>
            <th id="col-key-label">日期</th>
            <th class="num">事件数</th>
            <th class="num">输入(非缓存)</th>
            <th class="num">缓存读</th>
            <th class="num">缓存写</th>
            <th class="num">输出</th>
            <th class="num">总 Token</th>
            <th class="num">命中率</th>
            <th class="num">估算成本</th>
          </tr>
        </thead>
        <tbody id="usage-tbody">{day_rows_html}</tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>本次报告所采用的价格表（元 / 百万 Token）</h2>
    <table>
      <thead>
        <tr>
          <th>模型</th>
          <th class="num">输入</th>
          <th class="num">输出</th>
          <th class="num">缓存读</th>
          <th class="num">缓存写</th>
        </tr>
      </thead>
      <tbody>
        {price_rows_html}
      </tbody>
    </table>
    <div class="note">
      <strong>估算口径说明：</strong>本报告为本地估算值，不代表服务商真实账单（包月 Coding Plan、阶梯折扣、调价与免费额度均会影响实际费用）。
      Token 计数已统一口径：Codex <code>input_tokens</code> 已扣除 <code>cached_input_tokens</code>，避免缓存读重复计价；
      所有数据按事件/消息 ID 去重；本报告完全离线自包含，未加载任何外部脚本、样式或字体。
    </div>
  </div>
</div>
<script>
const REPORT_DATA = {_safe_json_for_script(payload)};
const DIM_LABELS = {{ day: "日期", tool: "工具", model: "模型", project: "项目" }};

function fmtNum(n) {{
  return Number(n || 0).toLocaleString("en-US");
}}

function escapeHtml(s) {{
  return String(s).replace(/[&<>"']/g, function(ch) {{
    return ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}})[ch];
  }});
}}

function renderDim(dim) {{
  const view = REPORT_DATA.views[dim];
  document.getElementById("col-key-label").textContent = DIM_LABELS[dim] || dim;
  const tbody = document.getElementById("usage-tbody");
  if (!view || !view.rows.length) {{
    tbody.innerHTML = '<tr><td colspan="9" class="muted">当前区间暂无记录</td></tr>';
    return;
  }}
  let html = "";
  for (const r of view.rows) {{
    const hit = (Number(r.cache_hit_rate || 0) * 100).toFixed(1) + "%";
    const costCell = r.cost === null
      ? '<span class="badge-warn">未配置价格</span>'
      : escapeHtml(r.cost_label);
    html += "<tr>"
      + "<td>" + escapeHtml(r.key) + "</td>"
      + '<td class="num">' + fmtNum(r.events) + "</td>"
      + '<td class="num">' + fmtNum(r.input_tokens) + "</td>"
      + '<td class="num">' + fmtNum(r.cache_read_tokens) + "</td>"
      + '<td class="num">' + fmtNum(r.cache_write_tokens) + "</td>"
      + '<td class="num">' + fmtNum(r.output_tokens) + "</td>"
      + '<td class="num"><strong>' + fmtNum(r.total_tokens) + "</strong></td>"
      + '<td class="num">' + hit + "</td>"
      + '<td class="num">' + costCell + "</td>"
      + "</tr>";
  }}
  tbody.innerHTML = html;
}}

document.querySelectorAll(".tab-btn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    renderDim(btn.dataset.dim);
  }});
}});

renderDim("day");
</script>
</body>
</html>
"""

    if out_path is None:
        base_dir = reports_dir or Path(".")
        base_dir.mkdir(parents=True, exist_ok=True)
        fname = f"usage-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.html"
        out_path = base_dir / fname
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
    # 原子写：先落临时文件再替换，避免中断留下半截报告
    tmp_path = out_path.parent / f".{out_path.name}.{os.getpid()}.tmp"
    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as fh:
            fh.write(doc)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, out_path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return out_path


def _build_daily_svg(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "<div class='muted'>当前区间暂无每日数据</div>"
    max_val = max(int(r["total_tokens"]) for r in rows) or 1
    w, h = 680, 190
    pad_l, pad_r, pad_t, pad_b = 12, 12, 18, 30
    chart_w = w - pad_l - pad_r
    chart_h = h - pad_t - pad_b
    n = len(rows)
    step = chart_w / max(n, 1)
    bar_w = max(4.0, min(28.0, step * 0.68))

    bars: list[str] = []
    for frac in (0.0, 0.5, 1.0):
        gy = pad_t + chart_h - frac * chart_h
        bars.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{w - pad_r}" y2="{gy:.1f}" stroke="var(--grid)" stroke-width="1"/>'
        )
    for idx, r in enumerate(rows):
        val = int(r["total_tokens"])
        bh = (val / max_val) * chart_h
        x = pad_l + idx * step + (step - bar_w) / 2
        y = pad_t + chart_h - bh
        raw_label = str(r["key"])
        label = html.escape(raw_label)
        bars.append(
            f'<rect class="bar" x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{max(bh, 1.0):.1f}" rx="2" fill="var(--accent)">'
            f'<title>{label}: {val:,} tokens</title></rect>'
        )
        if n <= 10 or idx in (0, n // 2, n - 1):
            # Slice the raw label BEFORE escaping so HTML entities are never cut in half
            short_lbl = html.escape(raw_label[5:] if len(raw_label) == 10 else raw_label)
            bars.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{h - 10}" text-anchor="middle" font-size="10" fill="var(--axis)">{short_lbl}</text>'
            )
    bars.append(
        f'<text x="{pad_l}" y="12" font-size="10" fill="var(--axis)">峰值 {_fmt_tokens_short(max_val)}</text>'
    )
    return f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="每日 Token 趋势">{"".join(bars)}</svg>'


def _build_tool_bars(rows: list[dict[str, Any]], total: int) -> str:
    if not rows or total <= 0:
        return "<div class='muted'>暂无工具分布数据</div>"
    colors = {"claude": "#2563eb", "kimi": "#0d9488", "codex": "#7c3aed"}
    parts: list[str] = []
    for r in rows:
        t = str(r["key"])
        val = int(r["total_tokens"])
        pct = (val / total) * 100.0
        col = colors.get(t, "#475569")
        parts.append(
            f"<div class='bar-row'>"
            f"<div class='bar-head'><span><strong>{html.escape(t)}</strong></span>"
            f"<span class='muted'>{_fmt_tokens_short(val)} ({pct:.1f}%)</span></div>"
            f"<div class='bar-track'><div class='bar-fill' style='width:{pct:.1f}%;background:{col};'></div></div>"
            f"</div>"
        )
    return "".join(parts)
