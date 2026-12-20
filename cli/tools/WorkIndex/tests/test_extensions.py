from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from workindex import extract as extract_module
from workindex.ask import ask_index, extract_keywords
from workindex.cli import main as cli_main
from workindex.config import Config, load_config, render_config_toml
from workindex.extract import (
    ExtractionError,
    SnippetLineCache,
    extract_for_index,
    extract_office_lines,
)
from workindex.format import format_ask_response, format_search_results
from workindex.index import get_failures, run_index
from workindex.scanner import scan_directory
from workindex.schedule import (
    format_schedule_results,
    install_schedule,
    parse_times,
    schedule_status,
    uninstall_schedule,
)
from workindex.search import SearchFilters, search_index


def _zip_bytes(parts: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _make_docx(paragraphs: list[str]) -> bytes:
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    return _zip_bytes({"word/document.xml": xml})


def _make_pptx(slides: list[list[str]]) -> bytes:
    parts: dict[str, str] = {}
    for idx, lines in enumerate(slides, start=1):
        paras = "".join(
            f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" for text in lines
        )
        parts[f"ppt/slides/slide{idx}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            f"<p:cSld><p:spTree>{paras}</p:spTree></p:cSld></p:sld>"
        )
    return _zip_bytes(parts)


def _make_xlsx(rows_first: list[tuple[str, str]], inline_rows: list[tuple[str, str]]) -> bytes:
    shared = "".join(f"<si><t>{text}</t></si>" for text in ("关账平台", "超时重试"))
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="汇总" sheetId="1" r:id="rId1"/>'
        '<sheet name="明细" sheetId="2" r:id="rId2"/>'
        "</sheets></workbook>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet2.xml"/>'
        "</Relationships>"
    )

    def sheet_xml(rows: list[tuple[str, str]], style: str) -> str:
        row_xml: list[str] = []
        for r_idx, (a, b) in enumerate(rows, start=1):
            if style == "shared":
                cells = (
                    f'<c r="A{r_idx}" t="s"><v>{a}</v></c>'
                    f'<c r="B{r_idx}" t="s"><v>{b}</v></c>'
                )
            else:
                cells = (
                    f'<c r="A{r_idx}" t="inlineStr"><is><t>{a}</t></is></c>'
                    f'<c r="B{r_idx}" t="inlineStr"><is><t>{b}</t></is></c>'
                )
            row_xml.append(f'<row r="{r_idx}">{cells}</row>')
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(row_xml)}</sheetData></worksheet>"
        )

    # sharedStrings 下标 0/1 对应 关账平台 / 超时重试
    shared_rows = [(str(int(a)), str(int(b))) for a, b in rows_first]
    return _zip_bytes(
        {
            "xl/workbook.xml": workbook,
            "xl/_rels/workbook.xml.rels": rels,
            "xl/sharedStrings.xml": f"<sst>{shared}</sst>",
            "xl/worksheets/sheet1.xml": sheet_xml(shared_rows, "shared"),
            "xl/worksheets/sheet2.xml": sheet_xml(inline_rows, "inline"),
        }
    )


