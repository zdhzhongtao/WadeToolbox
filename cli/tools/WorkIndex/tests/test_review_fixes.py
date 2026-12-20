from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex.config import Config
from workindex.index import _IndexLock, get_failures, run_index
from workindex.opener import open_search_result
from workindex.schedule import uninstall_schedule
from workindex.search import search_index
from workindex.scanner import ScanFailure, ScanResult, CandidateFile
from workindex.tokenizer import tokenize_to_text


def _make_docx(target: Path, paragraphs: list[str]) -> None:
    body = "".join(
        f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs
    )
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", doc)


class TestReviewFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp_obj.name)
        self.root = self.base / "work"
        self.data_dir = self.base / "data"
        self.db_path = self.data_dir / "index.db"
        self.log_path = self.data_dir / "logs" / "index.log"
        self.last_path = self.data_dir / "last.json"
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp_obj.cleanup()

    def _write(self, rel: str, content: str | bytes) -> Path:
        p = self.root / Path(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return p

    def test_single_cjk_char_matches_inside_longer_run(self) -> None:
        self._write("a.md", "用锁控制并发\n")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        for ch in ("锁", "控", "并"):
            res = search_index(cfg, ch, db_path=self.db_path, last_path=self.last_path)
            self.assertEqual(res.total_matched, 1, ch)
            self.assertEqual(res.results[0].line, 1)
        # 两字词仍按二元紧邻匹配
        res2 = search_index(cfg, "锁控", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res2.total_matched, 1)
        res_not = search_index(cfg, "锁并", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res_not.total_matched, 0)

    def test_corrupt_office_file_is_recorded_not_fatal(self) -> None:
        good = self.root / "good.docx"
        _make_docx(good, ["正常文档内容"])
        broken = self.root / "broken.docx"
        with zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("word/document.xml", "<w:document/>" * 500)
        raw = bytearray(broken.read_bytes())
        # 破坏 deflate 数据区，触发 zlib.error / BadZipFile
        for i in range(len(raw) // 2, len(raw) // 2 + 16):
            raw[i] ^= 0xFF
        broken.write_bytes(bytes(raw))
        self._write("plain.md", "正常文本 翡翠")

        cfg = Config(root=str(self.root), mdviewer_path="")
        summary = run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertGreaterEqual(summary.failures, 1)
        failures = get_failures(db_path=self.db_path, limit=50)
        self.assertTrue(any(f.path == "broken.docx" for f in failures))
        res = search_index(cfg, "翡翠", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res.total_matched, 1)

    def test_orphan_cleanup_keeps_docs_under_failed_directory(self) -> None:
        self._write("sub/keep.md", "保留关键词 翡翠")
        self._write("other.md", "另一篇")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)

        # 模拟下一次扫描时 sub 目录因权限/占用无法读取
        def fake_scan(c: Config) -> ScanResult:
            res = ScanResult()
            res.candidates.append(
                CandidateFile(
                    abs_path=str(self.root / "other.md"),
                    rel_path="other.md",
                    project=".",
                    ext=".md",
                    size=(self.root / "other.md").stat().st_size,
                    mtime_ns=(self.root / "other.md").stat().st_mtime_ns,
                )
            )
            res.failures.append(ScanFailure(rel_path="sub", reason="dir_access_error: denied", size=0))
            res.failed_dirs.append("sub")
            return res

        with mock.patch("workindex.index.scan_directory", side_effect=fake_scan):
            summary = run_index(cfg, full=False, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(summary.deleted, 0)
        res = search_index(cfg, "保留关键词", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res.total_matched, 1)
        self.assertEqual(res.results[0].path, "sub/keep.md")

    def test_open_uses_indexed_root_not_current_config_root(self) -> None:
        self._write("a.md", "# 标题\n根目录测试 翡翠\n")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        search_index(cfg, "翡翠", db_path=self.db_path, last_path=self.last_path)

        other_root = self.base / "another"
        other_root.mkdir()
        cfg_other = Config(root=str(other_root), mdviewer_path="")
        with mock.patch("workindex.opener._launch_with_default") as launch:
            outcome = open_search_result(cfg_other, 1, use_default=True, last_path=self.last_path)
        self.assertEqual(outcome.mode, "default")
        launch.assert_called_once()
        self.assertTrue(outcome.path.endswith("a.md"))

    def test_index_lock_rejects_concurrent_holder_and_recovers_stale(self) -> None:
        lock = self.db_path.with_name(self.db_path.name + ".lock")
        with _IndexLock(lock):
            with self.assertRaises(OSError):
                with _IndexLock(lock):
                    pass
        # 陈旧锁（不存在的 PID）应被自动回收
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("999999", encoding="ascii")
        with _IndexLock(lock):
            pass

    def test_schema_version_mismatch_is_reported(self) -> None:
        self._write("a.md", "内容")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(sqlite3.Error) as ctx:
            search_index(cfg, "内容", db_path=self.db_path, last_path=self.last_path)
        self.assertIn("schema", str(ctx.exception))

    def test_uninstall_without_times_discovers_installed_tasks(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(args, **kwargs):
            calls.append(list(args))
            if "/Query" in args and "/FO" in args and "/NH" in args:
                out = (
                    '"\\WorkIndex-Incremental-0900","N/A","Ready"\r\n'
                    '"\\WorkIndex-Incremental-1200","N/A","Ready"\r\n'
                    '"\\OtherTask","N/A","Ready"\r\n'
                ).encode("utf-8")
                return subprocess.CompletedProcess(args, 0, stdout=out, stderr=b"")
            if "/Query" in args:
                return subprocess.CompletedProcess(args, 0, stdout=b"exists", stderr=b"")
            return subprocess.CompletedProcess(args, 0, stdout=b"deleted", stderr=b"")

        results = uninstall_schedule(times=None, runner=fake_runner)
        names = [r.task_name for r in results]
        self.assertEqual(names, ["WorkIndex-Incremental-0900", "WorkIndex-Incremental-1200"])
        self.assertTrue(all(r.status == "deleted" for r in results))

    def test_relaxed_hint_when_and_query_has_no_hits(self) -> None:
        self._write("a.md", "关账平台处理超时\n")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        res = search_index(cfg, "关账 毫不相干", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res.results, [])
        self.assertEqual(len(res.relaxed_hint), 1)
        self.assertEqual(res.relaxed_hint[0]["path"], "a.md")

    def test_camel_query_snippet_locates_underscore_variant(self) -> None:
        self._write("a.md", "实现 Build_Query 方法\n")
        cfg = Config(root=str(self.root), mdviewer_path="")
        run_index(cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        res = search_index(cfg, "BuildQuery", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res.total_matched, 1)
        self.assertEqual(res.results[0].line, 1)
        self.assertIn("Build_Query", res.results[0].snippet)

    def test_ext_max_bytes_override_merges_defaults(self) -> None:
        from workindex.config import DEFAULT_EXT_MAX_BYTES, load_config

        cfg_path = self.base / "cfg" / "config.toml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            f'root = "{self.root.as_posix()}"\n[limits.ext_max_bytes]\n".docx" = 33554432\n',
            encoding="utf-8",
        )
        cfg = load_config(cfg_path)
        self.assertEqual(cfg.ext_max_bytes[".docx"], 33554432)
        self.assertEqual(cfg.ext_max_bytes[".md"], DEFAULT_EXT_MAX_BYTES[".md"])


if __name__ == "__main__":
    unittest.main()
