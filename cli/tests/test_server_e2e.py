"""End-to-end loopback HTTP gateway, security, task scheduling, lifecycle, and UI hygiene tests."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
import unittest

HUB_SRC = Path(__file__).resolve().parents[1] / "src"
if str(HUB_SRC) not in sys.path:
    sys.path.insert(0, str(HUB_SRC))

from wadehub.artifacts import HTML_SANDBOX_CSP
from wadehub.config import get_hub_paths
from wadehub.launch import _probe_existing_instance
from wadehub.presence import PresenceManager
from wadehub.server import VIEW_SANDBOX_CSP, create_server

FAKE_CLI_CODE = r"""
import argparse, json, os, sys, time
from pathlib import Path

def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)

    p_echo = sub.add_parser("echo")
    p_echo.add_argument("text", nargs="?")
    p_echo.add_argument("--json", action="store_true")

    p_items = sub.add_parser("items")
    p_items.add_argument("--json", action="store_true")

    p_danger = sub.add_parser("danger")
    p_danger.add_argument("item")
    p_danger.add_argument("--dry-run", action="store_true")
    p_danger.add_argument("--yes", action="store_true")
    p_danger.add_argument("--force", action="store_true")
    p_danger.add_argument("--json", action="store_true")

    p_rep = sub.add_parser("report")
    p_rep.add_argument("--json", action="store_true")

    p_slow = sub.add_parser("slow")
    p_slow.add_argument("--sec", type=float, default=1.2)
    p_slow.add_argument("--json", action="store_true")

    p_path = sub.add_parser("readpath")
    p_path.add_argument("target")
    p_path.add_argument("--json", action="store_true")

    args = p.parse_args()
    if args.cmd == "echo":
        print(json.dumps({"text": args.text, "secret_leaked": "ANTHROPIC_API_KEY" in os.environ}))
    elif args.cmd == "items":
        print(json.dumps({"items": [{"id": "alpha", "label": "Alpha"}, {"id": "beta", "label": "Beta"}]}))
    elif args.cmd == "danger":
        if args.dry_run:
            print(json.dumps({"ok": True, "external_modified": True, "diff": "-old\n+new"}))
        elif args.yes and args.force:
            print(json.dumps({"ok": True, "applied": True, "item": args.item}))
        else:
            print(json.dumps({"ok": False, "error": "外部修改，请加 --force"}))
            raise SystemExit(1)
    elif args.cmd == "report":
        out_dir = Path(os.environ["LOCALAPPDATA"]) / "FakeTool" / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        html = out_dir / "report.html"
        html.write_text("<html><body><h1>Hi</h1><script>document.title='ok'</script></body></html>", encoding="utf-8")
        print(json.dumps({"html": str(html)}))
    elif args.cmd == "slow":
        time.sleep(args.sec)
        print(json.dumps({"slept": args.sec}))
    elif args.cmd == "readpath":
        print(json.dumps({"target": args.target}))

if __name__ == "__main__":
    main()
