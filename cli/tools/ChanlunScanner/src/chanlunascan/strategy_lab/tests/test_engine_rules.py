"""回测引擎执行规则的合成数据单元测试（不依赖真实行情）。

覆盖：
1. T+1 开盘成交：T 日收盘信号，成交日为下一交易日，而非信号日。
2. 开盘涨停无法买入：记录 reject_limit_up_open，且不产生持仓/成交。
3. 零费用情景：佣金/印花税/滑点/最小佣金均为 0 时，费用字段为 0，
   净盈亏等于毛盈亏（在成交价等于开盘价的假设下）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bt.data import PanelData  # noqa: E402
from bt.engine import run_portfolio, build_market_index  # noqa: E402


def make_panel(open_prices: dict[str, float], close_prices: dict[str, float]):
    dates = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]
    code = "600000.SH"
    rows = []
    for d in dates:
        o = open_prices.get(d, 10.0)
        c = close_prices.get(d, 10.0)
        rows.append({
            "trade_date": d, "open": o, "high": max(o, c) * 1.01,
            "low": min(o, c) * 0.99, "close": c, "volume": 1e6,
            "amount": 1e8, "turnover_rate": 1.0, "avg_price": c,
            "adjustment_type": "0", "liquidity_ok": True,
            "turnover_abnormal": False, "liq_status": "wind_amount",
            "eff_amount_ma": 1e8,
        })
    df = pd.DataFrame(rows).set_index("trade_date", drop=False)
    series = {(code, "0"): df}
    panel = PanelData(
        series=series, master=pd.DataFrame(), dates=dates,
        primary_adj="0", source="synthetic", quality={})
    bars, idx_of = build_market_index(panel)
    return panel, bars, idx_of, code


def base_cfg():
    port = {"initial_cash": 10_000_000, "max_positions": 20,
            "target_weight": 0.05, "lot_size": 100,
            "entry_valid_days": 5, "exit_max_wait_days": 15}
    liq = {"amount_window": 20, "min_amount": 20_000_000,
           "max_turnover": 30.0, "use_volume_proxy": True,
           "require_liquidity": True}
    risk = {"stop_loss": None, "take_profit": None,
            "trailing_pct": None, "max_hold_bars": None}
    return port, liq, risk


def test_t1_and_zero_fee():
    # d0 收盘 10.0；d1 开盘 10.05（正常）；d2 收盘产生出场信号；d3 开盘卖出
    opens = {"2024-01-03": 10.05, "2024-01-05": 10.20}
    closes = {"2024-01-02": 10.0, "2024-01-03": 10.1,
               "2024-01-04": 10.3, "2024-01-05": 10.2}
    panel, bars, idx_of, code = make_panel(opens, closes)
    events = pd.DataFrame([
        {"code": code, "date": "2024-01-02", "side": "entry",
         "strength": 0.8, "reason": "golden", "signal_price": 10.0},
        {"code": code, "date": "2024-01-04", "side": "exit",
         "strength": 0.5, "reason": "death", "signal_price": 10.3},
    ])
    port, liq, risk = base_cfg()
    zero = {"buy_commission": 0.0, "sell_commission": 0.0,
            "stamp_sell": 0.0, "slippage": 0.0, "min_commission": 0.0}
    res = run_portfolio(panel, bars, idx_of, events, risk, zero,
                        port, liq, {}, start=None, end=None,
                        strategy_name="t", scenario="zero")
    tr = res["trades"]
    assert not tr.empty, "应有一笔成交"
    row = tr.iloc[0]
    assert row["entry_date"] == "2024-01-03", f"入场应为T+1，实际 {row['entry_date']}"
    assert row["exit_date"] == "2024-01-05", f"出场应为T+1，实际 {row['exit_date']}"
    assert abs(row["entry_price"] - 10.05) < 1e-6
    assert abs(row["exit_price"] - 10.20) < 1e-6
    assert row["entry_fee"] == 0.0 and row["exit_fee"] == 0.0
    expected_gross = (10.20 - 10.05) * row["shares"]
    assert abs(row["gross_pnl"] - expected_gross) < 1e-6
    assert abs(row["net_pnl"] - expected_gross) < 1e-6
    print("PASS T+1 成交与零费用:",
          row["entry_date"], "->", row["exit_date"],
          "shares", row["shares"], "net", round(row["net_pnl"], 2))


def test_limit_up_blocked():
    # d1 开盘相对前收 10.0 涨幅 9.9%，超过主板 9.8% 近似阈值（含容差）
    opens = {"2024-01-03": 10.99}
    closes = {"2024-01-02": 10.0, "2024-01-03": 10.99}
    panel, bars, idx_of, code = make_panel(opens, closes)
    events = pd.DataFrame([
        {"code": code, "date": "2024-01-02", "side": "entry",
         "strength": 0.8, "reason": "golden", "signal_price": 10.0},
    ])
    port, liq, risk = base_cfg()
    base = {"buy_commission": 0.00025, "sell_commission": 0.00025,
            "stamp_sell": 0.0005, "slippage": 0.0005, "min_commission": 5.0}
    res = run_portfolio(panel, bars, idx_of, events, risk, base,
                        port, liq, {}, start=None, end=None,
                        strategy_name="t", scenario="base")
    rj = res["rejects"]
    assert (rj["reason"] == "limit_up_open").any(), "应记录开盘涨停拒单"
    assert res["trades"].empty, "涨停开盘不应成交"
    print("PASS 涨停拒单:", rj[rj.reason == "limit_up_open"].iloc[0]["attempt_date"])


if __name__ == "__main__":
    test_t1_and_zero_fee()
    test_limit_up_blocked()
    print("ALL ENGINE RULE TESTS PASSED")
