"""结果落盘、图表、Markdown/HTML 报表。

所有图表 PNG 同时写入 ``charts/``，HTML 以 base64 内嵌，保证离线可打开。
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

plt.rcParams["font.sans-serif"] = [
    "Noto Sans CJK SC", "Noto Sans CJK JP", "WenQuanYi Zen Hei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def save_csv(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if df is None or df.empty:
        pd.DataFrame().to_csv(path, index=False)
    else:
        df.to_csv(path, index=False, encoding="utf-8-sig")
    return path


def save_json(obj: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=str)
    return path


# ---------------------------------------------------------------------------
# 图表
# ---------------------------------------------------------------------------
def chart_equity_curves(equity_long: pd.DataFrame, bench: pd.DataFrame,
                        out: Path, segment: str = "full") -> Path | None:
    d = equity_long[(equity_long["segment"] == segment) &
                    (equity_long["scenario"] == "base")]
    if d.empty:
        return None
    n = d["strategy"].nunique()
    fig, axes = plt.subplots(max(1, n), 1, figsize=(10, 3.2 * max(1, n)), sharex=True)
    if n == 1:
        axes = [axes]
    for ax, (name, g) in zip(axes, d.groupby("strategy")):
        g = g.sort_values("date")
        ax.plot(pd.to_datetime(g["date"]), g["equity"] / 1e6, label=name, lw=1.4)
        if not bench.empty:
            b = bench.copy()
            b["date"] = b["date"].astype(str)
            b = b[(b["date"] >= g["date"].iloc[0]) & (b["date"] <= g["date"].iloc[-1])]
            if not b.empty:
                b0 = b["bench_equity"].iloc[0]
                ax.plot(pd.to_datetime(b["date"]), b["bench_equity"] / b0 *
                        (g["equity"].iloc[0] / 1e6),
                        label="内部等权基准", lw=1.0, ls="--", color="gray")
        ax.set_title(f"{name}（{segment}，基准情景，百万元）")
        ax.legend(fontsize=8)
        ax.grid(alpha=0.25)
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out


def chart_drawdowns(equity_long: pd.DataFrame, out: Path,
                    segment: str = "full") -> Path | None:
    d = equity_long[(equity_long["segment"] == segment) &
                    (equity_long["scenario"] == "base")]
    if d.empty:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    for name, g in d.groupby("strategy"):
        g = g.sort_values("date")
        dd = g["equity"] / g["equity"].cummax() - 1
        ax.plot(pd.to_datetime(g["date"]), dd * 100, label=name, lw=1.2)
    ax.set_title(f"回撤曲线（{segment}）")
    ax.set_ylabel("回撤 %")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out


def chart_annual(annual: pd.DataFrame, out: Path) -> Path | None:
    if annual is None or annual.empty:
        return None
    fig, ax = plt.subplots(figsize=(10, 5))
    pivot = annual.pivot_table(index="year", columns="strategy",
                               values="annual_return")
    pivot.plot(kind="bar", ax=ax, width=0.8)
    ax.axhline(0, color="black", lw=0.8)
    ax.set_title("分年度收益（基准费用情景，%）")
    ax.set_ylabel("年度收益 %")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out


def chart_metrics_compare(metrics: pd.DataFrame, out: Path,
                          segment: str = "oos") -> Path | None:
    d = metrics[(metrics["segment"] == segment) & (metrics["scenario"] == "base")]
    if d.empty:
        return None
    cols = [("annual_return", "年化收益"), ("max_drawdown", "最大回撤"),
            ("sharpe_rf0", "夏普(rf=0)"), ("win_rate", "胜率")]
    fig, axes = plt.subplots(1, 4, figsize=(15, 4))
    for ax, (col, title) in zip(axes, cols):
        vals = d.set_index("strategy")[col]
        ax.bar(range(len(vals)), vals.values, color="#4C78A8")
        ax.set_xticks(range(len(vals)))
        ax.set_xticklabels(vals.index, rotation=30, ha="right", fontsize=8)
        ax.set_title(title)
        ax.axhline(0, color="black", lw=0.6)
        ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out


def chart_chanlun_forward(events: pd.DataFrame, out: Path,
                          horizon: int = 20) -> Path | None:
    if events is None or events.empty:
        return None
    col = f"fwd_close_{horizon}"
    if col not in events:
        return None
    fig, ax = plt.subplots(figsize=(9, 5))
    data = []
    labels = []
    for kind, g in events.groupby("kind"):
        x = g[col].dropna() * 100
        if len(x):
            data.append(x.values)
            labels.append(f"{kind}\n(n={len(x)})")
    if not data:
        return None
    ax.boxplot(data, tick_labels=labels, showfliers=False)
    ax.axhline(0, color="red", lw=0.8, ls="--")
    ax.set_title(f"缠论信号确认后 {horizon} 个交易日收盘收益分布（%）")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(out, dpi=130)
    plt.close(fig)
    return out


# ---------------------------------------------------------------------------
# 报表
# ---------------------------------------------------------------------------
def _df_to_html(df: pd.DataFrame, floatfmt: str = "{:.4f}") -> str:
    if df is None or df.empty:
        return "<p>（无数据）</p>"
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].map(lambda x: "" if pd.isna(x) else floatfmt.format(x))
    return d.to_html(index=False, classes="data", border=0)


def write_markdown(summary: dict, metrics: pd.DataFrame,
                   annual: pd.DataFrame, chanlun_stats: pd.DataFrame | None,
                   chanlun_events: pd.DataFrame | None,
                   grid_df: pd.DataFrame | None,
                   out: Path, limitations: list[str],
                   conclusion: str) -> Path:
    lines = []
    lines.append("# A 股策略回测研究摘要（可复现框架）\n")
    lines.append("> 仅用于量化研究与回测，**不构成任何投资建议**；不自动下单。\n")
    lines.append(f"- 数据来源：{summary.get('data_source')}")
    lines.append(f"- 样本区间：{summary.get('date_min')} ~ {summary.get('date_max')}")
    lines.append(f"- 训练段：{summary.get('train_range')}；样本外：{summary.get('oos_range')}")
    lines.append(f"- 标的数（前复权 Wind）：{summary.get('n_codes')}；"
                 f"行情行数：{summary.get('n_rows')}")
    lines.append(f"- 运行模式：{summary.get('mode')}")
    if summary.get("smoke"):
        lines.append("\n> **当前为 smoke test 小样本结果，不得作为全量结论。**\n")

    lines.append("\n## 1. 核心结论（证据化）\n")
    lines.append(conclusion + "\n")

    lines.append("## 2. 策略指标（基准费用，样本外）\n")
    oos = metrics[(metrics["segment"] == "oos") & (metrics["scenario"] == "base")] \
        if not metrics.empty else metrics
    cols = ["strategy", "annual_return", "max_drawdown", "sharpe_rf0", "calmar",
            "win_rate", "profit_loss_ratio", "n_trades", "avg_holding_bars",
            "turnover_annual", "avg_exposure", "excess_total"]
    cols = [c for c in cols if c in oos.columns]
    lines.append(oos[cols].to_markdown(index=False, floatfmt=".4f") if not oos.empty
                 else "无")

    lines.append("\n## 3. 费用敏感性（样本外年化收益）\n")
    if not metrics.empty:
        fee = metrics[metrics["segment"] == "oos"].pivot_table(
            index="strategy", columns="scenario", values="annual_return")
        lines.append(fee.to_markdown(floatfmt=".4f"))

    lines.append("\n## 4. 分年度收益\n")
    if annual is not None and not annual.empty:
        lines.append(annual.to_markdown(index=False, floatfmt=".4f"))

    if chanlun_stats is not None and not chanlun_stats.empty:
        lines.append("\n## 5. 缠论事件研究（确认后远期收益）\n")
        keep = ["kind", "n_signals", "n_confirmed", "lag_median_bars",
                "mean_5d", "median_5d", "winrate_5d",
                "mean_20d", "median_20d", "winrate_20d", "excess_mean_20d"]
        keep = [c for c in keep if c in chanlun_stats.columns]
        lines.append(chanlun_stats[keep].to_markdown(index=False, floatfmt=".4f"))
        if grid_df is not None and not grid_df.empty:
            lines.append("\n### 参数网格（子集）\n")
            lines.append(grid_df.to_markdown(index=False, floatfmt=".4f"))

    lines.append("\n## 6. 口径与局限\n")
    for item in limitations:
        lines.append(f"- {item}")

    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def write_html(summary: dict, metrics: pd.DataFrame, annual: pd.DataFrame,
               market: pd.DataFrame, chanlun_stats: pd.DataFrame | None,
               grid_df: pd.DataFrame | None, charts: dict[str, Path],
               out: Path, limitations: list[str], conclusion: str,
               trades: pd.DataFrame | None) -> Path:
    img_tags = []
    titles = {
        "equity": "净值曲线（含内部等权基准）",
        "drawdown": "回撤曲线",
        "annual": "分年度收益",
        "metrics": "样本外核心指标对比",
        "chanlun_fwd": "缠论确认后收益分布",
    }
    for key, path in charts.items():
        if path and Path(path).exists():
            img_tags.append(
                f"<h3>{titles.get(key, key)}</h3>"
                f"<img src='data:image/png;base64,{_b64(Path(path))}' "
                f"style='max-width:100%;border:1px solid #ddd'/>")

    html = f"""<!doctype html><html lang="zh-CN"><head>
