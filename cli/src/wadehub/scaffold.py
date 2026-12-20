"""Manifest draft generator via subprocess build_parser() introspection and incremental merge."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import atomic_write_text
from .dispatcher import build_child_env

_MANAGED_FLAGS = {"--json", "--version", "--help", "-h"}
_AUTO_HIDDEN_FLAGS = {
    "--config",
    "--data-dir",
    "--vault",
    "--out",
    "--out-dir",
    "--findings",
    "--from-json",
    "--keep-dup",
    "--open",
    "--wi-cmd",
    "--root",
    "--command",
    "--path",
}

_INTROSPECT_SCRIPT = r"""
import argparse, importlib, json, sys

pkg = sys.argv[1]
mod = importlib.import_module(f"{pkg}.cli")
fn = getattr(mod, "build_parser", None)
if not callable(fn):
    print(json.dumps({"ok": False, "reason": "no_build_parser"}))
    raise SystemExit(0)

parser = fn()

def walk(p, path):
    subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
    if subs:
        out = []
        for sub_action in subs:
            for name, sp in sub_action.choices.items():
                out.extend(walk(sp, path + [name]))
        return out
    params = []
    pos = 0
    for a in p._actions:
        if a.dest == "help":
            continue
        cls_name = type(a).__name__
        if cls_name == "_VersionAction":
            continue
        opts = list(a.option_strings)
        choices = [str(c) for c in a.choices] if a.choices else None
        is_default_suppress = (a.default == argparse.SUPPRESS)
        default_val = None if is_default_suppress else (
            a.default if isinstance(a.default, (str, int, float, bool, type(None))) else None
        )
        item = {
            "opts": opts,
            "dest": a.dest,
            "action": cls_name,
            "nargs": a.nargs,
            "choices": choices,
            "default": default_val,
            "required": bool(getattr(a, "required", False)),
            "help": (a.help or "").strip(),
            "type_name": getattr(a.type, "__name__", None) if a.type else None,
        }
        if not opts:
            item["position"] = pos
            pos += 1
        params.append(item)
    return [{"argv": path, "help": (p.description or "").strip(), "params": params}]

