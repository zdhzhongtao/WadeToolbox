"""Base target adapter and surgical JSON/TOML/Markdown/Skills merge helpers."""

from __future__ import annotations

import copy
import json
import os
import re
import tomllib
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ...paths import AppPaths
from ...toml_edit import remove_toml_table, set_toml_keys
from ..models import (
    HUB_MANAGED_META_FILE,
    HUB_MARKER_END,
    HUB_MARKER_START,
    FileSyncPlan,
    HubError,
    McpServerSpec,
    TargetCapability,
)
from ..store import hash_skill_dir

_INDENT_RE = re.compile(r"\n([ \t]+)\"")


def _detect_json_format(text: str) -> tuple[bool, str, int | str, bool]:
    has_bom = text.startswith("\ufeff")
    body = text[1:] if has_bom else text
    nl = "\r\n" if "\r\n" in body else "\n"
    trailing_nl = body.endswith(("\n", "\r\n"))
    m = _INDENT_RE.search(body.replace("\r\n", "\n"))
    if m:
        ws = m.group(1)
        indent: int | str = "\t" if "\t" in ws else len(ws)
    else:
        indent = 2
    return has_bom, nl, indent, trailing_nl


def _dump_json_like(obj: Mapping[str, Any], has_bom: bool, nl: str, indent: int | str, trailing_nl: bool) -> bytes:
    rendered = json.dumps(obj, ensure_ascii=False, indent=indent)
    if nl == "\r\n":
        rendered = rendered.replace("\n", "\r\n")
    if trailing_nl:
        rendered += nl
    if has_bom:
        rendered = "\ufeff" + rendered
    return rendered.encode("utf-8")


def _is_junction_or_symlink(path: Path) -> tuple[bool, str]:
    is_junc = False
    is_sym = False
    try:
        is_junc = bool(getattr(os.path, "isjunction", lambda _p: False)(path))
    except OSError:
        is_junc = False
    try:
        is_sym = path.is_symlink()
    except OSError:
        is_sym = False
    if is_junc:
        return True, "junction"
    if is_sym:
        return True, "symlink"
    return False, ""


def _read_managed_meta(skill_dir: Path) -> dict[str, Any] | None:
    meta_path = skill_dir / HUB_MANAGED_META_FILE
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def scan_skills_dir(skills_dir: Path | None, *, compute_hashes: bool = True) -> dict[str, Any]:
    """Scan a target CLI skills directory, ignoring dotfiles, non-dirs, and dirs without SKILL.md."""
    if skills_dir is None:
        return {"supported": False, "exists": False, "path": "", "skills": [], "ignored": []}
    if not skills_dir.exists():
        return {"supported": True, "exists": False, "path": str(skills_dir), "skills": [], "ignored": []}
    if not skills_dir.is_dir():
        return {"supported": True, "exists": False, "path": str(skills_dir), "skills": [], "ignored": []}

    skills: list[dict[str, Any]] = []
    ignored: list[str] = []
    for child in sorted(skills_dir.iterdir()):
        is_link, link_kind = _is_junction_or_symlink(child)
        if child.name.startswith("."):
            ignored.append(child.name)
            continue
        if not child.is_dir() and not is_link:
            ignored.append(child.name)
            continue
        has_skill_md = False
        try:
            has_skill_md = (child / "SKILL.md").is_file()
        except OSError:
            has_skill_md = False
        if not has_skill_md and not is_link:
            ignored.append(child.name)
            continue
        target_real = ""
        if is_link:
            try:
                target_real = os.path.realpath(child)
            except OSError:
                target_real = ""
        meta = _read_managed_meta(child) if (not is_link and child.is_dir()) else None
        content_hash = ""
        file_count = 0
        if compute_hashes and has_skill_md and not is_link:
            content_hash, file_count = hash_skill_dir(child)
        drifted_local = False
        if compute_hashes and meta and content_hash:
            recorded = str(meta.get("content_hash") or "")
            if recorded and recorded != content_hash:
                drifted_local = True
        skills.append({
            "name": child.name,
            "path": str(child),
            "has_skill_md": has_skill_md,
            "is_link": is_link,
            "link_kind": link_kind,
            "realpath": target_real,
            "managed_mirror": bool(meta),
            "managed_meta": meta,
            "content_hash": content_hash,
            "file_count": file_count,
            "local_drifted": drifted_local,
        })
    return {
        "supported": True,
        "exists": True,
        "path": str(skills_dir),
        "skills": skills,
        "ignored": ignored,
        "ignored_count": len(ignored),
    }


