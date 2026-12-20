import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aicli.providers import (
    load_catalog,
    validate_claude_1m_consistency,
    validate_endpoint,
    validate_preset,
)


class TestProvidersAndGuardrails(unittest.TestCase):
    def test_all_builtin_presets_pass_guardrails(self) -> None:
        providers, presets = load_catalog()
        for tool, items in presets.items():
            for name, ps in items.items():
                errs = validate_preset(ps, providers.get(ps.provider))
                self.assertEqual(errs, [], f"{tool}/{name} failed: {errs}")

    def test_volc_api_v3_hard_blocked(self) -> None:
        providers, _ = load_catalog()
        volc = providers["volc"]
        for tool in ("claude", "codex", "kimi"):
            errs = validate_endpoint("https://ark.cn-beijing.volces.com/api/v3", tool=tool, provider=volc)
            self.assertTrue(any("防误扣费拦截" in e for e in errs), errs)

        # Claude must use /api/coding (not /api/coding/v3)
        errs_cc = validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="claude", provider=volc)
        self.assertTrue(errs_cc)
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding", tool="claude", provider=volc), [])

        # Codex & Kimi must use /api/coding/v3 (not bare /api/coding)
        errs_cx = validate_endpoint("https://ark.cn-beijing.volces.com/api/coding", tool="codex", provider=volc)
        self.assertTrue(errs_cx)
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="codex", provider=volc), [])
        self.assertEqual(validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/v3", tool="kimi", provider=volc), [])

    def test_remote_http_blocked(self) -> None:
        self.assertTrue(validate_endpoint("http://api.deepseek.com/anthropic", tool="claude"))
        self.assertEqual(validate_endpoint("http://127.0.0.1:8080/v1", tool="kimi"), [])

    def test_coding_plan_guard_applies_to_custom_hosts(self) -> None:
        providers, _ = load_catalog()
        volc = providers["volc"]
        errs = validate_endpoint("https://proxy.example.com/api/v3", tool="codex", provider=volc)
        self.assertTrue(any("防误扣费拦截" in e for e in errs), errs)
        errs_other = validate_endpoint("https://proxy.example.com/v1", tool="claude", provider=volc)
        self.assertTrue(any("必须位于 /api/coding" in e for e in errs_other), errs_other)
        self.assertEqual(
            validate_endpoint("https://proxy.example.com/api/coding/v3", tool="codex", provider=volc), []
        )

    def test_path_normalization_blocks_bypass_and_wrong_versions(self) -> None:
        providers, _ = load_catalog()
        volc = providers["volc"]
        for url in (
            "https://ark.cn-beijing.volces.com/api/coding/../v3",
            "https://ark.cn-beijing.volces.com/api/coding/%2e%2e/v3",
        ):
            errs = validate_endpoint(url, tool="codex", provider=volc)
            self.assertTrue(any("防误扣费拦截" in e for e in errs), (url, errs))

        # Case normalization
        errs_claude_upper = validate_endpoint(
            "https://ark.cn-beijing.volces.com/api/coding/V3", tool="claude", provider=volc
        )
        self.assertTrue(any("协议护栏拦截" in e for e in errs_claude_upper), errs_claude_upper)
        self.assertEqual(
            validate_endpoint("https://ark.cn-beijing.volces.com/api/coding/V3", tool="codex", provider=volc), []
        )

        # Codex/Kimi must be exactly under /api/coding/v3, not v2/bare
        for tool in ("codex", "kimi"):
            for bad in (
                "https://ark.cn-beijing.volces.com/api/coding/v2",
                "https://ark.cn-beijing.volces.com/api/coding",
            ):
                errs = validate_endpoint(bad, tool=tool, provider=volc)
                self.assertTrue(any("协议护栏拦截" in e for e in errs), (tool, bad, errs))

    def test_empty_or_hostless_endpoint_rejected(self) -> None:
        self.assertTrue(validate_endpoint("", tool="claude"))
        self.assertTrue(validate_endpoint("   ", tool="codex"))
        self.assertTrue(validate_endpoint("https:///api/coding/v3", tool="codex"))

    def test_claude_1m_consistency_guardrail(self) -> None:
        providers, _ = load_catalog()
        ds = providers["deepseek"]
        volc = providers["volc"]
        # Valid
        self.assertEqual(validate_claude_1m_consistency("deepseek-flash[1m]", "786432", provider=ds), [])
        self.assertEqual(validate_claude_1m_consistency("glm-5.3[1m]", "1000000", provider=volc), [])
        # Missing compact window when [1m]
        self.assertTrue(validate_claude_1m_consistency("deepseek-flash[1m]", None, provider=ds))
        # Wrong compact window for provider
        self.assertTrue(validate_claude_1m_consistency("deepseek-flash[1m]", "1000000", provider=ds))
        # Declared 1M but missing [1m] suffix
        self.assertTrue(validate_claude_1m_consistency("deepseek-flash", "786432", is_1m=True, provider=ds))
        # Leftover compact window without [1m]
        self.assertTrue(validate_claude_1m_consistency("kimi-k3", "1000000", is_1m=False, provider=volc))

    def test_user_config_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                '[presets.claude.my-custom]\n'
                'provider = "deepseek"\n'
                'model = "deepseek-flash[1m]"\n'
                'compact_window = "786432"\n'
                'description = "custom"\n',
                encoding="utf-8",
            )
            providers, presets = load_catalog(cfg)
            self.assertIn("my-custom", presets["claude"])
            self.assertEqual(validate_preset(presets["claude"]["my-custom"], providers["deepseek"]), [])


if __name__ == "__main__":
    unittest.main()
