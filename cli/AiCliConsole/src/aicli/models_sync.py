"""Compare provider `/models` catalogs with the local preset directory (`aicli models-sync`).

Only GET requests are issued. No chat prompts are sent and model-list response bodies are
never printed or persisted — only model IDs, statuses and redacted error messages.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from .format import redact_text
from .probe import _build_probe_headers, _default_opener, _extract_model_ids
from .providers import ProviderSpec, load_catalog, strip_context_suffix, validate_models_url
from .secrets import SecretStore, resolve_secret

_MAX_RESPONSE_BYTES = 1_000_000
_RENAME_THRESHOLD = 0.70

STATUS_OK = "ok"
STATUS_SKIPPED_NO_URL = "skipped_no_url"
STATUS_SKIPPED_NO_KEY = "skipped_no_key"
STATUS_AUTH_FAILED = "auth_failed"
STATUS_NO_ENDPOINT = "no_endpoint"
STATUS_ERROR = "error"
HARD_ERROR_STATUSES = frozenset({STATUS_AUTH_FAILED, STATUS_NO_ENDPOINT, STATUS_ERROR})


@dataclass
class ProviderSyncResult:
    provider: str
    display_name: str
    models_url: str
    status: str
    message: str
    remote_models: list[str] = field(default_factory=list)
    local_models: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    renamed: list[dict[str, str]] = field(default_factory=list)
    references: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "display_name": self.display_name,
            "models_url": self.models_url,
            "status": self.status,
            "message": self.message,
            "remote_models": self.remote_models,
            "local_models": self.local_models,
            "missing": self.missing,
            "added": self.added,
            "renamed": self.renamed,
            "references": self.references,
        }


def fetch_remote_models(
    provider: ProviderSpec,
    api_key: str,
    *,
    tool_for_headers: str = "claude",
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> tuple[str, list[str], str]:
    """Fetch model IDs from a provider's /models endpoint. Returns (status, ids, message)."""
    if not provider.models_url:
        return STATUS_SKIPPED_NO_URL, [], "提供方未配置 models_url"
    guard_errors = validate_models_url(provider.models_url, provider=provider)
    if guard_errors:
        return STATUS_ERROR, [], "models_url 未通过端点护栏校验：" + "；".join(guard_errors)
    if not api_key:
        return STATUS_SKIPPED_NO_KEY, [], "缺少 API Key（DPAPI 密钥库与环境变量均未找到）"

    headers = _build_probe_headers(tool_for_headers, api_key)
    req = urllib.request.Request(provider.models_url, method="GET", headers=headers)
    open_fn = opener or _default_opener()
    started = time.monotonic()
    try:
        with open_fn(req, timeout=timeout) as resp:
            status_code = int(getattr(resp, "status", None) or getattr(resp, "code", 200) or 200)
            raw = resp.read(_MAX_RESPONSE_BYTES)
        elapsed = int((time.monotonic() - started) * 1000)
    except urllib.error.HTTPError as exc:
        try:
            code = int(exc.code)
            if code in (401, 403):
                return STATUS_AUTH_FAILED, [], f"鉴权失败（HTTP {code}），请检查 API Key"
            if code == 404:
                return STATUS_NO_ENDPOINT, [], "该提供方没有 /models 接口（HTTP 404）"
            return STATUS_ERROR, [], f"/models 返回 HTTP {code}"
        finally:
            try:
                exc.close()
            except Exception:
                pass
    except Exception as exc:
        safe = redact_text(str(exc), extra_secrets=(api_key,))
        return STATUS_ERROR, [], f"连接失败: {safe}"

    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return STATUS_ERROR, [], f"HTTP {status_code} 响应不是合法 JSON（耗时 {elapsed}ms）"
    ids = _extract_model_ids(payload)
    if not ids:
        if isinstance(payload, dict) and any(isinstance(payload.get(k), list) for k in ("data", "models")):
            return STATUS_OK, [], f"HTTP {status_code}，模型列表为空（耗时 {elapsed}ms）"
        return STATUS_ERROR, [], f"HTTP {status_code} 响应中未找到模型列表（耗时 {elapsed}ms）"
    return STATUS_OK, ids, f"HTTP {status_code}，读取 {len(ids)} 个模型（耗时 {elapsed}ms）"


