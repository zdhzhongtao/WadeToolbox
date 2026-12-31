"""多模拟盘任务对比报表：CSV / Markdown / HTML。

指标口径（研究用途）：

* 净值 = equity / initial_cash；最大回撤取权益序列峰值回撤；
* 年化按 252 个交易日；夏普用日收益均值/标准差 * sqrt(252)；
* 胜率为 FIFO 配对买卖腿的近似盈利笔数占比（费用按成交记录近似计入）；
* 费用 = fills.commission + fills.stamp_tax 合计；拒单 = orders.status='rejected'。

报表只做统计与渲染，不触发任何交易。HTML 内含明确免责声明。
"""

from __future__ import annotations

import csv
import html
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

DISCLAIMER = (
    "本报表为历史回测/仿真研究结果，不构成任何投资建议；"
    "模拟盘不自动下单、不承诺收益，历史表现不代表未来。"
)


def _fifo_win_rate(con: sqlite3.Connection, job_id: str) -> tuple[int, int, float]:
    """用 FIFO 队列配对买入/卖出成交，返回 (盈利笔数, 总配对笔数, 已实现盈亏近似)。"""
    rows = con.execute(
        "SELECT f.wind_code, f.fill_date, o.side, f.shares, f.fill_price, "
        "f.commission, f.stamp_tax FROM fills f "
        "JOIN orders o ON o.id=f.order_id "
        "WHERE f.job_id=? ORDER BY f.fill_date, f.id",
        (job_id,),
    ).fetchall()
    queues: dict[str, list[dict[str, float]]] = {}
    wins = 0
    total = 0
    realized = 0.0
    for r in rows:
        code = r["wind_code"]
        q = queues.setdefault(code, [])
        if r["side"] == "buy":
            q.append({
                "shares": int(r["shares"]),
                "price": float(r["fill_price"]),
                "fee": float(r["commission"]),
            })
        elif r["side"] == "sell" and q:
            remaining = int(r["shares"])
            sell_fee = float(r["commission"]) + float(r["stamp_tax"])
            sell_price = float(r["fill_price"])
            while remaining > 0 and q:
                lot = q[0]
                take = min(remaining, lot["shares"])
                pnl = (sell_price - lot["price"]) * take
                # 费用按股数近似分摊到配对腿。
                pnl -= (lot["fee"] + sell_fee) * take / max(int(r["shares"]), 1)
                realized += pnl
                total += 1
                if pnl > 0:
                    wins += 1
                lot["shares"] -= take
                remaining -= take
                if lot["shares"] <= 0:
                    q.pop(0)
    return wins, total, round(realized, 2)


def job_metrics(con: sqlite3.Connection, job_id: str) -> dict[str, Any]:
    job = con.execute("SELECT * FROM paper_jobs WHERE id=?", (job_id,)).fetchone()
    if job is None:
        raise KeyError(f"任务不存在：{job_id}")
    eq = con.execute(
        "SELECT trade_date, cash, market_value, equity, daily_return, drawdown, "
        "position_count FROM equity_snapshots WHERE job_id=? ORDER BY trade_date",
        (job_id,),
    ).fetchall()
    n_fills = con.execute(
        "SELECT COUNT(*) c, "
        "SUM(CASE WHEN o.side='buy' THEN 1 ELSE 0 END) b, "
        "SUM(CASE WHEN o.side='sell' THEN 1 ELSE 0 END) s, "
        "COALESCE(SUM(f.commission)+SUM(f.stamp_tax),0) fees "
        "FROM fills f JOIN orders o ON o.id=f.order_id "
        "WHERE f.job_id=?", (job_id,)).fetchone()
    n_rej = con.execute(
        "SELECT COUNT(*) c FROM orders WHERE job_id=? AND status='rejected'",
        (job_id,)).fetchone()["c"]
    wins, pairs, realized = _fifo_win_rate(con, job_id)

    initial = float(job["initial_cash"] or 1.0)
    final_eq = float(eq[-1]["equity"]) if eq else initial
    total_ret = final_eq / initial - 1.0 if initial else 0.0
    peak = -1.0
    max_dd = 0.0
    rets: list[float] = []
    for r in eq:
        equity = float(r["equity"])
        peak = max(peak, equity)
        if peak > 0:
            max_dd = min(max_dd, equity / peak - 1.0)
        dr = r["daily_return"]
        if dr is not None:
            rets.append(float(dr))
    ann = 0.0
    sharpe = 0.0
    if len(rets) >= 2:
        mean = sum(rets) / len(rets)
        var = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
        sd = math.sqrt(var) if var > 0 else 0.0
        ann = (final_eq / initial) ** (252 / max(len(eq), 1)) - 1.0 if final_eq > 0 else 0.0
        sharpe = mean / sd * math.sqrt(252) if sd > 0 else 0.0

    return {
        "job_id": job_id,
        "name": job["name"],
        "status": job["status"],
        "start_date": eq[0]["trade_date"] if eq else None,
        "end_date": eq[-1]["trade_date"] if eq else None,
        "trading_days": len(eq),
        "final_equity": round(final_eq, 2),
        "total_return": round(total_ret, 6),
        "annualized_return": round(ann, 6),
        "max_drawdown": round(max_dd, 6),
        "sharpe": round(sharpe, 4),
        "fills": int(n_fills["c"] or 0),
        "buy_fills": int(n_fills["b"] or 0),
        "sell_fills": int(n_fills["s"] or 0),
        "round_trip_pairs": pairs,
        "win_rate": round(wins / pairs, 4) if pairs else None,
        "realized_pnl_fifo": realized,
        "fees": round(float(n_fills["fees"] or 0.0), 2),
        "rejects": int(n_rej or 0),
        "position_count_end": int(eq[-1]["position_count"]) if eq else 0,
    }


