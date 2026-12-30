import _path  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path

from chanlunascan.config import load_config
from chanlunascan.web.config_store import (
    get_public_config,
    save_user_config,
    update_config,
)


class TestConfigStore(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_whitelist_update_applies(self):
        update_config(
            self.cfg,
            {
                "pool": {"codes": ["AAA", "BBB"]},
                "history_days": 400,
                "web": {"port": 9000},
            },
        )
        self.assertEqual(self.cfg["pool"]["codes"], ["AAA", "BBB"])
        self.assertEqual(self.cfg["history_days"], 400)
        self.assertEqual(self.cfg["web"]["port"], 9000)

    def test_non_whitelist_keys_rejected(self):
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"notify": {"mode": "webhook"}})
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"portfolio": {"file": "/tmp/portfolio.json"}})
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"data": {"provider": "sample"}})

    def test_type_mismatch_raises_value_error(self):
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"pool": {"codes": "not-a-list"}})
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"history_days": "not-a-number"})
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"report": {"include_html": "yes"}})
        with self.assertRaises(ValueError):
            update_config(self.cfg, {"engine": "not-a-dict"})

    def test_public_config_strips_auth_hash(self):
        self.cfg["web"]["auth"] = {
            "salt": "ab",
            "hash": "cd",
            "iterations": 260_000,
        }
        public = get_public_config(self.cfg)
        self.assertNotIn("auth", public["web"])
        # 原配置保留哈希，不被快照改动
        self.assertIn("auth", self.cfg["web"])
        self.assertEqual(self.cfg["web"]["auth"]["hash"], "cd")

    def test_save_load_roundtrip(self):
        tmp_dir = Path(tempfile.mkdtemp())
        target = tmp_dir / "user_config.json"
        self.cfg["web"]["auth"] = {
            "salt": "ab",
            "hash": "cd",
            "iterations": 260_000,
        }
        update_config(self.cfg, {"pool": {"codes": ["X", "Y"]}})
        save_user_config(self.cfg, target)
        loaded = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(loaded["pool"]["codes"], ["X", "Y"])
        self.assertEqual(loaded["web"]["auth"], self.cfg["web"]["auth"])
        self.assertEqual(loaded["history_days"], self.cfg["history_days"])


if __name__ == "__main__":
    unittest.main()