print(json.dumps({
    "ok": True,
    "prog": parser.prog,
    "description": (parser.description or "").strip(),
    "commands": walk(parser, []),
}, ensure_ascii=False))
"""


def _detect_package_and_src(tool_dir: Path) -> tuple[str, str]:
    src_dir = "src"
    pyproject = tool_dir / "pyproject.toml"
    if pyproject.is_file():
        import tomllib

        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        where = (
            data.get("tool", {})
            .get("setuptools", {})
            .get("packages", {})
            .get("find", {})
            .get("where")
        )
        if isinstance(where, list) and where and isinstance(where[0], str):
            src_dir = where[0]
        scripts = data.get("project", {}).get("scripts") or {}
        for target in scripts.values():
            if isinstance(target, str) and ":" in target:
                mod = target.split(":", 1)[0]
                return mod.split(".", 1)[0], src_dir
    src_path = tool_dir / src_dir
    if src_path.is_dir():
        for child in sorted(src_path.iterdir()):
            if child.is_dir() and (child / "cli.py").is_file():
                return child.name, src_dir
    raise ValueError(f"无法从 {tool_dir} 自动识别 Python 包名，请检查 pyproject.toml 或 src/*/cli.py")


def _introspect_via_help(tool_dir: Path, src_dir: str, package: str) -> dict[str, Any]:
    env = build_child_env(tool_dir, src_dir)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [sys.executable, "-P", "-X", "utf8", "-B", "-m", package, "--help"],
        cwd=str(tool_dir),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=10,
        check=False,
        creationflags=creationflags,
    )
    text = proc.stdout.decode("utf-8", errors="replace")
    commands: list[dict[str, Any]] = []
    m = re.search(r"\{([^}]+)\}", text)
    if m:
        for tok in m.group(1).split(","):
            cmd_name = tok.strip()
            if cmd_name:
                commands.append({"argv": [cmd_name], "help": "从 --help 兜底提取（需人工校对）", "params": []})
    return {
        "ok": True,
        "source": "help_fallback",
        "description": f"{tool_dir.name}（从 --help 兜底生成，需人工校对）",
        "commands": commands,
    }


def introspect_tool(tool_dir: Path, *, package: str | None = None, src_dir: str | None = None) -> dict[str, Any]:
    """Introspect CLI argparse tree in an isolated subprocess."""
    det_pkg, det_src = _detect_package_and_src(tool_dir)
    pkg = package or det_pkg
    src = src_dir or det_src
    env = build_child_env(tool_dir, src)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        [sys.executable, "-P", "-X", "utf8", "-B", "-c", _INTROSPECT_SCRIPT, pkg],
        cwd=str(tool_dir),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=15,
        check=False,
        creationflags=creationflags,
    )
    if proc.returncode == 0:
        try:
            payload = json.loads(proc.stdout.decode("utf-8", errors="replace").strip())
            if payload.get("ok"):
                payload["source"] = "build_parser"
                payload["package"] = pkg
                payload["src_dir"] = src
                return payload
        except json.JSONDecodeError:
            pass
    fallback = _introspect_via_help(tool_dir, src, pkg)
    fallback["package"] = pkg
    fallback["src_dir"] = src
    return fallback


def _convert_param(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Convert an introspected argparse action into a manifest param dict; return (param, has_json_flag)."""
    opts: list[str] = raw.get("opts") or []
    if opts:
        if any(o in _MANAGED_FLAGS for o in opts):
            return None, ("--json" in opts)
        # Prefer long flag
        long_flags = [o for o in opts if o.startswith("--")]
        primary_flag = long_flags[0] if long_flags else opts[0]
        action = raw.get("action") or ""
        is_bool = action in {"_StoreTrueAction", "_StoreFalseAction"}
        is_append = action in {"_AppendAction"}
        is_hidden = any(o in _AUTO_HIDDEN_FLAGS for o in opts)
        ptype = "bool" if is_bool else "string"
        if not is_bool:
            if raw.get("choices"):
                ptype = "enum"
            elif raw.get("type_name") == "int":
                ptype = "int"
            elif raw.get("type_name") == "float":
                ptype = "number"
        name = re.sub(r"[^A-Za-z0-9_]", "_", raw["dest"]).strip("_") or "param"
        pdict: dict[str, Any] = {
            "name": name,
            "label": (raw.get("help") or name)[:40],
            "help": raw.get("help") or "",
            "kind": "flag" if is_bool else "option",
            "flag": primary_flag,
            "type": ptype,
            "required": bool(raw.get("required", False)),
        }
        if raw.get("choices"):
            pdict["enum"] = list(raw["choices"])
        if is_append:
            pdict["multiple"] = True
        if raw.get("default") is not None and not is_bool and not is_append:
            pdict["default"] = raw["default"]
        if is_hidden:
            pdict["hidden"] = True
        return pdict, False

    # Positional
    nargs = raw.get("nargs")
    name = re.sub(r"[^A-Za-z0-9_]", "_", raw["dest"]).strip("_") or f"arg{raw.get('position', 0)}"
    ptype = "enum" if raw.get("choices") else ("int" if raw.get("type_name") == "int" else "string")
    pdict = {
        "name": name,
        "label": (raw.get("help") or name)[:40],
        "help": raw.get("help") or "",
        "kind": "positional",
        "position": int(raw.get("position", 0)),
        "type": ptype,
        "required": nargs not in ("?", "*"),
    }
    if raw.get("choices"):
        pdict["enum"] = list(raw["choices"])
    if nargs in ("*", "+"):
        pdict["multiple"] = True
    return pdict, False


def _build_draft_command(raw_cmd: dict[str, Any]) -> dict[str, Any]:
    argv = list(raw_cmd["argv"])
    cmd_id = "-".join(argv).lower()
    cmd_id = re.sub(r"[^a-z0-9_-]", "-", cmd_id)
    has_json = False
    params: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for rp in raw_cmd.get("params") or []:
        converted, saw_json = _convert_param(rp)
        if saw_json:
            has_json = True
        if converted is None:
            continue
        base_name = converted["name"]
        idx = 2
        while converted["name"] in seen_names:
            converted["name"] = f"{base_name}_{idx}"
            idx += 1
        seen_names.add(converted["name"])
        params.append(converted)
    return {
        "id": cmd_id,
        "argv": argv,
        "label": " ".join(argv),
        "description": raw_cmd.get("help") or "",
        "mode": "unverified",
        "output": "json" if has_json else "text",
        "params": params,
    }


