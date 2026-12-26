"""Hub single-source-of-truth store (`%APPDATA%\\AiCliConsole\\hub\\`).

Handles idempotent init, `manifest.toml`, `mcp.toml`, Skills frontmatter/hashing,
and Rules fragment rendering with source attribution.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import tomllib
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..paths import AppPaths, get_aicli_mcp_cmd_path
from ..toml_edit import format_toml_value
from .models import (
    HUB_MANAGED_META_FILE,
    HUB_MARKER_END,
    HUB_MARKER_START,
    HubError,
    McpServerSpec,
    RuleFragment,
    SkillCheckResult,
    SkillSpec,
    VALID_SKILL_MODES,
    VALID_TRANSPORTS,
)
from .redact import validate_mcp_env_map

_BARE_KEY_RE = re.compile(r"[A-Za-z0-9_-]+")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)

DEFAULT_GLOBAL_RULE_TEMPLATE = (
    "<!-- 在此编写全局跨 Agent 规则片段（非空内容才会同步到目标 CLI 的受托管区块） -->\n"
)


def _format_key(part: str) -> str:
    if _BARE_KEY_RE.fullmatch(part):
        return part
    return json.dumps(part, ensure_ascii=False)


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 3, delay: float = 0.05) -> None:
    last_exc: OSError | None = None
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_exc = exc
            if i + 1 < attempts:
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text to `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.hub.{os.getpid()}.tmp"
    data = text.encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def default_manifest() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "default_profile": "default",
        "skill_sync_mode": "junction",
        "managed": {
            "mcp_servers": [],
            "skills": [],
        },
        "skills": {},
        "rules": {
            "order": [],
            "targets": {},
        },
    }


def _render_manifest_toml(manifest: Mapping[str, Any]) -> str:
    lines: list[str] = [
        "# AiCliConsole AgentConfigHub 托管清单（请勿放入明文密钥）",
        f"schema_version = {format_toml_value(int(manifest.get('schema_version', 1)))}",
        f"default_profile = {format_toml_value(str(manifest.get('default_profile') or 'default'))}",
        f"skill_sync_mode = {format_toml_value(str(manifest.get('skill_sync_mode') or 'junction'))}",
        "",
        "[managed]",
        f"mcp_servers = {format_toml_value(sorted({str(x) for x in (manifest.get('managed', {}).get('mcp_servers') or [])}))}",
        f"skills = {format_toml_value(sorted({str(x) for x in (manifest.get('managed', {}).get('skills') or [])}))}",
    ]

    rules = manifest.get("rules") or {}
    order = [str(x) for x in (rules.get("order") or []) if str(x).strip()]
    targets_map = rules.get("targets") or {}
    lines.extend([
        "",
        "[rules]",
        f"order = {format_toml_value(order)}",
    ])
    if targets_map:
        lines.extend(["", "[rules.targets]"])
        for tname in sorted(targets_map.keys()):
            frags = [str(x) for x in (targets_map[tname] or []) if str(x).strip()]
            lines.append(f"{_format_key(str(tname))} = {format_toml_value(frags)}")

    skills_cfg = manifest.get("skills") or {}
    for sname in sorted(skills_cfg.keys()):
        sc = skills_cfg[sname]
        if not isinstance(sc, Mapping):
            continue
        lines.extend([
            "",
            f"[skills.{_format_key(str(sname))}]",
            f"enabled = {format_toml_value(bool(sc.get('enabled', True)))}",
            f"targets = {format_toml_value([str(x) for x in (sc.get('targets') or [])])}",
        ])

    content = "\n".join(lines) + "\n"
    tomllib.loads(content)
    return content


def _render_mcp_toml(servers: Sequence[McpServerSpec]) -> str:
    lines: list[str] = [
        "# AiCliConsole AgentConfigHub MCP 定义事实源",
        "# 敏感环境变量与请求头只允许使用 ${env:VAR} 占位符，严禁写入明文密钥。",
    ]
    for srv in sorted(servers, key=lambda s: s.name):
        validate_mcp_env_map(srv.env, kind="env", server_name=srv.name)
        validate_mcp_env_map(srv.headers, kind="headers", server_name=srv.name)
        sec = f"servers.{_format_key(srv.name)}"
        lines.extend([
            "",
            f"[{sec}]",
            f"transport = {format_toml_value(srv.transport)}",
            f"enabled = {format_toml_value(bool(srv.enabled))}",
            f"read_only = {format_toml_value(bool(srv.read_only))}",
            f"profiles = {format_toml_value(list(srv.profiles or ['default']))}",
            f"targets = {format_toml_value(list(srv.targets))}",
        ])
        if srv.description:
            lines.append(f"description = {format_toml_value(srv.description)}")
        if srv.transport == "stdio":
            lines.append(f"command = {format_toml_value(srv.command)}")
            lines.append(f"args = {format_toml_value(list(srv.args))}")
        else:
            lines.append(f"url = {format_toml_value(srv.url)}")
        if srv.env:
            lines.extend(["", f"[{sec}.env]"])
            for k in sorted(srv.env.keys()):
                lines.append(f"{_format_key(k)} = {format_toml_value(srv.env[k])}")
        if srv.headers:
            lines.extend(["", f"[{sec}.headers]"])
            for k in sorted(srv.headers.keys()):
                lines.append(f"{_format_key(k)} = {format_toml_value(srv.headers[k])}")
    content = "\n".join(lines) + "\n"
    tomllib.loads(content)
    return content


def init_hub(paths: AppPaths) -> dict[str, Any]:
    """Idempotently initialize `%APPDATA%\\AiCliConsole\\hub\\` without overwriting existing files."""
    created: list[str] = []
    existed: list[str] = []

    for d in (paths.hub_dir, paths.hub_skills_dir, paths.hub_rules_dir):
        if d.exists():
            existed.append(str(d))
        else:
            d.mkdir(parents=True, exist_ok=True)
            created.append(str(d))

    if paths.hub_manifest_path.exists():
        existed.append(str(paths.hub_manifest_path))
    else:
        atomic_write_text(paths.hub_manifest_path, _render_manifest_toml(default_manifest()))
        created.append(str(paths.hub_manifest_path))

    if paths.hub_mcp_path.exists():
        existed.append(str(paths.hub_mcp_path))
    else:
        atomic_write_text(paths.hub_mcp_path, _render_mcp_toml([]))
        created.append(str(paths.hub_mcp_path))

    existing_rules = sorted(p for p in paths.hub_rules_dir.iterdir() if p.is_file() and p.suffix.lower() == ".md")
    global_rule = paths.hub_rules_dir / "global.md"
    if not existing_rules:
        atomic_write_text(global_rule, DEFAULT_GLOBAL_RULE_TEMPLATE)
        created.append(str(global_rule))
    else:
        existed.append(str(existing_rules[0]))

    return {
        "ok": True,
        "hub_dir": str(paths.hub_dir),
        "skills_dir": str(paths.hub_skills_dir),
        "rules_dir": str(paths.hub_rules_dir),
        "mcp_path": str(paths.hub_mcp_path),
        "manifest_path": str(paths.hub_manifest_path),
        "created": created,
        "existed": existed,
        "message": f"Hub 目录已就绪（新建 {len(created)} 项，保留已有 {len(existed)} 项）",
    }


def load_manifest(paths: AppPaths) -> dict[str, Any]:
    """Load `manifest.toml`, or return defaults when not initialized."""
    base = default_manifest()
    if not paths.hub_manifest_path.exists():
        return base
    try:
        raw = tomllib.loads(paths.hub_manifest_path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise HubError(f"Hub manifest.toml 解析失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise HubError("Hub manifest.toml 顶层必须是 TOML 表")

    mode = str(raw.get("skill_sync_mode") or "junction").strip().lower()
    if mode not in VALID_SKILL_MODES:
        mode = "junction"
    managed_raw = raw.get("managed") if isinstance(raw.get("managed"), dict) else {}
    rules_raw = raw.get("rules") if isinstance(raw.get("rules"), dict) else {}
    targets_raw = rules_raw.get("targets") if isinstance(rules_raw.get("targets"), dict) else {}
    skills_raw = raw.get("skills") if isinstance(raw.get("skills"), dict) else {}

    base["schema_version"] = int(raw.get("schema_version", 1) or 1)
    base["default_profile"] = str(raw.get("default_profile") or "default").strip() or "default"
    base["skill_sync_mode"] = mode
    base["managed"] = {
        "mcp_servers": sorted({str(x).strip() for x in (managed_raw.get("mcp_servers") or []) if str(x).strip()}),
        "skills": sorted({str(x).strip() for x in (managed_raw.get("skills") or []) if str(x).strip()}),
    }
    base["rules"] = {
        "order": [str(x).strip() for x in (rules_raw.get("order") or []) if str(x).strip()],
        "targets": {
            str(k): [str(x).strip() for x in (v or []) if str(x).strip()]
            for k, v in targets_raw.items()
            if isinstance(v, list)
        },
    }
    norm_skills: dict[str, dict[str, Any]] = {}
    for k, v in skills_raw.items():
        if not isinstance(v, dict):
            continue
        norm_skills[str(k)] = {
            "enabled": bool(v.get("enabled", True)),
            "targets": [str(x).strip() for x in (v.get("targets") or []) if str(x).strip()],
        }
    base["skills"] = norm_skills
    return base


def save_manifest(paths: AppPaths, manifest: Mapping[str, Any]) -> None:
    content = _render_manifest_toml(manifest)
    atomic_write_text(paths.hub_manifest_path, content)


def validate_server_name(name: str) -> str:
    s = name.strip()
    if not s or not _NAME_RE.match(s):
        raise HubError(f"MCP 名称非法: {name!r}（只允许字母/数字开头及字母、数字、点、下划线、连字符）")
    return s


def load_mcp_servers(paths: AppPaths) -> list[McpServerSpec]:
    """Load MCP server specs from `hub\\mcp.toml`, returning [] if absent."""
    if not paths.hub_mcp_path.exists():
        return []
    try:
        raw = tomllib.loads(paths.hub_mcp_path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise HubError(f"Hub mcp.toml 解析失败: {exc}") from exc
    servers_raw = raw.get("servers")
    if servers_raw is None:
        return []
    if not isinstance(servers_raw, dict):
        raise HubError("Hub mcp.toml 中的 [servers] 必须是表")
    result: list[McpServerSpec] = []
    for name, cfg in sorted(servers_raw.items()):
        if not isinstance(cfg, dict):
            raise HubError(f"Hub mcp.toml 中的 [servers.{name}] 必须是表")
        transport = str(cfg.get("transport") or ("http" if cfg.get("url") and not cfg.get("command") else "stdio")).lower()
        if transport not in VALID_TRANSPORTS:
            raise HubError(f"MCP '{name}' 不支持的 transport: {transport}")
        env_raw = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        hdr_raw = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else {}
        env = {str(k): str(v) for k, v in env_raw.items()}
        headers = {str(k): str(v) for k, v in hdr_raw.items()}
        args_raw = cfg.get("args") if isinstance(cfg.get("args"), list) else []
        targets_raw = cfg.get("targets") if isinstance(cfg.get("targets"), list) else []
        profiles_raw = cfg.get("profiles") if isinstance(cfg.get("profiles"), list) else ["default"]
        result.append(
            McpServerSpec(
                name=str(name),
                transport=transport,
                command=str(cfg.get("command") or ""),
                args=[str(a) for a in args_raw],
                url=str(cfg.get("url") or ""),
                env=env,
                headers=headers,
                enabled=bool(cfg.get("enabled", True)),
                targets=[str(t) for t in targets_raw if str(t).strip()],
                profiles=[str(p) for p in profiles_raw if str(p).strip()] or ["default"],
                read_only=bool(cfg.get("read_only", False)),
                description=str(cfg.get("description") or ""),
            )
        )
    return result


def save_mcp_servers(paths: AppPaths, servers: Sequence[McpServerSpec]) -> None:
    content = _render_mcp_toml(servers)
    atomic_write_text(paths.hub_mcp_path, content)


def add_mcp_server(paths: AppPaths, spec: McpServerSpec) -> dict[str, Any]:
    """Validate and add/replace an MCP server in `hub\\mcp.toml`, registering it as managed."""
    name = validate_server_name(spec.name)
    spec.name = name
    if spec.transport not in VALID_TRANSPORTS:
        raise HubError(f"不支持的 transport: {spec.transport}（可选: {', '.join(VALID_TRANSPORTS)}）")
    if spec.transport == "stdio" and not spec.command.strip():
        raise HubError(f"stdio MCP '{name}' 必须指定 command")
    if spec.transport in ("http", "sse") and not spec.url.strip():
        raise HubError(f"{spec.transport} MCP '{name}' 必须指定 url")
    validate_mcp_env_map(spec.env, kind="env", server_name=name)
    validate_mcp_env_map(spec.headers, kind="headers", server_name=name)

    init_hub(paths)
    servers = [s for s in load_mcp_servers(paths) if s.name != name]
    servers.append(spec)
    save_mcp_servers(paths, servers)

    manifest = load_manifest(paths)
    managed_mcps = set(manifest["managed"]["mcp_servers"])
    managed_mcps.add(name)
    manifest["managed"]["mcp_servers"] = sorted(managed_mcps)
    save_manifest(paths, manifest)
    return {"ok": True, "server": spec.to_dict(), "message": f"已保存 MCP '{name}' 到 Hub 事实源"}


def toggle_mcp_server(paths: AppPaths, name: str, *, enabled: bool | None = None) -> dict[str, Any]:
    servers = load_mcp_servers(paths)
    found: McpServerSpec | None = None
    for srv in servers:
        if srv.name == name:
            found = srv
            break
    if found is None:
        raise HubError(f"未找到 MCP '{name}'")
    found.enabled = (not found.enabled) if enabled is None else bool(enabled)
    save_mcp_servers(paths, servers)
    state_lbl = "启用" if found.enabled else "停用"
    return {"ok": True, "name": name, "enabled": found.enabled, "server": found.to_dict(), "message": f"已{state_lbl} MCP '{name}'"}


def remove_mcp_server(paths: AppPaths, name: str, *, keep_managed: bool = True) -> dict[str, Any]:
    """Remove MCP from `mcp.toml`. By default keeps name in `managed.mcp_servers` so next sync removes it cleanly from targets."""
    servers = load_mcp_servers(paths)
    remaining = [s for s in servers if s.name != name]
    if len(remaining) == len(servers):
        raise HubError(f"未找到 MCP '{name}'")
    save_mcp_servers(paths, remaining)
    manifest = load_manifest(paths)
    if keep_managed:
        managed = set(manifest["managed"]["mcp_servers"])
        managed.add(name)
        manifest["managed"]["mcp_servers"] = sorted(managed)
    else:
        manifest["managed"]["mcp_servers"] = sorted(x for x in manifest["managed"]["mcp_servers"] if x != name)
    save_manifest(paths, manifest)
    return {"ok": True, "removed": name, "message": f"已从 Hub 移除 MCP '{name}'（下次 sync 将从已托管目标端清理）"}


BUILTIN_MCP_PRESETS: tuple[str, ...] = ("aicli-memory",)


def list_builtin_mcp_presets() -> list[dict[str, Any]]:
    """List built-in Hub MCP server presets ready for one-click registration."""
    cmd_path = str(get_aicli_mcp_cmd_path())
    return [
        {
            "name": "aicli-memory",
            "transport": "stdio",
            "command": cmd_path,
            "args": [],
            "description": "AiCliConsole 本地跨 Agent 共享记忆 MCP Server（含客户作用域防火墙与脱敏护栏）",
        }
    ]


def build_builtin_mcp_spec(
    name: str,
    *,
    targets: Sequence[str] | None = None,
    profiles: Sequence[str] | None = None,
    read_only: bool = False,
    default_cwd: str | None = None,
) -> McpServerSpec:
    """Build a `McpServerSpec` for a built-in preset name."""
    preset_name = (name or "aicli-memory").strip()
    if preset_name != "aicli-memory":
        raise HubError(f"未知预置 MCP: {name!r}（可选: {', '.join(BUILTIN_MCP_PRESETS)}）")
    cmd_path = str(get_aicli_mcp_cmd_path())
    args: list[str] = []
    if default_cwd and default_cwd.strip():
        args.extend(["--default-cwd", default_cwd.strip()])
    if read_only:
        args.append("--read-only")
    return McpServerSpec(
        name="aicli-memory",
        transport="stdio",
        command=cmd_path,
        args=args,
        enabled=True,
        targets=[t.strip() for t in (targets or []) if t.strip()],
        profiles=[p.strip() for p in (profiles or []) if p.strip()] or ["default"],
        read_only=bool(read_only),
        description="AiCliConsole 本地跨 Agent 共享记忆 MCP Server（含客户作用域防火墙与脱敏护栏）",
    )


_ENV_REF_RE = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")


def check_mcp_env_vars(
    paths: AppPaths,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Check whether `${env:VAR}` placeholders referenced by enabled Hub MCP servers are set.

    SECURITY: never stores or returns environment variable values, only `present: bool`.
    """
    env_src = os.environ if environ is None else environ
    servers = load_mcp_servers(paths)
    usage: dict[str, set[str]] = {}
    for srv in servers:
        if not srv.enabled:
            continue
        for val in (*srv.env.values(), *srv.headers.values()):
            for m in _ENV_REF_RE.finditer(str(val)):
                usage.setdefault(m.group(1), set()).add(srv.name)

    vars_list: list[dict[str, Any]] = []
    missing: list[str] = []
    for var in sorted(usage.keys()):
        present = bool((env_src.get(var) or "").strip())
        if not present:
            missing.append(var)
        vars_list.append({
            "name": var,
            "present": present,
            "servers": sorted(usage[var]),
        })

    if not vars_list:
        msg = "当前启用的 MCP 未引用 ${env:VAR} 环境变量占位符"
    elif not missing:
        msg = f"全部 {len(vars_list)} 个 MCP 环境变量占位符已就绪"
    else:
        msg = f"发现 {len(missing)}/{len(vars_list)} 个缺失环境变量：{', '.join(missing)}"
    return {
        "ok": len(missing) == 0,
        "total": len(vars_list),
        "missing_count": len(missing),
        "missing": missing,
        "vars": vars_list,
        "message": msg,
    }


