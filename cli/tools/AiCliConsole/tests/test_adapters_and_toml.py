import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.providers import load_catalog
from aicli.secrets import SecretStore
from aicli.specs import claude, codex, kimi
from aicli.toml_edit import remove_toml_table, set_toml_keys


class TestTomlEdit(unittest.TestCase):
    def test_preserves_comments_order_and_other_tables(self) -> None:
        raw = (FIXTURES / "codex_config.toml").read_text(encoding="utf-8")
        updated = set_toml_keys(
            raw,
            (),
            {"model": "kimi-k2.7-code", "model_reasoning_effort": "medium"},
            remove_keys=("model_supports_reasoning_summaries",),
        )
        parsed = tomllib.loads(updated)
        self.assertEqual(parsed["model"], "kimi-k2.7-code")
        self.assertEqual(parsed["model_reasoning_effort"], "medium")
        self.assertNotIn("model_supports_reasoning_summaries", parsed)
        # Comment & unrelated sections preserved verbatim
        self.assertIn("# Codex CLI 配置夹具（假值）", updated)
        self.assertIn("# 切换模型仅改目标键，其余注释与段落必须保留。", updated)
        self.assertIn("[projects.'c:\\1a.work\\tool.code']", updated)
        self.assertIn('[plugins."demo@demo"]', updated)
        self.assertEqual(parsed["windows"]["sandbox"], "elevated")
        self.assertEqual(parsed["tui"]["screen_reader_detection_done"], True)

    def test_insert_and_remove_table(self) -> None:
        src = '# keep comment\n[alpha]\nx = 1\n'
        added = set_toml_keys(src, ("prices", "deepseek-flash"), {"input": 2.0, "output": 3.0})
        parsed = tomllib.loads(added)
        self.assertEqual(parsed["prices"]["deepseek-flash"]["input"], 2.0)
        removed = remove_toml_table(added, ("prices", "deepseek-flash"))
        parsed2 = tomllib.loads(removed)
        self.assertNotIn("prices", parsed2)
        self.assertIn("# keep comment", removed)
        self.assertEqual(parsed2["alpha"]["x"], 1)