def _pct(x: Any) -> str:
    if x is None:
        return "-"
    return f"{float(x) * 100:.2f}%"


def build_reports(
    con: sqlite3.Connection,
    job_ids: list[str],
    out_dir: str | Path,
) -> dict[str, Path]:
    """生成 summary CSV、equity CSV、Markdown、HTML；返回各文件路径。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    metrics = [job_metrics(con, jid) for jid in job_ids]

    summary_csv = out / f"paper_summary_{ts}.csv"
    fields = ["job_id", "name", "status", "start_date", "end_date", "trading_days",
              "final_equity", "total_return", "annualized_return", "max_drawdown",
              "sharpe", "fills", "round_trip_pairs", "win_rate",
              "realized_pnl_fifo", "fees", "rejects", "position_count_end"]
    with summary_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for m in metrics:
            w.writerow({k: m.get(k) for k in fields})

    equity_csv = out / f"paper_equity_{ts}.csv"
    with equity_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["job_id", "trade_date", "cash", "market_value", "equity",
                   "drawdown", "position_count"])
        for jid in job_ids:
            for r in con.execute(
                    "SELECT trade_date,cash,market_value,equity,drawdown,position_count "
                    "FROM equity_snapshots WHERE job_id=? ORDER BY trade_date", (jid,)):
                w.writerow([jid, *r])

    trades_csv = out / f"paper_trades_{ts}.csv"
    trade_fields = [
        "job_id", "fill_date", "wind_code", "side", "order_type", "order_status",
        "reject_reason", "shares", "fill_price", "gross_amount", "commission",
        "stamp_tax", "slippage_cost", "net_amount", "liquidity_status",
        "order_id", "fill_id",
    ]
    with trades_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=trade_fields)
        w.writeheader()
        for jid in job_ids:
            rows = con.execute(
                """
                SELECT f.job_id, f.fill_date, f.wind_code, o.side, o.order_type,
                       o.status AS order_status, o.reject_reason, f.shares,
                       f.fill_price, f.gross_amount, f.commission, f.stamp_tax,
                       f.slippage_cost, f.net_amount, f.liquidity_status,
                       f.order_id, f.id AS fill_id
                FROM fills f
                JOIN orders o ON o.id = f.order_id
                WHERE f.job_id=?
                ORDER BY f.fill_date, f.id
                """,
                (jid,),
            )
            for r in rows:
                w.writerow(dict(zip(trade_fields, r)))

    cash_csv = out / f"paper_cash_ledger_{ts}.csv"
    cash_fields = [
        "job_id", "trade_date", "change_type", "amount", "balance_after",
        "ref_order_id", "note",
    ]
    with cash_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cash_fields)
        w.writeheader()
        for jid in job_ids:
            rows = con.execute(
                """
                SELECT job_id, trade_date, change_type, amount, balance_after,
                       ref_order_id, note
                FROM cash_ledger WHERE job_id=?
                ORDER BY trade_date, id
                """,
                (jid,),
            )
            for r in rows:
                w.writerow(dict(zip(cash_fields, r)))

    positions_csv = out / f"paper_positions_end_{ts}.csv"
    position_fields = [
        "job_id", "wind_code", "shares", "available_shares", "avg_cost",
        "cost_amount", "last_price", "market_value", "unrealized_pnl",
        "realized_pnl", "first_entry_date", "last_update_date",
    ]
    with positions_csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=position_fields)
        w.writeheader()
        for jid in job_ids:
            rows = con.execute(
                """
                SELECT job_id, wind_code, shares, available_shares, avg_cost,
                       cost_amount, last_price, market_value, unrealized_pnl,
                       realized_pnl, first_entry_date, last_update_date
                FROM positions WHERE job_id=? AND shares > 0
                ORDER BY wind_code
                """,
                (jid,),
            )
            for r in rows:
                w.writerow(dict(zip(position_fields, r)))

    md = out / f"paper_compare_{ts}.md"
    md_lines = [
        "# 模拟盘任务对比报表",
        "",
        f"- 生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- 任务数：{len(metrics)}",
        "",
        f"> {DISCLAIMER}",
        "",
        "| 任务 | 状态 | 区间 | 期末权益 | 总收益 | 年化 | 最大回撤 | 夏普 | 成交 | 配对 | 胜率 | 费用 | 拒单 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for m in metrics:
        md_lines.append(
            f"| {m['name']} (`{m['job_id'][:12]}`) | {m['status']} | "
            f"{m['start_date'] or '-'}~{m['end_date'] or '-'} | "
            f"{m['final_equity']:,.2f} | {_pct(m['total_return'])} | "
            f"{_pct(m['annualized_return'])} | {_pct(m['max_drawdown'])} | "
            f"{m['sharpe']:.3f} | {m['fills']} | {m['round_trip_pairs']} | "
            f"{_pct(m['win_rate'])} | {m['fees']:,.2f} | {m['rejects']} |"
        )
    md_lines.extend([
        "",
        "## 明细文件",
        "",
        f"- [成交明细]({trades_csv.name})",
        f"- [资金流水]({cash_csv.name})",
        f"- [净值与回撤]({equity_csv.name})",
        f"- [期末持仓]({positions_csv.name})",
        "",
    ])
    md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    html_doc = out / f"paper_compare_{ts}.html"
    rows_html = []
    for m in metrics:
        rows_html.append(
            "<tr>" + "".join(
                f"<td>{html.escape(str(m.get(k, '-')))}</td>"
                for k in ["name", "status", "start_date", "end_date", "final_equity",
                          "total_return", "annualized_return", "max_drawdown", "sharpe",
                          "fills", "round_trip_pairs", "win_rate", "fees", "rejects"]
            ) + "</tr>"
        )
    html_doc.write_text(f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>模拟盘对比报表</title>
<style>
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:24px;color:#1f2937}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{border:1px solid #d1d5db;padding:6px 8px;text-align:right;white-space:nowrap}}
th:first-child,td:first-child{{text-align:left}}
th{{background:#f3f4f6}} .disc{{color:#92400e;background:#fef3c7;border:1px solid #fcd34d;
padding:10px 12px;border-radius:8px;margin:12px 0}}
</style></head><body>
<h1>模拟盘任务对比报表</h1>
<div class="disc">{html.escape(DISCLAIMER)}</div>
<p>生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')} ｜ 任务数：{len(metrics)}</p>
<table><thead><tr>
<th>任务</th><th>状态</th><th>起</th><th>止</th><th>期末权益</th><th>总收益</th>
<th>年化</th><th>最大回撤</th><th>夏普</th><th>成交</th><th>配对</th><th>胜率</th>
<th>费用</th><th>拒单</th></tr></thead>
<tbody>{''.join(rows_html)}</tbody></table>
</body></html>""", encoding="utf-8")

    latest = out / "paper_compare_latest"
    for src in (summary_csv, equity_csv, trades_csv, cash_csv,
                positions_csv, md, html_doc):
        try:
            link = latest.with_suffix(src.suffix)
            if link.exists() or link.is_symlink():
                link.unlink()
            link.symlink_to(src.name)
        except OSError:
            pass

    return {
        "summary_csv": summary_csv,
        "equity_csv": equity_csv,
        "trades_csv": trades_csv,
        "cash_csv": cash_csv,
        "positions_csv": positions_csv,
        "markdown": md,
        "html": html_doc,
        "latest_dir": out,
    }


def metrics_json(con: sqlite3.Connection, job_ids: list[str]) -> list[dict[str, Any]]:
    return [job_metrics(con, jid) for jid in job_ids]
