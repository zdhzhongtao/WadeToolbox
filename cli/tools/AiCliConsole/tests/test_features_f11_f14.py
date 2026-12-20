"""Tests for F-11 export usage, F-12 models-sync, F-13 creds-health."""

import contextlib
import csv
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "src"))

from aicli.cli import main
from aicli.creds import (
    CredItem,
    CredsHealthError,
    add_item,
    evaluate,
    health_report,
    load_items,
    remove_item,
    run_renewal,
    update_item,
)
from aicli.doctor import run_doctor
from aicli.models_sync import run_models_sync
from aicli.paths import get_paths
from aicli.secrets import SecretStore
from aicli.usage.export import export_usage_csv
from aicli.usage.pricetable import load_price_table, set_model_price
from aicli.usage.store import UsageStore


class _TempEnv(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR", "DEEPSEEK_API_KEY")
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


class _FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, limit: int = -1) -> bytes:
        return self._body[:limit] if limit is not None and limit >= 0 else self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class TestExportUsage(_TempEnv):
    def setUp(self) -> None:
        super().setUp()
        cc = self.paths.claude_projects / "demo"
        cc.mkdir(parents=True, exist_ok=True)
        shutil.copy2(FIXTURES / "claude_session.jsonl", cc / "sess.jsonl")
        set_model_price(self.paths.config_path, "deepseek-flash", input_price=2.0, output_price=3.0)

    def test_detail_csv_bom_columns_cost_and_formula_guard(self) -> None:
        with UsageStore(self.paths.usage_db_path) as store:
            store.sync(self.paths)
            store.conn.execute(
                """INSERT INTO usage_events
                   (tool, session_id, event_id, agent_id, model, ts_utc, local_date,
                    cwd, project, input_tokens, output_tokens, cache_read_tokens,
                    cache_write_tokens, source_file)
                   VALUES ('claude', 's1', 'e1', 'main', '=cmd|calc', '2026-12-20T00:00:00Z',
                           '2026-12-20', '=HYPERLINK("x")', '=1+1', 1000, 0, 0, 0, 'x.jsonl')"""
            )
            store.conn.commit()
            target = self.root / "export.csv"
            result = export_usage_csv(
                store,
                reports_dir=self.paths.reports_dir,
                out_path=target,
                price_table=load_price_table(self.paths.config_path),
            )
            self.assertEqual(result.mode, "detail")
            self.assertEqual(result.rows, 3)
            raw = target.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            with target.open("r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 3)
            self.assertIn("estimated_cost_cny", rows[0])
            injected = next(r for r in rows if r["model"] == "'=cmd|calc")
            self.assertEqual(injected["project"], "'=1+1")
            self.assertEqual(injected["cwd"], "'=HYPERLINK(\"x\")")
            priced = [r for r in rows if r["model"] == "deepseek-flash"]
            self.assertTrue(priced)
            self.assertNotEqual(priced[0]["estimated_cost_cny"], "")

    def test_summary_csv_and_cli_export(self) -> None:
        code, out, _ = self._run(["export", "usage", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "detail")
        self.assertTrue(Path(payload["path"]).is_file())

        code, out, _ = self._run(["export", "usage", "--by", "tool", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["mode"], "summary")
        with open(payload["path"], encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertTrue(rows)
        self.assertIn("group", rows[0])

        code, out, _ = self._run(["export", "usage", "--from", "2026-13-99", "--json"])
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out)["ok"])


class TestModelsSync(_TempEnv):
    def _fake_open(self, payload: dict, seen: list[str]):
        def fake(req, timeout=10.0):
            seen.append(req.full_url)
            return _FakeResponse(200, json.dumps(payload).encode("utf-8"))

        return fake

    def test_missing_and_renamed_models(self) -> None:
        os.environ["DEEPSEEK_API_KEY"] = "sk-fake-1234567890"
        seen: list[str] = []
        opener = self._fake_open(
            {"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro-new"}]}, seen
        )
        report = run_models_sync(
            self.paths.config_path,
            SecretStore(self.paths.secrets_path),
            provider_filter="deepseek",
            opener=opener,
        )
        self.assertFalse(report["ok"])
        result = report["results"][0]
        self.assertEqual(result["status"], "ok")
        self.assertEqual(seen, ["https://api.deepseek.com/models"])
        self.assertIn("deepseek-v4-pro", result["missing"])
        self.assertIn("deepseek-v4-flash", result["missing"])
        self.assertEqual(result["added"], ["deepseek-v4-pro-new"])
        hint = next(h for h in result["renamed"] if h["old"] == "deepseek-v4-pro")
        self.assertEqual(hint["candidate"], "deepseek-v4-pro-new")
        self.assertIn("claude/ds-pro-1m", result["references"]["deepseek-v4-pro"])

    def test_no_key_is_skipped_and_401_is_error(self) -> None:
        os.environ.pop("DEEPSEEK_API_KEY", None)
        report = run_models_sync(
            self.paths.config_path,
            SecretStore(self.paths.secrets_path),
            provider_filter="deepseek",
            opener=lambda req, timeout=10.0: _FakeResponse(200, b"{}"),
        )
        self.assertEqual(report["results"][0]["status"], "skipped_no_key")

        os.environ["DEEPSEEK_API_KEY"] = "sk-fake-1234567890"

        def unauthorized(req, timeout=10.0):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO())

        report = run_models_sync(
            self.paths.config_path,
            SecretStore(self.paths.secrets_path),
            provider_filter="deepseek",
            opener=unauthorized,
        )
        self.assertEqual(report["results"][0]["status"], "auth_failed")
        self.assertEqual(report["error_count"], 1)

    def test_cli_models_sync_json(self) -> None:
        os.environ["DEEPSEEK_API_KEY"] = "sk-fake-1234567890"
        with mock.patch("aicli.cli.run_models_sync", return_value={"ok": True, "results": [], "drift_count": 0, "error_count": 0, "message": ""}):
            code, out, _ = self._run(["models-sync", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])


