import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.paths import get_paths
from aicli.providers import load_catalog
from aicli.secrets import SecretStore
from aicli.specs import claude
from aicli.writer import MAX_BACKUPS_PER_TOOL, apply_write_plan, create_backup, list_backups, restore_backup


class TestWriterAndRestore(unittest.TestCase):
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
        self.providers, self.presets = load_catalog()
        self.store = SecretStore(self.paths.secrets_path)

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_dry_run_does_not_modify_file_or_mtime(self) -> None:
        orig_bytes = self.paths.claude_settings.read_bytes()
        orig_mtime = self.paths.claude_settings.stat().st_mtime_ns
        preset = self.presets["claude"]["ds-pro-1m"]
        plan = claude.build_write_plan(
            self.paths.claude_settings, preset, self.providers[preset.provider], self.providers, self.store
        )
        res = apply_write_plan(self.paths, plan, yes=False, dry_run=True)
        self.assertTrue(res.ok)
        self.assertTrue(res.changed)
        self.assertFalse(res.applied)
        self.assertNotIn("sk-fake-0000000000000000000000001234", res.diff)
        self.assertIn("****1234", res.diff) if "ANTHROPIC_AUTH_TOKEN" in res.diff else None
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig_bytes)
        self.assertEqual(self.paths.claude_settings.stat().st_mtime_ns, orig_mtime)

    def test_apply_verify_rollback_on_failure(self) -> None:
        orig_bytes = self.paths.claude_settings.read_bytes()
        preset = self.presets["claude"]["ds-pro-1m"]
        plan = claude.build_write_plan(
            self.paths.claude_settings, preset, self.providers[preset.provider], self.providers, self.store
        )
        # Inject corrupted bytes to force read-back verification failure
        res = apply_write_plan(
            self.paths,
            plan,
            yes=True,
            override_write_bytes=b"{not valid json",
        )
        self.assertFalse(res.ok)
        self.assertTrue(res.rolled_back)
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig_bytes)

    def test_apply_external_change_guard_and_restore_roundtrip(self) -> None:
        orig_bytes = self.paths.claude_settings.read_bytes()
        preset = self.presets["claude"]["ds-pro-1m"]
        plan = claude.build_write_plan(
            self.paths.claude_settings, preset, self.providers[preset.provider], self.providers, self.store
        )
        res = apply_write_plan(self.paths, plan, yes=True)
        self.assertTrue(res.ok)
        self.assertTrue(res.applied)
        self.assertIsNotNone(res.backup_id)

        # History log must never contain plaintext key
        hist_text = self.paths.history_log_path.read_text(encoding="utf-8")
        self.assertNotIn("sk-fake-0000000000000000000000001234", hist_text)

        # Simulate external modification by old script
        mod_bytes = self.paths.claude_settings.read_bytes().replace(b'"dark"', b'"light"')
        self.paths.claude_settings.write_bytes(mod_bytes)
        preset2 = self.presets["claude"]["ds-flash-1m"]
        plan2 = claude.build_write_plan(
            self.paths.claude_settings, preset2, self.providers[preset2.provider], self.providers, self.store
        )
        blocked = apply_write_plan(self.paths, plan2, yes=True, force=False)
        self.assertFalse(blocked.ok)
        self.assertTrue(blocked.external_modified)
        self.assertEqual(self.paths.claude_settings.read_bytes(), mod_bytes)

        # Force overwrite succeeds
        forced = apply_write_plan(self.paths, plan2, yes=True, force=True)
        self.assertTrue(forced.ok)
        self.assertTrue(forced.applied)

        # Restore back to initial backup: must match byte-for-byte AND backup pre-restore state
        pre_restore_bytes = self.paths.claude_settings.read_bytes()
        count_before = len(list_backups(self.paths, "claude"))
        r_res = restore_backup(self.paths, "claude", res.backup_id, yes=True)
        self.assertTrue(r_res.ok)
        self.assertTrue(r_res.applied)
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig_bytes)
        self.assertIsNotNone(r_res.pre_restore_backup_id)
        backups_after = list_backups(self.paths, "claude")
        self.assertEqual(len(backups_after), count_before + 1)
        pre_bk = next(b for b in backups_after if b.backup_id == r_res.pre_restore_backup_id)
        self.assertEqual(pre_bk.file_path.read_bytes(), pre_restore_bytes)

    def test_backup_retention_limit(self) -> None:
        for _ in range(MAX_BACKUPS_PER_TOOL + 5):
            create_backup(self.paths, "claude", self.paths.claude_settings)
        self.assertEqual(len(list_backups(self.paths, "claude")), MAX_BACKUPS_PER_TOOL)


if __name__ == "__main__":
    unittest.main()
