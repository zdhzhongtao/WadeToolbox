"""Regression tests for the second-pass (P2 / other findings) AiCliConsole fixes."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli import doctor as doctor_mod
from aicli import writer as writer_mod
from aicli.cli import main
from aicli.paths import get_paths
from aicli.probe import _NoHttpsDowngradeRedirectHandler, probe_target
from aicli.providers import load_catalog
from aicli.report import _build_daily_svg, _safe_json_for_script, generate_html_report
from aicli.secrets import SecretStore, is_dpapi_available
from aicli.specs import claude, codex, kimi
from aicli.usage import claude_logs, codex_logs, kimi_logs
from aicli.usage.pricetable import (
    ModelPrice,
    PriceTable,
    load_price_table,
    remove_model_price,
    set_model_price,
)
from aicli.usage.store import UsageStore, read_usage_summary_readonly
from aicli.writer import (
    apply_write_plan,
    check_external_modification,
    create_backup,
    list_backups,
    restore_backup,
)


class _IsolatedEnv(unittest.TestCase):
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


class TestPriceAndReportFixes(_IsolatedEnv):
    def test_price_rejects_nan_inf_and_skips_corrupted_entries(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), -1.0):
            with self.assertRaises(ValueError):
                set_model_price(self.paths.config_path, "m", input_price=bad, output_price=1.0)
        self.assertFalse(self.paths.config_path.exists())

        self.paths.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.config_path.write_text(
            "[prices.good]\ninput = 1.0\noutput = 2.0\n\n"
            "[prices.bad]\ninput = nan\noutput = 1.0\n\n"
            "[prices.neg]\ninput = -2.0\noutput = 1.0\n",
            encoding="utf-8",
        )
        pt = load_price_table(self.paths.config_path)
        self.assertEqual(set(pt.prices), {"good"})
        self.assertEqual(pt.prices["good"].input_price, 1.0)

        # Directly constructed non-finite ModelPrice values never reach JSON as NaN/Inf
        d = ModelPrice("x", float("nan"), float("inf"), float("-inf"), 1.5).to_dict()
        self.assertEqual(d["input"], 0.0)
        self.assertEqual(d["output"], 0.0)
        self.assertEqual(d["cache_read"], 0.0)
        self.assertEqual(d["cache_write"], 1.5)

    def test_price_table_preserves_crlf_and_bom(self) -> None:
        self.paths.config_path.parent.mkdir(parents=True, exist_ok=True)
        original = (
            '[meta]\r\nprices_updated_at = "2026-01-01T00:00:00+08:00"\r\n\r\n'
            "[prices.keep]\r\ninput = 1.0\r\noutput = 2.0\r\n"
        )
        self.paths.config_path.write_bytes(b"\xef\xbb\xbf" + original.encode("utf-8"))

        set_model_price(self.paths.config_path, "new-model", input_price=3.0, output_price=4.0)
        raw = self.paths.config_path.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        self.assertIn(b"[prices.new-model]", raw)
        self.assertIn("new-model", load_price_table(self.paths.config_path).prices)

        self.assertTrue(remove_model_price(self.paths.config_path, "new-model"))
        raw2 = self.paths.config_path.read_bytes()
        self.assertTrue(raw2.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(raw2.count(b"\n"), raw2.count(b"\r\n"))
        prices = load_price_table(self.paths.config_path).prices
        self.assertNotIn("new-model", prices)
        self.assertIn("keep", prices)

    def test_report_script_escaping_svg_labels_and_prerendered_rows(self) -> None:
        js = _safe_json_for_script({
            "x": "</script><!--",
            "sep": "a\u2028b\u2029c",
            "nan": float("nan"),
            "inf": float("inf"),
        })
        self.assertNotIn("</", js)
        self.assertNotIn("<!--", js)
        self.assertNotIn("\u2028", js)
        self.assertNotIn("\u2029", js)
        self.assertNotIn("NaN", js)
        self.assertNotIn("Infinity", js)
        parsed = json.loads(js)
        self.assertIsNone(parsed["nan"])
        self.assertIsNone(parsed["inf"])
        self.assertEqual(parsed["x"], "</script><!--")

        svg = _build_daily_svg([{"key": "2026-0<-03", "total_tokens": 5}])
        self.assertIn(">0&lt;-03</text>", svg)
        self.assertIn("2026-0&lt;-03: 5 tokens", svg)

        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_dir / "sess.jsonl")
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths, tools=("claude",))
            store.conn.execute("UPDATE usage_events SET project = ?", ("<img src=x onerror=alert(1)>",))
            store.conn.commit()
            rep = generate_html_report(store, PriceTable(prices={}), reports_dir=self.paths.reports_dir)
        html_text = rep.read_text(encoding="utf-8")
        start = html_text.index('<tbody id="usage-tbody">') + len('<tbody id="usage-tbody">')
        end = html_text.index("</tbody>", start)
        tbody = html_text[start:end]
        self.assertIn("<tr>", tbody)
        self.assertIn('class="num"', tbody)
        self.assertNotIn("<img src=x", html_text)


class TestParserFixes(_IsolatedEnv):
    def test_codex_timestamp_validation_and_snapshot_dedup(self) -> None:
        p = self.root / "rollout-test.jsonl"

        def tc(total_in: int, cached: int, out: int, ts: str) -> str:
            return json.dumps({
                "timestamp": ts,
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {
                            "input_tokens": total_in,
                            "cached_input_tokens": cached,
                            "cache_write_input_tokens": 0,
                            "output_tokens": out,
                        },
                        "last_token_usage": {
                            "input_tokens": total_in,
                            "cached_input_tokens": cached,
                            "cache_write_input_tokens": 0,
                            "output_tokens": out,
                        },
                    },
                },
            })

        lines = [
            json.dumps({
                "timestamp": "2026-08-03T06:00:00Z",
                "type": "session_meta",
                "payload": {"id": "sess-1", "cwd": r"C:\1A.Work\Tool.Code"},
            }),
            tc(100, 10, 5, "not-a-timestamp"),       # invalid ts must NOT consume snapshot
            tc(100, 10, 5, "2026-08-03T06:01:00Z"),  # same snapshot with valid ts -> accepted
            tc(100, 10, 5, "2026-08-03T06:02:00Z"),  # duplicate snapshot, different ts -> skipped
            tc(200, 20, 9, "2026-08-03T06:03:00Z"),
        ]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = codex_logs.parse_codex_file(p, 0, {}, None)
        self.assertEqual(len(res.events), 2)
        self.assertEqual(res.unrecognized_lines, 1)
        self.assertEqual([e.input_tokens for e in res.events], [90, 180])
        self.assertEqual(res.events[1].event_id, "snap:200:20:0:9")
        self.assertTrue(all("2026-08-03T06" not in e.event_id for e in res.events))

        # Complete trailing JSON record without newline is accepted; partial trailing line is deferred
        p2 = self.root / "rollout-trailing.jsonl"
        p2.write_text(lines[0] + "\n" + tc(100, 10, 5, "2026-08-03T06:01:00Z"), encoding="utf-8")
        r1 = codex_logs.parse_codex_file(p2, 0, {}, None)
        self.assertEqual(len(r1.events), 1)
        self.assertEqual(r1.new_offset, p2.stat().st_size)
        with p2.open("ab") as fh:
            fh.write(b'\n{"timestamp":"2026-08-03T06:02:00Z","type":"event_')
        r2 = codex_logs.parse_codex_file(p2, r1.new_offset, r1.state, None)
        self.assertEqual(len(r2.events), 0)
        self.assertEqual(r2.new_offset, r1.new_offset + 1)

    def test_kimi_event_id_stable_across_rewrite_and_scope_summed(self) -> None:
        wire = self.root / "wire.jsonl"
        shutil.copy2(FIXTURES / "kimi_wire.jsonl", wire)
        res1 = kimi_logs.parse_kimi_file(wire, 0, {}, None)
        ids1 = [e.event_id for e in res1.events]
        self.assertEqual(len(ids1), 3)
        self.assertTrue(all(":turn:" in i or ":session:" in i for i in ids1))

        rewritten = self.root / "wire_rewritten.jsonl"
        rewritten.write_bytes(b"\n\n" + wire.read_bytes())
        res2 = kimi_logs.parse_kimi_file(rewritten, 0, {}, None)
        self.assertEqual([e.event_id for e in res2.events], ids1)
        # Real logs show `session` scope records are single API calls, so turn+session are additive
        self.assertEqual(sum(e.input_tokens for e in res1.events), 9046 + 313 + 1257)

    def test_claude_cwd_inherited_and_complete_trailing_line(self) -> None:
        p = self.root / "sess.jsonl"

        def assistant(msg_id: str, inp: int, ts: str, cwd: str | None = None) -> dict:
            obj = {
                "type": "assistant",
                "sessionId": "s1",
                "timestamp": ts,
                "message": {
                    "id": msg_id,
                    "model": "deepseek-flash",
                    "usage": {
                        "input_tokens": inp,
                        "output_tokens": 1,
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                    },
                },
            }
            if cwd is not None:
                obj["cwd"] = cwd
            return obj

        line1 = json.dumps(assistant("m1", 10, "2026-12-18T03:11:57.185Z", r"C:\1A.Work\Carlsberg\Code\x"))
        line2 = json.dumps(assistant("m2", 20, "2026-12-18T03:12:00.000Z"))  # no cwd, no trailing newline
        p.write_text(line1 + "\n" + line2, encoding="utf-8")
        res = claude_logs.parse_claude_file(p, 0, {}, None)
        self.assertEqual(len(res.events), 2)
        self.assertEqual([e.project for e in res.events], ["Carlsberg", "Carlsberg"])
        self.assertEqual(res.new_offset, p.stat().st_size)
        self.assertEqual(res.state["cwd"], r"C:\1A.Work\Carlsberg\Code\x")

        # Incremental resume inherits cwd from persisted state
        p2 = self.root / "sess2.jsonl"
        p2.write_text(line1 + "\n", encoding="utf-8")
        r1 = claude_logs.parse_claude_file(p2, 0, {}, None)
        with p2.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(assistant("m3", 30, "2026-12-18T03:13:00.000Z")) + "\n")
        r2 = claude_logs.parse_claude_file(p2, r1.new_offset, r1.state, None)
        self.assertEqual(len(r2.events), 1)
        self.assertEqual(r2.events[0].project, "Carlsberg")
        self.assertEqual(r2.events[0].cwd, r"C:\1A.Work\Carlsberg\Code\x")

    def test_project_mapping_change_recomputes_cached_rows(self) -> None:
        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_dir / "sess.jsonl")
        self.paths.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.config_path.write_text(
            '[projects]\n"C:\\\\1A.Work\\\\Carlsberg" = "OldLabel"\n', encoding="utf-8"
        )
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths, tools=("claude",))
            rows = {r["key"]: r for r in store.query_summary(group_by="project")["rows"]}
            self.assertIn("OldLabel", rows)

            self.paths.config_path.write_text(
                '[projects]\n"C:\\\\1A.Work\\\\Carlsberg" = "NewLabel"\n', encoding="utf-8"
            )
            st = store.sync(self.paths, tools=("claude",))
            self.assertEqual(st.files_skipped, 1)
            rows2 = {r["key"]: r for r in store.query_summary(group_by="project")["rows"]}
            self.assertNotIn("OldLabel", rows2)
            self.assertIn("NewLabel", rows2)


class TestWriterFixes(_IsolatedEnv):
    def setUp(self) -> None:
        super().setUp()
        self.paths.claude_settings.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_settings.json", self.paths.claude_settings)
        self.providers, self.presets = load_catalog()
        self.store = SecretStore(self.paths.secrets_path)

    def _make_plan(self, preset_name: str = "ds-pro-1m"):
        preset = self.presets["claude"][preset_name]
        return claude.build_write_plan(
            self.paths.claude_settings, preset, self.providers[preset.provider], self.providers, self.store
        )

    def test_restore_external_modification_requires_force(self) -> None:
        orig = self.paths.claude_settings.read_bytes()
        res = apply_write_plan(self.paths, self._make_plan(), yes=True)
        self.assertTrue(res.applied)

        modified = self.paths.claude_settings.read_bytes().replace(b'"dark"', b'"light"')
        self.paths.claude_settings.write_bytes(modified)
        blocked = restore_backup(self.paths, "claude", res.backup_id, yes=True)
        self.assertFalse(blocked.ok)
        self.assertTrue(blocked.external_modified)
        self.assertFalse(blocked.applied)
        self.assertEqual(self.paths.claude_settings.read_bytes(), modified)

        preview = restore_backup(self.paths, "claude", res.backup_id, yes=False, dry_run=True)
        self.assertTrue(preview.ok)
        self.assertTrue(preview.external_modified)
        self.assertIn("--force", preview.message)

        forced = restore_backup(self.paths, "claude", res.backup_id, yes=True, force=True)
        self.assertTrue(forced.ok)
        self.assertTrue(forced.applied)
        self.assertEqual(self.paths.claude_settings.read_bytes(), orig)

    def test_restore_oldest_backup_not_pruned(self) -> None:
        target = self.paths.claude_settings
        target.write_text('{"oldest": true}\n', encoding="utf-8")
        oldest_id = create_backup(self.paths, "claude", target)
        target.write_text('{"latest": true}\n', encoding="utf-8")
        for _ in range(writer_mod.MAX_BACKUPS_PER_TOOL - 1):
            create_backup(self.paths, "claude", target)
        backups = list_backups(self.paths, "claude")
        self.assertEqual(len(backups), writer_mod.MAX_BACKUPS_PER_TOOL)
        self.assertEqual(backups[-1].backup_id, oldest_id)

        res = restore_backup(self.paths, "claude", oldest_id, yes=True)
        self.assertTrue(res.ok, res.message)
        self.assertTrue(res.applied)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"oldest": true}\n')
        ids = {b.backup_id for b in list_backups(self.paths, "claude")}
        self.assertIn(oldest_id, ids)
        self.assertIn(res.pre_restore_backup_id, ids)

    def test_external_modification_check_is_path_case_insensitive(self) -> None:
        res = apply_write_plan(self.paths, self._make_plan(), yes=True)
        self.assertTrue(res.applied)
        upper = Path(str(self.paths.claude_settings).upper())
        self.assertFalse(check_external_modification(self.paths, "claude", upper))
        self.paths.claude_settings.write_bytes(
            self.paths.claude_settings.read_bytes().replace(b'"dark"', b'"light"')
        )
        self.assertTrue(check_external_modification(self.paths, "claude", upper))

    def test_create_backup_cleans_orphan_directory_on_copy_failure(self) -> None:
        tool_dir = self.paths.backup_dir_for("claude")
        with mock.patch.object(writer_mod.shutil, "copy2", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                create_backup(self.paths, "claude", self.paths.claude_settings)
        dirs = [p for p in tool_dir.iterdir() if p.is_dir()] if tool_dir.exists() else []
        self.assertEqual(dirs, [])

    def test_post_write_bookkeeping_failure_is_reported(self) -> None:
        with mock.patch.object(writer_mod, "_save_state", side_effect=OSError("cannot write state")):
            res = apply_write_plan(self.paths, self._make_plan(), yes=True)
        self.assertTrue(res.ok)
        self.assertTrue(res.applied)
        self.assertTrue(any("保存写入状态失败" in e for e in res.errors))
        self.assertIn("提示", res.message)


class TestAdapterFixes(_IsolatedEnv):
    def setUp(self) -> None:
        super().setUp()
        self.providers, self.presets = load_catalog()
        self.store = SecretStore(self.paths.secrets_path)

    def test_claude_clears_effort_and_preserves_env_position(self) -> None:
        settings = self.paths.claude_settings
        settings.parent.mkdir(parents=True, exist_ok=True)
        obj = {
            "permissions": {"allow": ["Read"]},
            "env": {
                "ANTHROPIC_AUTH_TOKEN": "sk-fake-0000000000000000000000001234",
                "ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic",
                "ANTHROPIC_MODEL": "deepseek-flash[1m]",
                "CLAUDE_CODE_EFFORT_LEVEL": "max",
            },
            "theme": "dark",
        }
        settings.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        preset = replace(self.presets["claude"]["ds-flash-1m"], effort_level=None)
        plan = claude.build_write_plan(settings, preset, self.providers[preset.provider], self.providers, self.store)
        parsed = json.loads(plan.new_bytes.decode("utf-8"))
        self.assertEqual(list(parsed.keys()), ["permissions", "env", "theme"])
        self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", parsed["env"])
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])

        # Rebuilding after the file was written yields identical bytes (idempotent)
        settings.write_bytes(plan.new_bytes)
        plan2 = claude.build_write_plan(settings, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertEqual(plan2.new_bytes, plan.new_bytes)

    def test_codex_verify_detects_provider_block_mutation(self) -> None:
        settings = self.paths.codex_config
        settings.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "codex_config.toml", settings)
        preset = self.presets["codex"]["ds-v4-pro"]
        plan = codex.build_write_plan(settings, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        mutated = plan.new_bytes.replace(
            b'base_url = "https://api.deepseek.com/"',
            b'base_url = "https://evil.example/"',
        )
        self.assertNotEqual(mutated, plan.new_bytes)
        errs = plan.verify_fn(mutated)
        self.assertTrue(any("base_url" in e for e in errs), errs)

    def test_kimi_rejects_empty_api_key_without_secret(self) -> None:
        cfg = self.paths.kimi_config
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            'default_model = "mimo"\n\n'
            "[providers.mimo]\ntype = \"openai\"\n"
            'base_url = "https://api.xiaomimimo.com/v1"\napi_key = ""\n\n'
            '[models.mimo]\nprovider = "mimo"\nmodel = "mimo-v2.6-flash"\n',
            encoding="utf-8",
        )
        preset = self.presets["kimi"]["mimo-v2.6-flash"]
        os.environ.pop("MIMO_API_KEY", None)
        with self.assertRaises(ValueError) as ctx:
            kimi.build_write_plan(cfg, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertIn("api_key", str(ctx.exception))

    def test_kimi_verify_checks_provider_and_thinking(self) -> None:
        cfg = self.paths.kimi_config
        cfg.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "kimi_config.toml", cfg)
        preset = replace(
            self.presets["kimi"]["mimo-v2.6-flash"], thinking_enabled=True, thinking_effort="high"
        )
        plan = kimi.build_write_plan(cfg, preset, self.providers[preset.provider], self.providers, self.store)
        self.assertEqual(plan.verify_fn(plan.new_bytes), [])
        mutated_thinking = plan.new_bytes.replace(b"enabled = true", b"enabled = false")
        self.assertNotEqual(mutated_thinking, plan.new_bytes)
        errs = plan.verify_fn(mutated_thinking)
        self.assertTrue(any("thinking.enabled" in e for e in errs), errs)
        mutated_provider = plan.new_bytes.replace(
            b'base_url = "https://api.xiaomimimo.com/v1"',
            b'base_url = "https://evil.example/v1"',
        )
        self.assertNotEqual(mutated_provider, plan.new_bytes)
        errs2 = plan.verify_fn(mutated_provider)
        self.assertTrue(any("providers.mimo.base_url" in e for e in errs2), errs2)


class _FakeResp:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, limit: int = -1) -> bytes:
        if limit is not None and limit >= 0:
            return self._body[:limit]
        return self._body

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestProbeFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.providers, _ = load_catalog()

    def test_claude_probe_sends_anthropic_headers_and_bounds_read(self) -> None:
        seen: dict[str, object] = {}

        class Resp(_FakeResp):
            def read(self, limit: int = -1) -> bytes:
                seen["limit"] = limit
                return b'{"data":[{"id":"deepseek-flash"}]}'

        def fake_open(req, timeout=10.0):
            seen["headers"] = {k.lower(): v for k, v in req.header_items()}
            return Resp(200, b"")

        res = probe_target(
            {
                "tool": "claude",
                "provider": self.providers["deepseek"],
                "provider_label": "DeepSeek 原生",
                "base_url": "https://api.deepseek.com/anthropic",
                "model": "deepseek-flash[1m]",
                "api_key": "sk-fake-1",
            },
            opener=fake_open,
        )
        self.assertTrue(res.ok)
        headers = seen["headers"]
        assert isinstance(headers, dict)
        self.assertEqual(headers.get("x-api-key"), "sk-fake-1")
        self.assertEqual(headers.get("anthropic-version"), "2023-06-01")
        self.assertIn("authorization", headers)
        self.assertEqual(seen["limit"], 1_000_000)

    def test_probe_404_falls_back_to_base_url_reachability(self) -> None:
        calls: list[str] = []

        def fake_open(req, timeout=10.0):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
            return _FakeResp(200, b"ok")

        res = probe_target(
            {
                "tool": "codex",
                "provider": self.providers["volc"],
                "provider_label": "volc",
                "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
                "model": "glm-5.3",
                "api_key": "ark-fake-1",
            },
            opener=fake_open,
        )
        self.assertTrue(res.ok)
        self.assertIsNone(res.auth_ok)
        self.assertIsNone(res.model_found)
        self.assertIn("兜底", res.conclusion)
        self.assertEqual(calls[0], "https://ark.cn-beijing.volces.com/api/coding/v3/models")
        self.assertEqual(calls[1], "https://ark.cn-beijing.volces.com/api/coding/v3")

    def test_probe_404_fallback_auth_failure(self) -> None:
        calls: list[str] = []

        def fake_open(req, timeout=10.0):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

        res = probe_target(
            {
                "tool": "kimi",
                "provider": self.providers["mimo"],
                "provider_label": "mimo",
                "base_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.6-flash",
                "api_key": "sk-fake-2",
            },
            opener=fake_open,
        )
        self.assertFalse(res.ok)
        self.assertFalse(res.auth_ok)
        self.assertEqual(res.status_code, 401)
        self.assertEqual(len(calls), 2)

    def test_official_default_base_url_is_skipped_pass(self) -> None:
        res = probe_target(
            {
                "tool": "claude",
                "provider": self.providers["anthropic"],
                "provider_label": "Anthropic 官方",
                "base_url": "",
                "model": "official",
                "api_key": "",
            }
        )
        self.assertTrue(res.ok)
        self.assertIsNone(res.auth_ok)
        self.assertIn("跳过", res.conclusion)

    def test_https_to_http_redirect_is_rejected(self) -> None:
        handler = _NoHttpsDowngradeRedirectHandler()
        req = urllib.request.Request("https://api.example.com/models")
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://api.example.com/models")


class TestCliDoctorFixes(_IsolatedEnv):
    def test_usage_and_report_reject_invalid_dates(self) -> None:
        for bad in ("2026-13-01", "20260101", "abc", "2026-02-30"):
            code, out, _ = self._run(["usage", "--from", bad, "--json"])
            self.assertEqual(code, 2, bad)
            parsed = json.loads(out)
            self.assertFalse(parsed["ok"])
            self.assertIn("--from", parsed["error"])
        code, out, _ = self._run(["usage", "--from", "2026-01-01", "--to", "2026-01-02", "--json"])
        self.assertEqual(code, 0)
        code, out, _ = self._run(["report", "--from", "2026-12-31", "--to", "2026-01-01", "--no-open", "--json"])
        self.assertEqual(code, 2)
        self.assertIn("不能晚于", json.loads(out)["error"])

    @unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
    def test_secrets_set_delete_json_and_from_env_strip(self) -> None:
        env_name = "AICLI_TEST_JSON_SECRET"
        os.environ[env_name] = "  sk-json-secret-5678  "
        try:
            code, out, _ = self._run(["secrets", "set", "json_secret", "--from-env", env_name, "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertTrue(data["ok"])
            self.assertEqual(data["masked"], "****5678")
            store = SecretStore(self.paths.secrets_path)
            self.assertEqual(store.get("json_secret"), "sk-json-secret-5678")

            code, out, _ = self._run(["secrets", "delete", "json_secret", "--json"])
            self.assertEqual(code, 0)
            self.assertFalse(json.loads(out)["deleted"])
            code, out, _ = self._run(["secrets", "delete", "json_secret", "--yes", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["deleted"])
            code, out, _ = self._run(["secrets", "delete", "missing_name", "--yes", "--json"])
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(out)["ok"])
        finally:
            os.environ.pop(env_name, None)

    def test_secrets_list_json_error_is_json(self) -> None:
        self.paths.secrets_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.secrets_path.write_bytes(b"not-a-valid-secrets-file")
        code, out, _ = self._run(["secrets", "list", "--json"])
        self.assertEqual(code, 1)
        parsed = json.loads(out)
        self.assertFalse(parsed["ok"])
        self.assertTrue(parsed["error"])

    def test_price_set_remove_json(self) -> None:
        code, out, _ = self._run(["price", "set", "deepseek-flash", "--input", "2", "--output", "8", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["price"]["model"], "deepseek-flash")

        code, out, _ = self._run(["price", "set", "bad-model", "--input", "nan", "--output", "1", "--json"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

        code, out, _ = self._run(["price", "remove", "missing", "--json"])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

        code, out, _ = self._run(["price", "remove", "deepseek-flash", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_corrupt_config_toml_returns_json_error(self) -> None:
        self.paths.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.paths.config_path.write_text("[prices\ninput = ", encoding="utf-8")
        for argv in (
            ["status", "--json"],
            ["providers", "--json"],
            ["doctor", "--json"],
            ["usage", "--json"],
        ):
            code, out, err = self._run(argv)
            self.assertEqual(code, 2, (argv, out, err))
            parsed = json.loads(out)
            self.assertFalse(parsed["ok"])
            self.assertIn("TOML", parsed["error"])

    def test_doctor_extracts_models_across_nested_hashtable(self) -> None:
        script = self.root / "switch.ps1"
        script.write_text(
            '$M = @{\n  "first" = "model-one"\n  nested = @{ "inner" = 1 }\n  "second" = "model-two"\n}\n',
            encoding="utf-8",
        )
        self.assertEqual(doctor_mod._extract_legacy_models("claude", script), ["model-one", "model-two"])

    def test_doctor_usage_db_readonly_and_missing_sessions_message(self) -> None:
        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc_dir / "sess.jsonl")
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths, tools=("claude",))
        mtime_before = self.paths.usage_db_path.stat().st_mtime_ns
        report = doctor_mod.run_doctor(self.paths)
        self.assertEqual(self.paths.usage_db_path.stat().st_mtime_ns, mtime_before)
        self.assertFalse(
            (self.paths.usage_db_path.parent / (self.paths.usage_db_path.name + "-journal")).exists()
        )
        self.assertFalse(report["tools"]["codex"]["sessions_exists"])
        self.assertFalse(report["tools"]["codex"]["sessions_readable"])

        unrec, observed = read_usage_summary_readonly(self.paths.usage_db_path)
        self.assertEqual(unrec.get("claude"), 2)
        self.assertIn("deepseek-flash", observed)

        code, out, _ = self._run(["doctor"])
        self.assertIn("尚无日志", out)


if __name__ == "__main__":
    unittest.main()
