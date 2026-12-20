"""Tool discovery registry, overlay persistence, health checks, and watch_paths polling."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import (
    DEFAULT_SETTINGS,
    HubPaths,
    atomic_write_text,
    expand_path_template,
    is_system_root_dir,
)
from .dispatcher import build_child_env
from .manifest import compute_groups_with_fallback, load_manifest_file, public_command_dict


def _default_overlay() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "tools": {},
        "custom_tools": [],
        "settings": dict(DEFAULT_SETTINGS),
    }


def _stat_signature(path: Path) -> tuple[bool, int, int]:
    try:
        st = os.stat(path)
        return True, int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return False, 0, 0


class ToolRegistry:
    """Manages auto-discovered and custom CLI manifests merged with user overlay.json."""

    def __init__(self, paths: HubPaths, *, probe_cli_help: bool = False) -> None:
        self.paths = paths
        self._probe_cli_help = probe_cli_help
        self._lock = threading.Lock()
        self._overlay: dict[str, Any] = _default_overlay()
        self._tools: dict[str, dict[str, Any]] = {}
        self._watch_snapshots: dict[str, dict[str, tuple[bool, int, int]]] = {}
        self._load_overlay()
        self.rescan(probe=probe_cli_help)

    def _load_overlay(self) -> None:
        if not self.paths.overlay_path.is_file():
            self._overlay = _default_overlay()
            return
        try:
            raw = json.loads(self.paths.overlay_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._overlay = _default_overlay()
            return
        if not isinstance(raw, dict):
            self._overlay = _default_overlay()
            return
        settings = dict(DEFAULT_SETTINGS)
        if isinstance(raw.get("settings"), dict):
            for k, v in raw["settings"].items():
                if k in DEFAULT_SETTINGS:
                    settings[k] = v
        tools_map = raw.get("tools") if isinstance(raw.get("tools"), dict) else {}
        custom = raw.get("custom_tools") if isinstance(raw.get("custom_tools"), list) else []
        self._overlay = {
            "schema_version": 1,
            "tools": tools_map,
            "custom_tools": custom,
            "settings": settings,
        }

    def get_overlay(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._overlay, ensure_ascii=False))

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._overlay["settings"])

    def _validate_extra_dirs(self, raw_dirs: Any, field_name: str) -> list[str]:
        if raw_dirs is None:
            return []
        if not isinstance(raw_dirs, list):
            raise ValueError(f"{field_name} 必须为路径数组")
        cleaned: list[str] = []
        for item in raw_dirs:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"{field_name} 包含空路径")
            p = expand_path_template(item.strip())
            if not p.is_absolute():
                raise ValueError(f"{field_name} 必须为绝对路径: {item}")
            if is_system_root_dir(p):
                raise ValueError(f"{field_name} 禁止添加盘符根或系统目录: {item}")
            if not p.is_dir():
                raise ValueError(f"{field_name} 目录不存在: {item}")
            cleaned.append(str(p.resolve()))
        return cleaned

    def update_overlay(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Validate and atomically persist user overlay updates."""
        if not isinstance(patch, dict):
            raise ValueError("overlay 必须为对象")
        new_overlay = _default_overlay()
        with self._lock:
            new_overlay["tools"] = json.loads(json.dumps(self._overlay["tools"]))
            new_overlay["custom_tools"] = json.loads(json.dumps(self._overlay["custom_tools"]))
            new_overlay["settings"] = dict(self._overlay["settings"])

        if "tools" in patch:
            if not isinstance(patch["tools"], dict):
                raise ValueError("overlay.tools 必须为对象")
            for tool_id, cfg in patch["tools"].items():
                if not isinstance(cfg, dict):
                    raise ValueError(f"overlay.tools[{tool_id}] 必须为对象")
                cur = dict(new_overlay["tools"].get(tool_id) or {})
                for bkey in ("hidden", "disabled", "removed"):
                    if bkey in cfg:
                        cur[bkey] = bool(cfg[bkey])
                if "order" in cfg:
                    if not isinstance(cfg["order"], int) or isinstance(cfg["order"], bool):
                        raise ValueError(f"overlay.tools[{tool_id}].order 必须为整数")
                    cur["order"] = cfg["order"]
                if "alias" in cfg:
                    cur["alias"] = str(cfg["alias"] or "").strip()[:60]
                if "favorites" in cfg:
                    if not isinstance(cfg["favorites"], list) or not all(isinstance(x, str) for x in cfg["favorites"]):
                        raise ValueError(f"overlay.tools[{tool_id}].favorites 必须为字符串数组")
                    cur["favorites"] = list(dict.fromkeys(cfg["favorites"]))
                if "extra_artifact_dirs" in cfg:
                    cur["extra_artifact_dirs"] = self._validate_extra_dirs(
                        cfg["extra_artifact_dirs"], f"{tool_id}.extra_artifact_dirs"
                    )
                if "extra_path_roots" in cfg:
                    cur["extra_path_roots"] = self._validate_extra_dirs(
                        cfg["extra_path_roots"], f"{tool_id}.extra_path_roots"
                    )
                new_overlay["tools"][tool_id] = cur

        if "custom_tools" in patch:
            if not isinstance(patch["custom_tools"], list):
                raise ValueError("overlay.custom_tools 必须为数组")
            cleaned_custom: list[dict[str, str]] = []
            seen_ids: set[str] = set()
            for idx, item in enumerate(patch["custom_tools"]):
                if not isinstance(item, dict):
                    raise ValueError(f"custom_tools[{idx}] 必须为对象")
                mpath_raw = item.get("manifest")
                if not isinstance(mpath_raw, str) or not mpath_raw.strip():
                    raise ValueError(f"custom_tools[{idx}].manifest 必填")
                mpath = Path(mpath_raw.strip())
                if not mpath.is_absolute() or mpath.name.lower() != "web_manifest.json":
                    raise ValueError(f"仅接受指向 web_manifest.json 的绝对路径: {mpath_raw}")
                if not mpath.is_file():
                    raise ValueError(f"清单文件不存在: {mpath_raw}")
                manifest, errs = load_manifest_file(mpath)
                if manifest is None:
                    raise ValueError(f"外部清单校验失败: {'; '.join(errs)}")
                cid = manifest["id"]
                if cid in seen_ids:
                    raise ValueError(f"外部清单 ID 重复: {cid}")
                seen_ids.add(cid)
                cleaned_custom.append({"id": cid, "manifest": str(mpath.resolve())})
            new_overlay["custom_tools"] = cleaned_custom

        if "settings" in patch:
            if not isinstance(patch["settings"], dict):
                raise ValueError("overlay.settings 必须为对象")
            for k, v in patch["settings"].items():
                if k not in DEFAULT_SETTINGS:
                    continue
                if k == "theme":
                    if v not in {"system", "light", "dark"}:
                        raise ValueError("theme 必须为 system/light/dark")
                    new_overlay["settings"][k] = v
                elif k in {
                    "port",
                    "max_concurrent_tasks",
                    "sync_wait_ms",
                    "heartbeat_grace_sec",
                    "startup_idle_sec",
                    "audit_retention_days",
                    "audit_max_entries",
                }:
                    if not isinstance(v, int) or isinstance(v, bool):
                        raise ValueError(f"settings.{k} 必须为整数")
                    if k == "max_concurrent_tasks":
                        v = max(1, min(8, v))
                    elif k == "sync_wait_ms":
                        v = max(100, min(10000, v))
                    elif k == "heartbeat_grace_sec":
                        v = max(5, min(300, v))
                    elif k == "startup_idle_sec":
                        v = max(10, min(600, v))
                    elif k == "port":
                        v = max(1024, min(65535, v))
                    elif k == "audit_retention_days":
                        v = max(1, min(3650, v))
                    elif k == "audit_max_entries":
                        v = max(100, min(200000, v))
                    new_overlay["settings"][k] = v

        atomic_write_text(
            self.paths.overlay_path,
            json.dumps(new_overlay, ensure_ascii=False, indent=2),
        )
        with self._lock:
            self._overlay = new_overlay
        self.rescan(probe=False)
        return self.get_overlay()

    def _check_health(self, manifest: dict[str, Any], tool_dir: Path, *, probe: bool) -> dict[str, Any]:
        issues: list[str] = []
        src_path = (tool_dir / manifest["src_dir"]).resolve(strict=False)
        pkg_parts = manifest["package"].split(".")
        pkg_dir = src_path.joinpath(*pkg_parts)
        pkg_file = pkg_dir.with_suffix(".py")
        if not src_path.is_dir():
            issues.append(f"src_dir 不存在: {src_path}")
        elif not pkg_dir.is_dir() and not pkg_file.is_file():
            issues.append(f"未找到包模块 {manifest['package']}（检查 {src_path}）")

        if not issues and probe:
            env = build_child_env(tool_dir, manifest["src_dir"])
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                proc = subprocess.run(
                    [sys.executable, "-P", "-X", "utf8", "-B", "-m", manifest["package"], "--help"],
                    cwd=str(tool_dir),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=2,
                    check=False,
                    creationflags=creationflags,
                )
                if proc.returncode != 0:
                    err = proc.stderr.decode("utf-8", errors="replace").strip()[:160]
                    issues.append(f"--help 探测失败 (code={proc.returncode}): {err}")
            except subprocess.TimeoutExpired:
                issues.append("--help 探测超时 (2s)")
            except OSError as exc:
                issues.append(f"无法启动解释器探测: {exc}")

        return {"status": "error" if issues else "ok", "issues": issues}

    def _load_single(self, manifest_path: Path, source: str, *, probe: bool) -> dict[str, Any]:
        tool_dir = manifest_path.parent.resolve()
        manifest, errors = load_manifest_file(manifest_path)
        if manifest is None:
            fallback_id = tool_dir.name.lower().replace(" ", "-")
            return {
                "id": fallback_id,
                "source": source,
                "manifest_path": manifest_path.resolve(),
                "tool_dir": tool_dir,
                "manifest": None,
                "health": {"status": "error", "issues": errors},
            }
        health = self._check_health(manifest, tool_dir, probe=probe)
        return {
            "id": manifest["id"],
            "source": source,
            "manifest_path": manifest_path.resolve(),
            "tool_dir": tool_dir,
            "manifest": manifest,
            "health": health,
        }

    def rescan(self, *, probe: bool = False) -> list[dict[str, Any]]:
        """Discover tools/*/web_manifest.json under the framework root (skipping WadeCliHub) plus custom_tools."""
        discovered: dict[str, dict[str, Any]] = {}
        root = self.paths.discovery_root
        hub_dir = Path(__file__).resolve().parents[2]
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if not child.is_dir():
                    continue
                if child.resolve() == hub_dir:
                    continue
                manifest_path = child / "web_manifest.json"
                if not manifest_path.is_file():
                    continue
                rec = self._load_single(manifest_path, "discovered", probe=probe)
                discovered[rec["id"]] = rec

        with self._lock:
            custom_list = list(self._overlay.get("custom_tools") or [])

        for item in custom_list:
            mpath = Path(item.get("manifest", ""))
            if not mpath.is_file():
                cid = str(item.get("id") or "custom-invalid")
                discovered[cid] = {
                    "id": cid,
                    "source": "custom",
                    "manifest_path": mpath,
                    "tool_dir": mpath.parent,
                    "manifest": None,
                    "health": {"status": "error", "issues": [f"外部清单文件不存在: {mpath}"]},
                }
                continue
            rec = self._load_single(mpath, "custom", probe=probe)
            discovered[rec["id"]] = rec

        snapshots: dict[str, dict[str, tuple[bool, int, int]]] = {}
        for tid, rec in discovered.items():
            manifest = rec.get("manifest")
            if manifest and manifest.get("watch_paths"):
                snapshots[tid] = {
                    wp: _stat_signature(expand_path_template(wp)) for wp in manifest["watch_paths"]
                }

        with self._lock:
            self._tools = discovered
            self._watch_snapshots = snapshots

        return self.list_public_tools(include_removed=True)

    def get_tool_record(self, tool_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._tools.get(tool_id)

    def get_tool_overlay(self, tool_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._overlay.get("tools", {}).get(tool_id) or {})

    def get_effective_artifact_dirs(self, tool_id: str) -> list[str]:
        with self._lock:
            rec = self._tools.get(tool_id)
            ov = self._overlay.get("tools", {}).get(tool_id) or {}
        base = list((rec or {}).get("manifest", {}).get("artifact_dirs") or []) if rec and rec.get("manifest") else []
        extra = list(ov.get("extra_artifact_dirs") or [])
        return base + extra

    def get_effective_extra_path_roots(self, tool_id: str) -> list[str]:
        with self._lock:
            ov = self._overlay.get("tools", {}).get(tool_id) or {}
        return list(ov.get("extra_path_roots") or [])

    def _project_public(self, rec: dict[str, Any], ov: dict[str, Any], *, include_details: bool) -> dict[str, Any]:
        manifest = rec.get("manifest")
        removed = bool(ov.get("removed", False))
        hidden = bool(ov.get("hidden", False))
        disabled = bool(ov.get("disabled", False))
        alias = str(ov.get("alias") or "").strip()
        favorites = list(ov.get("favorites") or [])
        extra_artifact_dirs = list(ov.get("extra_artifact_dirs") or [])
        extra_path_roots = list(ov.get("extra_path_roots") or [])

        if manifest is None:
            return {
                "id": rec["id"],
                "name": alias or rec["id"],
                "raw_name": rec["id"],
                "description": "清单校验失败",
                "icon": "alert",
                "color": "#ef4444",
                "order": int(ov.get("order", 999)),
                "source": rec["source"],
                "health": rec["health"],
                "hidden": hidden,
                "disabled": disabled,
                "removed": removed,
                "alias": alias,
                "favorites": favorites,
                "extra_artifact_dirs": extra_artifact_dirs,
                "extra_path_roots": extra_path_roots,
                "command_count": 0,
                "groups": [],
                "commands": [],
                "workflows": [],
                "config_view": [],
                "log_files": [],
                "watch_paths": [],
            }

        exposed_commands = [public_command_dict(c) for c in manifest["commands"] if c.get("expose", True)]
        groups = compute_groups_with_fallback(manifest)
        out: dict[str, Any] = {
            "id": manifest["id"],
            "name": alias or manifest["name"],
            "raw_name": manifest["name"],
            "package": manifest["package"],
            "entry": manifest.get("entry"),
            "description": manifest["description"],
            "icon": manifest["icon"],
            "color": manifest["color"],
            "order": int(ov.get("order", manifest["order"])),
            "source": rec["source"],
            "health": rec["health"],
            "hidden": hidden,
            "disabled": disabled,
            "removed": removed,
            "alias": alias,
            "favorites": favorites,
            "extra_artifact_dirs": extra_artifact_dirs,
            "extra_path_roots": extra_path_roots,
            "artifact_dirs": list(manifest.get("artifact_dirs") or []),
            "command_count": len(exposed_commands),
            "groups": groups,
            "commands": exposed_commands,
        }
        if include_details:
            out["workflows"] = manifest.get("workflows", [])
            out["config_view"] = manifest.get("config_view", [])
            out["log_files"] = [
                {"id": lf["id"], "label": lf["label"], "format": lf["format"]}
                for lf in manifest.get("log_files", [])
            ]
            out["watch_paths"] = manifest.get("watch_paths", [])
        else:
            out["workflows"] = [
                {"id": w["id"], "label": w["label"], "description": w.get("description", "")}
                for w in manifest.get("workflows", [])
            ]
            out["config_view_count"] = len(manifest.get("config_view", []))
            out["log_files"] = [
                {"id": lf["id"], "label": lf["label"], "format": lf["format"]}
                for lf in manifest.get("log_files", [])
            ]
        return out

    def list_public_tools(self, *, include_removed: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = []
            for tid, rec in self._tools.items():
                ov = self._overlay.get("tools", {}).get(tid) or {}
                if ov.get("removed") and not include_removed:
                    continue
                items.append(self._project_public(rec, ov, include_details=False))
        items.sort(key=lambda x: (x["order"], x["id"]))
        return items

    def get_public_tool(self, tool_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._tools.get(tool_id)
            if rec is None:
                return None
            ov = self._overlay.get("tools", {}).get(tool_id) or {}
            return self._project_public(rec, ov, include_details=True)

    def poll_watch_paths(self) -> list[dict[str, Any]]:
        """Poll mtime/size/exists of watch_paths via os.stat and return changed tools."""
        changes: list[dict[str, Any]] = []
        with self._lock:
            for tid, rec in self._tools.items():
                ov = self._overlay.get("tools", {}).get(tid) or {}
                if ov.get("removed") or ov.get("disabled"):
                    continue
                manifest = rec.get("manifest")
                if not manifest or not manifest.get("watch_paths"):
                    continue
                prev = self._watch_snapshots.get(tid, {})
                curr: dict[str, tuple[bool, int, int]] = {}
                changed_paths: list[str] = []
                for wp in manifest["watch_paths"]:
                    sig = _stat_signature(expand_path_template(wp))
                    curr[wp] = sig
                    if wp in prev and prev[wp] != sig:
                        changed_paths.append(wp)
                self._watch_snapshots[tid] = curr
                if changed_paths:
                    changes.append({"tool": tid, "count": len(changed_paths)})
        return changes


class WatchPathMonitor:
    """Background daemon polling watch_paths every 3s while clients are connected."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        has_clients: Callable[[], bool],
        on_change: Callable[[dict[str, Any]], None],
        interval_sec: float = 3.0,
    ) -> None:
        self._registry = registry
        self._has_clients = has_clients
        self._on_change = on_change
        self._interval = interval_sec
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="wadehub-watcher", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        while not self._stop.wait(timeout=self._interval):
            if not self._has_clients():
                continue
            for evt in self._registry.poll_watch_paths():
                self._on_change(evt)
