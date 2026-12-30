import _path  # noqa: F401

import unittest

from chanlunascan.config import load_config
from chanlunascan.strategy.profiles import (
    get_active_profile_id,
    list_profiles,
    resolve_profile,
)


class TestProfiles(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_default_baseline_exists(self):
        profiles = list_profiles(self.cfg)
        self.assertEqual(profiles[0]["id"], "default")
        self.assertTrue(profiles[0]["builtin"])
        self.assertEqual(profiles[0]["name"], "默认策略")

    def test_active_profile_id_defaults_to_default(self):
        self.assertEqual(get_active_profile_id(self.cfg), "default")
        self.cfg["strategy"]["active"] = "p1"
        self.assertEqual(get_active_profile_id(self.cfg), "p1")
        self.cfg["strategy"]["active"] = ""
        self.assertEqual(get_active_profile_id(self.cfg), "default")

    def test_deep_merge_dict_and_list_overwrite(self):
        cfg = load_config()
        cfg["strategy"]["profiles"] = [
            {
                "id": "p1",
                "name": "激进口径",
                "description": "覆盖强度与持仓数",
                "screening": {"min_strength": 0.8, "weights": {"buy1": 0.2}},
                "engine": {"pivot_min_strokes": 5},
                "backtest": {
                    "max_holdings": 5,
                    "starting_holding": [{"code": "X.SZ", "qty": 100}],
                },
            }
        ]
        resolved = resolve_profile(cfg, "p1")
        self.assertEqual(resolved["profile_id"], "p1")
        self.assertEqual(resolved["screening"]["min_strength"], 0.8)
        # 字典递归深合并：weights.buy1 被覆盖，weights.sell1 保留基线
        self.assertEqual(resolved["screening"]["weights"]["buy1"], 0.2)
        self.assertEqual(resolved["screening"]["weights"]["sell1"], 1.0)
        # 列表整体覆盖：starting_holding 被替换而非拼接
        self.assertEqual(
            resolved["backtest"]["starting_holding"],
            [{"code": "X.SZ", "qty": 100}],
        )
        self.assertEqual(resolved["engine"]["pivot_min_strokes"], 5)
        # 未覆盖的基线字段保留
        self.assertEqual(
            resolved["backtest"]["initial_cash"], cfg["backtest"]["initial_cash"]
        )

    def test_unknown_id_falls_back_to_default(self):
        resolved = resolve_profile(self.cfg, "does-not-exist")
        self.assertEqual(resolved["profile_id"], "default")
        self.assertEqual(
            resolved["screening"]["min_strength"],
            self.cfg["screening"]["min_strength"],
        )
        self.assertEqual(resolved["engine"], self.cfg["engine"])


if __name__ == "__main__":
    unittest.main()
