"""Compare provider `/models` catalogs with the local preset directory (`aicli models-sync`).

Only GET requests are issued. No chat prompts are sent and model-list response bodies are
never printed or persisted — only model IDs, statuses and redacted error messages.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

from .format import redact_text
from .paths import AppPaths
from .probe import _build_probe_headers, _default_opener, _extract_model_ids
from .providers import (
    BUILTIN_PRESETS,
    PresetSpec,
    ProviderSpec,
    load_catalog,
    provider_base_url,
    strip_context_suffix,
    validate_models_url,
    validate_preset,
)
from .secrets import SecretStore, resolve_secret
from .specs import TOOLS
from .toml_edit import remove_toml_table, set_toml_keys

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
    paths: AppPaths | None = None,
) -> dict[str, Any]:
    """Fetch each relevant provider and compare remote model IDs with local presets."""
    providers, presets = load_catalog(config_path)
    # model -> ["tool/preset", ...] per provider, excluding the "official" clear_env preset
    local_by_provider: dict[str, dict[str, dict[str, Any]]] = {}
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
        if provider_filter in providers:
            provider_ids = [provider_filter] if (provider_filter in provider_ids or paths is not None) else []

    if paths is not None and not provider_filter:
        # Include providers that support any target tool and have a models_url even if no preset exists yet
        for pid, pspec in sorted(providers.items()):
            if pid in provider_ids or not pspec.models_url:
                continue
            if any(provider_base_url(pspec, t) for t in tools):
                provider_ids.append(pid)
        provider_ids.sort()

    resolve_key_fn: Callable[[ProviderSpec], tuple[str | None, str]]
    if paths is not None:
        from .keys import resolve_provider_secret

        def _resolve(pspec: ProviderSpec) -> tuple[str | None, str]:
            tool_hint = tools[0] if len(tools) == 1 else None
            return resolve_provider_secret(paths, pspec, tool=tool_hint, secret_store=secret_store)

        resolve_key_fn = _resolve
    else:
        def _resolve(pspec: ProviderSpec) -> tuple[str | None, str]:
            return resolve_secret(secret_store, pspec.secret_name, pspec.env_key)

        resolve_key_fn = _resolve

    results: list[ProviderSyncResult] = []
    for pid in provider_ids:
        provider = providers[pid]
        key, _source = resolve_key_fn(provider)
        header_tool = "claude" if provider.claude_base_url else "codex"
        status, remote_ids, message = fetch_remote_models(
            provider,
            key or "",
            tool_for_headers=header_tool,
            timeout=timeout,
            opener=opener,
        )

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


_NON_CHAT_TOKENS = (
    "embedding",
    "embed-",
    "rerank",
    "whisper",
    "tts-",
    "dall-e",
    "moderation",
    "text-moderation",
    "babbage",
    "davinci",
    "omni-moderation",
)
_PRESET_SLUG_RE = re.compile(r"[^a-z0-9._-]+")


def _is_chat_model_id(model_id: str) -> bool:
    low = (model_id or "").strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _NON_CHAT_TOKENS)


def _slug_model_name(model_id: str) -> str:
    base = strip_context_suffix(model_id).strip().lower()
    return _PRESET_SLUG_RE.sub("-", base).strip("-") or "model"


def _atomic_write_text(path: Path, text: str, *, has_bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    payload = (b"\xef\xbb\xbf" if has_bom else b"") + text.encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_config_text(path: Path) -> tuple[str, bool]:
    if not path.exists():
        return "", False
    raw = path.read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    return raw.decode("utf-8-sig"), has_bom


def build_preset_entry(
    tool: str,
    provider: ProviderSpec,
    model_id: str,
    *,
    name: str = "",
    is_1m: bool = False,
    description: str = "",
    existing_presets: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Construct a guardrail-validated `(preset_name, toml_table_dict)` for `[presets.<tool>.<name>]`."""
    raw_model = strip_context_suffix((model_id or "").strip())
    if not raw_model:
        raise ValueError("模型 ID 不能为空")
    model_slug_part = raw_model
    if model_slug_part.lower().startswith(provider.id.lower() + "-"):
        model_slug_part = model_slug_part[len(provider.id) + 1:]
    clean_auto_name = f"{provider.id}-{_slug_model_name(model_slug_part)}"
    preset_name = (name or "").strip() or clean_auto_name
    # Avoid legacy duplicated names like deepseek-deepseek-flash when explicitly derived by old callers
    if preset_name == f"{provider.id}-{provider.id}-{_slug_model_name(model_slug_part)}":
        preset_name = clean_auto_name
    desc = (description or "").strip() or f"{provider.display_name} · {raw_model}"

    entry: dict[str, Any] = {
        "provider": provider.id,
        "description": desc,
    }
    if tool == "claude":
        if provider.native_1m:
            entry["model"] = raw_model
            entry["opus_model"] = raw_model
            entry["sonnet_model"] = raw_model
            entry["haiku_model"] = raw_model
            entry["subagent_model"] = raw_model
            entry["effort_level"] = "max"
            entry["is_1m"] = True
            entry["compact_window"] = provider.compact_window_1m or "1000000"
        elif is_1m:
            m1m = f"{raw_model}[1m]"
            entry["model"] = m1m
            entry["opus_model"] = m1m
            entry["sonnet_model"] = m1m
            entry["haiku_model"] = raw_model
            entry["subagent_model"] = raw_model
            entry["effort_level"] = "max"
            entry["is_1m"] = True
            entry["compact_window"] = provider.compact_window_1m or "1000000"
        else:
            entry["model"] = raw_model
            entry["opus_model"] = raw_model
            entry["sonnet_model"] = raw_model
            entry["haiku_model"] = raw_model
            entry["subagent_model"] = raw_model
            entry["effort_level"] = "max"
            entry["is_1m"] = False
    elif tool == "codex":
        entry["model"] = raw_model
        entry["reasoning_effort"] = "high"
    elif tool == "kimi":
        entry["model"] = raw_model
        entry["alias"] = raw_model
        inherit_ctx = 262144
        inherit_out = 32768
        if existing_presets:
            same_prov = [
                ps for ps in existing_presets.values()
                if getattr(ps, "provider", None) == provider.id
                and getattr(ps, "max_context_size", None)
                and not getattr(ps, "clear_env", False)
            ]
            if same_prov:
                best = max(same_prov, key=lambda ps: int(ps.max_context_size))
                inherit_ctx = int(best.max_context_size)
                if getattr(best, "max_output_size", None):
                    inherit_out = int(best.max_output_size)
        entry["max_context_size"] = inherit_ctx
        entry["max_output_size"] = inherit_out
    elif tool in ("gemini", "opencode", "copilot"):
        entry["model"] = raw_model
    elif tool == "dsh":
        entry["model"] = raw_model
        entry["reasoning_effort"] = "high"
    else:
        raise ValueError(f"不支持的工具: {tool}")

    spec = PresetSpec(
        tool=tool,
        name=preset_name,
        provider=provider.id,
        model=str(entry["model"]),
        description=desc,
        opus_model=entry.get("opus_model"),
        sonnet_model=entry.get("sonnet_model"),
        haiku_model=entry.get("haiku_model"),
        subagent_model=entry.get("subagent_model"),
        effort_level=entry.get("effort_level"),
        compact_window=entry.get("compact_window"),
        is_1m=bool(entry.get("is_1m", False)),
        reasoning_effort=entry.get("reasoning_effort"),
        alias=entry.get("alias"),
        max_context_size=entry.get("max_context_size"),
        max_output_size=entry.get("max_output_size"),
    )
    guard_errors = validate_preset(spec, provider)
    if guard_errors:
        raise ValueError("；".join(guard_errors))
    return preset_name, entry


