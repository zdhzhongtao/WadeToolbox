import _path  # noqa: F401

import unittest

from chanlunascan.news.base import NewsProvider
from chanlunascan.news.context import aggregate_factor, build_news_context, label_factor


class FakeNewsProvider(NewsProvider):
    def fetch_news(self, code, begin_date, end_date):
        return [
            {"date": "2026-12-01", "title": "头条一", "source": "来源甲", "label": "positive", "summary": "摘要一"},
            {"date": "2026-12-02", "title": "头条二", "source": "来源乙", "label": "negative", "summary": "摘要二"},
        ]


class TestNewsContext(unittest.TestCase):
    def test_label_mapping(self):
        self.assertEqual(label_factor("positive"), 1.0)
        self.assertEqual(label_factor("neutral"), 0.0)
        self.assertEqual(label_factor("negative"), -1.0)
        self.assertEqual(label_factor("unknown"), 0.0)
        self.assertEqual(label_factor(None), 0.0)

    def test_aggregate_average(self):
        items = [{"label": "positive"}, {"label": "negative"}]
        self.assertEqual(aggregate_factor(items), 0.0)

    def test_empty_news_factor_zero(self):
        self.assertEqual(aggregate_factor([]), 0.0)

    def test_disabled_context_zero(self):
        context = build_news_context(FakeNewsProvider(), "A", None, None, False)
        self.assertEqual(context["factor"], 0.0)
        self.assertEqual(context["items"], [])

    def test_enabled_context_uses_provider(self):
        context = build_news_context(FakeNewsProvider(), "A", None, None, True)
        self.assertEqual(len(context["items"]), 2)
        self.assertEqual(context["factor"], 0.0)


if __name__ == "__main__":
    unittest.main()
