"""Tests for Copilot CLI BYOK, DeepSeek Harness (dsh), VS Code & Visual Studio Hub targets,
and ContextPack `.github/copilot-instructions.md` injection/rollback.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aicli.hub.discover import run_discover
from aicli.hub.models import McpServerSpec
from aicli.hub.store import init_hub, load_mcp_servers, save_mcp_servers
from aicli.hub.syncer import restore_hub_backup, run_sync
from aicli.hub.targets import HUB_TARGETS
from aicli.pack.injector import inject_context_pack, restore_pack_backup
from aicli.pack.models import PACK_TARGETS, TARGET_FILENAMES
from aicli.paths import get_paths
from aicli.providers import PresetSpec, load_catalog, validate_endpoint
from aicli.secrets import SecretStore
from aicli.specs import (
    build_write_plan,
    extract_importable_secrets,
    extract_probe_target,
    read_status,
)
from aicli.specs.base import CompanionWrite
from aicli.writer import apply_write_plan
from aicli.yaml_edit import YamlRaw, dump_yaml, extract_header_comments, parse_yaml

SAMPLE_CORDIS_PATCH = """# Your patch layer for this dsh profile, applied after every bundle layer:
# a top-level YAML array of loader patch entries.
- id: agent-default-model
  name: "@deepseek-ai/dsh-agent-default-model"
  config:
    provider: deepseek-account
    model: deepseek-flash
    reasoningEffort: high
- id: ui-settings-account
  name: "@deepseek-ai/dsh-client-ui-settings-account"
  config:
    version: 1
    step: done
    developerTools: true
- id: mcp-existing
  name: "@deepseek-ai/dsh-mcp-client"
  config:
    serverName: existing
    transport: stdio
    command: npx
    args:
      - "-y"
      - "demo-mcp"
    env:
      DEMO_TOKEN: !!js process.env.DEMO_TOKEN
"""

SAMPLE_DSH_CREDENTIALS = """version: 1
records:
  deepseek-account-platform/default:
    kind: grant
    payload:
      version: 1
      token: acct-secret-tok-1234
      issuer: https://platform.deepseek.com
  client-connection/browser-session:
    kind: grant
    payload:
      version: 1
      secret: browser-sess-5678
