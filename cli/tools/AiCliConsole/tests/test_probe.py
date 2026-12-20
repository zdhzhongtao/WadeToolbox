import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aicli.probe import probe_target
from aicli.providers import load_catalog


class _FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    def read(self, limit: int = -1) -> bytes:
        if limit is not None and limit >= 0:
            return self._body[:limit]
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        pass


class TestProbe(unittest.TestCase):
    def setUp(self) -> None:
        self.providers, _ = load_catalog()

    def test_probe_200_model_found(self) -> None:
        body = json.dumps({"data": [{"id": "deepseek-flash"}, {"id": "deepseek-v4-pro"}]}).encode("utf-8")
        seen_urls = []

        def fake_open(req, timeout=10.0):
            seen_urls.append(req.full_url)
            self.assertEqual(req.get_method(), "GET")
            return _FakeResponse(200, body)

        res = probe_target(
            {
                "tool": "claude",
                "provider": self.providers["deepseek"],
                "provider_label": "DeepSeek 原生",
                "base_url": "https://api.deepseek.com/anthropic",
                "model": "deepseek-flash[1m]",
                "api_key": "sk-fake-00001234",
            },
            opener=fake_open,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.auth_ok)
        self.assertTrue(res.model_found)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(seen_urls[0], "https://api.deepseek.com/models")
        self.assertNotIn("sk-fake-00001234", json.dumps(res.to_dict(), ensure_ascii=False))

    def test_probe_200_model_missing(self) -> None:
        body = json.dumps({"data": [{"id": "other-model"}]}).encode("utf-8")
        res = probe_target(
            {
                "tool": "kimi",
                "provider": self.providers["mimo"],
                "provider_label": "mimo",
                "base_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.6-flash",
                "api_key": "sk-fake-9999",
            },
            opener=lambda req, timeout=10.0: _FakeResponse(200, body),
        )
        self.assertFalse(res.ok)
        self.assertTrue(res.auth_ok)
        self.assertFalse(res.model_found)

    def test_probe_401_auth_failed(self) -> None:
        def fake_open(req, timeout=10.0):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"secret body must not leak")
            )

        res = probe_target(
            {
                "tool": "codex",
                "provider": self.providers["volc"],
                "provider_label": "volc",
                "base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
                "model": "glm-5.3",
                "api_key": "ark-fake-9999",
            },
            opener=fake_open,
        )
        self.assertFalse(res.ok)
        self.assertFalse(res.auth_ok)
        self.assertEqual(res.status_code, 401)
        self.assertNotIn("secret body", res.conclusion)

    def test_probe_blocks_volc_v3_without_network(self) -> None:
        called = False

        def fake_open(req, timeout=10.0):
            nonlocal called
            called = True
            return _FakeResponse(200, b"{}")

        res = probe_target(
            {
                "tool": "claude",
                "provider": self.providers["volc"],
                "provider_label": "volc",
                "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                "model": "glm-5.3",
                "api_key": "ark-fake-9999",
            },
            opener=fake_open,
        )
        self.assertFalse(res.ok)
        self.assertFalse(called)
        self.assertIn("防误扣费拦截", res.conclusion)


if __name__ == "__main__":
    unittest.main()