def plan_json_mcp_merge(
    *,
    target: str,
    path: Path,
    desired_servers: Sequence[McpServerSpec],
    managed_names: set[str],
    formatter: Callable[[McpServerSpec], dict[str, Any]],
    key_name: str = "mcpServers",
) -> FileSyncPlan:
    """Safely merge only managed server names under `key_name` in an existing JSON file."""
    if not path.exists():
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="missing",
            summary=f"目标文件不存在（不凭空创建）: {path}",
        )
    try:
        orig_bytes = path.read_bytes()
        orig_text = orig_bytes.decode("utf-8")
        has_bom, nl, indent, trailing_nl = _detect_json_format(orig_text)
        body = orig_text[1:] if has_bom else orig_text
        orig_obj = json.loads(body)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="error",
            error=f"读取/解析 JSON 失败: {exc}",
            summary=f"无法解析 {path}",
        )
    if not isinstance(orig_obj, dict):
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="error",
            error=f"{path} 顶层必须是 JSON 对象",
            summary="顶层格式非法",
        )

    orig_servers = orig_obj.get(key_name)
    if orig_servers is None:
        orig_servers = {}
    elif not isinstance(orig_servers, dict):
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="error",
            error=f"{path} 的 '{key_name}' 键必须是 JSON 对象",
            summary=f"{key_name} 格式非法",
        )

    desired_map = {srv.name: formatter(srv) for srv in desired_servers}
    unmanaged_names = sorted(k for k in orig_servers.keys() if k not in managed_names)
    managed_present = sorted(set(desired_map.keys()) | (set(orig_servers.keys()) & managed_names))

    # Build merged mcpServers preserving existing key order for untouched entries
    new_servers: dict[str, Any] = {}
    for k, v in orig_servers.items():
        if k in managed_names:
            if k in desired_map:
                new_servers[k] = desired_map[k]
            # else: managed server removed/disabled -> drop from target
        else:
            new_servers[k] = copy.deepcopy(v)
    for k, v in desired_map.items():
        if k not in new_servers:
            new_servers[k] = v

    # Preserve top-level key order
    new_obj: dict[str, Any] = {}
    has_key = key_name in orig_obj
    for k, v in orig_obj.items():
        if k == key_name:
            new_obj[k] = new_servers
        else:
            new_obj[k] = copy.deepcopy(v)
    if not has_key and (new_servers or key_name in orig_obj):
        new_obj[key_name] = new_servers

    if new_servers == orig_servers and (has_key or not new_servers):
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="unchanged",
            original_bytes=orig_bytes,
            new_bytes=orig_bytes,
            managed_items=sorted(desired_map.keys()),
            unmanaged_items=unmanaged_names,
            summary=f"已同步（受管 {len(desired_map)}，非托管保留 {len(unmanaged_names)}）",
        )

    new_bytes = _dump_json_like(new_obj, has_bom, nl, indent, trailing_nl)
    orig_other_top = {k: copy.deepcopy(v) for k, v in orig_obj.items() if k != key_name}
    orig_unmanaged_servers = {k: copy.deepcopy(v) for k, v in orig_servers.items() if k not in managed_names}
    expected_removed = sorted(k for k in orig_servers.keys() if k in managed_names and k not in desired_map)

    def verify_fn(rb: bytes) -> list[str]:
        errs: list[str] = []
        try:
            rb_text = rb.decode("utf-8-sig")
            parsed = json.loads(rb_text)
        except Exception as exc:
            return [f"回读 JSON 解析失败: {exc}"]
        if not isinstance(parsed, dict):
            return ["回读 JSON 顶层不是对象"]
        rb_other_top = {k: v for k, v in parsed.items() if k != key_name}
        if rb_other_top != orig_other_top:
            errs.append("回读校验失败：非托管顶层配置键发生意外变更")
        rb_servers = parsed.get(key_name)
        if not isinstance(rb_servers, dict):
            return errs + [f"回读校验失败：'{key_name}' 缺失或不是对象"]
        for name, expected_val in desired_map.items():
            if rb_servers.get(name) != expected_val:
                errs.append(f"回读校验失败：受管 MCP '{name}' 内容不一致")
        for rem in expected_removed:
            if rem in rb_servers:
                errs.append(f"回读校验失败：已移除受管 MCP '{rem}' 仍残留")
        rb_unmanaged = {k: v for k, v in rb_servers.items() if k not in managed_names}
        if rb_unmanaged != orig_unmanaged_servers:
            errs.append("回读校验失败：非托管 MCP 条目发生意外变更")
        return errs

    return FileSyncPlan(
        target=target,
        kind="mcp",
        path=path,
        status="ready",
        original_bytes=orig_bytes,
        new_bytes=new_bytes,
        managed_items=managed_present,
        unmanaged_items=unmanaged_names,
        summary=f"待同步 MCP（受管 {len(desired_map)}，待删 {len(expected_removed)}，保留非托管 {len(unmanaged_names)}）",
        verify_fn=verify_fn,
    )


