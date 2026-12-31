from __future__ import annotations

import pandas as pd

from chanlunascan.paper_trading.strategies import (
    RollingStrategySignals,
    generate_strategy_events,
)
from chanlunascan.paper_trading.synthetic import generate_synthetic_panel


def _signal_keys(events: pd.DataFrame) -> list[tuple]:
    if events is None or events.empty:
        return []
    cols = ["code", "date", "side", "reason"]
    records = events[cols].to_dict("records")
    return sorted(tuple(row[c] for c in cols) for row in records)


def test_streaming_ema_matches_batch_on_final_day():
    df = generate_synthetic_panel(
        n_codes=3, n_days=100, start_date="2024-01-02",
        codes=["600000", "600001", "600002"])
    params = {"fast": 12, "slow": 26}
    batch = generate_strategy_events(df, "ema", params)
    final_date = str(df["trade_date"].max())
    expected = _signal_keys(batch[batch["date"] == final_date])

    roller = RollingStrategySignals("ema", params=params, lookback_days=120)
    streamed: list[pd.DataFrame] = []
    for date, day in df.groupby("trade_date", sort=True):
        events = roller.update(day, str(date))
        if not events.empty:
            streamed.append(events)
    streamed_all = (
        pd.concat(streamed, ignore_index=True) if streamed
        else pd.DataFrame(columns=["code", "date", "side", "reason"]))
    streamed_final = _signal_keys(
        streamed_all[streamed_all["date"] == final_date])

    assert streamed_final == expected
    # 预热窗口不足时不产生信号，不补造历史。
    early = RollingStrategySignals("ema", params=params, lookback_days=120)
    first_day = df[df["trade_date"] == df["trade_date"].min()]
    assert early.update(first_day, str(df["trade_date"].min())).empty
