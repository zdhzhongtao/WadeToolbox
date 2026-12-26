"""Read-only discovery and safe import into AgentConfigHub single source of truth."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Sequence

from ..paths import AppPaths
from .models import HUB_MANAGED_META_FILE, McpServerSpec
from .redact import sanitize_imported_env
from .store import (
    check_skill,
    init_hub,
    load_manifest,
    load_mcp_servers,
    save_manifest,
    save_mcp_servers,
)
from .targets import HUB_TARGETS, list_target_adapters


def _raw_to_mcp_spec(name: str, raw: dict[str, Any], target_id: str) -> tuple[McpServerSpec | None, list[str]]:
    """Convert a target-native MCP server dict into a sanitized `McpServerSpec`."""
    warnings: list[str] = []
    raw_transport = str(raw.get("transport") or raw.get("type") or "").strip().lower()
    url = str(raw.get("url") or raw.get("httpUrl") or "").strip()
    raw_cmd = raw.get("command")
    raw_args = [str(a) for a in (raw.get("args") or [])] if isinstance(raw.get("args"), list) else []
    if isinstance(raw_cmd, list):
        cmd_parts = [str(x) for x in raw_cmd if str(x).strip()]
        command = cmd_parts[0] if cmd_parts else ""
        args = cmd_parts[1:] + raw_args
    else:
        command = str(raw_cmd or "").strip()
        args = raw_args

    if raw_transport in ("http", "sse"):
        transport = raw_transport
    elif raw_transport == "remote":
        transport = "http"
    elif raw_transport in ("stdio", "local"):
        transport = "stdio"
    elif url and not command:
        transport = "http"
    elif command:
        transport = "stdio"
    else:
        return None, [f"跳过 {target_id}/{name}：缺少 command 或 url"]

    if transport == "stdio" and not command:
        return None, [f"跳过 {target_id}/{name}：stdio 缺少 command"]
    if transport in ("http", "sse") and not url:
        return None, [f"跳过 {target_id}/{name}：{transport} 缺少 url"]

    if isinstance(raw.get("env"), dict):
        raw_env = raw["env"]
    elif isinstance(raw.get("environment"), dict):
        raw_env = raw["environment"]
    else:
        raw_env = {}
    raw_hdr = raw.get("http_headers") if isinstance(raw.get("http_headers"), dict) else (
        raw.get("headers") if isinstance(raw.get("headers"), dict) else {}
    )
    env_clean, env_warns = sanitize_imported_env(raw_env, kind="env", server_name=name)
    hdr_clean, hdr_warns = sanitize_imported_env(raw_hdr, kind="headers", server_name=name)
    warnings.extend(env_warns)
    warnings.extend(hdr_warns)

    if "disabled" in raw:
        enabled = not bool(raw.get("disabled"))
    elif "enabled" in raw:
        enabled = bool(raw.get("enabled"))
    else:
        enabled = True
    spec = McpServerSpec(
        name=name,
        transport=transport,
        command=command,
        args=args,
        url=url,
        env=env_clean,
        headers=hdr_clean,
        enabled=enabled,
        targets=[],
        profiles=["default"],
        read_only=False,
        description=str(raw.get("description") or f"从 {target_id} 导入"),
    )
    return spec, warnings


def _copy_skill_tree(src: Path, dst: Path) -> None:
    """Copy a skill directory (resolving junctions) without copying managed meta files."""
    if dst.exists():
        shutil.rmtree(dst)
    src_real = Path(os.path.realpath(src))

    def _ignore(_cur: str, names: list[str]) -> list[str]:
        return [n for n in names if n == HUB_MANAGED_META_FILE]

    shutil.copytree(src_real, dst, ignore=_ignore)


def run_discover(
    paths: AppPaths,
    *,
    targets: Sequence[str] | None = None,
    kind: str | None = None,
    do_import: bool = False,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, Any]:
    """Scan local CLI targets for MCP/Skills/Rules; optionally import missing items into Hub."""
    selected_targets = list(targets) if targets else list(HUB_TARGETS)
    adapters = list_target_adapters(selected_targets)

    discover_results = [ad.discover(paths) for ad in adapters]
    summary_matrix = []
    for dr in discover_results:
        mcp = dr["mcp"]
        sk = dr["skills"]
        ru = dr["rules"]
        summary_matrix.append({
            "target": dr["target"],
            "display_name": dr["display_name"],
            "mcp_status": (
                "unsupported" if not mcp["supported"]
                else ("error" if mcp.get("error") else ("present" if mcp["exists"] else "missing"))
            ),
            "mcp_path": mcp["path"],
            "mcp_key": mcp["key_path"],
            "mcp_count": mcp.get("server_count", 0),
            "skills_status": (
                "unsupported" if not sk["supported"]
                else ("present" if sk["exists"] else "missing")
            ),
            "skills_path": sk["path"],
            "skills_count": len(sk.get("skills") or []),
            "skills_ignored": sk.get("ignored_count", 0),
            "rules_status": (
                "unsupported" if not ru["supported"]
                else ("present" if ru["exists"] else "missing")
            ),
            "rules_path": ru["path"],
            "rules_has_hub_block": bool(ru.get("has_hub_block", False)),
        })

    import_report: dict[str, Any] | None = None
    warnings: list[str] = []

    if do_import:
        applied = bool(yes and not dry_run)
        existing_mcps = {s.name: s for s in load_mcp_servers(paths)}
        existing_skills = set()
        if paths.hub_skills_dir.exists():
            existing_skills = {
                p.name for p in paths.hub_skills_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
            }

        planned_mcps: list[McpServerSpec] = []
        skipped_mcps: list[str] = []
        planned_skills: list[dict[str, str]] = []
        skipped_skills: list[str] = []

        if kind in (None, "mcp"):
            for ad in adapters:
                if not ad.capability.supports_mcp:
                    continue
                raw_srvs, err = ad.read_mcp_raw(paths)
                if err:
                    warnings.append(f"读取 {ad.capability.id} MCP 失败，已跳过: {err}")
                    continue
                for sname, sdef in sorted(raw_srvs.items()):
                    if sname in existing_mcps or any(p.name == sname for p in planned_mcps):
                        skipped_mcps.append(f"{ad.capability.id}:{sname}")
                        continue
                    spec, conv_warns = _raw_to_mcp_spec(sname, sdef, ad.capability.id)
                    warnings.extend(conv_warns)
                    if spec is None:
                        continue
                    planned_mcps.append(spec)

        if kind in (None, "skills"):
            seen_skill_names = set(existing_skills)
            for dr in discover_results:
                sk = dr["skills"]
                if not sk["supported"] or not sk["exists"]:
                    continue
                tid = dr["target"]
                for item in sk.get("skills") or []:
                    sname = item["name"]
                    if not item.get("has_skill_md"):
                        continue
                    if sname in seen_skill_names:
                        skipped_skills.append(f"{tid}:{sname}")
                        continue
                    src = Path(item["realpath"] or item["path"]) if item.get("is_link") else Path(item["path"])
                    if not (src / "SKILL.md").is_file():
                        warnings.append(f"跳过 {tid}/{sname}：实体目录缺少 SKILL.md")
                        continue
                    planned_skills.append({"name": sname, "source": str(src), "target": tid})
                    seen_skill_names.add(sname)

        imported_mcps: list[str] = []
        imported_skills: list[str] = []
        if applied:
            init_hub(paths)
            manifest = load_manifest(paths)
            if planned_mcps:
                all_mcps = list(existing_mcps.values()) + planned_mcps
                save_mcp_servers(paths, all_mcps)
                managed_mcps = set(manifest["managed"]["mcp_servers"])
                for s in planned_mcps:
                    managed_mcps.add(s.name)
                    imported_mcps.append(s.name)
                manifest["managed"]["mcp_servers"] = sorted(managed_mcps)

            if planned_skills:
                managed_skills = set(manifest["managed"]["skills"])
                for item in planned_skills:
                    sname = item["name"]
                    src = Path(item["source"])
                    dst = paths.hub_skills_dir / sname
                    _copy_skill_tree(src, dst)
                    chk = check_skill(dst, manifest=manifest)
                    if not chk.valid:
                        warnings.append(f"已导入 Skill '{sname}'，但存在规范提示: {'；'.join(chk.issues)}")
                    managed_skills.add(sname)
                    manifest["skills"].setdefault(sname, {"enabled": True, "targets": []})
                    imported_skills.append(sname)
                manifest["managed"]["skills"] = sorted(managed_skills)

            save_manifest(paths, manifest)

        import_report = {
            "applied": applied,
            "planned_mcps": [s.to_dict() for s in planned_mcps],
            "imported_mcps": imported_mcps,
            "skipped_mcps": skipped_mcps,
            "planned_skills": planned_skills,
            "imported_skills": imported_skills,
            "skipped_skills": skipped_skills,
            "message": (
                f"已收纳 {len(imported_mcps)} 个 MCP 与 {len(imported_skills)} 个 Skill 到 Hub 事实源"
                if applied
                else f"预览将收纳 {len(planned_mcps)} 个 MCP 与 {len(planned_skills)} 个 Skill（未写入）；确认请加 --yes"
            ),
        }

    return {
        "ok": True,
        "hub_initialized": paths.hub_manifest_path.exists(),
        "hub_dir": str(paths.hub_dir),
        "matrix": summary_matrix,
        "targets": discover_results,
        "import": import_report,
        "warnings": warnings,
        "message": (import_report["message"] if import_report else f"已完成 {len(discover_results)} 个目标端只读扫描"),
    }
