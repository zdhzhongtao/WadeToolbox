"""Unit tests for N:N key vault (master KeyAccounts) and per-Agent supplier cards (CC Switch model)."""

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
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT.parents[1] / "src"))  # WadeToolbox/cli/src for wadehub.manifest

from aicli.cli import main as cli_main
from aicli.keys import (
    KeysError,
    add_key_account,
    add_profile,
    create_card,
    dedupe_keys,
    delete_profile,
    distribute_key_to_tools,
    duplicate_card,
    list_profiles,
    load_catalog,
    load_registry,
    save_registry,
    set_key_account,
    update_profile,
    use_profile,
)
from aicli.overview import build_overview
from aicli.paths import get_paths
from aicli.secrets import SecretStore, is_dpapi_available
from aicli.sync_tools import cleanup_stale_sync_artifacts, sync_from_agent
from wadehub.manifest import load_manifest_file

_CLEAR_ENV_KEYS = (
    "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "MOONSHOT_API_KEY",
    "KIMI_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "ZHIPU_API_KEY", "BIGMODEL_API_KEY",
)


@unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
class TestNNKeyVault(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aicli-nn-test-")
        base = Path(self._tmp.name)
        clean_env = {k: "" for k in _CLEAR_ENV_KEYS}
        clean_env.update({
            "AICLI_HOME": str(base / "home"),
            "AICLI_APPDATA_DIR": str(base / "appdata"),
            "AICLI_LOCALAPPDATA_DIR": str(base / "local"),
        })
        self._env_patch = mock.patch.dict(os.environ, clean_env, clear=False)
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

    def _run_json(self, argv: list[str]) -> dict:
        code, out, err = self._run_cli(list(argv) + ["--json"])
        self.assertEqual(code, 0, f"{argv} failed: {out}\n{err}")
        return json.loads(out)

    def test_master_labels_and_card_override_inheritance(self) -> None:
        ka = "sk-deepseek-account-a-1111aaaa"
        kb = "sk-deepseek-account-b-2222bbbb"
        p1 = add_profile(self.paths, alias="DeepSeek 原生", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=ka)
        p2 = add_profile(self.paths, alias="DeepSeek 原生", tool="codex", provider_id="deepseek", preset_name="ds-v4-flash", api_key=ka)
        p3 = add_profile(self.paths, alias="DeepSeek 原生", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=kb)

        lp = list_profiles(self.paths)
        self.assertEqual(len(lp["key_accounts"]), 2)
        labels = sorted(a["label"] for a in lp["key_accounts"])
        self.assertEqual(len(set(labels)), 2)
        self.assertNotIn("共享 Key", " ".join(labels))
        self.assertFalse(any("(" in l or "（" in l for l in labels))

        acc_a = next(a for a in lp["key_accounts"] if any(c["id"] == p1.id for c in a["cards"]))
        res = set_key_account(self.paths, key_fingerprint=acc_a["key_fingerprint"], label="DeepSeek-结算A")
        self.assertTrue(res["ok"])
        lp2 = list_profiles(self.paths)
        card_a1 = next(p for p in lp2["profiles"] if p["id"] == p1.id)
        card_a2 = next(p for p in lp2["profiles"] if p["id"] == p2.id)
        self.assertEqual(card_a1["alias"], "DeepSeek-结算A")
        self.assertEqual(card_a2["alias"], "DeepSeek-结算A")
        self.assertEqual(card_a1["secret_name"], card_a2["secret_name"])

        # custom_name override on one card only
        update_profile(self.paths, p1.id, custom_name="Claude-结算A专用")
        lp3 = list_profiles(self.paths)
        self.assertEqual(next(p for p in lp3["profiles"] if p["id"] == p1.id)["alias"], "Claude-结算A专用")
        self.assertEqual(next(p for p in lp3["profiles"] if p["id"] == p2.id)["alias"], "DeepSeek-结算A")

        # update_profile --alias also changes card display name (CLI compatibility)
        update_profile(self.paths, p1.id, alias="别名直改")
        self.assertEqual(next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == p1.id)["alias"], "别名直改")

        # clear custom_name -> back to master label
        update_profile(self.paths, p1.id, custom_name="")
        self.assertEqual(next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == p1.id)["alias"], "DeepSeek-结算A")
        self.assertEqual(next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == p3.id)["alias"] == "DeepSeek-结算A", False)

    def test_create_duplicate_delete_card_and_shared_secret_safety(self) -> None:
        ka = "sk-shared-vault-key-99990000"
        acc = add_key_account(self.paths, label="DeepSeek 结算X", provider="deepseek", api_key=ka, notes="结算备注")
        self.assertTrue(acc["created"])
        fp = acc["key_fingerprint"]
        self.assertEqual(list_profiles(self.paths)["profiles"], [])  # standalone vault key has no cards yet

        c1 = create_card(self.paths, tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", key_fingerprint=fp)
        c2 = create_card(self.paths, tool="codex", provider_id="deepseek", preset_name="ds-v4-flash", key_fingerprint=fp)
        self.assertEqual(c1.secret_name, c2.secret_name)
        self.assertEqual(c1.custom_name, "")

        dup = duplicate_card(self.paths, c2.id)
        self.assertTrue(dup["ok"])
        self.assertIn("副本", dup["profile"]["display_alias"])
        dup_id = dup["id"]

        # Editing shared slot key via update_profile(api_key=...) isolates ONLY that card into a fresh slot
        update_profile(self.paths, dup_id, api_key="sk-new-isolated-key-7777")
        store = SecretStore(self.paths.secrets_path)
        self.assertEqual(store.get(c1.secret_name), ka)
        lp = list_profiles(self.paths)
        p_dup = next(p for p in lp["profiles"] if p["id"] == dup_id)
        p_c1 = next(p for p in lp["profiles"] if p["id"] == c1.id)
        self.assertNotEqual(p_dup["secret_name"], p_c1["secret_name"])
        self.assertEqual(p_dup["secret_masked"], "****7777")
        self.assertEqual(p_c1["secret_masked"], "****0000")

        # delete_profile keeps master and shared secret slots intact
        self.assertTrue(delete_profile(self.paths, c2.id))
        self.assertEqual(store.get(c1.secret_name), ka)
        self.assertIsNotNone(store.get(p_dup["secret_name"]))
        self.assertEqual(len(list_profiles(self.paths)["key_accounts"]), 2)

        # link_fingerprint rebinds card to another vault key
        update_profile(self.paths, c1.id, link_fingerprint=p_dup["key_fingerprint"])
        c1_new = next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == c1.id)
        self.assertEqual(c1_new["key_fingerprint"], p_dup["key_fingerprint"])
        self.assertEqual(c1_new["secret_masked"], "****7777")

    def test_set_key_account_notes_only_and_duplicate_label_and_rotation(self) -> None:
        k1 = "sk-rot-key-one-55556666"
        k2 = "sk-rot-key-two-77778888"
        add_key_account(self.paths, label="结算一号", provider="deepseek", api_key=k1)
        a2 = add_key_account(self.paths, label="结算二号", provider="deepseek", api_key=k2)
        # notes-only save regression test
        res = set_key_account(self.paths, key_fingerprint=k2 and next(
            a["key_fingerprint"] for a in list_profiles(self.paths)["key_accounts"] if a["label"] == "结算二号"
        ), notes="按月账单")
        self.assertTrue(res["ok"])
        self.assertEqual(next(a for a in list_profiles(self.paths)["key_accounts"] if a["label"] == "结算二号")["notes"], "按月账单")

        # duplicate label rejected
        acc2_fp = next(a["key_fingerprint"] for a in list_profiles(self.paths)["key_accounts"] if a["label"] == "结算二号")
        with self.assertRaises(KeysError):
            set_key_account(self.paths, key_fingerprint=acc2_fp, label="结算一号")

        # duplicate physical key returns existing master without duplicating
        dup_res = add_key_account(self.paths, label="随便另一个名", provider="deepseek", api_key=k1)
        self.assertFalse(dup_res["created"])
        self.assertEqual(len(list_profiles(self.paths)["key_accounts"]), 2)

        # rotate key value via set_key_account propagates to bound cards
        c = create_card(self.paths, tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", key_fingerprint=acc2_fp)
        r = set_key_account(self.paths, key_fingerprint=acc2_fp, new_api_key="sk-rotated-new-value-123456")
        self.assertTrue(r["ok"])
        card_after = next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == c.id)
        self.assertEqual(card_after["secret_masked"], "****3456")

    def test_distribute_key_to_tools_dry_run_and_apply(self) -> None:
        ka = "sk-dist-deepseek-aaaa1111"
        acc = add_key_account(self.paths, label="DeepSeek 分发主号", provider="deepseek", api_key=ka)
        fp = acc["key_fingerprint"]
        cards_before = list_profiles(self.paths)["profiles"]

        dry = distribute_key_to_tools(self.paths, key_fingerprint=fp, tools=["claude", "codex"], dry_run=True)
        self.assertTrue(dry["ok"], dry)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(list_profiles(self.paths)["profiles"], cards_before)
        self.assertIn("diff", dry)

        applied = distribute_key_to_tools(self.paths, key_fingerprint=fp, tools=["claude", "codex"], yes=True)
        self.assertTrue(applied["ok"], applied)
        self.assertTrue(applied["applied"])
        self.assertEqual(len(applied["results"]), 2)  # no duplicate entries
        self.assertEqual(len(list_profiles(self.paths)["profiles"]), 2)

        # Gemini has no DeepSeek preset -> single unsupported entry, no crash
        gem = distribute_key_to_tools(self.paths, key_fingerprint=fp, tools=["gemini"], yes=True)
        gem_rows = [r for r in gem["results"] if r["tool"] == "gemini"]
        self.assertEqual(len(gem_rows), 1)
        self.assertFalse(gem_rows[0]["ok"])
        self.assertEqual(gem_rows[0]["status"], "unsupported")
        # unsupported target must not create a broken card
        self.assertFalse(any(p["tool"] == "gemini" for p in list_profiles(self.paths)["profiles"]))

    def test_sync_from_claude_maps_flash_1m_to_builtin_ds_v4_flash(self) -> None:
        k = "sk-sync-main-key-33334444"
        claude_card = add_profile(self.paths, alias="DeepSeek 官方", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=k)
        use_profile(self.paths, claude_card.id, yes=True)

        dry = sync_from_agent(self.paths, "claude", targets=["codex", "kimi"], dry_run=True)
        self.assertTrue(dry["ok"], dry)
        for r in dry["results"]:
            self.assertEqual(r["status"], "planned")
            self.assertEqual(r["preset"], "ds-v4-flash")
            self.assertFalse(r["synthesized"])

        applied = sync_from_agent(self.paths, "claude", targets=["codex", "kimi"], yes=True)
        self.assertTrue(applied["ok"], applied)
        for r in applied["results"]:
            self.assertEqual(r["status"], "synced", r)
            self.assertEqual(r["preset"], "ds-v4-flash")
            self.assertFalse(r["synthesized"])

        _, presets = load_catalog(self.paths.config_path)
        self.assertNotIn("deepseek-deepseek-flash", presets["codex"])
        self.assertNotIn("deepseek-deepseek-flash", presets["kimi"])
        codex_cfg = tomllib.loads(self.paths.codex_config.read_text(encoding="utf-8"))
        self.assertEqual(codex_cfg["model"], "deepseek-v4-flash")
        kimi_cfg = tomllib.loads(self.paths.kimi_config.read_text(encoding="utf-8"))
        self.assertEqual(kimi_cfg["default_model"], "deepseek-v4-flash-official")

        # N:N safety: running sync does NOT overwrite existing cards' custom preset/alias on target
        existing_cx = [p for p in list_profiles(self.paths)["profiles"] if p["tool"] == "codex" and p["key_fingerprint"]]
        self.assertTrue(all(p["preset"] == "ds-v4-flash" for p in existing_cx))

    def test_cleanup_stale_sync_artifacts_and_default_model_guard(self) -> None:
        k = "sk-clean-stale-12341234"
        c = add_profile(self.paths, alias="DeepSeek", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=k)
        use_profile(self.paths, c.id, yes=True)
        sync_from_agent(self.paths, "claude", targets=["codex", "kimi"], yes=True)

        # Inject dirty custom presets into AiCliConsole config.toml and dirty Kimi model block
        dirty_cfg = (
            '[presets.codex.deepseek-deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n\n'
            '[presets.kimi.deepseek-deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n\n'
        )
        self.paths.config_path.write_text(dirty_cfg, encoding="utf-8")
        reg = load_registry(self.paths.keys_path)
        reg["profiles"].append({
            "id": "codex-dirty", "alias": "脏预设卡", "tool": "codex", "provider": "deepseek",
            "preset": "deepseek-deepseek-flash", "priority": 50, "enabled": True, "notes": "",
            "secret_name": c.secret_name, "created_at": "2026-01-01T00:00:00", "updated_at": "2026-01-01T00:00:00",
            "key_fingerprint": c.key_fingerprint, "custom_name": "",
        })
        save_registry(self.paths.keys_path, reg)

        kimi_text = self.paths.kimi_config.read_text(encoding="utf-8")
        # Force external-modified dirty model block, default_model currently deepseek-v4-flash-official
        self.paths.kimi_config.write_text(kimi_text + '\n[models.deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n', encoding="utf-8")

        prev = cleanup_stale_sync_artifacts(self.paths, dry_run=True)
        self.assertTrue(prev["ok"])
        self.assertIn("deepseek-deepseek-flash", self.paths.config_path.read_text(encoding="utf-8"))

        applied = cleanup_stale_sync_artifacts(self.paths, yes=True, force=True)
        self.assertTrue(applied["ok"], applied)
        self.assertNotIn("deepseek-deepseek-flash", self.paths.config_path.read_text(encoding="utf-8"))
        after_kimi = self.paths.kimi_config.read_text(encoding="utf-8")
        self.assertNotIn("[models.deepseek-flash]", after_kimi)
        self.assertIn("deepseek-v4-flash-official", after_kimi)
        codex_card_fixed = next(p for p in list_profiles(self.paths)["profiles"] if p["id"] == "codex-dirty")
        self.assertEqual(codex_card_fixed["preset"], "ds-v4-flash")

        # Guard: when default_model == stale model, block must be preserved
        self.paths.kimi_config.write_text(
            'default_model = "deepseek-flash"\n\n[models.deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n',
            encoding="utf-8",
        )
        guarded = cleanup_stale_sync_artifacts(self.paths, yes=True, force=True)
        self.assertTrue(guarded["ok"])
        self.assertIn("[models.deepseek-flash]", self.paths.kimi_config.read_text(encoding="utf-8"))

    def test_sync_ignores_preexisting_dirty_preset_with_anthropic_alias(self) -> None:
        """Even if dirty preset deepseek-deepseek-flash (model=deepseek-flash) already exists on disk,
        syncing Claude deepseek-flash[1m] to Codex/Kimi must pick built-in ds-v4-flash."""
        k = "sk-dirty-existing-00001111"
        c = add_profile(self.paths, alias="DeepSeek", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=k)
        use_profile(self.paths, c.id, yes=True)
        # Dirty preset already on disk referencing card on codex
        c_dirty_card = add_profile(self.paths, alias="脏卡", tool="codex", provider_id="deepseek", preset_name="ds-v4-flash", api_key=k)
        self.paths.config_path.write_text(
            '[presets.codex.deepseek-deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n\n'
            '[presets.kimi.deepseek-deepseek-flash]\nprovider = "deepseek"\nmodel = "deepseek-flash"\n',
            encoding="utf-8",
        )
        update_profile(self.paths, c_dirty_card.id, preset="deepseek-deepseek-flash")

        # Dry-run cleanup must propose fixing card preset to ds-v4-flash (not itself)
        c_prev = cleanup_stale_sync_artifacts(self.paths, dry_run=True)
        fix_actions = [a for a in c_prev["actions"] if a["kind"] == "card_preset_fixed"]
        self.assertTrue(fix_actions)
        self.assertTrue(all(a["to"] == "ds-v4-flash" for a in fix_actions), fix_actions)

        # Sync directly WITHOUT running cleanup first must still map to built-in ds-v4-flash
        s_res = sync_from_agent(self.paths, "claude", targets=["codex", "kimi"], dry_run=True)
        self.assertTrue(s_res["ok"], s_res)
        self.assertFalse(s_res.get("warnings"), s_res.get("warnings"))
        for r in s_res["results"]:
            self.assertEqual(r["preset"], "ds-v4-flash", r)
            self.assertFalse(r["synthesized"])
            self.assertEqual(r["model"], "deepseek-v4-flash")

    def test_cli_nn_commands_and_overview_workbench_tab(self) -> None:
        self._run_json(["keys", "account-add", "--label", "DeepSeek 结算A", "--provider", "deepseek", "--api-key", "sk-cli-nn-key-11112222"])
        accs = self._run_json(["keys", "list"])["key_accounts"]
        self.assertEqual(len(accs), 1)
        fp = accs[0]["key_fingerprint"]

        c1 = self._run_json(["keys", "card-add", "--tool", "claude", "--provider", "deepseek", "--preset", "ds-flash-1m", "--key-fingerprint", fp])
        self.assertTrue(c1["ok"])
        self._run_json(["keys", "card-add", "--tool", "codex", "--provider", "deepseek", "--preset", "ds-v4-flash", "--key-fingerprint", fp])

        al = self._run_json(["keys", "alias", "--fingerprint", fp[:8], "--label", "DeepSeek-结算A别名"])
        self.assertTrue(al["ok"])
        listed = self._run_json(["keys", "list"])["profiles"]
        self.assertTrue(all(p["alias"] == "DeepSeek-结算A别名" for p in listed))

        upd = self._run_json(["keys", "update", c1["id"], "--custom-name", "CC专用卡"])
        self.assertEqual(upd["profile"]["custom_name"], "CC专用卡")
        clr = self._run_json(["keys", "update", c1["id"], "--clear-custom-name"])
        self.assertEqual(clr["profile"]["custom_name"], "")
        lp = self._run_json(["keys", "list"])["profiles"]
        self.assertTrue(all(p["alias"] == "DeepSeek-结算A别名" for p in lp))

        dup = self._run_json(["keys", "card-duplicate", c1["id"]])
        self.assertTrue(dup["ok"])
        dl = self._run_json(["keys", "delete", dup["id"], "--yes"])
        self.assertTrue(dl["deleted"])
        self.assertEqual(len(self._run_json(["keys", "list"])["profiles"]), 2)

        d = self._run_json(["keys", "distribute", "--fingerprint", fp, "--tools", "claude,kimi", "--dry-run"])
        self.assertTrue(d["dry_run"])
        self.assertEqual(len(d["results"]), 2)

        # keys use records workbench_tab and overview echoes it
        u = self._run_json(["keys", "use", c1["id"], "--yes"])
        self.assertTrue(u["ok"], u)
        ov = self._run_json(["overview", "--no-sync"])
        self.assertEqual(ov["workbench_tab"], "claude")
        self.assertTrue(all("label" in item for item in ov["keys"]["lineage"]))
        lin = self._run_json(["keys", "lineage"])
        self.assertTrue(all("label" in item for item in lin["items"]))

    def test_manifest_and_dashboard_safety_contracts(self) -> None:
        m_path = ROOT / "web_manifest.json"
        data, errs = load_manifest_file(m_path)
        self.assertEqual(errs, [])
        self.assertIsNotNone(data)
        by_id = {c["id"]: c for c in data["commands"]}
        for cid in ("keys-set-alias", "keys-card-add", "keys-card-duplicate", "keys-distribute", "keys-account-add", "keys-cleanup-stale"):
            self.assertIn(cid, by_id)
            self.assertFalse(by_id[cid].get("menu", True), cid)
        self.assertEqual(by_id["keys-dedupe"]["mode"], "write")
        self.assertIn("绝不删除", by_id["keys-dedupe"]["description"])
        for cid in ("keys-set-alias", "keys-card-add", "keys-card-duplicate", "keys-account-add"):
            for p in by_id[cid]["params"]:
                if p["name"] == "api_key":
                    self.assertTrue(p.get("sensitive"))
        dist_tools = next(p for p in by_id["keys-distribute"]["params"] if p["name"] == "tools")
        self.assertTrue(dist_tools["multiple"])
        self.assertEqual(dist_tools["join"], ",")

        js = (ROOT / "webui" / "views" / "dashboard.js").read_text(encoding="utf-8")
        for bad in ("innerHTML", "outerHTML", "prompt(", "confirm("):
            self.assertNotIn(bad, js)
        self.assertIn("supplier-grid", js)
        self.assertIn("key-vault-table", js)
        self.assertIn("keys-distribute", js)
        self.assertIn("keys-set-alias", js)
        self.assertIn("keys-card-add", js)


if __name__ == "__main__":
    unittest.main()