class TestCredsHealth(_TempEnv):
    def _item(self, item_id: str, days: int, **kwargs) -> CredItem:
        expiry = (date.today() + timedelta(days=days)).isoformat()
        return CredItem(
            id=item_id,
            kind=kwargs.pop("kind", "pfx_cert"),
            label=kwargs.pop("label", item_id),
            customer=kwargs.pop("customer", "Carlsberg"),
            expires_on=expiry,
            renew_hint=kwargs.pop("hint", "申请新证书"),
            path=kwargs.pop("path", ""),
            command=kwargs.pop("command", ""),
            git_check_url=kwargs.pop("git_check", ""),
            updated_at="2026-12-20T00:00:00+08:00",
        )

    def test_add_evaluate_update_and_remove(self) -> None:
        add_item(self.paths.creds_path, self._item("cert-a", 3))
        add_item(self.paths.creds_path, self._item("cert-old", -2))
        report = health_report(self.paths.creds_path)
        self.assertEqual(report["expiring"], ["cert-a"])
        self.assertEqual(report["expired"], ["cert-old"])
        self.assertTrue(any("即将到期" in a for a in report["alerts"]))
        self.assertTrue(any("[过期]" in a for a in report["alerts"]))
        self.assertEqual(evaluate(self._item("cert-a", 7), window_days=7)["status"], "expiring")
        self.assertEqual(evaluate(self._item("cert-a", 8), window_days=7)["status"], "ok")
        with self.assertRaises(CredsHealthError):
            add_item(self.paths.creds_path, self._item("cert-a", 10))
        with self.assertRaises(CredsHealthError):
            add_item(self.paths.creds_path, self._item("bad id!", 10))
        with self.assertRaises(CredsHealthError):
            update_item(self.paths.creds_path, "cert-a", expires_on="2026-99-99")
        new_expiry = (date.today() + timedelta(days=90)).isoformat()
        update_item(self.paths.creds_path, "cert-a", expires_on=new_expiry)
        updated = next(i for i in load_items(self.paths.creds_path) if i.id == "cert-a")
        self.assertEqual(updated.expires_on, new_expiry)
        self.assertTrue(remove_item(self.paths.creds_path, "cert-old"))
        self.assertFalse(remove_item(self.paths.creds_path, "cert-old"))

    def test_renewal_command_and_git_check(self) -> None:
        item = self._item("ado-pat", 2, kind="ado_pat", command="更新ADO-PAT.cmd", git_check="https://example.com/repo.git")
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(list(args))
            if args[0] == "git":
                return mock.Mock(returncode=0, stdout=b"ok", stderr=b"")
            return mock.Mock(returncode=0, stdout=b"updated", stderr=b"")

        result = run_renewal(item, runner=fake_run)
        self.assertTrue(result["ok"])
        self.assertEqual(calls[0][:2], ["cmd.exe", "/c"])
        self.assertIn("更新ADO-PAT.cmd", calls[0][2])
        self.assertEqual(calls[1][:3], ["git", "ls-remote", "--exit-code"])
        self.assertEqual(result["git_check"]["ok"], True)
        self.assertEqual(fake_run.__name__, "fake_run")

    def test_renewal_git_failure_and_missing_command(self) -> None:
        item = self._item("ado-pat", 2, kind="ado_pat", command="更新ADO-PAT.cmd", git_check="https://example.com/repo.git")

        def bad_git(args, **kwargs):
            if args[0] == "git":
                return mock.Mock(returncode=128, stdout=b"", stderr=b"denied")
            return mock.Mock(returncode=0, stdout=b"", stderr=b"")

        result = run_renewal(item, runner=bad_git)
        self.assertFalse(result["ok"])
        self.assertFalse(result["git_check"]["ok"])

        no_cmd = self._item("no-cmd", 2)
        self.assertTrue(run_renewal(no_cmd, runner=bad_git)["skipped"])

    def test_cli_status_doctor_and_creds_commands(self) -> None:
        code, out, _ = self._run(["creds-health", "add", "--id", "ado-1", "--kind", "ado_pat", "--expires",
                                  (date.today() + timedelta(days=2)).isoformat(), "--label", "嘉士伯 PAT", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        code, out, _ = self._run(["creds-health", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["expiring"], ["ado-1"])

        code, out, _ = self._run(["creds-health", "remove", "ado-1", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["removed"])

        add_item(self.paths.creds_path, self._item("expired-1", -1))
        code, out, err = self._run(["status"])
        self.assertEqual(code, 1)
        self.assertIn("[过期]", out + err)

        report = run_doctor(self.paths)
        self.assertFalse(report["ok"])
        self.assertTrue(any("凭据过期" in issue for issue in report["issues"]))

        with mock.patch("aicli.cli.run_renewal", return_value={"ok": True, "message": "已续期", "output_tail": ""}):
            code, out, _ = self._run(["creds-health", "run", "expired-1", "--yes", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
