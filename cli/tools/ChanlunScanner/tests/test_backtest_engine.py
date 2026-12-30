import _path  # noqa: F401

import unittest

from chanlunascan.backtest.engine import run_backtest, slice_records
from chanlunascan.screening.scoring import Candidate


def _make_record(day: str, open_price: float, close_price: float) -> dict:
    return {
        "date": day,
        "dt": day,
        "open": open_price,
        "high": max(open_price, close_price),
        "low": min(open_price, close_price),
        "close": close_price,
        "volume": 1000,
        "amount": close_price * 1000,
    }


class StubStrategy:
    """固定返回预设候选的策略桩，绕过引擎信号生成以保证回测可复现。"""

    name = "stub"

    def __init__(self, candidates: list[Candidate]):
        self._candidates = candidates

    def select(self, results, screening, news_factors=None, news_weight=0.0):
        return list(self._candidates)

    def rank(self, candidates, max_results):
        return candidates[:max_results]


class TestBacktestEngine(unittest.TestCase):
    def _records(self):
        days = [
            "2025-01-06",
            "2025-01-07",
            "2025-01-08",
            "2025-01-09",
            "2025-01-10",
        ]
        record_a = [
            _make_record(days[0], 10.0, 10.0),
            _make_record(days[1], 10.0, 11.0),
            _make_record(days[2], 11.0, 12.0),
            _make_record(days[3], 12.0, 10.5),
            _make_record(days[4], 10.5, 9.5),
        ]
        record_b = [_make_record(day, 20.0, 20.0) for day in days]
        return {"A.SZ": record_a, "B.SZ": record_b}, days

    def test_slice_records_excludes_after_end_date(self):
        records, days = self._records()
        sliced = slice_records(records["A.SZ"], "2025-01-08")
        self.assertEqual([record["date"] for record in sliced], days[:3])
        self.assertTrue(all(record["date"] <= "2025-01-08" for record in sliced))

    def test_run_backtest_produces_trades_and_nonnegative_equity(self):
        records, days = self._records()
        buy = Candidate(
            code="A.SZ",
            name="A.SZ",
            signal_kind="buy1",
            direction="buy",
            strength=0.8,
            score=0.8,
            summary="",
            verdict="buy",
            signal_dt=days[0],
        )
        sell = Candidate(
            code="A.SZ",
            name="A.SZ",
            signal_kind="sell1",
            direction="sell",
            strength=0.8,
            score=0.8,
            summary="",
            verdict="sell",
            signal_dt=days[3],
        )
        strategy = StubStrategy([buy, sell])
        cfg = {
            "initial_cash": 100_000.0,
            "commission_rate": 0.0003,
            "stamp_tax_rate": 0.0005,
            "slippage_rate": 0.001,
            "max_position_per_stock": 0.2,
            "max_holdings": 10,
            "fill_rule": "next_open",
            "begin_date": days[0],
            "end_date": days[-1],
        }
        screening = {"max_results": 20, "min_strength": 0.0}

        result = run_backtest(records, strategy, screening, cfg, engine_params={})

        self.assertTrue(result.trades)
        buys = [trade for trade in result.trades if trade["side"] == "buy"]
        sells = [trade for trade in result.trades if trade["side"] == "sell"]
        self.assertTrue(buys)
        self.assertTrue(sells)

        for curve in result.equity_curve:
            self.assertGreaterEqual(curve["equity"], 0.0)

        bought = {trade["code"] for trade in buys}
        self.assertTrue(all(trade["code"] in bought for trade in sells))
        self.assertEqual(sells[0]["code"], "A.SZ")
        self.assertEqual(result.errors, [])

    def test_run_backtest_no_future_data_in_slice(self):
        records, days = self._records()
        buy = Candidate(
            code="B.SZ",
            name="B.SZ",
            signal_kind="buy1",
            direction="buy",
            strength=0.8,
            score=0.8,
            summary="",
            verdict="buy",
            signal_dt=days[1],
        )
        strategy = StubStrategy([buy])
        cfg = {
            "initial_cash": 100_000.0,
            "commission_rate": 0.0,
            "stamp_tax_rate": 0.0,
            "slippage_rate": 0.0,
            "max_position_per_stock": 0.2,
            "max_holdings": 10,
            "fill_rule": "next_open",
            "begin_date": days[0],
            "end_date": "2025-01-08",
        }
        screening = {"max_results": 20, "min_strength": 0.0}
        result = run_backtest(records, strategy, screening, cfg, engine_params={})

        curve_dates = [row["date"] for row in result.equity_curve]
        self.assertTrue(curve_dates)
        self.assertTrue(all(day <= "2025-01-08" for day in curve_dates))


if __name__ == "__main__":
    unittest.main()
