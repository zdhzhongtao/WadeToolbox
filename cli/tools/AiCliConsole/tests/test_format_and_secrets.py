import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aicli.format import display_width, mask_diff, mask_secret, redact_text, render_table
from aicli.secrets import SecretStore, is_dpapi_available, resolve_secret


class TestFormatAndMasking(unittest.TestCase):
    def test_mask_secret(self) -> None:
        self.assertEqual(mask_secret(None), "未设置")
        self.assertEqual(mask_secret(""), "未设置")
        self.assertEqual(mask_secret("abc"), "****")
        self.assertEqual(mask_secret("1234"), "****")
        self.assertEqual(mask_secret("sk-fake-000000001234"), "****1234")
        self.assertNotIn("sk-fake", mask_secret("sk-fake-000000001234"))

    def test_mask_secret_short_keys_never_leak_tail(self) -> None:
        self.assertEqual(mask_secret("abcde"), "****")
        self.assertEqual(mask_secret("12345678"), "****")
        self.assertEqual(mask_secret("123456789"), "****6789")
        # Idempotent for values already produced by mask_secret
        self.assertEqual(mask_secret("****1234"), "****1234")

    def test_redact_toml_quoted_key_inline_table_and_triple_quotes(self) -> None:
        text = (
            '"api_key" = "supersecretvalue1"\n'
            "'auth_token' = 'supersecretvalue2'\n"
            'provider = { base_url = "https://example.com", api_key = "supersecretvalue3" }\n'
            'api_key = """multiline\nsupersecretvalue4"""\n'
            'title = "plain non-secret"\n'
        )
        red = redact_text(text)
        for secret in ("supersecretvalue1", "supersecretvalue2", "supersecretvalue3", "supersecretvalue4"):
            self.assertNotIn(secret, red)
        self.assertIn('"api_key" = "****', red)
        self.assertIn("api_key = \"****", red)
        self.assertIn('base_url = "https://example.com"', red)
        self.assertIn('title = "plain non-secret"', red)

    def test_extra_secrets_short_and_hardcoded_key_shapes(self) -> None:
        uuid_key = "3b1f9a4e-7c2d-4f6a-9b8e-123456789abc"
        zhipu_key = "1234567890abcdef1234567890abcdef.ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
        red = redact_text(f"tiny=abcde; uuid={uuid_key}; zhipu={zhipu_key}", extra_secrets=["abcde"])
        self.assertNotIn("abcde", red)
        self.assertNotIn(uuid_key, red)
        self.assertNotIn(zhipu_key, red)
        self.assertIn("****", red)

    def test_mask_diff_quoted_toml_and_short_secret(self) -> None:
        diff = (
            "--- a/config.toml\n"
            "+++ b/config.toml\n"
            "@@ -1,2 +1,2 @@\n"
            '-"api_key" = "sk-fake-000000001111"\n'
            '+"api_key" = "sk-fake-000000002222"\n'
            "-inline = { api_key = 'short key' }\n"
        )
        masked = mask_diff(diff)
        self.assertNotIn("sk-fake-000000001111", masked)
        self.assertNotIn("sk-fake-000000002222", masked)
        self.assertIn("****1111", masked)
        self.assertIn("****2222", masked)
        self.assertNotIn("short key", masked)

    def test_mask_diff_json_and_toml(self) -> None:
        old_key = "sk-fake-000000000000000000001111"
        new_key = "ark-fake-000000000000000000002222"
        diff = (
            "--- a/settings.json\n"
            "+++ b/settings.json\n"
            "@@ -1,3 +1,3 @@\n"
            f'-    "ANTHROPIC_AUTH_TOKEN": "{old_key}",\n'
            f'+    "ANTHROPIC_AUTH_TOKEN": "{new_key}",\n'
            f'-api_key = "{old_key}"\n'
            f'+api_key = "{new_key}"\n'
        )
        masked = mask_diff(diff, extra_secrets=[old_key, new_key])
        self.assertNotIn(old_key, masked)
        self.assertNotIn(new_key, masked)
        self.assertIn("****1111", masked)
        self.assertIn("****2222", masked)

    def test_redact_text_bearer_and_extra(self) -> None:
        secret = "my-ultra-secret-value-9876"
        text = f"Authorization: Bearer {secret}; raw={secret}"
        red = redact_text(text, extra_secrets=[secret])
        self.assertNotIn(secret, red)
        self.assertIn("****9876", red)

    def test_display_width_and_table(self) -> None:
        self.assertEqual(display_width("abc"), 3)
        self.assertEqual(display_width("中文"), 4)
        tbl = render_table(["工具", "状态"], [["claude", "OK"]])
        self.assertIn("claude", tbl)
        self.assertIn("OK", tbl)


@unittest.skipUnless(is_dpapi_available(), "DPAPI only available on Windows")
class TestDpapiSecretStore(unittest.TestCase):
    def test_roundtrip_and_encrypted_on_disk(self) -> None:
        fake_key = "sk-fake-dpapi-roundtrip-00007788"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets.dat"
            store = SecretStore(path)
            self.assertEqual(store.list_masked(), [])

            store.set("deepseek_native", fake_key)
            # Plaintext must NOT exist on disk
            raw = path.read_bytes()
            self.assertNotIn(fake_key.encode("utf-8"), raw)
            self.assertNotIn(b"deepseek_native", raw)

            self.assertEqual(store.get("deepseek_native"), fake_key)
            listed = store.list_masked()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["name"], "deepseek_native")
            self.assertEqual(listed[0]["masked"], "****7788")

            val, src = resolve_secret(store, "deepseek_native", "NON_EXISTENT_ENV_XYZ")
            self.assertEqual(val, fake_key)
            self.assertEqual(src, "dpapi")

            self.assertTrue(store.delete("deepseek_native"))
            self.assertIsNone(store.get("deepseek_native"))
            self.assertFalse(store.delete("deepseek_native"))

    def test_resolve_env_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SecretStore(Path(tmp) / "secrets.dat")
            env_name = "AICLI_UNITTEST_TEMP_KEY"
            os.environ[env_name] = "env-fake-key-4321"
            try:
                val, src = resolve_secret(store, "missing", env_name)
                self.assertEqual(val, "env-fake-key-4321")
                self.assertEqual(src, f"env:{env_name}")
            finally:
                os.environ.pop(env_name, None)


if __name__ == "__main__":
    unittest.main()
