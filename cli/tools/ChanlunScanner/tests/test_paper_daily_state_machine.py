"""逐日模拟盘状态机的确定性边界测试。

覆盖任务要求的核心不变量（不联网、不连主行情库、不真实下单）：

* T+1：买入当日 available=0，下一交易日开盘结算后才可卖；
* 现金/持仓/权益守恒与费用（最低佣金、印花税、滑点）；
* 涨跌停精确到分、ST 5% 与板块 20%/30% 近似口径及审计；
* 停牌/缺 bar 不伪造成交，挂单跨日等待并记录原因；
* 流动性、整手、资金不足部分成交、卖出部分成交后的冻结释放；
* 确定性幂等 ID、终态订单不被重复撮合；
* 服务层信号→订单关联、数据缺口声明、完成后空跑续跑不重复记账。
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pandas as pd
import pytest

from chanlunascan.paper_trading.daily import (
    DATA_NOTICES,
    DailyPaperEngine,
    limit_prices,
    limit_pct,
)
from chanlunascan.paper_trading.service import PaperService
from chanlunascan.paper_trading.synthetic import (
    generate_synthetic_panel,
    ma_cross_events,
)

CODE = "600000.SH"
D1 = "2026-01-05"
D2 = "2026-01-06"
D3 = "2026-01-07"


def _engine(cash: float = 1_000_000.0, *, st_codes=None,
            min_amount: float = 20_000_000.0,
            require_liquidity: bool = True,
            risk_config: dict | None = None) -> DailyPaperEngine:
    return DailyPaperEngine(
        "state_machine_job",
        initial_cash=cash,
        max_positions=5,
        target_weight=0.05,
        lot_size=100,
        costs={
            "buy_commission": 0.00025,
            "sell_commission": 0.00025,
            "stamp_sell": 0.0005,
            "slippage": 0.0005,
            "min_commission": 5.0,
        },
        liquidity={
            "require_liquidity": require_liquidity,
            "min_amount": min_amount,
        },
        st_codes=st_codes,
        risk_config=risk_config,
    )


def _bar(open_: float, close: float | None = None,
         amount: float = 1e9, *, high: float | None = None,
         low: float | None = None) -> dict:
    close = close if close is not None else open_
    return {
        "open": open_,
        "high": high if high is not None else max(open_, close),
        "low": low if low is not None else min(open_, close),
        "close": close,
        "amount": amount,
        "liquidity_status": "wind_amount",
    }


def _order(side: str, intended: str, *, requested: int = 1000,
           key: str | None = None, frozen: int = 0,
           signal_event_id: str | None = None,
           submit: str | None = None) -> dict:
    return {
        "id": f"ord_{key or side}_{intended}",
        "wind_code": CODE,
        "side": side,
        "status": "pending",
        "intended_date": intended,
        "submit_date": submit or intended,
        "requested_shares": requested,
        "frozen_shares": frozen,
        "idempotency_key": key or f"{CODE}:{intended}:{side}",
        "signal_event_id": signal_event_id,
    }


def _events(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=[
        "code", "date", "side", "strength", "reason",
        "signal_price", "signal_event_id",
    ])


def _load_position(engine: DailyPaperEngine, *, shares: int,
                   available: int, frozen: int,
                   avg_cost: float = 10.0, highest_price: float | None = None,
                   bars_held: int = 0) -> None:
    engine.load_state(
        engine.cash,
        [{
            "wind_code": CODE,
            "shares": shares,
            "available_shares": available,
            "frozen_shares": frozen,
            "avg_cost": avg_cost,
            "cost_amount": shares * avg_cost,
            "last_price": avg_cost,
            "highest_price": highest_price if highest_price is not None else avg_cost,
            "bars_held": bars_held,
        }],
        [],
    )


# --------------------------------------------------------------------------- #
# 涨跌停 / 板块 / ST 近似口径
# --------------------------------------------------------------------------- #

def test_limit_prices_round_to_cent_and_board_rules():
    # 主板非 ST：10%
    up, down, pct = limit_prices(10.0, "600000.SH")
    assert (up, down, pct) == (11.0, 9.0, 0.10)
    # 主板 ST 仅在显式提供主数据时降为 5%
    assert limit_pct("600000.SH", is_st=True) == 0.05
    up_st, down_st, _ = limit_prices(10.0, "600000.SH", is_st=True)
    assert (up_st, down_st) == (10.5, 9.5)
    # 创业板 / 科创板 20%，北交所 30%
    assert limit_prices(10.0, "300001.SZ")[0] == 12.0
    assert limit_prices(10.0, "688001.SH")[0] == 12.0
    assert limit_prices(10.0, "830001.BJ")[0] == 13.0
    # 无前收时不给停板价
    assert limit_prices(None, "600000.SH") == (None, None, 0.10)


def test_unknown_st_is_approx_and_flagged():
    engine = _engine(st_codes=None)
    assert engine.st_data_status == "missing_approx"
    # 未提供 ST 主数据时，600 代码按主板 10%，且审计 basis 标注近似。
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, key="buy_limit_approx"))
    res = engine.step(D1, {CODE: _bar(11.0)},
                      _events([]), None)
    assert res.orders[0]["status"] == "rejected"
    assert res.orders[0]["reject_reason"] == "limit_up"
    audit = res.limit_audit[0]
    assert audit["is_st"] is False
    assert audit["basis"] == "board_prefix_approx_no_st_master"
    assert DATA_NOTICES  # 静态缺口声明非空


def test_explicit_st_uses_five_percent_limit():
    engine = _engine(st_codes={CODE})
    engine._prev_close[CODE] = 10.0
    # 10.5 恰为 ST 涨停价 -> 拒买
    engine.pending.append(_order("buy", D1, key="buy_st_limit"))
    res = engine.step(D1, {CODE: _bar(10.5)},
                      _events([]), None)
    assert res.orders[0]["status"] == "rejected"
    assert res.limit_audit[0]["basis"] == "exact_board_approx"


def test_limit_up_blocks_buy_without_cash_change():
    engine = _engine()
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, key="buy_up"))
    res = engine.step(D1, {CODE: _bar(11.0)}, _events([]), None)
    assert res.fills == []
    assert res.cash_ledger == []
    assert engine.cash == 1_000_000.0
    assert res.orders[0]["reject_reason"] == "limit_up"
    assert res.limit_audit[0]["side"] == "buy"


def test_limit_down_blocks_sell_and_releases_freeze():
    engine = _engine()
    # 昨日收盘已持有 1000 股，且有一笔卖单冻结 1000。
    _load_position(engine, shares=1000, available=0, frozen=1000)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(
        _order("sell", D1, requested=1000, frozen=1000, key="sell_down"))
    res = engine.step(D1, {CODE: _bar(9.0)}, _events([]), None)
    assert res.fills == []
    assert res.orders[0]["status"] == "rejected"
    assert res.orders[0]["reject_reason"] == "limit_down"
    # 冻结必须随终态拒单释放，持仓仍在，下一交易日可继续挂卖。
    pos = engine.positions[CODE]
    assert pos.shares == 1000
    assert pos.frozen == 0
    assert pos.available == 1000
    assert engine.cash == 1_000_000.0


# --------------------------------------------------------------------------- #
# T+1 / 冻结 / 部分成交
# --------------------------------------------------------------------------- #

def test_buy_t1_locked_then_settles_and_sells_next_day():
    engine = _engine()
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, key="buy_t1"))
    # D1 收盘产生次日卖出信号。
    res1 = engine.step(
        D1, {CODE: _bar(10.0)},
        _events([{
            "code": CODE, "date": D1, "side": "exit",
            "strength": 1.0, "reason": "test_exit",
            "signal_price": 10.0, "signal_event_id": "sig_exit_1",
        }]),
        D2,
    )
    assert len(res1.fills) == 1
    buy_fill = res1.fills[0]
    assert buy_fill["shares"] == 1000
    pos = engine.positions[CODE]
    # 买入当日 available=0（T+1）。
    assert pos.shares == 1000
    assert pos.available == 0
    # 收盘生成的次日卖单只能冻结可卖数量，T+1 锁定部分冻结为 0。
    assert len(res1.new_pending) == 1
    sell_order = res1.new_pending[0]
    assert sell_order["side"] == "sell"
    assert sell_order["intended_date"] == D2
    assert sell_order["frozen_shares"] == 0
    assert sell_order["signal_event_id"] == "sig_exit_1"

    # D2 开盘结算后可卖，卖单成交。
    engine._prev_close[CODE] = 10.0
    res2 = engine.step(D2, {CODE: _bar(10.0)}, _events([]), None)
    assert len(res2.fills) == 1
    sell_fill = res2.fills[0]
    assert sell_fill["shares"] == 1000
    assert engine.positions[CODE].shares == 0
    assert engine.positions[CODE].available == 0


def test_partial_sell_releases_remaining_freeze():
    engine = _engine()
    # 持有 1050 股，卖单请求 1050 并冻结 1050；按整手只能成交 1000。
    _load_position(engine, shares=1050, available=0, frozen=1050)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(
        _order("sell", D1, requested=1050, frozen=1050, key="sell_partial"))
    res = engine.step(D1, {CODE: _bar(10.0)}, _events([]), None)
    order = res.orders[0]
    assert order["status"] == "partial"
    assert order["filled_shares"] == 1000
    assert "部分成交" in (order["reject_reason"] or "")
    pos = engine.positions[CODE]
    assert pos.shares == 50
    # 剩余 50 股的冻结已释放，可继续卖。
    assert pos.frozen == 0
    assert pos.available == 50


def test_partial_buy_respects_lot_and_cash():
    engine = _engine(cash=50_000.0)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(
        _order("buy", D1, requested=100_000, key="buy_partial"))
    res = engine.step(D1, {CODE: _bar(10.0)}, _events([]), None)
    assert len(res.fills) == 1
    qty = res.fills[0]["shares"]
    assert qty % 100 == 0
    assert 0 < qty < 100_000
    assert engine.cash >= 0.0
    assert res.orders[0]["status"] == "partial"


def test_minimum_commission_charged_on_small_trade():
    engine = _engine(cash=2_000.0, require_liquidity=False)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, requested=100, key="buy_min"))
    res = engine.step(D1, {CODE: _bar(10.0)}, _events([]), None)
    assert len(res.fills) == 1
    # 100*~10.005 的按比例佣金约 0.25 元，应抬升到最低 5 元。
    assert res.fills[0]["commission"] == pytest.approx(5.0, abs=0.01)


# --------------------------------------------------------------------------- #
# 现金守恒 / 费用 / 权益恒等式
# --------------------------------------------------------------------------- #

def test_cash_ledger_and_equity_conservation():
    engine = _engine(cash=200_000.0, require_liquidity=False)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, requested=1000, key="buy_c"))
    d1 = engine.step(D1, {CODE: _bar(10.0)}, _events([]), None)
    assert len(d1.fills) == 1
    buy = d1.fills[0]
    assert buy["commission"] > 0
    assert buy["stamp_tax"] == 0.0
    assert abs(buy["net_amount"] + buy["shares"] * buy["fill_price"]
               + buy["commission"]) < 0.01

    # D2 卖出
    _load_position(engine, shares=1000, available=1000, frozen=0,
                   avg_cost=buy["fill_price"])
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("sell", D2, requested=1000, key="sell_c"))
    d2 = engine.step(D2, {CODE: _bar(10.0)}, _events([]), None)
    sell = d2.fills[0]
    assert sell["commission"] > 0
    assert sell["stamp_tax"] > 0
    assert sell["net_amount"] > 0

    # 现金流水净额 == 现金相对初始的变动（按引擎撮合顺序）。
    net_sum = round(sum(x["amount"] for x in d1.cash_ledger + d2.cash_ledger), 2)
    assert net_sum == round(engine.cash - 200_000.0, 2)
    assert engine.cash == pytest.approx(
        200_000.0 + buy["net_amount"] + sell["net_amount"], abs=0.02)

    # 每日权益 = 现金 + 持仓市值。
    for day in (d1, d2):
        eq = day.equity
        mv = sum(p["market_value"] for p in day.positions)
        assert eq["market_value"] == pytest.approx(mv, abs=0.02)
        assert eq["equity"] == pytest.approx(eq["cash"] + mv, abs=0.02)


# --------------------------------------------------------------------------- #
# 停牌 / 缺 bar / 跨日等待
# --------------------------------------------------------------------------- #

def test_suspended_day_waits_and_fills_on_resume():
    engine = _engine()
    engine.pending.append(_order("buy", D1, key="buy_suspend"))
    # D1 完全无 bar（停牌/缺数）。
    d1 = engine.step(D1, {}, _events([]), None)
    assert d1.fills == []
    assert d1.orders == []  # 等待不是终态订单，不写 orders 终态
    assert len(d1.waiting) == 1
    wait = d1.waiting[0]
    assert "no_quote" in wait["reason"]
    pending = engine.pending
    assert len(pending) == 1
    assert pending[0]["last_wait_date"] == D1
    assert pending[0]["wait_reason"] == wait["reason"]

    # D2 复牌有行情，挂单继续撮合（跨日）。
    d2 = engine.step(D2, {CODE: _bar(10.0)}, _events([]), None)
    assert len(d2.fills) == 1
    assert d2.fills[0]["fill_date"] == D2
    assert engine.pending == []


def test_bar_without_open_also_waits():
    engine = _engine()
    engine.pending.append(_order("buy", D1, key="buy_no_open"))
    d1 = engine.step(D1, {CODE: {"open": None, "close": None,
                                 "amount": 0.0}}, _events([]), None)
    assert d1.fills == []
    assert len(d1.waiting) == 1


# --------------------------------------------------------------------------- #
# 流动性 / 幂等
# --------------------------------------------------------------------------- #

def test_illiquid_rejected():
    engine = _engine(min_amount=1e12)
    engine._prev_close[CODE] = 10.0
    engine.pending.append(_order("buy", D1, key="buy_illiq"))
    res = engine.step(D1, {CODE: _bar(10.0, amount=100.0)},
                      _events([]), None)
    assert res.orders[0]["status"] == "rejected"
    assert res.orders[0]["reject_reason"].startswith("illiquid")


def test_terminal_order_is_not_replayed_and_ids_are_deterministic():
    def run_once():
        eng = _engine(require_liquidity=False)
        eng._prev_close[CODE] = 10.0
        eng.pending.append(_order("buy", D1, key="buy_det"))
        day = eng.step(D1, {CODE: _bar(10.0)}, _events([]), None)
        return day, eng

    d_a, e_a = run_once()
    d_b, e_b = run_once()
    assert d_a.fills[0]["id"] == d_b.fills[0]["id"]
    assert d_a.cash_ledger[0]["id"] == d_b.cash_ledger[0]["id"]
    assert d_a.orders[0]["id"] == d_b.orders[0]["id"]

    # 终态订单已移出 pending；用成交后状态重建再推进同一日，不会重复成交。
    e_c = _engine(require_liquidity=False)
    e_c.load_state(
        e_a.cash,
        [dict(p) for p in []],  # 持仓由下面注入
        [],
    )
    e_c.positions = dict(e_a.positions)
    e_c.pending = []
    again = e_c.step(D1, {CODE: _bar(10.0)}, _events([]), None)
    assert again.fills == []
    assert again.cash_ledger == []


# --------------------------------------------------------------------------- #
# 服务层：信号关联 / 数据缺口 / 幂等续跑
# --------------------------------------------------------------------------- #

@pytest.fixture()
def service_env(tmp_path):
    db = tmp_path / "paper_state.db"
    reports = tmp_path / "reports"
    reports.mkdir()
    svc = PaperService(db, report_dir=reports)
    df = generate_synthetic_panel(
        n_codes=2, n_days=40, start_date="2024-01-02", seed=11)
    events = ma_cross_events(df)
    yield svc, db, df, events
    svc.close()


def test_service_links_orders_to_signals_and_exposes_data_quality(
        service_env):
    svc, db, df, events = service_env
    job = svc.create_job(
        name="state-machine-link",
        universe=["600000", "600001"],
        initial_cash=1_000_000,
        start_date="2024-01-02",
        end_date="2024-12-31",
    )
    jid = job["id"]
    result = svc.start_job(
        jid, df=df, events=events,
        start="2024-01-02", end="2024-12-31", engine_name="daily")
    assert result["status"] == "completed"

    detail = svc.job_detail(jid)
    dq = detail["data_quality"]
    assert dq is not None and dq["approximate"] is True
    assert dq["static_notices"]
    assert dq["st_master"]["status"] in ("missing_approx", "provided")
    assert dq["corporate_actions"]["status"] == "unsupported_no_adjustment"
    assert dq["survivorship_bias"]["status"] == "not_corrected"
    assert dq["suspension"]["status"] == "wait_without_fill"

    # 信号带确认模式与可执行说明。
    signals = detail["signals"]
    assert signals
    for sig in signals:
        assert sig["confirm_mode"] == "ma_cross_close_approx"
        assert sig["exec_note"]

    # 订单 -> 信号外键可关联（有信号来源的订单必须能 join 到信号）。
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    linked = con.execute(
        """
        SELECT COUNT(*) FROM orders o
        JOIN signal_events s ON s.id = o.signal_event_id
        WHERE o.job_id=?
        """, (jid,)).fetchone()[0]
    null_sig = con.execute(
        "SELECT COUNT(*) FROM orders WHERE job_id=? "
        "AND signal_event_id IS NULL", (jid,)).fetchone()[0]
    total_orders = con.execute(
        "SELECT COUNT(*) FROM orders WHERE job_id=?", (jid,)).fetchone()[0]
    assert total_orders > 0
    # 至少存在可追溯的订单-信号关联；旧批量/无信号来源订单允许为 NULL，
    # 但本 daily 链路的信号订单应被关联。
    assert linked > 0
    assert linked + null_sig == total_orders
    # 每个关联的 signal_event_id 都属于同一 job。
    orphan = con.execute(
        """
        SELECT COUNT(*) FROM orders o
        LEFT JOIN signal_events s
          ON s.id=o.signal_event_id AND s.job_id=o.job_id
        WHERE o.job_id=? AND o.signal_event_id IS NOT NULL
          AND s.id IS NULL
        """, (jid,)).fetchone()[0]
    assert orphan == 0
    con.close()


def test_resume_after_completion_is_noop_and_idempotent(service_env):
    svc, db, df, events = service_env
    job = svc.create_job(
        name="state-machine-idem",
        universe=["600000", "600001"],
        initial_cash=1_000_000,
        start_date="2024-01-02",
        end_date="2024-12-31",
    )
    jid = job["id"]
    svc.start_job(
        jid, df=df, events=events,
        start="2024-01-02", end="2024-12-31", engine_name="daily")

    def counts():
        con = sqlite3.connect(db)
        try:
            out = {}
            for t in ("orders", "fills", "cash_ledger", "positions",
                      "equity_snapshots", "signal_events"):
                out[t] = con.execute(
                    f"SELECT COUNT(*) FROM {t} WHERE job_id=?",
                    (jid,)).fetchone()[0]
            return out
        finally:
            con.close()

    before = counts()
    # 已到水位后 resume：日期列表为空，不得重复成交/记账。
    again = svc.resume_job(
        jid, df=df, events=events, engine_name="daily")
    assert again["status"] == "completed"
    after = counts()
    assert after == before


def test_stop_loss_fills_at_gap_open_and_records_reason():
    engine = _engine(risk_config={"stop_loss": 0.05})
    engine._prev_close[CODE] = 10.0
    _load_position(engine, shares=1000, available=1000, frozen=0)
    # 开盘已低于 9.5 止损价，按开盘价近似成交，不假设能卖在 9.5。
    res = engine.step(D2, {CODE: _bar(9.40, 9.50, low=9.35)},
                      _events([]), None)
    assert len(res.fills) == 1
    assert res.fills[0]["shares"] == 1000
    assert res.fills[0]["fill_price"] < 9.40
    assert res.orders[0]["reject_reason"] == "risk_stop_loss"
    assert engine.positions[CODE].shares == 0
    assert engine.positions[CODE].available == 0


def test_trailing_stop_uses_high_water_mark():
    engine = _engine(risk_config={"trailing_pct": 0.10})
    engine._prev_close[CODE] = 10.5
    _load_position(
        engine, shares=1000, available=1000, frozen=0,
        avg_cost=10.0, highest_price=11.0, bars_held=1)
    # 最高水位 11.0，移动止盈线 9.9；盘中触及后按阈值近似成交。
    res = engine.step(D2, {CODE: _bar(10.00, 9.85, high=10.10, low=9.80)},
                      _events([]), None)
    assert len(res.fills) == 1
    assert res.orders[0]["reject_reason"] == "risk_trailing_stop"
    assert abs(res.fills[0]["fill_price"] - 9.9 * (1 - 0.0005)) < 0.01


def test_take_profit_fills_at_target():
    engine = _engine(risk_config={"take_profit": 0.08})
    engine._prev_close[CODE] = 10.6
    _load_position(engine, shares=1000, available=1000, frozen=0)
    res = engine.step(D2, {CODE: _bar(10.70, 10.90, high=10.95, low=10.65)},
                      _events([]), None)
    assert len(res.fills) == 1
    assert res.orders[0]["reject_reason"] == "risk_take_profit"
    assert abs(res.fills[0]["fill_price"] - 10.8 * (1 - 0.0005)) < 0.01


def test_max_hold_bars_exits_at_open():
    engine = _engine(risk_config={"max_hold_bars": 2})
    engine._prev_close[CODE] = 10.0
    _load_position(engine, shares=1000, available=1000, frozen=0, bars_held=1)
    res = engine.step(D2, {CODE: _bar(10.10, 10.20)},
                      _events([]), None)
    assert len(res.fills) == 1
    assert res.orders[0]["reject_reason"] == "risk_max_hold"
    assert engine.positions[CODE].bars_held == 2


def test_risk_exit_blocked_at_limit_down_waits_and_keeps_freeze():
    engine = _engine(risk_config={"stop_loss": 0.05})
    engine._prev_close[CODE] = 10.0
    _load_position(engine, shares=1000, available=1000, frozen=0)
    res = engine.step(D2, {CODE: _bar(9.00, 9.00, low=9.00)},
                      _events([]), None)
    assert res.fills == []
    assert len(res.orders) == 1
    assert res.orders[0]["status"] == "pending"
    assert "limit_down" in (res.orders[0]["reject_reason"] or "")
    assert "limit_down" in (res.orders[0]["wait_reason"] or "")
    pos = engine.positions[CODE]
    assert pos.shares == 1000
    assert pos.frozen == 1000
    assert pos.available == 0
    assert len(engine.pending) == 1


def test_risk_exit_blocked_by_liquidity_waits():
    engine = _engine(risk_config={"stop_loss": 0.05}, min_amount=20_000_000)
    engine._prev_close[CODE] = 10.0
    _load_position(engine, shares=1000, available=1000, frozen=0)
    res = engine.step(D2, {CODE: _bar(9.40, 9.40, amount=1_000_000)},
                      _events([]), None)
    assert res.fills == []
    assert res.orders[0]["status"] == "pending"
    assert "illiquid" in (res.orders[0]["reject_reason"] or "")
    assert "illiquid" in (res.orders[0]["wait_reason"] or "")
