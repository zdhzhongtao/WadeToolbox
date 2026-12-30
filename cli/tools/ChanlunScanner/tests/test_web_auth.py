import _path  # noqa: F401

import time
import unittest

from chanlunascan.web.auth import (
    SESSION_IDLE_SECONDS,
    SessionStore,
    change_password,
    ensure_auth,
    hash_password,
    verify_password,
)


class TestAuth(unittest.TestCase):
    def test_hash_verify_roundtrip(self):
        stored = hash_password("secret-123")
        self.assertEqual(stored["iterations"], 260_000)
        self.assertIn("salt", stored)
        self.assertIn("hash", stored)
        self.assertTrue(verify_password("secret-123", stored))
        self.assertFalse(verify_password("wrong-password", stored))

    def test_verify_missing_fields_returns_false(self):
        self.assertFalse(verify_password("x", {}))
        self.assertFalse(verify_password("x", {"salt": "ab"}))
        self.assertFalse(verify_password("x", {"hash": "cd"}))
        self.assertFalse(verify_password("x", None))
        self.assertFalse(verify_password("x", {"salt": "zz", "hash": "nothex"}))

    def test_session_store_create_get_destroy_clear(self):
        store = SessionStore()
        sid = store.create("admin")
        self.assertTrue(sid)
        self.assertEqual(store.get(sid), "admin")
        self.assertIsNone(store.get("non-existent-sid"))

        store.destroy(sid)
        self.assertIsNone(store.get(sid))

        sid2 = store.create("admin")
        store.clear()
        self.assertIsNone(store.get(sid2))

    def test_ensure_auth_generates_password_when_missing(self):
        web_cfg: dict = {"admin_user": "admin", "auth": None}
        result = ensure_auth(web_cfg)
        self.assertEqual(result["user"], "admin")
        self.assertIsNotNone(result["password"])
        self.assertTrue(verify_password(result["password"], result["stored"]))
        self.assertIs(web_cfg["auth"], result["stored"])

    def test_ensure_auth_keeps_existing_stored(self):
        stored = hash_password("old-password")
        web_cfg: dict = {"admin_user": "admin", "auth": stored}
        result = ensure_auth(web_cfg)
        self.assertIsNone(result["password"])
        self.assertIs(result["stored"], stored)
        self.assertEqual(web_cfg["auth"], stored)

    # ------------------------------------------------------------------ #
    # change_password
    # ------------------------------------------------------------------ #

    def test_change_password_success_verifies_new(self):
        stored = hash_password("old-secret-1")
        new_stored = change_password(stored, "old-secret-1", "brand-new-2")
        self.assertNotEqual(new_stored, stored)
        self.assertTrue(verify_password("brand-new-2", new_stored))
        self.assertFalse(verify_password("old-secret-1", new_stored))

    def test_change_password_wrong_old_password_rejected(self):
        stored = hash_password("old-secret-1")
        with self.assertRaises(ValueError) as ctx:
            change_password(stored, "nope-wrong", "brand-new-2")
        self.assertEqual(str(ctx.exception), "旧密码不正确")

    def test_change_password_short_new_password_rejected(self):
        stored = hash_password("old-secret-1")
        with self.assertRaises(ValueError):
            change_password(stored, "old-secret-1", "abc")
        with self.assertRaises(ValueError):
            change_password(stored, "old-secret-1", "")

    # ------------------------------------------------------------------ #
    # SessionStore idle timeout
    # ------------------------------------------------------------------ #

    def test_touch_keeps_session_active(self):
        store = SessionStore(idle_seconds=SESSION_IDLE_SECONDS)
        sid = store.create("admin")
        store.touch(sid)
        self.assertEqual(store.get(sid), "admin")

    def test_expired_session_get_returns_none_and_cleared(self):
        store = SessionStore(idle_seconds=0.05)
        sid = store.create("admin")
        time.sleep(0.08)
        self.assertIsNone(store.get(sid))
        # 过期会话已被清除，再次 get 仍为 None。
        self.assertIsNone(store.get(sid))

    def test_touch_refreshes_idle_window(self):
        store = SessionStore(idle_seconds=0.08)
        sid = store.create("admin")
        time.sleep(0.05)
        store.touch(sid)  # 刷新计时
        time.sleep(0.05)
        self.assertEqual(store.get(sid), "admin")

    def test_default_idle_constant_is_30_minutes(self):
        self.assertEqual(SESSION_IDLE_SECONDS, 30 * 60)


if __name__ == "__main__":
    unittest.main()
