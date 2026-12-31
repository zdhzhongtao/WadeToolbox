import _path  # noqa: F401

import unittest

from chanlunascan.screening.scoring import (
    Candidate,
    collect_candidates,
    filter_recent_candidates,
    kind_enabled,
    rank_candidates,
    score_signal,
)

SCREENING = {
    "min_strength": 0.35,
    "max_results": 20,
    "enable_buy1": True,
    "enable_buy2": True,
    "enable_sell1": True,
    "enable_sell2": True,
    "weights": {"buy1": 1.0, "sell1": 1.0, "buy2": 0.8, "sell2": 0.8},
}


class FakeSignal:
    def __init__(self, kind, direction, strength, note="", dt="", price=0.0):
        self.kind = kind
        self.direction = direction
        self.strength = strength
        self.note = note
        self.bar_index = 0
        self.price = price
        self.dt = dt
        self.related = {}


class FakeResult:
    def __init__(self, code, signals, trend_state="up", strokes=5, pivots=5, fractals=5, error=None):
        self.code = code
        self.signals = signals
        self.trend_state = trend_state
        self.strokes = list(range(strokes))
        self.pivots = list(range(pivots))
        self.fractals = list(range(fractals))
        self.error = error


class TestScoring(unittest.TestCase):
    def test_kind_switch(self):
        self.assertTrue(kind_enabled("buy1", SCREENING))
        disabled = dict(SCREENING, enable_buy2=False)
        self.assertFalse(kind_enabled("buy2", disabled))
        self.assertFalse(kind_enabled("unknown", SCREENING))

    def test_below_min_strength_filtered(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.20)])
        self.assertIsNone(score_signal(result, result.signals[0], SCREENING))

    def test_disabled_kind_filtered(self):
        disabled = dict(SCREENING, enable_buy1=False)
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.9)])
        self.assertIsNone(score_signal(result, result.signals[0], disabled))

    def test_candidate_fields_populated(self):
        signal = FakeSignal("buy1", "buy", 0.9, "底背驰")
        result = FakeResult("A", [signal])
        candidate = score_signal(result, signal, SCREENING)
        self.assertEqual(candidate.code, "A")
        self.assertEqual(candidate.signal_kind, "buy1")
        self.assertEqual(candidate.direction, "buy")
        self.assertAlmostEqual(candidate.strength, 0.9)
        self.assertGreater(candidate.score, 0)
        self.assertIn("候选信号", candidate.summary)

    def test_ranking_order(self):
        result_a = FakeResult("A", [FakeSignal("buy1", "buy", 0.90)])
        result_b = FakeResult("B", [FakeSignal("buy2", "buy", 0.85)])
        candidates = collect_candidates([result_a, result_b], SCREENING)
        self.assertEqual([c.code for c in candidates], ["A", "B"])

    def test_error_result_skipped(self):
        broken = FakeResult("X", [FakeSignal("sell1", "sell", 0.9)], error="boom")
        self.assertEqual(collect_candidates([broken], SCREENING), [])

    def test_rank_truncation_for_watchlist(self):
        results = [
            FakeResult("A", [FakeSignal("buy1", "buy", 0.9)]),
            FakeResult("B", [FakeSignal("buy1", "buy", 0.8)]),
            FakeResult("C", [FakeSignal("buy1", "buy", 0.7)]),
        ]
        candidates = collect_candidates(results, SCREENING)
        top = rank_candidates(candidates, 2)
        watchlist = candidates[len(top):]
        self.assertEqual(len(top), 2)
        self.assertEqual([c.code for c in watchlist], ["C"])

    def test_news_factor_adjusts_score(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.5)])
        candidates = collect_candidates(
            [result], SCREENING, news_factors={"A": 1.0}, news_weight=0.2
        )
        candidate = candidates[0]
        self.assertEqual(candidate.news_factor, 1.0)
        expected = round(max(0.0, min(1.0, candidate.technical_score + 0.2 * 1.0)), 4)
        self.assertEqual(candidate.score, expected)

    def test_zero_weight_keeps_technical_score(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.9)])
        candidates = collect_candidates(
            [result], SCREENING, news_factors={"A": -1.0}, news_weight=0.0
        )
        self.assertEqual(candidates[0].score, candidates[0].technical_score)

    def test_news_factor_clamped_to_unit(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.9)])
        candidates = collect_candidates(
            [result], SCREENING, news_factors={"A": 1.0}, news_weight=1.0
        )
        self.assertLessEqual(candidates[0].score, 1.0)

    def test_dedup_keeps_higher_score_same_code_kind(self):
        signals = [
            FakeSignal("buy1", "buy", 0.9, dt="2026-12-20", price=10.0),
            FakeSignal("buy1", "buy", 0.6, dt="2026-12-28", price=11.0),
        ]
        candidates = collect_candidates([FakeResult("A", signals)], SCREENING)
        self.assertEqual(len(candidates), 1)
        self.assertAlmostEqual(candidates[0].strength, 0.9)
        self.assertEqual(candidates[0].signal_dt, "2026-12-20")

    def test_dedup_takes_newer_dt_on_tie(self):
        signals = [
            FakeSignal("buy1", "buy", 0.9, dt="2026-12-20", price=10.0),
            FakeSignal("buy1", "buy", 0.9, dt="2026-12-28", price=11.0),
        ]
        candidates = collect_candidates([FakeResult("A", signals)], SCREENING)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].signal_dt, "2026-12-28")

    def test_dedup_keeps_distinct_kinds(self):
        signals = [
            FakeSignal("buy1", "buy", 0.9, dt="2026-12-20"),
            FakeSignal("buy2", "buy", 0.8, dt="2026-12-21"),
        ]
        candidates = collect_candidates([FakeResult("A", signals)], SCREENING)
        self.assertEqual({c.signal_kind for c in candidates}, {"buy1", "buy2"})

    def test_filter_recent_uses_actual_trading_dates(self):
        candidates = [
            Candidate("A", "A", "buy1", "buy", 0.9, 0.9, "", signal_dt="2026-12-25"),
            Candidate("B", "B", "buy1", "buy", 0.9, 0.9, "", signal_dt="2026-12-29"),
            Candidate("C", "C", "buy2", "buy", 0.9, 0.9, "", signal_dt="2026-12-30"),
        ]
        dates = ["2026-12-28", "2026-12-29", "2026-12-30"]
        recent = filter_recent_candidates(candidates, dates, 3)
        self.assertEqual({c.code for c in recent}, {"B", "C"})

    def test_filter_recent_disabled_keeps_history(self):
        candidates = [
            Candidate("A", "A", "buy1", "buy", 0.9, 0.9, "", signal_dt="2026-12-01")
        ]
        self.assertEqual(filter_recent_candidates(candidates, ["2026-12-30"], 0), candidates)

    def test_verdict_buy_in_uptrend(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.9, dt="2026-12-28")], trend_state="uptrend")
        candidates = collect_candidates([result], SCREENING)
        self.assertEqual(candidates[0].verdict, "buy")
        self.assertTrue(candidates[0].verdict_reason)

    def test_verdict_buy_against_downtrend_is_watch(self):
        result = FakeResult("A", [FakeSignal("buy1", "buy", 0.9, dt="2026-12-28")], trend_state="downtrend")
        candidates = collect_candidates([result], SCREENING)
        self.assertEqual(candidates[0].verdict, "watch")

    def test_verdict_sell_in_uptrend_is_watch(self):
        result = FakeResult("A", [FakeSignal("sell1", "sell", 0.9, dt="2026-12-28")], trend_state="uptrend")
        candidates = collect_candidates([result], SCREENING)
        self.assertEqual(candidates[0].verdict, "watch")

    def test_verdict_sell_in_downtrend(self):
        result = FakeResult("A", [FakeSignal("sell1", "sell", 0.9, dt="2026-12-28")], trend_state="downtrend")
        candidates = collect_candidates([result], SCREENING)
        self.assertEqual(candidates[0].verdict, "sell")


if __name__ == "__main__":
    unittest.main()
