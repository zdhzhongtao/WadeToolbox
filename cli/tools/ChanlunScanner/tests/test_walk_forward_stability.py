"""Walk-forward 稳健性门槛与衰减检查。"""

from __future__ import annotations

import unittest

from chanlunascan.strategy_lab.stability import assess_walk_forward_stability


def _fold(index: int, ret: float, fingerprint: str = "p1") -> dict:
    return {
        "fold": index,
        "selected": True,
        "oos_total_return": ret,
        "oos_sharpe_rf0": ret * 2,
        "param_fingerprint": fingerprint,
    }


class TestWalkForwardStability(unittest.TestCase):
    def test_insufficient_samples(self) -> None:
        result = assess_walk_forward_stability([_fold(1, 0.01)])
        self.assertEqual(result["status"], "insufficient_samples")
        self.assertFalse(result["eligible_for_automatic_adoption"])
        self.assertTrue(any("样本不足" in x for x in result["blockers"]))

    def test_negative_fold_ratio_is_not_ready(self) -> None:
        folds = [_fold(i, -0.01 if i < 4 else 0.01) for i in range(6)]
        result = assess_walk_forward_stability(folds)
        self.assertEqual(result["status"], "not_ready")
        self.assertLess(result["sample"]["positive_fold_ratio"], 0.5)

    def test_recent_return_reversal_blocks_candidate(self) -> None:
        returns = [0.02, 0.03, 0.025, -0.01, -0.02, -0.015]
        folds = [_fold(i, value) for i, value in enumerate(returns)]
        result = assess_walk_forward_stability(folds)
        self.assertEqual(result["status"], "not_ready")
        self.assertTrue(any("衰减/反转" in x for x in result["blockers"]))
        self.assertIsNotNone(result["return_decay"]["late_to_early_return_ratio"])

    def test_high_parameter_switch_rate_warns(self) -> None:
        folds = [
            _fold(i, 0.01, f"p{i}")
            for i in range(6)
        ]
        result = assess_walk_forward_stability(
            folds, max_parameter_change_rate=0.5
        )
        self.assertEqual(result["status"], "watch")
        self.assertTrue(any("参数切换率" in x for x in result["warnings"]))

    def test_stable_positive_folds_can_be_candidate(self) -> None:
        folds = [_fold(i, 0.01 + i * 0.001, "same") for i in range(6)]
        result = assess_walk_forward_stability(folds)
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["parameter_stability"]["adjacent_change_rate"], 0.0)
        self.assertTrue(result["human_confirmation_required"])


if __name__ == "__main__":
    unittest.main()
