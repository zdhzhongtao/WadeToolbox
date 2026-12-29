"""Unit tests for P0 sort contracts, P1 key dedupe, P2 key lineage and P3 sync-from enhancements."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "chat"
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.search import list_sessions, search_messages
from aicli.chat.sync import sync_chat_index
from aicli.chat.view import build_chat_view
from aicli.cli import main as cli_main
from aicli.keys import (
    add_profile,
    build_key_lineage,
    dedupe_keys,
    discover_keys,
    key_fingerprint,
    list_profiles,
    load_registry,
    save_registry,
    set_profile_secret,
    use_profile,
)
from aicli.memory.service import add_memory
from aicli.memory.view import build_memory_view
from aicli.overview import build_overview
from aicli.paths import get_paths
from aicli.secrets import SecretStore
from aicli.sync_tools import sync_from_agent
from aicli.usage import UsageEvent
from aicli.usage.store import UsageStore

_CLEAR_ENV_KEYS = (
    "DEEPSEEK_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "MOONSHOT_API_KEY",
    "KIMI_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "ZHIPU_API_KEY",
    "BIGMODEL_API_KEY",
)


def _utc_ms(hour: int, minute: int = 0, day: int = 1) -> str:
    return f"2026-12-{day:02d}T{hour:02d}:{minute:02d}:00.000Z"


def _make_event(tool: str, eid: str, ts_utc: str, model: str = "deepseek-v4-pro", tokens: int = 100) -> UsageEvent:
    return UsageEvent(
        tool=tool,
        session_id=f"sess-{tool}-{eid}",
        event_id=eid,
        agent_id="main",
        model=model,
        ts_utc=ts_utc,
        local_date=ts_utc[:10],
        cwd="C:/demo",
        project="demo",
        input_tokens=tokens,
        output_tokens=10,
        cache_read_tokens=0,
        cache_write_tokens=0,
        source_file="test.jsonl",
    )


class TestKeyGovernanceAndSort(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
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

    # ------------------------------------------------------------------ P1

    def test_key_fingerprint_and_shared_identity_fields(self) -> None:
        self.assertEqual(key_fingerprint(None), "")
        self.assertEqual(key_fingerprint("   "), "")
        raw = "sk-fingerprint-test-0123456789"
        fp = key_fingerprint(raw)
        self.assertEqual(len(fp), 12)
        self.assertEqual(fp, hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12])
        self.assertEqual(key_fingerprint(f"  secret={raw}  "), fp)
        self.assertEqual(key_fingerprint(f"api_key={raw}"), fp)

        p_claude = add_profile(
            self.paths, alias="共享-Claude", tool="claude", provider_id="deepseek",
            preset_name="ds-flash-1m", api_key=raw,
        )
        p_codex = add_profile(
            self.paths, alias="共享-Codex", tool="codex", provider_id="deepseek",
            preset_name="ds-v4-flash", api_key=f"secret={raw}",
        )
        self.assertEqual(p_claude.key_fingerprint, fp)
        self.assertEqual(p_codex.key_fingerprint, fp)

        listed = list_profiles(self.paths)
        self.assertEqual(listed["unique_key_count"], 1)
        by_id = {p["id"]: p for p in listed["profiles"]}
        self.assertEqual(by_id[p_claude.id]["shared_agents"], ["claude", "codex"])
        self.assertEqual(by_id[p_codex.id]["shared_count"], 2)

        # Use Claude profile -> history.jsonl gets fingerprint metadata, active_tools reflects cross-agent sharing
        res = use_profile(self.paths, p_claude.id, yes=True)
        self.assertTrue(res["ok"], res)
        hist_raw = self.paths.history_log_path.read_text(encoding="utf-8")
        self.assertNotIn(raw, hist_raw)
        hist_entries = [json.loads(line) for line in hist_raw.splitlines() if line.strip()]
        self.assertEqual(hist_entries[-1]["key_fingerprint"], fp)
        self.assertEqual(hist_entries[-1]["profile_id"], p_claude.id)
        self.assertEqual(hist_entries[-1]["source_action"], "keys-use")

        listed2 = list_profiles(self.paths)
        by_id2 = {p["id"]: p for p in listed2["profiles"]}
        self.assertIn("claude", by_id2[p_claude.id]["active_tools"])
        self.assertEqual(by_id2[p_claude.id]["active_tools"], by_id2[p_codex.id]["active_tools"])

    def test_discover_keys_dedupes_globally_by_physical_value(self) -> None:
        shared = "sk-global-shared-deepseek-778899"
        # Put the SAME key into claude and codex config files
        from aicli.specs import build_write_plan
        from aicli.providers import load_catalog
        providers, presets = load_catalog(self.paths.config_path)
        ps_claude = presets["claude"]["ds-flash-1m"]
        ps_codex = presets["codex"]["ds-v4-flash"]
        SecretStore(self.paths.secrets_path).set("tmp:seed", shared)
        store = SecretStore(self.paths.secrets_path)
        # Write directly via plans with secret_override
        plan_c = build_write_plan("claude", self.paths.claude_settings, ps_claude, providers[ps_claude.provider], providers, store, secret_override=shared)
        plan_x = build_write_plan("codex", self.paths.codex_config, ps_codex, providers[ps_codex.provider], providers, store, secret_override=shared)
        for plan in (plan_c, plan_x):
            from aicli.writer import apply_write_plan
            wr = apply_write_plan(self.paths, plan, yes=True)
            self.assertTrue(wr.ok, wr.message)

        preview = discover_keys(self.paths, dry_run=True, include_env=False, legacy_scripts={})
        matching = [i for i in preview["items"] if i["key_fingerprint"] == key_fingerprint(shared)]
        self.assertEqual(len(matching), 1)
        self.assertEqual(set(matching[0]["tools_found"]), {"claude", "codex"})

        applied = discover_keys(self.paths, yes=True, include_env=False, legacy_scripts={})
        self.assertTrue(applied["applied"])
        fps = [p["key_fingerprint"] for p in list_profiles(self.paths)["profiles"]]
        self.assertEqual(fps.count(key_fingerprint(shared)), 1)

        again = discover_keys(self.paths, yes=True, include_env=False, legacy_scripts={})
        self.assertEqual(again["imported"], 0)

    def test_dedupe_keys_dry_run_then_apply_backup_alias_and_orphan_cleanup(self) -> None:
        """N:N slot-only dedupe: never drops cards, unifies shared secret_name slots and removes orphan slots."""
        k1 = "sk-dedupe-shared-key-aaaa1111"
        k2 = "sk-dedupe-other-key-bbbb2222"
        p1 = add_profile(self.paths, alias="主档A", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=k1)
        p2 = add_profile(self.paths, alias="别名B-Codex", tool="codex", provider_id="deepseek", preset_name="ds-v4-flash", api_key=k1)
        p3 = add_profile(self.paths, alias="同Agent第二张卡", tool="claude", provider_id="deepseek", preset_name="ds-pro-1m", api_key=k1)
        p4 = add_profile(self.paths, alias="独立Key", tool="kimi", provider_id="deepseek", preset_name="ds-v4-pro", api_key=k2)
        store = SecretStore(self.paths.secrets_path)
        # Simulate a legacy divergent slot holding the same physical key on p3
        reg0 = load_registry(self.paths.keys_path)
        for raw in reg0["profiles"]:
            if raw["id"] == p3.id:
                raw["secret_name"] = "key:legacy-p3-slot"
        save_registry(self.paths.keys_path, reg0)
        store.set("key:legacy-p3-slot", k1)
        self.assertEqual(store.get("key:legacy-p3-slot"), k1)

        # Default (no yes) = dry run preview, no disk mutation
        prev = dedupe_keys(self.paths)
        self.assertFalse(prev["applied"])
        self.assertTrue(prev["dry_run"])
        self.assertTrue(prev["cards_preserved"])
        self.assertEqual(prev["profiles_before"], 4)
        self.assertEqual(prev["profiles_after"], 4)
        self.assertEqual(prev["unique_keys_before"], 2)
        self.assertEqual(prev["unique_keys"], 2)
        self.assertEqual(prev["merged_groups"], 1)
        self.assertIsNone(prev["backup_dir"])
        self.assertNotIn(k1, json.dumps(prev, ensure_ascii=False))
        self.assertNotIn(k2, json.dumps(prev, ensure_ascii=False))
        # Disk unchanged
        self.assertEqual(len(load_registry(self.paths.keys_path)["profiles"]), 4)
        self.assertIsNotNone(store.get("key:legacy-p3-slot"))

        applied = dedupe_keys(self.paths, yes=True)
        self.assertTrue(applied["applied"])
        self.assertIsNotNone(applied["backup_dir"])
        bdir = Path(applied["backup_dir"])
        self.assertTrue((bdir / "keys.json").is_file())
        self.assertTrue((bdir / "secrets.dat").is_file())
        self.assertEqual(applied["profiles_after"], 4)

        after_profiles = load_registry(self.paths.keys_path)["profiles"]
        self.assertEqual(len(after_profiles), 4)
        fp1_rows = [r for r in after_profiles if r["key_fingerprint"] == key_fingerprint(k1)]
        self.assertEqual(len(fp1_rows), 3)  # all 3 cards for k1 preserved (claude x2 + codex x1)
        self.assertEqual({r["secret_name"] for r in fp1_rows}, {p1.secret_name})
        self.assertIsNone(store.get("key:legacy-p3-slot"))

        # Idempotent second run
        again = dedupe_keys(self.paths, yes=True)
        self.assertEqual(again["merged_groups"], 0)
        self.assertFalse(again["applied"])

    # ------------------------------------------------------- P2 history & lineage

    def _seed_legacy_usage_db(self, rows: list[tuple]) -> None:
        self.paths.usage_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.paths.usage_db_path))
        try:
            conn.execute(
                """
                CREATE TABLE usage_events (
                    tool TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT 'main',
                    model TEXT NOT NULL,
                    ts_utc TEXT NOT NULL,
                    local_date TEXT NOT NULL,
                    cwd TEXT NOT NULL DEFAULT '',
                    project TEXT NOT NULL DEFAULT '其他',
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    cache_read_tokens INTEGER NOT NULL,
                    cache_write_tokens INTEGER NOT NULL,
                    source_file TEXT NOT NULL,
                    PRIMARY KEY (tool, session_id, event_id)
                )
                """
            )
            for r in rows:
                conn.execute(
                    """
                    INSERT INTO usage_events (
                        tool, session_id, event_id, agent_id, model, ts_utc, local_date,
                        cwd, project, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, source_file
                    ) VALUES (?, ?, ?, 'main', ?, ?, ?, 'C:/demo', 'demo', ?, ?, 0, 0, 'legacy.jsonl')
                    """,
                    (r[0], f"sess-{r[1]}", r[1], r[3], r[2], r[2][:10], r[4], 10),
                )
            conn.commit()
        finally:
            conn.close()

    def test_usage_store_migration_backfill_and_strict_lineage(self) -> None:
        k_a = "sk-lineage-key-A-111111"
        k_b = "sk-lineage-key-B-222222"
        fp_a = key_fingerprint(k_a)
        fp_b = key_fingerprint(k_b)
        # Events: e0 before switch1; e1 at exact switch1 (10:00+08:00 == 02:00Z); e2 inside; e3 at exact switch2 (14:00+08:00 == 06:00Z)
        self._seed_legacy_usage_db([
            ("claude", "e0", "2026-12-01T01:59:59.000Z", "model-early", 50),
            ("claude", "e1", "2026-12-01T02:00:00.000Z", "model-a1", 100),
            ("claude", "e2", "2026-12-01T05:30:00.000Z", "model-a2", 200),
            ("claude", "e3", "2026-12-01T06:00:00.000Z", "model-b1", 300),
            ("codex", "e4", "2026-12-01T03:00:00.000Z", "model-codex", 400),
        ])
        with UsageStore(self.paths.usage_db_path) as store:
            cols = {r["name"] for r in store.conn.execute("PRAGMA table_info(usage_events)")}
            self.assertIn("key_fingerprint", cols)
            self.assertIn("profile_id", cols)

        # Legacy history entries using local +08:00 `time` field (no `ts`)
        hist_lines = [
            {"time": "2026-12-01T10:00:00+08:00", "tool": "claude", "key_fingerprint": fp_a, "profile_id": "pa", "provider": "deepseek", "model": "model-a1"},
            {"time": "2026-12-01T14:00:00+08:00", "tool": "claude", "key_fingerprint": fp_b, "profile_id": "pb", "provider": "deepseek", "model": "model-b1"},
        ]
        self.paths.history_log_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.history_log_path.write_text("\n".join(json.dumps(x) for x in hist_lines) + "\n", encoding="utf-8")

        with UsageStore(self.paths.usage_db_path) as store:
            updated = store.backfill_key_attribution(self.paths)
            self.assertEqual(updated, 3)  # e1, e2, e3 updated; e0 & codex untouched
            got = {r["event_id"]: (r["key_fingerprint"], r["profile_id"]) for r in store.conn.execute("SELECT event_id, key_fingerprint, profile_id FROM usage_events")}
            self.assertEqual(got["e0"], ("", ""))
            self.assertEqual(got["e1"], (fp_a, "pa"))
            self.assertEqual(got["e2"], (fp_a, "pa"))
            self.assertEqual(got["e3"], (fp_b, "pb"))
            self.assertEqual(got["e4"], ("", ""))
            # Idempotent second pass -> 0 updates
            self.assertEqual(store.backfill_key_attribution(self.paths), 0)

        lineage = build_key_lineage(self.paths, fingerprint=fp_a)
        items = [i for i in lineage["items"] if i["key_fingerprint"] == fp_a]
        self.assertEqual(len(items), 1)
        agents = items[0]["agents"]
        claude_rows = [a for a in agents if a["tool"] == "claude"]
        self.assertEqual(len(claude_rows), 1)
        self.assertEqual(claude_rows[0]["attribution"], "strict")
        self.assertEqual(claude_rows[0]["events"], 2)
        self.assertEqual(claude_rows[0]["total_tokens"], 320)
        self.assertEqual({m["model"] for m in claude_rows[0]["models"]}, {"model-a1", "model-a2"})

        # CLI `keys lineage --fingerprint ... --json`
        code, out, _ = self._run_cli(["keys", "lineage", "--fingerprint", fp_a, "--tool", "claude", "--json"])
        self.assertEqual(code, 0, out)
        cli_data = json.loads(out)
        self.assertTrue(cli_data["ok"])
        self.assertEqual(len(cli_data["items"]), 1)
        self.assertEqual(cli_data["items"][0]["agents"][0]["attribution"], "strict")

        # Invalid date range returns exit code 2
        code_bad, _, _ = self._run_cli(["keys", "lineage", "--from", "2026-13-40", "--json"])
        self.assertEqual(code_bad, 2)

        # Overview embeds keys.lineage without mutating anything
        ov = build_overview(self.paths, days=7, sync=False)
        self.assertIn("lineage", ov["keys"])
        self.assertIsInstance(ov["keys"]["lineage"], list)

    # ------------------------------------------------------ P3 sync-from

    def test_sync_from_targets_keep_target_key_and_profile_link(self) -> None:
        src_key = "sk-source-claude-key-9999"
        tgt_key = "sk-existing-codex-key-8888"
        kimi_key = "sk-existing-kimi-key-7777"
        p_src = add_profile(self.paths, alias="Claude源", tool="claude", provider_id="deepseek", preset_name="ds-flash-1m", api_key=src_key)
        use_profile(self.paths, p_src.id, yes=True)

        p_cx = add_profile(self.paths, alias="Codex原Key", tool="codex", provider_id="deepseek", preset_name="ds-v4-pro", api_key=tgt_key)
        use_profile(self.paths, p_cx.id, yes=True)
        p_km = add_profile(self.paths, alias="Kimi原Key", tool="kimi", provider_id="deepseek", preset_name="ds-v4-pro", api_key=kimi_key)
        use_profile(self.paths, p_km.id, yes=True)

        # 1) targets=["codex", "kimi"] dry-run -> only 2 targets, masked diff, no plaintext leak
        prev = sync_from_agent(self.paths, "claude", targets=["codex", "kimi"], dry_run=True)
        self.assertTrue(prev["ok"])
        self.assertEqual({r["tool"] for r in prev["results"]}, {"codex", "kimi"})
        self.assertEqual(prev["source_key_fingerprint"], key_fingerprint(src_key))
        blob = json.dumps(prev, ensure_ascii=False)
        for secret in (src_key, tgt_key, kimi_key):
            self.assertNotIn(secret, blob)

        # 2) Apply to codex without keep_target_key -> codex key fp becomes source fp, profile linked to shared identity
        res1 = sync_from_agent(self.paths, "claude", targets=["codex"], yes=True)
        self.assertTrue(res1["ok"], res1)
        r_codex = res1["results"][0]
        self.assertEqual(r_codex["tool"], "codex")
        self.assertEqual(r_codex["status"], "synced")
        self.assertEqual(r_codex["key_fingerprint"], key_fingerprint(src_key))
        self.assertTrue(r_codex["profile_id"])
        self.assertNotIn(src_key, json.dumps(res1, ensure_ascii=False))

        listed = list_profiles(self.paths, tool="codex")
        active_cx = [p for p in listed["profiles"] if p["id"] == r_codex["profile_id"]][0]
        self.assertEqual(active_cx["key_fingerprint"], key_fingerprint(src_key))
        # Shares the canonical secret_name with claude source profile
        reg = load_registry(self.paths.keys_path)
        sname_src = next(r["secret_name"] for r in reg["profiles"] if r["id"] == p_src.id)
        sname_cx = next(r["secret_name"] for r in reg["profiles"] if r["id"] == r_codex["profile_id"])
        self.assertEqual(sname_src, sname_cx)
        # history.jsonl has sync-from entry with fingerprint
        hist = [json.loads(l) for l in self.paths.history_log_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        sync_entries = [h for h in hist if h.get("source_action") == "sync-from" and h.get("tool") == "codex"]
        self.assertTrue(sync_entries)
        self.assertEqual(sync_entries[-1]["key_fingerprint"], key_fingerprint(src_key))

        # 3) keep_target_key=True on kimi -> model synced, but original kimi key fingerprint preserved
        kimi_before_fp = key_fingerprint(kimi_key)
        res2 = sync_from_agent(self.paths, "claude", targets=["kimi"], keep_target_key=True, yes=True)
        self.assertTrue(res2["ok"], res2)
        r_kimi = res2["results"][0]
        self.assertEqual(r_kimi["status"], "synced")
        self.assertEqual(r_kimi["key_fingerprint"], kimi_before_fp)
        self.assertNotEqual(r_kimi["key_fingerprint"], key_fingerprint(src_key))
        self.assertIn("保留目标端当前密钥", r_kimi["message"])
        self.assertNotIn(kimi_key, json.dumps(res2, ensure_ascii=False))

        # 4) unsupported target returns alternative suggestions instead of silent skip
        p_ant = add_profile(self.paths, alias="蚂蚁Claude", tool="claude", provider_id="antdigital", preset_name="ant-ds41f-1214", api_key="sk-ant-key-1234")
        use_profile(self.paths, p_ant.id, yes=True)
        un_sup = sync_from_agent(self.paths, "claude", targets=["codex"], dry_run=True)
        self.assertTrue(un_sup["ok"])
        self.assertEqual(len(un_sup["results"]), 1)
        self.assertEqual(un_sup["results"][0]["status"], "unsupported")
        self.assertIn("claude", un_sup["results"][0]["supported_tools"])
        self.assertIn("claude", un_sup["results"][0]["message"])

        # 5) [1m] model suffix removed for non-Claude targets with guardrail note
        p_1m = add_profile(self.paths, alias="Claude1M", tool="claude", provider_id="deepseek", preset_name="ds-pro-1m", api_key=src_key)
        use_profile(self.paths, p_1m.id, yes=True)
        r_1m = sync_from_agent(self.paths, "claude", targets=["kimi"], dry_run=True)
        self.assertTrue(r_1m["results"][0]["ok"] if "ok" in r_1m["results"][0] else True)
        self.assertIn("1m", r_1m["results"][0]["message"])
        self.assertNotIn("[1m]", r_1m["results"][0]["model"])

    # ------------------------------------------------------- P0 chat / memory / JS

    def test_chat_and_memory_sort_options(self) -> None:
        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_chat.jsonl", cc_dir / "cc-sess-0001.jsonl")
        cx_dir = self.paths.codex_sessions / "2026" / "12" / "21"
        cx_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_chat.jsonl", cx_dir / "rollout-2026-12-21-demo.jsonl")
        km_sess = self.paths.kimi_sessions / "ws_demo" / "km-sess-0001"
        km_main = km_sess / "agents" / "main"
        km_main.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_state.json", km_sess / "state.json")
        shutil.copy2(FIXTURES / "kimi_wire.jsonl", km_main / "wire.jsonl")
        sync_chat_index(self.paths, full=True)

        # Sessions sorting (fixtures span Dec 20 - Dec 21 across claude/codex/kimi)
        v_old = build_chat_view(self.paths, sort="oldest")
        ts_list = [s["updated_at"] for s in v_old["sessions"]]
        self.assertEqual(ts_list, sorted(ts_list))
        self.assertEqual(v_old["filters"]["sort"], "oldest")
        v_recent = build_chat_view(self.paths, sort="recent")
        ts_recent = [s["updated_at"] for s in v_recent["sessions"]]
        self.assertEqual(ts_recent, sorted(ts_recent, reverse=True))
        ls_agent = list_sessions(self.paths, sort="agent", limit=50)
        tools_list = [s["tool"] for s in ls_agent["sessions"]]
        self.assertEqual(tools_list, sorted(tools_list))

        # Message search sorting: oldest vs recent (ts_utc ISO strings)
        s_recent = search_messages(self.paths, query="配置 OR 修复", sort="recent", limit=50)
        s_oldest = search_messages(self.paths, query="配置 OR 修复", sort="oldest", limit=50)
        if s_recent["count"] >= 2:
            r_ts = [x["ts_utc"] for x in s_recent["results"]]
            o_ts = [x["ts_utc"] for x in s_oldest["results"]]
            self.assertEqual(o_ts, sorted(o_ts))
            self.assertEqual(r_ts, sorted(r_ts, reverse=True))

        # Memory sorting
        add_memory(self.paths, mem_id="m-b", title="Beta 规则", content="内容 B", scope="client:beta")
        add_memory(self.paths, mem_id="m-a", title="Alpha 规则", content="内容 A", scope="client:alpha")
        add_memory(self.paths, mem_id="m-c", title="Gamma 规则", content="内容 C", scope="client:gamma")
        vm_title = build_memory_view(self.paths, sort="title", limit=50)
        titles = [i["title"] for i in vm_title["items"]]
        self.assertEqual(titles, sorted(titles))
        self.assertEqual(vm_title["filters"]["sort"], "title")
        vm_scope = build_memory_view(self.paths, sort="scope", limit=50)
        scopes = [i["scope"] for i in vm_scope["items"]]
        self.assertEqual(scopes, sorted(scopes))
        # Invalid sort falls back to updated_desc
        self.assertEqual(build_memory_view(self.paths, sort="bogus")["filters"]["sort"], "updated_desc")

    def test_manifest_and_sortable_view_contracts(self) -> None:
        wadehub_src = ROOT.parents[1] / "src"
        if wadehub_src.is_dir():
            sys.path.insert(0, str(wadehub_src))
            from wadehub.manifest import load_manifest_file

            manifest, errs = load_manifest_file(ROOT / "web_manifest.json")
            self.assertIsNotNone(manifest, f"Manifest errors: {errs}")
            self.assertEqual(errs, [])
            by_id = {c["id"]: c for c in manifest["commands"]}
            sf = by_id["sync-from"]
            t_param = next(p for p in sf["params"] if p["name"] == "targets")
            self.assertTrue(t_param["multiple"])
            self.assertEqual(t_param["join"], ",")
            self.assertTrue(any(p["name"] == "keep_target_key" for p in sf["params"]))
            self.assertIn("keys-dedupe", by_id)
            self.assertEqual(by_id["keys-dedupe"]["mode"], "write")
            self.assertEqual(by_id["keys-dedupe"]["preview_args"], ["--dry-run"])
            self.assertEqual(by_id["keys-dedupe"]["commit_args"], ["--yes"])
            self.assertIn("keys-lineage", by_id)
            self.assertEqual(by_id["keys-lineage"]["mode"], "read")
            cv_sort = next(p for p in by_id["chat-view"]["params"] if p["name"] == "sort")
            self.assertIn("oldest", cv_sort["enum"])
            self.assertIn("agent", cv_sort["enum"])
            self.assertIn("project", cv_sort["enum"])
            mv_sort = next(p for p in by_id["mem-view"]["params"] if p["name"] == "sort")
            self.assertIn("title", mv_sort["enum"])
            self.assertIn("scope", mv_sort["enum"])

        dash_js = (ROOT / "webui" / "views" / "dashboard.js").read_text(encoding="utf-8")
        hub_js = (ROOT / "webui" / "views" / "hub.js").read_text(encoding="utf-8")
        chat_js = (ROOT / "webui" / "views" / "chat.js").read_text(encoding="utf-8")
        mem_js = (ROOT / "webui" / "views" / "memory.js").read_text(encoding="utf-8")
        for js in (dash_js, hub_js, chat_js, mem_js):
            self.assertNotIn("innerHTML", js)
            self.assertNotIn("outerHTML", js)
        for skey in ("keys-creds-table", "models-presets-table", "usage-daily-table", "usage-breakdown-table"):
            self.assertIn(skey, dash_js)
        self.assertIn("aria-sort", dash_js)
        self.assertIn("sessionStorage", dash_js)
        for skey in ("hub-matrix", "hub-mcp", "hub-skills"):
            self.assertIn(skey, hub_js)
        self.assertIn("aria-sort", hub_js)
        self.assertIn('value: "oldest"', chat_js)
        self.assertIn('value: "agent"', chat_js)
        self.assertIn('value: "project"', chat_js)
        self.assertIn('value: "updated_desc"', mem_js)
        self.assertIn('value: "title"', mem_js)


if __name__ == "__main__":
    unittest.main()
