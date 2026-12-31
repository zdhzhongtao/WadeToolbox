import _path  # noqa: F401

import re
import unittest

from chanlunascan.report.compare_report import render_compare_html, render_compare_markdown


def _result(name: str, profile_id: str, score, recommended: bool, total_return=0.1):
    return {
        "profile_id": profile_id,
        "name": name,
        "description": "",
        "builtin": True,
        "stats": {
            "trade_count": 5,
            "wins": 3,
            "losses": 2,
            "win_rate": 0.6,
            "profit_factor": 1.5,
            "max_drawdown": 0.08,
            "total_return": total_return,
            "final_equity": 1_100_000.0,
        },
        "equity_curve": [
            {"date": "2025-01-06", "equity": 1_000_000.0},
            {"date": "2025-01-07", "equity": 1_100_000.0},
        ],
        "trades": [],
        "config_summary": {},
        "errors": [],
        "score": score,
        "recommended": recommended,
    }


META = {
    "begin_date": "2025-01-06",
    "end_date": "2025-12-31",
    "universe_size": 50,
    "period": "10",
    "generated_at": "2025-12-30 16:00:00",
    "data_note": "部分标的缓存数据缺失，按缺口跳过。",
    "benchmark_code": "000300.SH",
    "linked_enabled": False,
    "higher_period": "11",
}

BENCHMARK = {
    "code": "000300.SH",
    "summary": {
        "benchmark_total_return": 0.05,
        "strategy_total_return": 0.10,
        "excess_return": 0.05,
        "benchmark_final_equity": 1_050_000.0,
        "strategy_final_equity": 1_100_000.0,
    },
    "curve": [{"date": "2025-01-06", "equity": 1_000_000.0}],
}


class TestMarkdown(unittest.TestCase):
    def test_contains_recommended_name_and_rank_row(self):
        results = [
            _result("均衡型", "balanced", 0.42, True),
            _result("低回撤", "low_drawdown", None, False),
        ]
        md = render_compare_markdown(results, META, BENCHMARK)
        self.assertIn("均衡型", md)
        self.assertIn("低回撤", md)
        self.assertIn("★ 推荐", md)
        self.assertIn("基准对照", md)
        self.assertIn("000300.SH", md)
        self.assertIn("风险免责声明", md)
        self.assertIn("部分标的缓存数据缺失", md)

    def test_score_none_row_shows_dash(self):
        results = [_result("低回撤", "low_drawdown", None, False)]
        md = render_compare_markdown(results, META, None)
        # None 综合分渲染为 '-'
        self.assertRegex(md, r"\| -\s*\|")


class TestHtml(unittest.TestCase):
    def test_contains_recommended_name_and_rank_row(self):
        results = [
            _result("均衡型", "balanced", 0.42, True),
            _result("低回撤", "low_drawdown", None, False),
        ]
        html_text = render_compare_html(results, META, BENCHMARK)
        self.assertIn("均衡型", html_text)
        self.assertIn("低回撤", html_text)
        self.assertIn("★ 推荐", html_text)
        self.assertIn("000300.SH", html_text)
        self.assertIn("风险免责声明", html_text)
        self.assertIn("部分标的缓存数据缺失", html_text)

    def test_no_external_links(self):
        results = [_result("均衡型", "balanced", 0.42, True)]
        html_text = render_compare_html(results, META, BENCHMARK)
        self.assertNotIn('href="http', html_text)
        self.assertNotIn('src="http', html_text)
        self.assertNotIn("cdn.", html_text)
        self.assertNotIn("@font-face", html_text)

    def test_score_none_row_shows_dash(self):
        results = [_result("低回撤", "low_drawdown", None, False)]
        html_text = render_compare_html(results, META, None)
        self.assertRegex(html_text, r"<td>-</td>")

    def test_empty_benchmark_still_generates(self):
        results = [_result("均衡型", "balanced", 0.42, True)]
        html_text = render_compare_html(results, META, {"code": "000300.SH", "summary": None, "curve": []})
        self.assertIn("均衡型", html_text)
        # 空基准汇总字段渲染为 '-'
        self.assertIn("-", html_text)

    def test_empty_results_still_generates(self):
        html_text = render_compare_html([], META, None)
        self.assertIn("策略排名", html_text)
        self.assertNotIn("href=\"http", html_text)

    def test_svg_present_for_curves(self):
        results = [_result("均衡型", "balanced", 0.42, True)]
        html_text = render_compare_html(results, META, BENCHMARK)
        self.assertIn("<svg", html_text)
        self.assertIn("polyline", html_text)


if __name__ == "__main__":
    unittest.main()