def register_builtin_mcp_preset(
    paths: AppPaths,
    name: str = "aicli-memory",
    *,
    targets: Sequence[str] | None = None,
    profiles: Sequence[str] | None = None,
    read_only: bool = False,
    default_cwd: str | None = None,
) -> dict[str, Any]:
    """Register a built-in MCP preset into `hub\\mcp.toml` and `manifest.toml`."""
    spec = build_builtin_mcp_spec(
        name,
        targets=targets,
        profiles=profiles,
        read_only=read_only,
        default_cwd=default_cwd,
    )
    res = add_mcp_server(paths, spec)
    res["preset"] = spec.name
    res["message"] = f"已预置注册 MCP '{spec.name}'（command={spec.command}）；可执行 `aicli hub sync --dry-run` 预览同步"
    return res


def parse_skill_frontmatter(text: str) -> dict[str, str]:
    """Lightweight stdlib YAML-subset parser for `SKILL.md` frontmatter."""
    m = _FRONTMATTER_RE.match(text.lstrip("\ufeff"))
    if not m:
        return {}
    block = m.group(1)
    fields: dict[str, str] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.strip().startswith("#"):
            i += 1
            continue
        if ":" not in line or line.startswith((" ", "\t")):
            i += 1
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val in (">", "|", ">-", "|-"):
            collected: list[str] = []
            j = i + 1
            while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
                if lines[j].strip():
                    collected.append(lines[j].strip())
                j += 1
            fields[key] = " ".join(collected)
            i = j
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        fields[key] = val
        i += 1
    return fields


