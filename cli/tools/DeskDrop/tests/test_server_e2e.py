"""End-to-end loopback HTTP tests for DeskDrop LAN server & loopback control server."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import quote, urlsplit

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from deskdrop.paths import DeskDropPaths
from deskdrop.server import DeskDropSession, RunningDeskDrop, SessionConfig
from deskdrop.storage import APK_MIME_TYPE


def _make_test_paths(root: Path) -> DeskDropPaths:
    appdata = root / "appdata"
    local = root / "local"
    logs = local / "logs"
    return DeskDropPaths(
        appdata_dir=appdata,
        config_path=appdata / "config.toml",
        localappdata_dir=local,
        logs_dir=logs,
        session_log_path=logs / "session.log",
        session_lock_path=local / "session.lock",
        default_recv_base=root / "downloads",
    )


class TestServerE2E(unittest.TestCase):
    def _req(
        self,
        port: int,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            hdrs = {"Host": f"127.0.0.1:{port}"}
            if headers:
                hdrs.update(headers)
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k: v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def test_full_bidirectional_flow_security_and_control(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_test_paths(root)
            recv_dir = root / "recv"
            apk_path = root / "quiet-read-debug.apk"
            apk_v1 = b"PK\x03\x04" + b"A" * 2048
            apk_path.write_bytes(apk_v1)

            folder = root / "bundle"
            folder.mkdir()
            (folder / "readme.txt").write_text("bundle-content", encoding="utf-8")

            cfg = SessionConfig(
                bind_ip="127.0.0.1",
                port=0,
                mode="both",
                recv_dir=recv_dir,
                share_paths=[apk_path, folder],
                pin_len=4,
                max_file_bytes=2 * 1024 * 1024,
                max_session_bytes=4 * 1024 * 1024,
                idle_timeout_sec=60,
                once=False,
                watch=True,
                enable_control=True,
                write_lock_file=True,
            )
            session = DeskDropSession(paths=paths, cfg=cfg)
            runner = RunningDeskDrop(session)
            runner.start()
            try:
                port = session.port
                pin = session.auth.pin
                first_token = session.auth.current_qr_token

                # Unauthenticated / shows PIN login; /api/state returns 401
                code, _, html_login = self._req(port, "GET", "/")
                self.assertEqual(code, 200)
                self.assertIn("PIN", html_login.decode("utf-8"))
                code, _, _ = self._req(port, "GET", "/api/state")
                self.assertEqual(code, 401)

                # Bad Host rejected
                code, _, _ = self._req(port, "GET", "/", headers={"Host": "evil.example:9999"})
                self.assertEqual(code, 403)

                # QR token exchanges for HttpOnly SameSite=Strict Cookie + 302 redirect stripping token
                code, hdrs, _ = self._req(port, "GET", f"/?t={first_token}")
                self.assertEqual(code, 302)
                self.assertEqual(hdrs.get("Location"), "/")
                set_cookie = hdrs.get("Set-Cookie", "")
                self.assertIn("HttpOnly", set_cookie)
                self.assertIn("SameSite=Strict", set_cookie)
                cookie = set_cookie.split(";", 1)[0]

                # Replaying old QR token fails with 401
                code, _, _ = self._req(port, "GET", f"/?t={first_token}")
                self.assertEqual(code, 401)

                # CSRF Origin mismatch blocked
                code, _, _ = self._req(
                    port,
                    "POST",
                    "/api/clipboard",
                    body=b'{"text":"evil"}',
                    headers={
                        "Cookie": cookie,
                        "Origin": "http://attacker.local",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(code, 403)

                # /api/state exposes zero local absolute paths
                code, _, state_raw = self._req(port, "GET", "/api/state", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                state_txt = state_raw.decode("utf-8")
                self.assertNotIn(str(root), state_txt)
                state = json.loads(state_txt)
                apk_item = next(f for f in state["files"] if f["is_apk"])
                dir_item = next(f for f in state["files"] if f["is_dir"])

                # APK MIME + Range 206 + invalid Range 416
                code, hdrs, chunk = self._req(
                    port,
                    "GET",
                    f"/download/{apk_item['id']}",
                    headers={"Cookie": cookie, "Range": "bytes=0-1023"},
                )
                self.assertEqual(code, 206)
                self.assertEqual(hdrs.get("Content-Type"), APK_MIME_TYPE)
                self.assertEqual(hdrs.get("Content-Range"), f"bytes 0-1023/{len(apk_v1)}")
                self.assertEqual(chunk, apk_v1[:1024])

                code, _, _ = self._req(
                    port,
                    "GET",
                    f"/download/{apk_item['id']}",
                    headers={"Cookie": cookie, "Range": "bytes=99999-"},
                )
                self.assertEqual(code, 416)

                # --watch hot-reload updates APK payload on refresh
                apk_v2 = b"PK\x03\x04" + b"B" * 3000
                apk_path.write_bytes(apk_v2)
                code, _, state_raw2 = self._req(port, "GET", "/api/state", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                apk_item2 = next(f for f in json.loads(state_raw2)["files"] if f["is_apk"])
                self.assertGreaterEqual(apk_item2["version_seq"], 2)
                code, _, full_apk = self._req(port, "GET", f"/download/{apk_item['id']}", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                self.assertEqual(full_apk, apk_v2)

                # Directory streaming chunked ZIP
                code, hdrs, zip_bytes = self._req(port, "GET", f"/download/{dir_item['id']}", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                self.assertEqual(hdrs.get("Content-Type"), "application/zip")
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    self.assertEqual(zf.read("readme.txt"), b"bundle-content")

                # Raw binary upload with path traversal filename & duplicate auto-rename
                up_bytes = b"ORIGINAL-IMAGE-DATA" * 100
                for _ in range(2):
                    code, _, up_raw = self._req(
                        port,
                        "POST",
                        "/api/upload",
                        body=up_bytes,
                        headers={
                            "Cookie": cookie,
                            "Origin": f"http://127.0.0.1:{port}",
                            "Content-Type": "application/octet-stream",
                            "X-Filename": quote("../../原图.jpg"),
                        },
                    )
                    self.assertEqual(code, 200)
                    up_json = json.loads(up_raw)
                    self.assertTrue(up_json["ok"])
                self.assertTrue((recv_dir / "原图.jpg").is_file())
                self.assertTrue((recv_dir / "原图 (1).jpg").is_file())
                self.assertEqual((recv_dir / "原图.jpg").read_bytes(), up_bytes)
                self.assertEqual(hashlib.sha256((recv_dir / "原图 (1).jpg").read_bytes()).hexdigest(), hashlib.sha256(up_bytes).hexdigest())
                self.assertEqual(list(recv_dir.glob(".deskdrop-tmp-*")), [])

                # Bidirectional clipboard (phone -> PC, PC -> phone via loopback control)
                secret_clip = "PRIVATE-CLIP-中文-https://example.local/abc"
                code, _, _ = self._req(
                    port,
                    "POST",
                    "/api/clipboard",
                    body=json.dumps({"text": secret_clip}).encode("utf-8"),
                    headers={
                        "Cookie": cookie,
                        "Origin": f"http://127.0.0.1:{port}",
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(code, 200)

                # Control server rejects missing secret and Origin header
                code, _, _ = self._req(session.control_port, "GET", "/_local/status")
                self.assertEqual(code, 401)
                code, _, _ = self._req(
                    session.control_port,
                    "GET",
                    "/_local/status",
                    headers={
                        "X-DeskDrop-Control-Secret": session.control_secret,
                        "Origin": f"http://127.0.0.1:{session.control_port}",
                    },
                )
                self.assertEqual(code, 403)

                # Authorized control status & PC clipboard push
                code, _, ctrl_raw = self._req(
                    session.control_port,
                    "GET",
                    "/_local/status",
                    headers={"X-DeskDrop-Control-Secret": session.control_secret},
                )
                self.assertEqual(code, 200)
                ctrl_data = json.loads(ctrl_raw)["data"]
                self.assertEqual(ctrl_data["pin"], pin)
                self.assertEqual(ctrl_data["clipboard"][0]["text"], secret_clip)
                self.assertIn("<svg", ctrl_data["qr_svg"])

                code, _, _ = self._req(
                    session.control_port,
                    "POST",
                    "/_local/clipboard",
                    body=json.dumps({"text": "FROM-PC-MSG"}).encode("utf-8"),
                    headers={
                        "X-DeskDrop-Control-Secret": session.control_secret,
                        "Content-Type": "application/json",
                    },
                )
                self.assertEqual(code, 200)
                code, _, clip_raw = self._req(port, "GET", "/api/clipboard", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                texts = [c["text"] for c in json.loads(clip_raw)["items"]]
                self.assertEqual(texts, ["FROM-PC-MSG", secret_clip])

                # Audit log must never contain clipboard text, PIN, or QR token
                log_text = paths.session_log_path.read_text(encoding="utf-8")
                self.assertNotIn(secret_clip, log_text)
                self.assertNotIn("FROM-PC-MSG", log_text)
                self.assertNotIn(first_token, log_text)
                self.assertNotIn(session.auth.current_qr_token, log_text)
                # Ensure lock file contains no PIN/token either
                lock_text = paths.session_lock_path.read_text(encoding="utf-8")
                self.assertNotIn(first_token, lock_text)
                self.assertNotIn("pin", json.loads(lock_text))
                self.assertNotIn("qr_token", json.loads(lock_text))

                # PIN lockout via HTTP (5 wrong -> 429)
                wrong_pin = "0000" if pin != "0000" else "9999"
                for _ in range(4):
                    code, _, _ = self._req(
                        port,
                        "POST",
                        "/api/auth/pin",
                        body=json.dumps({"pin": wrong_pin}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                    )
                    self.assertEqual(code, 401)
                code, hdrs, _ = self._req(
                    port,
                    "POST",
                    "/api/auth/pin",
                    body=json.dumps({"pin": wrong_pin}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(code, 429)
                self.assertIn("Retry-After", hdrs)

                # Control stop shuts down cleanly
                code, _, _ = self._req(
                    session.control_port,
                    "POST",
                    "/_local/stop",
                    body=b"{}",
                    headers={"X-DeskDrop-Control-Secret": session.control_secret},
                )
                self.assertEqual(code, 200)
                self.assertTrue(session.stop_event.wait(timeout=3.0))
            finally:
                runner.shutdown()
                self.assertFalse(paths.session_lock_path.exists())
                self.assertEqual(session.clipboard.list_items(), [])

    def test_once_mode_exits_after_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = _make_test_paths(root)
            sample = root / "once.txt"
            sample.write_text("one-shot", encoding="utf-8")
            cfg = SessionConfig(
                bind_ip="127.0.0.1",
                port=0,
                mode="send-only",
                recv_dir=root / "recv",
                share_paths=[sample],
                idle_timeout_sec=0,
                once=True,
                enable_control=False,
                write_lock_file=False,
            )
            session = DeskDropSession(paths=paths, cfg=cfg)
            runner = RunningDeskDrop(session)
            runner.start()
            try:
                token = session.auth.current_qr_token
                code, hdrs, _ = self._req(session.port, "GET", f"/?t={token}")
                self.assertEqual(code, 302)
                cookie = hdrs["Set-Cookie"].split(";", 1)[0]

                code, _, state_raw = self._req(session.port, "GET", "/api/state", headers={"Cookie": cookie})
                fid = json.loads(state_raw)["files"][0]["id"]

                # Upload blocked in send-only mode
                code, _, _ = self._req(
                    session.port,
                    "POST",
                    "/api/upload",
                    body=b"nope",
                    headers={
                        "Cookie": cookie,
                        "Content-Type": "application/octet-stream",
                        "X-Filename": "no.txt",
                    },
                )
                self.assertEqual(code, 403)

                code, _, data = self._req(session.port, "GET", f"/download/{fid}", headers={"Cookie": cookie})
                self.assertEqual(code, 200)
                self.assertEqual(data, b"one-shot")
                self.assertTrue(session.stop_event.wait(timeout=3.0))
                self.assertEqual(session.stop_reason, "once_download_completed")
            finally:
                runner.shutdown()


if __name__ == "__main__":
    unittest.main()
