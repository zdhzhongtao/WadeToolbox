import _path  # noqa: F401

import unittest
from types import SimpleNamespace

from chanlunascan.screening.scoring import Candidate
from chanlunascan.strategy import REGISTRY, get_strategy


class TestStrategyRegistry(unittest.TestCase):
    def test_registry_contains_default(self):
        self.assertIn("default", REGISTRY)
        self.assertEqual(get_strategy("default").name, "default")

    def test_select_returns_candidate_list(self):
        strategy = get_strategy("default")
        screening = {"min_strength": 0.0, "max_results": 10}
        results = [
            SimpleNamespace(error=None, signals=[], trend_state="neutral", code="A")
        ]
        candidates = strategy.select(results, screening)
        self.assertIsInstance(candidates, list)
        self.assertTrue(all(isinstance(candidate, Candidate) for candidate in candidates))

    def test_rank_truncates_to_max_results(self):
        strategy = get_strategy("default")
        candidates = [
            Candidate(
                code=f"C{i}",
                name=f"C{i}",
                signal_kind="buy1",
                direction="buy",
                strength=0.5,
                score=0.5,
                summary="",
            )
            for i in range(5)
        ]
        ranked = strategy.rank(candidates, 2)
        self.assertEqual(len(ranked), 2)

    def test_unknown_name_falls_back_to_default(self):
        strategy = get_strategy("does-not-exist")
        self.assertEqual(strategy.name, "default")


if __name__ == "__main__":
    unittest.main()
