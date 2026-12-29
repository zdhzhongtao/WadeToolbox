"""DeepSeek Harness (`dsh`) Hub adapter (`cordis.patch.yml` `@deepseek-ai/dsh-mcp-client` entries)."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Sequence

from ...paths import AppPaths
from ...yaml_edit import YamlRaw, dump_yaml, extract_header_comments, parse_yaml
from ..models import FileSyncPlan, McpServerSpec, TargetCapability
from .base import HubTargetAdapter

_MCP_PLUGIN_NAME = "@deepseek-ai/dsh-mcp-client"
_ENV_PLACEHOLDER_RE = re.compile(r"^\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")
_JS_PROCESS_ENV_RE = re.compile(r"^!!js\s+process\.env\.([A-Za-z_][A-Za-z0-9_]*)$")


def _to_dsh_env_val(val: Any) -> Any:
    s = str(val).strip()
    m = _ENV_PLACEHOLDER_RE.match(s)
    if m:
        return YamlRaw(f"!!js process.env.{m.group(1)}")
    return val


def _from_dsh_env_val(val: Any) -> str:
    raw = val.text.strip() if isinstance(val, YamlRaw) else str(val).strip()
    m = _JS_PROCESS_ENV_RE.match(raw)
    if m:
        return f"${{env:{m.group(1)}}}"
    return raw


def _mcp_server_name_of(entry: dict[str, Any]) -> str:
    cfg = entry.get("config") if isinstance(entry.get("config"), dict) else {}
    sname = str(cfg.get("serverName") or "").strip()
    if sname:
        return sname
    eid = str(entry.get("id") or "").strip()
    if eid.startswith("mcp-"):
        return eid[4:]
    return eid


def _is_dsh_mcp_entry(entry: Any) -> bool:
    return isinstance(entry, dict) and str(entry.get("name") or "").strip() == _MCP_PLUGIN_NAME


class DshAdapter(HubTargetAdapter):
    capability = TargetCapability(
        id="dsh",
        display_name="DeepSeek Harness",
        supports_mcp=True,
        mcp_format="yaml",
        mcp_key_path="mcp-*",
        supports_skills=False,
        supports_rules=False,
        notes="MCP 写入 ~/.dsh/profiles/desktop/cordis.patch.yml（@deepseek-ai/dsh-mcp-client 插件条目，保留模型与 UI 配置）",
    )

    def mcp_path(self, paths: AppPaths) -> Path:
        return paths.dsh_config

    def format_mcp_entry(self, spec: McpServerSpec) -> dict[str, Any]:
        if spec.transport == "stdio":
            cfg: dict[str, Any] = {
                "serverName": spec.name,
                "transport": "stdio",
                "command": spec.command,
                "args": list(spec.args),
            }
            if spec.env:
                cfg["env"] = {k: _to_dsh_env_val(v) for k, v in spec.env.items()}
        else:
            cfg = {
                "serverName": spec.name,
                "transport": "streamable-http" if spec.transport == "http" else spec.transport,
                "url": spec.url,
            }
            if spec.headers:
                cfg["headers"] = {k: _to_dsh_env_val(v) for k, v in spec.headers.items()}
        return {
            "id": f"mcp-{spec.name}",
            "name": _MCP_PLUGIN_NAME,
            "config": cfg,
        }

    def read_mcp_raw(self, paths: AppPaths) -> tuple[dict[str, Any], str | None]:
        p = self.mcp_path(paths)
        if not p.exists():
            return {}, None
        try:
            text = p.read_text(encoding="utf-8-sig")
            obj = parse_yaml(text) if text.strip() else []
        except Exception as exc:
            return {}, str(exc)
        if obj is None:
            return {}, None
        if not isinstance(obj, list):
            return {}, "cordis.patch.yml 根节点不是 YAML 数组"

        servers: dict[str, Any] = {}
        for entry in obj:
            if not _is_dsh_mcp_entry(entry):
                continue
            cfg = entry.get("config") if isinstance(entry.get("config"), dict) else {}
            sname = _mcp_server_name_of(entry)
            if not sname:
                continue
            norm_cfg: dict[str, Any] = {}
            raw_t = str(cfg.get("transport") or "").strip().lower()
            if raw_t == "streamable-http":
                norm_cfg["transport"] = "http"
            elif raw_t:
                norm_cfg["transport"] = raw_t
            if cfg.get("command") is not None:
                norm_cfg["command"] = cfg["command"]
            if isinstance(cfg.get("args"), list):
                norm_cfg["args"] = list(cfg["args"])
            if cfg.get("url") is not None:
                norm_cfg["url"] = cfg["url"]
            if isinstance(cfg.get("env"), dict):
                norm_cfg["env"] = {str(k): _from_dsh_env_val(v) for k, v in cfg["env"].items()}
            if isinstance(cfg.get("headers"), dict):
                norm_cfg["headers"] = {str(k): _from_dsh_env_val(v) for k, v in cfg["headers"].items()}
            if "disabled" in entry:
                norm_cfg["disabled"] = bool(entry.get("disabled"))
            elif "disabled" in cfg:
                norm_cfg["disabled"] = bool(cfg.get("disabled"))
            servers[sname] = norm_cfg
        return servers, None

    def plan_mcp(
        self,
        paths: AppPaths,
        desired_servers: Sequence[McpServerSpec],
        managed_names: set[str],
    ) -> FileSyncPlan:
        path = self.mcp_path(paths)
        if not path.exists():
            return FileSyncPlan(
                target=self.capability.id,
                kind="mcp",
                path=path,
                status="missing",
                summary=f"目标文件不存在（不凭空创建）: {path}",
            )
        try:
            orig_bytes = path.read_bytes()
            has_bom = orig_bytes.startswith(b"\xef\xbb\xbf")
            orig_text = orig_bytes.decode("utf-8")
            nl = "\r\n" if "\r\n" in orig_text else "\n"
            header_comments = extract_header_comments(orig_text)
            body = orig_text[1:] if has_bom else orig_text
            orig_obj = parse_yaml(body) if body.strip() else []
        except Exception as exc:
            return FileSyncPlan(
                target=self.capability.id,
                kind="mcp",
                path=path,
                status="error",
                error=f"读取/解析 YAML 失败: {exc}",
                summary=f"无法解析 {path}",
            )
        if orig_obj is None:
            orig_obj = []
        if not isinstance(orig_obj, list):
            return FileSyncPlan(
                target=self.capability.id,
                kind="mcp",
                path=path,
                status="error",
                error=f"{path} 根节点必须是 YAML 数组",
                summary="顶层格式非法",
            )

        desired_map = {srv.name: self.format_mcp_entry(srv) for srv in desired_servers}
        orig_non_mcp = [copy.deepcopy(e) for e in orig_obj if not _is_dsh_mcp_entry(e)]
        orig_mcp_by_name: dict[str, dict[str, Any]] = {}
        for e in orig_obj:
            if _is_dsh_mcp_entry(e):
                sn = _mcp_server_name_of(e)
                if sn:
                    orig_mcp_by_name[sn] = e

        unmanaged_names = sorted(k for k in orig_mcp_by_name.keys() if k not in managed_names)
        orig_unmanaged_entries = {
            k: copy.deepcopy(v) for k, v in orig_mcp_by_name.items() if k not in managed_names
        }
        expected_removed = sorted(k for k in orig_mcp_by_name.keys() if k in managed_names and k not in desired_map)
        managed_present = sorted(set(desired_map.keys()) | (set(orig_mcp_by_name.keys()) & managed_names))

        new_list: list[Any] = []
        seen_desired: set[str] = set()
        for entry in orig_obj:
            if _is_dsh_mcp_entry(entry):
                sn = _mcp_server_name_of(entry)
                if sn in managed_names:
                    if sn in desired_map and sn not in seen_desired:
                        new_list.append(desired_map[sn])
                        seen_desired.add(sn)
                    continue
            new_list.append(copy.deepcopy(entry))
        for sn, entry in desired_map.items():
            if sn not in seen_desired:
                new_list.append(entry)

        if new_list == orig_obj:
            return FileSyncPlan(
                target=self.capability.id,
                kind="mcp",
                path=path,
                status="unchanged",
                original_bytes=orig_bytes,
                new_bytes=orig_bytes,
                managed_items=sorted(desired_map.keys()),
                unmanaged_items=unmanaged_names,
                summary=f"已同步（受管 {len(desired_map)}，非托管保留 {len(unmanaged_names)}）",
            )

        rendered = dump_yaml(new_list, header_comments=header_comments, nl=nl)
        new_bytes = (b"\xef\xbb\xbf" if has_bom else b"") + rendered.encode("utf-8")

        def verify_fn(rb: bytes) -> list[str]:
            errs: list[str] = []
            try:
                rb_text = rb.decode("utf-8-sig")
                parsed = parse_yaml(rb_text) if rb_text.strip() else []
            except Exception as exc:
                return [f"回读 YAML 解析失败: {exc}"]
            if not isinstance(parsed, list):
                return ["回读 YAML 顶层不是数组"]
            rb_non_mcp = [e for e in parsed if not _is_dsh_mcp_entry(e)]
            if rb_non_mcp != orig_non_mcp:
                errs.append("回读校验失败：非 MCP Cordis 插件条目发生意外变更")
            rb_mcp_by_name = {
                _mcp_server_name_of(e): e for e in parsed if _is_dsh_mcp_entry(e) and _mcp_server_name_of(e)
            }
            for sn, exp_entry in desired_map.items():
                if rb_mcp_by_name.get(sn) != exp_entry:
                    errs.append(f"回读校验失败：受管 DSH MCP '{sn}' 内容不一致")
            for rem in expected_removed:
                if rem in rb_mcp_by_name:
                    errs.append(f"回读校验失败：已移除受管 DSH MCP '{rem}' 仍残留")
            for sn, exp_entry in orig_unmanaged_entries.items():
                if rb_mcp_by_name.get(sn) != exp_entry:
                    errs.append(f"回读校验失败：非托管 DSH MCP '{sn}' 发生意外变更")
            return errs

        return FileSyncPlan(
            target=self.capability.id,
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