def _unified_config_diff(old_text: str, new_text: str, config_path: Path) -> str:
    if old_text == new_text:
        return ""
    lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{config_path.name}",
        tofile=f"b/{config_path.name}",
    )
    return "".join(lines)


def sync_and_add_models(
    paths: AppPaths,
    *,
    tool: str | None = None,
    provider_filter: str | None = None,
    apply: bool = False,
    dry_run: bool = False,
    yes: bool = False,
    timeout: float = 10.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Fetch remote `/models` and optionally add newly discovered chat models into `config.toml`."""
    target_tools = (tool,) if tool else TOOLS
    store = SecretStore(paths.secrets_path)
    report = run_models_sync(
        paths.config_path,
        store,
        tools=target_tools,
        provider_filter=provider_filter,
        timeout=timeout,
        opener=opener,
        paths=paths,
    )
    providers, presets = load_catalog(paths.config_path)

    existing_models_by_tp: dict[tuple[str, str], set[str]] = {}
    existing_names_by_tool: dict[str, set[str]] = {t: set() for t in TOOLS}
    for t in TOOLS:
        for pname, pspec in presets.get(t, {}).items():
            existing_names_by_tool[t].add(pname)
            if pspec.clear_env or not pspec.model:
                continue
            existing_models_by_tp.setdefault((t, pspec.provider), set()).add(
                strip_context_suffix(pspec.model).lower()
            )

    planned: list[dict[str, Any]] = []
    skipped_errors: list[str] = []
    old_text, has_bom = _read_config_text(paths.config_path)
    new_text = old_text

    for r in report.get("results") or []:
        if r.get("status") != STATUS_OK:
            continue
        pid = str(r.get("provider") or "")
        pspec = providers.get(pid)
        if pspec is None:
            continue
        for model_id in r.get("remote_models") or []:
            if not _is_chat_model_id(model_id):
                continue
            norm_m = strip_context_suffix(model_id).lower()
            for t in target_tools:
                if not provider_base_url(pspec, t):
                    continue
                if norm_m in existing_models_by_tp.get((t, pid), set()):
                    continue
                try:
                    base_name, entry = build_preset_entry(t, pspec, model_id)
                except ValueError as exc:
                    skipped_errors.append(f"{t}/{pid}/{model_id}: {exc}")
                    continue
                preset_name = base_name
                n = 2
                while preset_name in existing_names_by_tool[t]:
                    preset_name = f"{base_name}-{n}"
                    n += 1
                existing_names_by_tool[t].add(preset_name)
                existing_models_by_tp.setdefault((t, pid), set()).add(norm_m)
                planned.append(
                    {
                        "tool": t,
                        "provider": pid,
                        "preset": preset_name,
                        "model": str(entry["model"]),
                        "description": str(entry["description"]),
                    }
                )
                new_text = set_toml_keys(new_text, ("presets", t, preset_name), entry)

    diff_text = redact_text(_unified_config_diff(old_text, new_text, paths.config_path))
    will_write = bool(apply and yes and not dry_run and planned)
    if will_write:
        _atomic_write_text(paths.config_path, new_text, has_bom=has_bom)

    if not planned:
        msg = "未发现需要新增的模型预设"
        if report.get("error_count", 0) > 0:
            msg += f"（有 {report['error_count']} 个提供方检查失败）"
    elif will_write:
        msg = f"已自动添加 {len(planned)} 个新模型预设到 {paths.config_path}"
    else:
        msg = f"预览：发现 {len(planned)} 个可自动添加的新模型预设；确认写入请加 --apply --yes"

    return {
        "ok": (report.get("error_count", 0) == 0) if apply else report.get("ok", False),
        "applied": will_write,
        "added_count": len(planned),
        "added": planned,
        "skipped_errors": skipped_errors,
        "diff": diff_text,
        "drift_count": report.get("drift_count", 0),
        "error_count": report.get("error_count", 0),
        "results": report.get("results", []),
        "message": msg,
    }


def add_custom_model(
    paths: AppPaths,
    *,
    tool: str,
    provider_id: str,
    model: str,
    name: str = "",
    description: str = "",
    is_1m: bool = False,
) -> dict[str, Any]:
    """Add or update a single custom model preset in `config.toml`."""
    if tool not in TOOLS:
        raise ValueError(f"未知工具: {tool}（可用: {', '.join(TOOLS)}）")
    providers, presets = load_catalog(paths.config_path)
    provider = providers.get(provider_id)
    if provider is None:
        raise ValueError(f"未知提供方: {provider_id}（可用: {', '.join(sorted(providers))}）")

    preset_name, entry = build_preset_entry(
        tool,
        provider,
        model,
        name=name,
        is_1m=is_1m,
        description=description,
        existing_presets=presets.get(tool, {}),
    )
    if preset_name in BUILTIN_PRESETS.get(tool, {}):
        # Avoid silently shadowing a built-in preset; reuse it if identical model, else suffix
        builtin_ps = BUILTIN_PRESETS[tool][preset_name]
        if not name and strip_context_suffix(str(builtin_ps.model)) == strip_context_suffix(str(entry["model"])) and builtin_ps.provider == provider_id:
            return {
                "ok": True,
                "tool": tool,
                "provider": provider_id,
                "preset": preset_name,
                "model": str(builtin_ps.model),
                "description": builtin_ps.description,
                "reused_builtin": True,
                "message": f"模型 {entry['model']} 已有内置预设 {preset_name}，直接复用未重复写入",
            }
        if not name:
            suffix = 2
            candidate = f"{preset_name}-{suffix}"
            while candidate in presets.get(tool, {}):
                suffix += 1
                candidate = f"{preset_name}-{suffix}"
            preset_name = candidate

    old_text, has_bom = _read_config_text(paths.config_path)
    new_text = set_toml_keys(old_text, ("presets", tool, preset_name), entry)
    _atomic_write_text(paths.config_path, new_text, has_bom=has_bom)
    return {
        "ok": True,
        "tool": tool,
        "provider": provider_id,
        "preset": preset_name,
        "model": str(entry["model"]),
        "description": str(entry["description"]),
        "message": f"已添加模型预设 {tool}/{preset_name}（{entry['model']}）",
    }


def remove_custom_model(paths: AppPaths, *, tool: str, name: str) -> dict[str, Any]:
    """Remove a user-defined model preset from `config.toml` (refuses built-in presets)."""
    if tool not in TOOLS:
        raise ValueError(f"未知工具: {tool}（可用: {', '.join(TOOLS)}）")
    if name in BUILTIN_PRESETS.get(tool, {}):
        raise ValueError(f"{tool}/{name} 为内置预设，不能移除")
    if not paths.config_path.exists():
        raise ValueError(f"未找到用户配置中的预设: {tool}/{name}")
    old_text, has_bom = _read_config_text(paths.config_path)
    new_text = remove_toml_table(old_text, ("presets", tool, name))
    if new_text == old_text:
        raise ValueError(f"未找到用户配置中的预设: {tool}/{name}")
    _atomic_write_text(paths.config_path, new_text, has_bom=has_bom)
    return {
        "ok": True,
        "tool": tool,
        "preset": name,
        "removed": True,
        "message": f"已移除模型预设 {tool}/{name}",
    }


def codex_model_catalog_warning(config_path: Path, model_name: str) -> str:
    """Return a warning if Codex's configured model_catalog_json does not list `model_name` (empty string if ok)."""
    import json as _json
    import tomllib as _tomllib

    clean_model = strip_context_suffix((model_name or "").strip())
    if not clean_model or not config_path.exists():
        return ""
    try:
        data = _tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return ""
    cat_path_raw = str(data.get("model_catalog_json") or "").strip()
    if not cat_path_raw:
        return ""
    cat_path = Path(cat_path_raw)
    if not cat_path.is_absolute():
        cat_path = config_path.parent / cat_path
    if not cat_path.exists():
        return f"Codex 模型目录文件不存在: {cat_path}（当前模型 {clean_model} 可能无法在模型列表中加载）"
    try:
        cat_obj = _json.loads(cat_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return ""
    rows = cat_obj if isinstance(cat_obj, list) else (cat_obj.get("models") if isinstance(cat_obj, dict) else [])
    if not isinstance(rows, list):
        return ""
    slugs = {
        str(r.get("slug") or r.get("model") or "")
        for r in rows
        if isinstance(r, dict)
    }
    slugs.discard("")
    if slugs and clean_model not in slugs:
        return (
            f"目标 Codex 的模型目录（{cat_path.name}）中不含模型 {clean_model}；"
            f"Codex 可能无法正常加载该模型，建议改用目录内模型（如 deepseek-v4-flash）或先更新目录"
        )
    return ""
