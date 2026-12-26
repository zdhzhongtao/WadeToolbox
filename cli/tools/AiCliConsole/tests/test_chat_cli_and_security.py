"""Security, redaction, CLI integration, open fallback, export, view, and cs.cmd tests."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "chat"
sys.path.insert(0, str(ROOT / "src"))

from aicli.chat.exporter import export_session_markdown
from aicli.chat.opener import open_session
from aicli.chat.redact import redact_chat_text
from aicli.chat.sync import sync_chat_index
from aicli.cli import main as cli_main
from aicli.paths import get_paths


class TestChatSecurityAndCLI(unittest.TestCase):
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

        cc_dir = self.paths.claude_projects / "demo"
        cc_dir.mkdir(parents=True, exist_ok=True)
        self.cc_file = cc_dir / "cc-sess-0001.jsonl"
        shutil.copy2(FIXTURES / "claude_chat.jsonl", self.cc_file)

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = cli_main(argv)
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_dedicated_redactor_masks_secrets_and_preserves_uuids(self) -> None:
        guid = "12345678-1234-1234-1234-123456789abc"
        sample = (
            f"CorrelationId={guid} "
            "sk-1234567890abcdef1234 "
            "Bearer abcdefghijklmnop1234 "
            "password=MySuperPassword99 "
            "api_key=my_secret_api_key_88 "
            "client_secret=my_client_secret_77 "
            'ANTHROPIC_AUTH_TOKEN="sk-ant-9988776655443322"'
        )
        red = redact_chat_text(sample)
        # UUID/GUID MUST be preserved verbatim!
        self.assertIn(guid, red)
        # Secrets MUST be masked!
        for secret in (
            "sk-1234567890abcdef1234",
            "abcdefghijklmnop1234",
            "MySuperPassword99",
            "my_secret_api_key_88",
            "my_client_secret_77",
            "sk-ant-9988776655443322",
        ):
            self.assertNotIn(secret, red, f"Secret leaked: {secret} in {red}")

    def test_static_import_redline_for_chat_package(self) -> None:
        chat_dir = ROOT / "src" / "aicli" / "chat"
        forbidden_modules = {"secrets", "keys", "creds", "format", "store"}
        for py_file in chat_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("aicli.secrets", alias.name)
                        self.assertNotIn("aicli.keys", alias.name)
                        self.assertNotIn("aicli.creds", alias.name)
                        self.assertNotIn("aicli.usage.store", alias.name)
                        self.assertNotIn("aicli.format", alias.name)
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    names = {a.name for a in node.names}
                    self.assertNotIn("secrets", mod.split("."))
                    self.assertNotIn("keys", mod.split("."))
                    self.assertNotIn("creds", mod.split("."))
                    if mod.endswith("usage.store") or mod == "store":
                        self.fail(f"Forbidden import of usage.store in {py_file}")
                    if mod.endswith("format") or "format" in mod.split("."):
                        self.assertNotIn("redact_text", names, f"Forbidden format.redact_text in {py_file}")
                    self.assertFalse(
                        names & {"secrets", "keys", "creds"} and "aicli" in mod,
                        f"Forbidden import in {py_file}: from {mod} import {names}",
                    )
                    _ = forbidden_modules

    def test_readonly_commands_do_not_create_chat_db_and_usage_db_clean(self) -> None:
        self.assertFalse(self.paths.chat_db_path.exists())
        code, out, _ = self._run_cli(["chat", "stats", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["indexed"])
        self.assertFalse(self.paths.chat_db_path.exists())

        code, out, _ = self._run_cli(["chat", "view", "--json"])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(out)["indexed"])
        self.assertFalse(self.paths.chat_db_path.exists())

        # Index chat + run usage -> usage.db has NO chat message bodies
        sync_chat_index(self.paths, full=True)
        self.assertTrue(self.paths.chat_db_path.exists())
        code, _, _ = self._run_cli(["usage", "--by", "tool", "--json"])
        self.assertEqual(code, 0)
        with contextlib.closing(sqlite3.connect(str(self.paths.usage_db_path))) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertNotIn("messages", tables)
            self.assertNotIn("messages_fts", tables)
            self.assertNotIn("sessions", tables)
            dump = json.dumps(conn.execute("SELECT * FROM usage_events").fetchall(), ensure_ascii=False)
            self.assertNotIn("Dataverse 提交失败", dump)
            self.assertNotIn("getUserProfile", dump)

    def test_search_show_export_open_view_and_cs_cmd(self) -> None:
        code, out, _ = self._run_cli(["chat", "index", "--full", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["added"], 1)

        # search --json writes chat_last.json and masks secret while preserving GUID
        code, out, _ = self._run_cli(["chat", "search", "Dataverse", "--json"])
        self.assertEqual(code, 0)
        sdata = json.loads(out)
        self.assertEqual(sdata["count"], 1)
        self.assertTrue(self.paths.chat_last_path.exists())
        last = json.loads(self.paths.chat_last_path.read_text(encoding="utf-8"))
        self.assertEqual(last["results"][0]["session_id"], "cc-sess-0001")
        self.assertNotIn("snippet", last["results"][0])  # metadata only

        # show specific turn with --json
        code, out, _ = self._run_cli(["chat", "show", "cc-sess-0001:2", "--full", "--json"])
        self.assertEqual(code, 0)
        shdata = json.loads(out)
        self.assertEqual(shdata["selected_turn"], 2)
        self.assertEqual(len(shdata["turns"]), 1)
        combined = "\n".join(m["text"] for m in shdata["turns"][0]["messages"])
        self.assertIn("12345678-1234-1234-1234-123456789abc", combined)
        self.assertNotIn("SuperSecret99", combined)
        self.assertNotIn("mysecrettoken12345678", combined)

        # export defaults to reports\chat-*.md
        exp = export_session_markdown(self.paths, "cc-sess-0001")
        self.assertTrue(exp["ok"])
        exp_path = Path(str(exp["path"]))
        self.assertTrue(exp_path.exists())
        self.assertEqual(exp_path.parent.resolve(), self.paths.reports_dir.resolve())
        md = exp_path.read_text(encoding="utf-8")
        self.assertIn("## Turn 1", md)
        self.assertIn("## Turn 2", md)
        self.assertIn("12345678-1234-1234-1234-123456789abc", md)
        self.assertNotIn("sk-abcdef1234567890abcdef", md)

        # open via chat_last.json index: success uses shell=False and cwd when dir exists
        existing_cwd = self.root / "work_cwd"
        existing_cwd.mkdir()
        last["results"][0]["cwd"] = str(existing_cwd)
        self.paths.chat_last_path.write_text(json.dumps(last), encoding="utf-8")
        captured: dict[str, object] = {}

        def fake_runner(argv, *, cwd=None, shell=False):
            captured["argv"] = argv
            captured["cwd"] = cwd
            captured["shell"] = shell
            return SimpleNamespace(returncode=0)

        with mock.patch("aicli.chat.opener.shutil.which", return_value="claude"):
            ores = open_session(self.paths, "1", runner=fake_runner)
        self.assertTrue(ores["ok"])
        self.assertFalse(ores["fallback"])
        self.assertEqual(captured["argv"], ["claude", "--resume", "cc-sess-0001"])
        self.assertEqual(captured["cwd"], str(existing_cwd))
        self.assertFalse(captured["shell"])

        # open fallback when CLI missing
        fb_calls: list[Path] = []
        with mock.patch("aicli.chat.opener.shutil.which", return_value=None):
            fres = open_session(self.paths, "1", fallback_opener=fb_calls.append)
        self.assertTrue(fres["ok"])
        self.assertTrue(fres["fallback"])
        self.assertEqual(fb_calls, [self.cc_file])

        # view --json contract
        code, out, _ = self._run_cli(["chat", "view", "--query", "Dataverse", "--session", "cc-sess-0001", "--turn", "1", "--json"])
        self.assertEqual(code, 0)
        vdata = json.loads(out)
        self.assertTrue(vdata["ok"])
        self.assertTrue(vdata["indexed"])
        self.assertEqual(vdata["mode"], "search")
        self.assertEqual(vdata["stats"]["session_count"], 1)
        self.assertEqual(vdata["detail"]["session"]["session_id"], "cc-sess-0001")
        self.assertIn("suggested_scope", vdata["detail"])
        self.assertIn("Carlsberg", vdata["projects"])

        # cs.cmd passthrough (Windows)
        if os.name == "nt":
            cs_cmd = ROOT / "cs.cmd"
            proc = subprocess.run(
                [str(cs_cmd), "stats", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            cs_data = json.loads(proc.stdout)
            self.assertEqual(cs_data["session_count"], 1)

    def test_chat_webui_view_hygiene(self) -> None:
        chat_js = ROOT / "webui" / "views" / "chat.js"
        self.assertTrue(chat_js.is_file())
        text = chat_js.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("outerHTML", text)
        self.assertNotIn("document.write", text)
        self.assertIsNone(re.search(r"https?://(?!www\.w3\.org/2000/svg)", text))
        for cmd_id in ("chat-index", "chat-export", "chat-open", "mem-add"):
            self.assertIn(cmd_id, text)


if __name__ == "__main__":
    unittest.main()