class _TempWorkIndexBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp_obj.name)
        self.root = self.base / "work"
        self.root.mkdir(parents=True)
        self.db_path = self.base / "data" / "index.db"
        self.log_path = self.base / "data" / "logs" / "index.log"
        self.last_path = self.base / "data" / "last.json"
        self.cfg = Config(root=str(self.root))

    def tearDown(self) -> None:
        self.tmp_obj.cleanup()

    def write(self, rel: str, content: str | bytes) -> Path:
        p = self.root / Path(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return p

    def index(self, full: bool = True):
        return run_index(self.cfg, full=full, db_path=self.db_path, log_path=self.log_path)

    def search(self, query: str, **kwargs):
        filters = kwargs.pop("filters", None)
        return search_index(
            self.cfg,
            query,
            filters,
            db_path=self.db_path,
            last_path=self.last_path,
            **kwargs,
        )


class TestTokenizerEndToEnd(_TempWorkIndexBase):
    def test_camel_and_underscore_subtokens_searchable(self) -> None:
        self.write("Proj/query.cs", "public class Foo { void BuildQuery() { switch_cc_model(); } }\n")
        self.index()
        # 搜子词 query 能命中 BuildQuery
        res = self.search("query")
        self.assertEqual([h.path for h in res.results], ["Proj/query.cs"])
        self.assertIn("query", res.results[0].snippet.lower())
        # 下划线标识符子词
        self.assertEqual([h.path for h in self.search("switch").results], ["Proj/query.cs"])
        self.assertEqual([h.path for h in self.search("model").results], ["Proj/query.cs"])
        # 完整驼峰/合并小写写法仍可检索（索引侧保留整词 token）
        self.assertEqual([h.path for h in self.search("BuildQuery").results], ["Proj/query.cs"])
        self.assertEqual([h.path for h in self.search("buildquery").results], ["Proj/query.cs"])
        self.assertEqual([h.path for h in self.search('"BuildQuery"').results], ["Proj/query.cs"])
        self.assertEqual([h.path for h in self.search('"switch_cc_model"').results], ["Proj/query.cs"])


class TestOfficeExtraction(_TempWorkIndexBase):
    def test_extract_docx_pptx_xlsx(self) -> None:
        docx = _make_docx(["关账平台超时排查记录", "第二步 检查锁竞争"])
        pptx = _make_pptx([["汇报标题 演示内容"], ["第二页 数据口径"]])
        xlsx = _make_xlsx([("0", "1")], [("明细一", "内联文本")])

        doc_lines = extract_office_lines(docx, ".docx")
        self.assertEqual([t for _, t in doc_lines], ["关账平台超时排查记录", "第二步 检查锁竞争"])
        ppt_lines = extract_office_lines(pptx, ".pptx")
        self.assertEqual([t for _, t in ppt_lines], ["汇报标题 演示内容", "第二页 数据口径"])
        xls_lines = extract_office_lines(xlsx, ".xlsx")
        self.assertEqual([t for _, t in xls_lines], ["关账平台\t超时重试", "明细一\t内联文本"])

        doc = extract_for_index(self._docx_path(docx), ".docx")
        self.assertEqual(doc.encoding, "ooxml")
        self.assertIn("检查锁竞争", doc.index_text)

        with self.assertRaises(ExtractionError):
            extract_office_lines(b"not a zip at all", ".docx")

    def _docx_path(self, raw: bytes) -> str:
        p = self.base / "sample.docx"
        p.write_bytes(raw)
        return str(p)

    def test_office_files_scanned_indexed_and_searchable(self) -> None:
        self.write("Docs/report.docx", _make_docx(["关账平台超时排查记录", "第二步 检查锁竞争"]))
        self.write("Docs/deck.pptx", _make_pptx([["汇报标题 演示内容"], ["第二页 数据口径"]]))
        self.write("Docs/sheet.xlsx", _make_xlsx([("0", "1")], [("明细一", "内联文本")]))
        self.write("Docs/broken.docx", b"this is not a valid zip")
        summary = self.index()
        self.assertEqual(summary.added, 3)
        self.assertEqual(summary.failures, 1)
        self.assertIn("Docs/broken.docx", [f.path for f in get_failures(self.db_path)])

        res_doc = self.search("锁竞争")
        self.assertEqual([h.path for h in res_doc.results], ["Docs/report.docx"])
        self.assertEqual(res_doc.results[0].line, 2)
        self.assertEqual(res_doc.results[0].snippet, "第二步 检查锁竞争")

        res_ppt = self.search("数据口径")
        self.assertEqual([h.path for h in res_ppt.results], ["Docs/deck.pptx"])
        self.assertEqual(res_ppt.results[0].line, 2)

        res_xls = self.search("超时重试")
        self.assertEqual([h.path for h in res_xls.results], ["Docs/sheet.xlsx"])
        self.assertEqual(res_xls.results[0].line, 1)
        self.assertIn("超时重试", res_xls.results[0].snippet)

    def test_office_can_be_disabled_and_config_roundtrip(self) -> None:
        cfg = Config(root=str(self.root), office_enabled=False)
        self.assertFalse(any(e in cfg.effective_extensions() for e in (".docx", ".xlsx", ".pptx")))
        self.write("Docs/a.docx", _make_docx(["内容"]))
        res = scan_directory(cfg)
        self.assertEqual(res.candidates, [])
        self.assertEqual(res.skipped_ext, 1)
        toml_text = render_config_toml(Config(root=str(self.root)))
        self.assertIn("[office]", toml_text)
        self.assertIn("enabled = true", toml_text)
        cfg_dir = self.base / "cfg"
        cfg_dir.mkdir()
        (cfg_dir / "config.toml").write_text(toml_text, encoding="utf-8")
        loaded = load_config(cfg_dir / "config.toml")
        self.assertTrue(loaded.office_enabled)
        self.assertIn(".docx", loaded.effective_extensions())


class TestSnippetExtensions(_TempWorkIndexBase):
    def test_multiline_snippet_for_terms_on_different_lines(self) -> None:
        lines = [f"第{i}行 背景说明" for i in range(1, 15)]
        lines[4] = "第5行 apple 苹果记录"   # 1-based line 5
        lines[11] = "第12行 beta 香蕉记录"  # 1-based line 12
        self.write("Notes/multi.md", "\n".join(lines) + "\n")
        self.index()

        res = self.search("apple beta")
        self.assertEqual(len(res.results), 1)
        hit = res.results[0]
        self.assertEqual(hit.line, 5)
        self.assertEqual(hit.hit_lines, [5, 12])
        self.assertIn("\n", hit.snippet)
        self.assertIn("apple", hit.snippet)
        self.assertIn("beta", hit.snippet)
        # matches 偏移应在拼接后的片段内正确切出两个高亮词
        highlighted = [hit.snippet[s:e] for s, e in hit.matches]
        self.assertIn("apple", highlighted)
        self.assertIn("beta", highlighted)

        formatted = format_search_results(res, use_color=False)
        self.assertIn("第5行 apple 苹果记录", formatted)
        self.assertIn("第12行 beta 香蕉记录", formatted)
        data = hit.to_dict()
        self.assertEqual(data["hit_lines"], [5, 12])
        self.assertIn("\n", data["snippet"])

        # 单词查询仍只展示单行
        single = self.search("apple")
        self.assertEqual(single.results[0].hit_lines, [5])
        self.assertNotIn("\n", single.results[0].snippet)

    def test_snippet_line_cache_reuse_and_invalidation(self) -> None:
        p1 = self.write("Notes/a.md", "缓存验证 甲\n")
        p2 = self.write("Notes/b.md", "缓存验证 乙\n")
        self.index()
        cache = SnippetLineCache(max_entries=2)
        original = extract_module.read_lines_for_snippet
        with mock.patch.object(
            extract_module, "read_lines_for_snippet", wraps=original
        ) as read_mock:
            first = self.search("缓存验证", line_cache=cache)
            self.assertEqual(len(first.results), 2)
            self.assertEqual(read_mock.call_count, 2)
            self.assertEqual(cache.misses, 2)
            second = self.search("缓存验证", line_cache=cache)
            self.assertEqual(len(second.results), 2)
            # 第二次搜索复用缓存，不再回读/解码
            self.assertEqual(read_mock.call_count, 2)
            self.assertEqual(cache.hits, 2)

        # 文件变更（size/mtime 变化）后缓存自动失效
        p1.write_text("缓存验证 甲 已更新追加内容\n", encoding="utf-8")
        with mock.patch.object(
            extract_module, "read_lines_for_snippet", wraps=original
        ) as read_mock:
            lines = cache.get(str(p1), ".md")
            self.assertEqual(read_mock.call_count, 1)
            self.assertIn("已更新追加内容", lines[0][1])
        # 未变更的 p2 仍命中缓存
        cache.get(str(p2), ".md")
        self.assertGreaterEqual(cache.hits, 1)


class TestSchedule(unittest.TestCase):
    def test_parse_times(self) -> None:
        self.assertEqual(parse_times("19:00, 12:00,12:00"), ["12:00", "19:00"])
        self.assertEqual(parse_times(None), ["12:00", "19:00"])
        for bad in ("25:00", "12:99", "abc", " ", ""):
            with self.assertRaises(ValueError):
                parse_times(bad)

    def test_dry_run_install_commands(self) -> None:
        results = install_schedule(times="12:00,19:00", dry_run=True)
        self.assertEqual([r.task_name for r in results], ["WorkIndex-Incremental-1200", "WorkIndex-Incremental-1900"])
        self.assertTrue(all(r.status == "dry_run" and r.ok for r in results))
        cmd = results[0].command
        self.assertEqual(cmd[:3], ["schtasks.exe", "/Create", "/TN"])
        self.assertIn("/SC", cmd)
        self.assertEqual(cmd[cmd.index("/SC") + 1], "DAILY")
        self.assertEqual(cmd[cmd.index("/ST") + 1], "12:00")
        self.assertIn("/F", cmd)
        action = cmd[cmd.index("/TR") + 1]
        self.assertIn('wi.cmd" index', action)
        text = format_schedule_results("install", results)
        self.assertIn("预览（未执行）", text)

    def test_install_uninstall_status_with_fake_runner(self) -> None:
        calls: list[list[str]] = []

        def fake_runner(args, **kwargs):
            calls.append(list(args))
            return subprocess.CompletedProcess(args, 0, stdout=b"OK", stderr=b"")

        results = install_schedule(times="12:00", runner=fake_runner)
        self.assertEqual(results[0].status, "created")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:4], ["schtasks.exe", "/Create", "/TN", "WorkIndex-Incremental-1200"])

        # 卸载：第一个已存在、第二个查询不到
        calls.clear()

        def fake_runner_uninstall(args, **kwargs):
            calls.append(list(args))
            if "/Query" in args:
                rc = 0 if any("1200" in a for a in args) else 1
                return subprocess.CompletedProcess(args, rc, stdout=b"exists", stderr=b"")
            return subprocess.CompletedProcess(args, 0, stdout=b"deleted", stderr=b"")

        un = uninstall_schedule(times="12:00,19:00", runner=fake_runner_uninstall)
        self.assertEqual([r.status for r in un], ["deleted", "absent"])
        delete_calls = [c for c in calls if "/Delete" in c]
        self.assertEqual(len(delete_calls), 1)
        self.assertTrue(any("1200" in part for part in delete_calls[0]))

        # 状态
        calls.clear()

        def fake_runner_status(args, **kwargs):
            calls.append(list(args))
            rc = 0 if "/Query" in args and any("1200" in a for a in args) else 1
            return subprocess.CompletedProcess(args, rc, stdout=b"TaskName: X", stderr=b"not found")

        st = schedule_status(times="12:00,19:00", runner=fake_runner_status)
        self.assertEqual([r.status for r in st], ["registered", "missing"])

    def test_install_failure_raises_friendly_error(self) -> None:
        def failing_runner(args, **kwargs):
            return subprocess.CompletedProcess(args, 1, stdout=b"", stderr="拒绝访问".encode("gbk"))

        with self.assertRaises(OSError) as ctx:
            install_schedule(times="12:00", runner=failing_runner)
        self.assertIn("注册计划任务失败", str(ctx.exception))
        self.assertIn("拒绝访问", str(ctx.exception))

    def test_non_windows_requires_dry_run(self) -> None:
        with mock.patch("workindex.schedule.is_windows", return_value=False):
            with self.assertRaises(OSError):
                install_schedule(times="12:00")
            with self.assertRaises(OSError):
                uninstall_schedule(times="12:00")
            with self.assertRaises(OSError):
                schedule_status(times="12:00")
            # dry-run 不受平台限制
            res = install_schedule(times="12:00", dry_run=True)
            self.assertEqual(res[0].status, "dry_run")


