from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex.config import Config
from workindex.index import get_failures, get_stats, run_index
from workindex.search import SearchFilters, search_index


def _set_mtime_days_ago(path: Path, days: int) -> None:
    ts = (datetime.now() - timedelta(days=days)).timestamp()
    os.utime(path, (ts, ts))


class TestIndexAndSearch(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp_obj.name)
        self.root = self.base / "work"
        self.data_dir = self.base / "data"
        self.db_path = self.data_dir / "index.db"
        self.log_path = self.data_dir / "logs" / "index.log"
        self.last_path = self.data_dir / "last.json"

        self.root.mkdir(parents=True)
        self._build_fixture_tree()
        self.cfg = Config(root=str(self.root), max_file_bytes=4096, ext_max_bytes={".md": 8192, ".txt": 8192})

    def tearDown(self) -> None:
        self.tmp_obj.cleanup()

    def _write(self, rel: str, content: str | bytes, encoding: str = "utf-8", days_ago: int = 1) -> Path:
        p = self.root / Path(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding=encoding)
        _set_mtime_days_ago(p, days_ago)
        return p

    def _build_fixture_tree(self) -> None:
        # PersonalNote _wiz / _youdao / _work
        self._write(
            "Tools.Document/PersonalNote/_wiz/01/关账超时排查.md",
            "---\ntitle: 关账超时排查\nwiz_doc_guid: g-001\n---\n\n第一行背景\n第二行记录 Flow 超时问题 和 锁 竞争\n第三行修复步骤\n",
            days_ago=10,
        )
        self._write(
            "Tools.Document/PersonalNote/_youdao/我写的/关账复盘.md",
            "---\ntitle: 关账复盘\nsource: youdao\n---\n# 关账复盘\n上次关账平台超时重试经验总结。\n",
            days_ago=2,
        )
        self._write(
            "Tools.Document/PersonalNote/_work/02-FCP-PP/发布说明.md",
            "---\nsource: desktop\nproject: fcp-pp\n---\n# 发布说明\n生产环境部署步骤\n",
            days_ago=1,
        )

        # Project root Note.*.txt vs nested Note.*.txt
        self._write("Alpha/Note.Alpha.txt", "Alpha 根目录笔记：关账提醒", days_ago=3)
        self._write("Alpha/Case/Sub/Note.Nested.txt", "深层嵌套笔记：关账提醒", days_ago=3)

        # Code & .scratch script & GB18030 & UTF-16 & HTML
        self._write(
            "Carlsberg/.scratch/fix_timeout.ps1",
            "# troubleshooting\nWrite-Host 'Pro_IndependentDemand 超时修复'\n",
            days_ago=4,
        )
        self._write(
            "Carlsberg/Sql/proc.sql",
            "CREATE PROCEDURE Pro_IndependentDemand AS SELECT 1;\n".encode("utf-16"),
            days_ago=5,
        )
        self._write(
            "Carlsberg/Docs/legacy_gbk.txt",
            "老文档说明\n关账流程异常处理\n".encode("gb18030"),
            days_ago=20,
        )
        self._write(
            "Carlsberg/Web/report.html",
            "<html>\n<head><title>报表</title></head>\n<body>\n<script>var secret='xyz';</script>\n<p>关账平台状态</p>\n</body></html>\n",
            days_ago=1,
        )

        # Excluded dirs, secrets, binary, oversize
        self._write("Carlsberg/node_modules/pkg/index.js", "关账 超时 Pro_IndependentDemand")
        self._write("Carlsberg/bin/Debug/out.txt", "关账 超时")
        self._write("Carlsberg/obj/tmp.json", '{"msg": "关账"}')
        self._write("Carlsberg/.env", "API_KEY=SUPERSECRETTOKEN123")
        self._write("Carlsberg/private.key", "SUPERSECRETTOKEN123")
        self._write("Carlsberg/cert.pem", "SUPERSECRETTOKEN123")
        self._write("Carlsberg/switch_test_model.ps1", "SUPERSECRETTOKEN123")
        self._write("Carlsberg/fake_binary.txt", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        self._write("Carlsberg/huge.xml", "<r>" + ("z" * 5000) + "</r>")

    def test_full_index_privacy_and_queries(self) -> None:
        before_files = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        summary = run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        after_files = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))

        # Zero pollution inside root
        self.assertEqual(before_files, after_files)
        self.assertEqual(summary.deleted, 0)
        self.assertGreaterEqual(summary.failures, 2)  # fake_binary.txt + huge.xml

        # Ensure secrets/excluded never exist anywhere in DB
        conn = sqlite3.connect(str(self.db_path))
        try:
            all_paths = [r[0] for r in conn.execute("SELECT path FROM docs")]
            all_fail_paths = [r[0] for r in conn.execute("SELECT path FROM failures")]
        finally:
            conn.close()
        for forbidden in ("node_modules", "/bin/", "/obj/", ".env", "private.key", "cert.pem", "switch_test_model"):
            self.assertFalse(any(forbidden in p for p in all_paths), f"Leak in docs: {forbidden}")
            self.assertFalse(any(forbidden in p for p in all_fail_paths), f"Leak in failures: {forbidden}")

        res_secret = search_index(self.cfg, "SUPERSECRETTOKEN123", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res_secret.results, [])

        # 2-char CJK + 1-char CJK + exact line number (Markdown frontmatter has 4 lines + blank line = line 7)
        res_2 = search_index(self.cfg, "超时", db_path=self.db_path, last_path=self.last_path)
        paths_2 = {h.path for h in res_2.results}
        self.assertIn("Tools.Document/PersonalNote/_wiz/01/关账超时排查.md", paths_2)
        self.assertIn("Carlsberg/.scratch/fix_timeout.ps1", paths_2)
        wiz_hit = next(h for h in res_2.results if h.path.endswith("关账超时排查.md"))
        self.assertEqual(wiz_hit.line, 2)  # frontmatter title contains 超时
        self.assertEqual(wiz_hit.source, "wiz")

        # Body-only term locates exact line 7 (after 4-line frontmatter + blank line + line 6)
        res_body = search_index(self.cfg, "超时问题", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(res_body.results[0].line, 7)

        res_1 = search_index(self.cfg, "锁", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual([h.path for h in res_1.results], ["Tools.Document/PersonalNote/_wiz/01/关账超时排查.md"])

        # 3-char CJK + quoted phrase order
        res_phrase_ok = search_index(self.cfg, '"超时重试"', db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(res_phrase_ok.results), 1)
        res_phrase_bad = search_index(self.cfg, '"重试超时"', db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(res_phrase_bad.results), 0)

        # Code identifier in UTF-16 SQL + .scratch PS1
        res_code = search_index(self.cfg, "Pro_IndependentDemand", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(
            {h.path for h in res_code.results},
            {"Carlsberg/.scratch/fix_timeout.ps1", "Carlsberg/Sql/proc.sql"},
        )

        # GB18030
        res_gbk = search_index(self.cfg, "关账流程", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual([h.path for h in res_gbk.results], ["Carlsberg/Docs/legacy_gbk.txt"])
        self.assertEqual(res_gbk.results[0].line, 2)

        # HTML stripped script + accurate line number
        res_html = search_index(self.cfg, "关账平台状态", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(res_html.results), 1)
        self.assertEqual(res_html.results[0].line, 5)
        self.assertEqual(
            search_index(self.cfg, "secret", db_path=self.db_path, last_path=self.last_path).results,
            [],
        )

        # --vault focuses PersonalNote + project-root Note.*.txt (not deeply nested Note.Nested.txt)
        res_vault = search_index(
            self.cfg,
            "关账",
            SearchFilters(vault=True),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        vault_paths = {h.path for h in res_vault.results}
        self.assertIn("Tools.Document/PersonalNote/_wiz/01/关账超时排查.md", vault_paths)
        self.assertIn("Tools.Document/PersonalNote/_youdao/我写的/关账复盘.md", vault_paths)
        self.assertIn("Alpha/Note.Alpha.txt", vault_paths)
        self.assertNotIn("Alpha/Case/Sub/Note.Nested.txt", vault_paths)
        self.assertNotIn("Carlsberg/Web/report.html", vault_paths)

        # --source / --project / --ext / --path / --after / --before / --sort
        res_src = search_index(
            self.cfg,
            "关账",
            SearchFilters(sources=["youdao"]),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertEqual([h.path for h in res_src.results], ["Tools.Document/PersonalNote/_youdao/我写的/关账复盘.md"])

        res_combo = search_index(
            self.cfg,
            "关账",
            SearchFilters(projects=["Carlsberg"], exts=["html"], path_substr="web", sort="path"),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertEqual([h.path for h in res_combo.results], ["Carlsberg/Web/report.html"])

        cutoff_after = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
        res_after = search_index(
            self.cfg,
            "关账",
            SearchFilters(after=cutoff_after),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertNotIn("Carlsberg/Docs/legacy_gbk.txt", {h.path for h in res_after.results})

        cutoff_before = (datetime.now() - timedelta(days=15)).strftime("%Y-%m-%d")
        res_before = search_index(
            self.cfg,
            "关账",
            SearchFilters(before=cutoff_before),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertEqual([h.path for h in res_before.results], ["Carlsberg/Docs/legacy_gbk.txt"])

        res_recent = search_index(
            self.cfg,
            "关账",
            SearchFilters(sort="recent"),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertGreaterEqual(res_recent.results[0].mtime_ns, res_recent.results[-1].mtime_ns)

        # Stats & failures
        stats = get_stats(self.db_path)
        self.assertEqual(stats["doc_count"], 9)
        self.assertEqual(stats["failure_count"], 2)
        fails = get_failures(self.db_path)
        self.assertEqual({f.path for f in fails}, {"Carlsberg/fake_binary.txt", "Carlsberg/huge.xml"})

    def test_full_index_failure_preserves_existing_index(self) -> None:
        s0 = run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertGreater(s0.added, 0)
        before_stats = get_stats(self.db_path)
        before_hits = search_index(
            self.cfg, "关账", db_path=self.db_path, last_path=self.last_path
        ).total_matched
        self.assertGreater(before_hits, 0)

        # 1) 根目录失效：--full 必须报错且不破坏既有索引
        bad_cfg = Config(root=str(self.base / "missing_root"))
        with self.assertRaises(FileNotFoundError):
            run_index(bad_cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(get_stats(self.db_path)["doc_count"], before_stats["doc_count"])
        self.assertEqual(
            search_index(
                self.cfg, "关账", db_path=self.db_path, last_path=self.last_path
            ).total_matched,
            before_hits,
        )
        self.assertEqual([p.name for p in self.data_dir.iterdir() if ".new-" in p.name], [])

        # 2) 扫描成功后建库中途崩溃：既有索引仍完整，临时库被清理
        with mock.patch("workindex.index.tokenize_to_text", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(get_stats(self.db_path)["doc_count"], before_stats["doc_count"])
        self.assertEqual(
            search_index(
                self.cfg, "关账", db_path=self.db_path, last_path=self.last_path
            ).total_matched,
            before_hits,
        )
        self.assertEqual([p.name for p in self.data_dir.iterdir() if ".new-" in p.name], [])

        # 3) 恢复正常后 --full 原子替换成功
        s1 = run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(s1.added, before_stats["doc_count"])
        self.assertEqual(get_stats(self.db_path)["doc_count"], before_stats["doc_count"])

    def test_incremental_sync_and_stale_detection(self) -> None:
        run_index(self.cfg, full=True, db_path=self.db_path, log_path=self.log_path)

        # 1. Add new file
        new_file = self._write("Alpha/new_note.md", "# 新笔记\n包含独特词 蓝鲸排查\n", days_ago=0)
        s1 = run_index(self.cfg, full=False, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(s1.added, 1)
        self.assertEqual(s1.updated, 0)
        self.assertEqual(s1.deleted, 0)
        hit = search_index(self.cfg, "蓝鲸排查", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(hit.results), 1)
        self.assertFalse(hit.results[0].stale)

        # 2. Modify on disk WITHOUT re-indexing -> stale detection!
        new_file.write_text("# 新笔记\n已变更成 河马排查\n", encoding="utf-8")
        stale_res = search_index(self.cfg, "蓝鲸排查", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(stale_res.results), 1)
        self.assertTrue(stale_res.results[0].stale)
        self.assertEqual(stale_res.results[0].stale_reason, "modified")
        self.assertEqual(stale_res.results[0].snippet, "")
        self.assertIsNone(stale_res.results[0].line)

        # 3. Re-index -> old word gone, new word hits
        s2 = run_index(self.cfg, full=False, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(s2.updated, 1)
        self.assertEqual(search_index(self.cfg, "蓝鲸排查", db_path=self.db_path, last_path=self.last_path).results, [])
        self.assertEqual(len(search_index(self.cfg, "河马排查", db_path=self.db_path, last_path=self.last_path).results), 1)

        # 4. Touch mtime without changing content -> meta_updated only
        future_ts = (datetime.now() + timedelta(seconds=60)).timestamp()
        os.utime(new_file, (future_ts, future_ts))
        s3 = run_index(self.cfg, full=False, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(s3.updated, 0)
        self.assertEqual(s3.meta_updated, 1)

        # 5. Delete without re-indexing -> stale missing
        new_file.unlink()
        missing_res = search_index(self.cfg, "河马排查", db_path=self.db_path, last_path=self.last_path)
        self.assertEqual(len(missing_res.results), 1)
        self.assertTrue(missing_res.results[0].stale)
        self.assertEqual(missing_res.results[0].stale_reason, "missing")

        # 6. Incremental delete removes orphan
        s4 = run_index(self.cfg, full=False, db_path=self.db_path, log_path=self.log_path)
        self.assertEqual(s4.deleted, 1)
        self.assertEqual(search_index(self.cfg, "河马排查", db_path=self.db_path, last_path=self.last_path).results, [])


if __name__ == "__main__":
    unittest.main()
