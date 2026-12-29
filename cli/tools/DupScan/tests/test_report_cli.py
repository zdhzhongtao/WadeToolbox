"""DupScan report + CLI entry point tests (all writes happen in a temporary directory)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dupscan import cli  # noqa: E402
from dupscan.report import build_report, write_reports  # noqa: E402
from dupscan.scanner import scan  # noqa: E402

DUP_CONTENT = b"shared-content-for-duplicate-test-1234567890"
UNIQUE_CONTENT = b"this file is one of a kind"


class ReportAndCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "sub").mkdir()
        (self.root / "a.txt").write_bytes(DUP_CONTENT)
        (self.root / "sub" / "c.txt").write_bytes(DUP_CONTENT)
        (self.root / "unique.txt").write_bytes(UNIQUE_CONTENT)
        os.environ["DUPSCAN_DATA_DIR"] = self.tmp.name

    def tearDown(self) -> None:
        os.environ.pop("DUPSCAN_DATA_DIR", None)
        self.tmp.cleanup()

    def test_report_files_written_and_valid(self) -> None:
        report = build_report(scan(self.root))
        out_dir = Path(tempfile.mkdtemp())
        artifacts = write_reports(out_dir, report)

        self.assertTrue(Path(artifacts["json"]).is_file())
        self.assertTrue(Path(artifacts["html"]).is_file())

        saved = json.loads(Path(artifacts["json"]).read_text(encoding="utf-8"))
        self.assertEqual(saved["summary"]["duplicate_files"], 2)
        self.assertTrue(saved["meta"]["read_only"])

        html_text = Path(artifacts["html"]).read_text(encoding="utf-8")
        self.assertIn("a.txt", html_text)
        self.assertIn("只读扫描", html_text)

    def test_cli_scan_and_report_return_zero(self) -> None:
        with tempfile.TemporaryDirectory() as out:
            self.assertEqual(cli.main(["scan", str(self.root)]), 0)
            self.assertEqual(cli.main(["report", str(self.root), "--out-dir", out]), 0)
            self.assertTrue((Path(out) / "findings.json").is_file())
            self.assertTrue((Path(out) / "dupscan-report.html").is_file())

    def test_missing_root_returns_error_code(self) -> None:
        self.assertEqual(cli.main(["scan", str(self.root / "does-not-exist")]), 2)

    def test_json_output_parses(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["scan", str(self.root), "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertIn("summary", payload)
        self.assertEqual(payload["summary"]["duplicate_groups"], 1)


if __name__ == "__main__":
    unittest.main()
