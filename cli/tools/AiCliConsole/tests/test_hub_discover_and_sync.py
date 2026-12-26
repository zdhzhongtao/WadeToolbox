"""Comprehensive unit tests for Phase 1 AgentConfigHub (`aicli hub`)."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "hub"
sys.path.insert(0, str(ROOT / "src"))

from aicli.cli import main as cli_main
from aicli.doctor import run_doctor
from aicli.hub.discover import run_discover
from aicli.hub.models import (
    HUB_MANAGED_META_FILE,
    HUB_MARKER_END,
    HUB_MARKER_START,
    HubError,
    McpServerSpec,
)
from aicli.hub.redact import redact_hub_diff, redact_hub_text
from aicli.hub.store import (
    add_mcp_server,
    check_mcp_env_vars,
    init_hub,
    load_manifest,
    load_mcp_servers,
    remove_mcp_server,
    render_rules,
    toggle_mcp_server,
)
from aicli.hub.syncer import (
    MAX_HUB_BACKUPS,
    apply_file_plan,
    build_hub_view,
    compute_status,
    create_hub_backup,
    list_hub_backups,
    restore_hub_backup,
    run_sync,
)
from aicli.hub.targets import get_target_adapter
from aicli.paths import get_paths


class TestHubDiscoverAndSync(unittest.TestCase):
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

        # Populate realistic synthetic target layout
        self.paths.claude_json.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude.json", self.paths.claude_json)
        self.paths.claude_rules_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "CLAUDE.md", self.paths.claude_rules_path)
        self.paths.claude_skills_dir.mkdir(parents=True, exist_ok=True)

        self.paths.codex_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_config.toml", self.paths.codex_config)
        shutil.copy2(FIXTURES / "AGENTS.md", self.paths.codex_rules_path)
        # Codex .system dir should be ignored and never touched
        (self.paths.codex_skills_dir / ".system").mkdir(parents=True, exist_ok=True)

        # Gemini intentionally leaves settings.json missing (matches real machine!)
        self.paths.gemini_rules_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "GEMINI.md", self.paths.gemini_rules_path)

        # Copilot MCP only
        self.paths.copilot_mcp_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "copilot_mcp_config.json", self.paths.copilot_mcp_path)

        # WorkBuddy with migration JSON and non-SKILL.md plugin dir
        self.paths.workbuddy_mcp_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "workbuddy_mcp.json", self.paths.workbuddy_mcp_path)
        shutil.copy2(FIXTURES / "USER.md", self.paths.workbuddy_rules_path)
        self.paths.workbuddy_skills_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.workbuddy_skills_dir / "_bm_skillid_migration.json").write_text("{}", encoding="utf-8")
        (self.paths.workbuddy_skills_dir / "ms-dataverse").mkdir()

        # Generic .agents/skills with one valid skill
        shutil.copytree(FIXTURES / "skills" / "sample-skill", self.paths.agents_skills_dir / "sample-skill")

        # Kimi config.toml exists (no MCP/skills/rules)
        self.paths.kimi_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.kimi_config.write_text('default_model = "k2"\n', encoding="utf-8")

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

    def test_static_import_and_secret_redline(self) -> None:
        hub_dir = ROOT / "src" / "aicli" / "hub"
        forbidden = ("secrets.dat", "keys.json")
        for py_file in hub_dir.rglob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            for bad in forbidden:
                self.assertNotIn(bad, source, f"Forbidden filename '{bad}' in {py_file}")
            tree = ast.parse(source, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("secrets", alias.name.split("."))
                        self.assertNotIn("keys", alias.name.split("."))
                        self.assertNotIn("creds", alias.name.split("."))
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    names = {a.name for a in node.names}
                    self.assertNotIn("secrets", mod.split("."))
                    self.assertNotIn("keys", mod.split("."))
                    self.assertNotIn("creds", mod.split("."))
                    self.assertFalse(
                        names & {"secrets", "keys", "creds", "SecretStore"},
                        f"Forbidden import in {py_file}: from {mod} import {names}",
                    )

    def test_init_idempotent_and_discover_matrix(self) -> None:
        r1 = init_hub(self.paths)
        self.assertTrue(r1["ok"])
        self.assertTrue(self.paths.hub_manifest_path.exists())
        self.assertTrue(self.paths.hub_mcp_path.exists())

        # Write custom rule then re-init: must NOT overwrite
        global_rule = self.paths.hub_rules_dir / "global.md"
        global_rule.write_text("# 自定义规则\n永远先备份。\n", encoding="utf-8")
        r2 = init_hub(self.paths)
        self.assertEqual(r2["created"], [])
        self.assertIn("永远先备份", global_rule.read_text(encoding="utf-8"))

        disc = run_discover(self.paths)
        by_target = {row["target"]: row for row in disc["matrix"]}
        self.assertEqual(by_target["claude"]["mcp_status"], "present")
        self.assertEqual(by_target["claude"]["mcp_key"], "mcpServers")
        self.assertEqual(by_target["codex"]["mcp_key"], "mcp_servers")
        self.assertEqual(by_target["codex"]["skills_ignored"], 1)  # .system ignored
        self.assertEqual(by_target["gemini"]["mcp_status"], "missing")
        self.assertEqual(by_target["gemini"]["skills_status"], "unsupported")
        self.assertEqual(by_target["gemini"]["rules_status"], "present")
        self.assertEqual(by_target["copilot"]["mcp_status"], "present")
        self.assertEqual(by_target["copilot"]["skills_status"], "unsupported")
        self.assertEqual(by_target["workbuddy"]["skills_count"], 0)
        self.assertEqual(by_target["workbuddy"]["skills_ignored"], 2)  # json + ms-dataverse
        self.assertEqual(by_target["agents"]["skills_count"], 1)
        self.assertEqual(by_target["kimi"]["mcp_status"], "unsupported")
        self.assertEqual(by_target["kimi"]["skills_status"], "unsupported")
        self.assertEqual(by_target["kimi"]["rules_status"], "unsupported")

    def test_discover_import_converts_secrets_to_env_placeholders(self) -> None:
        # Dry-run must not initialize or write
        prev = run_discover(self.paths, do_import=True, dry_run=True, yes=False)
        self.assertFalse(prev["import"]["applied"])
        self.assertFalse(self.paths.hub_mcp_path.exists())

        # Commit import
        imp = run_discover(self.paths, do_import=True, yes=True)
        self.assertTrue(imp["import"]["applied"])
        mcp_text = self.paths.hub_mcp_path.read_text(encoding="utf-8")
        self.assertNotIn("fake-secret-do-not-persist-123456", mcp_text)
        self.assertIn("${env:SERVICE_CLIENT_SECRET}", mcp_text)
        self.assertTrue((self.paths.hub_skills_dir / "sample-skill" / "SKILL.md").is_file())
        self.assertTrue(any("SERVICE_CLIENT_SECRET" in w for w in imp["warnings"]))

    def test_mcp_add_rejects_plaintext_secret_and_accepts_placeholder(self) -> None:
        with self.assertRaises(HubError):
            add_mcp_server(
                self.paths,
                McpServerSpec(
                    name="bad-mcp",
                    transport="stdio",
                    command="node",
                    env={"API_KEY": "sk-plaintext1234567890abcdef"},
                ),
            )
        with self.assertRaises(HubError):
            add_mcp_server(
                self.paths,
                McpServerSpec(
                    name="bad-hdr",
                    transport="http",
                    url="https://example.invalid/mcp",
                    headers={"Authorization": "Bearer realtoken1234567890"},
                ),
            )
        ok = add_mcp_server(
            self.paths,
            McpServerSpec(
                name="good-mcp",
                transport="stdio",
                command="npx",
                args=["-y", "@demo/mcp"],
                env={"API_KEY": "${env:DEMO_API_KEY}", "REGION": "cn"},
            ),
        )
        self.assertTrue(ok["ok"])
        self.assertIn("${env:DEMO_API_KEY}", self.paths.hub_mcp_path.read_text(encoding="utf-8"))

        # Toggle & remove keep managed marker by default
        tog = toggle_mcp_server(self.paths, "good-mcp", enabled=False)
        self.assertFalse(tog["enabled"])
        rm = remove_mcp_server(self.paths, "good-mcp", keep_managed=True)
        self.assertEqual(rm["removed"], "good-mcp")
        self.assertIn("good-mcp", load_manifest(self.paths)["managed"]["mcp_servers"])

    def test_surgical_merge_preserves_unmanaged_fields_comments_and_rules_outside_block(self) -> None:
        init_hub(self.paths)
        (self.paths.hub_rules_dir / "global.md").write_text(
            "## 通用约定\n- 优先使用 UTF-8。\n", encoding="utf-8"
        )
        add_mcp_server(
            self.paths,
            McpServerSpec(
                name="hub-tool",
                transport="stdio",
                command="python",
                args=["-m", "hub_tool"],
                env={"TOOL_TOKEN": "${env:TOOL_TOKEN}", "MODE": "safe"},
            ),
        )

        # Dry-run must NOT touch any target file
        claude_before = self.paths.claude_json.read_bytes()
        codex_before = self.paths.codex_config.read_bytes()
        dry = run_sync(self.paths, dry_run=True, yes=False)
        self.assertTrue(dry["ok"])
        self.assertFalse(dry["applied"])
        self.assertEqual(self.paths.claude_json.read_bytes(), claude_before)
        self.assertEqual(self.paths.codex_config.read_bytes(), codex_before)
        self.assertFalse(self.paths.gemini_settings.exists())

        # Apply sync
        res = run_sync(self.paths, yes=True)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["applied"])

        # Claude: unrelated top keys + non-managed MCP preserved
        claude_obj = json.loads(self.paths.claude_json.read_text(encoding="utf-8"))
        self.assertEqual(claude_obj["numStartups"], 42)
        self.assertEqual(claude_obj["userID"], "synthetic-user-id")
        self.assertIn("existing-claude-mcp", claude_obj["mcpServers"])
        self.assertIn("hub-tool", claude_obj["mcpServers"])
        self.assertEqual(claude_obj["mcpServers"]["hub-tool"]["env"]["TOOL_TOKEN"], "${env:TOOL_TOKEN}")

        # Codex: comments, model_providers, tui, manual_codex preserved
        codex_text = self.paths.codex_config.read_text(encoding="utf-8")
        self.assertIn("# Codex 全局配置注释（必须保留）", codex_text)
        self.assertIn("# 提供方表（无关表必须保留）", codex_text)
        codex_obj = tomllib.loads(codex_text)
        self.assertEqual(codex_obj["tui"]["theme"], "dark")
        self.assertIn("manual_codex", codex_obj["mcp_servers"])
        self.assertEqual(codex_obj["mcp_servers"]["hub-tool"]["env"]["TOOL_TOKEN"], "${env:TOOL_TOKEN}")

        # Copilot uses type=local + tools=['*']
        cop_obj = json.loads(self.paths.copilot_mcp_path.read_text(encoding="utf-8"))
        self.assertIn("azure", cop_obj["mcpServers"])
        self.assertEqual(cop_obj["mcpServers"]["hub-tool"]["type"], "local")
        self.assertEqual(cop_obj["mcpServers"]["hub-tool"]["tools"], ["*"])

        # WorkBuddy adds disabled=False and preserves manual-wb
        wb_obj = json.loads(self.paths.workbuddy_mcp_path.read_text(encoding="utf-8"))
        self.assertIn("manual-wb", wb_obj["mcpServers"])
        self.assertIs(wb_obj["mcpServers"]["hub-tool"]["disabled"], False)

        # Gemini settings.json MUST NOT be created when missing
        self.assertFalse(self.paths.gemini_settings.exists())

        # Rules outside managed markers preserved verbatim
        for rp, snippet in (
            (self.paths.claude_rules_path, "请保持简洁的中文回答。"),
            (self.paths.codex_rules_path, "Always inspect before editing."),
            (self.paths.gemini_rules_path, "这是用户原有内容。"),
            (self.paths.workbuddy_rules_path, "保留手写段落。"),
        ):
            txt = rp.read_text(encoding="utf-8")
            self.assertIn(snippet, txt)
            self.assertIn(HUB_MARKER_START, txt)
            self.assertIn(HUB_MARKER_END, txt)
            self.assertIn("优先使用 UTF-8。", txt)

        # Removing managed MCP removes it from targets on next sync WITHOUT touching unmanaged
        remove_mcp_server(self.paths, "hub-tool", keep_managed=True)
        res2 = run_sync(self.paths, kind="mcp", yes=True)
        self.assertTrue(res2["ok"], res2)
        self.assertNotIn("hub-tool", json.loads(self.paths.claude_json.read_text(encoding="utf-8"))["mcpServers"])
        self.assertIn("existing-claude-mcp", json.loads(self.paths.claude_json.read_text(encoding="utf-8"))["mcpServers"])
        self.assertNotIn("hub-tool", tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))["mcp_servers"])
        self.assertIn("manual_codex", tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))["mcp_servers"])

    def test_rules_malformed_marker_rejected(self) -> None:
        init_hub(self.paths)
        (self.paths.hub_rules_dir / "global.md").write_text("规则正文\n", encoding="utf-8")
        self.paths.claude_rules_path.write_text(f"# title\n{HUB_MARKER_START}\norphan\n", encoding="utf-8")
        with self.assertRaises(HubError):
            run_sync(self.paths, targets=["claude"], kind="rules", yes=True)

    def test_external_modification_guard_and_force(self) -> None:
        init_hub(self.paths)
        add_mcp_server(
            self.paths,
            McpServerSpec(name="m1", transport="stdio", command="node", args=["a.js"]),
        )
        r1 = run_sync(self.paths, targets=["claude"], kind="mcp", yes=True)
        self.assertTrue(r1["ok"])

        # Simulate external modification
        obj = json.loads(self.paths.claude_json.read_text(encoding="utf-8"))
        obj["numStartups"] = 999
        self.paths.claude_json.write_text(json.dumps(obj, indent=2), encoding="utf-8")

        # Update Hub MCP so sync actually wants to write
        add_mcp_server(
            self.paths,
            McpServerSpec(name="m1", transport="stdio", command="node", args=["b.js"]),
        )
        blocked = run_sync(self.paths, targets=["claude"], kind="mcp", yes=True, force=False)
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["external_modified"])
        self.assertEqual(json.loads(self.paths.claude_json.read_text(encoding="utf-8"))["mcpServers"]["m1"]["args"], ["a.js"])

        forced = run_sync(self.paths, targets=["claude"], kind="mcp", yes=True, force=True)
        self.assertTrue(forced["ok"])
        after = json.loads(self.paths.claude_json.read_text(encoding="utf-8"))
        self.assertEqual(after["numStartups"], 999)
        self.assertEqual(after["mcpServers"]["m1"]["args"], ["b.js"])

    def test_skills_junction_and_mirror_fallback_and_drift_detection(self) -> None:
        init_hub(self.paths)
        hub_skill = self.paths.hub_skills_dir / "sample-skill"
        shutil.copytree(FIXTURES / "skills" / "sample-skill", hub_skill)

        # Place an unmanaged skill in claude/skills that MUST never be deleted
        unmanaged = self.paths.claude_skills_dir / "keep-me"
        unmanaged.mkdir(parents=True)
        (unmanaged / "SKILL.md").write_text("---\nname: keep-me\ndescription: local\n---\n", encoding="utf-8")

        # 1) Junction sync (Windows native _winapi.CreateJunction/mklink /J, or symlink on POSIX;
        #    may fall back to mirror copy in restricted sandboxes that deny reparse-point creation)
        res_j = run_sync(self.paths, targets=["claude"], kind="skills", skill_mode="junction", yes=True)
        self.assertTrue(res_j["ok"], res_j)
        dst_j = self.paths.claude_skills_dir / "sample-skill"
        self.assertTrue(dst_j.exists())
        self.assertTrue(unmanaged.exists())
        mode_used = res_j["results"][0]["mode"]
        if mode_used == "junction":
            if os.name == "nt":
                self.assertTrue(getattr(os.path, "isjunction")(dst_j))
                # Removing junction must NOT delete hub source
                os.rmdir(dst_j)
                self.assertTrue((hub_skill / "SKILL.md").is_file())
        else:
            self.assertEqual(mode_used, "mirror")
            self.assertIn("回退镜像", res_j["results"][0]["message"])
            self.assertTrue((dst_j / HUB_MANAGED_META_FILE).is_file())
            shutil.rmtree(dst_j)

        # 2) Forced fallback to mirror copy when junction creation fails
        res_m = run_sync(
            self.paths,
            targets=["claude"],
            kind="skills",
            skill_mode="junction",
            yes=True,
            junction_fn=lambda _s, _d: (False, "模拟跨卷"),
        )
        self.assertTrue(res_m["ok"], res_m)
        self.assertEqual(res_m["results"][0]["mode"], "mirror")
        meta_path = dst_j / HUB_MANAGED_META_FILE
        self.assertTrue(meta_path.is_file())
        self.assertTrue(unmanaged.exists())

        # 3) Tamper mirrored file -> drift/conflict detected and blocked without --force
        (dst_j / "SKILL.md").write_text("---\nname: sample-skill\ndescription: tampered\n---\n", encoding="utf-8")
        stat = compute_status(self.paths, targets=["claude"], kind="skills")
        self.assertEqual(stat["targets"][0]["skills"], "conflict")

        blocked = run_sync(self.paths, targets=["claude"], kind="skills", skill_mode="copy", yes=True, force=False)
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["external_modified"])

        forced = run_sync(self.paths, targets=["claude"], kind="skills", skill_mode="copy", yes=True, force=True)
        self.assertTrue(forced["ok"])
        self.assertIn("合成 Skill", (dst_j / "SKILL.md").read_text(encoding="utf-8"))

    def test_backup_retention_verify_rollback_and_restore_roundtrip(self) -> None:
        init_hub(self.paths)
        orig_bytes = self.paths.claude_json.read_bytes()

        # Verify rollback on read-back verification failure
        add_mcp_server(self.paths, McpServerSpec(name="rb-test", transport="stdio", command="node", args=["x.js"]))
        plan = get_target_adapter("claude").plan_mcp(self.paths, load_mcp_servers(self.paths), {"rb-test"})
        fail_res = apply_file_plan(self.paths, plan, yes=True, override_write_bytes=b"{broken json")
        self.assertFalse(fail_res.ok)
        self.assertTrue(fail_res.rolled_back)
        self.assertEqual(self.paths.claude_json.read_bytes(), orig_bytes)

        # Normal sync then restore roundtrip
        ok_res = run_sync(self.paths, targets=["claude"], kind="mcp", yes=True)
        self.assertTrue(ok_res["ok"])
        bk_id = ok_res["results"][0]["backup_id"]
        self.assertIsNotNone(bk_id)

        rest = restore_hub_backup(self.paths, "claude", bk_id, yes=True)
        self.assertTrue(rest["ok"], rest)
        self.assertEqual(self.paths.claude_json.read_bytes(), orig_bytes)

        # Retention cap = 20
        for _ in range(MAX_HUB_BACKUPS + 4):
            create_hub_backup(self.paths, "claude", "mcp", self.paths.claude_json)
        self.assertEqual(len(list_hub_backups(self.paths, "claude")), MAX_HUB_BACKUPS)

    def test_redaction_preserves_uuid_and_env_placeholder_masks_secrets(self) -> None:
        guid = "12345678-1234-1234-1234-123456789abc"
        raw = (
            f"tenant={guid} "
            '"SERVICE_SECRET": "super-secret-value-9999" '
            '"SAFE_TOKEN": "${env:MY_SAFE_TOKEN}" '
            'API_KEY = "sk-abcdefghijklmnop1234"'
        )
        red = redact_hub_text(raw)
        self.assertIn(guid, red)
        self.assertIn("${env:MY_SAFE_TOKEN}", red)
        self.assertNotIn("super-secret-value-9999", red)
        self.assertNotIn("sk-abcdefghijklmnop1234", red)

        diff = redact_hub_diff('--- a/c.json\n+++ b/c.json\n+"CLIENT_SECRET": "my-real-secret-8888"\n+"TOKEN": "${env:T}"\n')
        self.assertNotIn("my-real-secret-8888", diff)
        self.assertIn("${env:T}", diff)

    def test_cli_h01_to_h09_json_contracts_and_errors(self) -> None:
        code, out, _ = self._run_cli(["hub", "init", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        code, out, _ = self._run_cli(["hub", "discover", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["matrix"]), 8)

        # Plaintext secret via CLI returns nonzero + JSON error
        code, out, _ = self._run_cli([
            "hub", "mcp", "add", "--name", "bad", "--command", "node",
            "--env", "MY_SECRET=plaintext-9999", "--json",
        ])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])

        code, out, _ = self._run_cli([
            "hub", "mcp", "add", "--name", "ctx", "--command", "npx",
            "--arg=-y", "--arg", "demo-mcp",
            "--env", "DEMO_TOKEN=${env:DEMO_TOKEN}", "--json",
        ])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        code, out, _ = self._run_cli(["hub", "mcp", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["servers"]), 1)

        code, out, _ = self._run_cli(["hub", "mcp", "toggle", "ctx", "--disable", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["enabled"])
        code, out, _ = self._run_cli(["hub", "mcp", "toggle", "ctx", "--enable", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["enabled"])

        # Copy invalid skill to verify `hub skills check` returns nonzero
        shutil.copytree(FIXTURES / "skills" / "bad-skill", self.paths.hub_skills_dir / "bad-skill")
        code, out, _ = self._run_cli(["hub", "skills", "check", "--json"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

        code, out, _ = self._run_cli(["hub", "skills", "list", "--json"])
        self.assertEqual(code, 0)

        code, out, _ = self._run_cli(["hub", "skills", "link", "bad-skill", "--target", "claude", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        (self.paths.hub_rules_dir / "global.md").write_text("# 全局规则\n保持简洁。\n", encoding="utf-8")
        code, out, _ = self._run_cli(["hub", "rules", "list", "--json"])
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(json.loads(out)["fragments"]), 1)

        code, out, _ = self._run_cli(["hub", "rules", "render", "--target", "claude", "--json"])
        self.assertEqual(code, 0)
        self.assertIn("保持简洁。", json.loads(out)["wrapped_block"])

        code, out, _ = self._run_cli(["hub", "status", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        code, out, _ = self._run_cli(["hub", "diff", "--target", "claude", "--json"])
        self.assertEqual(code, 0)
        self.assertGreater(json.loads(out)["changed_count"], 0)

        code, out, _ = self._run_cli(["hub", "sync", "--target", "claude", "--kind", "mcp", "--yes", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["applied"])

        code, out, _ = self._run_cli(["hub", "restore", "claude", "--list", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["backups"]), 1)

        code, out, _ = self._run_cli(["hub", "restore", "claude", "--dry-run", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["applied"])

        code, out, _ = self._run_cli(["hub", "view", "--json"])
        self.assertEqual(code, 0)
        vdata = json.loads(out)
        self.assertTrue(vdata["ok"])
        self.assertEqual(len(vdata["capabilities"]), 8)
        self.assertIn("env_check", vdata)

        # Verify `skills link --apply --dry-run` does NOT mutate manifest.toml
        shutil.copytree(FIXTURES / "skills" / "sample-skill", self.paths.hub_skills_dir / "sample-skill")
        manifest_before = self.paths.hub_manifest_path.read_text(encoding="utf-8")
        code, out, _ = self._run_cli([
            "hub", "skills", "link", "sample-skill",
            "--target", "claude", "--disable", "--apply", "--dry-run", "--json",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(self.paths.hub_manifest_path.read_text(encoding="utf-8"), manifest_before)

        # Keep an unmanaged skill in claude/skills that MUST never be deleted
        unmanaged = self.paths.claude_skills_dir / "keep-local"
        unmanaged.mkdir(parents=True, exist_ok=True)
        (unmanaged / "SKILL.md").write_text("---\nname: keep-local\ndescription: keep\n---\n", encoding="utf-8")

        # Enable & mirror sync sample-skill to claude, then disable & apply -> removes managed mirror only
        code, out, _ = self._run_cli([
            "hub", "skills", "link", "sample-skill",
            "--target", "claude", "--enable", "--apply", "--skill-mode", "copy", "--yes", "--json",
        ])
        self.assertEqual(code, 0)
        dst_skill = self.paths.claude_skills_dir / "sample-skill"
        self.assertTrue(dst_skill.is_dir())
        code, out, _ = self._run_cli([
            "hub", "skills", "link", "sample-skill",
            "--disable", "--apply", "--yes", "--json",
        ])
        self.assertEqual(code, 0)
        self.assertFalse(dst_skill.exists())
        self.assertTrue(unmanaged.is_dir())

        # `compute_status` / `build_hub_view` must report malformed rules marker as error without crashing
        self.paths.claude_rules_path.write_text(f"# broken\n{HUB_MARKER_START}\norphan\n", encoding="utf-8")
        st_bad = compute_status(self.paths)
        by_t = {r["target"]: r for r in st_bad["targets"]}
        self.assertEqual(by_t["claude"]["rules"], "error")
        self.assertEqual(by_t["codex"]["rules"], "drifted")

        v_bad = build_hub_view(self.paths)
        self.assertTrue(v_bad["ok"])
        self.assertIn("rules_previews", v_bad)
        self.assertTrue({"claude", "codex", "gemini", "workbuddy"} <= set(v_bad["rules_previews"].keys()))

        code, out, _ = self._run_cli(["hub", "mcp", "remove", "ctx", "--json"])
        self.assertEqual(code, 0)

    def test_opencode_adapter_and_mcp_env_check_and_doctor(self) -> None:
        # Prepare synthetic OpenCode config with model, provider, unmanaged local & remote MCPs
        self.paths.opencode_config.parent.mkdir(parents=True, exist_ok=True)
        oc_data = {
            "model": "anthropic/claude-sonnet-4",
            "provider": {"anthropic": {"options": {"baseURL": "https://api.example.invalid"}}},
            "mcp": {
                "local-oc": {
                    "type": "local",
                    "command": ["npx", "-y", "@demo/oc-mcp"],
                    "environment": {"OC_API_TOKEN": "sk-plaintext-oc-secret-99999"},
                    "enabled": True,
                },
                "remote-oc": {
                    "type": "remote",
                    "url": "https://mcp.example.invalid/sse",
                    "enabled": False,
                },
            },
        }
        self.paths.opencode_config.write_text(json.dumps(oc_data, indent=2), encoding="utf-8")

        init_hub(self.paths)
        imp = run_discover(self.paths, targets=["opencode"], kind="mcp", do_import=True, yes=True)
        self.assertTrue(imp["ok"])
        srvs = {s.name: s for s in load_mcp_servers(self.paths)}
        self.assertIn("local-oc", srvs)
        self.assertEqual(srvs["local-oc"].command, "npx")
        self.assertEqual(srvs["local-oc"].args, ["-y", "@demo/oc-mcp"])
        self.assertEqual(srvs["local-oc"].env["OC_API_TOKEN"], "${env:OC_API_TOKEN}")
        self.assertIn("remote-oc", srvs)
        self.assertEqual(srvs["remote-oc"].transport, "http")
        self.assertFalse(srvs["remote-oc"].enabled)

        # Add a Hub MCP referencing an env var and verify sync preserves model/provider
        add_mcp_server(
            self.paths,
            McpServerSpec(
                name="hub-oc",
                transport="stdio",
                command="python",
                args=["-m", "hub_oc"],
                env={"HUB_DEMO_SECRET": "${env:HUB_DEMO_SECRET}"},
            ),
        )
        res = run_sync(self.paths, targets=["opencode"], kind="mcp", yes=True)
        self.assertTrue(res["ok"], res)
        after = json.loads(self.paths.opencode_config.read_text(encoding="utf-8"))
        self.assertEqual(after["model"], "anthropic/claude-sonnet-4")
        self.assertIn("provider", after)
        self.assertEqual(after["mcp"]["hub-oc"]["type"], "local")
        self.assertEqual(after["mcp"]["hub-oc"]["command"], ["python", "-m", "hub_oc"])
        self.assertEqual(after["mcp"]["hub-oc"]["environment"]["HUB_DEMO_SECRET"], "${env:HUB_DEMO_SECRET}")

        # Env check: missing first, then present (value MUST NEVER appear in output)
        secret_val = "TOP-SECRET-VALUE-DO-NOT-LEAK-777"
        chk_missing = check_mcp_env_vars(self.paths, environ={})
        self.assertFalse(chk_missing["ok"])
        self.assertIn("HUB_DEMO_SECRET", chk_missing["missing"])
        chk_ok = check_mcp_env_vars(
            self.paths,
            environ={"OC_API_TOKEN": secret_val, "HUB_DEMO_SECRET": secret_val},
        )
        self.assertTrue(chk_ok["ok"])
        self.assertNotIn(secret_val, json.dumps(chk_ok, ensure_ascii=False))

        # CLI `hub env-check` & doctor warning when missing
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HUB_DEMO_SECRET", None)
            os.environ.pop("OC_API_TOKEN", None)
            code, out, _ = self._run_cli(["hub", "env-check", "--json"])
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(out)["ok"])
            doc = run_doctor(self.paths)
            self.assertIn("hub_env", doc)
            self.assertTrue(any("HUB_DEMO_SECRET" in w for w in doc["warnings"]))

    def test_hub_webui_view_hygiene_and_manifest_validation(self) -> None:
        hub_js = ROOT / "webui" / "views" / "hub.js"
        self.assertTrue(hub_js.is_file())
        text = hub_js.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("outerHTML", text)
        self.assertNotIn("document.write", text)
        self.assertIsNone(re.search(r"https?://", text))
        self.assertIn("ResizeObserver", text)
        self.assertIn('"theme"', text)
        for cmd_id in ("hub-init", "hub-discover-import", "hub-sync", "hub-mcp-add", "hub-mcp-toggle", "hub-mcp-remove", "hub-skills-link", "hub-restore"):
            self.assertIn(cmd_id, text)

        wadehub_src = ROOT.parents[1] / "src"
        if wadehub_src.is_dir():
            sys.path.insert(0, str(wadehub_src))
            from wadehub.manifest import load_manifest_file

            manifest, errs = load_manifest_file(ROOT / "web_manifest.json")
            self.assertIsNotNone(manifest, f"Manifest errors: {errs}")
            self.assertEqual(errs, [])
            group_ids = [g["id"] for g in manifest["groups"]]
            self.assertIn("control-plane", group_ids)


if __name__ == "__main__":
    unittest.main()
