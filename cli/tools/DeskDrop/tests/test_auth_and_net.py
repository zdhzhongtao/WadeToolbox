"""Tests for auth/CSRF, LAN interface filtering, WadeCliHub manifest, and UI offline hygiene."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = TOOL_DIR / "src"
HUB_SRC = TOOL_DIR.parents[1] / "src"
for p in (SRC_DIR, HUB_SRC):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from deskdrop.auth import AuthManager, LOCKOUT_SECONDS
from deskdrop.net import is_valid_lan_ip, parse_ipconfig_output
from wadehub.manifest import load_manifest_file


class TestAuthAndNet(unittest.TestCase):
    def test_single_use_qr_token_and_replay_rejection(self) -> None:
        auth = AuthManager(pin_len=4, allowed_hosts={"192.168.1.20:8790"})
        first_token = auth.current_qr_token
        sid = auth.consume_qr_token(first_token)
        self.assertIsNotNone(sid)
        assert sid is not None
        # Replay of old token must fail immediately
        self.assertIsNone(auth.consume_qr_token(first_token))
        # Token rotated to a new value
        self.assertNotEqual(auth.current_qr_token, first_token)
        # Cookie format & validation
        cookie_hdr = auth.make_session_cookie(sid)
        self.assertIn("HttpOnly", cookie_hdr)
        self.assertIn("SameSite=Strict", cookie_hdr)
        self.assertTrue(auth.validate_cookie(f"deskdrop_sid={sid}"))
        self.assertFalse(auth.validate_cookie("deskdrop_sid=forged"))

    def test_pin_lockout_and_recovery_and_pin_len_6(self) -> None:
        now = [100.0]
        auth = AuthManager(pin_len=6, clock=lambda: now[0])
        self.assertEqual(len(auth.pin), 6)
        self.assertTrue(auth.pin.isdigit())

        wrong = "000000" if auth.pin != "000000" else "999999"
        for i in range(4):
            ok, sid, retry = auth.verify_pin("192.168.1.50", wrong)
            self.assertFalse(ok)
            self.assertIsNone(sid)
            self.assertEqual(retry, 0, f"attempt {i + 1}")

        # 5th failure triggers 60s lock
        ok, sid, retry = auth.verify_pin("192.168.1.50", wrong)
        self.assertFalse(ok)
        self.assertIsNone(sid)
        self.assertEqual(retry, LOCKOUT_SECONDS)

        # Even valid PIN is blocked while locked for that IP
        ok_locked, _, retry_locked = auth.verify_pin("192.168.1.50", auth.pin)
        self.assertFalse(ok_locked)
        self.assertGreater(retry_locked, 0)

        # Another IP is unaffected
        ok_other, sid_other, _ = auth.verify_pin("192.168.1.51", auth.pin)
        self.assertTrue(ok_other)
        self.assertIsNotNone(sid_other)

        # After 60s elapsed, original IP can authenticate again
        now[0] += 60.5
        ok_after, sid_after, retry_after = auth.verify_pin("192.168.1.50", auth.pin)
        self.assertTrue(ok_after)
        self.assertIsNotNone(sid_after)
        self.assertEqual(retry_after, 0)

    def test_host_origin_and_fetch_site_checks(self) -> None:
        auth = AuthManager(allowed_hosts={"192.168.1.20:8790"})
        self.assertTrue(auth.check_host("192.168.1.20:8790"))
        self.assertFalse(auth.check_host("evil.example:8790"))
        self.assertFalse(auth.check_host(None))

        self.assertTrue(auth.check_origin("http://192.168.1.20:8790", "192.168.1.20:8790", "same-origin"))
        self.assertFalse(auth.check_origin("http://evil.local", "192.168.1.20:8790", "cross-site"))
        self.assertFalse(auth.check_origin("null", "192.168.1.20:8790", None))
        self.assertFalse(auth.check_origin(None, "192.168.1.20:8790", "cross-site"))

    def test_lan_ip_validation_and_ipconfig_filtering(self) -> None:
        self.assertFalse(is_valid_lan_ip("127.0.0.1"))
        self.assertFalse(is_valid_lan_ip("169.254.12.34"))
        self.assertFalse(is_valid_lan_ip("100.64.0.1"))
        self.assertFalse(is_valid_lan_ip("0.0.0.0"))
        self.assertTrue(is_valid_lan_ip("192.168.31.102"))
        self.assertTrue(is_valid_lan_ip("10.0.0.15"))

        sample_zh = """
