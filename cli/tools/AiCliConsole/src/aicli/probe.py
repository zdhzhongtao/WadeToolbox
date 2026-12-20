"""Endpoint reachability and auth probe (never sends chat prompts, never prints response body)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

from .format import redact_text
from .providers import (
    ProviderSpec,
    derive_models_url,
    strip_context_suffix,
    validate_endpoint,
    validate_models_url,
)

_MAX_RESPONSE_BYTES = 1_000_000
_ANTHROPIC_VERSION = "2023-06-01"


class _NoHttpsDowngradeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTPS -> HTTP redirects and cross-host redirects so API keys never leak."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        old_parsed = urlparse(getattr(req, "full_url", "") or "")
        new_parsed = urlparse(newurl)
        old_scheme = old_parsed.scheme.lower()
        new_scheme = new_parsed.scheme.lower()
        if old_scheme == "https" and new_scheme != "https":
            raise urllib.error.URLError("拒绝 HTTPS 到 HTTP 的重定向，已中止探测以避免泄露凭据")
        old_host = (old_parsed.hostname or "").lower()
        new_host = (new_parsed.hostname or "").lower()
        if old_host and new_host and old_host != new_host:
            raise urllib.error.URLError(
                f"拒绝跨主机重定向（{old_host} -> {new_host}），已中止探测以避免泄露凭据"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_opener() -> Any:
    # 返回 callable 的 opener.open：既保留跨主机/降级重定向拦截，也兼容测试注入的 open_fn 约定
    opener = urllib.request.build_opener(_NoHttpsDowngradeRedirectHandler)
    return opener.open


def _build_probe_headers(tool: str, api_key: str) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "aicli-console/0.1",
    }
    if tool == "claude":
        # Anthropic native endpoints require x-api-key + anthropic-version; keep Bearer as
        # well for Anthropic-compatible gateways (DeepSeek / Volc) that authenticate via token.
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = _ANTHROPIC_VERSION
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


@dataclass
class ProbeResult:
    tool: str
    provider: str
    endpoint_url: str
    model: str
    ok: bool
    status_code: int | None
    latency_ms: int
    auth_ok: bool | None
    model_found: bool | None
    model_count: int | None
    conclusion: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "provider": self.provider,
            "endpoint_url": self.endpoint_url,
            "model": self.model,
            "ok": self.ok,
            "status_code": self.status_code,
            "latency_ms": self.latency_ms,
            "auth_ok": self.auth_ok,
            "model_found": self.model_found,
            "model_count": self.model_count,
            "conclusion": self.conclusion,
        }


def _extract_model_ids(payload: Any) -> list[str]:
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]
        models = payload.get("models")
        if isinstance(models, list):
            ids: list[str] = []
            for item in models:
                if isinstance(item, dict) and item.get("id"):
                    ids.append(str(item["id"]))
                elif isinstance(item, str):
                    ids.append(item)
            return ids
    return []


def _probe_reachability_fallback(
    *,
    tool: str,
    provider_label: str,
    base_url: str,
    models_url: str,
    model: str,
    headers: dict[str, str],
    timeout: float,
    open_fn: Callable[..., Any],
    api_key: str,
    elapsed_ms: int,
) -> ProbeResult:
    """Fallback when `/models` returns 404: GET base_url for reachability only (no chat prompt)."""
    req = urllib.request.Request(base_url, method="GET", headers=headers)
    start = time.monotonic()

    def _elapsed() -> int:
        return elapsed_ms + int((time.monotonic() - start) * 1000)

    try:
        with open_fn(req, timeout=timeout) as resp:
            code = int(getattr(resp, "status", None) or getattr(resp, "code", 200) or 200)
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=models_url,
            model=model,
            ok=True,
            status_code=code,
            latency_ms=_elapsed(),
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion=f"端点可达但无 /models 接口（HTTP 404）；兜底 GET base_url 返回 HTTP {code}，模型列表未核验",
        )
    except urllib.error.HTTPError as exc:
        try:
            code = int(exc.code)
            if code in (401, 403):
                return ProbeResult(
                    tool=tool,
                    provider=provider_label,
                    endpoint_url=models_url,
                    model=model,
                    ok=False,
                    status_code=code,
                    latency_ms=_elapsed(),
                    auth_ok=False,
                    model_found=None,
                    model_count=None,
                    conclusion=f"无 /models 接口，且 base_url 兜底探测鉴权失败（HTTP {code}）",
                )
            # 5xx 说明服务端异常，不应误报为可达通过；2xx/3xx/404/400 视为可达
            reachable = code < 500
            return ProbeResult(
                tool=tool,
                provider=provider_label,
                endpoint_url=models_url,
                model=model,
                ok=reachable,
                status_code=code,
                latency_ms=_elapsed(),
                auth_ok=None,
                model_found=None,
                model_count=None,
                conclusion=(
                    f"端点可达但无 /models 接口（HTTP 404）；兜底 GET base_url 返回 HTTP {code}，模型列表未核验"
                    if reachable
                    else f"无 /models 接口，且 base_url 兜底探测返回服务端错误 HTTP {code}"
                ),
            )
        finally:
            try:
                exc.close()
            except Exception:
                pass
    except Exception as exc:
        safe_msg = redact_text(str(exc), extra_secrets=(api_key,))
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=models_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=_elapsed(),
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion=f"无 /models 接口且 base_url 兜底探测失败: {safe_msg}",
        )


def probe_target(
    target: dict[str, Any],
    *,
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> ProbeResult:
    tool = str(target.get("tool") or "")
    provider_label = str(target.get("provider_label") or "")
    base_url = str(target.get("base_url") or "")
    model = str(target.get("model") or "")
    api_key = str(target.get("api_key") or "")
    provider: ProviderSpec | None = target.get("provider")

    if target.get("error"):
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=base_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=0,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion=str(target["error"]),
        )

    if not base_url and target.get("provider_configured"):
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url="",
            model=model,
            ok=False,
            status_code=None,
            latency_ms=0,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion="已配置提供方但缺少 base_url，无法探测端点",
        )

    if not base_url:
        # Official default login (e.g. Claude with no base_url) has nothing to probe; treat as
        # skipped-pass so `aicli test` does not fail for an official configuration.
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url="",
            model=model,
            ok=True,
            status_code=None,
            latency_ms=0,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion="未配置 base_url（官方默认登录可跳过探活）",
        )

    guard_errors = validate_endpoint(base_url, tool=tool, provider=provider)
    custom_models_url = str(target.get("models_url") or "").strip()
    if custom_models_url:
        guard_errors = guard_errors + validate_models_url(custom_models_url, provider=provider)
    if guard_errors:
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=base_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=0,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion=guard_errors[0],
        )

    if not api_key:
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=base_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=0,
            auth_ok=False,
            model_found=None,
            model_count=None,
            conclusion="缺少 API Key（请配置 DPAPI 密钥或对应环境变量）",
        )

    models_url = derive_models_url(base_url, provider)
    if not models_url:
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=base_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=0,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion="无法推导 /models 探测地址",
        )

    headers = _build_probe_headers(tool, api_key)
    req = urllib.request.Request(models_url, method="GET", headers=headers)
    open_fn = opener or _default_opener()
    start = time.monotonic()
    try:
        with open_fn(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", None) or getattr(resp, "code", 200)
            # Bounded read: a misbehaving endpoint must not be able to exhaust memory
            body_bytes = resp.read(_MAX_RESPONSE_BYTES)
        latency_ms = int((time.monotonic() - start) * 1000)
    except urllib.error.HTTPError as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        try:
            code = int(exc.code)
            if code in (401, 403):
                return ProbeResult(
                    tool=tool,
                    provider=provider_label,
                    endpoint_url=models_url,
                    model=model,
                    ok=False,
                    status_code=code,
                    latency_ms=latency_ms,
                    auth_ok=False,
                    model_found=None,
                    model_count=None,
                    conclusion=f"鉴权失败（HTTP {code}），请检查 API Key 是否有效",
                )
            if code == 404:
                return _probe_reachability_fallback(
                    tool=tool,
                    provider_label=provider_label,
                    base_url=base_url,
                    models_url=models_url,
                    model=model,
                    headers=headers,
                    timeout=timeout,
                    open_fn=open_fn,
                    api_key=api_key,
                    elapsed_ms=latency_ms,
                )
            return ProbeResult(
                tool=tool,
                provider=provider_label,
                endpoint_url=models_url,
                model=model,
                ok=False,
                status_code=code,
                latency_ms=latency_ms,
                auth_ok=None,
                model_found=None,
                model_count=None,
                conclusion=f"请求返回异常状态码 HTTP {code}",
            )
        finally:
            try:
                exc.close()
            except Exception:
                pass
    except Exception as exc:
        latency_ms = int((time.monotonic() - start) * 1000)
        safe_msg = redact_text(str(exc), extra_secrets=(api_key,))
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=models_url,
            model=model,
            ok=False,
            status_code=None,
            latency_ms=latency_ms,
            auth_ok=None,
            model_found=None,
            model_count=None,
            conclusion=f"连接失败: {safe_msg}",
        )

    # Parse body ONLY in memory to extract model IDs — never print or return body!
    try:
        payload = json.loads(body_bytes.decode("utf-8", errors="replace"))
        ids = _extract_model_ids(payload)
    except Exception:
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=models_url,
            model=model,
            ok=True,
            status_code=int(status_code),
            latency_ms=latency_ms,
            auth_ok=True,
            model_found=None,
            model_count=None,
            conclusion="连通且鉴权通过（响应非标准模型列表 JSON）",
        )

    target_model = strip_context_suffix(model)
    if ids and target_model:
        found = target_model in ids
        conclusion = (
            f"连通、鉴权通过，且模型 {target_model} 在列表中"
            if found
            else f"连通且鉴权通过，但 /models 列表（{len(ids)} 个）未见 {target_model}"
        )
        return ProbeResult(
            tool=tool,
            provider=provider_label,
            endpoint_url=models_url,
            model=model,
            ok=found,
            status_code=int(status_code),
            latency_ms=latency_ms,
            auth_ok=True,
            model_found=found,
            model_count=len(ids),
            conclusion=conclusion,
        )

    return ProbeResult(
        tool=tool,
        provider=provider_label,
        endpoint_url=models_url,
        model=model,
        ok=True,
        status_code=int(status_code),
        latency_ms=latency_ms,
        auth_ok=True,
        model_found=None,
        model_count=len(ids),
        conclusion=f"连通且鉴权通过（返回 {len(ids)} 个模型）",
    )
