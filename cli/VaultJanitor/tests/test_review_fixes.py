"""针对代码审查发现问题的回归测试（全部写入均发生在临时目录）。"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vaultjanitor.config import VaultConfig
from vaultjanitor.fix import build_fix_plan
from vaultjanitor.intake import run_intake
from vaultjanitor.mdparse import _extract_markdown_links, _extract_wiki_links, _build_line_starts, mask_code_regions
from vaultjanitor.report import render_html_report
from vaultjanitor.rules.links import check_r01_broken_links
from vaultjanitor.safety import SafetyError, apply_plan, restore_backup
from vaultjanitor.scanner import scan_vault
from vaultjanitor.utils import sha256_file


def _write(path: Path, content: str | bytes, *, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding=encoding, newline="\n")
    return path


class ReviewFixBase(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmp = tempfile.TemporaryDirectory(prefix="vj-review-")
        self.base = Path(self._tmp.name)
        self.vault = self.base / "TestVault"
        self.data_dir = self.base / "Data"
        self.vault.mkdir(parents=True)
        self.data_dir.mkdir(parents=True)
        self.cfg = VaultConfig(vault_path=self.vault, vault_name="TestVault", data_dir=self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _scan_report(self, cfg: VaultConfig | None = None, **plan_kwargs):
        from vaultjanitor.report import write_reports

        cfg = cfg or self.cfg
        data = scan_vault(cfg)
        _, _, json_path = write_reports(cfg, data)
        return data, json_path, build_fix_plan(cfg, json_path, **plan_kwargs)


class TestIntakeGuards(ReviewFixBase):
    def test_rejects_source_inside_vault(self) -> None:
        _write(self.vault / "_wiz/inside.md", "库内笔记")
        with self.assertRaises(SafetyError):
            run_intake(self.cfg, self.vault / "_wiz")

    def test_outside_asset_is_not_migrated_or_trashed(self) -> None:
        inbox = self.base / "Inbox"
        inbox.mkdir()
        outside = _write(self.base / "outside.png", b"OUTSIDE-PNG")
        _write(inbox / "note.md", "约 [外部图](../outside.png)\n")
        res = run_intake(self.cfg, inbox, project="fcp-pp", apply_changes=True, move_to_trash=True)
        self.assertEqual(res["status"], "imported")
        item = res["items"][0]
        self.assertEqual(item["assets"], [])
        self.assertTrue(outside.is_file(), "收件箱外文件不得被移入回收站")
        self.assertTrue(any("收件箱之外" in w for w in item["warnings"]))

    def test_single_binary_source_rejected(self) -> None:
        doc = _write(self.base / "doc.docx", b"PK\x03\x04not-text\x00\x01")
        with self.assertRaises(SafetyError):
            run_intake(self.cfg, doc, apply_changes=True)
        self.assertTrue(doc.is_file())

    def test_wiki_embed_rewrite_has_no_dot_slash(self) -> None:
        inbox = self.base / "Inbox2"
        inbox.mkdir()
        _write(inbox / "pic.png", b"PNGDATA")
        _write(inbox / "note.md", "嵌入 ![[pic.png]] 结束\n")
        res = run_intake(self.cfg, inbox, project="fcp-pp", apply_changes=True)
        note = Path(res["items"][0]["dest_abs"]).read_text(encoding="utf-8")
        self.assertNotIn("![[./", note)
        self.assertIn("![[_work/02-FCP-PP/", note)
        self.assertIn("pic.png]]", note)

    def test_ref_style_image_migrated(self) -> None:
        inbox = self.base / "Inbox3"
        inbox.mkdir()
        _write(inbox / "pic.png", b"PNGDATA")
        _write(inbox / "note.md", "正文 ![图][img]\n\n[img]: pic.png\n")
        res = run_intake(self.cfg, inbox, project="fcp-pp", apply_changes=True)
        item = res["items"][0]
        self.assertEqual(len(item["assets"]), 1)
        note = Path(item["dest_abs"]).read_text(encoding="utf-8")
        self.assertIn("assets/pic.png", note)

    def test_source_tag_injection_is_quoted(self) -> None:
        inbox = self.base / "Inbox4"
        inbox.mkdir()
        _write(inbox / "note.md", "正文\n")
        res = run_intake(
            self.cfg, inbox, project="fcp-pp", source_tag="desk\nevil: 1", apply_changes=True
        )
        text = Path(res["items"][0]["dest_abs"]).read_text(encoding="utf-8")
        self.assertIn('source: "desk\\nevil: 1"', text)


class TestParserAndRules(ReviewFixBase):
    def test_wiki_table_escaped_alias(self) -> None:
        _write(self.vault / "Note.md", "目标笔记\n")
        _write(self.vault / "src.md", "| 表格 | [[Note\\|别名]] |\n")
        data = scan_vault(self.cfg)
        r01 = next(r for r in data.rules if r.rule_id == "R-01")
        broken = [f for f in r01.findings if f.code == "missing_link"]
        self.assertEqual(broken, [])

    def test_nested_image_in_link_label(self) -> None:
        _write(self.vault / "img/pic.png", b"PNG")
        _write(self.vault / "src.md", "[![alt](img/pic.png)](Note.md)\n")
        _write(self.vault / "Note.md", "目标\n")
        data = scan_vault(self.cfg)
        r03 = next(r for r in data.rules if r.rule_id == "R-03")
        orphans = {f.path for f in r03.findings}
        self.assertNotIn("img/pic.png", orphans)

    def test_utf16_bom_not_flagged_as_utf8_bom(self) -> None:
        _write(self.vault / "utf16.md", "正文内容\n".encode("utf-16"))
        data = scan_vault(self.cfg)
        r07 = next(r for r in data.rules if r.rule_id == "R-07")
        self.assertFalse(any(f.code == "bom" and f.path == "utf16.md" for f in r07.findings))

    def test_invalid_calendar_date_not_normalized(self) -> None:
        from vaultjanitor.mdparse import _check_date_value

        self.assertIsNone(_check_date_value("created", "2026-02-31"))

    def test_wiki_embed_broken_marked_manual(self) -> None:
        _write(self.vault / "src.md", "![[missing.png]]\n")
        data = scan_vault(self.cfg)
        r01 = next(r for r in data.rules if r.rule_id == "R-01")
        embed = [f for f in r01.findings if f.code == "missing_embed"]
        self.assertEqual(len(embed), 1)
        self.assertTrue(embed[0].manual)


class TestFixGuards(ReviewFixBase):
    def test_f01_rechecks_content_still_empty(self) -> None:
        _write(self.vault / "_wiz/empty.md", "")
        _write(self.vault / "_wiz/other.md", "正常内容")
        data = scan_vault(self.cfg)
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, data)
        # 扫描后、生成计划前用户写入重要内容
        _write(self.vault / "_wiz/empty.md", "NEW IMPORTANT CONTENT")
        _, plan = build_fix_plan(self.cfg, json_path, actions=["F-01"])
        self.assertEqual(plan["summary"]["quarantine_count"], 0)
        self.assertTrue(any("内容在扫描后已变化" in m["reason"] for m in plan["manual_skipped"]))

    def test_f02_does_not_break_literal_percent_filename(self) -> None:
        from vaultjanitor.report import write_reports

        # 文件名本身含 %20（非 URL 编码空格）
        _write(self.vault / "_wiz/lit%20name.md", "目标\n")
        _write(self.vault / "_wiz/src.md", "[go](lit%20name.md)\n")
        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        data = scan_vault(self.cfg)
        r10 = next(r for r in data.rules if r.rule_id == "R-10")
        if not r10.findings:
            self.skipTest("该写法未被 R-10 标记，无需修复")
        _, plan = build_fix_plan(self.cfg, json_path, actions=["F-02"])
        # 任何自动动作都必须保留可解析目标
        for act in plan["actions"]:
            new_text = act["edits"][0]["new_text"]
            self.assertIn("lit%20name.md", new_text)

    def test_f04_and_f05_overlap_resolved(self) -> None:
        from vaultjanitor.report import write_reports

        self.cfg.tag_aliases = {"fcp_pp": "fcp-pp"}
        _write(
            self.vault / "_wiz/both.md",
            "---\ntitle: A\ntitle: B\ntags: fcp_pp, other\n---\n正文 #fcp_pp\n",
        )
        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, plan = build_fix_plan(self.cfg, json_path, actions=["F-04", "F-05"])
        res = apply_plan(self.cfg, plan_path)
        self.assertEqual(res["status"], "applied")
        text = (self.vault / "_wiz/both.md").read_text(encoding="utf-8")
        self.assertIn("tags: [fcp-pp, other]", text)
        self.assertIn("#fcp-pp", text)
        self.assertEqual(text.count("title:"), 1)

    def test_f05_case_insensitive_tag_key_and_inline(self) -> None:
        self.cfg.tag_aliases = {"fcp_pp": "fcp-pp"}
        _write(self.vault / "_wiz/tag.md", "---\nTags: FCP_PP, keep\n---\n正文 #FCP_PP\n")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-05"])
        apply_plan(self.cfg, plan_path)
        text = (self.vault / "_wiz/tag.md").read_text(encoding="utf-8")
        self.assertIn("Tags: fcp-pp, keep", text)
        self.assertIn("#fcp-pp", text)

    def test_f02_wiki_absolute_uses_vault_relative(self) -> None:
        _write(self.vault / "_work/target.md", "目标\n")
        abs_path = (self.vault / "_work/target.md").resolve().as_posix()
        _write(self.vault / "_wiz/src.md", f"[[{abs_path}|别名]]\n")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, plan = build_fix_plan(self.cfg, json_path, actions=["F-02"])
        if plan["summary"]["total_actions"] == 0:
            self.skipTest("该 wiki 绝对路径未被 R-10 标记")
        apply_plan(self.cfg, plan_path)
        text = (self.vault / "_wiz/src.md").read_text(encoding="utf-8")
        self.assertNotIn("[[../", text)
        self.assertIn("[[_work/target", text)


class TestSafetyAndRestore(ReviewFixBase):
    def test_restore_rejects_manifest_for_other_vault(self) -> None:
        _write(self.vault / "_wiz/a.md", b"\xef\xbb\xbf---\ntags: a, b\n---\nbody\n")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])
        res = apply_plan(self.cfg, plan_path)
        backup_id = res["backup_id"]

        other_vault = self.base / "OtherVault"
        other_vault.mkdir()
        other_cfg = VaultConfig(
            vault_path=other_vault, vault_name="OtherVault", data_dir=self.base / "Data2"
        )
        with self.assertRaises(SafetyError) as ctx:
            restore_backup(other_cfg, res["backup_dir"])
        self.assertIn("不一致", str(ctx.exception))

    def test_restore_validates_before_writing(self) -> None:
        import zipfile

        _write(self.vault / "_wiz/a.md", b"\xef\xbb\xbf---\ntags: a, b\n---\nbody\n")
        _write(self.vault / "_wiz/b.md", b"\xef\xbb\xbf---\ntags: c, d\n---\nbody\n")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])
        res = apply_plan(self.cfg, plan_path)
        backup_zip = Path(res["backup_zip"])
        # 破坏 zip 中第二个成员，验证在写任何文件前就失败
        after_first = (self.vault / "_wiz/a.md").read_bytes()
        with zipfile.ZipFile(backup_zip, "w") as zf:
            zf.writestr("files/_wiz/a.md", b"corrupted")
        with self.assertRaises(SafetyError):
            restore_backup(self.cfg, res["backup_id"], force=True)
        self.assertEqual((self.vault / "_wiz/a.md").read_bytes(), after_first)

    def test_dry_run_not_blocked_by_thresholds(self) -> None:
        self.cfg.max_move_files = 1
        _write(self.vault / "_wiz/e1.md", "")
        _write(self.vault / "_wiz/e2.md", "")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-01"])
        res = apply_plan(self.cfg, plan_path, dry_run=True)
        self.assertEqual(res["status"], "dry_run")
        self.assertTrue(res["needs_moves_confirmation"])

    def test_backup_pruning_respects_max_backups(self) -> None:
        self.cfg.max_backups = 2
        for i in range(4):
            _write(self.vault / f"_wiz/n{i}.md", b"\xef\xbb\xbf---\ntags: a, b\n---\nbody\n")
            from vaultjanitor.report import write_reports

            _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
            plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-04"])
            apply_plan(self.cfg, plan_path)
        backup_dirs = [p for p in self.cfg.backups_dir.iterdir() if p.is_dir()]
        self.assertEqual(len(backup_dirs), 2)

    def test_quarantine_restore_cleans_copies(self) -> None:
        _write(self.vault / "_wiz/empty.md", "")
        from vaultjanitor.report import write_reports

        _, _, json_path = write_reports(self.cfg, scan_vault(self.cfg))
        plan_path, _ = build_fix_plan(self.cfg, json_path, actions=["F-01"])
        res = apply_plan(self.cfg, plan_path)
        q_dir = Path(res["quarantine_dir"])
        self.assertTrue((q_dir / "_wiz/empty.md").is_file())
        restored = restore_backup(self.cfg, str(q_dir))
        self.assertEqual(restored["restored_count"], 1)
        self.assertTrue((self.vault / "_wiz/empty.md").is_file())
        self.assertFalse((q_dir / "_wiz/empty.md").exists())


class TestReportEscaping(ReviewFixBase):
    def test_vault_name_escaped_in_title(self) -> None:
        html_text = render_html_report(
            {
                "meta": {
                    "vault_name": "V<script></title>x",
                    "vault_path": "C:/v",
                    "scanned_at": "2026-01-01",
                    "elapsed": {},
                    "exclude_dirs": [],
                },
                "stats": {},
                "rules": [],
            }
        )
        self.assertNotIn("<title>Vault Janitor 体检报告 — V<script>", html_text)
        self.assertIn("&lt;script&gt;", html_text)


if __name__ == "__main__":
    unittest.main()