def _format_toml_mcp_parts(srv: McpServerSpec) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    """Build (main_table_keys, env_table, http_headers_table) for Codex `[mcp_servers.<name>]`."""
    main: dict[str, Any] = {}
    if srv.transport == "stdio":
        main["command"] = srv.command
        main["args"] = list(srv.args)
    else:
        main["url"] = srv.url
    env_map = dict(srv.env) if srv.env else {}
    headers_map = dict(srv.headers) if srv.headers else {}
    return main, env_map, headers_map


def plan_toml_mcp_merge(
    *,
    target: str,
    path: Path,
    desired_servers: Sequence[McpServerSpec],
    managed_names: set[str],
    table_root: str = "mcp_servers",
) -> FileSyncPlan:
    """Safely merge only managed `[mcp_servers.<name>]` tables in a TOML config, preserving comments."""
    if not path.exists():
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="missing",
            summary=f"目标文件不存在（不凭空创建）: {path}",
        )
    try:
        orig_bytes = path.read_bytes()
        orig_text = orig_bytes.decode("utf-8")
        orig_body = orig_text[1:] if orig_text.startswith("\ufeff") else orig_text
        orig_data = tomllib.loads(orig_body) if orig_body.strip() else {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="error",
            error=f"读取/解析 TOML 失败: {exc}",
            summary=f"无法解析 {path}",
        )

    orig_servers = orig_data.get(table_root) if isinstance(orig_data.get(table_root), dict) else {}
    unmanaged_names = sorted(k for k in orig_servers.keys() if k not in managed_names)
    desired_parts: dict[str, tuple[dict[str, Any], dict[str, str], dict[str, str]]] = {
        srv.name: _format_toml_mcp_parts(srv) for srv in desired_servers
    }
    to_remove = sorted(k for k in orig_servers.keys() if k in managed_names and k not in desired_parts)

    # Compute expected parsed shape for each desired server
    expected_parsed: dict[str, dict[str, Any]] = {}
    for name, (main, env_map, hdr_map) in desired_parts.items():
        tbl = dict(main)
        if env_map:
            tbl["env"] = dict(env_map)
        if hdr_map:
            tbl["http_headers"] = dict(hdr_map)
        expected_parsed[name] = tbl

    # Check if already semantically identical
    already_same = True
    for name, exp in expected_parsed.items():
        if orig_servers.get(name) != exp:
            already_same = False
            break
    if already_same and not to_remove:
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="unchanged",
            original_bytes=orig_bytes,
            new_bytes=orig_bytes,
            managed_items=sorted(desired_parts.keys()),
            unmanaged_items=unmanaged_names,
            summary=f"已同步（受管 {len(desired_parts)}，非托管保留 {len(unmanaged_names)}）",
        )

    try:
        updated_text = orig_text
        for name, (main, env_map, hdr_map) in sorted(desired_parts.items()):
            remove_keys: list[str] = ["env", "http_headers"]
            if "url" in main:
                remove_keys.extend(["command", "args"])
            else:
                remove_keys.append("url")
            # Clear stale inline env/http_headers and opposite transport keys before setting subtables
            updated_text = set_toml_keys(updated_text, (table_root, name), main, remove_keys=remove_keys)
            # Always clean subtables first when empty or replaced
            if env_map:
                # Replace subtable keys completely
                existing_env = (orig_servers.get(name) or {}).get("env") if isinstance(orig_servers.get(name), dict) else {}
                stale_env = [k for k in (existing_env or {}).keys() if k not in env_map]
                updated_text = set_toml_keys(updated_text, (table_root, name, "env"), env_map, remove_keys=stale_env)
            else:
                updated_text = remove_toml_table(updated_text, (table_root, name, "env"))
            if hdr_map:
                existing_hdr = (orig_servers.get(name) or {}).get("http_headers") if isinstance(orig_servers.get(name), dict) else {}
                stale_hdr = [k for k in (existing_hdr or {}).keys() if k not in hdr_map]
                updated_text = set_toml_keys(updated_text, (table_root, name, "http_headers"), hdr_map, remove_keys=stale_hdr)
            else:
                updated_text = remove_toml_table(updated_text, (table_root, name, "http_headers"))

        for rem in to_remove:
            updated_text = remove_toml_table(updated_text, (table_root, rem, "env"))
            updated_text = remove_toml_table(updated_text, (table_root, rem, "http_headers"))
            updated_text = remove_toml_table(updated_text, (table_root, rem))
    except Exception as exc:
        return FileSyncPlan(
            target=target,
            kind="mcp",
            path=path,
            status="error",
            error=f"编辑 TOML 失败: {exc}",
            summary="TOML 局部合并失败",
        )

    new_bytes = updated_text.encode("utf-8")
    orig_other_top = {k: copy.deepcopy(v) for k, v in orig_data.items() if k != table_root}
    orig_unmanaged_servers = {k: copy.deepcopy(v) for k, v in orig_servers.items() if k not in managed_names}

    def verify_fn(rb: bytes) -> list[str]:
        errs: list[str] = []
        try:
            rb_text = rb.decode("utf-8-sig")
            parsed = tomllib.loads(rb_text) if rb_text.strip() else {}
        except Exception as exc:
            return [f"回读 TOML 解析失败: {exc}"]
        rb_other_top = {k: v for k, v in parsed.items() if k != table_root}
        if rb_other_top != orig_other_top:
            errs.append("回读校验失败：非托管 TOML 配置表发生意外变更")
        rb_servers = parsed.get(table_root) if isinstance(parsed.get(table_root), dict) else {}
        for name, exp in expected_parsed.items():
            if rb_servers.get(name) != exp:
                errs.append(f"回读校验失败：受管 TOML MCP '{name}' 内容不一致")
        for rem in to_remove:
            if rem in rb_servers:
                errs.append(f"回读校验失败：已移除受管 TOML MCP '{rem}' 仍残留")
        rb_unmanaged = {k: v for k, v in rb_servers.items() if k not in managed_names}
        if rb_unmanaged != orig_unmanaged_servers:
            errs.append("回读校验失败：非托管 TOML MCP 表发生意外变更")
        return errs

    return FileSyncPlan(
        target=target,
        kind="mcp",
        path=path,
        status="ready",
        original_bytes=orig_bytes,
        new_bytes=new_bytes,
        managed_items=sorted(set(desired_parts.keys()) | set(to_remove)),
        unmanaged_items=unmanaged_names,
        summary=f"待同步 MCP（受管 {len(desired_parts)}，待删 {len(to_remove)}，保留非托管 {len(unmanaged_names)}）",
        verify_fn=verify_fn,
    )


