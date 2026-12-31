"""图表数据导出层测试（标准库 unittest）。

覆盖：
- 合成序列经 ``analyze`` 后导出契约字段完整性与长度一致性；
- 信号 / 中枢 / 笔 / 分形体字段映射与上下沿关系；
- 空序列与极少 K 线的边界兜底（空列表、不抛异常）；
- 非法数值与缺字段 dict 的安全浮点转换；
- ``period`` 覆盖与 ``code`` / ``trend_state`` / ``error`` / 备注原样透传。
"""

from __future__ import annotations

import unittest

import _path  # noqa: F401

from chanlunascan.chanlun import Bar, ChanlunResult, Signal, analyze, from_records
from chanlunascan.web.chart_data import build_chart_payload

EXPECTED_TOP_LEVEL_KEYS = {
    "code",
    "period",
    "trend_state",
    "error",
    "candles",
    "signals",
    "pivots",
    "strokes",
    "fractals",
    "macd",
    "divergence_notes",
}

CANDLE_KEYS = {"date", "open", "high", "low", "close", "volume", "amount", "turnover"}
SIGNAL_KEYS = {"kind", "direction", "date", "price", "strength", "note", "related"}
PIVOT_KEYS = {"date_start", "date_end", "upper_edge", "lower_edge", "high", "low"}
STROKE_KEYS = {"direction", "date_start", "date_end", "start_price", "end_price", "high", "low"}
FRACTAL_KEYS = {"date", "direction", "price", "high", "low"}


def _records(closes: list[float]) -> list[dict]:
    records: list[dict] = []
    for i, close in enumerate(closes):
        open_ = closes[i - 1] if i > 0 else close
        high, low = (close, open_) if close >= open_ else (open_, close)
        records.append(
            {
                "date": f"d{i:03d}",
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": 100.0 + i,
                "amount": 1000.0 + i,
                "turnover": 0.01 * i if i else None,
            }
        )
    return records


