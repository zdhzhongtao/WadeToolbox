import _path  # noqa: F401

import json
import unittest
from pathlib import Path

from chanlunascan.config import DEFAULT_CONFIG, load_config, validate_config
from chanlunascan.screening.pool import read_list_file


REPO_ROOT = Path(__file__).resolve().parent.parent
POOL_FILE = REPO_ROOT / "config" / "pool.txt"
DEFAULT_JSON = REPO_ROOT / "config" / "default_config.json"


class TestConfig(unittest.TestCase):
    def test_shipped_json_matches_in_memory_defaults(self):
        file_cfg = load_config(str(DEFAULT_JSON))
        in_memory = load_config()
        self.assertEqual(file_cfg["pool"]["codes"], in_memory["pool"]["codes"])
        self.assertEqual(file_cfg["screening"], in_memory["screening"])
        self.assertEqual(file_cfg["schedule"], in_memory["schedule"])
        self.assertEqual(file_cfg["period"], in_memory["period"])
    def test_default_load(self):
        cfg = load_config()
        for key in ("pool", "period", "history_days", "engine", "screening", "report", "notify"):
            self.assertIn(key, cfg)
        self.assertEqual(cfg["period"], "10")
        self.assertEqual(cfg["screening"]["min_strength"], 0.35)

    def test_default_pool_matches_pool_file(self):
        cfg = load_config()
        json_codes = list(cfg["pool"]["codes"])
        file_codes = read_list_file(str(POOL_FILE))
        self.assertEqual(len(json_codes), 50)
        self.assertEqual(json_codes, file_codes)
        # 无重复、保序
        self.assertEqual(len(set(json_codes)), len(json_codes))

    def test_default_thresholds_match_plan(self):
        cfg = load_config()
        screening = cfg["screening"]
        self.assertEqual(screening["min_strength"], 0.35)
        self.assertEqual(screening["recent_signal_trading_days"], 3)
        self.assertEqual(screening["max_results"], 20)
        self.assertTrue(screening["enable_buy1"])
        self.assertTrue(screening["enable_buy2"])
        self.assertTrue(screening["enable_sell1"])
        self.assertTrue(screening["enable_sell2"])

    def test_default_schedule_is_disabled(self):
        cfg = load_config()
        schedule = cfg["schedule"]
        self.assertFalse(schedule["enabled"])
        self.assertEqual(schedule["report_time"], "16:00")
        self.assertEqual(schedule["market_close_time"], "15:00")
        self.assertEqual(schedule["data_ready_time"], "15:30")
        self.assertEqual(schedule["trade_days"], "mon-fri")

    def test_invalid_schedule_time_raises(self):
        bad = dict(DEFAULT_CONFIG)
        bad["schedule"] = {"report_time": "16点"}
        with self.assertRaises(ValueError):
            validate_config(bad)

    def test_deep_merge_overrides(self,):
        tmp = Path(self._tmp_dir) / "user_config.json"
        payload = {
            "pool": {"codes": ["AAA", "BBB"]},
            "screening": {"min_strength": 0.6},
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cfg = load_config(str(tmp))
        self.assertEqual(cfg["pool"]["codes"], ["AAA", "BBB"])
        self.assertEqual(cfg["screening"]["min_strength"], 0.6)
        # 未覆盖的嵌套键保留默认值
        self.assertEqual(cfg["engine"]["stroke_min_merged_bars"], DEFAULT_CONFIG["engine"]["stroke_min_merged_bars"])
        self.assertTrue(cfg["screening"]["enable_buy1"])

    def test_multitimeframe_default_keys_present(self):
        cfg = load_config()
        screening = cfg["screening"]
        self.assertFalse(screening["multitimeframe_enabled"])
        self.assertEqual(screening["higher_period"], "11")
        self.assertEqual(cfg["backtest"]["benchmark_code"], "000300.SH")

    def test_multitimeframe_keys_overridable_by_deep_merge(self):
        tmp = Path(self._tmp_dir) / "user_config.json"
        payload = {
            "screening": {"multitimeframe_enabled": True, "higher_period": "12"},
            "backtest": {"benchmark_code": "600519.SH"},
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cfg = load_config(str(tmp))
        self.assertTrue(cfg["screening"]["multitimeframe_enabled"])
        self.assertEqual(cfg["screening"]["higher_period"], "12")
        self.assertEqual(cfg["backtest"]["benchmark_code"], "600519.SH")

    def test_placeholder_resolved_non_windows(self):
        cfg = load_config()
        out_dir = cfg["report"]["out_dir"]
        self.assertNotIn("%LOCALAPPDATA%", out_dir)
        self.assertIn(".local/share/ChanlunScanner", out_dir)

    def test_missing_required_key_raises(self):
        bad = {"period": "10"}
        with self.assertRaises(ValueError):
            validate_config(bad)

    def setUp(self):
        import tempfile

        self._tmp_dir = tempfile.mkdtemp()


if __name__ == "__main__":
    unittest.main()
