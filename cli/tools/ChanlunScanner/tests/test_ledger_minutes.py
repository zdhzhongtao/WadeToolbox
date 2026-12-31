"""分钟级别台账去重键：与日K旧格式兼容，跨级别互不误去重。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from chanlunascan.tracking.ledger import SignalLedger


def _candidate(level, kind="buy1", dt="2026-12-30T10:00:00", code="600000.SH"):
    return SimpleNamespace(
        code=code, name=code, signal_kind=kind, direction="buy",
        strength=0.7, score=0.7, summary="", signal_dt=dt,
        signal_price=10.0, level=level, status="active",
    )


class TestMinuteLedgerIds(unittest.TestCase):
    def setUp(self):
        self.ledger = SignalLedger(Path(tempfile.mkdtemp()) / "ledger.json")

    def test_minute_id_has_level_suffix(self):
        self.assertEqual(
            SignalLedger._record_id("A.SH", "buy1", "2026-12-30T10:00:00", "5m"),
            "A.SH+buy1+2026-12-30T10:00:00:5m",
        )

    def test_daily_id_unchanged(self):
        self.assertEqual(
            SignalLedger._record_id("A.SH", "buy1", "2026-12-30", "10"),
            "A.SH+buy1+2026-12-30",
        )

    def test_same_signal_different_levels_both_recorded(self):
        n5 = self.ledger.record_candidates([_candidate("5m")], "5m")
        n15 = self.ledger.record_candidates([_candidate("15m")], "15m")
        self.assertEqual((n5, n15), (1, 1))
        # 重复运行幂等
        self.assertEqual(self.ledger.record_candidates([_candidate("5m")], "5m"), 0)
        records = self.ledger.list_records()
        self.assertEqual(len(records), 2)
        levels = {r["level"] for r in records}
        self.assertEqual(levels, {"5m", "15m"})
        self.assertEqual({r["signal_status"] for r in records}, {"active"})

    def test_daily_and_minute_same_dt_coexist(self):
        daily = _candidate("10", dt="2026-12-30")
        minute = _candidate("5m", dt="2026-12-30T10:00:00")
        self.assertEqual(self.ledger.record_candidates([daily], "10"), 1)
        self.assertEqual(self.ledger.record_candidates([minute], "5m"), 1)
        self.assertEqual(len(self.ledger.list_records()), 2)


if __name__ == "__main__":
    unittest.main()