def _rename_candidate(missing: str, added: list[str]) -> dict[str, str] | None:
    """Best-effort rename hint; never presented as a confirmed fact."""
    base = strip_context_suffix(missing).lower()
    best: tuple[float, str] | None = None
    for cand in added:
        norm = strip_context_suffix(cand).lower()
        ratio = SequenceMatcher(None, base, norm).ratio()
        if norm.startswith(base) or norm.endswith(base) or base.startswith(norm) or base.endswith(norm):
            ratio = max(ratio, 0.85)
        if best is None or ratio > best[0]:
            best = (ratio, cand)
    if best is None or best[0] < _RENAME_THRESHOLD:
        return None
    return {"old": missing, "candidate": best[1], "similarity": f"{best[0]:.2f}"}


def run_models_sync(
    config_path: Path,
    secret_store: SecretStore,
    *,
    tools: tuple[str, ...] = ("claude", "codex", "kimi"),
    provider_filter: str | None = None,
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Fetch each relevant provider and compare remote model IDs with local presets."""
    providers, presets = load_catalog(config_path)
    # model -> ["tool/preset", ...] per provider, excluding the "official" clear_env preset
    local_by_provider: dict[str, dict[str, list[str]]] = {}
    for tool in tools:
        for name, preset in sorted(presets.get(tool, {}).items()):
            if preset.clear_env or not preset.model:
                continue
            model = strip_context_suffix(preset.model)
            if not model:
                continue
            ref = f"{tool}/{name}"
            bucket = local_by_provider.setdefault(preset.provider, {})
            bucket.setdefault(model.lower(), {"display": model, "refs": []})["refs"].append(ref)

    # 忽略用户配置里引用了不存在的提供方（或配置被删）的预设，避免 KeyError 崩溃
    unknown_providers = sorted(pid for pid in local_by_provider if pid not in providers)
    provider_ids = [pid for pid in sorted(local_by_provider) if pid in providers]
    if provider_filter:
        if provider_filter not in providers:
            return {
                "ok": False,
                "results": [],
                "drift_count": 0,
                "error_count": 1,
                "message": f"未知提供方: {provider_filter}",
                "unknown_providers": [],
            }
        provider_ids = [provider_filter] if provider_filter in provider_ids else []

    results: list[ProviderSyncResult] = []
    for pid in provider_ids:
        provider = providers[pid]
        key, _source = resolve_secret(secret_store, provider.secret_name, provider.env_key)
        status, remote_ids, message = fetch_remote_models(provider, key or "", timeout=timeout, opener=opener)

        local_map = local_by_provider.get(pid, {})
        local_models = sorted(v["display"] for v in local_map.values())
        remote_lower = {m.lower(): m for m in remote_ids}
        # 仅真正拿到远程模型列表（status == ok）时才做差异比对，跳过/失败不应整表算作 drift
        comparable = status == STATUS_OK
        missing = sorted(m for m in local_models if m.lower() not in remote_lower) if comparable else []
        added = sorted(m for m in remote_ids if m.lower() not in local_map) if comparable else []
        renamed = [hint for m in missing if (hint := _rename_candidate(m, added)) is not None]
        references = {m: local_map[m.lower()]["refs"] for m in missing if m.lower() in local_map}
        if status == STATUS_OK and missing:
            message += f"；{len(missing)} 个本地预设模型未在远程列表找到"
        results.append(
            ProviderSyncResult(
                provider=pid,
                display_name=provider.display_name,
                models_url=provider.models_url or "",
                status=status,
                message=message,
                remote_models=remote_ids,
                local_models=local_models,
                missing=missing,
                added=added,
                renamed=renamed,
                references=references,
            )
        )

    drift_count = sum(len(r.missing) for r in results)
    error_count = sum(1 for r in results if r.status in HARD_ERROR_STATUSES)
    message = ""
    if unknown_providers:
        message = "以下预设引用了未知提供方（已跳过）: " + ", ".join(unknown_providers)
    return {
        "ok": drift_count == 0 and error_count == 0,
        "results": [r.to_dict() for r in results],
        "drift_count": drift_count,
        "error_count": error_count,
        "unknown_providers": unknown_providers,
        "message": message,
    }
