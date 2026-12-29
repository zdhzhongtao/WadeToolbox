import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.screening.scoring import Candidate
from chanlunascan.tracking.ledger import SignalLedger


def make_candidate(code, kind, direction, signal_dt, signal_price, strength=0.8, score=0.8):
    return Candidate(
        code=code,
        name=code,
        signal_kind=kind,
        direction=direction,
        strength=strength,
        score=score,
        summary=f"{kind} 候选信号",
        signal_dt=signal_dt,
        signal_price=signal_price,
    )


class TestLedger(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.file = self.tmp / "signals.json"

    def _ledger(self, enabled: bool = True) -> SignalLedger:
        return SignalLedger(self.file, enabled=enabled)

    def test_dedup_write(self):
        ledger = self._ledger()
        candidate = make_candidate("A", "buy1", "buy", "2026-12-01", 10.0)
        self.assertEqual(ledger.record_candidates([candidate], "10"), 1)
        self.assertEqual(ledger.record_candidates([candidate], "10"), 0)
        self.assertEqual(len(ledger.list_records()), 1)

    def test_buy_closed_by_sell(self):
        ledger = self._ledger()
        buy = make_candidate("A", "buy1", "buy", "2026-12-01", 10.0)
        ledger.record_candidates([buy], "10")
        sell = make_candidate("A", "sell1", "sell", "2026-12-10", 11.0)
        self.assertEqual(ledger.close_records([sell]), 1)
        record = ledger.list_records("closed")[0]
        self.assertEqual(record["close_kind"], "sell1")
        self.assertAlmostEqual(record["outcome_pct"], 0.1)

    def test_sell_closed_by_buy(self):
        ledger = self._ledger()
        sell = make_candidate("A", "sell1", "sell", "2026-12-01", 10.0)
        ledger.record_candidates([sell], "10")
        buy = make_candidate("A", "buy1", "buy", "2026-12-10", 9.0)
        ledger.close_records([buy])
        record = ledger.list_records("closed")[0]
        self.assertAlmostEqual(record["outcome_pct"], 0.1)

    def test_summary_stats(self):
        ledger = self._ledger()
        win = make_candidate("A", "buy1", "buy", "2026-12-01", 10.0)
        loss = make_candidate("B", "buy1", "buy", "2026-12-01", 10.0)
        open_one = make_candidate("C", "sell1", "sell", "2026-12-01", 10.0)
        ledger.record_candidates([win, loss, open_one], "10")
        ledger.close_records([
            make_candidate("A", "sell1", "sell", "2026-12-10", 11.0),
            make_candidate("B", "sell1", "sell", "2026-12-10", 9.0),
        ])
        summary = ledger.summary()
        self.assertEqual(summary["open"], 1)
        self.assertEqual(summary["closed"], 2)
        self.assertEqual(summary["wins"], 1)
        self.assertEqual(summary["losses"], 1)
        self.assertIsNotNone(summary["avg_outcome_pct"])
        self.assertIn("不代表未来收益", summary["note"])

    def test_disabled_does_not_write_file(self):
        ledger = self._ledger(enabled=False)
        ledger.record_candidates([make_candidate("A", "buy1", "buy", "2026-12-01", 10.0)], "10")
        self.assertFalse(self.file.exists())
        self.assertEqual(ledger.summary()["open"], 0)

    def test_corrupted_file_falls_back_empty(self):
        self.file.write_text("{not json", encoding="utf-8")
        ledger = self._ledger()
        self.assertEqual(ledger.list_records(), [])
        self.assertEqual(ledger.summary()["closed"], 0)


if __name__ == "__main__":
    unittest.main()
