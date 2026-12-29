import _path  # noqa: F401

import json
import unittest
from pathlib import Path

from chanlunascan.config import DEFAULT_CONFIG, load_config, validate_config


class TestConfig(unittest.TestCase):
    def test_default_load(self):
        cfg = load_config()
        for key in ("pool", "period", "history_days", "engine", "screening", "report", "notify"):
            self.assertIn(key, cfg)
        self.assertEqual(cfg["period"], "10")
        self.assertEqual(cfg["screening"]["min_strength"], 0.35)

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