class TestAsk(_TempWorkIndexBase):
    def setUp(self) -> None:
        super().setUp()
        self.cfg_dir = self.base / "cfg"
        self.cfg_dir.mkdir()
        (self.cfg_dir / "config.toml").write_text(
            render_config_toml(Config(root=str(self.root), mdviewer_path="")),
            encoding="utf-8",
        )
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "WORKINDEX_CONFIG_DIR": str(self.cfg_dir),
                "WORKINDEX_DATA_DIR": str(self.base / "data"),
                "NO_COLOR": "1",
            },
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.write(
            "Notes/a.md",
            "# 关账说明\n关账平台超时 排查记录\n修复步骤 重启服务\n",
        )
        self.write(
            "Notes/b.md",
            "# 复盘\n关账平台 超时 重试 排查 锁 竞争\n补充说明\n",
        )
        self.index()

    def test_extract_keywords(self) -> None:
        self.assertEqual(extract_keywords("关账平台超时怎么排查？"), ["关账平台超时", "排查"])
        self.assertEqual(extract_keywords("How does BuildQuery work?"), ["BuildQuery", "work"])
        self.assertEqual(extract_keywords("怎么 如何 的"), [])
        self.assertEqual(extract_keywords("锁"), ["锁"])

    def test_ask_and_mode_and_relax_to_or(self) -> None:
        # limit=1 时 AND 已满足，保持 and 模式
        and_resp = ask_index(
            self.cfg,
            "关账平台超时怎么排查",
            SearchFilters(limit=1),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertEqual(and_resp.mode, "and")
        self.assertEqual(and_resp.keywords, ["关账平台超时", "排查"])
        self.assertEqual([r.hit.path for r in and_resp.results], ["Notes/a.md"])
        self.assertGreaterEqual(and_resp.results[0].coverage, 0.99)

        # limit=2 时 AND 只有 1 条 -> 放宽为 OR 补足，b.md 也返回，且 a 覆盖率更高排前
        or_resp = ask_index(
            self.cfg,
            "关账平台超时怎么排查",
            SearchFilters(limit=2),
            db_path=self.db_path,
            last_path=self.last_path,
        )
        self.assertEqual(or_resp.mode, "or")
        self.assertEqual({r.hit.path for r in or_resp.results}, {"Notes/a.md", "Notes/b.md"})
        self.assertEqual(or_resp.results[0].hit.path, "Notes/a.md")
        self.assertGreater(or_resp.results[0].coverage, or_resp.results[1].coverage)
        self.assertEqual([r.rank for r in or_resp.results], [1, 2])

        # 保存 last.json 供 wi open 使用
        saved = json.loads(self.last_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["query"], "关账平台超时怎么排查")
        self.assertEqual(saved["results"][0]["path"], "Notes/a.md")

        text = format_ask_response(or_resp, use_color=False)
        self.assertIn("问题: 关账平台超时怎么排查", text)
        self.assertIn("模式: or", text)

    def test_ask_empty_question_raises(self) -> None:
        with self.assertRaises(ValueError):
            ask_index(
                self.cfg,
                "怎么 如何 的",
                db_path=self.db_path,
                last_path=self.last_path,
            )

    def test_ask_optional_plugin_expand_and_rerank(self) -> None:
        fake_plugin = types.SimpleNamespace(
            expand_query=lambda question, keywords: ["锁"],
            rerank=lambda question, candidates: [0.1 + 0.8 * i for i in range(len(candidates))],
        )
        with mock.patch.dict(sys.modules, {"workindex_semantic": fake_plugin}):
            resp = ask_index(
                self.cfg,
                "关账平台超时怎么排查",
                SearchFilters(limit=2),
                db_path=self.db_path,
                last_path=self.last_path,
            )
        self.assertTrue(resp.plugin_used)
        self.assertEqual(resp.mode, "plugin")
        self.assertTrue(resp.plugin_name == "workindex_semantic")
        self.assertIn("锁", resp.expanded_keywords)
        self.assertEqual(len(resp.results), 2)
        # 插件给出的分数后一项更大，b.md 被排到第一
        self.assertEqual(resp.results[0].hit.path, "Notes/b.md")

    def test_ask_plugin_failure_falls_back_with_warning(self) -> None:
        def bad_rerank(question, candidates):
            raise RuntimeError("plugin boom")

        fake_plugin = types.SimpleNamespace(
            expand_query=lambda question, keywords: ["锁"],
            rerank=bad_rerank,
        )
        with mock.patch.dict(sys.modules, {"workindex_semantic": fake_plugin}):
            resp = ask_index(
                self.cfg,
                "关账平台超时怎么排查",
                SearchFilters(limit=2),
                db_path=self.db_path,
                last_path=self.last_path,
            )
        self.assertFalse(resp.plugin_used)
        self.assertTrue(any("rerank 执行失败" in w for w in resp.warnings))
        self.assertEqual({r.hit.path for r in resp.results}, {"Notes/a.md", "Notes/b.md"})

    def test_ask_cli_json(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(
                ["ask", "关账平台超时怎么排查", "--limit", "2", "--json"]
            )
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["keywords"], ["关账平台超时", "排查"])
        self.assertIn(data["mode"], ("and", "or"))
        self.assertGreaterEqual(len(data["results"]), 1)
        self.assertIn("coverage", data["results"][0])
        self.assertIn("hit_lines", data["results"][0])


class TestScheduleCli(unittest.TestCase):
    def test_schedule_install_dry_run_json(self) -> None:
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc = cli_main(["schedule", "install", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(len(data), 2)
        self.assertTrue(all(item["status"] == "dry_run" for item in data))


if __name__ == "__main__":
    unittest.main()