def hash_skill_dir(skill_dir: Path) -> tuple[str, int]:
    """Compute deterministic SHA-256 over all files in `skill_dir`, excluding `.aicli-hub-managed.json`."""
    h = hashlib.sha256()
    file_count = 0
    if not skill_dir.exists() or not skill_dir.is_dir():
        return "", 0
    entries: list[tuple[str, Path]] = []
    for root, dirs, files in os.walk(skill_dir):
        dirs.sort()
        files.sort()
        root_p = Path(root)
        for fname in files:
            if fname == HUB_MANAGED_META_FILE:
                continue
            fpath = root_p / fname
            rel = fpath.relative_to(skill_dir).as_posix()
            entries.append((rel, fpath))
    entries.sort(key=lambda pair: pair[0])
    for rel, fpath in entries:
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        try:
            data = fpath.read_bytes()
        except OSError:
            continue
        h.update(data)
        h.update(b"\0")
        file_count += 1
    return h.hexdigest(), file_count


def check_skill(skill_dir: Path, *, manifest: Mapping[str, Any] | None = None) -> SkillCheckResult:
    name = skill_dir.name
    issues: list[str] = []
    skill_md = skill_dir / "SKILL.md"
    has_skill_md = skill_md.is_file()
    fm_name = ""
    description = ""
    if not has_skill_md:
        issues.append("缺少 SKILL.md 文件")
    else:
        try:
            raw = skill_md.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            issues.append(f"无法读取 SKILL.md: {exc}")
            raw = ""
        fm = parse_skill_frontmatter(raw)
        fm_name = fm.get("name", "").strip()
        description = fm.get("description", "").strip()
        if not fm:
            issues.append("SKILL.md 缺少 YAML frontmatter（--- ... ---）")
        else:
            if not fm_name:
                issues.append("frontmatter 缺少 name 字段")
            if not description:
                issues.append("frontmatter 缺少 description 字段")
    digest, file_count = hash_skill_dir(skill_dir)
    skills_cfg = (manifest or {}).get("skills") or {}
    cfg = skills_cfg.get(name) if isinstance(skills_cfg, Mapping) else None
    enabled = bool(cfg.get("enabled", True)) if isinstance(cfg, Mapping) else True
    targets = [str(t) for t in (cfg.get("targets") or [])] if isinstance(cfg, Mapping) else []
    return SkillCheckResult(
        name=name,
        path=str(skill_dir),
        valid=len(issues) == 0,
        has_skill_md=has_skill_md,
        frontmatter_name=fm_name,
        description=description,
        content_hash=digest,
        file_count=file_count,
        enabled=enabled,
        targets=targets,
        issues=issues,
    )


