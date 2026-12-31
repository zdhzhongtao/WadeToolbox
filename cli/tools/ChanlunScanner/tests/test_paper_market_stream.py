from __future__ import annotations

import sqlite3

from chanlunascan.paper_trading.market import (
    SqliteDayStream,
    load_daily_panel,
    market_meta,
)


def _make_db(path):
    con = sqlite3.connect(path)
    con.execute(
        """
        CREATE TABLE kline_agg (
            wind_code TEXT, trade_date TEXT, period TEXT, source TEXT,
            adjustment_type TEXT, open REAL, high REAL, low REAL, close REAL,
            volume REAL, amount REAL, turnover_rate REAL, avg_price REAL
        )
        """
    )
    rows = []
    for code in ("000001.SZ", "000002.SZ"):
        for date, close in [("2026-01-05", 10.0), ("2026-01-06", 10.5),
                            ("2026-01-07", 11.0)]:
            rows.append((code, date, "10", "wind_mcp", "0",
                          close, close + 0.2, close - 0.2, close,
                          1000, close * 1000, 0.1, close))
    con.executemany("INSERT INTO kline_agg VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return path


def test_load_daily_panel_keyset_pages_and_date_filter(tmp_path):
    db = _make_db(tmp_path / "market.sqlite")
    df = load_daily_panel(
        db, start="2026-01-06", end="2026-01-07", page_size=3
    )
    assert len(df) == 4
    assert set(df["trade_date"]) == {"2026-01-06", "2026-01-07"}
    assert df["amount_proxy"].astype(bool).sum() == 0


def test_sqlite_stream_metadata_and_resume_watermark(tmp_path):
    db = _make_db(tmp_path / "market.sqlite")
    meta = market_meta(db, start="2026-01-06", end="2026-01-07")
    assert meta["daily_rows"] == "4"
    assert meta["daily_codes"] == "2"

    stream = SqliteDayStream(
        db, start="2026-01-06", end="2026-01-07", batch_days=1
    ).prepare()
    assert stream.code_count == 2
    assert stream.dates() == ["2026-01-06", "2026-01-07"]
    days = [day.trade_date for day in stream.iter_days()]
    assert days == ["2026-01-06", "2026-01-07"]

    stream.set_after_date("2026-01-06")
    assert stream.dates() == ["2026-01-07"]
    warm = [day.trade_date for day in stream.warmup_days("2026-01-07")]
    assert warm == ["2026-01-05", "2026-01-06", "2026-01-07"]
