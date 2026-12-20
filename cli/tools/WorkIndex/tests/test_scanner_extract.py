from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex.config import Config
from workindex.extract import ExtractionError, decode_bytes, extract_for_index, extract_html, parse_markdown_frontmatter
from workindex.scanner import is_binary_bytes, scan_directory


class TestScannerAndExtract(unittest.TestCase):
    def test_binary_detection_spares_utf16_bom(self) -> None:
        self.assertTrue(is_binary_bytes(b"abc\x00def"))
        self.assertFalse(is_binary_bytes("你好 hello".encode("utf-8")))
        self.assertFalse(is_binary_bytes("SELECT 1".encode("utf-16")))
        self.assertFalse(is_binary_bytes(b"\xfe\xff" + "SELECT 1".encode("utf-16-be")))
        self.assertTrue(is_binary_bytes("SELECT 1".encode("utf-16-be")))  # BOM-less UTF-16 has NUL bytes
        self.assertTrue(is_binary_bytes(b"\xff\xfe\x00\x00A\x00\x00\x00"))  # UTF-32LE

    def test_decode_encoding_order(self) -> None:
        text, enc = decode_bytes("\ufeff中文内容".encode("utf-8"))
        self.assertEqual(text, "中文内容")
        self.assertEqual(enc, "utf-8-sig")

        text, enc = decode_bytes("hello".encode("utf-8"))
        self.assertEqual(text, "hello")
        self.assertEqual(enc, "utf-8")

        text, enc = decode_bytes("SQL 查询脚本".encode("utf-16"))
        self.assertEqual(text, "SQL 查询脚本")
        self.assertEqual(enc, "utf-16")

        text, enc = decode_bytes("关账超时记录".encode("gb18030"))
        self.assertEqual(text, "关账超时记录")
        self.assertEqual(enc, "gb18030")

        # Even-length GB18030 with newline must NOT be mis-decoded as BOM-less UTF-16!
        even_gbk = "老文档说明\n关账流程异常处理\n".encode("gb18030")
        self.assertEqual(len(even_gbk) % 2, 0)
        text, enc = decode_bytes(even_gbk)
        self.assertEqual(text, "老文档说明\n关账流程异常处理\n")
        self.assertEqual(enc, "gb18030")

        with self.assertRaises(ExtractionError):
            decode_bytes(b"\x01\x02\x00\x03")

        with self.assertRaises(ExtractionError):
            decode_bytes(b"\xff\xfeA")  # corrupt odd-length UTF-16 BOM

    def test_markdown_frontmatter_and_wiz_inference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p_youdao = Path(tmp) / "y.md"
            p_youdao.write_text(
                '---\ntitle: "有道测试"\nsource: youdao\ntags: [sql, 超时]\n---\n\n正文内容\n',
                encoding="utf-8",
            )
            doc_y = extract_for_index(str(p_youdao), ".md")
            self.assertEqual(doc_y.source, "youdao")
            self.assertEqual(doc_y.title, "有道测试")
            self.assertIn("sql", doc_y.index_text)
            self.assertIn("正文内容", doc_y.index_text)

            p_wiz = Path(tmp) / "w.md"
            p_wiz.write_text(
                "---\ntitle: 为知笔记测试\nwiz_doc_guid: abc-123\nwiz_kb_name: secret@example.com\ntags:\n[]\n---\n\n正文\n",
                encoding="utf-8",
            )
            doc_w = extract_for_index(str(p_wiz), ".md")
            self.assertEqual(doc_w.source, "wiz")
            self.assertEqual(doc_w.title, "为知笔记测试")
            self.assertNotIn("secret@example.com", doc_w.index_text)
            self.assertIn("正文", doc_w.index_text)

            meta, body = parse_markdown_frontmatter("---\nsource: desktop\n---\n# Heading\nLine\n")
            self.assertEqual(meta["source"], "desktop")
            self.assertTrue(body.startswith("# Heading"))

    def test_html_strip_and_line_numbers(self) -> None:
        html = (
            "<html>\n"
            "<head><title>排查页</title><style>.x{color:red}</style></head>\n"
            "<body>\n"
            "<script>var hiddenToken = 123;</script>\n"
            "<table><tr><td>关账</td><td>超时</td></tr></table>\n"
            "<p>可见正文</p>\n"
            "</body></html>\n"
        )
        lines, title = extract_html(html)
        self.assertEqual(title, "排查页")
        line_map = dict(lines)
        self.assertEqual(line_map[5], "关账 超时")
        self.assertEqual(line_map[6], "可见正文")
        joined = "\n".join(text for _, text in lines)
        self.assertNotIn("hiddenToken", joined)
        self.assertNotIn("color:red", joined)

    def test_scanner_rules_and_scratch_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Included files
            (root / "Proj" / ".scratch").mkdir(parents=True)
            (root / "Proj" / ".scratch" / "fix.ps1").write_text("Write-Host 'ok'", encoding="utf-8")
            (root / "Proj" / "doc.md").write_text("hello", encoding="utf-8")

            # Excluded dirs (mixed case)
            for d in ("node_modules", ".git", "Bin", "obj", "dist", ".vs", ".next", ".venv", "__pycache__", "packages", ".gradle", ".idea"):
                p = root / "Proj" / d
                p.mkdir(parents=True)
                (p / "skip.js").write_text("skip", encoding="utf-8")

            # Ignored files (including .env* with whitelisted extensions)
            for name in (
                "app.min.js",
                "app.js.map",
                "yarn.lock",
                "cert.pfx",
                "priv.pem",
                "api.key",
                ".env",
                ".env.local",
                ".env.json",
                "foo.dll",
                "bar.exe",
                "a.zip",
                "b.7z",
                "switch_claude_model.ps1",
            ):
                (root / "Proj" / name).write_text("secret", encoding="utf-8")

            # Oversize file
            (root / "Proj" / "big.xml").write_text("<x>" + ("a" * 2048) + "</x>", encoding="utf-8")
            cfg = Config(root=str(root), max_file_bytes=1024, ext_max_bytes={".md": 4096, ".txt": 4096})

            res = scan_directory(cfg)
            rels = sorted(c.rel_path for c in res.candidates)
            self.assertEqual(rels, ["Proj/.scratch/fix.ps1", "Proj/doc.md"])
            fail_paths = [f.rel_path for f in res.failures]
            self.assertEqual(fail_paths, ["Proj/big.xml"])
            self.assertNotIn("Proj/.env", fail_paths)
            self.assertNotIn("Proj/api.key", fail_paths)
            self.assertNotIn("Proj/priv.pem", fail_paths)

    def test_scanner_handles_permission_error_and_empty_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=tmp)
            empty_res = scan_directory(cfg)
            self.assertEqual(empty_res.candidates, [])
            self.assertEqual(empty_res.failures, [])

            with mock.patch("workindex.scanner.os.scandir", side_effect=PermissionError(13, "Access denied")):
                err_res = scan_directory(cfg)
                self.assertEqual(err_res.candidates, [])
                self.assertEqual(len(err_res.failures), 1)
                self.assertIn("dir_access_error", err_res.failures[0].reason)


if __name__ == "__main__":
    unittest.main()
