import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.paths import get_paths
from aicli.report import generate_html_report
from aicli.usage.pricetable import load_price_table, remove_model_price, set_model_price
from aicli.usage.store import UsageStore


class TestPriceTableAndReport(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR")
        }
        os.environ["AICLI_HOME"] = str(self.root / "home")
        os.environ["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        os.environ["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        self.paths = get_paths()

        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_dir / "sess-cc-0001.jsonl")

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_price_table_lifecycle_and_cost_calculation(self) -> None:
        # Default empty: no guessed prices
        pt0 = load_price_table(self.paths.config_path)
        self.assertEqual(pt0.prices, {})
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
            s0 = store.query_summary(group_by="model", price_table=pt0)
            self.assertEqual(s0["totals"]["cost_label"], "未配置价格")
            self.assertIn("deepseek-flash", s0["totals"]["unpriced_models"])

            set_model_price(
                self.paths.config_path,
                "deepseek-flash",
                input_price=2.0,
                output_price=8.0,
                cache_read_price=0.5,
                cache_write_price=1.0,
            )
            pt1 = load_price_table(self.paths.config_path)
            self.assertIsNotNone(pt1.updated_at)
            # [1m] suffix fallback lookup
            self.assertIsNotNone(pt1.lookup("deepseek-flash[1m]"))

            s1 = store.query_summary(group_by="model", price_table=pt1)
            # Claude fixture tokens: in=27128, out=891, cr=26368, cw=100
            expected = (27128 * 2.0 + 891 * 8.0 + 26368 * 0.5 + 100 * 1.0) / 1_000_000.0
            self.assertAlmostEqual(s1["totals"]["cost"], round(expected, 4), places=4)

            # Generate HTML report and verify offline self-contained constraints
            rep = generate_html_report(store, pt1, reports_dir=self.paths.reports_dir)
            self.assertTrue(rep.exists())
            html_text = rep.read_text(encoding="utf-8")
            self.assertIn("AI CLI 控制台 · 本地 Token 用量报告", html_text)
            self.assertIn("<svg", html_text)
            self.assertNotIn("https://", html_text)
            self.assertNotIn("http://", html_text)
            self.assertNotIn("sk-fake", html_text)

            self.assertTrue(remove_model_price(self.paths.config_path, "deepseek-flash"))
            self.assertEqual(load_price_table(self.paths.config_path).prices, {})


if __name__ == "__main__":
    unittest.main()
