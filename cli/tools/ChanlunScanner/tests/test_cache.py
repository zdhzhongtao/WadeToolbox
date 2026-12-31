import _path  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.data.cache import CacheStore


def _bar(day: str, close: float) -> dict:
    return {
        "date": day,
        "dt": day,
        "open": close,
        "high": close + 0.2,
        "low": close - 0.2,
        "close": close,
        "volume": 1000,
        "amount": close * 1000,
        "turnover": 1.0,
    }


class TestCache(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = CacheStore(self.tmp)

    def test_save_and_load(self):
        bars = [_bar("2026-12-01", 10.0), _bar("2026-12-02", 10.5)]
        self.store.save("AAA", "10", "test", bars)
        loaded = self.store.load("AAA", "10")
        self.assertEqual(len(loaded), 2)
        self.assertEqual(loaded[0]["date"], "2026-12-01")

    def test_incremental_merge_dedup_and_sort(self):
        self.store.save("AAA", "10", "test", [_bar("2026-12-02", 10.5), _bar("2026-12-01", 10.0)])
        # 新记录覆盖同一日期的旧收盘价，并补充新日期
        self.store.save(
            "AAA",
            "10",
            "test",
            [_bar("2026-12-01", 11.0), _bar("2026-12-03", 10.8)],
        )
        loaded = self.store.load("AAA", "10")
        self.assertEqual([b["date"] for b in loaded], ["2026-12-01", "2026-12-02", "2026-12-03"])
        day1 = next(b for b in loaded if b["date"] == "2026-12-01")
        self.assertEqual(day1["close"], 11.0)

    def test_missing_file_returns_empty(self):
        self.assertEqual(self.store.load("NOPE", "10"), [])

    def test_corrupted_json_returns_empty(self):
        path = self.store._path("BAD", "10")
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.store.load("BAD", "10"), [])

    def test_schema_payload(self):
        self.store.save("AAA", "10", "wind_export", [_bar("2026-12-01", 10.0)])
        payload = json.loads(self.store._path("AAA", "10").read_text(encoding="utf-8"))
        self.assertEqual(payload["code"], "AAA")
        self.assertEqual(payload["period"], "10")
        self.assertEqual(payload["source"], "wind_export")
        self.assertIn("bars", payload)

    def test_underscore_code_name_matches_export_script(self):
        bars = [_bar("2026-12-30", 10.0)]
        path = self.store.cache_dir / "000001_SZ_10.json"
        path.write_text(json.dumps({"code": "000001.SZ", "bars": bars}), encoding="utf-8")
        loaded = self.store.load("000001.SZ", "10")
        self.assertEqual([bar["date"] for bar in loaded], ["2026-12-30"])

    def test_legacy_dotted_code_name_fallback(self):
        bars = [_bar("2026-12-30", 10.0)]
        legacy = self.store.cache_dir / "000001.SZ_10.json"
        legacy.write_text(json.dumps({"code": "000001.SZ", "bars": bars}), encoding="utf-8")
        loaded = self.store.load("000001.SZ", "10")
        self.assertEqual([bar["date"] for bar in loaded], ["2026-12-30"])

    def test_cached_codes_normalize_underscore_names(self):
        (self.store.cache_dir / "000001_SZ_10.json").write_text(
            json.dumps({"code": "000001.SZ", "bars": []}), encoding="utf-8"
        )
        self.assertEqual(self.store.cached_codes("10"), ["000001.SZ"])


if __name__ == "__main__":
    unittest.main()
