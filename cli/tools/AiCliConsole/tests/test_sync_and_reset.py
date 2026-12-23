"""Tests for cross-Agent mirror sync (`sync-from`) and official default login reset (`reset`)."""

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
from aicli.paths import get_paths
from aicli.providers import load_catalog
from aicli.specs import read_status
from aicli.sync_tools import reset_to_official, sync_from_agent


class TestSyncFromAndReset(unittest.TestCase):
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

    def _write_claude(self, base_url: str, model: str, key: str, *, compact: str | None = None) -> None:
        env: dict[str, str] = {
            "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_BASE_URL": base_url,
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model.removesuffix("[1m]"),
            "CLAUDE_CODE_SUBAGENT_MODEL": model.removesuffix("[1m]"),
            "CLAUDE_CODE_EFFORT_LEVEL": "max",
        }
        if compact:
            env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = compact
        self.paths.claude_settings.parent.mkdir(parents=True, exist_ok=True)
        self.paths.claude_settings.write_text(
            json.dumps({"env": env, "theme": "dark", "permissions": {"allow": ["Read"]}}, indent=2),
            encoding="utf-8",
        )

    def _write_codex(self, provider_id: str, base_url: str, model: str, key: str) -> None:
        self.paths.codex_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.codex_config.write_text(
            f'# keep comment\n'
            f'model = "{model}"\n'
            f'model_provider = "{provider_id}"\n'
            f'preferred_auth_method = "apikey"\n'
            f'forced_login_method = "api"\n'
            f'model_reasoning_effort = "high"\n'
            f'model_supports_reasoning_summaries = true\n\n'
            f'[model_providers.{provider_id}]\n'
            f'name = "{provider_id}"\n'
            f'base_url = "{base_url}"\n'
            f'wire_api = "responses"\n'
            f'experimental_bearer_token = "{key}"\n\n'
            f'[tui]\n'
            f'screen_reader_detection_done = true\n',
            encoding="utf-8",
        )

    def _write_kimi(self, provider_id: str, base_url: str, alias: str, model: str, key: str) -> None:
        self.paths.kimi_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.kimi_config.write_text(
            f'# kimi comment\n'
            f'default_model = "{alias}"\n\n'
            f'[providers.{provider_id}]\n'
            f'type = "openai"\n'
            f'base_url = "{base_url}"\n'
            f'api_key = "{key}"\n\n'
            f'[models."{alias}"]\n'
            f'provider = "{provider_id}"\n'
            f'model = "{model}"\n'
            f'max_context_size = 1000000\n'
            f'max_output_size = 131072\n\n'
            f'[thinking]\n'
            f'enabled = true\n',
            encoding="utf-8",
        )

    def test_sync_from_claude_overwrites_supported_and_skips_unsupported(self) -> None:
        claude_key = "ark-claude-source-key-9876"
        self._write_claude("https://ark.cn-beijing.volces.com/api/coding", "glm-5.3[1m]", claude_key, compact="1000000")
        self._write_codex("volcengine-coding-plan", "https://ark.cn-beijing.volces.com/api/coding/v3", "deepseek-v4-flash", "ark-old-codex-1111")
        self._write_kimi("volc", "https://ark.cn-beijing.volces.com/api/coding/v3", "deepseek-v4-flash", "deepseek-v4-flash", "ark-old-kimi-2222")

        # Dry-run should not touch files
        orig_codex = self.paths.codex_config.read_bytes()
        preview = sync_from_agent(self.paths, "claude", dry_run=True)
        self.assertTrue(preview["ok"], preview)
        self.assertFalse(preview["applied"])
        self.assertNotIn(claude_key, preview["diff"])
        self.assertNotIn(claude_key, json.dumps(preview, ensure_ascii=False))
        by_tool = {r["tool"]: r for r in preview["results"]}
        self.assertEqual(by_tool["codex"]["status"], "planned")
        self.assertEqual(by_tool["kimi"]["status"], "planned")
        self.assertEqual(by_tool["gemini"]["status"], "unsupported")
        self.assertEqual(by_tool["opencode"]["status"], "skipped_unconfigured")
        self.assertEqual(self.paths.codex_config.read_bytes(), orig_codex)

        # Apply without include_unconfigured
        res = sync_from_agent(self.paths, "claude", yes=True)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["applied"])
        self.assertEqual(res["synced_count"], 2)
        self.assertNotIn(claude_key, json.dumps(res, ensure_ascii=False))

        codex_data = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        self.assertEqual(codex_data["model"], "glm-5.3")
        self.assertEqual(codex_data["model_providers"]["volcengine-coding-plan"]["base_url"], "https://ark.cn-beijing.volces.com/api/coding/v3")
        self.assertEqual(codex_data["model_providers"]["volcengine-coding-plan"]["experimental_bearer_token"], claude_key)

        kimi_data = tomllib.loads(self.paths.kimi_config.read_text(encoding="utf-8"))
        self.assertEqual(kimi_data["default_model"], "glm-5.3")
        self.assertEqual(kimi_data["providers"]["volc"]["api_key"], claude_key)
        self.assertFalse(self.paths.opencode_config.exists())

        # Apply WITH include_unconfigured initializes OpenCode
        res2 = sync_from_agent(self.paths, "claude", include_unconfigured=True, yes=True)
        self.assertTrue(res2["ok"], res2)
        self.assertTrue(self.paths.opencode_config.exists())
        oc_data = json.loads(self.paths.opencode_config.read_text(encoding="utf-8"))
        self.assertEqual(oc_data["model"], "volc/glm-5.3")
        self.assertEqual(oc_data["provider"]["volc"]["options"]["apiKey"], claude_key)

    def test_sync_from_claude_synthesizes_new_model_and_persists_preset(self) -> None:
        key = "ark-new-model-key-5544"
        self._write_claude("https://ark.cn-beijing.volces.com/api/coding", "glm-9.9-ultra[1m]", key, compact="1000000")
        self._write_codex("volcengine-coding-plan", "https://ark.cn-beijing.volces.com/api/coding/v3", "glm-5.3", "ark-old-1111")

        # Dry-run must NOT create config.toml
        preview = sync_from_agent(self.paths, "claude", targets=["codex"], dry_run=True)
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(preview["results"][0]["synthesized"])
        self.assertFalse(self.paths.config_path.exists())

        res = sync_from_agent(self.paths, "claude", targets=["codex"], yes=True)
        self.assertTrue(res["ok"], res)
        codex_data = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        self.assertEqual(codex_data["model"], "glm-9.9-ultra")
        cfg = tomllib.loads(self.paths.config_path.read_text(encoding="utf-8"))
        self.assertIn("volc-glm-9.9-ultra", cfg["presets"]["codex"])

    def test_sync_from_kimi_uses_underlying_model_not_alias(self) -> None:
        kimi_key = "sk-kimi-deepseek-source-6677"
        self._write_kimi(
            "deepseek",
            "https://api.deepseek.com/v1",
            "deepseek-v4-pro-official",
            "deepseek-v4-pro",
            kimi_key,
        )
        self._write_claude("https://ark.cn-beijing.volces.com/api/coding", "glm-5.3[1m]", "ark-old-1234", compact="1000000")
        self._write_codex("volcengine-coding-plan", "https://ark.cn-beijing.volces.com/api/coding/v3", "glm-5.3", "ark-old-5678")

        res = sync_from_agent(self.paths, "kimi", yes=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["source_model"], "deepseek-v4-pro")
        self.assertNotIn(kimi_key, json.dumps(res, ensure_ascii=False))

        claude_data = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        # Reuses ds-pro-1m preset with [1m] suffix & 786432 compact window
        self.assertEqual(claude_data["env"]["ANTHROPIC_BASE_URL"], "https://api.deepseek.com/anthropic")
        self.assertEqual(claude_data["env"]["ANTHROPIC_MODEL"], "deepseek-v4-pro[1m]")
        self.assertEqual(claude_data["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "786432")
        self.assertEqual(claude_data["env"]["ANTHROPIC_AUTH_TOKEN"], kimi_key)

        codex_data = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        self.assertEqual(codex_data["model"], "deepseek-v4-pro")
        self.assertEqual(codex_data["model_provider"], "deepseek")

    def test_sync_from_official_source_fails_cleanly(self) -> None:
        self.paths.claude_settings.parent.mkdir(parents=True, exist_ok=True)
        self.paths.claude_settings.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        res = sync_from_agent(self.paths, "claude", yes=True)
        self.assertFalse(res["ok"])
        self.assertIn("官方默认登录状态", res["error"])

    def test_reset_all_agents_to_official_preserves_unrelated_settings(self) -> None:
        self._write_claude("https://api.deepseek.com/anthropic", "deepseek-flash[1m]", "sk-cc-1234", compact="786432")
        self._write_codex("volcengine-coding-plan", "https://ark.cn-beijing.volces.com/api/coding/v3", "glm-5.3", "ark-cx-5678")
        self._write_kimi("volc", "https://ark.cn-beijing.volces.com/api/coding/v3", "glm-5.3", "glm-5.3", "ark-km-9012")
        self.paths.gemini_env.parent.mkdir(parents=True, exist_ok=True)
        self.paths.gemini_env.write_text(
            "# gemini comment\nMY_CUSTOM_VAR=keepme\nGEMINI_API_KEY=AIzaGeminiKey3456\nGEMINI_MODEL=gemini-2.5-pro\nGOOGLE_GEMINI_BASE_URL=https://proxy.example.com/v1\n",
            encoding="utf-8",
        )
        # Leave OpenCode unconfigured to verify reset never creates empty files!
        self.assertFalse(self.paths.opencode_config.exists())

        # Dry-run check
        dry = reset_to_official(self.paths, reset_all=True, dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertFalse(dry["applied"])
        self.assertNotIn("sk-cc-1234", dry["diff"])
        self.assertNotIn("AIzaGeminiKey3456", dry["diff"])
        by_t = {r["tool"]: r for r in dry["results"]}
        self.assertEqual(by_t["opencode"]["status"], "not_configured")

        # Apply reset via CLI --all --yes --json
        code, out, _ = self._run_cli(["reset", "--all", "--yes", "--json"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("sk-cc-1234", out)
        self.assertNotIn("AIzaGeminiKey3456", out)
        data = json.loads(out)
        self.assertEqual(data["reset_count"], 4)
        self.assertFalse(self.paths.opencode_config.exists())

        providers, _presets = load_catalog(self.paths.config_path)

        # Verify Claude
        cc = json.loads(self.paths.claude_settings.read_text(encoding="utf-8"))
        self.assertNotIn("env", cc)
        self.assertEqual(cc["theme"], "dark")
        self.assertEqual(cc["permissions"], {"allow": ["Read"]})

        # Verify Codex removed auth override keys & preserved unrelated tables
        cx_text = self.paths.codex_config.read_text(encoding="utf-8")
        cx = tomllib.loads(cx_text)
        for rk in ("model", "model_provider", "preferred_auth_method", "forced_login_method", "model_reasoning_effort", "model_supports_reasoning_summaries"):
            self.assertNotIn(rk, cx)
        self.assertIn("volcengine-coding-plan", cx["model_providers"])
        self.assertIn("tui", cx)
        self.assertIn("# keep comment", cx_text)
        self.assertIn("官方默认", read_status("codex", self.paths.codex_config, providers).provider)

        # Verify Kimi removed default_model & preserved providers/models/thinking
        km = tomllib.loads(self.paths.kimi_config.read_text(encoding="utf-8"))
        self.assertNotIn("default_model", km)
        self.assertIn("volc", km["providers"])
        self.assertIn("thinking", km)
        self.assertIn("官方默认", read_status("kimi", self.paths.kimi_config, providers).provider)

        # Verify Gemini removed override env keys & preserved comments/custom vars
        gm_text = self.paths.gemini_env.read_text(encoding="utf-8")
        self.assertIn("# gemini comment", gm_text)
        self.assertIn("MY_CUSTOM_VAR=keepme", gm_text)
        self.assertNotIn("GEMINI_API_KEY", gm_text)
        self.assertNotIn("GEMINI_MODEL", gm_text)
        self.assertNotIn("GOOGLE_GEMINI_BASE_URL", gm_text)
        self.assertIn("官方默认", read_status("gemini", self.paths.gemini_env, providers).provider)

    def test_reset_opencode_and_cli_sync_from(self) -> None:
        self.paths.opencode_config.parent.mkdir(parents=True, exist_ok=True)
        self.paths.opencode_config.write_text(
            json.dumps({
                "$schema": "https://opencode.ai/config.json",
                "theme": "dark",
                "model": "volc/glm-5.3",
                "provider": {"volc": {"options": {"baseURL": "https://ark.cn-beijing.volces.com/api/coding/v3", "apiKey": "ark-oc-1234"}}},
            }),
            encoding="utf-8",
        )
        res = reset_to_official(self.paths, tool="opencode", yes=True)
        self.assertTrue(res["ok"], res)
        oc = json.loads(self.paths.opencode_config.read_text(encoding="utf-8"))
        self.assertNotIn("model", oc)
        self.assertEqual(oc["theme"], "dark")
        self.assertIn("volc", oc["provider"])

        # CLI sync-from test
        self._write_claude("https://ark.cn-beijing.volces.com/api/coding", "glm-5.3[1m]", "ark-cli-sync-7788", compact="1000000")
        self._write_codex("volcengine-coding-plan", "https://ark.cn-beijing.volces.com/api/coding/v3", "deepseek-v4-flash", "ark-old-9999")
        code, out, _ = self._run_cli(["sync-from", "claude", "--targets", "codex", "--yes", "--json"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("ark-cli-sync-7788", out)
        payload = json.loads(out)
        self.assertEqual(payload["synced_count"], 1)


if __name__ == "__main__":
    unittest.main()
