"""Manifest v1 validation and projection helpers (pure stdlib)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import is_path_within

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_PKG_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")
_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FLAG_RE = re.compile(r"^--?[A-Za-z0-9][A-Za-z0-9_-]*$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")

VALID_MODES = {"read", "write", "danger", "unverified"}
VALID_OUTPUTS = {"json", "text"}
VALID_PARAM_KINDS = {"option", "flag", "positional"}
VALID_PARAM_TYPES = {"string", "int", "number", "bool", "enum", "date", "text", "path"}
VALID_DISPLAY_LAYOUTS = {"table", "cards", "kv", "raw"}
VALID_LOG_FORMATS = {"jsonl", "text"}
VALID_FALSE_OK_STATUS = {"failed", "warning"}


class ManifestError(ValueError):
    """Raised when a web_manifest.json fails schema validation."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def load_manifest_file(manifest_path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Read and validate a web_manifest.json file; return (normalized_manifest, errors)."""
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, [f"无法读取清单文件: {exc}"]
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return None, [f"清单 JSON 解析失败: {exc}"]
    if not isinstance(data, dict):
        return None, ["清单顶层必须是 JSON 对象"]
    try:
        return validate_manifest(data, tool_dir=manifest_path.parent)
    except Exception as exc:  # never let a malformed manifest crash the hub
        return None, [f"清单校验异常: {exc}"]


def _is_str_list(val: Any) -> bool:
    return isinstance(val, list) and all(isinstance(item, str) for item in val)


