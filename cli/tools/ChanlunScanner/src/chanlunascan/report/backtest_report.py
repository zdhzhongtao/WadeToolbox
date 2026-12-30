"""回测结果 Markdown 摘要渲染。

措辞只使用"候选 / 模拟成交"，禁止目标价、买卖建议与收益承诺表述。
"""

from __future__ import annotations

from typing import Any

DISCLAIMER = (
    "风险提示：本次结果为样本内历史行情的本地模拟记账，不代表未来收益或胜率；"
    "模拟成交未建模停牌、涨跌停与流动性约束，手续费、滑点为默认假设且可在配置中调整。"
    "本工具不连接交易账户，不产生真实委托、成交或撤单。"
)


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value) * 100:.2f}%"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "-"
    return f"{float(value):,.2f}"


def render_backtest_markdown(result: Any) -> str:
    """把 :class:`BacktestResult` 渲染为 Markdown 摘要文本。"""
    stats = result.stats
    config = result.config_summary
    parts: list[str] = []
    parts.append("# 模拟盘回测摘要（本地离线记账）")
    parts.append("")
    parts.append(
        f"- 策略：{config.get('strategy', 'default')}　成交规则：{config.get('fill_rule', 'next_open')}"
        f"　区间：{config.get('begin_date') or '-'} ~ {config.get('end_date') or '-'}"
    )
    parts.append(
        f"- 初始资金：{_fmt_money(config.get('initial_cash'))}　佣金：{config.get('commission_rate')}　"
        f"印花税：{config.get('stamp_tax_rate')}　滑点：{config.get('slippage_rate')}"
    )
    parts.append(
        f"- 单票仓位上限：{config.get('max_position_per_stock')}　最大持仓数：{config.get('max_holdings')}"
    )
    parts.append("")

    parts.append("## 绩效统计")
    parts.append("| 指标 | 数值 |")
    parts.append("| --- | --- |")
    parts.append(f"| 成交笔数（已了结） | {stats.get('trade_count', 0)} |")
    parts.append(f"| 盈利笔数 | {stats.get('wins', 0)} |")
    parts.append(f"| 亏损笔数 | {stats.get('losses', 0)} |")
    parts.append(f"| 胜率 | {_fmt_pct(stats.get('win_rate'))} |")
    parts.append(f"| 平均单笔盈利 | {_fmt_pct(stats.get('avg_win_pct'))} |")
    parts.append(f"| 平均单笔亏损 | {_fmt_pct(stats.get('avg_loss_pct'))} |")
    parts.append(f"| 盈亏因子 | {stats.get('profit_factor') if stats.get('profit_factor') is not None else '-'} |")
    parts.append(f"| 最大回撤 | {_fmt_pct(stats.get('max_drawdown'))} |")
    parts.append(f"| 总收益 | {_fmt_pct(stats.get('total_return'))} |")
    parts.append(f"| 期末净值 | {_fmt_money(stats.get('final_equity'))} |")
    parts.append("")

    curve = result.equity_curve
    parts.append("## 净值曲线要点")
    if curve:
        first = curve[0]
        last = curve[-1]
        peak = max(curve, key=lambda row: row["equity"])
        parts.append(f"- 首日（{first['date']}）净值：{_fmt_money(first['equity'])}")
        parts.append(f"- 期末（{last['date']}）净值：{_fmt_money(last['equity'])}")
        parts.append(f"- 区间峰值（{peak['date']}）净值：{_fmt_money(peak['equity'])}")
    else:
        parts.append("- 区间内无有效交易日记录。")
    parts.append("")

    sells = [trade for trade in result.trades if trade.get("side") == "sell"]
    parts.append("## 已了结交易")
    if sells:
        parts.append("| 代码 | 买入日 | 买入价 | 卖出日 | 卖出价 | 数量 | 单笔收益 |")
        parts.append("| --- | --- | --- | --- | --- | --- | --- |")
        for trade in sells:
            parts.append(
                "| {code} | {buy_dt} | {buy_price} | {dt} | {price} | {qty} | {pct} |".format(
                    code=trade.get("code", ""),
                    buy_dt=trade.get("buy_dt") or "-",
                    buy_price=trade.get("buy_price", "-"),
                    dt=trade.get("dt", "-"),
                    price=trade.get("price", "-"),
                    qty=trade.get("qty", "-"),
                    pct=_fmt_pct(trade.get("pct")),
                )
            )
    else:
        parts.append("区间内无已了结交易。")
    parts.append("")

    if result.errors:
        parts.append("## 分析异常")
        for error in result.errors:
            parts.append(f"- {error.get('code', '-')}：{error.get('error', '未知错误')}")
        parts.append("")

    parts.append("## 风险提示")
    parts.append(DISCLAIMER)
    parts.append("")
    return "\n".join(parts)
