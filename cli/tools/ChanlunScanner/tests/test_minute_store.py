"""分钟 SQLite 存储：幂等 upsert、窗口读取、Wind 列映射、聚合回写。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.minute_store import (
    MinuteStore,
    code_from_wind_export_path,
    ingest_wind_export_file,
    parse_wind_kline_payload,
)
from chanlunascan.data.minutes import aggregate_minutes


def _wind_record(ts: str, close: str = "10.1") -> dict:
    return {
        "TIME": ts, "OPEN": "10.0", "HIGH": "10.2", "LOW": "9.9",
        "MATCH": close, "VOLUME": "1000", "TURNOVER": "10000.0",
        "CHANGEHANDRATE": "0.5", "AVPRICE": "10.05",
    }


def _wind_export_payload(period: str = "3") -> dict:
    return {
        "meta": {"period": period, "aftype": "0"},
        "data": {
            "columns": [
                {"name": "TIME"}, {"name": "OPEN"}, {"name": "MATCH"},
                {"name": "HIGH"}, {"name": "LOW"}, {"name": "VOLUME"},
                {"name": "TURNOVER"}, {"name": "CHANGEHANDRATE"},
                {"name": "AVPRICE"},
            ],
            "rows": [
                ["2026-12-31 09:35:00", "10.0", "10.1", "10.2", "9.9",
                 "1000", "10000.0", "0.5", "10.05"],
                ["2026-12-31 09:40:00", "10.1", "10.2", "10.3", "10.0",
                 "1100", "11220.0", "0.6", "10.18"],
            ],
        },
    }


class TestMinuteStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.db = self.tmp / "min.sqlite"
        self.store = MinuteStore(self.db)

    def tearDown(self):
        self.store.close()

    def test_ingest_and_fetch(self):
        n = self.store.ingest_wind_records(
            "600000.SH",
            [_wind_record("2026-12-30 09:35:00"),
             _wind_record("2026-12-30 09:40:00", "10.2")],
        )
        self.assertEqual(n, 2)
        bars = self.store.fetch_bars("600000.SH", "5m")
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["close"], 10.1)
        self.assertEqual(bars[0]["amount"], 10000.0)
        self.assertEqual(bars[0]["turnover_rate"], 0.5)
        self.assertEqual(bars[0]["date"], "2026-12-30")

    def test_idempotent_upsert(self):
        self.store.ingest_wind_records("A.SH", [_wind_record("2026-12-30 09:35:00")])
        # 同主键重复写入（价格更新）应覆盖而非新增
        self.store.upsert_bars("A.SH", "5m", [{
            "ts": "2026-12-30 09:35:00", "open": 10, "high": 10.2,
            "low": 9.9, "close": 10.5,
        }], source="wind_mcp")
        self.assertEqual(self.store.count("5m"), 1)
        bars = self.store.fetch_bars("A.SH", "5m")
        self.assertAlmostEqual(bars[0]["close"], 10.5)

    def test_wind_array_payload_file_import_is_idempotent(self):
        stage = self.tmp / "stage"
        stage.mkdir()
        path = stage / "600519.SH.period3.kline.json"
        path.write_text(json.dumps(_wind_export_payload()), encoding="utf-8")

        parsed, period = parse_wind_kline_payload(_wind_export_payload())
        self.assertEqual(period, "3")
        self.assertEqual(parsed[0]["TIME"], "2026-12-31 09:35:00")
        self.assertEqual(code_from_wind_export_path(path), "600519.SH")

        first = ingest_wind_export_file(self.store, path)
        second = ingest_wind_export_file(self.store, path)
        self.assertEqual(first["written"], 2)
        self.assertEqual(second["written"], 2)
        self.assertEqual(self.store.count("5m"), 2)
        bars = self.store.fetch_bars("600519.SH", "5m")
        self.assertEqual([b["close"] for b in bars], [10.1, 10.2])
        self.assertEqual(bars[0]["amount"], 10000.0)

    def test_wind_daily_payload_rejected_for_minute_import(self):
        payload = _wind_export_payload(period="10")
        with self.assertRaises(ValueError):
            parse_wind_kline_payload(payload, expected_period="3")

    def test_window_by_trade_date(self):
        self.store.upsert_bars("A.SH", "5m", [
            {"ts": "2026-12-29 14:55:00", "open": 1, "high": 1, "low": 1, "close": 1},
            {"ts": "2026-12-30 09:35:00", "open": 1, "high": 1, "low": 1, "close": 1},
        ], source="test")
        only = self.store.fetch_bars("A.SH", "5m", begin="2026-12-30")
        self.assertEqual(len(only), 1)
        self.assertEqual(only[0]["date"], "2026-12-30")

    def test_aggregate_roundtrip(self):
        raw = []
        base = "2026-12-30"
        for minute in (30, 35, 40):
            raw.append({
                "ts": f"{base} 09:{minute:02d}:00", "date": base,
                "open": 10.0, "high": 10.2, "low": 9.8,
                "close": 10.0 + minute * 0.01, "volume": 100, "amount": 1000,
            })
        bars, _ = aggregate_minutes(raw, "15m")
        written = self.store.upsert_bars("A.SH", "15m", bars, source="local_agg")
        self.assertEqual(written, 1)
        fetched = self.store.fetch_bars("A.SH", "15m")
        self.assertEqual(len(fetched), 1)
        self.assertAlmostEqual(fetched[0]["close"], bars[0]["close"])
        self.assertEqual(self.store.codes("15m"), ["A.SH"])

    def test_bad_rows_skipped(self):
        n = self.store.upsert_bars("A.SH", "5m", [
            {"ts": None, "close": 1},
            {"ts": "bad", "close": 1},
            {"ts": "2026-12-30 09:35:00", "open": 1, "high": 1, "low": 1, "close": 1},
        ], source="test")
        self.assertEqual(n, 1)

    def test_read_only_connection(self):
        self.store.upsert_bars("A.SH", "5m", [{
            "ts": "2026-12-30 09:35:00", "open": 1, "high": 1, "low": 1, "close": 1,
        }], source="test")
        ro = MinuteStore(self.db, read_only=True)
        try:
            self.assertEqual(ro.count("5m"), 1)
            with self.assertRaises(Exception):
                ro.upsert_bars("B.SH", "5m", [{
                    "ts": "2026-12-30 09:35:00", "open": 1, "high": 1,
                    "low": 1, "close": 1,
                }], source="x")
        finally:
            ro.close()


if __name__ == "__main__":
    unittest.main()