def validate_manifest(data: dict[str, Any], *, tool_dir: Path | None = None) -> tuple[dict[str, Any] | None, list[str]]:
    """Validate and normalize a manifest dict against schema_version 1."""
    errors: list[str] = []

    if data.get("schema_version") != 1:
        errors.append("schema_version 必须为 1")

    tool_id = data.get("id")
    if not isinstance(tool_id, str) or not _ID_RE.match(tool_id):
        errors.append("id 必填，且只能包含小写字母、数字、连字符和下划线")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("name 必填且不能为空")

    package = data.get("package")
    if not isinstance(package, str) or not _PKG_RE.match(package):
        errors.append("package 必填，且必须为合法 Python 模块名")

    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append("description 必填且不能为空")

    src_dir = data.get("src_dir", "src")
    if not isinstance(src_dir, str) or not src_dir.strip():
        errors.append("src_dir 必须为非空相对路径")
    elif tool_dir is not None:
        src_path = (tool_dir / src_dir).resolve(strict=False)
        if not is_path_within(src_path, [tool_dir.resolve(strict=False)]):
            errors.append(f"src_dir 越界: {src_dir}")

    entry = data.get("entry")
    if entry is not None and not isinstance(entry, str):
        errors.append("entry 必须为字符串")

    icon = data.get("icon", "terminal")
    if not isinstance(icon, str):
        errors.append("icon 必须为字符串")

    color = data.get("color", "#6366f1")
    if not isinstance(color, str) or not _COLOR_RE.match(color):
        errors.append("color 必须为合法十六进制颜色（如 #6366f1）")

    order = data.get("order", 100)
    if not isinstance(order, int) or isinstance(order, bool):
        errors.append("order 必须为整数")

    artifact_dirs = data.get("artifact_dirs", [])
    if not _is_str_list(artifact_dirs):
        errors.append("artifact_dirs 必须为字符串数组")

    watch_paths = data.get("watch_paths", [])
    if not _is_str_list(watch_paths):
        errors.append("watch_paths 必须为字符串数组")

    log_files_raw = data.get("log_files", [])
    log_files: list[dict[str, Any]] = []
    if not isinstance(log_files_raw, list):
        errors.append("log_files 必须为数组")
    else:
        seen_log_ids: set[str] = set()
        for idx, lf in enumerate(log_files_raw):
            if not isinstance(lf, dict):
                errors.append(f"log_files[{idx}] 必须为对象")
                continue
            lid = lf.get("id")
            llabel = lf.get("label")
            lpath = lf.get("path")
            lfmt = lf.get("format", "text")
            if not isinstance(lid, str) or not _ID_RE.match(lid):
                errors.append(f"log_files[{idx}].id 非法")
            elif lid in seen_log_ids:
                errors.append(f"log_files[{idx}].id 重复: {lid}")
            else:
                seen_log_ids.add(lid)
            if not isinstance(llabel, str) or not llabel.strip():
                errors.append(f"log_files[{idx}].label 必填")
            if not isinstance(lpath, str) or not lpath.strip():
                errors.append(f"log_files[{idx}].path 必填")
            if not isinstance(lfmt, str) or lfmt not in VALID_LOG_FORMATS:
                errors.append(f"log_files[{idx}].format 必须为 jsonl 或 text")
            log_files.append({"id": lid, "label": llabel, "path": lpath, "format": lfmt})

    commands_raw = data.get("commands")
    commands: list[dict[str, Any]] = []
    cmd_by_id: dict[str, dict[str, Any]] = {}
    if not isinstance(commands_raw, list) or len(commands_raw) == 0:
        errors.append("commands 必填且至少包含一条命令")
    else:
        for idx, cmd in enumerate(commands_raw):
            prefix = f"commands[{idx}]"
            if not isinstance(cmd, dict):
                errors.append(f"{prefix} 必须为对象")
                continue
            cid = cmd.get("id")
            if not isinstance(cid, str) or not _ID_RE.match(cid):
                errors.append(f"{prefix}.id 非法")
                continue
            if cid in cmd_by_id:
                errors.append(f"{prefix}.id 重复: {cid}")
                continue
            prefix = f"commands[{cid}]"

            argv = cmd.get("argv")
            if not _is_str_list(argv) or len(argv) == 0:
                errors.append(f"{prefix}.argv 必须为非空字符串数组")

            label = cmd.get("label")
            if not isinstance(label, str) or not label.strip():
                errors.append(f"{prefix}.label 必填")

            cmd_desc = cmd.get("description", "")
            if not isinstance(cmd_desc, str):
                errors.append(f"{prefix}.description 必须为字符串")

            mode = cmd.get("mode")
            if not isinstance(mode, str) or mode not in VALID_MODES:
                errors.append(f"{prefix}.mode 必须为 read/write/danger/unverified")

            expose = cmd.get("expose", True)
            if not isinstance(expose, bool):
                errors.append(f"{prefix}.expose 必须为布尔值")

            menu = cmd.get("menu", True)
            if not isinstance(menu, bool):
                errors.append(f"{prefix}.menu 必须为布尔值")

            hide_form = cmd.get("hide_form", False)
            if not isinstance(hide_form, bool):
                errors.append(f"{prefix}.hide_form 必须为布尔值")
            elif hide_form and (mode != "read" or not isinstance(cmd.get("view"), str)):
                errors.append(f"{prefix}: hide_form 仅适用于带 view 的只读命令")

            confirm = cmd.get("confirm", mode != "read")
            if not isinstance(confirm, bool):
                errors.append(f"{prefix}.confirm 必须为布尔值")

            cancelable = cmd.get("cancelable", mode == "read")
            if not isinstance(cancelable, bool):
                errors.append(f"{prefix}.cancelable 必须为布尔值")

            output = cmd.get("output", "json")
            if not isinstance(output, str) or output not in VALID_OUTPUTS:
                errors.append(f"{prefix}.output 必须为 json 或 text")

            previewable = cmd.get("previewable", mode != "read")
            if not isinstance(previewable, bool):
                errors.append(f"{prefix}.previewable 必须为布尔值")

            preview_args = cmd.get("preview_args", [])
            if not _is_str_list(preview_args):
                errors.append(f"{prefix}.preview_args 必须为字符串数组")

            commit_args = cmd.get("commit_args", [])
            if not _is_str_list(commit_args):
                errors.append(f"{prefix}.commit_args 必须为字符串数组")

            inject_args = cmd.get("inject_args", [])
            if not _is_str_list(inject_args):
                errors.append(f"{prefix}.inject_args 必须为字符串数组")

            if expose and isinstance(mode, str) and mode in {"write", "danger"} and confirm and previewable:
                if len(preview_args) == 0 and len(commit_args) == 0:
                    errors.append(
                        f"{prefix}: confirm=true 且 previewable=true 时 preview_args 与 commit_args 不能同时为空"
                    )

            is_async = cmd.get("async", False)
            if not isinstance(is_async, bool):
                errors.append(f"{prefix}.async 必须为布尔值")

            auto_run = cmd.get("auto_run", False)
            if not isinstance(auto_run, bool):
                errors.append(f"{prefix}.auto_run 必须为布尔值")
            if auto_run and (mode != "read" or not isinstance(cmd.get("view"), str)):
                errors.append(f"{prefix}: auto_run 仅适用于带 view 的只读命令")

            timeout = cmd.get("timeout", 120)
            if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1 or timeout > 3600:
                errors.append(f"{prefix}.timeout 必须为 1..3600 的整数秒")

            progress_regex = cmd.get("progress_regex")
            if progress_regex is not None:
                if not isinstance(progress_regex, str):
                    errors.append(f"{prefix}.progress_regex 必须为字符串或 null")
                else:
                    try:
                        re.compile(progress_regex)
                    except re.error as exc:
                        errors.append(f"{prefix}.progress_regex 无效正则: {exc}")

            escalations_raw = cmd.get("escalations", [])
            escalations: list[dict[str, Any]] = []
            if not isinstance(escalations_raw, list):
                errors.append(f"{prefix}.escalations 必须为数组")
            else:
                seen_esc_flags: set[str] = set()
                for e_idx, esc in enumerate(escalations_raw):
                    if not isinstance(esc, dict):
                        errors.append(f"{prefix}.escalations[{e_idx}] 必须为对象")
                        continue
                    eflag = esc.get("flag")
                    elabel = esc.get("label")
                    if not isinstance(eflag, str) or not _FLAG_RE.match(eflag):
                        errors.append(f"{prefix}.escalations[{e_idx}].flag 非法")
                    elif eflag in seen_esc_flags:
                        errors.append(f"{prefix}.escalations[{e_idx}].flag 重复: {eflag}")
                    else:
                        seen_esc_flags.add(eflag)
                    if not isinstance(elabel, str) or not elabel.strip():
                        errors.append(f"{prefix}.escalations[{e_idx}].label 必填")
                    ewhen = esc.get("when_result_path")
                    ematch = esc.get("error_match")
                    if ewhen is not None and not isinstance(ewhen, str):
                        errors.append(f"{prefix}.escalations[{e_idx}].when_result_path 必须为字符串")
                    if ematch is not None and not isinstance(ematch, str):
                        errors.append(f"{prefix}.escalations[{e_idx}].error_match 必须为字符串")
                    escalations.append(
                        {
                            "flag": eflag,
                            "label": elabel,
                            "when_result_path": ewhen,
                            "error_match": ematch,
                        }
                    )

            params_raw = cmd.get("params", [])
            params: list[dict[str, Any]] = []
            seen_param_names: set[str] = set()
            positions: list[int] = []
            if not isinstance(params_raw, list):
                errors.append(f"{prefix}.params 必须为数组")
            else:
                for p_idx, param in enumerate(params_raw):
                    p_prefix = f"{prefix}.params[{p_idx}]"
                    if not isinstance(param, dict):
                        errors.append(f"{p_prefix} 必须为对象")
                        continue
                    pname = param.get("name")
                    if not isinstance(pname, str) or not _PARAM_NAME_RE.match(pname):
                        errors.append(f"{p_prefix}.name 非法")
                        continue
                    if pname in seen_param_names:
                        errors.append(f"{p_prefix}.name 重复: {pname}")
                        continue
                    seen_param_names.add(pname)
                    p_prefix = f"{prefix}.params[{pname}]"

                    pkind = param.get("kind")
                    if not isinstance(pkind, str) or pkind not in VALID_PARAM_KINDS:
                        errors.append(f"{p_prefix}.kind 必须为 option/flag/positional")

                    ptype = param.get("type", "bool" if pkind == "flag" else "string")
                    if not isinstance(ptype, str) or ptype not in VALID_PARAM_TYPES:
                        errors.append(f"{p_prefix}.type 非法: {ptype}")

                    hidden = bool(param.get("hidden", False))
                    pflag = param.get("flag")
                    pos = param.get("position")
                    if isinstance(pkind, str) and pkind in {"option", "flag"}:
                        if not isinstance(pflag, str) or not _FLAG_RE.match(pflag):
                            errors.append(f"{p_prefix}.flag 必填且必须为 --xxx 或 -x")
                    elif pkind == "positional":
                        if not isinstance(pos, int) or isinstance(pos, bool) or pos < 0:
                            errors.append(f"{p_prefix}.position 必须为从 0 开始的非负整数")
                        elif not hidden:
                            positions.append(pos)

                    if ptype == "enum" and not hidden:
                        enum_vals = param.get("enum")
                        opt_from = param.get("options_from")
                        if opt_from is None and (not isinstance(enum_vals, list) or len(enum_vals) == 0):
                            errors.append(f"{p_prefix}: type=enum 须声明 enum 或 options_from")

                    if ptype == "path" and not hidden:
                        pr = param.get("path_root")
                        if not _is_str_list(pr) or len(pr) == 0:
                            errors.append(f"{p_prefix}: 暴露的 type=path 参数必须声明非空 path_root")

                    show_when = param.get("show_when")
                    if show_when is not None:
                        if not isinstance(show_when, dict) or not isinstance(show_when.get("param"), str):
                            errors.append(f"{p_prefix}.show_when 格式非法")

                    normalized_param = dict(param)
                    normalized_param["type"] = ptype
                    normalized_param["label"] = str(param.get("label") or pname)
                    normalized_param["help"] = str(param.get("help") or "")
                    normalized_param["required"] = bool(param.get("required", False))
                    normalized_param["multiple"] = bool(param.get("multiple", False))
                    normalized_param["sensitive"] = bool(param.get("sensitive", False))
                    normalized_param["hidden"] = hidden
                    normalized_param["path_must_exist"] = bool(param.get("path_must_exist", True))
                    params.append(normalized_param)

                if positions:
                    sorted_pos = sorted(positions)
                    if sorted_pos != list(range(len(sorted_pos))):
                        errors.append(f"{prefix}.params positional position 必须从 0 起连续且不重复: {sorted_pos}")

            result_cfg = cmd.get("result") or {}
            if not isinstance(result_cfg, dict):
                errors.append(f"{prefix}.result 必须为对象")
                result_cfg = {}
            else:
                wec = result_cfg.get("warning_exit_codes", [])
                if not isinstance(wec, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in wec):
                    errors.append(f"{prefix}.result.warning_exit_codes 必须为整数数组")
                fos = result_cfg.get("false_ok_status", "failed")
                if not isinstance(fos, str) or fos not in VALID_FALSE_OK_STATUS:
                    errors.append(f"{prefix}.result.false_ok_status 必须为 failed 或 warning")
                smap = result_cfg.get("status_map", {})
                if not isinstance(smap, dict):
                    errors.append(f"{prefix}.result.status_map 必须为对象")

            artifacts_raw = cmd.get("artifacts", [])
            artifacts_cfg: list[dict[str, str]] = []
            if not isinstance(artifacts_raw, list):
                errors.append(f"{prefix}.artifacts 必须为数组")
            else:
                for a_idx, art in enumerate(artifacts_raw):
                    if not isinstance(art, dict) or not isinstance(art.get("path"), str) or not art.get("path"):
                        errors.append(f"{prefix}.artifacts[{a_idx}] 须包含非空 path")
                        continue
                    artifacts_cfg.append({"path": art["path"], "label": str(art.get("label") or art["path"])})

            display_cfg = cmd.get("display") or {}
            if not isinstance(display_cfg, dict):
                errors.append(f"{prefix}.display 必须为对象")
                display_cfg = {}
            else:
                d_layout = display_cfg.get("layout")
                if d_layout is not None and (not isinstance(d_layout, str) or d_layout not in VALID_DISPLAY_LAYOUTS):
                    errors.append(f"{prefix}.display.layout 非法")

            view_id = cmd.get("view")
            view_path = cmd.get("view_path")
            if view_id is not None or view_path is not None:
                if not isinstance(view_id, str) or not _ID_RE.match(view_id):
                    errors.append(f"{prefix}.view 非法")
                if not isinstance(view_path, str) or not view_path.strip():
                    errors.append(f"{prefix}.view_path 必填")
                elif tool_dir is not None:
                    views_root = (tool_dir / "webui" / "views").resolve(strict=False)
                    vp = (tool_dir / view_path).resolve(strict=False)
                    if not is_path_within(vp, [views_root]):
                        errors.append(f"{prefix}.view_path 必须位于 webui/views/ 内: {view_path}")

            normalized_cmd: dict[str, Any] = {
                "id": cid,
                "argv": list(argv) if isinstance(argv, list) else [],
                "label": label,
                "description": cmd_desc,
                "mode": mode,
                "expose": expose,
                "menu": menu,
                "hide_form": hide_form,
                "confirm": confirm,
                "cancelable": cancelable,
                "output": output,
                "previewable": previewable,
                "preview_args": list(preview_args) if isinstance(preview_args, list) else [],
                "commit_args": list(commit_args) if isinstance(commit_args, list) else [],
                "inject_args": list(inject_args) if isinstance(inject_args, list) else [],
                "escalations": escalations,
                "async": is_async,
                "auto_run": auto_run,
                "timeout": timeout,
                "progress_regex": progress_regex,
                "params": params,
                "result": {
                    "ok_path": result_cfg.get("ok_path"),
                    "false_ok_status": result_cfg.get("false_ok_status", "failed"),
                    "status_path": result_cfg.get("status_path"),
                    "status_map": dict(result_cfg.get("status_map") or {}),
                    "warning_exit_codes": list(result_cfg.get("warning_exit_codes") or []),
                },
                "artifacts": artifacts_cfg,
                "display": dict(display_cfg),
                "view": view_id,
                "view_path": view_path,
            }
            commands.append(normalized_cmd)
            cmd_by_id[cid] = normalized_cmd

    # Cross-reference validation for options_from
    for cmd in commands:
        for param in cmd["params"]:
            opt = param.get("options_from")
            if opt is None:
                continue
            if not isinstance(opt, dict):
                errors.append(f"commands[{cmd['id']}].params[{param['name']}].options_from 必须为对象")
                continue
            ref_id = opt.get("command")
            ref_cmd = cmd_by_id.get(ref_id) if isinstance(ref_id, str) else None
            if ref_cmd is None:
                errors.append(f"commands[{cmd['id']}].params[{param['name']}].options_from 引用了不存在的命令: {ref_id}")
            elif ref_cmd["mode"] != "read" or ref_cmd["output"] != "json" or not ref_cmd["expose"]:
                errors.append(
                    f"commands[{cmd['id']}].params[{param['name']}].options_from 命令 {ref_id} 必须为已暴露的 read+json 命令"
                )
            if not isinstance(opt.get("value_path"), str) or not opt.get("value_path"):
                errors.append(f"commands[{cmd['id']}].params[{param['name']}].options_from.value_path 必填")

    # Groups
    groups_raw = data.get("groups", [])
    groups: list[dict[str, Any]] = []
    if not isinstance(groups_raw, list):
        errors.append("groups 必须为数组")
    else:
        for idx, grp in enumerate(groups_raw):
            if not isinstance(grp, dict):
                errors.append(f"groups[{idx}] 必须为对象")
                continue
            gid = grp.get("id")
            glabel = grp.get("label")
            gcmds = grp.get("commands", [])
            if not isinstance(gid, str) or not _ID_RE.match(gid):
                errors.append(f"groups[{idx}].id 非法")
            if not isinstance(glabel, str) or not glabel.strip():
                errors.append(f"groups[{idx}].label 必填")
            if not _is_str_list(gcmds):
                errors.append(f"groups[{idx}].commands 必须为字符串数组")
            else:
                for ref_id in gcmds:
                    if ref_id not in cmd_by_id:
                        errors.append(f"groups[{gid}] 引用了不存在的命令: {ref_id}")
            groups.append({"id": gid, "label": glabel, "icon": grp.get("icon"), "commands": list(gcmds)})

    # Workflows
    workflows_raw = data.get("workflows", [])
    workflows: list[dict[str, Any]] = []
    if not isinstance(workflows_raw, list):
        errors.append("workflows 必须为数组")
    else:
        seen_wf_ids: set[str] = set()
        for idx, wf in enumerate(workflows_raw):
            if not isinstance(wf, dict):
                errors.append(f"workflows[{idx}] 必须为对象")
                continue
            wid = wf.get("id")
            wlabel = wf.get("label")
            if not isinstance(wid, str) or not _ID_RE.match(wid):
                errors.append(f"workflows[{idx}].id 非法")
                continue
            if wid in seen_wf_ids:
                errors.append(f"workflows[{idx}].id 重复: {wid}")
            seen_wf_ids.add(wid)
            if not isinstance(wlabel, str) or not wlabel.strip():
                errors.append(f"workflows[{wid}].label 必填")
            inputs_raw = wf.get("inputs", [])
            inputs: list[dict[str, Any]] = []
            if not isinstance(inputs_raw, list):
                errors.append(f"workflows[{wid}].inputs 必须为数组")
            else:
                for i_idx, inp in enumerate(inputs_raw):
                    if not isinstance(inp, dict) or not isinstance(inp.get("name"), str) or not inp.get("name", "").strip():
                        errors.append(f"workflows[{wid}].inputs[{i_idx}] 必须为包含非空 name 的对象")
                        continue
                    inputs.append(
                        {
                            **inp,
                            "label": str(inp.get("label") or inp["name"]),
                            "required": bool(inp.get("required", False)),
                        }
                    )
            steps_raw = wf.get("steps", [])
            steps: list[dict[str, Any]] = []
            seen_steps: set[str] = set()
            if not isinstance(steps_raw, list) or len(steps_raw) == 0:
                errors.append(f"workflows[{wid}].steps 必须为非空数组")
            else:
                for s_idx, step in enumerate(steps_raw):
                    if not isinstance(step, dict):
                        errors.append(f"workflows[{wid}].steps[{s_idx}] 必须为对象")
                        continue
                    sid = step.get("id")
                    scmd = step.get("command")
                    if not isinstance(sid, str) or not _ID_RE.match(sid):
                        errors.append(f"workflows[{wid}].steps[{s_idx}].id 非法")
                    elif sid in seen_steps:
                        errors.append(f"workflows[{wid}].steps[{s_idx}].id 重复: {sid}")
                    if not isinstance(scmd, str) or scmd not in cmd_by_id:
                        errors.append(f"workflows[{wid}].steps[{sid}] 引用了不存在的命令: {scmd}")
                    deps = step.get("depends", [])
                    if not _is_str_list(deps):
                        errors.append(f"workflows[{wid}].steps[{sid}].depends 必须为字符串数组")
                    else:
                        for d in deps:
                            if d not in seen_steps:
                                errors.append(f"workflows[{wid}].steps[{sid}].depends 引用了未知前置步骤: {d}")
                    if isinstance(sid, str):
                        seen_steps.add(sid)
                    sparams_raw = step.get("params", {})
                    if sparams_raw is None:
                        sparams_raw = {}
                    if not isinstance(sparams_raw, dict):
                        errors.append(f"workflows[{wid}].steps[{sid}].params 必须为对象")
                        sparams_raw = {}
                    steps.append(
                        {
                            "id": sid,
                            "command": scmd,
                            "label": str(step.get("label") or sid),
                            "depends": list(deps) if isinstance(deps, list) else [],
                            "params": dict(sparams_raw),
                        }
                    )
            workflows.append(
                {
                    "id": wid,
                    "label": wlabel,
                    "description": str(wf.get("description") or ""),
                    "inputs": inputs,
                    "steps": steps,
                }
            )

    # Config view
    config_view_raw = data.get("config_view", [])
    config_view: list[dict[str, Any]] = []
    if not isinstance(config_view_raw, list):
        errors.append("config_view 必须为数组")
    else:
        for idx, cv in enumerate(config_view_raw):
            if not isinstance(cv, dict):
                errors.append(f"config_view[{idx}] 必须为对象")
                continue
            cv_cmd = cv.get("command")
            if not isinstance(cv_cmd, str) or cv_cmd not in cmd_by_id:
                errors.append(f"config_view[{idx}].command 引用了不存在的命令: {cv_cmd}")
            action_cmd = cv.get("action_command")
            if action_cmd is not None and (not isinstance(action_cmd, str) or action_cmd not in cmd_by_id):
                errors.append(f"config_view[{idx}].action_command 引用了不存在的命令: {action_cmd}")
            cv_params_raw = cv.get("params", {})
            if cv_params_raw is None:
                cv_params_raw = {}
            if not isinstance(cv_params_raw, dict):
                errors.append(f"config_view[{idx}].params 必须为对象")
                cv_params_raw = {}
            config_view.append(
                {
                    "label": str(cv.get("label") or cv_cmd),
                    "command": cv_cmd,
                    "params": dict(cv_params_raw),
                    "path": cv.get("path"),
                    "action_command": action_cmd,
                    "action_label": cv.get("action_label"),
                }
            )

    if errors:
        return None, errors

    normalized: dict[str, Any] = {
        "schema_version": 1,
        "id": tool_id,
        "name": name.strip(),
        "package": package,
        "src_dir": src_dir,
        "entry": entry,
        "description": description.strip(),
        "icon": icon,
        "color": color,
        "order": order,
        "artifact_dirs": list(artifact_dirs),
        "watch_paths": list(watch_paths),
        "log_files": log_files,
        "groups": groups,
        "commands": commands,
        "workflows": workflows,
        "config_view": config_view,
    }
    return normalized, []