class TestChartPayloadOnSyntheticSeries(unittest.TestCase):
    def setUp(self) -> None:
        # 下跌 - 反弹 - 下跌（更低低点）- 回升 的确定性合成序列
        self.closes = [
            100, 98, 96, 94, 92, 90,
            92, 94, 96,
            94, 92, 90, 88, 86,
            88, 90, 92, 94,
        ]
        self.bars = from_records(_records(self.closes))
        self.result = analyze(self.bars)

    def test_top_level_keys_complete(self) -> None:
        payload = build_chart_payload(self.result)
        self.assertEqual(set(payload.keys()), EXPECTED_TOP_LEVEL_KEYS)

    def test_candles_match_original_bars(self) -> None:
        payload = build_chart_payload(self.result)
        self.assertEqual(len(payload["candles"]), len(self.result.bars))
        for candle, bar in zip(payload["candles"], self.result.bars):
            self.assertEqual(set(candle.keys()), CANDLE_KEYS)
            self.assertEqual(candle["date"], bar.dt)
            self.assertEqual(candle["open"], bar.open)
            self.assertEqual(candle["high"], bar.high)
            self.assertEqual(candle["low"], bar.low)
            self.assertEqual(candle["close"], bar.close)
            self.assertEqual(candle["volume"], bar.volume)
            self.assertEqual(candle["amount"], bar.amount)
            self.assertEqual(candle["turnover"], bar.turnover)
            for numeric in ("open", "high", "low", "close", "volume", "amount"):
                self.assertIsInstance(candle[numeric], float)

    def test_structure_lists_field_mapping(self) -> None:
        payload = build_chart_payload(self.result)

        for signal in payload["signals"]:
            self.assertEqual(set(signal.keys()), SIGNAL_KEYS)
            self.assertIsInstance(signal["related"], dict)
            self.assertIsInstance(signal["price"], float)
            self.assertIsInstance(signal["strength"], float)

        for pivot in payload["pivots"]:
            self.assertEqual(set(pivot.keys()), PIVOT_KEYS)
            # 中枢上沿须高于下沿
            self.assertGreater(pivot["upper_edge"], pivot["lower_edge"])

        for stroke in payload["strokes"]:
            self.assertEqual(set(stroke.keys()), STROKE_KEYS)
            self.assertIn(stroke["direction"], ("up", "down"))
            self.assertIsInstance(stroke["start_price"], float)
            self.assertIsInstance(stroke["end_price"], float)

        for fractal in payload["fractals"]:
            self.assertEqual(set(fractal.keys()), FRACTAL_KEYS)
            self.assertIn(fractal["direction"], ("top", "bottom"))
            self.assertIsInstance(fractal["price"], float)

        self.assertEqual(len(payload["macd"]), len(payload["candles"]))
        for item in payload["macd"]:
            self.assertEqual(set(item.keys()), {"date", "dif", "dea", "hist"})

    def test_no_index_fields_leaked(self) -> None:
        payload = build_chart_payload(self.result)
        forbidden = {"bar_index", "start_index", "end_index", "index", "start_fractal", "end_fractal"}
        for signal in payload["signals"]:
            self.assertFalse(forbidden.intersection(signal.keys()))
        for pivot in payload["pivots"]:
            self.assertFalse(forbidden.intersection(pivot.keys()))
        for stroke in payload["strokes"]:
            self.assertFalse(forbidden.intersection(stroke.keys()))
        for fractal in payload["fractals"]:
            self.assertFalse(forbidden.intersection(fractal.keys()))

    def test_error_none_and_passthrough_fields(self) -> None:
        payload = build_chart_payload(self.result)
        self.assertIsNone(payload["error"])
        self.assertEqual(payload["code"], self.result.code)
        self.assertEqual(payload["trend_state"], self.result.trend_state)
        self.assertEqual(payload["divergence_notes"], list(self.result.divergence_notes))

    def test_period_override(self) -> None:
        default_payload = build_chart_payload(self.result)
        self.assertEqual(default_payload["period"], self.result.period)
        override_payload = build_chart_payload(self.result, period="1d")
        self.assertEqual(override_payload["period"], "1d")


