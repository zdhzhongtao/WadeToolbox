"""Dispatcher, ResultStatus adapter, artifacts, and audit logger unit tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HUB_SRC = Path(__file__).resolve().parents[1] / "src"
if str(HUB_SRC) not in sys.path:
    sys.path.insert(0, str(HUB_SRC))

from wadehub.adapter import adapt_result
from wadehub.artifacts import ArtifactRegistry
from wadehub.audit import AuditLogger, mask_argv, mask_params, read_tool_log_tail, redact_text
from wadehub.dispatcher import (
    ParamValidationError,
    SubprocessOutcome,
    build_child_env,
    build_command_argv,
    validate_and_normalize_params,
)


class TestDispatcher(unittest.TestCase):
    def setUp(self) -> None:
        self.cmd_def = {
            "id": "search",
            "argv": ["sub", "search"],
            "mode": "write",
            "output": "json",
            "preview_args": ["--dry-run"],
            "commit_args": ["--yes"],
            "inject_args": ["--no-color"],
            "escalations": [
                {"flag": "--force", "label": "force"},
                {"flag": "--confirm-large", "label": "large"},
            ],
            "params": [
                {"name": "query", "kind": "positional", "position": 0, "type": "string", "required": True},
                {"name": "tag", "kind": "option", "flag": "--tag", "type": "string", "multiple": True},
                {"name": "actions", "kind": "option", "flag": "--actions", "type": "string", "multiple": True, "join": ","},
                {"name": "flag", "kind": "flag", "flag": "--flag", "type": "bool"},
                {"name": "secret_opt", "kind": "option", "flag": "--secret", "type": "string", "hidden": True},
            ],
        }

    def test_argv_builder_and_positional_isolation(self) -> None:
        norm = validate_and_normalize_params(
            self.cmd_def,
            {"query": "-dash-term", "tag": ["a", "-b"], "actions": ["F-01", "F-02"], "flag": True},
        )
        argv = build_command_argv(
            package="demo",
            command_def=self.cmd_def,
            normalized_params=norm,
            phase="commit",
            escalate=["--confirm-large", "--force", "--not-allowed"],
        )
        self.assertEqual(argv[1:7], ["-P", "-X", "utf8", "-B", "-m", "demo"])
        self.assertEqual(argv[7:9], ["sub", "search"])
        self.assertIn("--tag= -b".replace(" ", ""), argv)
        self.assertIn("--actions", argv)
        self.assertIn("F-01,F-02", argv)
        self.assertIn("--yes", argv)
        self.assertIn("--force", argv)
        self.assertIn("--confirm-large", argv)
        self.assertNotIn("--not-allowed", argv)
        self.assertIn("--json", argv)
        self.assertIn("--no-color", argv)
        sep_idx = argv.index("--")
        self.assertEqual(argv[sep_idx + 1 :], ["-dash-term"])

    def test_reject_hidden_and_unknown_and_traversal(self) -> None:
        with self.assertRaises(ParamValidationError):
            validate_and_normalize_params(self.cmd_def, {"query": "ok", "secret_opt": "evil"})
        with self.assertRaises(ParamValidationError):
            validate_and_normalize_params(self.cmd_def, {"query": "ok", "unknown": "x"})

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "allowed"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_text("x", encoding="utf-8")
            path_cmd = {
                "id": "open",
                "params": [
                    {
                        "name": "file",
                        "kind": "positional",
                        "position": 0,
                        "type": "path",
                        "required": True,
                        "path_root": [str(root)],
                    }
                ],
            }
            with self.assertRaises(ParamValidationError):
                validate_and_normalize_params(path_cmd, {"file": str(outside)})

    def test_child_env_isolation(self) -> None:
        fake_env = {
            "PATH": "C:\\Windows\\System32",
            "ANTHROPIC_API_KEY": "sk-ant-should-not-leak",
            "OPENAI_API_KEY": "sk-openai-should-not-leak",
            "PYTHONSTARTUP": "evil.py",
            "HTTP_PROXY": "http://127.0.0.1:7890",
        }
        with mock.patch.dict(os.environ, fake_env, clear=True):
            env = build_child_env(Path("C:/tmp/tool"), "src")
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("PYTHONSTARTUP", env)
        self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:7890")
        self.assertEqual(env["PYTHONUTF8"], "1")
        self.assertEqual(env["NO_COLOR"], "1")


class TestAdapterAndArtifacts(unittest.TestCase):
    def test_result_status_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = ArtifactRegistry(Path(tmp) / "tmp")
            allowed_dir = Path(tmp) / "reports"
            allowed_dir.mkdir()
            rep = allowed_dir / "index.html"
            rep.write_text("<html>ok</html>", encoding="utf-8")
            outside = Path(tmp) / "secret.html"
            outside.write_text("<html>nope</html>", encoding="utf-8")

            # Rule 2: warning exit code
            res_warn = adapt_result(
                task_id="t1",
                tool_id="aicli",
                command_def={"id": "status", "output": "json", "result": {"warning_exit_codes": [1]}},
                phase="commit",
                outcome=SubprocessOutcome(1, b'[{"tool":"claude"}]', b"alert", 10),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_warn["status"], "warning")
            self.assertEqual(res_warn["kind"], "json")

            # Rule 3: non-zero exit code with empty stdout preserves stderr (no JSON parse error mask)
            res_err = adapt_result(
                task_id="t2",
                tool_id="vj",
                command_def={
                    "id": "restore",
                    "output": "json",
                    "escalations": [{"flag": "--force", "label": "force", "error_match": "请加 --force"}],
                },
                phase="commit",
                outcome=SubprocessOutcome(2, b"", "冲突，请加 --force".encode("utf-8"), 15),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_err["status"], "failed")
            self.assertEqual(res_err["kind"], "text")
            self.assertIn("请加 --force", res_err["stderr"])
            self.assertEqual(res_err["available_escalations"][0]["flag"], "--force")

            # Rule 4: preview phase returns ok even if ok: false
            res_prev = adapt_result(
                task_id="t3",
                tool_id="aicli",
                command_def={
                    "id": "use",
                    "output": "json",
                    "escalations": [{"flag": "--force", "label": "force", "when_result_path": "external_modified"}],
                },
                phase="preview",
                outcome=SubprocessOutcome(0, b'{"ok": false, "external_modified": true}', b"", 5),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_prev["status"], "ok")
            self.assertEqual(res_prev["status_badge"], "preview")
            self.assertEqual(res_prev["available_escalations"][0]["flag"], "--force")

            # Rule 5: top-level array + artifact allowlist filtering
            res_arr = adapt_result(
                task_id="t4",
                tool_id="wi",
                command_def={"id": "failures", "output": "json"},
                phase="commit",
                outcome=SubprocessOutcome(0, b'[{"path":"a.md"}]', b"", 5),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_arr["status"], "ok")

            payload = json.dumps({"html": str(rep), "bad": str(outside), "status": "applied"}).encode("utf-8")
            res_art = adapt_result(
                task_id="t5",
                tool_id="vj",
                command_def={
                    "id": "report",
                    "output": "json",
                    "result": {"status_path": "status"},
                    "artifacts": [
                        {"path": "html", "label": "报告"},
                        {"path": "bad", "label": "越界"},
                    ],
                },
                phase="commit",
                outcome=SubprocessOutcome(0, payload, b"", 5),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(len(res_art["artifacts"]), 1)
            self.assertEqual(res_art["artifacts"][0]["kind"], "html")

            # Rule 5: status_map failure & false_ok_status warning
            res_rb = adapt_result(
                task_id="t6",
                tool_id="vj",
                command_def={"id": "apply", "output": "json", "result": {"status_path": "status"}},
                phase="commit",
                outcome=SubprocessOutcome(0, b'{"status":"failed_and_rolled_back"}', b"", 5),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_rb["status"], "failed")

            res_ch = adapt_result(
                task_id="t7",
                tool_id="aicli",
                command_def={"id": "creds", "output": "json", "result": {"ok_path": "ok", "false_ok_status": "warning"}},
                phase="commit",
                outcome=SubprocessOutcome(0, b'{"ok":false}', b"", 5),
                artifact_registry=reg,
                effective_artifact_dirs=[str(allowed_dir)],
            )
            self.assertEqual(res_ch["status"], "warning")

    def test_command_line_in_result_and_audit_is_redacted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = ArtifactRegistry(Path(tmp) / "tmp")
            outcome = SubprocessOutcome(
                0,
                b'{"ok": true}',
                b"",
                12,
                argv=["python", "-m", "demo", "--token", "sk-secret-abcdefghijkl", "--json", "--", "arg with space"],
            )
            res = adapt_result(
                task_id="t8",
                tool_id="aicli",
                command_def={"id": "x", "output": "json"},
                phase="commit",
                outcome=outcome,
                artifact_registry=reg,
                effective_artifact_dirs=[],
            )
            self.assertIn("--token", res["command_line"])
            self.assertNotIn("sk-secret-abcdefghijkl", res["command_line"])
            self.assertEqual(res["argv"][-1], "arg with space")
            self.assertIn('"arg with space"', res["command_line"])

            ops = Path(tmp) / "ops.jsonl"
            logger = AuditLogger(ops, Path(tmp) / "tasks.jsonl")
            logger.log_operation(
                tool="aicli",
                command="x",
                phase="commit",
                params={},
                command_def={"params": []},
                escalate=[],
                mode="read",
                exit_code=0,
                status="ok",
                duration_ms=12,
                artifacts=[],
                task_id="t8",
                argv=["python", "-m", "demo", "--token", "sk-secret-abcdefghijkl", "--json"],
            )
            q = logger.query_operations(tool="aicli")
            rec = q["items"][0]
            self.assertIn("--json", rec["command_line"])
            self.assertNotIn("sk-secret-abcdefghijkl", json.dumps(rec, ensure_ascii=False))


class TestAuditAndRedaction(unittest.TestCase):
    def test_redaction_and_log_tail(self) -> None:
        raw = "Authorization: Bearer abcdef123456 sk-1234567890abcdef api_key=mysecretvalue"
        red = redact_text(raw)
        self.assertNotIn("abcdef123456", red)
        self.assertNotIn("1234567890abcdef", red)
        self.assertNotIn("mysecretvalue", red)

        masked = mask_params(
            {"name": "claude", "api_key": "supersecret", "custom": "v"},
            {"params": [{"name": "custom", "sensitive": True}]},
        )
        self.assertEqual(masked["name"], "claude")
        self.assertEqual(masked["api_key"], "<masked>")
        self.assertEqual(masked["custom"], "<masked>")

        cmd_def = {"params": [{"name": "api_key", "flag": "--api-key", "sensitive": True}]}
        m1 = mask_argv(["python", "-m", "aicli", "keys", "add", "--api-key", "11111111-2222-3333-4444-555555555555"], cmd_def)
        self.assertEqual(m1[-2:], ["--api-key", "<masked>"])
        m2 = mask_argv(["python", "-m", "aicli", "--api-key=raw-uuid-or-short"], cmd_def)
        self.assertEqual(m2[-1], "--api-key=<masked>")

        with tempfile.TemporaryDirectory() as tmp:
            ops = Path(tmp) / "ops.jsonl"
            tasks = Path(tmp) / "tasks.jsonl"
            logger = AuditLogger(ops, tasks)
            logger.log_operation(
                tool="aicli",
                command="use",
                phase="commit",
                params={"api_key": "sk-secretvalue"},
                command_def={"params": []},
                escalate=[],
                mode="danger",
                exit_code=0,
                status="ok",
                duration_ms=42,
                artifacts=[],
                task_id="t_1",
                stderr="Bearer tokensecret999",
            )
            q = logger.query_operations(tool="aicli", status="ok")
            self.assertEqual(q["total"], 1)
            self.assertEqual(q["items"][0]["params"]["api_key"], "<masked>")
            self.assertNotIn("tokensecret999", q["items"][0]["stderr"])

            ext_log = Path(tmp) / "tool.log"
            ext_log.write_text("line1\nBearer verysecret123\nline3\n", encoding="utf-8")
            tail = read_tool_log_tail({"id": "l", "label": "L", "path": str(ext_log), "format": "text"}, max_lines=2)
            self.assertTrue(tail["exists"])
            self.assertEqual(len(tail["lines"]), 2)
            self.assertNotIn("verysecret123", "\n".join(tail["lines"]))


if __name__ == "__main__":
    unittest.main()