class TestAdaptersWithFixtures(unittest.TestCase):
    def setUp(self) -> None:
        self.providers, self.presets = load_catalog()
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)
        self.store = SecretStore(self.tmp_dir / "secrets.dat")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_claude_read_and_write_plan(self) -> None:
        cfg = self.tmp_dir / "settings.json"
        shutil.copy2(FIXTURES / "claude_settings.json", cfg)
        st = claude.read_status(cfg, self.providers)
        self.assertTrue(st.exists)
        self.assertTrue(st.parseable)
        self.assertEqual(st.primary_model, "deepseek-flash[1m]")
        self.assertEqual(st.secondary_model, "deepseek-flash")
        self.assertEqual(st.secret_masked, "****1234")
        self.assertEqual(st.guardrail_errors, [])

        # Same provider switch reuses key; preserves permissions/theme/alwaysThinkingEnabled
        preset = self.presets["claude"]["ds-pro-1m"]
        plan = claude.build_write_plan(cfg, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertIsNotNone(plan.verify_fn)
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        new_obj = json.loads(plan.new_bytes.decode("utf-8"))
        self.assertEqual(new_obj["env"]["ANTHROPIC_MODEL"], "deepseek-v4-pro[1m]")
        self.assertEqual(new_obj["env"]["CLAUDE_CODE_AUTO_COMPACT_WINDOW"], "786432")
        self.assertEqual(new_obj["permissions"], {"allow": ["Read"], "deny": []})
        self.assertEqual(new_obj["theme"], "dark")

        # Official preset clears managed env keys while preserving unrelated keys
        official = self.presets["claude"]["official"]
        plan_off = claude.build_write_plan(cfg, official, self.providers[official.provider], self.providers, self.store)
        self.assertEqual(plan_off.verify_fn(plan_off.new_bytes), [])
        off_obj = json.loads(plan_off.new_bytes.decode("utf-8"))
        self.assertNotIn("env", off_obj)
        self.assertEqual(off_obj["permissions"], {"allow": ["Read"], "deny": []})

    def test_claude_corrupt_json(self) -> None:
        cfg = self.tmp_dir / "settings.json"
        cfg.write_text("{bad json", encoding="utf-8")
        st = claude.read_status(cfg, self.providers)
        self.assertTrue(st.exists)
        self.assertFalse(st.parseable)
        self.assertIsNotNone(st.error)

    def test_codex_read_and_write_plan(self) -> None:
        cfg = self.tmp_dir / "config.toml"
        shutil.copy2(FIXTURES / "codex_config.toml", cfg)
        st = codex.read_status(cfg, self.providers, secret_store=self.store)
        self.assertTrue(st.parseable)
        self.assertEqual(st.primary_model, "glm-5.3")
        self.assertEqual(st.provider, "volcengine-coding-plan")
        self.assertEqual(st.guardrail_errors, [])

        # Switch to kimi-k2.7-code should remove model_supports_reasoning_summaries
        preset = self.presets["codex"]["volc-kimi-k2.7-code"]
        with mock.patch.dict(os.environ, {"ARK_API_KEY": "ark-fake-00000000000000000000000008d0"}):
            plan = codex.build_write_plan(cfg, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        parsed = tomllib.loads(plan.new_bytes.decode("utf-8"))
        self.assertEqual(parsed["model"], "kimi-k2.7-code")
        self.assertNotIn("model_supports_reasoning_summaries", parsed)
        self.assertIn("# Codex CLI 配置夹具（假值）", plan.new_bytes.decode("utf-8"))
        self.assertEqual(parsed["windows"]["sandbox"], "elevated")

    def test_kimi_read_and_write_plan(self) -> None:
        cfg = self.tmp_dir / "config.toml"
        shutil.copy2(FIXTURES / "kimi_config.toml", cfg)
        st = kimi.read_status(cfg, self.providers)
        self.assertTrue(st.parseable)
        self.assertEqual(st.primary_model, "mimo-v2.6-flash")
        self.assertEqual(st.provider, "mimo")
        self.assertEqual(st.secret_masked, "****y4ml")
        self.assertEqual(st.guardrail_errors, [])

        preset = self.presets["kimi"]["volc-glm-5.3"]
        plan = kimi.build_write_plan(cfg, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        parsed = tomllib.loads(plan.new_bytes.decode("utf-8"))
        self.assertEqual(parsed["default_model"], "glm-5.3")
        self.assertIn("mimo-v2.6-flash", parsed["models"])
        self.assertIn("deepseek", parsed["providers"])
        self.assertIn("# 保留其余提供方、模型定义与注释", plan.new_bytes.decode("utf-8"))

    def test_codex_does_not_fall_back_to_dpapi_secrets(self) -> None:
        class FakeStore:
            def __init__(self, values: dict[str, str]) -> None:
                self._values = values

            def get(self, name: str) -> str | None:
                return self._values.get(name)

            def all_values(self) -> list[str]:
                return list(self._values.values())

        cfg = self.tmp_dir / "config.toml"
        shutil.copy2(FIXTURES / "codex_config.toml", cfg)
        fake = FakeStore({"volc_ark": "ark-dpapi-only-00001234"})
        with mock.patch.dict(os.environ, {"ARK_API_KEY": ""}):
            st = codex.read_status(cfg, self.providers, secret_store=fake)  # type: ignore[arg-type]
            self.assertIn("未设置 (env:ARK_API_KEY)", st.secret_masked)
            self.assertNotIn("dpapi", st.secret_masked)
            target = codex.extract_probe_target(cfg, self.providers, fake)  # type: ignore[arg-type]
            self.assertEqual(target["api_key"], "")
        with mock.patch.dict(os.environ, {"ARK_API_KEY": "ark-env-only-00005678"}):
            st_env = codex.read_status(cfg, self.providers, secret_store=fake)  # type: ignore[arg-type]
            self.assertIn("env:ARK_API_KEY", st_env.secret_masked)
            target_env = codex.extract_probe_target(cfg, self.providers, fake)  # type: ignore[arg-type]
            self.assertEqual(target_env["api_key"], "ark-env-only-00005678")

    def test_claude_and_kimi_probe_targets_ignore_dpapi_store(self) -> None:
        class FakeStore:
            def __init__(self, values: dict[str, str]) -> None:
                self._values = values

            def get(self, name: str) -> str | None:
                return self._values.get(name)

            def all_values(self) -> list[str]:
                return list(self._values.values())

        fake = FakeStore({"deepseek_native": "sk-dpapi-only-00009999", "mimo": "sk-dpapi-mimo-00008888"})

        cc = self.tmp_dir / "settings.json"
        data = json.loads((FIXTURES / "claude_settings.json").read_text(encoding="utf-8"))
        del data["env"]["ANTHROPIC_AUTH_TOKEN"]
        cc.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(claude.extract_probe_target(cc, self.providers, fake)["api_key"], "")  # type: ignore[arg-type]

        km = self.tmp_dir / "kimi.toml"
        raw = (FIXTURES / "kimi_config.toml").read_text(encoding="utf-8").replace(
            'api_key = "sk-fake-000000000000000000000000y4ml"', 'api_key = ""'
        )
        km.write_text(raw, encoding="utf-8")
        self.assertEqual(kimi.extract_probe_target(km, self.providers, fake)["api_key"], "")  # type: ignore[arg-type]

    def test_codex_write_plan_requires_key_and_writes_dpapi_bearer(self) -> None:
        class FakeStore:
            def __init__(self, values: dict[str, str]) -> None:
                self._values = values

            def get(self, name: str) -> str | None:
                return self._values.get(name)

            def all_values(self) -> list[str]:
                return list(self._values.values())

        cfg = self.tmp_dir / "config.toml"
        shutil.copy2(FIXTURES / "codex_config.toml", cfg)
        preset = self.presets["codex"]["volc-kimi-k2.7-code"]
        provider = self.providers[preset.provider]

        with mock.patch.dict(os.environ, {"ARK_API_KEY": ""}):
            with self.assertRaises(ValueError) as ctx:
                codex.build_write_plan(cfg, preset, provider, self.providers, FakeStore({}))  # type: ignore[arg-type]
            self.assertIn("缺少", str(ctx.exception))

        fake = FakeStore({"volc_ark": "ark-dpapi-only-00001234"})
        with mock.patch.dict(os.environ, {"ARK_API_KEY": ""}):
            plan = codex.build_write_plan(cfg, preset, provider, self.providers, fake)  # type: ignore[arg-type]
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        parsed = tomllib.loads(plan.new_bytes.decode("utf-8"))
        blk = parsed["model_providers"]["volcengine-coding-plan"]
        self.assertEqual(blk["experimental_bearer_token"], "ark-dpapi-only-00001234")
        self.assertNotIn("env_key", blk)
        self.assertEqual(plan.secret_status, "set")
        self.assertIn("ark-dpapi-only-00001234", plan.extra_secrets)

        fresh = self.tmp_dir / "fresh_codex.toml"
        with mock.patch.dict(os.environ, {"ARK_API_KEY": ""}):
            plan_new = codex.build_write_plan(fresh, preset, provider, self.providers, fake)  # type: ignore[arg-type]
        self.assertEqual(plan_new.verify_fn(plan_new.new_bytes), [])
        new_parsed = tomllib.loads(plan_new.new_bytes.decode("utf-8"))
        new_blk = new_parsed["model_providers"]["volcengine-coding-plan"]
        self.assertEqual(new_blk["experimental_bearer_token"], "ark-dpapi-only-00001234")
        self.assertNotIn("env_key", new_blk)


if __name__ == "__main__":
    unittest.main()