Windows IP 配置

以太网适配器 vEthernet (WSL (Hyper-V firewall)):
   IPv4 地址 . . . . . . . . . . . . : 172.24.160.1
   默认网关. . . . . . . . . . . . . :

以太网适配器 DockerNAT:
   IPv4 地址 . . . . . . . . . . . . : 10.0.75.1
   默认网关. . . . . . . . . . . . . :

无线局域网适配器 WLAN:
   IPv4 地址 . . . . . . . . . . . . : 192.168.31.88
   默认网关. . . . . . . . . . . . . : 192.168.31.1

以太网适配器 以太网:
   媒体状态  . . . . . . . . . . . . : 媒体已断开连接
"""
        parsed_zh = parse_ipconfig_output(sample_zh, default_route_ip="192.168.31.88")
        physical_zh = [i for i in parsed_zh if not i.is_virtual]
        virtual_zh = [i for i in parsed_zh if i.is_virtual]
        self.assertEqual([i.ip for i in physical_zh], ["192.168.31.88"])
        self.assertEqual(physical_zh[0].kind, "wifi")
        self.assertEqual({i.ip for i in virtual_zh}, {"172.24.160.1", "10.0.75.1"})

        sample_en = """
Ethernet adapter vEthernet (Default Switch):
   IPv4 Address. . . . . . . . . . . : 172.18.0.1
   Default Gateway . . . . . . . . . :

Ethernet adapter Ethernet 2:
   IPv4 Address. . . . . . . . . . . : 169.254.44.55
   Default Gateway . . . . . . . . . :

Wireless LAN adapter Wi-Fi:
   IPv4 Address. . . . . . . . . . . : 192.168.50.12
   Default Gateway . . . . . . . . . : 192.168.50.1
"""
        parsed_en = parse_ipconfig_output(sample_en)
        physical_en = [i for i in parsed_en if not i.is_virtual]
        self.assertEqual([i.ip for i in physical_en], ["192.168.50.12"])
        self.assertEqual(physical_en[0].kind, "wifi")

    def test_wadehub_manifest_valid_and_ui_hygiene(self) -> None:
        manifest_path = TOOL_DIR / "web_manifest.json"
        manifest, errors = load_manifest_file(manifest_path)
        self.assertEqual(errors, [], f"Manifest errors: {errors}")
        assert manifest is not None
        self.assertEqual(manifest["id"], "deskdrop")
        cmds = {c["id"]: c for c in manifest["commands"]}
        self.assertTrue(cmds["session-view"]["auto_run"])
        self.assertTrue(cmds["session-view"]["hide_form"])
        clip_params = {p["name"]: p for p in cmds["clip"]["params"]}
        self.assertTrue(clip_params["text"]["sensitive"])

        # Offline + zero innerHTML checks on both mobile_ui.py and session.js
        url_re = re.compile(r"https?://(?!www\.w3\.org/2000/svg)")
        for path in (SRC_DIR / "deskdrop" / "mobile_ui.py", TOOL_DIR / "webui" / "views" / "session.js"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, str(path))
            self.assertNotIn("outerHTML", text, str(path))
            self.assertNotIn("document.write", text, str(path))
            self.assertIsNone(url_re.search(text), f"External URL found in {path}")


if __name__ == "__main__":
    unittest.main()