"""


class TestCopilotDshAndIdeTargets(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "AICLI_HOME": str(base / "home"),
                "AICLI_APPDATA_DIR": str(base / "appdata"),
                "AICLI_LOCALAPPDATA_DIR": str(base / "local"),
            },
            clear=False,
        )
        self._env_patch.start()
        self.paths = get_paths()
        self.paths.home.mkdir(parents=True, exist_ok=True)
        self.paths.appdata_dir.mkdir(parents=True, exist_ok=True)
        self.paths.localappdata_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_yaml_edit_roundtrip_with_headers_and_js_raw(self) -> None:
        headers = extract_header_comments(SAMPLE_CORDIS_PATCH)
        self.assertEqual(len(headers), 2)
        parsed = parse_yaml(SAMPLE_CORDIS_PATCH)
        self.assertIsInstance(parsed, list)
        self.assertEqual(len(parsed), 3)
        self.assertEqual(parsed[2]["config"]["env"]["DEMO_TOKEN"], YamlRaw("!!js process.env.DEMO_TOKEN"))

        dumped = dump_yaml(parsed, header_comments=headers)
        self.assertIn("!!js process.env.DEMO_TOKEN", dumped)
        self.assertNotIn('"!!js process.env.DEMO_TOKEN"', dumped)
        self.assertEqual(parse_yaml(dumped), parsed)

        creds = parse_yaml(SAMPLE_DSH_CREDENTIALS)
        dumped_creds = dump_yaml(creds)
        self.assertEqual(parse_yaml(dumped_creds), creds)

    def test_copilot_byok_adapter_roundtrip_guardrails_and_reset(self) -> None:
        cfg = self.paths.copilot_providers_path
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps(
                {
                    "customFlag": "keep-me",
                    "providers": [
                        {
                            "name": "other-prov",
                            "type": "openai",
                            "wireApi": "completions",
                            "baseUrl": "https://other.example.com/v1",
                            "apiKey": "sk-other-key-8888",
                        }
                    ],
                    "models": [
                        {
                            "id": "other-model",
                            "provider": "other-prov",
                            "modelId": "other-model",
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        store = SecretStore(self.paths.secrets_path)
        store.set("deepseek_native", "sk-ds-copilot-4321")
        providers, presets = load_catalog(self.paths.config_path)

        # Coding plan guardrail rejects /api/v3 and /api/coding
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/v3", tool="copilot", provider=providers["volc"]))
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding", tool="copilot", provider=providers["volc"]))
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="copilot", provider=providers["volc"]), [])

        # Import secrets
        imported = extract_importable_secrets("copilot", cfg, providers)
        self.assertEqual(imported, [("copilot_other-prov", "sk-other-key-8888")])

        # Switch to ds-v4-flash
        plan = build_write_plan("copilot", cfg, presets["copilot"]["ds-v4-flash"], providers["deepseek"], providers, store)
        res = apply_write_plan(self.paths, plan, yes=True)
        self.assertTrue(res.ok, res.errors)
        self.assertNotIn("sk-ds-copilot-4321", res.diff)
        self.assertNotIn("sk-other-key-8888", res.diff)

        data = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(data["customFlag"], "keep-me")
        self.assertEqual(data["models"][0]["provider"], "deepseek")
        self.assertEqual(data["models"][0]["modelId"], "deepseek-v4-flash")
        self.assertEqual(len(data["providers"]), 2)

        st = read_status("copilot", cfg, providers)
        self.assertTrue(st.exists)
        self.assertEqual(st.primary_model, "deepseek-v4-flash")
        self.assertEqual(st.secret_masked, "****4321")

        probe = extract_probe_target("copilot", cfg, providers, store)
        self.assertEqual(probe["base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(probe["api_key"], "sk-ds-copilot-4321")

        # Reset clears providers/models while preserving unrelated top-level keys
        reset_preset = PresetSpec(tool="copilot", name="official", provider="official", model="official", clear_env=True)
        rplan = build_write_plan("copilot", cfg, reset_preset, None, providers, store)
        rres = apply_write_plan(self.paths, rplan, yes=True)
        self.assertTrue(rres.ok, rres.errors)
        after_reset = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(after_reset["providers"], [])
        self.assertEqual(after_reset["models"], [])
        self.assertEqual(after_reset["customFlag"], "keep-me")

    def test_dsh_adapter_companion_credentials_rotation_rollback_and_reset(self) -> None:
        cfg = self.paths.dsh_config
        creds = self.paths.dsh_credentials
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(SAMPLE_CORDIS_PATCH, encoding="utf-8")
        creds.write_text(SAMPLE_DSH_CREDENTIALS, encoding="utf-8")

        store = SecretStore(self.paths.secrets_path)
        store.set("deepseek_native", "sk-dsh-first-1111")
        providers, presets = load_catalog(self.paths.config_path)

        # Official account status
        st0 = read_status("dsh", cfg, providers)
        self.assertTrue(st0.exists)
        self.assertEqual(st0.provider, "DeepSeek 官方账号（登录）")
        self.assertEqual(st0.primary_model, "deepseek-flash")
        self.assertEqual(st0.secret_masked, "****1234")

        # Guardrail check
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/v3", tool="dsh", provider=providers["volc"]))
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding", tool="dsh", provider=providers["volc"]))
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="dsh", provider=providers["volc"]), [])

        # Official login probe skips cleanly (empty base_url)
        probe0 = extract_probe_target("dsh", cfg, providers, store)
        self.assertEqual(probe0["base_url"], "")

        # Do NOT import internal records grants
        self.assertEqual(extract_importable_secrets("dsh", cfg, providers), [])

        # Apply custom provider -> updates cordis.patch.yml AND companion .credentials.yaml refs
        plan = build_write_plan("dsh", cfg, presets["dsh"]["ds-v4-flash"], providers["deepseek"], providers, store)
        res = apply_write_plan(self.paths, plan, yes=True)
        self.assertTrue(res.ok, res.errors)
        self.assertNotIn("sk-dsh-first-1111", res.diff)
        self.assertNotIn("acct-secret-tok-1234", res.diff)

        parsed_creds = parse_yaml(creds.read_text(encoding="utf-8"))
        self.assertEqual(parsed_creds["refs"]["DEEPSEEK_API_KEY"], "sk-dsh-first-1111")
        self.assertEqual(parsed_creds["records"]["deepseek-account-platform/default"]["payload"]["token"], "acct-secret-tok-1234")
        self.assertEqual(parsed_creds["records"]["client-connection/browser-session"]["payload"]["secret"], "browser-sess-5678")

        # Header comments & ui-settings-account & mcp-existing preserved
        patch_txt = cfg.read_text(encoding="utf-8")
        self.assertTrue(patch_txt.startswith("# Your patch layer"))
        self.assertIn("!!js process.env.DEMO_TOKEN", patch_txt)
        parsed_patch = parse_yaml(patch_txt)
        ids = [e["id"] for e in parsed_patch]
        self.assertIn("ui-settings-account", ids)
        self.assertIn("mcp-existing", ids)

        # Now extract_importable_secrets returns ONLY refs
        self.assertEqual(extract_importable_secrets("dsh", cfg, providers), [("deepseek_native", "sk-dsh-first-1111")])

        # Key rotation: ONLY .credentials.yaml changes -> still detected & applied!
        store.set("deepseek_native", "sk-dsh-second-2222")
        plan2 = build_write_plan("dsh", cfg, presets["dsh"]["ds-v4-flash"], providers["deepseek"], providers, store)
        res2 = apply_write_plan(self.paths, plan2, yes=True)
        self.assertTrue(res2.ok, res2.errors)
        self.assertTrue(res2.changed)
        self.assertTrue(res2.applied)
        self.assertEqual(parse_yaml(creds.read_text(encoding="utf-8"))["refs"]["DEEPSEEK_API_KEY"], "sk-dsh-second-2222")

        # Companion verify failure rolls back BOTH primary and companion
        orig_cfg_bytes = cfg.read_bytes()
        orig_creds_bytes = creds.read_bytes()
        bad_plan = build_write_plan("dsh", cfg, presets["dsh"]["ds-v4-pro"], providers["deepseek"], providers, store)
        bad_plan.companion_writes = [
            CompanionWrite(
                path=creds,
                original_bytes=orig_creds_bytes,
                new_bytes=creds.read_bytes().replace(b"sk-dsh-second-2222", b"sk-dsh-bad-9999"),
                verify_fn=lambda _rb: ["模拟伴随文件校验失败"],
            )
        ]
        bad_res = apply_write_plan(self.paths, bad_plan, yes=True)
        self.assertFalse(bad_res.ok)
        self.assertTrue(bad_res.rolled_back)
        self.assertEqual(cfg.read_bytes(), orig_cfg_bytes)
        self.assertEqual(creds.read_bytes(), orig_creds_bytes)

        # Reset returns agent-default-model to deepseek-account without touching .credentials.yaml
        reset_preset = PresetSpec(tool="dsh", name="official", provider="official", model="official", clear_env=True)
        rplan = build_write_plan("dsh", cfg, reset_preset, None, providers, store)
        rres = apply_write_plan(self.paths, rplan, yes=True)
        self.assertTrue(rres.ok, rres.errors)
        self.assertEqual(creds.read_bytes(), orig_creds_bytes)
        st_after = read_status("dsh", cfg, providers)
        self.assertEqual(st_after.provider, "DeepSeek 官方账号（登录）")

    def test_hub_copilot_dsh_vscode_visualstudio_and_isolation(self) -> None:
        self.assertIn("dsh", HUB_TARGETS)
        self.assertIn("vscode", HUB_TARGETS)
        self.assertIn("visualstudio", HUB_TARGETS)

        init_hub(self.paths)
        # Prepare a skill & rule fragment in Hub
        skill_dir = self.paths.hub_skills_dir / "demo-skill"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo skill\n---\n\nHello\n", encoding="utf-8")
        (self.paths.hub_rules_dir / "base.md").write_text("# Shared Rule\nKeep tests green.\n", encoding="utf-8")

        # Prepare target files
        self.paths.copilot_mcp_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.copilot_mcp_path.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        self.paths.copilot_rules_path.write_text("# Personal Copilot Rules\n", encoding="utf-8")

        self.paths.dsh_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.dsh_config.write_text(SAMPLE_CORDIS_PATCH, encoding="utf-8")

        self.paths.vscode_mcp_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.vscode_mcp_path.write_text(
            json.dumps(
                {
                    "servers": {
                        "gallery.keep/tool": {"type": "stdio", "command": "npx", "args": ["keep-tool"]},
                    },
                    "inputs": [{"id": "tok", "type": "promptString"}],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.paths.visualstudio_mcp_path.write_text(json.dumps({"servers": {}}, indent=2), encoding="utf-8")

        # Discover DSH MCP with !!js process.env.DEMO_TOKEN -> ${env:DEMO_TOKEN}
        imp = run_discover(self.paths, targets=["dsh"], kind="mcp", do_import=True, yes=True)
        self.assertTrue(imp["ok"])
        disc = run_discover(self.paths, targets=["copilot", "dsh", "vscode", "visualstudio"])
        by_t = {r["target"]: r for r in disc["matrix"]}
        self.assertEqual(by_t["copilot"]["skills_status"], "missing")
        self.assertEqual(by_t["copilot"]["rules_status"], "present")
        self.assertEqual(by_t["dsh"]["mcp_count"], 1)
        self.assertEqual(by_t["vscode"]["mcp_count"], 1)
        self.assertEqual(by_t["visualstudio"]["mcp_count"], 0)

        # Append an unmanaged DSH MCP entry after import to confirm non-managed preservation on sync
        self.paths.dsh_config.write_text(
            self.paths.dsh_config.read_text(encoding="utf-8")
            + (
                "- id: mcp-unmanaged\n"
                '  name: "@deepseek-ai/dsh-mcp-client"\n'
                "  config:\n"
                "    serverName: unmanaged\n"
                "    transport: stdio\n"
                "    command: npx\n"
                '    args: ["-y", "keep-me-mcp"]\n'
            ),
            encoding="utf-8",
        )

        # Keep imported `existing` and add a managed `hub-mem` MCP server
        servers = load_mcp_servers(self.paths)
        servers.append(
            McpServerSpec(
                name="hub-mem",
                transport="stdio",
                command="aicli-mcp.cmd",
                args=[],
                env={"API_TOKEN": "${env:MY_HUB_TOKEN}"},
                enabled=True,
            )
        )
        save_mcp_servers(self.paths, servers)
        sres = run_sync(self.paths, targets=["copilot", "dsh", "vscode", "visualstudio"], yes=True)
        self.assertTrue(sres["ok"], sres.get("errors"))

        # Verify Copilot MCP + Skills + Rules
        cop_mcp = json.loads(self.paths.copilot_mcp_path.read_text(encoding="utf-8"))
        self.assertEqual(cop_mcp["mcpServers"]["hub-mem"]["type"], "local")
        self.assertEqual(cop_mcp["mcpServers"]["hub-mem"]["tools"], ["*"])
        self.assertTrue((self.paths.copilot_skills_dir / "demo-skill" / "SKILL.md").is_file())
        cop_rules = self.paths.copilot_rules_path.read_text(encoding="utf-8")
        self.assertIn("# Personal Copilot Rules", cop_rules)
        self.assertIn("<!-- aicli:hub:start -->", cop_rules)

        # Restore Copilot rules
        rr = restore_hub_backup(self.paths, "copilot", kind="rules", yes=True)
        self.assertTrue(rr["ok"], rr.get("errors"))
        self.assertNotIn("<!-- aicli:hub:start -->", self.paths.copilot_rules_path.read_text(encoding="utf-8"))

        # Verify DSH MCP preserves agent-default-model, ui-settings-account, mcp-existing, mcp-unmanaged, and converts ${env:...} -> !!js
        dsh_txt = self.paths.dsh_config.read_text(encoding="utf-8")
        self.assertIn("!!js process.env.MY_HUB_TOKEN", dsh_txt)
        self.assertIn("!!js process.env.DEMO_TOKEN", dsh_txt)
        dsh_parsed = parse_yaml(dsh_txt)
        dsh_ids = [e["id"] for e in dsh_parsed]
        self.assertIn("agent-default-model", dsh_ids)
        self.assertIn("ui-settings-account", dsh_ids)
        self.assertIn("mcp-existing", dsh_ids)
        self.assertIn("mcp-unmanaged", dsh_ids)
        self.assertIn("mcp-hub-mem", dsh_ids)

        # Verify VS Code & Visual Studio preserve inputs/unmanaged servers
        vsc = json.loads(self.paths.vscode_mcp_path.read_text(encoding="utf-8"))
        self.assertIn("gallery.keep/tool", vsc["servers"])
        self.assertIn("hub-mem", vsc["servers"])
        self.assertEqual(vsc["inputs"], [{"id": "tok", "type": "promptString"}])
        vs = json.loads(self.paths.visualstudio_mcp_path.read_text(encoding="utf-8"))
        self.assertIn("hub-mem", vs["servers"])

        # Redline check: hub/ and yaml_edit.py must never import secrets/keys/creds/usage.store
        forbidden = {"secrets", "keys", "creds", "store"}
        check_files = list((SRC / "aicli" / "hub").rglob("*.py")) + [SRC / "aicli" / "yaml_edit.py"]
        for py in check_files:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    parts = set(node.module.split("."))
                    if node.module.endswith("usage.store") or (node.level >= 1 and parts & {"secrets", "keys", "creds"}):
                        self.fail(f"Forbidden import in {py}: {node.module}")
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.endswith(("aicli.secrets", "aicli.keys", "aicli.creds", "aicli.usage.store")):
                            self.fail(f"Forbidden import in {py}: {alias.name}")
        self.assertTrue(forbidden)

    def test_pack_inject_and_restore_copilot_instructions(self) -> None:
        self.assertIn("copilot", PACK_TARGETS)
        self.assertEqual(TARGET_FILENAMES["copilot"], ".github/copilot-instructions.md")

        repo = Path(self._tmp.name) / "demo-repo"
        repo.mkdir(parents=True, exist_ok=True)
        (repo / "app.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")

        inj = inject_context_pack(self.paths, repo, targets=["copilot"], budget=4000, create=True, yes=True)
        self.assertTrue(inj["ok"], inj.get("errors"))
        target_file = repo / ".github" / "copilot-instructions.md"
        self.assertTrue(target_file.is_file())
        content1 = target_file.read_text(encoding="utf-8")
        self.assertIn("<!-- aicli:context-pack:start -->", content1)

        # Prepend manual note and re-inject: outside bytes must stay identical
        manual = "# Hand-written Copilot Rules\r\nKeep clean.\r\n\r\n"
        target_file.write_bytes(manual.encode("utf-8") + content1.encode("utf-8"))
        inj2 = inject_context_pack(self.paths, repo, targets=["copilot"], budget=4000, task="hello", yes=True)
        self.assertTrue(inj2["ok"], inj2.get("errors"))
        after2 = target_file.read_bytes()
        self.assertTrue(after2.startswith(manual.encode("utf-8")))

        # Restore backup
        rst = restore_pack_backup(self.paths, repo, "copilot", yes=True)
        self.assertTrue(rst["ok"], rst.get("errors"))

    def test_manifest_and_pack_js_hygiene(self) -> None:
        pack_js = ROOT / "webui" / "views" / "pack.js"
        txt = pack_js.read_text(encoding="utf-8")
        self.assertIn(".github/copilot-instructions.md", txt)
        self.assertIsNone(re.search(r"https?://", txt))

        wadehub_src = ROOT.parents[1] / "src"
        if wadehub_src.is_dir():
            sys.path.insert(0, str(wadehub_src))
            from wadehub.manifest import load_manifest_file

            manifest, errs = load_manifest_file(ROOT / "web_manifest.json")
            self.assertIsNotNone(manifest, f"Manifest errors: {errs}")
            self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