def public_command_dict(cmd: dict[str, Any]) -> dict[str, Any]:
    """Return a frontend-safe command definition (hidden params stripped)."""
    public_params = [p for p in cmd["params"] if not p.get("hidden")]
    return {
        "id": cmd["id"],
        "argv": cmd["argv"],
        "label": cmd["label"],
        "description": cmd["description"],
        "mode": cmd["mode"],
        "expose": cmd["expose"],
        "menu": cmd.get("menu", True),
        "hide_form": cmd.get("hide_form", False),
        "confirm": cmd["confirm"],
        "cancelable": cmd["cancelable"],
        "output": cmd["output"],
        "previewable": cmd["previewable"],
        "preview_args": cmd["preview_args"],
        "commit_args": cmd["commit_args"],
        "inject_args": cmd["inject_args"],
        "escalations": cmd["escalations"],
        "async": cmd["async"],
        "auto_run": cmd.get("auto_run", False),
        "timeout": cmd["timeout"],
        "params": public_params,
        "result": cmd["result"],
        "artifacts": cmd["artifacts"],
        "display": cmd["display"],
        "view": cmd["view"],
    }


def compute_groups_with_fallback(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Build display groups containing only exposed, menu-visible commands, placing ungrouped ones in '其他'."""
    visible_ids = {
        c["id"]
        for c in manifest["commands"]
        if c.get("expose", True) and c.get("menu", True)
    }
    placed: set[str] = set()
    groups: list[dict[str, Any]] = []
    for grp in manifest.get("groups", []):
        cmds = [cid for cid in grp["commands"] if cid in visible_ids]
        if cmds:
            groups.append({**grp, "commands": cmds})
            placed.update(cmds)
    leftover = [c["id"] for c in manifest["commands"] if c["id"] in visible_ids and c["id"] not in placed]
    if leftover:
        groups.append({"id": "other", "label": "其他", "icon": "dots", "commands": leftover})
    return groups