"""


def _write_fake_tool(root: Path) -> tuple[Path, Path, Path]:
    tool_dir = root / "FakeTool"
    pkg_dir = tool_dir / "src" / "faketool"
    views_dir = tool_dir / "webui" / "views"
    pkg_dir.mkdir(parents=True)
    views_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__main__.py").write_text(FAKE_CLI_CODE, encoding="utf-8")
    (views_dir / "custom.js").write_text("document.title='</script>'; window.x='</SCRIPT>';", encoding="utf-8")

    allowed_input_dir = root / "AllowedInput"
    allowed_input_dir.mkdir()
    allowed_file = allowed_input_dir / "note.md"
    allowed_file.write_text("hello", encoding="utf-8")
    watch_file = root / "watch.toml"
    watch_file.write_text("v=1", encoding="utf-8")
    log_file = root / "fake.log"
    log_file.write_text("event1\nBearer secret-token-xyz\n", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "id": "faketool",
        "name": "Fake Tool",
        "package": "faketool",
        "src_dir": "src",
        "description": "Test fixture tool",
        "artifact_dirs": ["%LOCALAPPDATA%/FakeTool/reports"],
        "watch_paths": [str(watch_file)],
        "log_files": [{"id": "main", "label": "Main Log", "path": str(log_file), "format": "text"}],
        "commands": [
            {
                "id": "echo",
                "argv": ["echo"],
                "label": "Echo",
                "mode": "read",
                "output": "json",
                "view": "customview",
                "view_path": "webui/views/custom.js",
                "params": [{"name": "text", "kind": "positional", "position": 0, "type": "string"}],
            },
            {
                "id": "items",
                "argv": ["items"],
                "label": "Items",
                "mode": "read",
                "output": "json",
            },
            {
                "id": "danger",
                "argv": ["danger"],
                "label": "Danger",
                "mode": "danger",
                "confirm": True,
                "previewable": True,
                "preview_args": ["--dry-run"],
                "commit_args": ["--yes"],
                "escalations": [
                    {"flag": "--force", "label": "Force", "when_result_path": "external_modified", "error_match": "外部修改"}
                ],
                "result": {"ok_path": "ok"},
                "params": [
                    {
                        "name": "item",
                        "kind": "positional",
                        "position": 0,
                        "type": "enum",
                        "required": True,
                        "options_from": {"command": "items", "items_path": "items", "value_path": "id", "label_path": "label"},
                    }
                ],
            },
            {"id": "report", "argv": ["report"], "label": "Report", "mode": "write", "confirm": False, "artifacts": [{"path": "html", "label": "HTML"}]},
            {"id": "slow-cancel", "argv": ["slow"], "label": "SlowCancel", "mode": "read", "cancelable": True, "params": [{"name": "sec", "kind": "option", "flag": "--sec", "type": "number"}]},
            {"id": "slow-locked", "argv": ["slow"], "label": "SlowLocked", "mode": "write", "confirm": False, "cancelable": False, "params": [{"name": "sec", "kind": "option", "flag": "--sec", "type": "number"}]},
            {"id": "hidden-cmd", "argv": ["echo"], "label": "Hidden", "mode": "danger", "expose": False},
            {"id": "draft-cmd", "argv": ["echo"], "label": "Draft", "mode": "unverified"},
            {
                "id": "readpath",
                "argv": ["readpath"],
                "label": "ReadPath",
                "mode": "read",
                "params": [{"name": "target", "kind": "positional", "position": 0, "type": "path", "required": True, "path_root": [str(allowed_input_dir)]}],
            },
        ],
    }
    (tool_dir / "web_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return tool_dir, allowed_file, watch_file


class TestServerEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.discovery = self.root / "cli"
        self.discovery.mkdir()
        self.appdata = self.root / "appdata"
        self.localappdata = self.root / "localappdata"
        self.appdata.mkdir()
        self.localappdata.mkdir()

        _, self.allowed_file, self.watch_file = _write_fake_tool(self.discovery)

        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "WADEHUB_APPDATA_DIR": str(self.appdata),
                "WADEHUB_LOCALAPPDATA_DIR": str(self.localappdata),
                "LOCALAPPDATA": str(self.localappdata),
                "APPDATA": str(self.appdata),
                "ANTHROPIC_API_KEY": "sk-host-must-not-leak",
            },
        )
        self._env_patch.start()

        self.paths = get_hub_paths(discovery_root=self.discovery)
        self.local_secret = "test_local_secret_12345"
        self.httpd, self.state = create_server(
            paths=self.paths,
            port=0,
            local_secret=self.local_secret,
            disable_watchdog=True,
        )
        self.port = self.state.port
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.state.start_background()
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.cookie = ""
        self.csrf = ""

    def tearDown(self) -> None:
        self.state.cleanup()
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3)
        self._env_patch.stop()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        hdrs = {"Host": f"127.0.0.1:{self.port}"}
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        if self.csrf and method not in ("GET", "HEAD"):
            hdrs["X-WadeHub-Token"] = self.csrf
        data = None
        if body is not None:
            hdrs["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers.items()), exc.read()

    def _bootstrap(self) -> None:
        nonce = self.state.issue_boot_nonce()
        code, hdrs, body = self._req("POST", "/api/bootstrap", {"boot": nonce})
        self.assertEqual(code, 200)
        set_cookie = hdrs.get("Set-Cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        self.cookie = set_cookie.split(";", 1)[0]
        self.csrf = json.loads(body)["data"]["token"]
        # One-time nonce cannot be reused
        code2, _, _ = self._req("POST", "/api/bootstrap", {"boot": nonce})
        self.assertEqual(code2, 401)

    def test_security_boundaries_and_single_instance_probe(self) -> None:
        code, _, body = self._req("GET", "/api/ping")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["data"]["app"], "WadeCliHub")

        # Unauthenticated rejected
        code, _, _ = self._req("GET", "/api/tools")
        self.assertEqual(code, 401)

        # Bad Host rejected
        code, _, _ = self._req("GET", "/api/ping", headers={"Host": "evil.example.com"})
        self.assertEqual(code, 403)

        # CORS preflight rejected without Access-Control headers
        code, hdrs, _ = self._req("OPTIONS", "/api/tools", headers={"Origin": "http://evil.example.com"})
        self.assertEqual(code, 403)
        self.assertNotIn("Access-Control-Allow-Origin", hdrs)

        # Internal boot rejects browser Origin header and wrong secret
        code, _, _ = self._req("POST", "/api/internal/boot", {}, headers={"X-WadeHub-Local-Secret": self.local_secret, "Origin": self.base_url})
        self.assertEqual(code, 403)
        code, _, _ = self._req("POST", "/api/internal/boot", {}, headers={"X-WadeHub-Local-Secret": "wrong"})
        self.assertEqual(code, 401)

        # Single-instance proxy-free probe succeeds
        nonce = _probe_existing_instance({"port": self.port, "local_secret": self.local_secret})
        self.assertIsNotNone(nonce)

        self._bootstrap()
        # Cross-origin write & missing CSRF rejected
        code, _, _ = self._req("POST", "/api/heartbeat", {}, headers={"Origin": "http://evil.example.com"})
        self.assertEqual(code, 403)
        code, _, _ = self._req("POST", "/api/heartbeat", {}, headers={"X-WadeHub-Token": ""})
        self.assertEqual(code, 403)
        code, _, _ = self._req("POST", "/api/heartbeat", {}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(code, 403)

    def test_commands_artifacts_sandbox_tasks_overlay_and_audit(self) -> None:
        self._bootstrap()

        # Dash-prefixed positional isolation + host secret non-leakage
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "echo", "params": {"text": "-dash-query"}, "phase": "commit"})
        self.assertEqual(code, 200)
        res = json.loads(body)["data"]
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["data"]["text"], "-dash-query")
        self.assertFalse(res["data"]["secret_leaked"])
        # Actual executed command line is surfaced (redacted, includes framework flags + params)
        self.assertIn("-m faketool echo", res["command_line"])
        self.assertIn("--json", res["command_line"])
        self.assertIn("-- -dash-query", res["command_line"])
        self.assertIsInstance(res["argv"], list)

        # Hidden / unverified / path traversal rejected
        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "hidden-cmd", "phase": "commit"})
        self.assertEqual(code, 404)
        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "draft-cmd", "phase": "commit"})
        self.assertEqual(code, 400)
        outside = self.root / "outside.md"
        outside.write_text("no", encoding="utf-8")
        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "readpath", "params": {"target": str(outside)}, "phase": "commit"})
        self.assertEqual(code, 400)
        code, _, vbody = self._req("POST", "/api/path/validate", {"tool": "faketool", "command": "readpath", "param": "target", "value": str(self.allowed_file)})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(vbody)["data"]["valid"])

        # Dynamic options
        code, _, body = self._req("POST", "/api/options", {"tool": "faketool", "command": "danger", "param": "item", "args": {}})
        self.assertEqual(code, 200)
        self.assertEqual([i["value"] for i in json.loads(body)["data"]["items"]], ["alpha", "beta"])

        # Danger two-step preview -> unconfirmed rejected -> disallowed escalation rejected -> confirmed commit
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "danger", "params": {"item": "alpha"}, "phase": "preview"})
        prev = json.loads(body)["data"]
        self.assertEqual(prev["status"], "ok")
        self.assertEqual(prev["status_badge"], "preview")
        self.assertEqual(prev["available_escalations"][0]["flag"], "--force")

        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "danger", "params": {"item": "alpha"}, "phase": "commit", "confirm": False})
        self.assertEqual(code, 400)
        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "danger", "params": {"item": "alpha"}, "phase": "commit", "confirm": True, "escalate": ["--evil"]})
        self.assertEqual(code, 409)
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "danger", "params": {"item": "alpha"}, "phase": "commit", "confirm": True, "escalate": ["--force"]})
        self.assertEqual(json.loads(body)["data"]["status"], "ok")

        # Artifact HTML sandbox preview & forced download
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "report", "phase": "commit"})
        art = json.loads(body)["data"]["artifacts"][0]
        code, hdrs, _ = self._req("GET", art["url"])
        self.assertEqual(code, 200)
        self.assertEqual(hdrs.get("Content-Security-Policy"), HTML_SANDBOX_CSP)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        code, hdrs, _ = self._req("GET", art["url"] + "?download=1")
        self.assertEqual(code, 200)
        self.assertIn("attachment", hdrs.get("Content-Disposition", ""))

        # Custom view sandbox host escapes </script> and enforces sandbox CSP
        code, hdrs, body = self._req("GET", "/api/tools/faketool/view/customview")
        self.assertEqual(code, 200)
        self.assertEqual(hdrs.get("Content-Security-Policy"), VIEW_SANDBOX_CSP)
        self.assertEqual(body.count(b"<\\/script>"), 2)

        # Async task cancelable vs non-cancelable
        self._req("PUT", "/api/overlay", {"settings": {"sync_wait_ms": 150}})
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "slow-locked", "params": {"sec": 1.2}, "phase": "commit"})
        tid_locked = json.loads(body)["data"]["task_id"]
        code, _, _ = self._req("POST", f"/api/tasks/{tid_locked}/cancel", {})
        self.assertEqual(code, 409)

        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "slow-cancel", "params": {"sec": 5.0}, "phase": "commit"})
        tid_cancel = json.loads(body)["data"]["task_id"]
        code, _, _ = self._req("POST", f"/api/tasks/{tid_cancel}/cancel", {})
        self.assertEqual(code, 200)
        for _ in range(40):
            _, _, tb = self._req("GET", f"/api/tasks/{tid_cancel}")
            if json.loads(tb)["data"]["status"] == "canceled":
                break
            time.sleep(0.1)
        self.assertEqual(json.loads(tb)["data"]["status"], "canceled")

        # Wait for locked task to complete cleanly
        for _ in range(40):
            _, _, tb = self._req("GET", f"/api/tasks/{tid_locked}")
            if json.loads(tb)["data"]["status"] == "done":
                break
            time.sleep(0.1)
        self.assertEqual(json.loads(tb)["data"]["status"], "done")

        # Overlay: reject system root, disable -> 409, tombstone remove -> hidden -> restore
        sys_root = Path(os.environ.get("SYSTEMROOT", "C:\\Windows"))
        code, _, _ = self._req("PUT", "/api/overlay", {"tools": {"faketool": {"extra_path_roots": [str(sys_root)]}}})
        self.assertEqual(code, 400)

        code, _, _ = self._req("PUT", "/api/overlay", {"tools": {"faketool": {"disabled": True}}})
        self.assertEqual(code, 200)
        code, _, _ = self._req("POST", "/api/run", {"tool": "faketool", "command": "echo", "phase": "commit"})
        self.assertEqual(code, 409)

        code, _, _ = self._req("PUT", "/api/overlay", {"tools": {"faketool": {"disabled": False, "removed": True}}})
        self.assertEqual(code, 200)
        code, _, body = self._req("GET", "/api/tools")
        self.assertEqual(json.loads(body)["data"]["tools"], [])
        self.assertTrue((self.discovery / "FakeTool" / "web_manifest.json").is_file())
        code, _, _ = self._req("PUT", "/api/overlay", {"tools": {"faketool": {"removed": False}}})
        self.assertEqual(code, 200)

        # Audit & CLI tool log tail
        code, _, body = self._req("GET", "/api/audit?tool=faketool")
        audit_data = json.loads(body)["data"]
        self.assertGreaterEqual(audit_data["total"], 3)
        self.assertTrue(any("faketool" in str(r.get("command_line", "")) for r in audit_data["items"]))
        code, _, body = self._req("GET", "/api/audit/tool-logs/faketool/main")
        log_txt = "\n".join(json.loads(body)["data"]["lines"])
        self.assertNotIn("secret-token-xyz", log_txt)

        # watch_paths detects modification
        self.watch_file.write_text("v=2-changed", encoding="utf-8")
        changes = self.state.registry.poll_watch_paths()
        self.assertTrue(any(c["tool"] == "faketool" for c in changes))

    def test_keepalive_drains_unread_bodies_and_busy_port_skip(self) -> None:
        import http.client
        import socket

        self._bootstrap()
        # Create a completed task so /cancel replies 200 via the unread-body branch.
        code, _, body = self._req("POST", "/api/run", {"tool": "faketool", "command": "items", "phase": "commit"})
        self.assertEqual(code, 200)
        task_id = json.loads(body)["data"]["task_id"]

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {
                "Host": f"127.0.0.1:{self.port}",
                "Cookie": self.cookie,
                "X-WadeHub-Token": self.csrf,
                "Content-Type": "application/json",
            }
            conn.request("POST", f"/api/tasks/{task_id}/cancel", body="{}", headers=hdrs)
            r1 = conn.getresponse()
            r1.read()
            self.assertEqual(r1.status, 200)

            conn.request("GET", "/api/ping", headers={"Host": f"127.0.0.1:{self.port}"})
            r2 = conn.getresponse()
            self.assertEqual(r2.status, 200)
            self.assertTrue(json.loads(r2.read())["ok"])

            conn.request(
                "POST",
                "/api/internal/boot",
                body="{}",
                headers={
                    "Host": f"127.0.0.1:{self.port}",
                    "X-WadeHub-Local-Secret": self.local_secret,
                    "Content-Type": "application/json",
                },
            )
            r3 = conn.getresponse()
            r3.read()
            self.assertEqual(r3.status, 200)

            conn.request("GET", "/api/ping", headers={"Host": f"127.0.0.1:{self.port}"})
            r4 = conn.getresponse()
            self.assertEqual(r4.status, 200)
            self.assertTrue(json.loads(r4.read())["ok"])
        finally:
            conn.close()

        # Port picking must skip a port already owned by a live listener.
        from wadehub.launch import _pick_port

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        busy_port = listener.getsockname()[1]
        try:
            self.assertNotEqual(_pick_port(busy_port), busy_port)
        finally:
            listener.close()

    def test_presence_watchdog_rules(self) -> None:
        tasks = {"count": 0}
        pm = PresenceManager(
            active_task_count=lambda: tasks["count"],
            get_settings=lambda: {"startup_idle_sec": 60, "heartbeat_grace_sec": 30},
            on_shutdown=lambda: None,
            disable_watchdog=True,
        )
        t0 = pm._started_mono
        self.assertFalse(pm.evaluate_exit(t0 + 59))
        self.assertFalse(pm.evaluate_exit(t0 + 61))  # starts 5s countdown
        self.assertTrue(pm.evaluate_exit(t0 + 66))

        # Active SSE connection prevents exit; active task prevents exit after bye
        client = pm.register_sse("client_a")
        self.assertFalse(pm.evaluate_exit(t0 + 200))
        pm.bye("client_a")
        pm.unregister_sse("client_a", client)
        tasks["count"] = 1
        self.assertFalse(pm.evaluate_exit(t0 + 300))
        tasks["count"] = 0
        now = time.monotonic()
        self.assertFalse(pm.evaluate_exit(now + 2.0))  # starts 2.5s bye countdown
        self.assertTrue(pm.evaluate_exit(now + 4.6))

    def test_webui_offline_and_no_innerhtml(self) -> None:
        webui_dir = HUB_SRC / "wadehub" / "webui"
        url_re = re.compile(r"https?://(?!www\.w3\.org/2000/svg)")
        for f in webui_dir.rglob("*"):
            if f.suffix not in {".html", ".js", ".css"}:
                continue
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, f"Forbidden innerHTML in {f}")
            self.assertNotIn("outerHTML", text, f"Forbidden outerHTML in {f}")
            self.assertNotIn("document.write", text, f"Forbidden document.write in {f}")
            self.assertIsNone(url_re.search(text), f"External URL found in {f}")


if __name__ == "__main__":
    unittest.main()
