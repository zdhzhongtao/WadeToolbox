"""严格策略引擎适配层的合成数据单元测试。

不依赖 2.33GB 行情库、不联网、不写源 SQLite：所有行情由本文件构造，
覆盖任务要求的关键路径：

* T+1 开盘成交（信号日收盘 -> 下一交易日开盘）；
* 佣金 / 印花税（仅卖出）/ 滑点 / 最低佣金；
* 开盘涨停拒买、开盘跌停拒卖；
* 流动性不足过滤、换手率异常过滤；
* 100 股整数手、不足 1 手拒单；
* 现金/持仓账本守恒；
* paper_trading_schema 记录映射可直接写入内存 SQLite；
* checkpoint 序列化往返。

这些用例同时验证 ``chanlunascan.strategy_lab.adapter`` 与兼容 shim
``bt.*`` 两条导入路径。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from chanlunascan.strategy_lab import (
    BacktestRequest,
    Checkpoint,
    run_backtest,
)
from chanlunascan.strategy_lab.adapter import panel_from_dataframe

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "schema" / "migrations" / "paper_trading_schema.sql"

CODE = "600000.SH"
N_DAYS = 40
SIGNAL_I = 25          # 信号日（收盘生成），保证 20 日流动性窗口有效
ENTRY_I = SIGNAL_I + 1  # T+1 开盘成交
EXIT_SIGNAL_I = 27
EXIT_I = EXIT_SIGNAL_I + 1


def _dates(n: int = N_DAYS) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-02", periods=n)]


def _panel_df(dates: list[str], *, opens: dict | None = None,
               closes: dict | None = None, amounts: float = 1e8,
               turnover: float = 1.0, volume: float = 1e6) -> pd.DataFrame:
    opens = opens or {}
    closes = closes or {}
    rows = []
    for d in dates:
        o = float(opens.get(d, 10.0))
        c = float(closes.get(d, 10.0))
        rows.append({
            "wind_code": CODE, "trade_date": d,
            "open": o, "high": max(o, c) * 1.001, "low": min(o, c) * 0.999,
            "close": c, "volume": volume, "amount": amounts,
            "turnover_rate": turnover, "avg_price": c,
            "adjustment_type": "0",
        })
    return pd.DataFrame(rows)


def _events(dates: list[str], *, entry_i: int = SIGNAL_I,
            exit_i: int | None = EXIT_SIGNAL_I) -> pd.DataFrame:
    ev = [{
        "code": CODE, "date": dates[entry_i], "side": "entry",
        "strength": 0.8, "reason": "golden_cross", "signal_price": 10.0,
    }]
    if exit_i is not None:
        ev.append({
            "code": CODE, "date": dates[exit_i], "side": "exit",
            "strength": 0.5, "reason": "death_cross", "signal_price": 10.0,
        })
    return pd.DataFrame(ev)


def _run(df: pd.DataFrame, events: pd.DataFrame, **overrides) -> BacktestRequest:
    req = BacktestRequest(
        df=df, events=events, job_id="unit-test",
        start=None, end=None,
        costs={
            "buy_commission": 0.00025, "sell_commission": 0.00025,
            "stamp_sell": 0.0005, "slippage": 0.0005, "min_commission": 5.0,
        },
        liquidity={
            "amount_window": 20, "min_amount": 20_000_000,
            "max_turnover": 30.0, "use_volume_proxy": True,
            "require_liquidity": True,
        },
    )
    for k, v in overrides.items():
        setattr(req, k, v)
    return run_backtest(req)


# ---------------------------------------------------------------------------
# 1. T+1 成交 + 费用 + 滑点 + 印花税
# ---------------------------------------------------------------------------


def test_t1_fill_and_fees():
    dates = _dates()
    # 入场日开盘 10.05，出场日开盘 10.20
    df = _panel_df(dates, opens={
        dates[ENTRY_I]: 10.05, dates[EXIT_I]: 10.20,
    }, closes={dates[EXIT_SIGNAL_I]: 10.10, dates[EXIT_I]: 10.20})
    res = _run(df, _events(dates))

    assert not res.trades.empty, "应有一笔完整成交"
    row = res.trades.iloc[0]
    assert row["entry_date"] == dates[ENTRY_I], "入场必须是信号 T+1"
    assert row["exit_date"] == dates[EXIT_I], "出场必须是信号 T+1"
    assert abs(row["entry_price"] - 10.05 * 1.0005) < 1e-3
    assert abs(row["exit_price"] - 10.20 * (1 - 0.0005)) < 1e-3

    shares = int(row["shares"])
    assert shares % 100 == 0, "必须为 100 股整数手"
    entry_notional = shares * row["entry_price"]
    exit_notional = shares * row["exit_price"]
    expected_buy_comm = max(entry_notional * 0.00025, 5.0)
    expected_sell_comm = max(exit_notional * 0.00025, 5.0)
    expected_stamp = exit_notional * 0.0005
    assert abs(row["entry_fee"] - expected_buy_comm) < 0.5
    assert abs(row["exit_fee"] - (expected_sell_comm + expected_stamp)) < 0.5

    # 引擎在成交时用未舍入价格计算 gross/net，落库时价格保留 4 位、
    # 金额保留 2 位；用落库字段重算只能做宽松勾稽（误差来自舍入）。
    gross_from_prices = (row["exit_price"] - row["entry_price"]) * shares
    assert abs(row["gross_pnl"] - gross_from_prices) < 5.0
    net_from_stored = row["gross_pnl"] - row["entry_fee"] - row["exit_fee"]
    assert abs(row["net_pnl"] - net_from_stored) < 0.05

    # paper 记录：买入无印花税，卖出有印花税
    fills = res.paper.fills
    assert len(fills) == 2
    buy, sell = fills
    assert buy["stamp_tax"] == 0.0 and buy["commission"] > 0
    assert sell["stamp_tax"] > 0 and sell["commission"] > 0
    assert buy["net_amount"] < 0 and sell["net_amount"] > 0


# ---------------------------------------------------------------------------
# 2. 开盘涨停拒买（只验证拒单当日无持仓/成交）
# ---------------------------------------------------------------------------


def test_limit_up_blocks_buy_on_attempt_day():
    dates = _dates()
    limit_open = round(10.0 * 1.099, 2)  # 主板 9.8% 近似阈值 + 容差
    df = _panel_df(dates, opens={dates[ENTRY_I]: limit_open},
                   closes={dates[ENTRY_I]: limit_open})
    # 只跑到涨停尝试日：当日开盘拒单，不应产生持仓
    res = _run(df, _events(dates), end=dates[ENTRY_I])

    rj = res.rejects
    assert (rj["reason"] == "limit_up_open").any()
    assert res.positions_end == []
    assert res.trades.empty


# ---------------------------------------------------------------------------
# 3. 开盘跌停拒卖（持仓保留，不伪造成交）
# ---------------------------------------------------------------------------


def test_limit_down_blocks_sell():
    dates = _dates()
    df = _panel_df(dates, opens={
        dates[ENTRY_I]: 10.0,
        dates[EXIT_I]: 9.01,  # 相对前收 10.0 约 -9.9%，触发跌停近似阈值
    }, closes={dates[EXIT_SIGNAL_I]: 10.0, dates[EXIT_I]: 9.01})
    res = _run(df, _events(dates), end=dates[EXIT_I])

    rj = res.rejects
    assert (rj["reason"] == "limit_down_open").any()
    # 卖出被拒：没有出场成交，期末仍持仓
    assert res.trades.empty
    assert any(p["code"] == CODE for p in res.positions_end)


# ---------------------------------------------------------------------------
# 4. 流动性不足过滤
# ---------------------------------------------------------------------------


def test_liquidity_filter():
    dates = _dates()
    # 全窗口成交额极低（< 2000 万阈值）
    df = _panel_df(dates, amounts=1e5)
    res = _run(df, _events(dates))
    assert (res.rejects["reason"] == "liquidity_filtered").any()
    assert res.trades.empty and res.positions_end == []


# ---------------------------------------------------------------------------
# 5. 换手率异常过滤（优先级高于流动性）
# ---------------------------------------------------------------------------


def test_turnover_abnormal_filter():
    dates = _dates()
    df = _panel_df(dates, amounts=1e8, turnover=42.0)
    res = _run(df, _events(dates))
    reasons = set(res.rejects["reason"]) if not res.rejects.empty else set()
    assert "turnover_abnormal" in reasons
    assert res.trades.empty


# ---------------------------------------------------------------------------
# 6. 整数手与现金守恒
# ---------------------------------------------------------------------------


def test_lot_rounding_and_cash_conservation():
    dates = _dates()
    df = _panel_df(dates, opens={dates[ENTRY_I]: 10.05, dates[EXIT_I]: 10.20},
                   closes={dates[EXIT_SIGNAL_I]: 10.10, dates[EXIT_I]: 10.20})
    res = _run(df, _events(dates))
    assert not res.trades.empty
    for shares in res.trades["shares"]:
        assert int(shares) % 100 == 0

    # 由成交记录重算期末现金，与每日权益末行一致（容差来自字段四舍五入）
    cash = 10_000_000.0
    for r in res.trades.itertuples(index=False):
        cash -= int(r.shares) * r.entry_price + r.entry_fee
        cash += int(r.shares) * r.exit_price - r.exit_fee
    assert abs(cash - res.final_cash) < 2.0, (cash, res.final_cash)
    # 权益恒为现金 + 持仓市值（引擎每日盯市口径）
    last = res.equity.iloc[-1]
    assert abs(last["equity"] - (last["cash"] + last["position_value"])) < 1e-6


# ---------------------------------------------------------------------------
# 7. 资金不足 -> 不足 1 手拒单
# ---------------------------------------------------------------------------


def test_insufficient_lot_reject():
    dates = _dates()
    df = _panel_df(dates)
    res = _run(df, _events(dates), initial_cash=1000.0, target_weight=0.05)
    reasons = set(res.rejects["reason"]) if not res.rejects.empty else set()
    assert "insufficient_cash" in reasons
    assert res.trades.empty


# ---------------------------------------------------------------------------
# 8. paper 记录映射 + 幂等 + 可写入真实 schema
# ---------------------------------------------------------------------------


def test_paper_bundle_maps_and_inserts():
    dates = _dates()
    df = _panel_df(dates, opens={dates[ENTRY_I]: 10.05, dates[EXIT_I]: 10.20},
                   closes={dates[EXIT_SIGNAL_I]: 10.10, dates[EXIT_I]: 10.20})
    res = _run(df, _events(dates))
    bundle = res.paper
    assert bundle is not None

    n_trades = len(res.trades)
    assert len(bundle.fills) == 2 * n_trades
    assert len(bundle.cash_ledger) == 2 * n_trades
    assert len(bundle.equity_snapshots) == len(res.equity)
    # 每笔成交对应订单与成交；订单幂等键唯一
    order_ids = {o["id"] for o in bundle.orders}
    assert len(order_ids) == len(bundle.orders)
    idem = [o["idempotency_key"] for o in bundle.orders]
    assert len(set(idem)) == len(idem)
    fill_order_ids = {f["order_id"] for f in bundle.fills}
    assert fill_order_ids <= order_ids

    # 写入真实 DDL（内存 SQLite，不创建生产库文件）
    assert SCHEMA_PATH.exists(), f"schema 缺失: {SCHEMA_PATH}"
    con = sqlite3.connect(":memory:")
    con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    ts = "2026-12-31T10:00:00+08:00"
    con.execute("INSERT INTO strategies(id,name,created_at,updated_at) "
                "VALUES('s1','unit',?,?)", (ts, ts))
    con.execute("INSERT INTO strategy_versions(id,strategy_id,version,params_json,created_at) "
                "VALUES('v1','s1',1,'{}',?)", (ts,))
    con.execute("INSERT INTO paper_jobs(id,name,strategy_version_id,status,created_at,updated_at) "
                "VALUES('j1','unit','v1','running',?,?)", (ts, ts))

    def insert(table: str, row: dict, cols: list[str]):
        sql = (f"INSERT INTO {table} ({','.join(cols)}) "
               f"VALUES ({','.join(':' + c for c in cols)})")
        con.execute(sql, {c: row[c] for c in cols})

    for o in bundle.orders:
        o = {**o, "job_id": "j1", "signal_event_id": None}
        insert("orders", o, [
            "id", "job_id", "signal_event_id", "wind_code", "side", "order_type",
            "intended_date", "submit_date", "fill_date", "status", "reject_reason",
            "requested_shares", "filled_shares", "fees", "idempotency_key",
            "created_at", "updated_at"])
    for f in bundle.fills:
        f = {**f, "job_id": "j1"}
        insert("fills", f, [
            "id", "order_id", "job_id", "wind_code", "fill_date", "fill_price",
            "shares", "gross_amount", "commission", "stamp_tax", "slippage_cost",
            "net_amount", "liquidity_status", "created_at"])
    for p in bundle.positions:
        p = {**p, "job_id": "j1"}
        insert("positions", p, [
            "id", "job_id", "wind_code", "shares", "available_shares", "avg_cost",
            "cost_amount", "last_price", "market_value", "unrealized_pnl",
            "realized_pnl", "first_entry_date", "last_update_date", "updated_at"])
    for e in bundle.equity_snapshots:
        e = {**e, "job_id": "j1"}
        insert("equity_snapshots", e, [
            "id", "job_id", "trade_date", "cash", "market_value", "equity",
            "total_pnl", "daily_return", "drawdown", "position_count",
            "gross_exposure", "created_at"])
    for c in bundle.cash_ledger:
        c = {**c, "job_id": "j1"}
        insert("cash_ledger", c, [
            "id", "job_id", "trade_date", "change_type", "amount",
            "balance_after", "ref_order_id", "note", "created_at"])
    con.commit()
    assert con.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 2 * n_trades
    assert con.execute("SELECT COUNT(*) FROM equity_snapshots").fetchone()[0] == len(res.equity)
    con.close()


# ---------------------------------------------------------------------------
# 9. checkpoint 序列化往返
# ---------------------------------------------------------------------------


def test_checkpoint_roundtrip():
    dates = _dates()
    df = _panel_df(dates, opens={dates[ENTRY_I]: 10.05, dates[EXIT_I]: 10.20},
                   closes={dates[EXIT_SIGNAL_I]: 10.10, dates[EXIT_I]: 10.20})
    req = BacktestRequest(df=df, events=_events(dates), job_id="cp")
    res = run_backtest(req)
    cp = Checkpoint.from_result(req, res)
    restored = Checkpoint.from_dict(cp.to_dict())
    assert restored.job_id == "cp"
    assert restored.last_date == cp.last_date
    assert abs(restored.cash - cp.cash) < 1e-9
    assert restored.trades_count == cp.trades_count
    assert restored.equity_tail == cp.equity_tail


# ---------------------------------------------------------------------------
# 10. 同时验证 bt.* 兼容 shim 可导入（与原始脚本一致的导入路径）
# ---------------------------------------------------------------------------


def test_bt_shim_imports():
    import bt  # noqa: F401
    from bt.engine import run_portfolio, build_market_index  # noqa: F401
    from bt.data import PanelData, add_liquidity  # noqa: F401
    from bt.strategies import REGISTRY
    # 常用策略注册表包含 5 个策略（缠论事件研究是独立模块，不在此注册表）
    assert set(REGISTRY) == {"ema", "macd", "donchian", "rsi", "pullback"}


def test_panel_from_dataframe_rejects_empty():
    with pytest.raises(ValueError):
        panel_from_dataframe(pd.DataFrame())