class TestChartPayloadEdgeCases(unittest.TestCase):
    def test_empty_bars_produce_empty_lists(self) -> None:
        result = analyze([])
        payload = build_chart_payload(result)
        self.assertEqual(set(payload.keys()), EXPECTED_TOP_LEVEL_KEYS)
        self.assertEqual(payload["candles"], [])
        self.assertEqual(payload["signals"], [])
        self.assertEqual(payload["pivots"], [])
        self.assertEqual(payload["strokes"], [])
        self.assertEqual(payload["fractals"], [])
        self.assertEqual(payload["macd"], [])
        self.assertEqual(payload["divergence_notes"], [])
        self.assertIsNone(payload["error"])

    def test_single_bar_does_not_raise(self) -> None:
        bars = from_records(_records([10.0]))
        result = analyze(bars)
        payload = build_chart_payload(result)
        self.assertEqual(len(payload["candles"]), 1)
        self.assertEqual(payload["signals"], [])
        self.assertEqual(payload["pivots"], [])
        self.assertEqual(payload["strokes"], [])
        self.assertEqual(payload["fractals"], [])

    def test_safe_float_fallback_on_invalid_values(self) -> None:
        bar = Bar(
            dt="x000",
            open=None,  # type: ignore[arg-type]
            high="not-a-number",  # type: ignore[arg-type]
            low=None,  # type: ignore[arg-type]
            close=None,  # type: ignore[arg-type]
            volume=None,
            amount=None,
            turnover=None,
        )
        signal = Signal(
            kind="buy1",
            bar_index=0,
            price=None,  # type: ignore[arg-type]
            dt="x000",
            direction="buy",
            strength=None,  # type: ignore[arg-type]
            note="合成信号",
            related={},
        )
        pivot = {
            "dt_start": "x000",
            "dt_end": "x001",
            "upper_edge": None,  # type: ignore[arg-type]
            "lower_edge": "bad",  # type: ignore[arg-type]
            "high": None,
            "low": None,
        }
        stroke = {
            "direction": "up",
            "dt_start": "x000",
            "dt_end": "x001",
            "start_price": None,  # type: ignore[arg-type]
            "end_price": "bad",  # type: ignore[arg-type]
            "high": None,
            "low": None,
        }
        fractal = {
            "dt": "x000",
            "direction": "top",
            "price": None,  # type: ignore[arg-type]
            "high": "bad",  # type: ignore[arg-type]
            "low": None,
        }
        result = ChanlunResult(
            code="TEST",
            period="5m",
            bars=[bar],
            merged_bars=[],
            fractals=[fractal],
            strokes=[stroke],
            pivots=[pivot],
            signals=[signal],
            divergence_notes=["备注一"],
            trend_state="unknown",
            error=None,
        )

        payload = build_chart_payload(result)

        candle = payload["candles"][0]
        self.assertEqual(candle["open"], 0.0)
        self.assertEqual(candle["high"], 0.0)
        self.assertEqual(candle["low"], 0.0)
        self.assertEqual(candle["close"], 0.0)
        self.assertEqual(candle["volume"], 0.0)
        self.assertEqual(candle["amount"], 0.0)
        self.assertIsNone(candle["turnover"])

        exported_signal = payload["signals"][0]
        self.assertEqual(exported_signal["price"], 0.0)
        self.assertEqual(exported_signal["strength"], 0.0)

        exported_pivot = payload["pivots"][0]
        self.assertEqual(exported_pivot["upper_edge"], 0.0)
        self.assertEqual(exported_pivot["lower_edge"], 0.0)

        exported_stroke = payload["strokes"][0]
        self.assertEqual(exported_stroke["start_price"], 0.0)
        self.assertEqual(exported_stroke["end_price"], 0.0)

        exported_fractal = payload["fractals"][0]
        self.assertEqual(exported_fractal["price"], 0.0)
        self.assertEqual(exported_fractal["high"], 0.0)

        self.assertEqual(payload["code"], "TEST")
        self.assertEqual(payload["period"], "5m")
        self.assertEqual(payload["divergence_notes"], ["备注一"])

    def test_clean_pivot_mapping_and_edge_order(self) -> None:
        pivot = {
            "dt_start": "d003",
            "dt_end": "d010",
            "upper_edge": 12.5,
            "lower_edge": 10.2,
            "high": 13.1,
            "low": 9.8,
            "start_index": 3,
            "end_index": 10,
        }
        result = ChanlunResult(
            code="P",
            period="60m",
            bars=[],
            merged_bars=[],
            fractals=[],
            strokes=[],
            pivots=[pivot],
            signals=[],
            divergence_notes=[],
            trend_state="consolidation",
            error=None,
        )
        payload = build_chart_payload(result)
        exported = payload["pivots"][0]
        self.assertEqual(set(exported.keys()), PIVOT_KEYS)
        self.assertEqual(exported["date_start"], "d003")
        self.assertEqual(exported["date_end"], "d010")
        self.assertGreater(exported["upper_edge"], exported["lower_edge"])
        self.assertEqual(exported["high"], 13.1)
        self.assertEqual(exported["low"], 9.8)
        # 下标字段不允许出现在导出结构中
        self.assertNotIn("start_index", exported)
        self.assertNotIn("end_index", exported)

    def test_divergence_notes_copied_not_aliased(self) -> None:
        result = analyze([])
        result.divergence_notes = ["原始备注"]
        payload = build_chart_payload(result)
        payload["divergence_notes"].append("外部追加")
        self.assertEqual(result.divergence_notes, ["原始备注"])


if __name__ == "__main__":
    unittest.main()