def generate_or_merge_manifest(
    tool_dir: Path,
    *,
    existing_manifest: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Generate a new manifest draft or incrementally merge into existing_manifest by argv path."""
    info = introspect_tool(
        tool_dir,
        package=existing_manifest.get("package") if existing_manifest else None,
        src_dir=existing_manifest.get("src_dir") if existing_manifest else None,
    )
    warnings: list[str] = []
    if info.get("source") == "help_fallback":
        warnings.append("目标 CLI 未暴露 build_parser()，已回退至 --help 解析，请重点人工校对。")

    draft_cmds = [_build_draft_command(c) for c in info.get("commands") or []]
    if existing_manifest is None:
        tool_id = re.sub(r"[^a-z0-9_-]", "", tool_dir.name.lower()) or "tool"
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "id": tool_id,
            "name": tool_dir.name,
            "package": info["package"],
            "src_dir": info["src_dir"],
            "description": info.get("description") or f"{tool_dir.name} CLI",
            "icon": "terminal",
            "color": "#6366f1",
            "order": 100,
            "commands": draft_cmds,
        }
        return manifest, warnings

    merged = json.loads(json.dumps(existing_manifest, ensure_ascii=False))
    existing_by_argv: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for cmd in merged.get("commands", []):
        existing_by_argv.setdefault(tuple(cmd.get("argv") or []), []).append(cmd)

    used_ids = {c["id"] for c in merged.get("commands", [])}
    seen_draft_argvs: set[tuple[str, ...]] = set()
    added_cmds = 0
    added_params = 0

    for dcmd in draft_cmds:
        key = tuple(dcmd["argv"])
        seen_draft_argvs.add(key)
        if key not in existing_by_argv:
            cid = dcmd["id"]
            n = 2
            while cid in used_ids:
                cid = f"{dcmd['id']}-{n}"
                n += 1
            dcmd["id"] = cid
            used_ids.add(cid)
            merged.setdefault("commands", []).append(dcmd)
            added_cmds += 1
            warnings.append(f"新增待标注命令: {cid} ({' '.join(key)})")
            continue

        # Merge newly added parameters into existing command(s) without overwriting manual fields
        for target_cmd in existing_by_argv[key]:
            known_flags = {p.get("flag") for p in target_cmd.get("params", []) if p.get("flag")}
            known_pos = {p.get("position") for p in target_cmd.get("params", []) if p.get("kind") == "positional"}
            known_names = {p.get("name") for p in target_cmd.get("params", [])}
            injected_flags = set(target_cmd.get("inject_args") or []) | set(target_cmd.get("preview_args") or []) | set(target_cmd.get("commit_args") or []) | {e.get("flag") for e in target_cmd.get("escalations") or []}
            for dp in dcmd["params"]:
                if dp["kind"] in {"option", "flag"}:
                    if dp["flag"] in known_flags or dp["flag"] in injected_flags:
                        continue
                else:
                    if dp["position"] in known_pos:
                        continue
                if dp["name"] in known_names:
                    continue
                target_cmd.setdefault("params", []).append(dp)
                added_params += 1
                warnings.append(f"命令 {target_cmd['id']} 新增参数: {dp['name']}")

    for key, cmds in existing_by_argv.items():
        if key not in seen_draft_argvs:
            ids = ", ".join(c["id"] for c in cmds)
            warnings.append(f"告警：CLI 中未再发现已有命令 [{ids}] ({' '.join(key)})，未自动删除。")

    if added_cmds == 0 and added_params == 0 and not warnings:
        warnings.append("清单已与 CLI 解析器保持同步，无需新增命令或参数。")
    return merged, warnings


def run_scaffold_cli(
    *,
    tool_target: str,
    discovery_root: Path,
    out_path: Path | None = None,
    apply_write: bool = False,
) -> int:
    candidate = Path(tool_target)
    if not candidate.is_absolute():
        candidate = (discovery_root / tool_target).resolve()
    if not candidate.is_dir():
        print(f"[scaffold] 未找到工具目录: {candidate}")
        return 1

    target_manifest_path = out_path.resolve() if out_path else (candidate / "web_manifest.json")
    existing: dict[str, Any] | None = None
    if target_manifest_path.is_file():
        existing = json.loads(target_manifest_path.read_text(encoding="utf-8"))

    merged, warnings = generate_or_merge_manifest(candidate, existing_manifest=existing)
    rendered = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"

    for w in warnings:
        print(f"[scaffold] {w}")

    if apply_write or not target_manifest_path.is_file():
        atomic_write_text(target_manifest_path, rendered)
        print(f"[scaffold] 已写入清单: {target_manifest_path}")
    else:
        print("[scaffold] 预演模式（已存在清单，未覆盖）；如需增量合并落盘请追加 --apply")
        print(rendered)
    return 0
