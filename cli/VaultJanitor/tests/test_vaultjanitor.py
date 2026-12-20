"""Vault Janitor 合成小库单元测试套件（全部写入均发生在临时目录）。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from vaultjanitor import safety as safety_module  # noqa: E402
from vaultjanitor.config import VaultConfig, load_config  # noqa: E402
from vaultjanitor.fix import build_fix_plan  # noqa: E402
from vaultjanitor.intake import run_intake  # noqa: E402
from vaultjanitor.mdparse import parse_note_entry  # noqa: E402
from vaultjanitor.report import render_html_report, write_reports  # noqa: E402
from vaultjanitor.safety import (  # noqa: E402
    SafetyError,
    apply_plan,
    ensure_rel_in_vault_writable,
    list_backups,
    restore_backup,
)
from vaultjanitor.scanner import scan_vault  # noqa: E402
from vaultjanitor.utils import sha256_file  # noqa: E402


def _write(path: Path, content: str | bytes, *, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding=encoding, newline="\n")
    return path


def _snapshot_tree(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(root)).replace("\\", "/")
            snap[rel] = sha256_file(p)
    return snap


class BaseSyntheticVaultTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="vj-test-")
        self.base = Path(self._tmp.name)
        self.vault = self.base / "TestVault"
        self.data_dir = self.base / "Data"
        self.vault.mkdir(parents=True)
        self.data_dir.mkdir(parents=True)
        self.cfg = VaultConfig(
            vault_path=self.vault,
            vault_name="TestVault",
            data_dir=self.data_dir,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()


class TestLinkResolutionAndParsing(BaseSyntheticVaultTest):
    def test_eight_plus_link_styles_and_code_ignoring(self) -> None:
        _write(self.vault / "_wiz/Target.md", "# Target\n\n## 章节一\n正文内容\n")
        _write(self.vault / "_wiz/dir/hello world.md", "带空格笔记\n")
        _write(self.vault / "_wiz/sub/doc.md", "子目录文档\n")
        _write(self.vault / "_wiz/dup/笔记 (2).md", "圆括号文件名\n")
        _write(self.vault / "_wiz/assets/pic.png", b"\x89PNG\r\n\x1a\n1234")
        _write(self.vault / "_wiz/dup1/same.md", "同名一\n")
        _write(self.vault / "_youdao/dup2/same.md", "同名二\n")
        _write(self.vault / "_wiz/other/rel.md", "相对目标\n")

        abs_in_vault = str((self.vault / "_wiz/Target.md").resolve()).replace("\\", "/")
        source_md = "\n".join(
            [
                "# 链接综合测试",
                "1. 短链接：[[Target]]",
                "2. 带别名：[[Target|目标别名]]",
                "3. 带锚点：[[Target#章节一]]",
                "4. 附件嵌入：![[pic.png]]",
                "5. URL 编码空格：[space](dir/hello%20world.md)",
                "6. 相对路径：[rel](../_wiz/other/rel.md)",
                "7. 反斜杠路径：[bs](sub\\doc.md)",
                "8. 库外路径：[ext](../../outside.md)",
                "9. 库内绝对路径：[abs](file:///" + abs_in_vault + ")",
                "10. 带圆括号文件名：[paren](dup/笔记 (2).md)",
                "11. 同名歧义：[[same]]",
                "12. 真正断链：[[NotExistNote]]",
                "13. 外部网址：[web](https://example.com/a#frag)",
                "13b. 空锚点：[top](#) 与伪协议 [js](javacript:;) 和 [wb](sinaweibo://cardlist)",
                "14. 引用式：[引用][r1]",
                "[r1]: Target.md",
                "15. 行内代码忽略：`[[FakeInline]]` 以及 `#FakeInlineTag`",
                "```markdown",
                "[[FakeFenceBacktick]]",
                "#FakeFenceTag",
                "```",
                "~~~text",
                "[[FakeFenceTilde]]",
                "~~~",
                "正文真实标签 #ValidTag 与 #fcp_pp",
            ]
        )
        _write(self.vault / "_wiz/index_test.md", source_md)

        data = scan_vault(self.cfg, include_context=True)
        ctx = data.context
        assert ctx is not None

        by_raw: dict[str, list] = {}
        for rl in ctx.resolved_links:
            if rl.source_path == "_wiz/index_test.md":
                by_raw.setdefault(rl.link.raw_target, []).append(rl)

        # 8+ 种写法逐条断言
        self.assertEqual(by_raw["Target"][0].status, "ok")
        self.assertEqual(by_raw["Target"][0].resolved_path, "_wiz/Target.md")

        self.assertEqual(by_raw["Target"][1].status, "ok")  # 别名
        self.assertEqual(by_raw["Target"][1].link.alias, "目标别名")

        self.assertEqual(by_raw["Target#章节一"][0].status, "ok")
        self.assertEqual(by_raw["Target#章节一"][0].link.anchor, "章节一")

        self.assertEqual(by_raw["pic.png"][0].status, "ok")
        self.assertEqual(by_raw["pic.png"][0].resolved_path, "_wiz/assets/pic.png")

        self.assertEqual(by_raw["dir/hello%20world.md"][0].status, "ok")
        self.assertEqual(by_raw["dir/hello%20world.md"][0].resolved_path, "_wiz/dir/hello world.md")

        self.assertEqual(by_raw["../_wiz/other/rel.md"][0].status, "ok")
        self.assertEqual(by_raw["sub\\doc.md"][0].status, "ok")
        self.assertEqual(by_raw["../../outside.md"][0].status, "outside_vault")
        self.assertEqual(by_raw["file:///" + abs_in_vault][0].status, "ok")
        self.assertEqual(by_raw["dup/笔记 (2).md"][0].status, "ok")
        self.assertEqual(by_raw["Target.md"][0].status, "ok")
        self.assertEqual(by_raw["Target.md"][0].link.kind, "md_ref")
        self.assertEqual(by_raw["https://example.com/a#frag"][0].status, "external")

        # 网页剪藏占位空锚点与拼错伪协议/App 协议不误报为断链
        self.assertEqual(by_raw["#"][0].status, "self_anchor")
        self.assertEqual(by_raw["javacript:;"][0].status, "external")
        self.assertEqual(by_raw["sinaweibo://cardlist"][0].status, "external")

        # 同名歧义只报 ambiguous 并列出候选
        self.assertEqual(by_raw["same"][0].status, "ambiguous")
        self.assertEqual(len(by_raw["same"][0].candidates), 2)

        # 断链准确识别
        self.assertEqual(by_raw["NotExistNote"][0].status, "broken")

        # 代码块与行内代码被忽略
        for fake in ("FakeInline", "FakeFenceBacktick", "FakeFenceTilde"):
            self.assertNotIn(fake, by_raw)

        # 正文行内标签忽略代码块与 URL 锚点
        pn = ctx.parsed_notes["_wiz/index_test.md"]
        tag_names = {t for t, _ in pn.inline_tags}
        self.assertIn("ValidTag", tag_names)
        self.assertIn("fcp_pp", tag_names)
        self.assertNotIn("FakeInlineTag", tag_names)
        self.assertNotIn("FakeFenceTag", tag_names)
        self.assertNotIn("frag", tag_names)

        # R-10 捕获 url_encoded、backslash、file_uri、outside_vault
        r10 = next(r for r in data.rules if r.rule_id == "R-10")
        issue_codes = set(r10.summary["by_issue"].keys())
        self.assertTrue({"url_encoded", "backslash", "file_uri", "outside_vault"}.issubset(issue_codes))


class TestExcludeAndHardBoundaries(BaseSyntheticVaultTest):
    def test_default_excludes_backup_and_obsidian(self) -> None:
        _write(self.vault / ".obsidian/workspace.json", "{}")
        _write(self.vault / ".obsidian/secret.md", "should never be scanned")
        _write(self.vault / "_backup/old_copy.md", "backup note")
        _write(self.vault / "_wiz/live.md", "live note")

        d1 = scan_vault(self.cfg)
        self.assertEqual(d1.stats["notes_count"], 1)

        cfg_inc = VaultConfig(
            vault_path=self.vault,
            vault_name="TestVault",
            data_dir=self.data_dir,
            exclude_dirs=[".obsidian", ".trash", ".git"],
        )
        d2 = scan_vault(cfg_inc)
        self.assertEqual(d2.stats["notes_count"], 2)  # 仍排除 .obsidian

        # CLI include_backup 开关验证
        cfg_flag = load_config(
            self.base / "nonexistent.toml",
            vault_path=self.vault,
            data_dir=self.data_dir,
            include_backup=True,
        )
        d3 = scan_vault(cfg_flag)
        self.assertEqual(d3.stats["notes_count"], 2)

    def test_write_hard_boundaries_reject_obsidian_and_escape(self) -> None:
        for bad in (
            ".obsidian/app.json",
            ".OBSIDIAN/sub/x.md",
            "../outside.md",
            "_wiz/../../outside.md",
            "",
        ):
            with self.assertRaises(SafetyError, msg=f"应拒绝越界/只读路径: {bad}"):
                ensure_rel_in_vault_writable(self.vault, bad)


class TestRulesAssetsMetadataAndReport(BaseSyntheticVaultTest):
    def test_html_refs_duplicates_cross_source_and_report_offline(self) -> None:
        # 附件：1 个被 html 引用、1 个完全孤儿且重复、1 个大文件（超过 1 MiB 阈值）
        _write(self.vault / "_wiz/clip/page.htm", '<html><body><img src="img/used.png"></body></html>')
        _write(self.vault / "_wiz/clip/img/used.png", b"IMGDATA-USED")
        dup_bytes = b"DUPLICATE-BINARY-CONTENT-123456"
        _write(self.vault / "_wiz/res/dup_a.bin", dup_bytes)
        _write(self.vault / "_youdao/res/dup_b.bin", dup_bytes)
        _write(self.vault / "_wiz/res/big_orphan.bin", b"BIG-ATTACHMENT-" * 80000)

        # 跨源相似标题与正文
        _write(
            self.vault / "_wiz/01/D365多语言翻译方案.md",
            "---\ntitle: D365多语言翻译方案\nsource: wiz\ntags: [D365, fcp_pp]\n---\n多语言主数据改造与导入翻译键映射方案说明。\n",
        )
        _write(
            self.vault / "_youdao/技术沉淀/D365 多语言翻译方案 (2).md",
            "---\ntitle: D365 多语言翻译方案 (2)\nsource: youdao\ntags: [d365, fcp-pp]\n---\n多语言主数据改造与导入翻译键映射方案详细记录。\n",
        )

        # 复杂嵌套 YAML 标待人工，简单 BOM + 重复键 + 字符串 tags + 非标准日期
        _write(
            self.vault / "_work/complex.md",
            "---\ntitle: 复杂\nmeta:\n  nested: true\n  author: wade\n---\n正文\n",
        )
        _write(
            self.vault / "_wiz/empty_tags_list.md",
            "---\ntitle: 合法空列表\ncreated: 2019-12-28T17:20:02+00:00\ntags:\n[]\n---\n正文内容\n",
        )
        _write(
            self.vault / "_work/simple_bad.md",
            b"\xef\xbb\xbf---\ntitle: A\ntitle: B\ncreated: 2026/1/5\ntags: alpha, beta\n---\nbody\n",
        )

        data = scan_vault(self.cfg)
        rules = {r.rule_id: r for r in data.rules}

        # R-03: used.png 被 HTML 引用，不计入孤儿
        self.assertEqual(rules["R-03"].summary["html_only_referenced_count"], 1)
        orphan_paths = {f.path for f in rules["R-03"].findings}
        self.assertNotIn("_wiz/clip/img/used.png", orphan_paths)
        self.assertIn("_wiz/res/dup_a.bin", orphan_paths)

        # R-05: 重复附件 + 跨源相似簇
        self.assertEqual(rules["R-05"].summary["duplicate_attachment_groups"], 1)
        self.assertGreaterEqual(rules["R-05"].summary["cross_source_similar_clusters"], 1)

        # R-07: 复杂 YAML manual=True；_wiz 的 "tags:\n[]" 不误判为 complex_yaml；BOM/duplicate_key/tags_as_string/date_format
        r07_codes = {(f.path, f.code): f.manual for f in rules["R-07"].findings}
        self.assertTrue(r07_codes[("_work/complex.md", "complex_yaml")])
        self.assertNotIn(("_wiz/empty_tags_list.md", "complex_yaml"), r07_codes)
        self.assertFalse(r07_codes[("_wiz/empty_tags_list.md", "date_format")])
        self.assertFalse(r07_codes[("_work/simple_bad.md", "bom")])
        self.assertFalse(r07_codes[("_work/simple_bad.md", "duplicate_key")])
        self.assertFalse(r07_codes[("_work/simple_bad.md", "tags_as_string")])
        self.assertFalse(r07_codes[("_work/simple_bad.md", "date_format")])

        # R-08: D365/d365 与 fcp_pp/fcp-pp 变体不一致
        self.assertGreaterEqual(rules["R-08"].summary["inconsistent_groups"], 2)

        # R-11: 大附件统计可用
        self.assertGreaterEqual(rules["R-11"].summary["reported"], 1)

        # 二次扫描命中缓存
        d_cached = scan_vault(self.cfg)
        self.assertEqual(d_cached.stats["note_cache_hits"], d_cached.stats["notes_count"])
        self.assertEqual(d_cached.stats["hash_candidates_cache_hits"], 2)
        self.assertEqual(d_cached.stats["hash_candidates_computed"], 0)

        # HTML 离线报告验证（零外链、含 obsidian://）
        rep_dir, html_path, json_path = write_reports(self.cfg, data)
        self.assertTrue(html_path.is_file())
        self.assertTrue(json_path.is_file())
        html = html_path.read_text(encoding="utf-8")
        self.assertIn("obsidian://open?vault=", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)
        self.assertTrue(rep_dir.is_dir())


class TestFixApplyRestoreSafety(BaseSyntheticVaultTest):
    def test_fix_readonly_apply_backup_quarantine_idempotency_and_restore(self) -> None:
        # F-04 对 "tags:\n[]" 合法空列表能正常规范化日期并保留 tags:\n[]
        _write(
            self.vault / "_wiz/wiz_tags_empty.md",
            "---\ntitle: wiz\ncreated: 2019-12-28T17:20:02+00:00\ntags:\n[]\n---\nbody\n",
        )
        # 准备空笔记、正文空笔记、仅标题残篇、链接写法问题、简单 frontmatter 问题、复杂 YAML
        _write(self.vault / "_wiz/empty0.md", "")
        _write(self.vault / "_wiz/empty_fm.md", "---\nsource: wiz\n---\n   \n")
        _write(self.vault / "_wiz/heading_only.md", "# 只有标题\n\n")
        _write(self.vault / "_wiz/dir/hello world.md", "目标笔记\n")
        _write(
            self.vault / "_wiz/links.md",
            "编码 [s](dir/hello%20world.md) 与反斜杠 [b](dir\\hello world.md)\n",
        )
        _write(
            self.vault / "_wiz/fm_fix.md",
            b"\xef\xbb\xbf---\ntitle: \ntitle: KeepNonEmpty\ncreated: 2026/03/04\ntags: alpha, beta\n---\nbody untouched\n",
        )
        _write(
            self.vault / "_wiz/fm_complex.md",
            "---\nmeta:\n  a: 1\n---\nkeep me\n",
        )

        before_snap = _snapshot_tree(self.vault)

        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)

        # fix 严格只读，库快照逐字节一致
        plan_path, plan = build_fix_plan(self.cfg, json_path)
        after_fix_snap = _snapshot_tree(self.vault)
        self.assertEqual(before_snap, after_fix_snap)
        self.assertGreaterEqual(plan["summary"]["quarantine_count"], 2)
        self.assertGreaterEqual(plan["summary"]["rewrite_count"], 2)

        # 确认残篇 heading_only 默认不在自动归档内，复杂 YAML 不在 rewrite 内
        planned_paths = {a["path"] for a in plan["actions"]}
        self.assertNotIn("_wiz/heading_only.md", planned_paths)
        self.assertNotIn("_wiz/fm_complex.md", planned_paths)

        # apply 执行
        res = apply_plan(self.cfg, plan_path)
        self.assertEqual(res["status"], "applied")
        self.assertTrue(Path(res["backup_zip"]).is_file())
        self.assertIsNotNone(res["quarantine_dir"])

        # F-01: 空笔记已离开原位置并进入隔离区，附 manifest.json
        self.assertFalse((self.vault / "_wiz/empty0.md").exists())
        self.assertFalse((self.vault / "_wiz/empty_fm.md").exists())
        q_dir = Path(res["quarantine_dir"])
        self.assertTrue((q_dir / "manifest.json").is_file())
        self.assertTrue((q_dir / "_wiz/empty0.md").is_file())
        self.assertTrue((q_dir / "_wiz/empty_fm.md").is_file())

        # F-02: 链接被修正（解码并加尖括号保合法性，反斜杠改正斜杠）
        fixed_links = (self.vault / "_wiz/links.md").read_text(encoding="utf-8")
        self.assertNotIn("%20", fixed_links)
        self.assertNotIn("\\", fixed_links)
        self.assertIn("<dir/hello world.md>", fixed_links)

        # F-04: BOM 剥离、重复键保留非空、tags 改列表、日期改 YYYY-MM-DD、正文未动
        fm_raw = (self.vault / "_wiz/fm_fix.md").read_bytes()
        self.assertFalse(fm_raw.startswith(b"\xef\xbb\xbf"))
        fm_text = fm_raw.decode("utf-8")
        self.assertIn("title: KeepNonEmpty", fm_text)
        self.assertEqual(fm_text.count("title:"), 1)
        self.assertIn("created: 2026-03-04", fm_text)
        self.assertIn("tags: [alpha, beta]", fm_text)
        self.assertIn("body untouched", fm_text)

        wiz_txt = (self.vault / "_wiz/wiz_tags_empty.md").read_text(encoding="utf-8")
        self.assertIn("created: 2019-12-28", wiz_txt)
        self.assertIn("tags:\n[]", wiz_txt)

        # backup.zip 内含 manifest.json 与全部受影响文件
        with zipfile.ZipFile(res["backup_zip"], "r") as zf:
            names = set(zf.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("files/_wiz/empty0.md", names)
            self.assertIn("files/_wiz/links.md", names)
            self.assertIn("files/_wiz/fm_fix.md", names)

        # 幂等：重复执行同一计划，全部跳过
        res2 = apply_plan(self.cfg, plan_path)
        self.assertEqual(res2["applied"], 0)
        self.assertEqual(res2["status"], "skipped_all")

        # backups 列表可见
        bks = list_backups(self.cfg)
        self.assertEqual(len(bks), 1)

        # restore 逐字节回滚校验
        rb = restore_backup(self.cfg, res["backup_id"])
        self.assertEqual(rb["status"], "restored")
        restored_snap = _snapshot_tree(self.vault)
        self.assertEqual(before_snap, restored_snap)

    def test_changed_file_skipped_and_restore_conflict_guard(self) -> None:
        _write(self.vault / "_wiz/a.md", b"\xef\xbb\xbf---\ntags: x, y\n---\nhello\n")
        _write(self.vault / "_wiz/b.md", b"\xef\xbb\xbf---\ntags: m, n\n---\nworld\n")
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])

        # 生成计划后手工修改 a.md
        _write(self.vault / "_wiz/a.md", b"\xef\xbb\xbf---\ntags: x, y\n---\nUSER EDITED\n")

        res = apply_plan(self.cfg, plan_path)
        self.assertEqual(res["applied"], 1)  # 仅处理了 b.md
        self.assertEqual(len(res["skipped"]), 1)
        self.assertEqual(res["skipped"][0]["path"], "_wiz/a.md")
        self.assertIn("USER EDITED", (self.vault / "_wiz/a.md").read_text(encoding="utf-8-sig"))

        # apply 后手工再改 b.md，restore 应默认拒绝覆盖
        _write(self.vault / "_wiz/b.md", "MANUAL CHANGE AFTER APPLY\n")
        with self.assertRaises(SafetyError):
            restore_backup(self.cfg, res["backup_id"])

        # 显式 force 才覆盖恢复
        rb = restore_backup(self.cfg, res["backup_id"], force=True)
        self.assertEqual(rb["restored_count"], 1)
        self.assertTrue((self.vault / "_wiz/b.md").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_threshold_protection_for_moves(self) -> None:
        self.cfg.max_move_files = 2
        for i in range(3):
            _write(self.vault / f"_wiz/empty_{i}.md", "")
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-01"])

        with self.assertRaises(SafetyError):
            apply_plan(self.cfg, plan_path)

        res = apply_plan(self.cfg, plan_path, confirm_moves=True)
        self.assertEqual(res["applied"], 3)

    def test_f03_unique_and_f05_explicit_aliases(self) -> None:
        self.cfg.tag_aliases = {"fcp_pp": "fcp-pp", "D365": "d365"}
        _write(self.vault / "_work/deep/UniqueTarget.md", "唯一目标\n")
        _write(self.vault / "_wiz/src.md", "断链：[go](missing/UniqueTarget.md)\n标签：#fcp_pp 和 `#fcp_pp`\n")
        _write(self.vault / "_wiz/fm_tag.md", "---\ntags: [D365, fcp_pp]\n---\n正文\n")

        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, plan = build_fix_plan(self.cfg, json_path, actions=["F-03", "F-05"])
        self.assertGreaterEqual(plan["summary"]["total_actions"], 3)

        apply_plan(self.cfg, plan_path)
        src_txt = (self.vault / "_wiz/src.md").read_text(encoding="utf-8")
        self.assertIn("../_work/deep/UniqueTarget.md", src_txt)
        self.assertIn("#fcp-pp", src_txt)
        self.assertIn("`#fcp_pp`", src_txt)  # 行内代码未被误改
        fm_txt = (self.vault / "_wiz/fm_tag.md").read_text(encoding="utf-8")
        self.assertIn("tags: [d365, fcp-pp]", fm_txt)


class TestCrashRecoveryAndRollbackGuards(BaseSyntheticVaultTest):
    def _make_bom_notes(self, names: list[str]) -> None:
        for n in names:
            _write(self.vault / f"_wiz/{n}", b"\xef\xbb\xbf---\ntags: x, y\n---\nhello\n")

    def test_rollback_revokes_idempotency_and_allows_reapply(self) -> None:
        self._make_bom_notes(["bom_a.md", "bom_b.md"])
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])

        files = [self.vault / "_wiz/bom_a.md", self.vault / "_wiz/bom_b.md"]
        original = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}
        real_write = safety_module.atomic_write_bytes
        calls = {"n": 0}

        def flaky_write(target, payload):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("injected write failure")
            return real_write(target, payload)

        with mock.patch.object(safety_module, "atomic_write_bytes", side_effect=flaky_write):
            with self.assertRaises(SafetyError):
                apply_plan(self.cfg, plan_path)

        # 已改文件回退为原始字节与原 mtime，未改文件保持原样
        for p in files:
            raw, mtime_ns = original[p.name]
            self.assertEqual(p.read_bytes(), raw)
            self.assertEqual(p.stat().st_mtime_ns, mtime_ns)

        # 幂等记录已撤销：同一计划再次 apply 应真正修复全部文件，而非“全部跳过”
        res = apply_plan(self.cfg, plan_path)
        self.assertEqual(res["applied"], 2)
        self.assertEqual(res["skipped"], [])
        for p in files:
            self.assertFalse(p.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_rollback_cleans_quarantine_manifest_and_restores_note(self) -> None:
        _write(self.vault / "_wiz/empty_q.md", "")
        _write(self.vault / "_wiz/fm_b.md", b"\xef\xbb\xbf---\ntags: x, y\n---\nbody\n")
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-01", "F-04"])

        # 调整动作顺序：先隔离（F-01）再改写（F-04），以覆盖“已隔离后失败”的回退路径
        plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
        plan_data["actions"].sort(key=lambda a: 0 if a.get("op") == "quarantine" else 1)
        plan_path.write_text(json.dumps(plan_data, ensure_ascii=False, indent=2), encoding="utf-8")

        real_write = safety_module.atomic_write_bytes

        def fail_on_fm(target, payload):
            if str(target).replace("\\", "/").endswith("fm_b.md"):
                raise OSError("injected failure on rewrite")
            return real_write(target, payload)

        with mock.patch.object(safety_module, "atomic_write_bytes", side_effect=fail_on_fm):
            with self.assertRaises(SafetyError):
                apply_plan(self.cfg, plan_path)

        # 隔离的笔记已回退原位，隔离副本与隔离 manifest 条目均被清理
        self.assertEqual((self.vault / "_wiz/empty_q.md").read_bytes(), b"")
        q_root = Path(self.cfg.quarantine_dir)
        self.assertEqual([p for p in q_root.rglob("manifest.json")], [])
        self.assertEqual([p for p in q_root.rglob("*.md")], [])

        # 幂等记录撤销后，再次 apply 应同时完成隔离与改写
        res = apply_plan(self.cfg, plan_path)
        self.assertEqual(res["applied"], 2)
        self.assertFalse((self.vault / "_wiz/empty_q.md").exists())
        self.assertFalse((self.vault / "_wiz/fm_b.md").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_manifest_written_before_vault_mutation(self) -> None:
        self._make_bom_notes(["wa_a.md"])
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])

        observed: list[tuple[int, str | None]] = []
        real_write = safety_module.atomic_write_bytes

        def spy_write(target, payload):
            manifests = list(Path(self.cfg.backups_dir).rglob("manifest.json"))
            status = None
            if manifests:
                status = json.loads(manifests[0].read_text(encoding="utf-8")).get("status")
            observed.append((len(manifests), status))
            return real_write(target, payload)

        with mock.patch.object(safety_module, "atomic_write_bytes", side_effect=spy_write):
            res = apply_plan(self.cfg, plan_path)

        self.assertEqual(res["status"], "applied")
        # 第一次改库写入前，备份 manifest 已落盘且状态为 applying（write-ahead）
        self.assertEqual(observed[0], (1, "applying"))
        final = json.loads((Path(res["backup_dir"]) / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(final["status"], "applied")
        self.assertEqual(final["item_count"], 1)
        self.assertIsNotNone(final["items"][0]["after_sha256"])

    def test_file_modified_after_backup_is_skipped_not_overwritten(self) -> None:
        self._make_bom_notes(["race_a.md", "race_b.md"])
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])

        target = self.vault / "_wiz/race_a.md"
        real_json = safety_module.atomic_write_json
        tampered = {"done": False}

        def tamper_after_manifest(path, payload):
            result = real_json(path, payload)
            if (
                isinstance(payload, dict)
                and payload.get("status") == "applying"
                and not tampered["done"]
            ):
                tampered["done"] = True
                target.write_bytes(target.read_bytes() + b"\nEXTERNAL EDIT\n")
            return result

        with mock.patch.object(safety_module, "atomic_write_json", side_effect=tamper_after_manifest):
            res = apply_plan(self.cfg, plan_path)

        self.assertEqual(res["applied"], 1)
        self.assertEqual(len(res["skipped"]), 1)
        self.assertEqual(res["skipped"][0]["path"], "_wiz/race_a.md")
        self.assertIn("外部修改", res["skipped"][0]["reason"])
        self.assertIn(b"EXTERNAL EDIT", target.read_bytes())
        self.assertFalse((self.vault / "_wiz/race_b.md").read_bytes().startswith(b"\xef\xbb\xbf"))
        final = json.loads((Path(res["backup_dir"]) / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([it["path"] for it in final["items"]], ["_wiz/race_b.md"])


class TestIntakeEngine(BaseSyntheticVaultTest):
    def test_same_dest_name_in_one_batch_keeps_assets_and_links_aligned(self) -> None:
        inbox = self.base / "Inbox2"
        inbox.mkdir()
        _write(inbox / "sub1/pic.png", b"PIC-FROM-FIRST")
        _write(inbox / "sub2/pic.png", b"PIC-FROM-SECOND")
        _write(inbox / "a.markdown", "# 第一份\n\n![](sub1/pic.png)\n")
        _write(inbox / "a.md", "# 第二份\n\n![](sub2/pic.png)\n")

        res = run_intake(self.cfg, inbox, project="fcp-pp", apply_changes=True)
        self.assertEqual(res["status"], "imported")
        imported = [it for it in res["items"] if it.get("status") == "imported"]
        self.assertEqual(len(imported), 2)
        dest_rels = {it["dest_rel"].lower() for it in imported}
        self.assertEqual(len(dest_rels), 2)

        for it in imported:
            note_path = Path(it["dest_abs"])
            self.assertTrue(note_path.is_file())
            asset = it["assets"][0]
            asset_path = Path(asset["dest_abs"])
            self.assertTrue(asset_path.is_file())
            asset_parts = asset["dest_rel"].split("/")
            expected_ref = f"./{asset_parts[-2]}/{asset_parts[-1]}"
            text = note_path.read_text(encoding="utf-8")
            self.assertIn(expected_ref, text)
            payload = asset_path.read_bytes()
            if "第一份" in text:
                self.assertEqual(payload, b"PIC-FROM-FIRST")
            else:
                self.assertEqual(payload, b"PIC-FROM-SECOND")

    def test_preview_and_apply_copy_with_assets(self) -> None:
        inbox = self.base / "Inbox"
        inbox.mkdir()
        img = _write(inbox / "shot.png", b"FAKE-PNG-BYTES")
        note = _write(
            inbox / "FCP-PP 排查记录.md",
            "# FCP-PP 排查\n\n截图：![错误截图](shot.png)\n",
        )

        # 默认仅预览，不写库
        prev = run_intake(self.cfg, inbox)
        self.assertEqual(prev["status"], "preview")
        self.assertFalse(prev["applied"])
        self.assertEqual(_snapshot_tree(self.vault), {})

        # 执行复制入库（不删原件）
        imp = run_intake(self.cfg, inbox, apply_changes=True)
        self.assertEqual(imp["status"], "imported")
        self.assertTrue(note.is_file())
        self.assertTrue(img.is_file())
        dest_note = self.vault / "_work/02-FCP-PP/FCP-PP 排查记录.md"
        self.assertTrue(dest_note.is_file())
        content = dest_note.read_text(encoding="utf-8")
        self.assertIn("source: desktop", content)
        self.assertIn("project: fcp-pp", content)
        self.assertIn("archived: ", content)
        self.assertIn("./FCP-PP 排查记录_assets/shot.png", content)
        dest_img = self.vault / "_work/02-FCP-PP/FCP-PP 排查记录_assets/shot.png"
        self.assertTrue(dest_img.is_file())
        self.assertEqual(sha256_file(dest_img), sha256_file(img))
        self.assertTrue(Path(imp["manifest_path"]).is_file())

        # 拒绝将 intake 目标指向 .obsidian
        with self.assertRaises(SafetyError):
            run_intake(self.cfg, inbox, target_dir_rel=".obsidian", apply_changes=True)


class TestP2FixesAndBoundaries(BaseSyntheticVaultTest):
    def test_report_safe_json_escapes_comment_open_and_render_handles_missing_fields(self) -> None:
        from vaultjanitor.report import _safe_json_for_script

        blob = _safe_json_for_script({"a": "<!-- <script> </script>\u2028"})
        self.assertNotIn("<!--", blob)
        self.assertNotIn("</", blob)
        html = render_html_report({"meta": {}, "rules": [], "stats": {}})
        self.assertIn("Object.assign", html)
        self.assertIn("REPORT.rules || []", html)

    def test_scan_counts_skipped_symlinks(self) -> None:
        _write(self.vault / "_wiz/real.md", "# Real\n")
        link = self.vault / "_wiz/linked.md"
        try:
            os.symlink(self.vault / "_wiz/real.md", link)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境无创建符号链接权限")
        d = scan_vault(self.cfg)
        self.assertEqual(d.stats["symlinks_skipped_count"], 1)
        self.assertIn("_wiz/linked.md", d.stats["symlinks_skipped"])
        self.assertEqual(d.stats["notes_count"], 1)

    def test_multi_segment_exclude_matches_nested_relative_path(self) -> None:
        _write(self.vault / "x/a/b/note1.md", "# n1\n")
        _write(self.vault / "a/b/note2.md", "# n2\n")
        _write(self.vault / "a/b2/keep.md", "# keep\n")
        cfg = VaultConfig(
            vault_path=self.vault,
            vault_name="TestVault",
            data_dir=self.data_dir,
            exclude_dirs=[".obsidian", "a/b"],
        )
        d = scan_vault(cfg)
        self.assertEqual(d.stats["notes_count"], 1)
        self.assertEqual(d.stats["skipped_dirs_count"], 2)

    def test_cache_snapshot_upserts_and_removes_stale_keys(self) -> None:
        from vaultjanitor.cache import VaultCache

        with VaultCache(self.data_dir / "cache.db") as cache:
            cache.save_files_snapshot(
                [
                    ("a.md", "_wiz/a.md", 10, 1, "note", "_wiz", "h1"),
                    ("b.md", "_wiz/b.md", 20, 1, "note", "_wiz", "h2"),
                ]
            )
            cache.save_files_snapshot(
                [
                    ("b.md", "_wiz/b.md", 21, 2, "note", "_wiz", "h3"),
                    ("c.md", "_wiz/c.md", 30, 1, "note", "_wiz", "h4"),
                ]
            )
            rows = cache.conn.execute("SELECT rel_key, size, sha256 FROM files ORDER BY rel_key").fetchall()
            self.assertEqual([(r["rel_key"], r["size"], r["sha256"]) for r in rows], [("b.md", 21, "h3"), ("c.md", 30, "h4")])
            self.assertFalse(hasattr(cache, "update_hashes"))

    def test_preview_skips_source_hash_and_apply_fills_it(self) -> None:
        inbox = self.base / "InboxP"
        inbox.mkdir()
        note = _write(inbox / "note.md", "# title\n\ncontent\n")
        prev = run_intake(self.cfg, inbox)
        self.assertIsNone(prev["items"][0]["src_sha256"])
        imp = run_intake(self.cfg, inbox, apply_changes=True)
        self.assertEqual(imp["items"][0]["src_sha256"], sha256_file(note))

    def test_move_to_trash_uses_single_process_for_whole_batch(self) -> None:
        from vaultjanitor import intake as intake_module

        inbox = self.base / "InboxT"
        inbox.mkdir()
        _write(inbox / "pic.png", b"IMG")
        _write(inbox / "note.md", "# t\n\n![](pic.png)\n")
        fake_proc = type("P", (), {"returncode": 0, "stderr": ""})()
        with mock.patch.object(intake_module.subprocess, "run", return_value=fake_proc) as run_mock:
            res = run_intake(self.cfg, inbox, apply_changes=True, move_to_trash=True)
        self.assertEqual(run_mock.call_count, 1)
        self.assertEqual(len(res["trashed_files"]), 2)
        self.assertTrue(Path(res["trashed_files"][0]).is_file())  # 仅 mock，未真的删除

    def test_unix_absolute_path_prefixes_and_cli_error_boundaries(self) -> None:
        from vaultjanitor.cli import main
        from vaultjanitor.resolver import is_absolute_local_path

        for p in ("/Volumes/x/a.md", "/data/x.png", "~/notes/a.md", "file:///tmp/a.md", "C:////x////a.md"):
            self.assertTrue(is_absolute_local_path(p), p)
        for p in ("/folder/note", "sub/note.md", "https://example.com/a"):
            self.assertFalse(is_absolute_local_path(p), p)

        findings = self.base / "findings.json"
        findings.write_text('{"findings": []}', encoding="utf-8")
        rc = main([
            "fix", "--config", str(self.base / "none.toml"),
            "--vault", str(self.vault), "--data-dir", str(self.data_dir),
            "--findings", str(findings), "--actions", "FOO",
        ])
        self.assertEqual(rc, 2)

        bad_plan = self.base / "bad-plan.json"
        bad_plan.write_text("{not valid json", encoding="utf-8")
        rc2 = main([
            "apply", "--config", str(self.base / "none.toml"),
            "--vault", str(self.vault), "--data-dir", str(self.data_dir),
            str(bad_plan),
        ])
        self.assertEqual(rc2, 2)

        cfg_path = self.base / "cfg" / "config.toml"
        rc3 = main(["init-config", "--config", str(cfg_path), "--vault", str(self.vault), "--json"])
        self.assertEqual(rc3, 0)
        self.assertTrue(cfg_path.is_file())

        bad_zip_plan = self.base / "plan2.json"
        bad_zip_plan.write_text(json.dumps({
            "plan_id": "p", "backup_dir": str(self.data_dir / "b"), "actions": [],
        }), encoding="utf-8")
        rc4 = main([
            "apply", "--config", str(self.base / "none.toml"),
            "--vault", str(self.vault), "--data-dir", str(self.data_dir),
            str(bad_zip_plan),
        ])
        self.assertEqual(rc4, 2)


class TestIntakeExtensionsAndF06(BaseSyntheticVaultTest):
    def test_intake_recursive_and_include_images(self) -> None:
        inbox = self.base / "InboxExt"
        inbox.mkdir()
        _write(inbox / "root.md", "# 根笔记\n\n![已引用图](root_img.png)\n")
        _write(inbox / "root_img.png", b"ROOT-IMG")
        _write(inbox / "deep" / "nested.md", "# 子目录笔记\n\n正文\n")
        _write(inbox / "deep" / "more" / "loose.png", b"LOOSE-IMG")
        _write(inbox / ".hidden" / "secret.md", "不应被扫描\n")

        # 默认仅顶层且不含图片
        flat = run_intake(self.cfg, inbox)
        self.assertEqual([Path(it["src_abs"]).name for it in flat["items"]], ["root.md"])

        # 递归 + 包含未被引用图片：根图片已被 root.md 引用，不再单独生成图片笔记
        full = run_intake(self.cfg, inbox, project="fcp-pp", apply_changes=True,
                          recursive=True, include_images=True)
        self.assertEqual(full["status"], "imported")
        imported = [it for it in full["items"] if it.get("status") == "imported"]
        src_names = sorted(Path(it["src_abs"]).name for it in imported)
        self.assertEqual(src_names, ["loose.png", "nested.md", "root.md"])
        dest_names = sorted(Path(it["dest_abs"]).name for it in imported)
        self.assertEqual(dest_names, ["loose.md", "nested.md", "root.md"])

        loose_item = next(it for it in imported if Path(it["src_abs"]).name == "loose.png")
        loose_note = Path(loose_item["dest_abs"])
        loose_text = loose_note.read_text(encoding="utf-8")
        self.assertIn("source: desktop", loose_text)
        self.assertIn("project: fcp-pp", loose_text)
        self.assertIn("loose_assets/loose.png", loose_text)
        self.assertEqual((self.vault / loose_item["assets"][0]["dest_rel"]).read_bytes(), b"LOOSE-IMG")
        self.assertFalse((self.vault / "_work/02-FCP-PP/root_img.md").exists())

    def test_intake_utf16_source_is_decoded_and_written_as_utf8(self) -> None:
        inbox = self.base / "InboxUtf16"
        inbox.mkdir()
        src = inbox / "Note.utf16.txt"
        src.write_bytes("排查记录：中文 GBK 与 UTF-16 都要能读\n".encode("utf-16"))
        res = run_intake(self.cfg, inbox, project="d365", apply_changes=True)
        self.assertEqual(res["status"], "imported")
        dest = Path(res["items"][0]["dest_abs"])
        raw = dest.read_bytes()
        self.assertTrue(raw.startswith("---".encode("utf-8")))
        text = raw.decode("utf-8")
        self.assertIn("排查记录：中文 GBK 与 UTF-16 都要能读", text)
        self.assertIn("project: d365", text)

    def test_f06_duplicate_attachment_requires_keep_then_quarantines_and_rewrites_refs(self) -> None:
        _write(self.vault / "img" / "a.png", b"SAME-IMAGE-BYTES")
        _write(self.vault / "img" / "b.png", b"SAME-IMAGE-BYTES")
        _write(self.vault / "Main.md", "# 主笔记\n\n![[b.png]]\n\n![](img/b.png)\n")

        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)

        # 未指定保留项：只输出影响范围（manual_skipped），不产生任何动作
        plan_path, plan = build_fix_plan(self.cfg, json_path, actions=["F-06"])
        self.assertEqual(plan["summary"]["total_actions"], 0)
        self.assertGreaterEqual(plan["summary"]["manual_skipped_count"], 1)
        self.assertTrue(any("保留哪一份" in m["reason"] for m in plan["manual_skipped"]))

        # 指定保留 img/a.png：隔离 img/b.png 并把正文引用改到保留项
        plan_path, plan = build_fix_plan(
            self.cfg, json_path, actions=["F-06"], keep_duplicate_attachments=["img/a.png"]
        )
        ops = sorted(a["op"] for a in plan["actions"])
        self.assertEqual(ops, ["quarantine", "rewrite_file"])
        res = apply_plan(self.cfg, plan_path)
        self.assertGreaterEqual(res["applied"], 2)
        self.assertTrue((self.vault / "img" / "a.png").is_file())
        self.assertFalse((self.vault / "img" / "b.png").exists())
        main_text = (self.vault / "Main.md").read_text(encoding="utf-8")
        self.assertIn("![[img/a.png]]", main_text)
        self.assertIn("![](img/a.png)", main_text)
        self.assertNotIn("img/b.png", main_text)

    def test_f06_keep_path_outside_vault_or_multiple_keeps_is_manual(self) -> None:
        _write(self.vault / "img" / "a.png", b"SAME")
        _write(self.vault / "img" / "b.png", b"SAME")
        _write(self.vault / "Main.md", "![](img/a.png) ![](img/b.png)\n")
        data = scan_vault(self.cfg)
        _, _, json_path = write_reports(self.cfg, data)
        _, plan = build_fix_plan(
            self.cfg, json_path, actions=["F-06"],
            keep_duplicate_attachments=["img/a.png", "img/b.png"],
        )
        self.assertEqual(plan["summary"]["quarantine_count"], 0)
        self.assertTrue(any("多个保留项" in m["reason"] for m in plan["manual_skipped"]))


if __name__ == "__main__":
    unittest.main()
