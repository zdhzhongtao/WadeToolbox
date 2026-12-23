import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.cli import main
from aicli.paths import get_paths
from aicli.secrets import is_dpapi_available


class TestCliIntegration(unittest.TestCase):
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

        self.paths.claude_settings.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_settings.json", self.paths.claude_settings)
        self.paths.codex_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_config.toml", self.paths.codex_config)
        self.paths.kimi_config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_config.toml", self.paths.kimi_config)

        cc_proj = self.paths.claude_projects / "demo"
        cc_proj.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_proj / "sess.jsonl")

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

    def test_end_to_end_cli_flow(self) -> None:
        code, out, _ = self._run(["status", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data), 5)
        self.assertNotIn("sk-fake-0000000000000000000000001234", out)

        code, out, _ = self._run(["providers", "--check"])
        self.assertEqual(code, 0)
        self.assertIn("全部预设通过", out)

        # Dry-run use does not change file
        orig = self.paths.claude_settings.read_bytes()
        code, out, _ = self._run(["use", "claude", "ds-pro-1m", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig)

        # Apply use with --yes then restore
        code, out, _ = self._run(["use", "claude", "ds-pro-1m", "--yes"])
        self.assertEqual(code, 0)
        self.assertIn(b"deepseek-v4-pro[1m]", self.paths.claude_settings.read_bytes())

        code, out, _ = self._run(["restore", "claude", "--yes"])
        self.assertEqual(code, 0)
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig)

        # Secrets import & list (Windows DPAPI)
        if is_dpapi_available():
            code, out, _ = self._run(["secrets", "import", "--yes", "--json"])
            self.assertEqual(code, 0)
            imp = json.loads(out)
            self.assertTrue(imp["applied"])
            # deepseek_native differs between claude (...1234) and codex/kimi (...53e0) -> skipped
            self.assertEqual(imp["imported"], 2)
            self.assertNotIn("sk-fake-0000000000000000000000001234", out)
            self.assertNotIn("sk-fake-00000000000000000000000053e0", out)
            conflict_map = {c["name"]: c for c in imp["conflicts"]}
            self.assertIn("deepseek_native", conflict_map)
            self.assertEqual(conflict_map["deepseek_native"]["reason"], "source_conflict")
            self.assertEqual(len(conflict_map["deepseek_native"]["candidates"]), 3)
            masked_values = {c["masked"] for c in conflict_map["deepseek_native"]["candidates"]}
            self.assertEqual(masked_values, {"****1234", "****53e0"})
            code, out, _ = self._run(["secrets", "list"])
            self.assertEqual(code, 0)
            self.assertIn("****08d0", out)
            self.assertIn("****y4ml", out)
            self.assertNotIn("deepseek_native", out)

        # Usage & report
        code, out, _ = self._run(["usage", "--by", "model", "--json"])
        self.assertEqual(code, 0)
        usage_obj = json.loads(out)
        self.assertEqual(usage_obj["totals"]["cost_label"], "未配置价格")

        code, out, _ = self._run(["report", "--no-open", "--json"])
        self.assertEqual(code, 0)
        rep = json.loads(out)
        self.assertTrue(Path(rep["report_path"]).exists())

        # Doctor (via CLI + isolated legacy script drift check)
        code, out, _ = self._run(["doctor", "--json"])
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertTrue(doc["ok"])

        from aicli.doctor import run_doctor
        fake_cc_script = self.root / "switch_cc_model.ps1"
        fake_cc_script.write_text('$M = @{\n  ONLY_OTHER = "other-model"\n}\n', encoding="utf-8")
        doc_drift = run_doctor(self.paths, legacy_scripts={"claude": fake_cc_script})
        self.assertIs(doc_drift["tools"]["claude"]["legacy_drift"]["in_legacy_script"], False)

    @unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
    def test_secrets_import_does_not_overwrite_existing_without_flag(self) -> None:
        from aicli.secrets import SecretStore

        env_name = "AICLI_TEST_EXISTING_SECRET"
        os.environ[env_name] = "ark-existing-value-9999"
        try:
            code, out, _ = self._run(["secrets", "set", "volc_ark", "--from-env", env_name])
            self.assertEqual(code, 0)
            self.assertIn("****9999", out)

            store = SecretStore(self.paths.secrets_path)
            code, out, _ = self._run(["secrets", "import", "--yes", "--json"])
            self.assertEqual(code, 0)
            imp = json.loads(out)
            self.assertTrue(imp["applied"])
            # mimo imported; deepseek_native source-conflict; volc_ark existing differs -> skipped
            self.assertEqual(imp["imported"], 1)
            conflict_map = {c["name"]: c for c in imp["conflicts"]}
            self.assertEqual(conflict_map["volc_ark"]["reason"], "existing_differs")
            self.assertEqual(conflict_map["volc_ark"]["existing_masked"], "****9999")
            self.assertIn("deepseek_native", conflict_map)
            self.assertEqual(store.get("volc_ark"), "ark-existing-value-9999")
            self.assertEqual(store.get("deepseek_native"), None)

            # --overwrite explicitly replaces an existing different value (still reported as conflict)
            code, out, _ = self._run(["secrets", "import", "--yes", "--overwrite", "--json"])
            self.assertEqual(code, 0)
            imp2 = json.loads(out)
            self.assertEqual(imp2["imported"], 1)
            self.assertEqual(imp2["overwritten"], 1)
            self.assertEqual(store.get("volc_ark"), "ark-fake-00000000000000000000000008d0")
            # source conflicts are never auto-resolved even with --overwrite
            self.assertEqual(store.get("deepseek_native"), None)
        finally:
            os.environ.pop(env_name, None)


if __name__ == "__main__":
    unittest.main()
