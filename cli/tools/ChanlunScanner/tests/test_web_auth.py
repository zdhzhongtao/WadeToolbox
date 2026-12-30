import _path  # noqa: F401

import unittest

from chanlunascan.web.auth import (
    SessionStore,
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


if __name__ == "__main__":
    unittest.main()
