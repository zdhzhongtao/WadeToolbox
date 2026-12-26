"""Unit tests for Phase 2 MemoryBridge: isolation, scope firewall, redaction, FTS5, legacy import, Hub preset, WebUI."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.redact import redact_chat_text
from aicli.cli import main as cli_main
from aicli.hub.store import init_hub, load_mcp_servers, register_builtin_mcp_preset
from aicli.hub.syncer import run_sync
from aicli.memory import (
    MemoryError,
    MemorySecretError,
    add_memory,
    approve_all_drafts,
    approve_memory,
    archive_memory,
    build_memory_view,
    delete_memory,
    find_duplicates,
    import_legacy_memories,
    list_memory,
    merge_memories,
    search_memory,
    sync_memories,
    update_memory,
)
from aicli.memory.markdown_store import memory_file_path
from aicli.paths import get_aicli_mcp_cmd_path, get_paths


class TestMemoryScopeAndFts(unittest.TestCase):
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
        self.paths.appdata_dir.mkdir(parents=True, exist_ok=True)
        self.paths.config_path.write_text(
            '[memory.scopes]\n'
            '"C:\\\\1A.Work\\\\Carlsberg*" = "client:carlsberg"\n'
            '"C:\\\\1A.Work\\\\Miele*" = "client:miele"\n'
            '"C:\\\\1A.Work\\\\XGIMI*" = "client:xgimi"\n'
            '"C:\\\\1A.Work\\\\Schneider*" = "client:schneider"\n'
            '"C:\\\\1A.Work\\\\Tool.Code\\\\WadeToolbox" = "repo:wadetoolbox"\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = cli_main(argv)
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_static_import_and_db_redline(self) -> None:
        forbidden_files = ("secrets.dat", "usage.db", "chat.db")
        for pkg in ("memory", "mcp_server"):
            pkg_dir = ROOT / "src" / "aicli" / pkg
            self.assertTrue(pkg_dir.is_dir())
            for py_file in pkg_dir.rglob("*.py"):
                source = py_file.read_text(encoding="utf-8")
                for bad in forbidden_files:
                    self.assertNotIn(bad, source, f"Forbidden token '{bad}' in {py_file}")
                tree = ast.parse(source, filename=str(py_file))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            parts = alias.name.split(".")
                            self.assertFalse(set(parts) & {"secrets", "keys", "creds", "format"})
                            self.assertNotIn("usage.store", alias.name)
                    elif isinstance(node, ast.ImportFrom):
                        mod = node.module or ""
                        names = {a.name for a in node.names}
                        self.assertFalse(set(mod.split(".")) & {"secrets", "keys", "creds"})
                        self.assertNotIn("usage.store", mod)
                        if mod.endswith("format") or "format" in mod.split("."):
                            self.assertNotIn("redact_text", names)
                        self.assertFalse(
                            names & {"secrets", "keys", "creds", "SecretStore", "UsageStore", "redact_text"},
                            f"Forbidden import in {py_file}: from {mod} import {names}",
                        )

    def test_cross_client_scope_firewall_hard_assertion(self) -> None:
        add_memory(
            self.paths,
            mem_id="mem-global",
            title="通用发布规范",
            content="Dataverse 插件部署前检查版本号和回滚方案。",
            scope="global",
            kind="workflow",
        )
        add_memory(
            self.paths,
            mem_id="mem-carlsberg",
            title="嘉士伯 Dataverse 环境",
            content="Dataverse 排查优先查 test-002 环境与 OData 元数据。",
            scope="client:carlsberg",
            kind="fact",
        )
        add_memory(
            self.paths,
            mem_id="mem-miele",
            title="Miele Dataverse 客户约定",
            content="Dataverse Miele 专属部署窗口为周五晚。",
            scope="client:miele",
            kind="fact",
        )
        add_memory(
            self.paths,
            mem_id="mem-xgimi",
            title="XGIMI Dataverse 售后流程",
            content="Dataverse XGIMI 海外维修工单同步策略。",
            scope="client:xgimi",
            kind="fact",
        )
        add_memory(
            self.paths,
            mem_id="mem-schneider",
            title="Schneider Dataverse 报表",
            content="Dataverse Schneider 季度对账逻辑。",
            scope="client:schneider",
            kind="fact",
        )

        # Search under Carlsberg directory MUST return global + carlsberg (+ optional current git repo), and ZERO other clients.
        carlsberg_cwd = r"C:\1A.Work\Carlsberg\Code\ChinaOnePlanGit"
        res = search_memory(self.paths, query="Dataverse", cwd=carlsberg_cwd, limit=50)
        self.assertTrue(res["ok"])
        self.assertIn("global", res["allowed_scopes"])
        self.assertIn("client:carlsberg", res["allowed_scopes"])
        self.assertFalse(
            any(s in ("client:miele", "client:xgimi", "client:schneider") for s in res["allowed_scopes"])
        )
        got_ids = {r["id"] for r in res["results"]}
        got_scopes = {r["scope"] for r in res["results"]}
        self.assertEqual(got_ids, {"mem-global", "mem-carlsberg"})
        self.assertNotIn("client:miele", got_scopes)
        self.assertNotIn("client:xgimi", got_scopes)
        self.assertNotIn("client:schneider", got_scopes)

        # Strict check on list with enforce_cwd=True as well
        lres = list_memory(self.paths, cwd=carlsberg_cwd, enforce_cwd=True, limit=50)
        lscopes = {it["scope"] for it in lres["items"]}
        self.assertEqual(lscopes, {"global", "client:carlsberg"})
        self.assertFalse(lscopes & {"client:miele", "client:xgimi", "client:schneider"})

        # Explicit --scope override works
        override = search_memory(self.paths, query="Dataverse", scope="client:miele", limit=10)
        self.assertEqual({r["id"] for r in override["results"]}, {"mem-miele"})

    def test_redaction_preserves_uuid_and_blocks_secrets_by_default(self) -> None:
        guid = "12345678-1234-1234-1234-123456789abc"
        ok_res = add_memory(
            self.paths,
            mem_id="mem-guid",
            title="CorrelationId 追踪",
            content=f"Dataverse CorrelationId={guid} 用于日志定位。",
            scope="global",
        )
        self.assertTrue(ok_res["ok"])
        self.assertFalse(ok_res["redacted"])
        self.assertIn(guid, ok_res["item"]["content"])

        # `${env:VAR}` placeholder must NOT be corrupted or falsely rejected as plaintext secret
        self.assertEqual(redact_chat_text("API_KEY=${env:MY_KEY}"), "API_KEY=${env:MY_KEY}")
        self.assertEqual(redact_chat_text("password=MySecret99"), "password=****et99")
        placeholder_res = add_memory(
            self.paths,
            mem_id="mem-placeholder-ok",
            title="环境变量占位符示例",
            content="配置示例：API_KEY=${env:MY_KEY}",
            scope="global",
        )
        self.assertTrue(placeholder_res["ok"])
        self.assertFalse(placeholder_res["redacted"])
        self.assertIn("${env:MY_KEY}", placeholder_res["item"]["content"])

        secret_samples = [
            "sk-1234567890abcdef1234",
            "Authorization: Bearer abcdefghijklmnop1234",
            "password=MySuperPassword99",
            "api_key=my_secret_api_key_88",
            "client_secret=my_client_secret_77",
            "Server=tcp:db.example.local;Password=SqlSecretPass123;Encrypt=True;",
            "DefaultEndpointsProtocol=https;AccountName=demo;AccountKey=abcd1234efgh5678==;",
            "postgres://admin:PgSecretPass99@db.local:5432/app",
        ]
        for idx, sample in enumerate(secret_samples):
            with self.assertRaises(MemorySecretError, msg=f"Failed to block sample {idx}"):
                add_memory(
                    self.paths,
                    mem_id=f"mem-blocked-{idx}",
                    title=f"Secret test {idx}",
                    content=f"Contains secret {sample} and guid {guid}",
                    scope="global",
                )
            # Ensure nothing was written to Markdown
            self.assertFalse(memory_file_path(self.paths.memory_md_dir, "global", f"mem-blocked-{idx}").exists())

        # With allow_redacted=True, masked content lands safely with UUID intact
        allowed = add_memory(
            self.paths,
            mem_id="mem-redacted-ok",
            title="已脱敏示例",
            content=(
                f"guid={guid} sk-1234567890abcdef1234 "
                "Bearer abcdefghijklmnop1234 password=MySuperPassword99 "
                "api_key=my_secret_api_key_88 client_secret=my_client_secret_77 "
                "postgres://admin:PgSecretPass99@db.local:5432/app"
            ),
            scope="global",
            allow_redacted=True,
        )
        self.assertTrue(allowed["ok"])
        self.assertTrue(allowed["redacted"])
        md_path = Path(allowed["item"]["file_path"])
        md_text = md_path.read_text(encoding="utf-8")
        self.assertIn(guid, md_text)
        for leak in (
            "sk-1234567890abcdef1234",
            "abcdefghijklmnop1234",
            "MySuperPassword99",
            "my_secret_api_key_88",
            "my_client_secret_77",
            "PgSecretPass99",
        ):
            self.assertNotIn(leak, md_text)

    def test_markdown_sync_cjk_fts_and_lifecycle(self) -> None:
        add_memory(
            self.paths,
            mem_id="mem-sync-1",
            title="插件报错排查",
            content="旧内容 getUserProfile 初始版本。",
            scope="repo:wadetoolbox",
            kind="pitfall",
            tags=["插件", "fts"],
            status="draft",
        )
        # Draft is NOT returned by default active search
        s_draft = search_memory(self.paths, query="报错排查", scope="repo:wadetoolbox")
        self.assertEqual(s_draft["count"], 0)

        # Approve draft -> becomes active and searchable
        approve_memory(self.paths, "mem-sync-1")
        s_act = search_memory(self.paths, query="报错排查", scope="repo:wadetoolbox")
        self.assertEqual(s_act["count"], 1)

        # Manually edit Markdown file -> `sync_memories` refreshes index
        md_path = memory_file_path(self.paths.memory_md_dir, "repo:wadetoolbox", "mem-sync-1")
        raw = md_path.read_text(encoding="utf-8")
        updated_raw = raw.replace("旧内容 getUserProfile 初始版本。", "手工修订：PowerPlatform 导出异常 syncChatIndex。")
        md_path.write_text(updated_raw, encoding="utf-8")

        sync_res = sync_memories(self.paths)
        self.assertTrue(sync_res["ok"])
        self.assertEqual(sync_res["updated"], 1)

        # Verify CJK bigram & camelCase subword match
        self.assertEqual(search_memory(self.paths, query="导出异常", scope="repo:wadetoolbox")["count"], 1)
        self.assertEqual(search_memory(self.paths, query="syncChatIndex", scope="repo:wadetoolbox")["count"], 1)
        self.assertEqual(search_memory(self.paths, query="getUserProfile", scope="repo:wadetoolbox")["count"], 0)

        # Edit, archive, duplicate check, delete
        update_memory(self.paths, "mem-sync-1", tags=["已更新"])
        add_memory(
            self.paths,
            mem_id="mem-sync-2",
            title="插件报错排查",
            content="手工修订：PowerPlatform 导出异常 syncChatIndex。",
            scope="repo:wadetoolbox",
            kind="pitfall",
        )
        dups = find_duplicates(self.paths, threshold=0.75)
        self.assertGreaterEqual(dups["count"], 1)

        archive_memory(self.paths, "mem-sync-1")
        self.assertEqual(search_memory(self.paths, query="导出异常", scope="repo:wadetoolbox")["count"], 1)
        delete_memory(self.paths, "mem-sync-2")
        self.assertEqual(search_memory(self.paths, query="导出异常", scope="repo:wadetoolbox")["count"], 0)

        # Remove Markdown directly -> sync removes stale DB entry
        md_path.unlink()
        s2 = sync_memories(self.paths)
        self.assertEqual(s2["removed"], 1)

    def test_legacy_import_readonly_fixtures_and_draft_status(self) -> None:
        # 1) Codex memories_1.sqlite matching probed schema
        codex_db = self.paths.codex_memories_db
        codex_db.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.closing(sqlite3.connect(str(codex_db))) as conn:
            conn.execute(
                """
                CREATE TABLE stage1_outputs (
                    thread_id TEXT PRIMARY KEY,
                    source_updated_at INTEGER NOT NULL,
                    raw_memory TEXT NOT NULL,
                    rollout_summary TEXT NOT NULL,
                    rollout_slug TEXT,
                    generated_at INTEGER NOT NULL,
                    usage_count INTEGER,
                    last_usage INTEGER,
                    selected_for_phase2 INTEGER NOT NULL DEFAULT 0,
                    selected_for_phase2_source_updated_at INTEGER
                )
                """
            )
            conn.execute(
                """
                INSERT INTO stage1_outputs VALUES (
                    'thread-001', 1766670000,
                    'Remember token sk-codexsecret1234567890 should be masked',
                    'Codex rollout summary for build pitfall',
                    'codex-build-pitfall', 1766669000, 1, 1766670000, 0, NULL
                )
                """
            )
            conn.commit()
        codex_sha_before = hashlib.sha256(codex_db.read_bytes()).hexdigest()

        # 2) WorkBuddy MEMORY.md matching probed structure (# + ## + bullets)
        wb_md = self.paths.workbuddy_memory_md
        wb_md.parent.mkdir(parents=True, exist_ok=True)
        wb_md.write_text(
            "# 全局记忆\n\n"
            "## Windows 路径约定\n"
            "- 回复必须给完整绝对路径\n"
            "- 不要只给缩写\n\n"
            "## 工具偏好\n"
            "- 优先零依赖方案\n",
            encoding="utf-8",
        )
        wb_sha_before = hashlib.sha256(wb_md.read_bytes()).hexdigest()

        # 3) Claude projects/*/memory/*.md matching probed frontmatter keys + MEMORY.md index
        cc_mem_dir = self.paths.claude_projects / "C--1A-Work-Carlsberg-Code-ChinaOnePlanGit" / "memory"
        cc_mem_dir.mkdir(parents=True, exist_ok=True)
        index_md = cc_mem_dir / "MEMORY.md"
        index_md.write_text(
            "# Project Memory\n\n"
            "- [cip-odata](cip-odata.md) — OData note\n",
            encoding="utf-8",
        )
        note_md = cc_mem_dir / "cip-odata.md"
        note_md.write_text(
            "---\n"
            "name: cip-odata\n"
            "description: CIP OData 只读排查要点\n"
            "type: reference\n"
            "metadata:\n"
            "  owner: test\n"
            "---\n\n"
            "使用 test-002 环境，password=LegacySecretPass99。\n",
            encoding="utf-8",
        )
        note_sha_before = hashlib.sha256(note_md.read_bytes()).hexdigest()

        # Dry-run writes nothing
        dry = import_legacy_memories(self.paths, source="all", dry_run=True, yes=False)
        self.assertTrue(dry["ok"])
        self.assertFalse(dry["applied"])
        self.assertEqual(dry["found_by_source"], {"codex": 1, "workbuddy": 2, "claude": 1})
        self.assertFalse(self.paths.memory_db_path.exists())

        # Commit import
        res = import_legacy_memories(self.paths, source="all", yes=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["applied"])
        self.assertEqual(res["imported"], 4)
        self.assertEqual(res["by_scope"]["client:carlsberg"], 1)
        self.assertEqual(res["by_scope"]["global"], 3)

        # Source files untouched byte-for-byte
        self.assertEqual(hashlib.sha256(codex_db.read_bytes()).hexdigest(), codex_sha_before)
        self.assertEqual(hashlib.sha256(wb_md.read_bytes()).hexdigest(), wb_sha_before)
        self.assertEqual(hashlib.sha256(note_md.read_bytes()).hexdigest(), note_sha_before)

        # All imported entries are draft and secrets are redacted
        items = list_memory(self.paths, status="all", limit=50)["items"]
        self.assertEqual(len(items), 4)
        self.assertTrue(all(it["status"] == "draft" for it in items))
        for it in items:
            raw_md = Path(it["file_path"]).read_text(encoding="utf-8")
            self.assertNotIn("sk-codexsecret1234567890", raw_md)
            self.assertNotIn("LegacySecretPass99", raw_md)

        # Idempotent second run
        res2 = import_legacy_memories(self.paths, source="all", yes=True)
        self.assertEqual(res2["imported"], 0)
        self.assertEqual(res2["skipped_duplicate"], 4)

    def test_hub_preset_aicli_memory_and_cli_flow(self) -> None:
        # Prepare synthetic Claude & Codex configs
        self.paths.claude_json.parent.mkdir(parents=True, exist_ok=True)
        self.paths.claude_json.write_text('{"mcpServers": {"keep-me": {"command": "node"}}}\n', encoding="utf-8")
        self.paths.codex_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.codex_config.write_text('model = "gpt-5"\n', encoding="utf-8")

        init_hub(self.paths)
        pre = register_builtin_mcp_preset(self.paths, "aicli-memory", targets=["claude", "codex"])
        self.assertTrue(pre["ok"])
        srvs = load_mcp_servers(self.paths)
        self.assertEqual(len(srvs), 1)
        self.assertEqual(srvs[0].name, "aicli-memory")
        self.assertEqual(Path(srvs[0].command).resolve(), get_aicli_mcp_cmd_path().resolve())

        dry = run_sync(self.paths, targets=["claude", "codex"], kind="mcp", dry_run=True, yes=False)
        self.assertTrue(dry["ok"])
        self.assertIn("aicli-memory", dry["diff"])
        # Dry-run does not modify targets
        self.assertNotIn("aicli-memory", self.paths.claude_json.read_text(encoding="utf-8"))
        self.assertNotIn("aicli-memory", self.paths.codex_config.read_text(encoding="utf-8"))

        # CLI mem add rejects secret with exit code 2 and JSON error
        code, out, _ = self._run_cli([
            "mem", "add", "--title", "bad", "--content", "api_key=sk-plain1234567890abcdef",
            "--scope", "global", "--json",
        ])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])

        code, out, _ = self._run_cli([
            "mem", "add", "--title", "CLI 测试", "--content", "内容 ok",
            "--scope", "global", "--id", "cli-mem-1", "--json",
        ])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        v = build_memory_view(self.paths, query="CLI")
        self.assertTrue(v["ok"])
        self.assertTrue(v["mcp_registered"])
        self.assertEqual(len(v["items"]), 1)

        # WebUI governance view without scope/cwd searches all scopes (matches list behavior)
        add_memory(
            self.paths,
            mem_id="mem-view-cb",
            title="Carlsberg 视图测试",
            content="Dataverse view search test.",
            scope="client:carlsberg",
        )
        v_all = build_memory_view(self.paths, query="Dataverse")
        self.assertEqual([it["id"] for it in v_all["items"]], ["mem-view-cb"])
        self.assertIsNone(v_all["scope_context"])

        # WebUI governance view WITH cwd enforces scope firewall and returns scope_context
        v_miele = build_memory_view(self.paths, query="Dataverse", cwd=r"C:\1A.Work\Miele\App")
        self.assertEqual(v_miele["items"], [])
        self.assertIsNotNone(v_miele["scope_context"])
        self.assertIn("client:miele", v_miele["allowed_scopes"])
        self.assertNotIn("client:carlsberg", v_miele["allowed_scopes"])

    def test_batch_approve_and_safe_merge_and_view_duplicates(self) -> None:
        # Batch approve drafts scoped to client:carlsberg vs global
        add_memory(self.paths, mem_id="d-cb-1", title="CB 草稿 1", content="嘉士伯 Dataverse 排查规则 A。", scope="client:carlsberg", status="draft")
        add_memory(self.paths, mem_id="d-cb-2", title="CB 草稿 2", content="嘉士伯 Dataverse 排查规则 B。", scope="client:carlsberg", status="draft")
        add_memory(self.paths, mem_id="d-gl-1", title="Global 草稿", content="通用部署步骤。", scope="global", status="draft")

        res_cb = approve_all_drafts(self.paths, scope="client:carlsberg")
        self.assertEqual(res_cb["approved_count"], 2)
        res_all = approve_all_drafts(self.paths)
        self.assertEqual(res_all["approved_count"], 1)

        # Near-duplicate pair in global scope
        add_memory(
            self.paths,
            mem_id="dup-a",
            title="Windows 路径规范",
            content="回复中必须提供完整的 Windows 绝对路径，含盘符与反斜杠。",
            scope="global",
            tags=["windows"],
        )
        add_memory(
            self.paths,
            mem_id="dup-b",
            title="Windows 路径规范",
            content="回复中必须提供完整的 Windows 绝对路径，含盘符与反斜杠。\n同时避免缩写路径。",
            scope="global",
            tags=["path"],
        )
        # Another client memory for cross-client merge guard
        add_memory(self.paths, mem_id="m-miele", title="Miele 规则", content="Miele 专属。", scope="client:miele")

        view = build_memory_view(self.paths)
        self.assertIn("duplicate_pairs", view)
        self.assertTrue(any({p["a"]["id"], p["b"]["id"]} == {"dup-a", "dup-b"} for p in view["duplicate_pairs"]))

        # Cross-client merge MUST be rejected
        with self.assertRaises(MemoryError):
            merge_memories(self.paths, "d-cb-1", "m-miele", yes=True)

        # Dry-run merge does NOT mutate
        prev = merge_memories(self.paths, "dup-a", "dup-b", dry_run=True)
        self.assertTrue(prev["ok"])
        self.assertFalse(prev["applied"])
        self.assertIn("同时避免缩写路径", prev["merged_content"])
        self.assertEqual(build_memory_view(self.paths, mem_id="dup-b")["detail"]["item"]["status"], "active")

        # Commit merge fuses lines + tags and marks dup-b superseded
        code, out, _ = self._run_cli(["mem", "merge", "dup-a", "dup-b", "--yes", "--json"])
        self.assertEqual(code, 0)
        merged = json.loads(out)
        self.assertTrue(merged["applied"])
        self.assertIn("同时避免缩写路径", merged["kept"]["content"])
        self.assertEqual(set(merged["kept"]["tags"]), {"windows", "path"})
        self.assertEqual(merged["superseded"]["status"], "superseded")
        self.assertIn("merged-into:dup-a", merged["superseded"]["tags"])

        # CLI `mem approve --all-drafts` works cleanly when 0 drafts remain
        code, out, _ = self._run_cli(["mem", "approve", "--all-drafts", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["approved_count"], 0)

    def test_memory_webui_hygiene_and_manifest_validation(self) -> None:
        mem_js = ROOT / "webui" / "views" / "memory.js"
        self.assertTrue(mem_js.is_file())
        text = mem_js.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("outerHTML", text)
        self.assertNotIn("document.write", text)
        self.assertIsNone(re.search(r"https?://", text))
        self.assertIn("ResizeObserver", text)
        self.assertIn('"theme"', text)
        for cmd_id in ("mem-add", "mem-edit", "mem-approve", "mem-approve-all", "mem-merge", "mem-archive", "mem-delete", "mem-sync", "mem-import-legacy", "hub-mcp-preset"):
            self.assertIn(cmd_id, text)

        wadehub_src = ROOT.parents[1] / "src"
        if wadehub_src.is_dir():
            sys.path.insert(0, str(wadehub_src))
            from wadehub.manifest import load_manifest_file

            manifest, errs = load_manifest_file(ROOT / "web_manifest.json")
            self.assertIsNotNone(manifest, f"Manifest errors: {errs}")
            self.assertEqual(errs, [])
            ctrl = next(g for g in manifest["groups"] if g["id"] == "control-plane")
            self.assertIn("mem-view", ctrl["commands"])


if __name__ == "__main__":
    unittest.main()
