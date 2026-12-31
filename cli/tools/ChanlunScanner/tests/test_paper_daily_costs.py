from __future__ import annotations

import pandas as pd

from chanlunascan.paper_trading.daily import DailyPaperEngine


def _engine(cash: float) -> DailyPaperEngine:
    return DailyPaperEngine(
        "job_cost_test",
        initial_cash=cash,
        max_positions=1,
        target_weight=0.05,
        lot_size=100,
        costs={
            "buy_commission": 0.00025,
            "sell_commission": 0.00025,
            "stamp_sell": 0.0005,
            "slippage": 0.0005,
            "min_commission": 5.0,
        },
        liquidity={"require_liquidity": False, "min_amount": 0},
    )


def _buy_order() -> dict:
    return {
        "id": "order_buy_1",
        "wind_code": "000001.SZ",
        "side": "buy",
        "intended_date": "2026-01-05",
        "submit_date": "2026-01-05",
        "requested_shares": 1000,
        "idempotency_key": "buy:000001.SZ:2026-01-05",
    }


def test_buy_rejects_when_min_commission_overdraws_cash():
    engine = _engine(1003.0)
    engine.pending.append(_buy_order())
    result = engine.step(
        "2026-01-05",
        {"000001.SZ": {"open": 10.0, "close": 10.0, "amount": 0.0}},
        pd.DataFrame(columns=["code", "date", "side"]),
        None,
    )
    assert result.fills == []
    assert result.orders[0]["status"] == "rejected"
    assert result.orders[0]["reject_reason"] == "insufficient_cash_or_lot"
    assert engine.cash == 1003.0


def test_buy_allows_exact_cash_including_min_commission():
    engine = _engine(1005.5)
    engine.pending.append(_buy_order())
    result = engine.step(
        "2026-01-05",
        {"000001.SZ": {"open": 10.0, "close": 10.0, "amount": 0.0}},
        pd.DataFrame(columns=["code", "date", "side"]),
        None,
    )
    assert len(result.fills) == 1
    assert result.fills[0]["shares"] == 100
    assert engine.cash == 0.0
