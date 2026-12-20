"""Dynamic options_from resolver with short in-memory cache."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from .config import get_by_dot_path
from .dispatcher import (
    ParamValidationError,
    build_child_env,
    build_command_argv,
    run_subprocess,
    validate_and_normalize_params,
)

_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_CACHE_TTL_SEC = 30.0


def _interpolate(template: str, variables: dict[str, Any]) -> tuple[str, bool]:
    missing = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal missing
        key = match.group(1)
        val = variables.get(key)
        if val is None or val == "":
            missing = True
            return ""
        return str(val)

    result = _VAR_RE.sub(_replace, template)
    return result, missing


class DynamicOptionsService:
    """Resolve manifest options_from declarations via read-only CLI JSON commands."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, str, str], tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def invalidate_tool(self, tool_id: str) -> None:
        with self._lock:
            self._cache = {k: v for k, v in self._cache.items() if k[0] != tool_id}

    def invalidate_all(self) -> None:
        with self._lock:
            self._cache.clear()

    def resolve(
        self,
        *,
        tool_record: dict[str, Any],
        command_id: str,
        param_name: str | None = None,
        args: dict[str, Any] | None = None,
        refresh: bool = False,
    ) -> dict[str, Any]:
        """Execute a read-only JSON command and map results into dropdown items."""
        manifest = tool_record["manifest"]
        tool_id = manifest["id"]
        cmd_map = {c["id"]: c for c in manifest["commands"]}
        args = args or {}

        # Either called for a specific parameter's options_from or directly by read command_id
        opt_spec: dict[str, Any] | None = None
        if param_name:
            target_cmd = cmd_map.get(command_id)
            if not target_cmd:
                return {"ok": False, "items": [], "degraded": True, "error": f"未知命令: {command_id}"}
            pdef = next((p for p in target_cmd["params"] if p["name"] == param_name), None)
            if not pdef or not pdef.get("options_from"):
                return {"ok": False, "items": [], "degraded": True, "error": f"参数未声明 options_from: {param_name}"}
            opt_spec = pdef["options_from"]
            ref_cmd_id = opt_spec["command"]
            raw_cmd_args_tpl = opt_spec.get("args") or {}
        else:
            ref_cmd_id = command_id
            raw_cmd_args_tpl = args

        ref_cmd = cmd_map.get(ref_cmd_id)
        if not ref_cmd or not ref_cmd.get("expose", True) or ref_cmd["mode"] != "read" or ref_cmd["output"] != "json":
            return {"ok": False, "items": [], "degraded": True, "error": f"options_from 命令非法或非只读: {ref_cmd_id}"}

        # Resolve args templates against form variables
        resolved_args: dict[str, Any] = {}
        if opt_spec is not None:
            for k, tpl in raw_cmd_args_tpl.items():
                if isinstance(tpl, str):
                    val, missing = _interpolate(tpl, args)
                    if missing:
                        return {
                            "ok": True,
                            "items": [],
                            "degraded": False,
                            "needs_dependency": True,
                            "message": "请先选择前置依赖参数",
                        }
                    resolved_args[k] = val
                else:
                    resolved_args[k] = tpl
        else:
            resolved_args = dict(args)

        items_path_tpl = (opt_spec.get("items_path", "") if opt_spec else "") or ""
        items_path, missing_path_var = _interpolate(items_path_tpl, args)
        if missing_path_var:
            return {
                "ok": True,
                "items": [],
                "degraded": False,
                "needs_dependency": True,
                "message": "请先选择前置依赖参数",
            }

        cache_key = (tool_id, ref_cmd_id, json.dumps(resolved_args, sort_keys=True, ensure_ascii=False))
        data: Any = None
        if not refresh:
            with self._lock:
                cached = self._cache.get(cache_key)
                if cached and (time.monotonic() - cached[0]) <= _CACHE_TTL_SEC:
                    data = cached[1]

        if data is None:
            try:
                norm_params = validate_and_normalize_params(ref_cmd, resolved_args)
            except ParamValidationError as exc:
                return {"ok": False, "items": [], "degraded": True, "error": str(exc)}
            argv = build_command_argv(
                package=manifest["package"],
                command_def=ref_cmd,
                normalized_params=norm_params,
                phase="commit",
                escalate=[],
            )
            env = build_child_env(tool_record["tool_dir"], manifest["src_dir"])
            outcome = run_subprocess(
                argv=argv,
                cwd=tool_record["tool_dir"],
                env=env,
                timeout_sec=min(ref_cmd.get("timeout", 30), 30),
            )
            if outcome.timed_out:
                return {"ok": False, "items": [], "degraded": True, "error": "动态选项查询超时"}
            try:
                parsed = json.loads(outcome.stdout_bytes.decode("utf-8", errors="replace").strip())
            except json.JSONDecodeError:
                err_txt = outcome.stderr_bytes.decode("utf-8", errors="replace").strip()
                return {
                    "ok": False,
                    "items": [],
                    "degraded": True,
                    "error": err_txt[:200] or "动态选项命令未返回有效 JSON",
                }
            data = parsed
            with self._lock:
                self._cache[cache_key] = (time.monotonic(), data)

        if opt_spec is None:
            return {"ok": True, "data": data, "items": data if isinstance(data, list) else []}

        raw_items = get_by_dot_path(data, items_path)
        if not isinstance(raw_items, list):
            return {"ok": True, "items": [], "degraded": False}

        value_path = opt_spec["value_path"]
        label_path = opt_spec.get("label_path") or value_path
        desc_path = opt_spec.get("description_path")
        mapped: list[dict[str, str]] = []
        for entry in raw_items:
            if isinstance(entry, dict):
                val = get_by_dot_path(entry, value_path)
                if val is None:
                    continue
                lbl = get_by_dot_path(entry, label_path)
                desc = get_by_dot_path(entry, desc_path) if desc_path else ""
                mapped.append(
                    {
                        "value": str(val),
                        "label": str(lbl if lbl is not None else val),
                        "description": "" if desc is None else str(desc),
                    }
                )
            elif entry is not None:
                mapped.append({"value": str(entry), "label": str(entry), "description": ""})
        return {"ok": True, "items": mapped, "degraded": False}
