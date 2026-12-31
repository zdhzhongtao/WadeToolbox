import _path  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from chanlunascan.cli import run_scan
from chanlunascan.config import load_config
from chanlunascan.data.sample_provider import SampleProvider
from chanlunascan.report.html_report import render_html
from chanlunascan.report.report import DISCLAIMER, build_report, render_markdown
from chanlunascan.screening.scoring import Candidate


def _candidate(code, kind, direction, strength, score, dt="", price=0.0, verdict="watch"):
    return Candidate(
        code=code,
        name=code,
        signal_kind=kind,
        direction=direction,
        strength=strength,
        score=score,
        summary=f"{kind} 候选信号，强度 {strength:.2f}，综合评分 {score:.2f}",
        result=None,
        signal_dt=dt,
        signal_price=price,
        verdict=verdict,
    )


class FakeSignal:
    def __init__(self, kind, direction, strength):
        self.kind = kind
        self.direction = direction
        self.strength = strength
        self.note = ""
        self.bar_index = 0
        self.price = 0.0
        self.dt = ""
        self.related = {}


class FakeResult:
    def __init__(self, code, signals):
        self.code = code
        self.signals = signals
        self.trend_state = "up"
        self.strokes = [1, 2, 3]
        self.pivots = [1, 2]
        self.fractals = [1, 2, 3, 4]
        self.error = None


WINDOW = {"period": "10", "begin_date": "2026-01-01", "end_date": "2026-12-29", "history_days": 320}


class TestReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_grouping_buy_and_sell(self):
        candidates = [
            _candidate("A", "buy1", "buy", 0.9, 0.95, verdict="buy"),
            _candidate("B", "buy2", "buy", 0.8, 0.80, verdict="buy"),
            _candidate("C", "sell1", "sell", 0.85, 0.82, verdict="sell"),
            _candidate("D", "sell2", "sell", 0.7, 0.70, verdict="sell"),
        ]
        report = build_report(candidates, [], [], WINDOW, holding_codes=["C", "D"])
        self.assertEqual([row["code"] for row in report["buy_candidates"]["buy1"]], ["A"])
        self.assertEqual([row["code"] for row in report["buy_candidates"]["buy2"]], ["B"])
        self.assertEqual([row["code"] for row in report["sell_candidates"]["sell1"]], ["C"])
        self.assertEqual([row["code"] for row in report["sell_candidates"]["sell2"]], ["D"])

    def test_watch_verdict_goes_to_watchlist(self):
        candidates = [
            _candidate("A", "buy1", "buy", 0.9, 0.95, verdict="watch"),
            _candidate("B", "sell1", "sell", 0.85, 0.82, verdict="watch"),
        ]
        report = build_report(candidates, [], [], WINDOW)
        self.assertEqual(report["buy_candidates"]["buy1"], [])
        self.assertEqual(report["sell_candidates"]["sell1"], [])
        self.assertEqual({row["code"] for row in report["watchlist"]}, {"A", "B"})

    def test_sell_candidate_only_enters_sell_list_when_holding(self):
        candidates = [
            _candidate("C", "sell1", "sell", 0.85, 0.82, verdict="sell"),
            _candidate("D", "sell1", "sell", 0.80, 0.80, verdict="sell"),
        ]
        report = build_report(candidates, [], [], WINDOW, holding_codes=["C"])
        self.assertEqual([row["code"] for row in report["sell_candidates"]["sell1"]], ["C"])
        self.assertEqual([row["code"] for row in report["watchlist"]], ["D"])

    def test_report_columns_show_signal_date_and_price(self):
        candidates = [_candidate("A", "buy1", "buy", 0.9, 0.95, dt="2026-12-28", price=12.34)]
        window = dict(WINDOW, signal_cutoff_date="2026-12-28", recent_signal_trading_days=3)
        report = build_report(candidates, [], [], window)
        markdown = render_markdown(report)
        self.assertIn("信号日", markdown)
        self.assertIn("信号价", markdown)
        self.assertIn("2026-12-28", markdown)
        self.assertIn("12.34", markdown)
        self.assertIn("最近 3 个交易日", markdown)
        html = render_html(report)
        self.assertIn("信号日", html)
        self.assertIn("12.34", html)

    def test_disclaimer_present(self):
        report = build_report([], [], [], WINDOW)
        self.assertEqual(report["disclaimer"], DISCLAIMER)
        markdown = render_markdown(report)
        self.assertIn("风险免责声明", markdown)

    def test_no_investment_advice_phrasing(self):
        candidates = [_candidate("A", "buy1", "buy", 0.9, 0.95)]
        report = build_report(candidates, [], [], WINDOW)
        markdown = render_markdown(report)
        for forbidden in ("建议买入", "建议卖出", "目标价", "保证收益"):
            self.assertNotIn(forbidden, markdown)

    def test_watchlist_attached(self):
        top = [_candidate("A", "buy1", "buy", 0.9, 0.95, verdict="buy")]
        watch = [_candidate("B", "buy2", "buy", 0.8, 0.80, verdict="watch")]
        report = build_report(top, watch, [], WINDOW)
        self.assertEqual([row["code"] for row in report["watchlist"]], ["B"])

    def test_html_rendered_offline(self):
        candidates = [_candidate("A", "buy1", "buy", 0.9, 0.95)]
        report = build_report(candidates, [], [], WINDOW)
        html = render_html(report)
        self.assertIn("<html", html)
        self.assertIn("风险提示", html)
        self.assertNotIn("http://cdn", html)
        self.assertNotIn("https://cdn", html)

    def test_ledger_block_present(self):
        ledger = {
            "open": [
                {
                    "code": "A", "kind": "buy1", "direction": "buy",
                    "signal_dt": "2026-12-01", "signal_price": 10.0,
                    "strength": 0.8, "score": 0.8, "note": "候选",
                }
            ],
            "closed": [
                {
                    "code": "B", "kind": "buy1", "direction": "buy", "close_kind": "sell1",
                    "signal_dt": "2026-12-01", "close_dt": "2026-12-10",
                    "signal_price": 10.0, "close_price": 11.0, "outcome_pct": 0.1,
                }
            ],
            "summary": {
                "open": 1, "closed": 1, "wins": 1, "losses": 0,
                "avg_outcome_pct": 0.1, "note": "历史台账统计，不代表未来收益",
            },
        }
        report = build_report([], [], [], WINDOW, ledger=ledger)
        markdown = render_markdown(report)
        self.assertIn("台账跟踪", markdown)
        self.assertIn("开放记录", markdown)
        self.assertIn("近期已了结记录", markdown)
        html = render_html(report)
        self.assertIn("台账", html)

    def test_news_block_present(self):
        news = {
            "factor_by_code": {"A": 0.5},
            "items": [
                {
                    "code": "A", "date": "2026-12-01", "title": "新闻标题",
                    "source": "来源甲", "label": "positive", "summary": "摘要",
                }
            ],
        }
        report = build_report([], [], [], WINDOW, news=news)
        markdown = render_markdown(report)
        self.assertIn("新闻背景", markdown)
        self.assertIn("新闻标题", markdown)
        html = render_html(report)
        self.assertIn("新闻", html)

    def test_disclaimer_covers_ledger_and_news(self):
        markdown = render_markdown(build_report([], [], [], WINDOW))
        self.assertIn("台账历史统计不代表未来表现", markdown)
        self.assertIn("新闻背景不构成买卖依据", markdown)

    def test_pipeline_smoke_without_engine(self):
        config = load_config()
        config["pool"]["codes"] = ["DEMO01"]
        config["report"]["out_dir"] = str(self.tmp)
        config["tracking"]["enabled"] = False

        def analyzer(records, params):
            return FakeResult("DEMO01", [FakeSignal("buy1", "buy", 0.8)])

        output = run_scan(config, provider=SampleProvider(), analyzer=analyzer)
        self.assertEqual(len(output["report"]["errors"]), 0)
        self.assertTrue(Path(output["written"]["markdown"]).exists())
        self.assertTrue(Path(output["written"]["json"]).exists())
        self.assertIn("html", output["written"])

    def test_run_scan_applies_active_profile_and_marks_report_strategy(self):
        config = load_config()
        config["pool"]["codes"] = ["DEMO01"]
        config["report"]["out_dir"] = str(self.tmp)
        config["tracking"]["enabled"] = False
        config["strategy"]["active"] = "conservative"

        def analyzer(records, params):
            # params 即被 profile 覆盖后的 engine 段；返回桩结果。
            return FakeResult("DEMO01", [FakeSignal("buy1", "buy", 0.8)])

        output = run_scan(config, provider=SampleProvider(), analyzer=analyzer)
        report = output["report"]

        # 报表策略标识正确。
        self.assertEqual(report["strategy"]["id"], "conservative")
        self.assertEqual(report["strategy"]["name"], "稳健型")
        self.assertIn("description", report["strategy"])

        # 激活 profile 的 screening 覆盖生效。
        self.assertEqual(config["screening"]["min_strength"], 0.50)
        self.assertFalse(config["screening"]["enable_sell1"])
        self.assertEqual(config["screening"]["max_results"], 15)
        # backtest 段覆盖生效。
        self.assertEqual(config["backtest"]["max_position_per_stock"], 0.15)
        self.assertEqual(config["backtest"]["max_holdings"], 6)

    def test_run_scan_unknown_profile_falls_back_default(self):
        config = load_config()
        config["pool"]["codes"] = ["DEMO01"]
        config["report"]["out_dir"] = str(self.tmp)
        config["tracking"]["enabled"] = False
        config["strategy"]["active"] = "no-such-profile"

        output = run_scan(config, provider=SampleProvider(), analyzer=lambda r, p: FakeResult("DEMO01", []))
        report = output["report"]
        self.assertEqual(report["strategy"]["id"], "default")
        self.assertEqual(config["screening"]["min_strength"], load_config()["screening"]["min_strength"])


if __name__ == "__main__":
    unittest.main()
