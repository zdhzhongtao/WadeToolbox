"""代码审查发现问题的回归测试（临时环境，不触碰真实用户配置）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from aicli.creds import CredItem, evaluate, health_report, run_renewal
from aicli.models_sync import run_models_sync
from aicli.probe import _NoHttpsDowngradeRedirectHandler, probe_target
from aicli.toml_edit import set_toml_keys
from aicli.usage import safe_nonneg_int
from aicli.usage.pricetable import load_price_table, remove_model_price, set_model_price
from aicli.usage.store import UsageStore


class ReviewFixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="aicli-review-")
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_status_json_expired_creds_nonzero_and_stderr_only(self) -> None:
        from aicli.cli import main as cli_main

        cfg_dir = self.base / "cfg"
        local_dir = self.base / "local"
        cfg_dir.mkdir()
        local_dir.mkdir()
        # 登记一条已过期凭据
        import aicli.creds as creds_mod

        creds_path = cfg_dir / "creds.json"
        creds_path.write_text(
            json.dumps({
                "version": 1,
                "items": [{
                    "id": "pat-1", "kind": "ado_pat", "label": "测试 PAT", "customer": "",
                    "expires_on": "2020-01-01", "renew_hint": "", "path": "", "command": "",
                    "git_check_url": "", "updated_at": "2020-01-01T00:00:00+08:00",
                }],
            }),
            encoding="utf-8",
        )
        import io

        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch.dict(
            os.environ,
            {"AICLI_APPDATA_DIR": str(cfg_dir), "AICLI_LOCALAPPDATA_DIR": str(local_dir)},
        ), mock.patch("sys.stdout", out_buf), mock.patch("sys.stderr", err_buf):
            rc = cli_main(["status", "--json"])
        # stdout 仍是纯 JSON 数组；告警只走 stderr；过期凭据使退出码为 1
        data = json.loads(out_buf.getvalue())
        self.assertIsInstance(data, list)
        self.assertIn("过期", err_buf.getvalue())
        self.assertEqual(rc, 1)

    def test_creds_health_run_without_command_prints_message(self) -> None:
        from aicli.cli import main as cli_main

        cfg_dir = self.base / "cfg2"
        local_dir = self.base / "local2"
        cfg_dir.mkdir()
        local_dir.mkdir()
        (cfg_dir / "creds.json").write_text(
            json.dumps({
                "version": 1,
                "items": [{
                    "id": "pat-1", "kind": "ado_pat", "label": "测试 PAT", "customer": "",
                    "expires_on": "2099-01-01", "renew_hint": "", "path": "", "command": "",
                    "git_check_url": "", "updated_at": "2020-01-01T00:00:00+08:00",
                }],
            }),
            encoding="utf-8",
        )
        import io

        out_buf = io.StringIO()
        with mock.patch.dict(
            os.environ,
            {"AICLI_APPDATA_DIR": str(cfg_dir), "AICLI_LOCALAPPDATA_DIR": str(local_dir)},
        ), mock.patch("sys.stdout", out_buf):
            rc = cli_main(["creds-health", "run", "pat-1", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("未配置续期命令", out_buf.getvalue())

    def test_safe_nonneg_int_rejects_nan_and_infinity(self) -> None:
        self.assertIsNone(safe_nonneg_int(float("nan")))
        self.assertIsNone(safe_nonneg_int(float("inf")))
        self.assertEqual(safe_nonneg_int(3), 3)
        self.assertIsNone(safe_nonneg_int(1.5))

    def test_invalid_expiry_does_not_crash_health_report(self) -> None:
        item = CredItem(
            id="bad", kind="ado_pat", label="坏日期", customer="", expires_on="not-a-date",
            renew_hint="", path="", command="", git_check_url="", updated_at="",
        )
        state = evaluate(item)
        self.assertEqual(state["status"], "invalid")
        path = self.base / "creds.json"
        path.write_text(json.dumps({"version": 1, "items": [item.to_dict()]}), encoding="utf-8")
        report = health_report(path)
        self.assertIn("bad", report["invalid"])
        self.assertFalse(report["ok"])
        self.assertTrue(any("到期日无效" in a for a in report["alerts"]))

    def test_redirect_handler_rejects_cross_host(self) -> None:
        import urllib.request

        handler = _NoHttpsDowngradeRedirectHandler()
        req = urllib.request.Request("https://api.example.com/models", headers={"Authorization": "Bearer secret"})
        with self.assertRaises(urllib.error.URLError) as ctx:
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.net/steal")
        self.assertIn("跨主机", str(ctx.exception))

    def test_probe_5xx_fallback_is_not_ok(self) -> None:
        import urllib.error

        class FakeOpener:
            def __init__(self) -> None:
                self.calls = 0

            def open(self, req, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
                raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)

        from aicli.providers import ProviderSpec

        spec = ProviderSpec(id="custom", display_name="自定义", secret_name="k", env_key="K")

        res = probe_target(
            {
                "tool": "claude",
                "provider": spec,
                "provider_label": "p",
                "base_url": "https://api.example.com/v1",
                "model": "m",
                "api_key": "k",
            },
            opener=FakeOpener(),
        )
        self.assertFalse(res.ok)

    def test_models_sync_unknown_provider_and_skipped_status(self) -> None:
        cfg = self.base / "config.toml"
        cfg.write_text(
            "[presets.claude]\n"
            'p1 = { name = "p1", provider = "deepseek", model = "deepseek-unknown-model" }\n'
            'p2 = { name = "p2", provider = "ghost-provider", model = "x" }\n',
            encoding="utf-8",
        )
        class _EmptyStore:
            def get(self, name):
                return None
            def all_values(self):
                return []
        def offline_opener(req, timeout=None):
            raise OSError("offline test")

        report = run_models_sync(cfg, _EmptyStore(), opener=offline_opener)
        self.assertEqual(report["unknown_providers"], ["ghost-provider"])
        # 无密钥的提供方状态为 skipped_no_key，不应把所有本地模型都计为 drift
        for item in report["results"]:
            if item["status"] == "skipped_no_key":
                self.assertEqual(item["missing"], [])
        self.assertEqual(report["drift_count"], 0)

    def test_remove_inline_price(self) -> None:
        cfg = self.base / "config.toml"
        cfg.write_text('[prices]\n"m1" = { input = 1.0, output = 2.0 }\n"m2" = { input = 3.0, output = 4.0 }\n', encoding="utf-8")
        self.assertTrue(remove_model_price(cfg, "m1"))
        table = load_price_table(cfg)
        self.assertNotIn("m1", table.prices)
        self.assertIn("m2", table.prices)

    def test_toml_dotted_conflict_raises_clear_error(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            set_toml_keys('a.b = 1\n', (), {"a": 2})
        self.assertIn("点分键", str(ctx.exception))

    def test_toml_root_insert_keeps_header_comment(self) -> None:
        out = set_toml_keys("# file header\n\n[scan]\nx = 1\n", (), {"model": "m"})
        lines = [ln for ln in out.splitlines() if ln.strip()]
        self.assertEqual(lines[0], "# file header")
        self.assertIn("model = \"m\"", out)

    def test_usage_store_wal_and_busy_timeout(self) -> None:
        db = self.base / "usage.db"
        store = UsageStore(db)
        try:
            mode = store.conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
        finally:
            store.close()

    def test_invalid_cred_expiry_fails_doctor_and_status_json(self) -> None:
        import io
        from aicli.cli import main as cli_main
        from aicli.doctor import run_doctor
        from aicli.paths import get_paths

        cfg_dir = self.base / "cfg_inv"
        local_dir = self.base / "local_inv"
        cfg_dir.mkdir()
        local_dir.mkdir()
        (cfg_dir / "creds.json").write_text(
            json.dumps({
                "version": 1,
                "items": [{
                    "id": "bad-date", "kind": "ado_pat", "label": "坏日期凭据", "customer": "",
                    "expires_on": "2026-99-99", "renew_hint": "", "path": "", "command": "",
                    "git_check_url": "", "updated_at": "",
                }],
            }),
            encoding="utf-8",
        )
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with mock.patch.dict(
            os.environ,
            {
                "AICLI_HOME": str(self.base / "home_inv"),
                "AICLI_APPDATA_DIR": str(cfg_dir),
                "AICLI_LOCALAPPDATA_DIR": str(local_dir),
            },
        ):
            doc = run_doctor(get_paths())
            self.assertFalse(doc["ok"])
            self.assertTrue(any("凭据登记异常" in iss for iss in doc["issues"]))
            with mock.patch("sys.stdout", out_buf), mock.patch("sys.stderr", err_buf):
                rc = cli_main(["status", "--json"])
        self.assertEqual(rc, 1)
        self.assertIsInstance(json.loads(out_buf.getvalue()), list)
        self.assertIn("登记异常", err_buf.getvalue())

    def test_claude_logs_inherit_cwd_from_preceding_user_line(self) -> None:
        from aicli.usage.claude_logs import parse_claude_file

        log = self.base / "cc_user_cwd.jsonl"
        lines = [
            json.dumps({
                "type": "user",
                "sessionId": "s-u1",
                "cwd": r"C:\1A.Work\Carlsberg\Code\app",
                "timestamp": "2026-12-18T03:11:50.000Z",
                "message": {"role": "user", "content": "SECRET_PROMPT_NEVER_STORED"},
            }),
            json.dumps({
                "type": "assistant",
                "sessionId": "s-u1",
                "timestamp": "2026-12-18T03:11:57.000Z",
                "message": {
                    "id": "m-u1",
                    "model": "deepseek-flash",
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 20,
                        "cache_read_input_tokens": 0,
                        "cache_creation_input_tokens": 0,
                    },
                },
            }),
        ]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        res = parse_claude_file(log, 0, {}, None)
        self.assertEqual(len(res.events), 1)
        self.assertEqual(res.events[0].project, "Carlsberg")
        self.assertEqual(res.events[0].cwd, r"C:\1A.Work\Carlsberg\Code\app")


if __name__ == "__main__":
    unittest.main()
