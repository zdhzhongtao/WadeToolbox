from __future__ import annotations

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex.tokenizer import MAX_ASCII_TOKEN_LEN, parse_query, tokenize, tokenize_to_text


class TestTokenizer(unittest.TestCase):
    def test_cjk_bigrams(self) -> None:
        self.assertEqual(tokenize("关账平台"), ["关账", "账平", "平台"])
        self.assertEqual(tokenize("超时"), ["超时"])
        self.assertEqual(tokenize("关账平台超时重试"), ["关账", "账平", "平台", "台超", "超时", "时重", "重试"])

    def test_cjk_single_char(self) -> None:
        self.assertEqual(tokenize("锁"), ["锁"])
        self.assertEqual(tokenize("用 锁 控制"), ["用", "锁", "控制"])

    def test_mixed_cjk_and_ascii(self) -> None:
        self.assertEqual(tokenize("D365关账平台_v2"), ["d365", "关账", "账平", "平台", "v2"])
        self.assertEqual(
            tokenize("Pro_IndependentDemand"),
            ["pro", "independent", "demand"],
        )

    def test_camel_and_underscore_subtokens(self) -> None:
        self.assertEqual(tokenize("BuildQuery"), ["build", "query"])
        self.assertEqual(tokenize("XMLParser"), ["xml", "parser"])
        self.assertEqual(tokenize("switch_cc_model"), ["switch", "cc", "model"])
        self.assertEqual(tokenize("HTTPServer"), ["http", "server"])
        # 单个字母片段被丢弃，仅保留有意义子词
        self.assertEqual(tokenize("iPhone"), ["phone"])
        # 含字母与数字的标识符保持整体（D365 / v2 / PS1）
        self.assertEqual(tokenize("PS1"), ["ps1"])
        # 索引侧额外保留完整整词 token
        self.assertEqual(
            tokenize("Pro_IndependentDemand", include_full=True),
            ["pro", "independent", "demand", "pro_independentdemand"],
        )
        self.assertEqual(
            tokenize("BuildQuery", include_full=True),
            ["build", "query", "buildquery"],
        )

    def test_skip_pure_underscores_and_truncate(self) -> None:
        self.assertEqual(tokenize("___ ____"), [])
        long_ident = "a" * 100
        tokens = tokenize(long_ident)
        self.assertEqual(len(tokens), 1)
        self.assertEqual(len(tokens[0]), MAX_ASCII_TOKEN_LEN)
        self.assertEqual(tokens[0], long_ident[:MAX_ASCII_TOKEN_LEN])
        # 长下划线/驼峰标识符的每个子词也受长度上限约束
        long_sub = ("a" * 70) + "_" + ("B" * 10) + "Tail"
        sub_tokens = tokenize(long_sub)
        self.assertTrue(all(len(t) <= MAX_ASCII_TOKEN_LEN for t in sub_tokens))
        self.assertIn("tail", sub_tokens)

    def test_tokenize_to_text(self) -> None:
        # 索引侧额外写入 CJK 单字 token，保证单字查询（如「锁」）也能命中长词中的任意位置
        self.assertEqual(tokenize_to_text("Timeout 超时"), "timeout 超时 超 时")
        self.assertEqual(
            tokenize_to_text("BuildQuery"),
            "build query buildquery",
        )

    def test_parse_query_and_phrase(self) -> None:
        plan = parse_query('关账 "超时重试" Pro_IndependentDemand')
        self.assertIn('"关账"', plan.fts_query)
        self.assertIn('"超时 时重 重试"', plan.fts_query)
        self.assertIn('"pro"', plan.fts_query)
        self.assertIn('"independent"', plan.fts_query)
        self.assertIn('"demand"', plan.fts_query)
        # 查询侧只用子词，不再加入整词 `pro_independentdemand`
        self.assertNotIn('"pro_independentdemand"', plan.fts_query)
        self.assertEqual(plan.phrases, ["超时重试"])
        # 驼峰/下划线短语按子词顺序组成 FTS 短语
        plan_camel = parse_query('"BuildQuery"')
        self.assertEqual(plan_camel.fts_query, '"build query"')
        plan_snake = parse_query('"switch_cc_model"')
        self.assertEqual(plan_snake.fts_query, '"switch cc model"')

    def test_parse_query_fts_operator_safety(self) -> None:
        plan = parse_query("NOT foo:bar (test*) OR ^near")
        self.assertIn('"not"', plan.fts_query)
        self.assertIn('"foo"', plan.fts_query)
        self.assertIn('"bar"', plan.fts_query)
        self.assertIn('"test"', plan.fts_query)
        self.assertNotIn("(", plan.fts_query)
        self.assertNotIn("*", plan.fts_query)
        self.assertNotIn(":", plan.fts_query)

    def test_parse_query_empty_or_punctuation(self) -> None:
        self.assertEqual(parse_query("").fts_query, "")
        self.assertEqual(parse_query("   ??? ___  ").fts_query, "")


if __name__ == "__main__":
    unittest.main()