def plan_rules_merge(
    *,
    target: str,
    path: Path,
    wrapped_block: str,
    has_content: bool,
) -> FileSyncPlan:
    """Safely insert/update/remove only the managed block between start/end HTML comment markers."""
    if not path.exists():
        return FileSyncPlan(
            target=target,
            kind="rules",
            path=path,
            status="missing",
            summary=f"目标规则文件不存在（不凭空创建）: {path}",
        )
    try:
        orig_bytes = path.read_bytes()
        orig_text = orig_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return FileSyncPlan(
            target=target,
            kind="rules",
            path=path,
            status="error",
            error=f"读取规则文件失败: {exc}",
            summary=f"无法读取 {path}",
        )

    has_bom = orig_text.startswith("\ufeff")
    body = orig_text[1:] if has_bom else orig_text
    nl = "\r\n" if "\r\n" in body else "\n"

    start_pos = body.find(HUB_MARKER_START)
    end_pos = body.find(HUB_MARKER_END)
    has_start = start_pos >= 0
    has_end = end_pos >= 0

    if has_start != has_end:
        raise HubError(f"规则文件 {path} 的受托管区块标记不成对（缺少起止标记之一），已拒绝修改")
    if has_start and has_end:
        if end_pos < start_pos:
            raise HubError(f"规则文件 {path} 的受托管区块标记顺序倒置，已拒绝修改")
        if body.find(HUB_MARKER_START, start_pos + 1) >= 0 or body.find(HUB_MARKER_END, end_pos + 1) >= 0:
            raise HubError(f"规则文件 {path} 存在重复的受托管区块标记，已拒绝修改")

    norm_block = wrapped_block.replace("\r\n", "\n").replace("\n", nl)

    if has_start and has_end:
        after_start = end_pos + len(HUB_MARKER_END)
        prefix = body[:start_pos]
        suffix = body[after_start:]
        if not has_content:
            return FileSyncPlan(
                target=target,
                kind="rules",
                path=path,
                status="unchanged",
                original_bytes=orig_bytes,
                new_bytes=orig_bytes,
                summary="Hub 规则片段为空，保留现有受托管区块不变",
            )
        new_body = prefix + norm_block + suffix
        new_text = ("\ufeff" if has_bom else "") + new_body
        if new_text == orig_text:
            return FileSyncPlan(
                target=target,
                kind="rules",
                path=path,
                status="unchanged",
                original_bytes=orig_bytes,
                new_bytes=orig_bytes,
                summary="受托管规则区块已同步",
            )
        new_bytes = new_text.encode("utf-8")
        exp_prefix = prefix
        exp_suffix = suffix
    else:
        if not has_content:
            return FileSyncPlan(
                target=target,
                kind="rules",
                path=path,
                status="unchanged",
                original_bytes=orig_bytes,
                new_bytes=orig_bytes,
                summary="Hub 规则片段为空，无需写入受托管区块",
            )
        if not body:
            exp_prefix = ""
            exp_suffix = nl
        elif body.endswith(nl + nl):
            exp_prefix = body
            exp_suffix = nl
        elif body.endswith(nl):
            exp_prefix = body + nl
            exp_suffix = nl
        else:
            exp_prefix = body + nl + nl
            exp_suffix = nl
        new_body = exp_prefix + norm_block + exp_suffix
        new_text = ("\ufeff" if has_bom else "") + new_body
        new_bytes = new_text.encode("utf-8")

    def verify_fn(rb: bytes) -> list[str]:
        errs: list[str] = []
        try:
            rb_text = rb.decode("utf-8")
        except UnicodeDecodeError as exc:
            return [f"回读规则文件解码失败: {exc}"]
        rb_body = rb_text[1:] if rb_text.startswith("\ufeff") else rb_text
        s_idx = rb_body.find(HUB_MARKER_START)
        e_idx = rb_body.find(HUB_MARKER_END)
        if s_idx < 0 or e_idx < 0 or e_idx < s_idx:
            return ["回读校验失败：受托管区块标记缺失或顺序错误"]
        got_prefix = rb_body[:s_idx]
        got_suffix = rb_body[e_idx + len(HUB_MARKER_END) :]
        if got_prefix != exp_prefix or got_suffix != exp_suffix:
            errs.append("回读校验失败：受托管区块外的手写内容发生意外变更")
        return errs

    return FileSyncPlan(
        target=target,
        kind="rules",
        path=path,
        status="ready",
        original_bytes=orig_bytes,
        new_bytes=new_bytes,
        managed_items=["aicli:hub"],
        summary="待更新受托管规则区块（区块外手写内容保持不变）",
        verify_fn=verify_fn,
    )