def list_hub_skills(paths: AppPaths, *, manifest: Mapping[str, Any] | None = None) -> list[SkillSpec]:
    if not paths.hub_skills_dir.exists():
        return []
    mf = manifest if manifest is not None else load_manifest(paths)
    skills_cfg = mf.get("skills") or {}
    specs: list[SkillSpec] = []
    for child in sorted(paths.hub_skills_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        chk = check_skill(child, manifest=mf)
        if not chk.has_skill_md:
            continue
        cfg = skills_cfg.get(child.name) if isinstance(skills_cfg, Mapping) else None
        enabled = bool(cfg.get("enabled", True)) if isinstance(cfg, Mapping) else True
        targets = [str(t) for t in (cfg.get("targets") or [])] if isinstance(cfg, Mapping) else []
        specs.append(
            SkillSpec(
                name=child.name,
                source_dir=child,
                description=chk.description,
                enabled=enabled,
                targets=targets,
                content_hash=chk.content_hash,
                file_count=chk.file_count,
            )
        )
    return specs


def update_skill_manifest(
    paths: AppPaths,
    name: str,
    *,
    enabled: bool | None = None,
    targets: Sequence[str] | None = None,
) -> dict[str, Any]:
    init_hub(paths)
    manifest = load_manifest(paths)
    managed = set(manifest["managed"]["skills"])
    managed.add(name)
    manifest["managed"]["skills"] = sorted(managed)
    cur = dict(manifest["skills"].get(name) or {"enabled": True, "targets": []})
    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if targets is not None:
        cur["targets"] = [t.strip() for t in targets if t.strip()]
    manifest["skills"][name] = cur
    save_manifest(paths, manifest)
    return {"ok": True, "name": name, "config": cur, "message": f"已更新 Skill '{name}' 清单配置"}


def _strip_html_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL).strip()


