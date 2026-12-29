"""Tests for the Agent-centric refactor: registry, gemini/opencode adapters, BOM preservation,
key auto-discovery, `--api-key` secret prefix stripping, model auto-sync, and custom model CRUD.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from aicli.cli import main as cli_main
from aicli.keys import add_profile, discover_keys, key_fingerprint, list_profiles, update_profile
from aicli.models_sync import add_custom_model, remove_custom_model, sync_and_add_models
from aicli.paths import get_paths
from aicli.providers import load_catalog, validate_endpoint, validate_preset
from aicli.secrets import SecretStore, strip_secret_transport_prefix
from aicli.specs import AGENT_SPECS, TOOLS, USAGE_TOOLS, build_write_plan, extract_importable_secrets, read_status
from aicli.writer import apply_write_plan


class _FakeResp:
    def __init__(self, body: dict, status: int = 200) -> None:
        self._bytes = json.dumps(body).encode("utf-8")
        self.status = status
        self.code = status

    def read(self, _n: int = -1) -> bytes:
        return self._bytes

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class TestRefactorAgentsAndSync(unittest.TestCase):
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

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_agent_registry_and_catalog_guardrails(self) -> None:
        self.assertEqual(TOOLS, ("claude", "codex", "kimi", "gemini", "opencode", "copilot", "dsh"))
        self.assertEqual(USAGE_TOOLS, ("claude", "codex", "kimi"))
        self.assertEqual(set(AGENT_SPECS.keys()), set(TOOLS))
        self.assertIsNone(self.paths.sessions_for("gemini"))
        self.assertIsNone(self.paths.sessions_for("opencode"))
        self.assertIsNone(self.paths.sessions_for("copilot"))
        self.assertIsNone(self.paths.sessions_for("dsh"))

        providers, presets = load_catalog(self.paths.config_path)
        for tool in TOOLS:
            for pname, pspec in presets[tool].items():
                errs = validate_preset(pspec, providers.get(pspec.provider))
                self.assertEqual(errs, [], f"{tool}/{pname}: {errs}")

        # OpenCode Coding Plan guardrail rejects /api/v3 and /api/coding (requires /api/coding/v3)
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/v3", tool="opencode", provider=providers["volc"]))
        self.assertTrue(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding", tool="opencode", provider=providers["volc"]))
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="opencode", provider=providers["volc"]), [])

    def test_gemini_adapter_roundtrip_and_official_clears_base_url(self) -> None:
        env_path = self.paths.gemini_env
        env_path.parent.mkdir(parents=True, exist_ok=True)
        env_path.write_text(
            "# keep comment\nCUSTOM_FLAG=hello\nGOOGLE_GEMINI_BASE_URL=https://custom.example.com/v1\nGEMINI_API_KEY=AIzaOldSecretKey9999\n",
            encoding="utf-8",
        )
        store = SecretStore(self.paths.secrets_path)
        store.set("gemini_api_key", "AIzaNewSecretKey1234")
        providers, presets = load_catalog(self.paths.config_path)

        imported = extract_importable_secrets("gemini", env_path, providers)
        self.assertEqual(imported, [("gemini_api_key", "AIzaOldSecretKey9999")])

        plan = build_write_plan("gemini", env_path, presets["gemini"]["gemini-2.5-pro"], providers["google_gemini"], providers, store)
        res = apply_write_plan(self.paths, plan, yes=True)
        self.assertTrue(res.ok, res.errors)
        self.assertNotIn("AIzaNewSecretKey1234", res.diff)
        self.assertNotIn("AIzaOldSecretKey9999", res.diff)

        content = env_path.read_text(encoding="utf-8")
        self.assertIn("# keep comment", content)
        self.assertIn("CUSTOM_FLAG=hello", content)
        self.assertNotIn("GOOGLE_GEMINI_BASE_URL", content)
        self.assertIn("GEMINI_MODEL=gemini-2.5-pro", content)

        st = read_status("gemini", env_path, providers)
        self.assertTrue(st.exists and st.parseable)
        self.assertEqual(st.primary_model, "gemini-2.5-pro")
        self.assertEqual(st.secret_masked, "****1234")

    def test_opencode_adapter_roundtrip_and_preserves_other_providers(self) -> None:
        oc_path = self.paths.opencode_config
        oc_path.parent.mkdir(parents=True, exist_ok=True)
        oc_path.write_text(
            json.dumps({
                "theme": "dark",
                "provider": {
                    "other": {"options": {"baseURL": "https://other.example.com/v1", "apiKey": "sk-other-key-8888"}},
                },
            }),
            encoding="utf-8",
        )
        store = SecretStore(self.paths.secrets_path)
        store.set("volc_ark", "ark-secret-value-5678")
        providers, presets = load_catalog(self.paths.config_path)

        plan = build_write_plan("opencode", oc_path, presets["opencode"]["volc-glm-5.3"], providers["volc"], providers, store)
        res = apply_write_plan(self.paths, plan, yes=True)
        self.assertTrue(res.ok, res.errors)
        self.assertNotIn("ark-secret-value-5678", res.diff)
        self.assertNotIn("sk-other-key-8888", res.diff)

        parsed = json.loads(oc_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["theme"], "dark")
        self.assertEqual(parsed["model"], "volc/glm-5.3")
        self.assertIn("other", parsed["provider"])
        self.assertEqual(parsed["provider"]["volc"]["options"]["baseURL"], "https://ark.cn-beijing.volces.com/api/coding/v3")

        st = read_status("opencode", oc_path, providers)
        self.assertEqual(st.primary_model, "glm-5.3")
        self.assertEqual(st.secret_masked, "****5678")

    def test_codex_and_kimi_preserve_utf8_bom(self) -> None:
        store = SecretStore(self.paths.secrets_path)
        store.set("volc_ark", "ark-bom-test-key-4321")
        providers, presets = load_catalog(self.paths.config_path)

        codex_path = self.paths.codex_config
        codex_path.parent.mkdir(parents=True, exist_ok=True)
        codex_path.write_bytes(b'\xef\xbb\xbfmodel = "old"\n')
        plan_c = build_write_plan("codex", codex_path, presets["codex"]["volc-glm-5.3"], providers["volc"], providers, store)
        res_c = apply_write_plan(self.paths, plan_c, yes=True)
        self.assertTrue(res_c.ok, res_c.errors)
        self.assertTrue(codex_path.read_bytes().startswith(b"\xef\xbb\xbf"))

        kimi_path = self.paths.kimi_config
        kimi_path.parent.mkdir(parents=True, exist_ok=True)
        kimi_path.write_bytes(b'\xef\xbb\xbfdefault_model = "old"\n')
        plan_k = build_write_plan("kimi", kimi_path, presets["kimi"]["volc-glm-5.3"], providers["volc"], providers, store)
        res_k = apply_write_plan(self.paths, plan_k, yes=True)
        self.assertTrue(res_k.ok, res_k.errors)
        self.assertTrue(kimi_path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_key_add_update_secret_prefix_and_use_resolves_profile_secret(self) -> None:
        self.assertEqual(strip_secret_transport_prefix("  secret=sk-abc1234567890  "), "sk-abc1234567890")
        raw_secret = "sk-my-profile-only-key-7788"
        code, out, _ = self._run_cli([
            "keys", "add",
            "--tool", "claude",
            "--provider", "deepseek",
            "--alias", "DS Profile Only",
            "--api-key", f"secret={raw_secret}",
            "--json",
        ])
        self.assertEqual(code, 0)
        self.assertNotIn(raw_secret, out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["secret_masked"], "****7788")
        pid = data["profile"]["id"]

        # Switching models directly via `aicli use` should resolve the key from keys.json!
        code, out, _ = self._run_cli(["use", "claude", "ds-flash-1m", "--yes", "--json"])
        self.assertEqual(code, 0, out)
        self.assertNotIn(raw_secret, out)
        cfg = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(cfg["env"]["ANTHROPIC_AUTH_TOKEN"], raw_secret)

        # Updating preset & secret via `keys update`
        new_secret = "sk-updated-secret-9900"
        code, out, _ = self._run_cli([
            "keys", "update", pid,
            "--preset", "ds-pro-1m",
            "--api-key", f"secret={new_secret}",
            "--json",
        ])
        self.assertEqual(code, 0, out)
        self.assertNotIn(new_secret, out)
        listed = list_profiles(self.paths, tool="claude")
        prof = listed["profiles"][0]
        self.assertEqual(prof["preset"], "ds-pro-1m")
        self.assertEqual(prof["secret_masked"], "****9900")

    def test_discover_keys_from_config_and_env(self) -> None:
        self.paths.gemini_env.parent.mkdir(parents=True, exist_ok=True)
        self.paths.gemini_env.write_text("GEMINI_API_KEY=AIzaGeminiConfigKey1122\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-deepseek-env-key-3344"}, clear=False):
            preview = discover_keys(self.paths, dry_run=True, legacy_scripts={})
            self.assertTrue(preview["ok"])
            self.assertFalse(preview["applied"])
            gemini_items = [i for i in preview["items"] if "gemini" in i["tools_found"] and i["provider"] == "google_gemini"]
            self.assertTrue(gemini_items)
            # Global dedupe by physical key value: one deepseek env key found in multiple tools imports ONCE.
            ds_fp = key_fingerprint("sk-deepseek-env-key-3344")
            ds_items = [i for i in preview["items"] if i["key_fingerprint"] == ds_fp]
            self.assertEqual(len(ds_items), 1)
            # deepseek env key maps to any Agent offering a deepseek preset (claude/codex/kimi/opencode)
            self.assertTrue({"claude", "codex", "kimi", "opencode"}.issubset(set(ds_items[0]["tools_found"])))

            applied = discover_keys(self.paths, yes=True, legacy_scripts={})
            self.assertTrue(applied["applied"])
            self.assertGreaterEqual(applied["imported"], 2)
            listed = list_profiles(self.paths)
            ds_profiles = [p for p in listed["profiles"] if p["key_fingerprint"] == ds_fp]
            self.assertEqual(len(ds_profiles), 1)
            self.assertEqual(set(ds_profiles[0]["usage_tools"]), set(ds_items[0]["tools_found"]))

            # Re-running skips existing keys
            again = discover_keys(self.paths, yes=True, legacy_scripts={})
            self.assertEqual(again["imported"], 0)

    def test_models_sync_apply_and_custom_model_crud(self) -> None:
        add_profile(
            self.paths,
            alias="DS Test",
            tool="claude",
            provider_id="deepseek",
            api_key="sk-models-sync-test-5566",
        )

        def fake_opener(req, timeout=10.0):
            url = req.full_url
            if "api.deepseek.com" in url:
                return _FakeResp({"data": [
                    {"id": "deepseek-flash"},
                    {"id": "deepseek-reasoner-v5"},
                    {"id": "text-embedding-3-small"},
                ]})
            return _FakeResp({"data": []})

        preview = sync_and_add_models(self.paths, tool="claude", provider_filter="deepseek", apply=True, dry_run=True, opener=fake_opener)
        self.assertFalse(preview["applied"])
        added_models = [a["model"] for a in preview["added"]]
        self.assertIn("deepseek-reasoner-v5", added_models)
        self.assertNotIn("text-embedding-3-small", added_models)
        self.assertNotIn("deepseek-flash", added_models)  # already exists in built-in presets

        applied = sync_and_add_models(self.paths, tool="claude", provider_filter="deepseek", apply=True, yes=True, opener=fake_opener)
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["added_count"], 1)
        cfg = tomllib.loads(self.paths.config_path.read_text(encoding="utf-8"))
        self.assertIn("deepseek-reasoner-v5", cfg["presets"]["claude"])

        # Manual custom model add & remove
        res_add = add_custom_model(self.paths, tool="opencode", provider_id="deepseek", model="deepseek-coder-x", name="ds-coder-x")
        self.assertTrue(res_add["ok"])
        with self.assertRaises(ValueError):
            remove_custom_model(self.paths, tool="opencode", name="ds-v4-pro")  # built-in protected
        res_rm = remove_custom_model(self.paths, tool="opencode", name="ds-coder-x")
        self.assertTrue(res_rm["removed"])


if __name__ == "__main__":
    unittest.main()