class HubTargetAdapter:
    """Base adapter describing one Agent CLI target for AgentConfigHub."""

    capability: TargetCapability

    def mcp_path(self, paths: AppPaths) -> Path | None:
        return None

    def skills_dir(self, paths: AppPaths) -> Path | None:
        return None

    def rules_path(self, paths: AppPaths) -> Path | None:
        return None

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        raise NotImplementedError

    def read_mcp_raw(self, paths: AppPaths) -> tuple[dict[str, Any], str | None]:
        """Return (server_name -> raw_dict, error_or_none)."""
        p = self.mcp_path(paths)
        if p is None or not p.exists():
            return {}, None
        try:
            text = p.read_text(encoding="utf-8-sig")
            if self.capability.mcp_format == "json":
                obj = json.loads(text)
                if not isinstance(obj, dict):
                    return {}, "顶层不是 JSON 对象"
                srvs = obj.get(self.capability.mcp_key_path)
                if srvs is None:
                    return {}, None
                if not isinstance(srvs, dict):
                    return {}, f"{self.capability.mcp_key_path} 不是对象"
                return {str(k): v for k, v in srvs.items() if isinstance(v, dict)}, None
            if self.capability.mcp_format == "toml":
                obj = tomllib.loads(text) if text.strip() else {}
                srvs = obj.get(self.capability.mcp_key_path)
                if srvs is None:
                    return {}, None
                if not isinstance(srvs, dict):
                    return {}, f"{self.capability.mcp_key_path} 不是表"
                return {str(k): v for k, v in srvs.items() if isinstance(v, dict)}, None
        except Exception as exc:
            return {}, str(exc)
        return {}, None

    def discover(self, paths: AppPaths) -> dict[str, Any]:
        mcp_p = self.mcp_path(paths)
        mcp_info: dict[str, Any]
        if not self.capability.supports_mcp or mcp_p is None:
            mcp_info = {"supported": False, "exists": False, "path": "", "key_path": "", "servers": [], "error": None}
        else:
            raw_srvs, err = self.read_mcp_raw(paths)
            server_summaries = []
            for sname, sdef in sorted(raw_srvs.items()):
                transport = str(
                    sdef.get("transport")
                    or sdef.get("type")
                    or ("http" if sdef.get("url") and not sdef.get("command") else "stdio")
                )
                env_dict = sdef.get("env") if isinstance(sdef.get("env"), dict) else {}
                hdr_key = "http_headers" if self.capability.mcp_format == "toml" else "headers"
                hdr_dict = sdef.get(hdr_key) if isinstance(sdef.get(hdr_key), dict) else {}
                server_summaries.append({
                    "name": sname,
                    "transport": transport,
                    "env_keys": sorted(str(k) for k in env_dict.keys()),
                    "header_keys": sorted(str(k) for k in hdr_dict.keys()),
                    "disabled": bool(sdef.get("disabled", False)),
                })
            mcp_info = {
                "supported": True,
                "exists": mcp_p.exists(),
                "path": str(mcp_p),
                "format": self.capability.mcp_format,
                "key_path": self.capability.mcp_key_path,
                "server_count": len(server_summaries),
                "servers": server_summaries,
                "error": err,
            }

        skills_info = scan_skills_dir(self.skills_dir(paths) if self.capability.supports_skills else None)

        rules_p = self.rules_path(paths)
        if not self.capability.supports_rules or rules_p is None:
            rules_info = {"supported": False, "exists": False, "path": "", "has_hub_block": False, "size": 0}
        elif not rules_p.exists():
            rules_info = {"supported": True, "exists": False, "path": str(rules_p), "has_hub_block": False, "size": 0}
        else:
            try:
                txt = rules_p.read_text(encoding="utf-8-sig", errors="replace")
                has_block = HUB_MARKER_START in txt and HUB_MARKER_END in txt
                size = rules_p.stat().st_size
                err = None
            except OSError as exc:
                has_block = False
                size = 0
                err = str(exc)
            rules_info = {
                "supported": True,
                "exists": True,
                "path": str(rules_p),
                "has_hub_block": has_block,
                "size": size,
                "error": err,
            }

        return {
            "target": self.capability.id,
            "display_name": self.capability.display_name,
            "capabilities": self.capability.to_dict(),
            "mcp": mcp_info,
            "skills": skills_info,
            "rules": rules_info,
        }

    def plan_mcp(
        self,
        paths: AppPaths,
        desired_servers: Sequence[McpServerSpec],
        managed_names: set[str],
    ) -> FileSyncPlan:
        p = self.mcp_path(paths)
        if not self.capability.supports_mcp or p is None:
            return FileSyncPlan(
                target=self.capability.id,
                kind="mcp",
                path=p or Path(""),
                status="unsupported",
                summary=self.capability.notes or "该目标暂不支持 MCP 同步",
            )
        if self.capability.mcp_format == "toml":
            return plan_toml_mcp_merge(
                target=self.capability.id,
                path=p,
                desired_servers=desired_servers,
                managed_names=managed_names,
                table_root=self.capability.mcp_key_path,
            )
        return plan_json_mcp_merge(
            target=self.capability.id,
            path=p,
            desired_servers=desired_servers,
            managed_names=managed_names,
            formatter=self.format_mcp_entry,
            key_name=self.capability.mcp_key_path,
        )

    def plan_rules(self, paths: AppPaths, wrapped_block: str, has_content: bool) -> FileSyncPlan:
        p = self.rules_path(paths)
        if not self.capability.supports_rules or p is None:
            return FileSyncPlan(
                target=self.capability.id,
                kind="rules",
                path=p or Path(""),
                status="unsupported",
                summary=self.capability.notes or "该目标暂不支持 Rules 同步",
            )
        return plan_rules_merge(
            target=self.capability.id,
            path=p,
            wrapped_block=wrapped_block,
            has_content=has_content,
        )