def list_rule_fragments(paths: AppPaths, *, manifest: Mapping[str, Any] | None = None) -> list[RuleFragment]:
    if not paths.hub_rules_dir.exists():
        return []
    mf = manifest if manifest is not None else load_manifest(paths)
    order = [str(x) for x in ((mf.get("rules") or {}).get("order") or [])]
    files = {p.name: p for p in sorted(paths.hub_rules_dir.iterdir()) if p.is_file() and p.suffix.lower() == ".md"}

    ordered_names: list[str] = []
    for name in order:
        if name in files and name not in ordered_names:
            ordered_names.append(name)
    for name in sorted(files.keys()):
        if name not in ordered_names:
            ordered_names.append(name)

    fragments: list[RuleFragment] = []
    for idx, fname in enumerate(ordered_names, start=1):
        p = files[fname]
        txt = p.read_text(encoding="utf-8-sig", errors="replace")
        fragments.append(
            RuleFragment(
                name=fname,
                path=p,
                line_count=len(txt.splitlines()),
                content=txt,
                order_index=idx,
            )
        )
    return fragments


def render_rules(
    paths: AppPaths,
    target: str | None = None,
    *,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compile ordered rule fragments for `target` and return source attribution + wrapped block."""
    mf = manifest if manifest is not None else load_manifest(paths)
    all_frags = {f.name: f for f in list_rule_fragments(paths, manifest=mf)}
    rules_cfg = mf.get("rules") or {}
    targets_cfg = rules_cfg.get("targets") or {}
    selected_names: list[str]
    if target and target in targets_cfg and targets_cfg[target]:
        selected_names = [n for n in targets_cfg[target] if n in all_frags]
    else:
        selected_names = list(all_frags.keys())

    chunks: list[str] = []
    sources: list[dict[str, Any]] = []
    cursor_line = 1
    for fname in selected_names:
        frag = all_frags[fname]
        effective = _strip_html_comments(frag.content)
        if not effective:
            sources.append({
                "fragment": fname,
                "path": str(frag.path),
                "skipped_empty": True,
                "start_line": None,
                "end_line": None,
                "line_count": 0,
            })
            continue
        body = frag.content.strip("\r\n")
        line_cnt = len(body.splitlines())
        sources.append({
            "fragment": fname,
            "path": str(frag.path),
            "skipped_empty": False,
            "start_line": cursor_line,
            "end_line": cursor_line + line_cnt - 1,
            "line_count": line_cnt,
        })
        chunks.append(body)
        cursor_line += line_cnt + 2  # blank separator line

    compiled_body = "\n\n".join(chunks).strip()
    has_content = bool(compiled_body)
    wrapped = f"{HUB_MARKER_START}\n{compiled_body}\n{HUB_MARKER_END}" if has_content else ""
    return {
        "target": target or "all",
        "has_content": has_content,
        "compiled_body": compiled_body,
        "wrapped_block": wrapped,
        "sources": sources,
    }