<meta charset="utf-8"><title>A股策略回测报告</title>
<style>
body{{font-family:'Noto Sans CJK SC',sans-serif;max-width:1100px;margin:24px auto;
padding:0 16px;color:#222;line-height:1.6}}
h1{{font-size:24px}} h2{{border-left:4px solid #4C78A8;padding-left:8px;margin-top:32px}}
table{{border-collapse:collapse;width:100%;font-size:12px;margin:12px 0}}
th,td{{border:1px solid #ccc;padding:4px 8px;text-align:right}}
th{{background:#f0f3f8}} .data td:first-child,.data th:first-child{{text-align:left}}
.warn{{background:#fff6e5;border:1px solid #e0b45c;padding:10px;border-radius:4px}}
code{{background:#f4f4f4;padding:1px 4px}}
</style></head><body>
<h1>A股常用策略 + 保守缠论事件研究回测报告</h1>
<p class="warn">仅用于量化研究，<b>不构成投资建议</b>；无真实指数基准、无涨跌停/停牌/退市/公司事件标志，
涨跌停为近似阈值；样本仅约 4.5 年。{('当前为 smoke test 小样本，禁止外推。' if summary.get('smoke') else '')}</p>
<h2>一、结论</h2><pre>{conclusion}</pre>
<h2>二、运行概况</h2>
<table class="data"><tbody>
{''.join(f'<tr><th>{k}</th><td>{v}</td></tr>' for k, v in summary.items())}
</tbody></table>
<h2>三、核心指标</h2>{_df_to_html(metrics)}
<h2>四、分年度收益</h2>{_df_to_html(annual)}
<h2>五、分市场成交</h2>{_df_to_html(market)}
{''.join(f'<h2>六.{i+1} {t}</h2><img src="data:image/png;base64,{_b64(Path(p))}" style="max-width:100%">'
          for i,(t,p) in enumerate([]))}
{''.join(img_tags)}
"""
    if chanlun_stats is not None and not chanlun_stats.empty:
        html += f"<h2>七、缠论事件统计</h2>{_df_to_html(chanlun_stats)}"
        if grid_df is not None and not grid_df.empty:
            html += f"<h3>缠论参数网格（随机分层子集）</h3>{_df_to_html(grid_df)}"
    if trades is not None and not trades.empty:
        html += ("<h2>八、成交明细（前 200 行）</h2>"
                 + _df_to_html(trades.head(200)))
    html += "<h2>九、口径与局限</h2><ul>" + "".join(
        f"<li>{x}</li>" for x in limitations) + "</ul></body></html>"
    out.write_text(html, encoding="utf-8")
    return out
