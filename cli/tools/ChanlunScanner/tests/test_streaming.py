"""流式批处理：分页读取、checkpoint 续跑、幂等写入、失败隔离。"""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

import _path  # noqa: F401

from chanlunascan.paper_trading.streaming import (
    InMemoryReader,
    StreamConfig,
    StreamRunner,
    idempotency_key,
)
from chanlunascan.paper_trading.synthetic import generate_synthetic_panel


class StreamingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name) / "stream"
        self.df = generate_synthetic_panel(n_codes=8, n_days=60)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _runner(self, **kw) -> StreamRunner:
        cfg = StreamConfig(out_dir=str(self.out), job_id="t", **kw)
        return StreamRunner(InMemoryReader(self.df), cfg)

    def _rows(self):
        p = self.out / "batch_results.csv"
        with p.open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))

    def test_full_run_writes_unique_rows(self):
        stats = self._runner().run()
        self.assertEqual(stats["codes_total"], 8)
        self.assertEqual(stats["codes_completed"], 8)
        self.assertEqual(stats["codes_failed"], 0)
        rows = self._rows()
        self.assertEqual(len(rows), 8)
        keys = [r["idempotency_key"] for r in rows]
        self.assertEqual(len(set(keys)), 8)
        self.assertGreater(int(rows[0]["bars"]), 0)

    def test_crash_resume_checkpoint(self):
        with self.assertRaises(SystemExit):
            self._runner().run(crash_after=3)
        cp = self.out / "checkpoint_t.json"
        self.assertTrue(cp.exists())
        first = len(self._rows())
        self.assertEqual(first, 3)
        # 续跑只处理剩余代码
        stats = self._runner().run()
        self.assertTrue(stats["checkpoint_resumed"])
        # 本次续跑处理剩余 5 个；累计完成数以 checkpoint/结果行为准。
        self.assertEqual(stats["codes_completed"], 5)
        rows = self._rows()
        self.assertEqual(len(rows), 8)
        self.assertEqual(len({r["idempotency_key"] for r in rows}), 8)
        import json
        cp_data = json.loads((self.out / "checkpoint_t.json").read_text())
        self.assertEqual(len(cp_data["completed_codes"]), 8)

    def test_idempotent_rerun_without_checkpoint(self):
        self._runner().run()
        # 删除 checkpoint 但保留结果 CSV：重跑应全部幂等跳过，不追加重复行。
        (self.out / "checkpoint_t.json").unlink()
        stats = self._runner().run()
        self.assertEqual(stats["rows_skipped_idempotent"], 8)
        self.assertEqual(len(self._rows()), 8)

    def test_failure_isolation(self):
        class FlakyReader(InMemoryReader):
            def list_codes(self, limit=None):
                return super().list_codes(limit)

            def iter_pages(self, code, start=None, end=None, page_size=2000):
                if code == "600001.SH":
                    raise RuntimeError("boom")
                yield from super().iter_pages(code, start, end, page_size)

        cfg = StreamConfig(out_dir=str(self.out), job_id="flaky")
        runner = StreamRunner(FlakyReader(self.df), cfg)
        stats = runner.run()
        self.assertEqual(stats["codes_failed"], 1)
        self.assertEqual(stats["codes_completed"], 7)
        self.assertEqual(len(stats["errors"]), 1)
        # 失败代码不写入成功结果
        rows = self._rows()
        self.assertFalse(any(r["wind_code"] == "600001.SH" for r in rows))

    def test_idempotency_key_deterministic(self):
        k1 = idempotency_key("j", "600000.SH", "2024-01-02", "2024-06-30")
        k2 = idempotency_key("j", "600000.SH", "2024-01-02", "2024-06-30")
        k3 = idempotency_key("j", "600001.SH", "2024-01-02", "2024-06-30")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)


if __name__ == "__main__":
    unittest.main()
