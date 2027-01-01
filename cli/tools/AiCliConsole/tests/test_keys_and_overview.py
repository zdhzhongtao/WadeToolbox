"""Tests for multi-key profiles, aliases, auto-switch, legacy import, antdigital presets and overview."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.cli import main
from aicli.keys import (
    KeysError,
    add_profile,
    auto_switch,
    delete_profile,
    import_legacy_keys,
    list_profiles,
    set_profile_secret,
    update_profile,
    use_profile,
)
from aicli.overview import build_overview
from aicli.paths import get_paths
from aicli.probe import ProbeResult
from aicli.providers import load_catalog, validate_claude_1m_consistency, validate_preset
from aicli.secrets import SecretStore, is_dpapi_available
from aicli.specs import claude, codex, kimi
from aicli.usage import UsageEvent
from aicli.usage.store import UsageStore


def _probe(tool: str, ok: bool, status: int | None = 200, auth_ok: bool | None = True, model_found: bool | None = True) -> ProbeResult:
    return ProbeResult(
        tool=tool,
        provider="x",
        endpoint_url="https://example.invalid/models",
        model="m",
        ok=ok,
        status_code=status,
        latency_ms=5,
        auth_ok=auth_ok,
        model_found=model_found,
        model_count=2 if model_found is not None else None,
        conclusion="ok" if ok else "failed",
    )


class _IsolatedEnv(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR", "ARK_API_KEY")
        }
        os.environ["AICLI_HOME"] = str(self.root / "home")
        os.environ["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        os.environ["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        os.environ.pop("ARK_API_KEY", None)
        self.paths = get_paths()
        self.paths.claude_settings.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_settings.json", self.paths.claude_settings)
        self.paths.codex_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_config.toml", self.paths.codex_config)
        self.paths.kimi_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_config.toml", self.paths.kimi_config)
        self.providers, self.presets = load_catalog()

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = main(argv)
        return code, out_buf.getvalue(), err_buf.getvalue()


class TestAntdigitalProvider(unittest.TestCase):
    def test_antdigital_presets_pass_guardrails(self) -> None:
        providers, presets = load_catalog()
        ant = providers["antdigital"]
        self.assertTrue(ant.native_1m)
        self.assertEqual(ant.compact_window_1m, "1000000")
        for name in ("ant-ds41f-1214", "ant-ds41f-1017", "ant-ds-pro-0813"):
            ps = presets["claude"][name]
            self.assertEqual(ps.provider, "antdigital")
            self.assertEqual(validate_preset(ps, ant), [], name)

    def test_native_1m_guardrail(self) -> None:
        providers, _ = load_catalog()
        ant = providers["antdigital"]
        # Native ID without [1m] + compact window 1000000 is valid
        self.assertEqual(validate_claude_1m_consistency("deepseek-v4.1-flash-1214", "1000000", is_1m=True, provider=ant), [])
        # Native provider must NOT use [1m] suffix
        self.assertTrue(validate_claude_1m_consistency("deepseek-v4.1-flash-1214[1m]", "1000000", is_1m=True, provider=ant))
        # Wrong compact window is flagged
        self.assertTrue(validate_claude_1m_consistency("deepseek-v4.1-flash-1214", "786432", is_1m=True, provider=ant))
        # Missing compact window when declared 1M
        self.assertTrue(validate_claude_1m_consistency("deepseek-v4.1-flash-1214", None, is_1m=True, provider=ant))

    def test_status_detects_antdigital_and_no_guardrail_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "settings.json"
            cfg.write_text(json.dumps({
                "env": {
                    "ANTHROPIC_AUTH_TOKEN": "sk-ant-fake-00001234",
                    "ANTHROPIC_BASE_URL": "https://maas-api.antdigital.com",
                    "ANTHROPIC_MODEL": "deepseek-v4.1-flash-1214",
                    "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-v4.1-flash-1214",
                    "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-v4.1-flash-1214",
                    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "deepseek-v4.1-flash-1214",
                    "CLAUDE_CODE_SUBAGENT_MODEL": "deepseek-v4.1-flash-1214",
                    "CLAUDE_CODE_EFFORT_LEVEL": "max",
                    "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "1000000",
                }
            }), encoding="utf-8")
            providers, _ = load_catalog()
            st = claude.read_status(cfg, providers)
            self.assertEqual(st.provider, "蚂蚁数科 DTMaaS")
            self.assertEqual(st.guardrail_errors, [])


@unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
class TestKeyProfiles(_IsolatedEnv):
    def _add(self, pid: str, alias: str, tool: str, provider: str, preset: str, secret: str, priority: int = 100):
        add_profile(self.paths, profile_id=pid, alias=alias, tool=tool, provider_id=provider, preset_name=preset, priority=priority)
        set_profile_secret(self.paths, pid, secret)

    def test_add_list_alias_update_and_delete(self) -> None:
        self._add("k1", "我的主 Key", "claude", "deepseek", "ds-pro-1m", "sk-fake-secret-00001111")
        report = list_profiles(self.paths)
        self.assertEqual(len(report["profiles"]), 1)
        p = report["profiles"][0]
        self.assertEqual(p["alias"], "我的主 Key")
        self.assertEqual(p["secret_masked"], "****1111")
        self.assertNotIn("sk-fake-secret-00001111", json.dumps(report, ensure_ascii=False))

        update_profile(self.paths, "k1", alias="改名后的 Key", priority=5)
        p2 = list_profiles(self.paths)["profiles"][0]
        self.assertEqual(p2["alias"], "改名后的 Key")
        self.assertEqual(p2["priority"], 5)

        update_profile(self.paths, "k1", enabled=False)
        self.assertFalse(list_profiles(self.paths)["profiles"][0]["enabled"])
        self.assertTrue(delete_profile(self.paths, "k1"))
        self.assertEqual(list_profiles(self.paths)["profiles"], [])
        # N:N: removing the last card preserves the master key slot unless delete_secret=True is explicitly requested
        self.assertIsNotNone(SecretStore(self.paths.secrets_path).get("key:k1"))

    def test_validation_rejects_bad_profile(self) -> None:
        with self.assertRaises(KeysError):
            add_profile(self.paths, profile_id="bad id", alias="x", tool="claude", provider_id="deepseek", preset_name="ds-pro-1m")
        with self.assertRaises(KeysError):
            add_profile(self.paths, profile_id="ok", alias=" ", tool="claude", provider_id="deepseek", preset_name="ds-pro-1m")
        with self.assertRaises(KeysError):
            add_profile(self.paths, profile_id="ok", alias="x", tool="claude", provider_id="nope", preset_name="ds-pro-1m")
        with self.assertRaises(KeysError):
            add_profile(self.paths, profile_id="ok", alias="x", tool="claude", provider_id="volc", preset_name="ds-pro-1m")
        with self.assertRaises(KeysError):
            update_profile(self.paths, "missing", alias="x")

    def test_use_profile_dry_run_and_apply_claude(self) -> None:
        self._add("ds-main", "DeepSeek 原生", "claude", "deepseek", "ds-pro-1m", "sk-fake-native-0000439e")
        orig = self.paths.claude_settings.read_bytes()
        res = use_profile(self.paths, "ds-main", dry_run=True)
        self.assertTrue(res["ok"], res)
        self.assertFalse(res["applied"])
        self.assertIn("****439e", res["diff"])
        self.assertNotIn("sk-fake-native-0000439e", json.dumps(res, ensure_ascii=False))
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig)

        applied = use_profile(self.paths, "ds-main", yes=True)
        self.assertTrue(applied["ok"], applied)
        self.assertTrue(applied["applied"])
        data = json.loads(self.paths.claude_settings.read_text(encoding="utf-8-sig"))
        self.assertEqual(data["env"]["ANTHROPIC_AUTH_TOKEN"], "sk-fake-native-0000439e")
        self.assertEqual(data["env"]["ANTHROPIC_MODEL"], "deepseek-v4-pro[1m]")
        self.assertEqual(data["env"]["ANTHROPIC_BASE_URL"], "https://api.deepseek.com/anthropic")
        # Active profile detection
        report = list_profiles(self.paths)
        active = [p for p in report["profiles"] if p["is_active"]]
        self.assertEqual([p["id"] for p in active], ["ds-main"])

    def test_use_profile_without_secret_fails_cleanly(self) -> None:
        add_profile(self.paths, profile_id="empty", alias="空 Key", tool="claude", provider_id="antdigital", preset_name="ant-ds41f-1214")
        res = use_profile(self.paths, "empty", yes=True)
        self.assertFalse(res["ok"])
        self.assertIn("set-secret", res["error"])

    def test_use_profile_codex_and_kimi(self) -> None:
        self._add("cx-volc", "火山 Codex", "codex", "volc", "volc-glm-5.3", "ark-fake-codex-000008d0")
        res = use_profile(self.paths, "cx-volc", yes=True)
        self.assertTrue(res["ok"], res)
        import tomllib
        parsed = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        blk = parsed["model_providers"]["volcengine-coding-plan"]
        self.assertEqual(blk["experimental_bearer_token"], "ark-fake-codex-000008d0")
        self.assertEqual(parsed["model"], "glm-5.3")

        self._add("km-mimo", "小米 MiMo", "kimi", "mimo", "mimo-v2.6-flash", "sk-fake-mimo-0000y4ml")
        res2 = use_profile(self.paths, "km-mimo", yes=True)
        self.assertTrue(res2["ok"], res2)
        parsed2 = tomllib.loads(self.paths.kimi_config.read_text(encoding="utf-8"))
        self.assertEqual(parsed2["providers"]["mimo"]["api_key"], "sk-fake-mimo-0000y4ml")

    def test_use_profile_codex_overrides_env_key_when_env_is_set(self) -> None:
        os.environ["ARK_API_KEY"] = "ark-env-other-0000aaaa"
        self._add("cx-override", "火山显式Key", "codex", "volc", "volc-glm-5.3", "ark-profile-0000bbbb")
        res = use_profile(self.paths, "cx-override", yes=True)
        self.assertTrue(res["ok"], res)
        import tomllib
        parsed = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        blk = parsed["model_providers"]["volcengine-coding-plan"]
        self.assertEqual(blk["experimental_bearer_token"], "ark-profile-0000bbbb")
        self.assertNotIn("env_key", blk)

    def test_disabled_active_profile_still_recognized_and_duplicate_hint(self) -> None:
        self._add("ds-act", "主 Key", "claude", "deepseek", "ds-pro-1m", "sk-fake-act-00005555")
        self.assertTrue(use_profile(self.paths, "ds-act", yes=True)["ok"])
        update_profile(self.paths, "ds-act", enabled=False)
        report = list_profiles(self.paths)
        p = next(x for x in report["profiles"] if x["id"] == "ds-act")
        self.assertTrue(p["is_active"])
        self.assertEqual(p["status_label"], "当前使用(已停用)")
        self.assertEqual(report["current"]["claude"]["matched_profile_id"], "ds-act")

        with self.assertRaises(KeysError) as ctx:
            add_profile(
                self.paths, profile_id="ds-act", alias="重复", tool="claude",
                provider_id="deepseek", preset_name="ds-pro-1m",
            )
        self.assertIn("keys update", str(ctx.exception))
        self.assertNotIn("keys rename", str(ctx.exception))

    def test_auto_switch_dedupes_probe_calls_and_exposes_top_level_diff(self) -> None:
        self._add("ant-a", "蚂蚁A", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-a-0000aaaa", priority=10)
        self._add("ant-b", "蚂蚁B", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-b-0000bbbb", priority=20)
        self.assertTrue(use_profile(self.paths, "ant-a", yes=True)["ok"])

        seen_keys: list[str] = []

        def probe_fn(target, timeout=8.0, opener=None):
            k = str(target.get("api_key") or "")
            seen_keys.append(k)
            if k == "sk-ant-a-0000aaaa":
                return _probe("claude", False, status=401, auth_ok=False, model_found=None)
            return _probe("claude", True)

        with mock.patch("aicli.keys.probe_target", side_effect=probe_fn):
            dry = auto_switch(self.paths, tool="claude", dry_run=True)
        self.assertTrue(dry["ok"], dry)
        # Current key (ant-a) should only be probed once, not twice
        self.assertEqual(seen_keys.count("sk-ant-a-0000aaaa"), 1)
        self.assertEqual(seen_keys.count("sk-ant-b-0000bbbb"), 1)
        # Top-level diff is populated for confirm modal preview
        self.assertIn("****bbbb", dry["diff"])
        self.assertNotIn("sk-ant-b-0000bbbb", dry["diff"])

    def test_auth_ok_but_model_not_listed_is_still_healthy(self) -> None:
        self._add("ant-payg", "蚂蚁按量", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-payg-0000jEVx", priority=10)

        def probe_fn(target, timeout=8.0, opener=None):
            # Auth passes but the gateway /models uses dated/alias model ids
            return _probe("claude", False, status=200, auth_ok=True, model_found=False)

        with mock.patch("aicli.keys.probe_target", side_effect=probe_fn):
            res = auto_switch(self.paths, tool="claude", dry_run=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["results"][0]["action"], "keep")
        cand = res["results"][0]["candidates"][0]
        self.assertEqual(cand["health"], "healthy")
        self.assertTrue(cand["healthy"])
        self.assertTrue(cand["model_not_listed"])

    def test_auto_switch_keeps_healthy_and_switches_unhealthy(self) -> None:
        self._add("ant-payg", "蚂蚁按量", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-payg-0000jEVx", priority=10)
        self._add("ant-tp", "蚂蚁预付", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-tp-0000hm6N", priority=20)
        # Make the current fixture claude config point at antdigital with the payg key
        cfg = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        cfg["env"]["ANTHROPIC_AUTH_TOKEN"] = "sk-ant-payg-0000jEVx"
        cfg["env"]["ANTHROPIC_BASE_URL"] = "https://maas-api.antdigital.com"
        self.paths.claude_settings.write_text(json.dumps(cfg), encoding="utf-8")
        # Reset state so the fixture config is accepted as-is (no external-modification block)
        self.paths.state_path.unlink(missing_ok=True)

        # Current key healthy -> keep
        with mock.patch("aicli.keys.probe_target", side_effect=lambda target, timeout=8.0, opener=None: _probe("claude", True)):
            keep = auto_switch(self.paths, tool="claude", dry_run=False, yes=True)
        self.assertTrue(keep["ok"], keep)
        self.assertFalse(keep["switched"])
        self.assertEqual(keep["results"][0]["action"], "keep")

        # Current key auth fails -> switch to next healthy profile
        def probe_fail_current(target, timeout=8.0, opener=None):
            if target.get("api_key") == "sk-ant-payg-0000jEVx":
                return _probe("claude", False, status=401, auth_ok=False, model_found=None)
            return _probe("claude", True)

        with mock.patch("aicli.keys.probe_target", side_effect=probe_fail_current):
            dry = auto_switch(self.paths, tool="claude", dry_run=True)
            self.assertTrue(dry["ok"], dry)
            self.assertEqual(dry["results"][0]["action"], "planned")
            self.assertEqual(dry["results"][0]["to_profile"], "ant-tp")
            applied = auto_switch(self.paths, tool="claude", dry_run=False, yes=True)
        self.assertTrue(applied["ok"], applied)
        self.assertTrue(applied["switched"])
        data = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(data["env"]["ANTHROPIC_AUTH_TOKEN"], "sk-ant-tp-0000hm6N")

        # All unhealthy -> ok False, no change
        with mock.patch("aicli.keys.probe_target", side_effect=lambda target, timeout=8.0, opener=None: _probe("claude", False, status=429, auth_ok=None, model_found=None)):
            failed = auto_switch(self.paths, tool="claude", dry_run=False, yes=True)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["results"][0]["action"], "no_healthy_candidate")

    def test_use_profile_auto_fallback_skips_unhealthy_target(self) -> None:
        self._add("ant-payg", "蚂蚁按量", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-payg-0000jEVx", priority=10)
        self._add("ant-tp", "蚂蚁预付", "claude", "antdigital", "ant-ds41f-1214", "sk-ant-tp-0000hm6N", priority=20)

        def probe_fn(target, timeout=8.0, opener=None):
            if target.get("api_key") == "sk-ant-payg-0000jEVx":
                return _probe("claude", False, status=401, auth_ok=False, model_found=None)
            return _probe("claude", True)

        with mock.patch("aicli.keys.probe_target", side_effect=probe_fn):
            res = use_profile(self.paths, "ant-payg", yes=True, auto_fallback=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["profile_id"], "ant-tp")
        self.assertTrue(res["skipped"])
        data = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        self.assertEqual(data["env"]["ANTHROPIC_AUTH_TOKEN"], "sk-ant-tp-0000hm6N")

    def test_import_legacy_keys_from_scripts_and_configs(self) -> None:
        scripts = {
            "claude": self.root / "switch_cc_model.ps1",
            "codex": self.root / "switch_codex_model.ps1",
            "kimi": self.root / "switch_kimi_model.bat",
        }
        scripts["claude"].write_text(
            '$KEY_NATIVE_DS = "sk-fake-native-0000439e"\n'
            '$KEY_ANT       = "sk-fake-ant-payg-0000jEVx"\n'
            '$KEY_ANT_TP    = "sk-fake-ant-tp-0000hm6N"\n',
            encoding="utf-8",
        )
        scripts["codex"].write_text("$script:ArkApiKey   = 'ark-fake-00000000000000000000000008d0'\n", encoding="utf-8")
        scripts["kimi"].write_text(
            'set "_KEY_VOLC=ark-fake-00000000000000000000000008d0"\n'
            'set "_KEY_NATIVE_DS=sk-fake-native-0000439e"\n'
            'set "_KEY_ZHIPU=zhipu-fake-0000000000000000000000Dt0n"\n'
            'set "_KEY_MIMO=sk-fake-mimo-0000y4ml"\n',
            encoding="utf-8",
        )
        preview = import_legacy_keys(self.paths, dry_run=True, legacy_scripts=scripts)
        self.assertFalse(preview["applied"])
        self.assertEqual(preview["imported"], 0)
        self.assertTrue(all(i["status"] == "待导入" for i in preview["items"]))
        self.assertNotIn("sk-fake-native-0000439e", json.dumps(preview, ensure_ascii=False))
        # No files written on preview
        self.assertFalse(self.paths.keys_path.exists())

        applied = import_legacy_keys(self.paths, yes=True, legacy_scripts=scripts)
        self.assertTrue(applied["applied"])
        self.assertGreaterEqual(applied["imported"], 6)
        ids = {p["id"] for p in list_profiles(self.paths)["profiles"]}
        self.assertIn("claude-deepseek", ids)
        self.assertIn("claude-antdigital", ids)
        self.assertIn("claude-antdigital-2", ids)
        self.assertIn("codex-volc", ids)
        self.assertIn("kimi-zhipu", ids)
        self.assertIn("kimi-mimo", ids)
        aliases = {p["alias"] for p in list_profiles(self.paths)["profiles"]}
        self.assertIn("蚂蚁数科 按量付费", aliases)
        self.assertIn("蚂蚁数科 Token Plan 预付费", aliases)
        # Import is idempotent
        again = import_legacy_keys(self.paths, yes=True, legacy_scripts=scripts)
        self.assertEqual(again["imported"], 0)
        self.assertTrue(all(i["status"] == "已存在" for i in again["items"]))


@unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
class TestKeysCli(_IsolatedEnv):
    def test_cli_keys_flow_and_json_never_leaks_plaintext(self) -> None:
        env_name = "AICLI_TEST_KEY_VALUE"
        os.environ[env_name] = "sk-cli-secret-00009999"
        try:
            code, out, _ = self._run([
                "keys", "add", "--id", "mykey", "--alias", "我的Key", "--tool", "claude",
                "--provider", "deepseek", "--preset", "ds-pro-1m", "--from-env", env_name, "--json",
            ])
            self.assertEqual(code, 0, out)
            self.assertTrue(json.loads(out)["ok"])
            self.assertNotIn("sk-cli-secret-00009999", out)

            code, out, _ = self._run(["keys", "list", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["profiles"][0]["alias"], "我的Key")
            self.assertEqual(data["profiles"][0]["secret_masked"], "****9999")
            self.assertNotIn("sk-cli-secret-00009999", out)

            code, out, _ = self._run(["keys", "use", "mykey", "--dry-run", "--json"])
            self.assertEqual(code, 0)
            self.assertFalse(json.loads(out)["applied"])
            self.assertNotIn("sk-cli-secret-00009999", out)

            code, out, _ = self._run(["keys", "use", "mykey", "--yes", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["applied"])

            code, out, _ = self._run(["keys", "update", "mykey", "--alias", "新别名", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["profile"]["alias"], "新别名")

            code, out, _ = self._run(["keys", "delete", "mykey", "--json"])
            self.assertEqual(code, 0)
            del_preview = json.loads(out)
            self.assertFalse(del_preview["deleted"])
            self.assertEqual(del_preview["profile"]["alias"], "新别名")
            code, out, _ = self._run(["keys", "delete", "nonexistent-id", "--json"])
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(out)["ok"])
            code, out, _ = self._run(["keys", "delete", "mykey", "--yes", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["deleted"])

            # providers --tool + --provider filter
            code, out, _ = self._run(["providers", "--tool", "claude", "--provider", "antdigital", "--json"])
            self.assertEqual(code, 0)
            pdata = json.loads(out)
            self.assertEqual([p["id"] for p in pdata["providers"]], ["antdigital"])
            self.assertTrue(pdata["presets"]["claude"])
            self.assertTrue(all(ps["provider"] == "antdigital" for ps in pdata["presets"]["claude"]))
        finally:
            os.environ.pop(env_name, None)

    def test_cli_keys_import_legacy_uses_configured_scripts(self) -> None:
        scripts = {
            "claude": self.root / "cc.ps1",
            "codex": self.root / "cx.ps1",
            "kimi": self.root / "km.bat",
        }
        scripts["claude"].write_text('$KEY_ANT = "sk-fake-ant-payg-0000jEVx"\n', encoding="utf-8")
        scripts["codex"].write_text("", encoding="utf-8")
        scripts["kimi"].write_text("", encoding="utf-8")
        with mock.patch("aicli.keys.LEGACY_SCRIPTS", scripts):
            code, out, _ = self._run(["keys", "import-legacy", "--yes", "--json"])
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertTrue(data["applied"])
        self.assertNotIn("sk-fake-ant-payg-0000jEVx", out)
        self.assertTrue(any(i["alias"].startswith("蚂蚁数科") for i in data["items"]))


class TestOverview(_IsolatedEnv):
    def test_overview_fills_daily_series_and_includes_keys(self) -> None:
        from datetime import date, timedelta
        today = date.today()
        yday = today - timedelta(days=1)
        with UsageStore(self.paths.usage_db_path) as store:
            store._upsert_events([
                UsageEvent(
                    tool="claude", session_id="s1", event_id="e1", agent_id="main", model="deepseek-flash",
                    ts_utc=f"{yday.isoformat()}T02:00:00.000Z", local_date=yday.isoformat(),
                    cwd="C:/x", project="其他", input_tokens=100, output_tokens=50,
                    cache_read_tokens=1000, cache_write_tokens=0, source_file="x.jsonl",
                ),
                UsageEvent(
                    tool="claude", session_id="s1", event_id="e2", agent_id="main", model="deepseek-flash",
                    ts_utc=f"{today.isoformat()}T02:00:00.000Z", local_date=today.isoformat(),
                    cwd="C:/x", project="其他", input_tokens=200, output_tokens=70,
                    cache_read_tokens=2000, cache_write_tokens=0, source_file="x.jsonl",
                ),
            ])
            store.conn.commit()
        payload = build_overview(self.paths, days=5, sync=False)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["usage"]["days"]), 5)
        self.assertEqual(payload["usage"]["days"][-1]["date"], today.isoformat())
        self.assertEqual(payload["usage"]["today"]["total_tokens"], 2270)
        self.assertEqual(payload["usage"]["days"][-2]["total_tokens"], 1150)
        self.assertEqual(payload["usage"]["days"][0]["total_tokens"], 0)
        self.assertEqual(len(payload["tools"]), 7)
        self.assertEqual(len(payload["agents"]), 7)
        self.assertIn("providers", payload["catalog"])
        self.assertIn("presets", payload["catalog"])
        self.assertIn("backups", payload)
        self.assertIn("by_project", payload["usage"])
        self.assertIn("profiles", payload["keys"])
        self.assertIn("creds", payload)
        self.assertEqual(payload["usage"]["by_tool"][0]["key"], "claude")

    def test_overview_survives_corrupt_creds_json(self) -> None:
        self.paths.creds_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.creds_path.write_text("{bad json", encoding="utf-8")
        payload = build_overview(self.paths, days=3, sync=False)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["creds"]["ok"])
        self.assertTrue(payload["creds"]["alerts"])

    def test_overview_cli_json(self) -> None:
        code, out, _ = self._run(["overview", "--days", "3", "--no-sync", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["days"], 3)
        self.assertEqual(len(data["usage"]["days"]), 3)

    def test_web_manifest_and_dashboard_view_integrity(self) -> None:
        manifest_path = ROOT / "web_manifest.json"
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(m["schema_version"], 1)
        cmds = {c["id"]: c for c in m["commands"]}
        for g in m.get("groups", []):
            for cid in g["commands"]:
                self.assertIn(cid, cmds)
        for c in m["commands"]:
            for pr in c.get("params", []):
                opt = pr.get("options_from")
                if opt:
                    ref = cmds.get(opt["command"])
                    self.assertIsNotNone(ref, f"{c['id']}.{pr['name']}")
                    self.assertEqual(ref["mode"], "read")
                    self.assertEqual(ref["output"], "json")
            if c.get("view_path"):
                self.assertTrue((ROOT / c["view_path"]).is_file())
        # keys-auto-switch should not turn exit code 1 into warning (blocks failure escalation)
        self.assertNotIn("warning_exit_codes", cmds["keys-auto-switch"].get("result", {}))
        # Sidebar menu should contain the 10 focused page-level entries (including chat-view, archive-view, hub-view, mem-view, and pack-view)
        menu_ids = [cid for g in m.get("groups", []) for cid in g["commands"]]
        self.assertEqual(menu_ids, ["overview", "keys-view", "models-view", "usage-view", "chat-view", "archive-view", "hub-view", "mem-view", "pack-view", "doctor"])
        for cid in ("keys-add", "keys-update", "keys-delete", "models-add", "models-remove", "use", "sync-from", "reset-official", "price-set", "creds-health-add", "creds-health-update", "creds-health-remove"):
            self.assertTrue(cmds[cid].get("expose", True), cid)
            self.assertFalse(cmds[cid].get("menu", True), cid)
        for ch_cmd in ("creds-health-add", "creds-health-update"):
            pmap = {p["name"]: p for p in cmds[ch_cmd]["params"]}
            self.assertTrue(pmap["path"]["hidden"], ch_cmd)
            self.assertTrue(pmap["command"]["hidden"], ch_cmd)
        for pid in ("overview", "keys-view", "models-view", "usage-view", "chat-view", "archive-view", "hub-view", "mem-view", "pack-view"):
            self.assertTrue(cmds[pid].get("hide_form", False), pid)
            self.assertTrue(cmds[pid].get("auto_run", False), pid)
        # keys-add preset uses overview catalog presets scoped by tool (no extra args since overview injects --no-sync)
        preset_param = next(p for p in cmds["keys-add"]["params"] if p["name"] == "preset")
        self.assertEqual(preset_param["options_from"]["command"], "overview")
        self.assertEqual(preset_param["options_from"]["items_path"], "catalog.presets.{tool}")
        self.assertNotIn("args", preset_param["options_from"])

        js_text = (ROOT / "webui" / "views" / "dashboard.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", js_text)
        js_no_svg_ns = js_text.replace("http://www.w3.org/2000/svg", "")
        self.assertNotIn("http://", js_no_svg_ns)
        self.assertNotIn("https://", js_no_svg_ns)


if __name__ == "__main__":
    unittest.main()
