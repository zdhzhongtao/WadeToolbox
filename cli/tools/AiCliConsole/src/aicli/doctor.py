"""System health check (`aicli doctor`) without ever reading or leaking plaintext keys."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from .creds import CredsHealthError, health_report
from .hub.models import HubError
from .hub.store import check_mcp_env_vars
from .paths import LEGACY_SCRIPTS, AppPaths
from .providers import load_catalog, strip_context_suffix
from .secrets import SecretsError, SecretStore, is_dpapi_available
from .specs import TOOLS, read_status
from .usage.pricetable import load_price_table
from .usage.store import discover_log_files, read_usage_summary_readonly
from .writer import list_backups

_LEGACY_QUOTED_MODEL_RE = re.compile(r'=\s*"([A-Za-z0-9._\-\[\]]+)"')
_LEGACY_CODEX_MODEL_RE = re.compile(r"^\s*'([A-Za-z0-9._\-]+)'\s*=", re.MULTILINE)
_LEGACY_KIMI_CALL_RE = re.compile(r'call\s+:WRITE\s+([A-Za-z0-9._\-]+)', re.IGNORECASE)


def _read_text_safe(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _extract_brace_block(text: str, inner_start: int) -> str | None:
    """Return the body of a PS1 hashtable starting after `@{`, tracking nested `{}` depth."""
    depth = 1
    i = inner_start
    while i < len(text):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[inner_start:i]
        i += 1
    return None


def _extract_legacy_models(tool: str, script_path: Path) -> list[str]:
    """Extract only model names from legacy scripts — never reads or returns any key values."""
    text = _read_text_safe(script_path)
    if not text:
        return []
    models: set[str] = set()
    if tool == "claude":
        m_block = re.search(r"\$M\s*=\s*@\{", text)
        if m_block:
            body = _extract_brace_block(text, m_block.end())
            if body is not None:
                for m in _LEGACY_QUOTED_MODEL_RE.finditer(body):
                    models.add(m.group(1))
    elif tool == "codex":
        m_block = re.search(r"\$script:Models\s*=\s*\[ordered\]@\{", text)
        if m_block:
            body = _extract_brace_block(text, m_block.end())
            if body is not None:
                for m in _LEGACY_CODEX_MODEL_RE.finditer(body):
                    models.add(m.group(1))
    elif tool == "kimi":
        for m in _LEGACY_KIMI_CALL_RE.finditer(text):
            models.add(m.group(1))
    return sorted(models)


def run_doctor(paths: AppPaths, *, legacy_scripts: dict[str, Path] | None = None) -> dict[str, Any]:
    scripts = LEGACY_SCRIPTS if legacy_scripts is None else legacy_scripts
    providers, _presets = load_catalog(paths.config_path)
    secret_store = SecretStore(paths.secrets_path)
    issues: list[str] = []
    warnings: list[str] = []

    # 1. Environment & DPAPI
    dpapi_ok = is_dpapi_available()
    secrets_info: dict[str, Any] = {
        "dpapi_available": dpapi_ok,
        "secrets_file_exists": paths.secrets_path.exists(),
        "secrets_count": 0,
        "secrets": [],
        "error": None,
    }
    if paths.secrets_path.exists():
        try:
            listed = secret_store.list_masked()
            secrets_info["secrets_count"] = len(listed)
            secrets_info["secrets"] = listed
        except SecretsError as exc:
            secrets_info["error"] = str(exc)
            issues.append(f"secrets.dat 无法读取: {exc}")
    elif dpapi_ok:
        warnings.append("尚未创建 DPAPI 密钥库（%APPDATA%\\AiCliConsole\\secrets.dat）；可执行 `aicli secrets import` 迁入现有密钥")

    # 2. Config files, guardrails, legacy script drift, backups
    tools_report: dict[str, Any] = {}
    for tool in TOOLS:
        st = read_status(tool, paths.config_for(tool), providers, secret_store=secret_store)
        if st.exists and not st.parseable:
            issues.append(f"{tool} 配置文件无法解析: {st.error}")
        for gerr in st.guardrail_errors:
            issues.append(f"{tool} 护栏告警: {gerr}")

        # Legacy script drift check (model names only)
        script_path = scripts.get(tool)
        legacy_models = _extract_legacy_models(tool, script_path) if script_path else []
        active_model = st.primary_model if st.primary_model != "-" else ""
        drift: dict[str, Any] = {
            "script_path": str(script_path) if script_path else "",
            "script_exists": bool(script_path and script_path.exists()),
            "legacy_model_count": len(legacy_models),
            "in_legacy_script": None,
            "note": "",
        }
        if script_path and script_path.exists() and active_model and legacy_models:
            norm_legacy = {m.lower() for m in legacy_models}
            norm_legacy_stripped = {strip_context_suffix(m).lower() for m in legacy_models}
            in_script = (
                active_model.lower() in norm_legacy
                or strip_context_suffix(active_model).lower() in norm_legacy_stripped
            )
            drift["in_legacy_script"] = in_script
            if not in_script:
                drift["note"] = f"当前模型 {active_model} 未出现在旧脚本定义中（可能已手动编辑或使用更新预设）"
                warnings.append(f"{tool}: {drift['note']}")
            else:
                drift["note"] = "当前模型与旧脚本模型清单一致"
        elif script_path and script_path.exists() and not legacy_models:
            drift["note"] = "旧脚本存在但无法读取模型清单（权限受限或格式变化）"
        elif script_path and script_path.exists():
            drift["note"] = "旧脚本存在（仅作只读并存参考）"

        # Recent backups
        backups = list_backups(paths, tool)
        # Session log dir readability (only for agents with local usage parsers)
        sess_dir = paths.sessions_for(tool)
        sess_exists = bool(sess_dir and sess_dir.exists())
        sess_files = 0
        sess_readable = False
        if sess_dir is not None and sess_exists:
            try:
                sess_files = sum(1 for _t, _p in discover_log_files(paths, tools=(tool,)))
                sess_readable = True
            except OSError as exc:
                issues.append(f"{tool} 日志目录不可读: {exc}")

        tools_report[tool] = {
            "status": st.to_dict(),
            "legacy_drift": drift,
            "backup_count": len(backups),
            "latest_backup": backups[0].backup_id if backups else None,
            "sessions_dir": str(sess_dir) if sess_dir is not None else "",
            "sessions_supported": sess_dir is not None,
            "sessions_exists": sess_exists,
            "sessions_readable": sess_readable,
            "sessions_file_count": sess_files,
        }

    # 3. Usage DB & price coverage (read-only if DB exists)
    price_table = load_price_table(paths.config_path)
    usage_info: dict[str, Any] = {
        "db_path": str(paths.usage_db_path),
        "db_exists": paths.usage_db_path.exists(),
        "unrecognized_by_tool": {},
        "observed_models": [],
        "unpriced_models": [],
        "prices_configured": len(price_table.prices),
        "prices_updated_at": price_table.updated_at,
    }
    if paths.usage_db_path.exists():
        try:
            unrec, observed = read_usage_summary_readonly(paths.usage_db_path)
            usage_info["unrecognized_by_tool"] = unrec
            usage_info["observed_models"] = observed
            usage_info["unpriced_models"] = [m for m in observed if price_table.lookup(m) is None]
            if usage_info["unpriced_models"]:
                warnings.append(
                    f"有 {len(usage_info['unpriced_models'])} 个已观测模型未配置单价（估算成本将标注“未配置价格”）"
                )
        except Exception as exc:
            warnings.append(f"usage.db 读取提示: {exc}")

    # 4. Credential expiry registry (F-13): metadata only, never secrets
    try:
        creds_info = health_report(paths.creds_path)
    except CredsHealthError as exc:
        creds_info = {
            "path": str(paths.creds_path),
            "exists": paths.creds_path.exists(),
            "items": [],
            "expired": [],
            "expiring": [],
            "alerts": [],
            "ok": False,
            "error": str(exc),
        }
        issues.append(f"凭据登记表读取失败: {exc}")
    for entry in creds_info["items"]:
        label = f"{entry['label']}（{entry['id']}，{entry['kind_label']}）"
        if entry["status"] == "invalid":
            issues.append(f"[凭据登记异常] {label} {entry['message']}")
        elif entry["status"] == "expired":
            issues.append(f"[凭据过期] {label} 到期于 {entry['expires_on']}，{entry['message']}")
        elif entry["status"] == "expiring":
            warnings.append(f"[凭据即将到期] {label} 到期于 {entry['expires_on']}，{entry['message']}")

    # 5. Hub MCP ${env:VAR} readiness check (values are never read into output)
    hub_env: dict[str, Any] = {
        "ok": True,
        "total": 0,
        "missing_count": 0,
        "missing": [],
        "vars": [],
        "message": "尚未初始化 Hub mcp.toml",
    }
    if paths.hub_mcp_path.exists():
        try:
            hub_env = check_mcp_env_vars(paths)
            if hub_env["missing"]:
                warnings.append(
                    f"[Hub MCP 环境变量缺失] 以下占位符未在当前环境设置: {', '.join(hub_env['missing'])}"
                )
        except HubError as exc:
            hub_env = {
                "ok": False,
                "total": 0,
                "missing_count": 0,
                "missing": [],
                "vars": [],
                "message": str(exc),
            }
            warnings.append(f"[Hub MCP] 读取失败: {exc}")

    return {
        "python_version": sys.version.split()[0],
        "platform": sys.platform,
        "config_path": str(paths.config_path),
        "config_exists": paths.config_path.exists(),
        "secrets": secrets_info,
        "tools": tools_report,
        "usage": usage_info,
        "creds": creds_info,
        "hub_env": hub_env,
        "issues": issues,
        "warnings": warnings,
        "ok": len(issues) == 0,
    }
