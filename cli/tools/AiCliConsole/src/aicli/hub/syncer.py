"""Safe diff, external-modification guard, backup, atomic write, verify, rollback, and Skills sync."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..paths import AppPaths
from .models import (
    HUB_KINDS,
    HUB_MANAGED_META_FILE,
    MAX_HUB_BACKUPS,
    VALID_SKILL_MODES,
    FileSyncPlan,
    HubBackupEntry,
    HubError,
    McpServerSpec,
    SkillSpec,
    SkillSyncPlan,
    SyncItemResult,
)
from .redact import redact_hub_diff, redact_hub_text
from .store import (
    check_mcp_env_vars,
    check_skill,
    hash_skill_dir,
    list_hub_skills,
    list_rule_fragments,
    load_manifest,
    load_mcp_servers,
    render_rules,
)
from .targets import HUB_TARGETS, get_target_adapter, list_target_adapters
from .targets.base import _is_junction_or_symlink, _read_managed_meta, scan_skills_dir


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_path(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _timestamp_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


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


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.parent / f".{target_path.name}.aicli.{os.getpid()}.tmp"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp_path, target_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _make_masked_diff(old_bytes: bytes | None, new_bytes: bytes, target_path: Path) -> str:
    old_text = old_bytes.decode("utf-8", errors="replace") if old_bytes is not None else ""
    new_text = new_bytes.decode("utf-8", errors="replace")
    diff_lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{target_path.name}",
        tofile=f"b/{target_path.name}",
    )
    return redact_hub_diff("".join(diff_lines))


def _load_hub_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"files": {}}
    try:
        obj = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("files"), dict):
            return obj
    except Exception:
        pass
    return {"files": {}}


def _save_hub_state(state_path: Path, state: dict[str, Any]) -> None:
    _atomic_write_bytes(state_path, json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))


def _state_key(target: str, kind: str) -> str:
    return f"{target}:{kind}"


def _record_file_state(paths: AppPaths, target: str, kind: str, target_path: Path, content: bytes) -> None:
    st = target_path.stat()
    state = _load_hub_state(paths.hub_state_path)
    state["files"][_state_key(target, kind)] = {
        "path": str(target_path),
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "sha256": _sha256(content),
        "updated_at": _now_iso(),
    }
    _save_hub_state(paths.hub_state_path, state)


def check_hub_external_modification(paths: AppPaths, target: str, kind: str, target_path: Path) -> bool:
    if not target_path.exists():
        return False
    state = _load_hub_state(paths.hub_state_path)
    rec = state["files"].get(_state_key(target, kind))
    if not isinstance(rec, dict):
        return False
    if _norm_path(str(rec.get("path") or "")) != _norm_path(target_path):
        return False
    st = target_path.stat()
    if st.st_mtime_ns == rec.get("mtime_ns") and st.st_size == rec.get("size"):
        return False
    try:
        cur_hash = _sha256(target_path.read_bytes())
    except OSError:
        return True
    return cur_hash != rec.get("sha256")


def _append_history(paths: AppPaths, entry: dict[str, Any]) -> None:
    paths.history_log_path.parent.mkdir(parents=True, exist_ok=True)
    safe_json = redact_hub_text(json.dumps(entry, ensure_ascii=False))
    with paths.history_log_path.open("a", encoding="utf-8") as fh:
        fh.write(safe_json + "\n")


def _prune_backups(target_dir: Path, keep: int, protect: set[str] | None = None) -> None:
    if not target_dir.exists():
        return
    protected = protect or set()
    dirs = sorted((p for p in target_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    kept = 0
    for old_dir in dirs:
        if old_dir.name in protected:
            continue
        if kept < keep:
            kept += 1
            continue
        try:
            shutil.rmtree(old_dir)
        except OSError:
            pass


def create_hub_backup(
    paths: AppPaths,
    target: str,
    kind: str,
    target_path: Path,
    *,
    protect_backup_ids: Iterable[str] = (),
) -> str | None:
    if not target_path.exists():
        return None
    target_dir = paths.hub_backup_dir_for(target)
    target_dir.mkdir(parents=True, exist_ok=True)
    backup_id = f"{_timestamp_id()}-{kind}"
    dest_dir = target_dir / backup_id
    suffix = 1
    while dest_dir.exists():
        backup_id = f"{_timestamp_id()}-{kind}-{suffix}"
        dest_dir = target_dir / backup_id
        suffix += 1
    dest_dir.mkdir(parents=True, exist_ok=False)
    dest_file = dest_dir / target_path.name
    try:
        shutil.copy2(target_path, dest_file)
        size = dest_file.stat().st_size
        if size != target_path.stat().st_size:
            raise RuntimeError("备份文件大小与原文件不一致")
        digest = _sha256(dest_file.read_bytes())
        meta = {
            "backup_id": backup_id,
            "target": target,
            "kind": kind,
            "filename": target_path.name,
            "target_path": str(target_path),
            "size": size,
            "sha256": digest,
            "created_at": _now_iso(),
        }
        (dest_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except BaseException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    _prune_backups(target_dir, MAX_HUB_BACKUPS, protect=set(protect_backup_ids))
    return backup_id


def list_hub_backups(paths: AppPaths, target: str, *, kind: str | None = None) -> list[HubBackupEntry]:
    target_dir = paths.hub_backup_dir_for(target)
    if not target_dir.exists():
        return []
    entries: list[HubBackupEntry] = []
    for d in sorted((p for p in target_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        meta_path = d / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {}
        entry_kind = str(meta.get("kind") or ("rules" if d.name.endswith("-rules") else "mcp"))
        if kind and entry_kind != kind:
            continue
        fname = str(meta.get("filename") or "")
        fpath = d / fname if fname else None
        if fpath is None or not fpath.is_file():
            files = [f for f in d.iterdir() if f.is_file() and f.name != "meta.json"]
            if not files:
                continue
            fpath = files[0]
        size = fpath.stat().st_size
        meta_sha = meta.get("sha256")
        if isinstance(meta_sha, str) and len(meta_sha) == 64:
            digest = meta_sha
        else:
            digest = _sha256(fpath.read_bytes())
        entries.append(
            HubBackupEntry(
                backup_id=d.name,
                target=target,
                kind=entry_kind,
                file_path=fpath,
                target_path=str(meta.get("target_path") or ""),
                size=size,
                sha256=digest,
                created_at=str(meta.get("created_at") or ""),
            )
        )
    return entries


def _rollback_from_bytes(target_path: Path, old_bytes: bytes | None) -> bool:
    try:
        if old_bytes is None:
            if target_path.exists():
                target_path.unlink()
        else:
            _atomic_write_bytes(target_path, old_bytes)
        return True
    except Exception:
        return False


def apply_file_plan(
    paths: AppPaths,
    plan: FileSyncPlan,
    *,
    yes: bool = False,
    dry_run: bool = False,
    force: bool = False,
    override_write_bytes: bytes | None = None,
) -> SyncItemResult:
    """Preview or apply a file-level Hub sync plan with full backup/atomic-write/verify/rollback."""
    if plan.status == "unsupported":
        return SyncItemResult(
            ok=True, target=plan.target, kind=plan.kind, item="",
            status="unsupported", target_path=str(plan.path), message=plan.summary,
        )
    if plan.status == "missing":
        return SyncItemResult(
            ok=True, target=plan.target, kind=plan.kind, item="",
            status="missing", target_path=str(plan.path), message=plan.summary,
        )
    if plan.status == "error":
        return SyncItemResult(
            ok=False, target=plan.target, kind=plan.kind, item="",
            status="error", target_path=str(plan.path), message=plan.summary,
            errors=[plan.error or "未知错误"],
        )
    if plan.status == "unchanged" and override_write_bytes is None:
        return SyncItemResult(
            ok=True, target=plan.target, kind=plan.kind, item="",
            status="synced", changed=False, applied=False,
            target_path=str(plan.path), message=plan.summary,
        )

    assert plan.new_bytes is not None
    diff = _make_masked_diff(plan.original_bytes, plan.new_bytes, plan.path)
    ext_mod = check_hub_external_modification(paths, plan.target, plan.kind, plan.path)

    if dry_run or not yes:
        msg = "预览模式（未写入）；确认同步请加 --yes"
        if ext_mod:
            msg = "检测到目标文件已被外部修改；预览如上，确认覆盖请加 --yes --force"
        return SyncItemResult(
            ok=True, target=plan.target, kind=plan.kind, item="",
            status="drifted", changed=True, applied=False,
            target_path=str(plan.path), diff=diff, external_modified=ext_mod, message=msg,
        )

    if ext_mod and not force:
        return SyncItemResult(
            ok=False, target=plan.target, kind=plan.kind, item="",
            status="conflict", changed=True, applied=False,
            target_path=str(plan.path), diff=diff, external_modified=True,
            message="目标文件已被外部修改，请先查看差异再决定；确认覆盖请同时传入 --yes --force",
            errors=["检测到外部修改（mtime/hash 与上次 Hub 写入记录不一致）"],
        )

    backup_id: str | None = None
    try:
        backup_id = create_hub_backup(paths, plan.target, plan.kind, plan.path)
    except Exception as exc:
        return SyncItemResult(
            ok=False, target=plan.target, kind=plan.kind, item="",
            status="error", changed=True, applied=False,
            target_path=str(plan.path), diff=diff,
            message="备份失败，原文件未修改",
            errors=[redact_hub_text(f"备份失败，已中止写入: {exc}")],
        )

    bytes_to_write = override_write_bytes if override_write_bytes is not None else plan.new_bytes
    try:
        _atomic_write_bytes(plan.path, bytes_to_write)
    except Exception as exc:
        rolled_back = _rollback_from_bytes(plan.path, plan.original_bytes)
        return SyncItemResult(
            ok=False, target=plan.target, kind=plan.kind, item="",
            status="error", changed=True, applied=False,
            target_path=str(plan.path), diff=diff, backup_id=backup_id, rolled_back=rolled_back,
            message="原子写入失败，已尝试还原原文件",
            errors=[redact_hub_text(f"写入失败: {exc}")],
        )

    verify_errors: list[str] = []
    try:
        rb = plan.path.read_bytes()
    except Exception as exc:
        verify_errors = [f"回读文件失败: {exc}"]
        rb = b""
    if not verify_errors and plan.verify_fn is not None:
        verify_errors.extend(plan.verify_fn(rb))

    if verify_errors:
        rolled_back = _rollback_from_bytes(plan.path, plan.original_bytes)
        try:
            _append_history(paths, {
                "time": _now_iso(),
                "action": "hub_sync_failed_rollback",
                "target": plan.target,
                "kind": plan.kind,
                "backup_id": backup_id,
                "rolled_back": rolled_back,
                "errors": [redact_hub_text(e) for e in verify_errors],
            })
        except Exception:
            pass
        return SyncItemResult(
            ok=False, target=plan.target, kind=plan.kind, item="",
            status="error", changed=True, applied=False,
            target_path=str(plan.path), diff=diff, backup_id=backup_id, rolled_back=rolled_back,
            message="回读校验失败，已自动还原备份" if rolled_back else "回读校验失败，请手工恢复备份",
            errors=[redact_hub_text(e) for e in verify_errors],
        )

    post_errors: list[str] = []
    try:
        _record_file_state(paths, plan.target, plan.kind, plan.path, rb)
    except Exception as exc:
        post_errors.append(f"保存 Hub 状态失败: {exc}")
    try:
        _append_history(paths, {
            "time": _now_iso(),
            "action": "hub_sync",
            "target": plan.target,
            "kind": plan.kind,
            "path": str(plan.path),
            "managed_items": plan.managed_items,
            "unmanaged_preserved": len(plan.unmanaged_items),
            "backup_id": backup_id,
        })
    except Exception as exc:
        post_errors.append(f"追加历史日志失败: {exc}")

    msg = f"已同步 {plan.target}/{plan.kind}（备份: {backup_id or '首次创建'}）"
    if post_errors:
        msg += "；提示：" + "；".join(post_errors)
    return SyncItemResult(
        ok=True, target=plan.target, kind=plan.kind, item="",
        status="synced", changed=True, applied=True,
        target_path=str(plan.path), diff=diff, backup_id=backup_id,
        message=msg, errors=[redact_hub_text(e) for e in post_errors],
    )


def restore_hub_backup(
    paths: AppPaths,
    target: str,
    backup_id: str | None = None,
    *,
    kind: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Restore a target CLI's MCP or Rules file from Hub backup history."""
    adapter = get_target_adapter(target)
    backups = list_hub_backups(paths, target, kind=kind)
    if not backups:
        return {
            "ok": False, "target": target, "kind": kind or "", "applied": False, "changed": False,
            "message": f"{target} 暂无可用 Hub 备份", "errors": ["未找到备份记录"],
        }

    chosen: HubBackupEntry | None = None
    if backup_id is None:
        chosen = backups[0]
    else:
        for b in backups:
            if b.backup_id == backup_id:
                chosen = b
                break
    if chosen is None:
        return {
            "ok": False, "target": target, "kind": kind or "", "applied": False, "changed": False,
            "message": f"未找到备份编号: {backup_id}", "errors": [f"未知备份编号: {backup_id}"],
        }

    target_path = Path(chosen.target_path) if chosen.target_path else (
        adapter.rules_path(paths) if chosen.kind == "rules" else adapter.mcp_path(paths)
    )
    if target_path is None:
        return {
            "ok": False, "target": target, "kind": chosen.kind, "applied": False, "changed": False,
            "message": f"{target} 不支持 {chosen.kind} 文件回滚", "errors": ["目标路径不可用"],
        }

    backup_bytes = chosen.file_path.read_bytes()
    current_bytes = target_path.read_bytes() if target_path.exists() else None
    diff = _make_masked_diff(current_bytes, backup_bytes, target_path)
    ext_mod = check_hub_external_modification(paths, target, chosen.kind, target_path)

    if current_bytes is not None and current_bytes == backup_bytes:
        return {
            "ok": True, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
            "target_path": str(target_path), "changed": False, "applied": False, "diff": "",
            "message": f"当前 {target}/{chosen.kind} 已与备份 {chosen.backup_id} 字节一致，无需回滚",
            "errors": [],
        }

    if dry_run or not yes:
        msg = f"预览回滚 {target}/{chosen.kind} 到备份 {chosen.backup_id}（未写入）；确认请加 --yes"
        if ext_mod:
            msg = f"检测到外部修改；预览回滚 {target}/{chosen.kind} 到 {chosen.backup_id}；确认覆盖请加 --yes --force"
        return {
            "ok": True, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
            "target_path": str(target_path), "changed": True, "applied": False, "diff": diff,
            "external_modified": ext_mod, "message": msg, "errors": [],
        }

    if ext_mod and not force:
        return {
            "ok": False, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
            "target_path": str(target_path), "changed": True, "applied": False, "diff": diff,
            "external_modified": True,
            "message": "目标文件已被外部修改，请先查看差异再决定；确认覆盖请同时传入 --yes --force",
            "errors": ["检测到外部修改（mtime/hash 与上次 Hub 写入记录不一致）"],
        }

    pre_backup_id: str | None = None
    try:
        pre_backup_id = create_hub_backup(
            paths, target, chosen.kind, target_path, protect_backup_ids=(chosen.backup_id,)
        )
    except Exception as exc:
        return {
            "ok": False, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
            "target_path": str(target_path), "changed": True, "applied": False,
            "message": "回滚前备份失败，原文件未修改", "errors": [f"回滚前备份失败: {exc}"],
        }

    try:
        _atomic_write_bytes(target_path, backup_bytes)
        rb_bytes = target_path.read_bytes()
        if _sha256(rb_bytes) != chosen.sha256:
            rolled_back = _rollback_from_bytes(target_path, current_bytes)
            return {
                "ok": False, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
                "pre_restore_backup_id": pre_backup_id, "target_path": str(target_path),
                "changed": True, "applied": False, "rolled_back": rolled_back,
                "message": "回滚校验失败，已自动还原当前状态" if rolled_back else "回滚校验失败，请手工恢复备份",
                "errors": ["回滚后 SHA256 与备份不一致"],
            }
    except Exception as exc:
        rolled_back = _rollback_from_bytes(target_path, current_bytes)
        return {
            "ok": False, "target": target, "kind": chosen.kind, "backup_id": chosen.backup_id,
            "pre_restore_backup_id": pre_backup_id, "target_path": str(target_path),
            "changed": True, "applied": False, "rolled_back": rolled_back,
            "message": "回滚写入失败，已尝试还原当前状态", "errors": [redact_hub_text(str(exc))],
        }

    post_errors: list[str] = []
    try:
        _record_file_state(paths, target, chosen.kind, target_path, rb_bytes)
    except Exception as exc:
        post_errors.append(f"保存 Hub 状态失败: {exc}")
    try:
        _append_history(paths, {
            "time": _now_iso(),
            "action": "hub_restore",
            "target": target,
            "kind": chosen.kind,
            "backup_id": chosen.backup_id,
            "pre_restore_backup_id": pre_backup_id,
        })
    except Exception as exc:
        post_errors.append(f"追加历史日志失败: {exc}")

    return {
        "ok": True,
        "target": target,
        "kind": chosen.kind,
        "backup_id": chosen.backup_id,
        "pre_restore_backup_id": pre_backup_id,
        "target_path": str(target_path),
        "changed": True,
        "applied": True,
        "diff": diff,
        "message": f"已回滚 {target}/{chosen.kind} 到备份 {chosen.backup_id}（回滚前已备份为 {pre_backup_id}）",
        "errors": post_errors,
    }


def _same_volume(a: Path, b: Path) -> bool:
    drive_a = os.path.splitdrive(os.path.abspath(str(a)))[0].lower()
    drive_b = os.path.splitdrive(os.path.abspath(str(b)))[0].lower()
    return drive_a == drive_b


def _remove_link_only(path: Path) -> None:
    """Safely remove a junction or symlink WITHOUT touching target directory contents."""
    is_link, link_kind = _is_junction_or_symlink(path)
    if not is_link:
        raise HubError(f"拒绝以联接方式删除非联接目录: {path}")
    if os.name == "nt" and link_kind == "junction":
        os.rmdir(path)
    else:
        try:
            path.unlink()
        except OSError:
            os.rmdir(path)


def _create_junction(src: Path, dst: Path) -> tuple[bool, str]:
    """Create a Windows directory junction (no admin required). Returns (ok, error)."""
    if os.name != "nt":
        try:
            os.symlink(src, dst, target_is_directory=True)
            return True, ""
        except OSError as exc:
            return False, str(exc)
    if not _same_volume(src, dst):
        return False, "源目录与目标目录跨卷，无法创建 Junction"
    try:
        import _winapi  # type: ignore[import-not-found]

        create_junc = getattr(_winapi, "CreateJunction", None)
    except ImportError:
        create_junc = None
    if callable(create_junc):
        try:
            create_junc(str(src), str(dst))
            if bool(getattr(os.path, "isjunction", lambda _p: False)(dst)):
                return True, ""
        except OSError as exc:
            return False, str(exc)
    try:
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dst), str(src)],
            capture_output=True,
            text=True,
            encoding="mbcs",
            errors="replace",
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except OSError as exc:
        return False, str(exc)
    is_junc = bool(getattr(os.path, "isjunction", lambda _p: False)(dst))
    if proc.returncode == 0 and is_junc:
        return True, ""
    err = (proc.stderr or proc.stdout or f"mklink exit {proc.returncode}").strip()
    return False, err


def _copy_skill_mirror(src: Path, dst: Path, *, source_hash: str) -> None:
    """Atomically mirror a skill directory and write `.aicli-hub-managed.json` hash marker."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = dst.parent / f".{dst.name}.aicli.{os.getpid()}.tmp"
    old_bak = dst.parent / f".{dst.name}.aicli.{os.getpid()}.old"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)
    if old_bak.exists():
        shutil.rmtree(old_bak, ignore_errors=True)
    try:
        def _ignore(_cur: str, names: list[str]) -> list[str]:
            return [n for n in names if n == HUB_MANAGED_META_FILE]

        shutil.copytree(src, tmp_dir, ignore=_ignore)
        meta = {
            "managed_by": "aicli-hub",
            "mode": "mirror",
            "source_dir": str(src),
            "content_hash": source_hash,
            "synced_at": _now_iso(),
        }
        (tmp_dir / HUB_MANAGED_META_FILE).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # Swap into place
        if dst.exists() or _is_junction_or_symlink(dst)[0]:
            is_link, _ = _is_junction_or_symlink(dst)
            if is_link:
                _remove_link_only(dst)
            else:
                os.replace(dst, old_bak)
        os.replace(tmp_dir, dst)
        rb_hash, _ = hash_skill_dir(dst)
        if rb_hash != source_hash:
            raise RuntimeError("镜像回读哈希校验与 Hub 事实源不一致")
        if old_bak.exists():
            shutil.rmtree(old_bak, ignore_errors=True)
    except Exception:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if not dst.exists() and old_bak.exists():
            try:
                os.replace(old_bak, dst)
            except OSError:
                pass
        raise


def _plan_skill_for_target(
    paths: AppPaths,
    target: str,
    skill: SkillSpec,
    *,
    desired_mode: str,
) -> SkillSyncPlan:
    adapter = get_target_adapter(target)
    sdir = adapter.skills_dir(paths)
    if not adapter.capability.supports_skills or sdir is None:
        return SkillSyncPlan(
            target=target, name=skill.name, source_dir=skill.source_dir,
            dest_dir=Path(""), desired_mode=desired_mode, status="unsupported",
            summary=adapter.capability.notes or "该目标不支持 Skills 同步",
        )
    dst = sdir / skill.name
    src_real = _norm_path(os.path.realpath(skill.source_dir))
    is_link, link_kind = _is_junction_or_symlink(dst)
    if not dst.exists() and not is_link:
        return SkillSyncPlan(
            target=target, name=skill.name, source_dir=skill.source_dir,
            dest_dir=dst, desired_mode=desired_mode, status="missing",
            source_hash=skill.content_hash, summary=f"待创建 {desired_mode} -> {dst}",
        )
    if is_link:
        dst_real = _norm_path(os.path.realpath(dst))
        if dst_real == src_real:
            return SkillSyncPlan(
                target=target, name=skill.name, source_dir=skill.source_dir,
                dest_dir=dst, desired_mode=desired_mode, status="synced",
                current_mode=link_kind, source_hash=skill.content_hash,
                summary=f"已通过 {link_kind} 联接至 Hub",
            )
        return SkillSyncPlan(
            target=target, name=skill.name, source_dir=skill.source_dir,
            dest_dir=dst, desired_mode=desired_mode, status="conflict",
            current_mode=link_kind, source_hash=skill.content_hash, external_modified=True,
            summary=f"目标联接指向其他位置: {os.path.realpath(dst)}",
        )
    # Real directory
    meta = _read_managed_meta(dst)
    dst_hash, _ = hash_skill_dir(dst)
    if meta is not None:
        recorded_hash = str(meta.get("content_hash") or "")
        ext_mod = bool(recorded_hash and dst_hash != recorded_hash)
        if ext_mod:
            return SkillSyncPlan(
                target=target, name=skill.name, source_dir=skill.source_dir,
                dest_dir=dst, desired_mode=desired_mode, status="conflict",
                current_mode="mirror", source_hash=skill.content_hash, target_hash=dst_hash,
                external_modified=True,
                summary="目标镜像被外部修改（哈希与 .aicli-hub-managed.json 不一致）",
            )
        if dst_hash == skill.content_hash:
            return SkillSyncPlan(
                target=target, name=skill.name, source_dir=skill.source_dir,
                dest_dir=dst, desired_mode=desired_mode, status="synced",
                current_mode="mirror", source_hash=skill.content_hash, target_hash=dst_hash,
                summary="已镜像同步（哈希一致）",
            )
        return SkillSyncPlan(
            target=target, name=skill.name, source_dir=skill.source_dir,
            dest_dir=dst, desired_mode=desired_mode, status="drifted",
            current_mode="mirror", source_hash=skill.content_hash, target_hash=dst_hash,
            summary="Hub 事实源已更新，待刷新镜像",
        )
    # Unmanaged directory with same name
    return SkillSyncPlan(
        target=target, name=skill.name, source_dir=skill.source_dir,
        dest_dir=dst, desired_mode=desired_mode, status="conflict",
        current_mode="unmanaged", source_hash=skill.content_hash, target_hash=dst_hash,
        external_modified=True,
        summary="目标已存在同名非托管 Skill 目录",
    )


def _plan_skill_removal_for_target(
    paths: AppPaths,
    target: str,
    skill_name: str,
) -> SkillSyncPlan | None:
    """Plan safe removal of a disabled/untargeted Hub-managed skill (never touches unmanaged)."""
    adapter = get_target_adapter(target)
    sdir = adapter.skills_dir(paths)
    if not adapter.capability.supports_skills or sdir is None:
        return None
    dst = sdir / skill_name
    is_link, link_kind = _is_junction_or_symlink(dst)
    if not dst.exists() and not is_link:
        return None
    hub_src = paths.hub_skills_dir / skill_name
    if is_link:
        src_real = _norm_path(os.path.realpath(hub_src))
        dst_real = _norm_path(os.path.realpath(dst))
        if dst_real != src_real:
            return None
        return SkillSyncPlan(
            target=target,
            name=skill_name,
            source_dir=hub_src,
            dest_dir=dst,
            desired_mode="remove",
            status="drifted",
            current_mode=link_kind,
            summary="Skill 已停用或取消分发，待移除 Hub 联接",
        )
    if not dst.is_dir():
        return None
    meta = _read_managed_meta(dst)
    if meta is None:
        return None
    dst_hash, _ = hash_skill_dir(dst)
    recorded_hash = str(meta.get("content_hash") or "")
    ext_mod = bool(recorded_hash and dst_hash != recorded_hash)
    if ext_mod:
        return SkillSyncPlan(
            target=target,
            name=skill_name,
            source_dir=hub_src,
            dest_dir=dst,
            desired_mode="remove",
            status="conflict",
            current_mode="mirror",
            target_hash=dst_hash,
            external_modified=True,
            summary="Skill 已停用，但目标镜像已被外部修改（移除需 --force）",
        )
    return SkillSyncPlan(
        target=target,
        name=skill_name,
        source_dir=hub_src,
        dest_dir=dst,
        desired_mode="remove",
        status="drifted",
        current_mode="mirror",
        target_hash=dst_hash,
        summary="Skill 已停用或取消分发，待移除 Hub 托管镜像",
    )


def apply_skill_sync(
    paths: AppPaths,
    plan: SkillSyncPlan,
    *,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
    junction_fn: Callable[[Path, Path], tuple[bool, str]] | None = None,
) -> SyncItemResult:
    """Apply a single Skill sync plan (Junction preferred, fallback to managed mirror copy, or safe removal)."""
    if plan.status == "unsupported":
        return SyncItemResult(
            ok=True, target=plan.target, kind="skills", item=plan.name,
            status="unsupported", message=plan.summary,
        )
    if plan.status == "synced":
        return SyncItemResult(
            ok=True, target=plan.target, kind="skills", item=plan.name,
            status="synced", changed=False, applied=False,
            target_path=str(plan.dest_dir), mode=plan.current_mode, message=plan.summary,
        )
    if dry_run or not yes:
        return SyncItemResult(
            ok=True, target=plan.target, kind="skills", item=plan.name,
            status=plan.status, changed=True, applied=False,
            target_path=str(plan.dest_dir), mode=plan.desired_mode,
            external_modified=plan.external_modified,
            message=f"预览（未写入）: {plan.summary}" + ("（覆盖需 --force）" if plan.external_modified else ""),
        )
    if plan.status == "conflict" and not force:
        return SyncItemResult(
            ok=False, target=plan.target, kind="skills", item=plan.name,
            status="conflict", changed=True, applied=False,
            target_path=str(plan.dest_dir), mode=plan.current_mode,
            external_modified=True,
            message=f"{plan.summary}；确认覆盖请加 --yes --force",
            errors=[plan.summary],
        )

    if plan.desired_mode == "remove":
        try:
            is_link, _ = _is_junction_or_symlink(plan.dest_dir)
            if is_link:
                _remove_link_only(plan.dest_dir)
            elif plan.dest_dir.is_dir():
                shutil.rmtree(plan.dest_dir)
        except Exception as exc:
            return SyncItemResult(
                ok=False, target=plan.target, kind="skills", item=plan.name,
                status="error", changed=True, applied=False,
                target_path=str(plan.dest_dir),
                message=f"移除已停用 Skill 失败: {exc}", errors=[str(exc)],
            )
        return SyncItemResult(
            ok=True, target=plan.target, kind="skills", item=plan.name,
            status="synced", changed=True, applied=True,
            target_path=str(plan.dest_dir), mode="removed",
            message=f"已从 {plan.target} 移除停用/取消分发的 Skill '{plan.name}'",
        )

    plan.dest_dir.parent.mkdir(parents=True, exist_ok=True)
    maker = junction_fn or _create_junction
    fallback_note = ""
    old_bak: Path | None = None

    # Move existing conflict aside atomically when forced (never delete before replacement succeeds)
    if plan.dest_dir.exists() or _is_junction_or_symlink(plan.dest_dir)[0]:
        is_link, _ = _is_junction_or_symlink(plan.dest_dir)
        if is_link:
            _remove_link_only(plan.dest_dir)
        elif plan.desired_mode == "junction":
            candidate_bak = plan.dest_dir.parent / f".{plan.dest_dir.name}.aicli.{os.getpid()}.old"
            if candidate_bak.exists():
                if candidate_bak.is_dir() and not _is_junction_or_symlink(candidate_bak)[0]:
                    shutil.rmtree(candidate_bak, ignore_errors=True)
                else:
                    try:
                        candidate_bak.unlink()
                    except OSError:
                        pass
            os.replace(plan.dest_dir, candidate_bak)
            old_bak = candidate_bak

    def _restore_old_bak() -> None:
        if old_bak is not None and old_bak.exists() and not plan.dest_dir.exists():
            try:
                os.replace(old_bak, plan.dest_dir)
            except OSError:
                pass

    def _cleanup_old_bak() -> None:
        if old_bak is not None and old_bak.exists():
            try:
                if old_bak.is_dir() and not _is_junction_or_symlink(old_bak)[0]:
                    shutil.rmtree(old_bak, ignore_errors=True)
                else:
                    old_bak.unlink()
            except OSError:
                pass

    used_mode = ""
    if plan.desired_mode == "junction":
        ok_junc, err_junc = maker(plan.source_dir, plan.dest_dir)
        if ok_junc:
            used_mode = "junction"
        else:
            fallback_note = f"（Junction 不可用已回退镜像: {err_junc}）"

    if not used_mode:
        try:
            _copy_skill_mirror(plan.source_dir, plan.dest_dir, source_hash=plan.source_hash)
            used_mode = "mirror"
        except Exception as exc:
            _restore_old_bak()
            return SyncItemResult(
                ok=False, target=plan.target, kind="skills", item=plan.name,
                status="error", changed=True, applied=False,
                target_path=str(plan.dest_dir),
                message=f"镜像同步失败: {exc}", errors=[str(exc)],
            )

    _cleanup_old_bak()
    return SyncItemResult(
        ok=True, target=plan.target, kind="skills", item=plan.name,
        status="synced", changed=True, applied=True,
        target_path=str(plan.dest_dir), mode=used_mode,
        message=f"已同步 Skill '{plan.name}' → {plan.target} [{used_mode}]{fallback_note}",
    )


def _select_kinds(kind: str | None) -> list[str]:
    if kind is None:
        return list(HUB_KINDS)
    if kind not in HUB_KINDS:
        raise HubError(f"未知资产类型: {kind}（可选: {', '.join(HUB_KINDS)}）")
    return [kind]


def _resolve_profile(manifest: dict[str, Any], profile: str | None) -> str:
    return (profile or manifest.get("default_profile") or "default").strip() or "default"


def compute_status(
    paths: AppPaths,
    *,
    targets: Sequence[str] | None = None,
    kind: str | None = None,
    profile: str | None = None,
    manifest: dict[str, Any] | None = None,
    preloaded_hub_skills: list[SkillSpec] | None = None,
) -> dict[str, Any]:
    """Build the H-03 status matrix across targets and asset kinds without mutating anything."""
    mf = manifest if manifest is not None else load_manifest(paths)
    active_profile = _resolve_profile(mf, profile)
    skill_mode = str(mf.get("skill_sync_mode") or "junction")
    mcp_servers = load_mcp_servers(paths)
    managed_mcps = set(mf["managed"]["mcp_servers"]) | {s.name for s in mcp_servers}
    hub_skills = preloaded_hub_skills if preloaded_hub_skills is not None else list_hub_skills(paths, manifest=mf)
    managed_skills = set(mf["managed"]["skills"]) | {sk.name for sk in hub_skills}
    selected_targets = list(targets) if targets else list(HUB_TARGETS)
    selected_kinds = _select_kinds(kind)

    items: list[dict[str, Any]] = []
    target_summaries: list[dict[str, Any]] = []

    for ad in list_target_adapters(selected_targets):
        tid = ad.capability.id
        ts: dict[str, Any] = {
            "target": tid,
            "display_name": ad.capability.display_name,
            "mcp": "-",
            "skills": "-",
            "rules": "-",
        }

        if "mcp" in selected_kinds:
            desired = [s for s in mcp_servers if s.applies_to(tid, active_profile)]
            fp = ad.plan_mcp(paths, desired, managed_mcps)
            status_val = "synced" if fp.status == "unchanged" else ("drifted" if fp.status == "ready" else fp.status)
            ext_mod = False
            if fp.status == "ready" and fp.path.exists():
                ext_mod = check_hub_external_modification(paths, tid, "mcp", fp.path)
            if ext_mod:
                status_val = "conflict"
            ts["mcp"] = status_val
            items.append({
                "target": tid, "kind": "mcp", "item": "", "status": status_val,
                "path": str(fp.path) if fp.path else "",
                "managed": fp.managed_items, "unmanaged": fp.unmanaged_items,
                "external_modified": ext_mod, "summary": fp.summary,
            })

        if "skills" in selected_kinds:
            if not ad.capability.supports_skills:
                ts["skills"] = "unsupported"
                items.append({
                    "target": tid, "kind": "skills", "item": "", "status": "unsupported",
                    "path": "", "summary": ad.capability.notes or "不支持 Skills",
                })
            else:
                applicable = [sk for sk in hub_skills if sk.applies_to(tid)]
                applicable_names = {sk.name for sk in applicable}
                sdir = ad.skills_dir(paths)
                scanned = scan_skills_dir(sdir, compute_hashes=False)
                unmanaged = [x["name"] for x in scanned.get("skills") or [] if x["name"] not in applicable_names]
                statuses: list[str] = []
                for sk in applicable:
                    sp = _plan_skill_for_target(paths, tid, sk, desired_mode=skill_mode)
                    statuses.append(sp.status)
                    items.append({
                        "target": tid, "kind": "skills", "item": sk.name, "status": sp.status,
                        "path": str(sp.dest_dir), "mode": sp.current_mode or sp.desired_mode,
                        "external_modified": sp.external_modified, "summary": sp.summary,
                    })
                for sname in sorted(managed_skills - applicable_names):
                    rm_plan = _plan_skill_removal_for_target(paths, tid, sname)
                    if rm_plan is not None:
                        statuses.append(rm_plan.status)
                        items.append({
                            "target": tid, "kind": "skills", "item": rm_plan.name, "status": rm_plan.status,
                            "path": str(rm_plan.dest_dir), "mode": rm_plan.current_mode or "remove",
                            "external_modified": rm_plan.external_modified, "summary": rm_plan.summary,
                        })
                if not statuses:
                    ts["skills"] = f"unmanaged({len(unmanaged)})" if unmanaged else "synced"
                elif "conflict" in statuses:
                    ts["skills"] = "conflict"
                elif "drifted" in statuses or "missing" in statuses:
                    ts["skills"] = "drifted"
                else:
                    ts["skills"] = "synced"

        if "rules" in selected_kinds:
            rendered = render_rules(paths, tid, manifest=mf)
            try:
                fp = ad.plan_rules(paths, rendered["wrapped_block"], rendered["has_content"])
            except HubError as exc:
                rp = ad.rules_path(paths)
                ts["rules"] = "error"
                items.append({
                    "target": tid, "kind": "rules", "item": "", "status": "error",
                    "path": str(rp) if rp else "",
                    "has_content": rendered["has_content"],
                    "external_modified": False, "summary": str(exc),
                })
            else:
                status_val = "synced" if fp.status == "unchanged" else ("drifted" if fp.status == "ready" else fp.status)
                ext_mod = False
                if fp.status == "ready" and fp.path.exists():
                    ext_mod = check_hub_external_modification(paths, tid, "rules", fp.path)
                if ext_mod:
                    status_val = "conflict"
                ts["rules"] = status_val
                items.append({
                    "target": tid, "kind": "rules", "item": "", "status": status_val,
                    "path": str(fp.path) if fp.path else "",
                    "has_content": rendered["has_content"],
                    "external_modified": ext_mod, "summary": fp.summary,
                })

        target_summaries.append(ts)

    return {
        "ok": True,
        "hub_initialized": paths.hub_manifest_path.exists(),
        "profile": active_profile,
        "skill_sync_mode": skill_mode,
        "targets": target_summaries,
        "items": items,
    }


def compute_diff(
    paths: AppPaths,
    *,
    targets: Sequence[str] | None = None,
    kind: str | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Compute masked unified diffs (H-04) without modifying any file."""
    res = run_sync(paths, targets=targets, kind=kind, profile=profile, dry_run=True, yes=False)
    combined_diffs = [
        f"=== {r['target']}/{r['kind']}{'/' + r['item'] if r['item'] else ''} ===\n{r['diff'].rstrip()}"
        for r in res["results"]
        if r.get("diff")
    ]
    return {
        "ok": res["ok"],
        "profile": res["profile"],
        "results": [r for r in res["results"] if r.get("changed")],
        "diff": "\n\n".join(combined_diffs),
        "changed_count": sum(1 for r in res["results"] if r.get("changed")),
        "message": f"共 {sum(1 for r in res['results'] if r.get('changed'))} 项待同步变更（预览未写入）",
    }


def run_sync(
    paths: AppPaths,
    *,
    targets: Sequence[str] | None = None,
    kind: str | None = None,
    profile: str | None = None,
    skill_mode: str | None = None,
    dry_run: bool = False,
    yes: bool = False,
    force: bool = False,
    skill_filter: str | None = None,
    manifest_override: dict[str, Any] | None = None,
    junction_fn: Callable[[Path, Path], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Compile Hub source of truth and preview/apply across selected targets."""
    manifest = manifest_override if manifest_override is not None else load_manifest(paths)
    active_profile = _resolve_profile(manifest, profile)
    mode = (skill_mode or manifest.get("skill_sync_mode") or "junction").strip().lower()
    if mode not in VALID_SKILL_MODES:
        raise HubError(f"不支持的 skill 同步模式: {mode}（可选: junction / copy）")

    mcp_servers = load_mcp_servers(paths)
    managed_mcps = set(manifest["managed"]["mcp_servers"]) | {s.name for s in mcp_servers}
    hub_skills = list_hub_skills(paths, manifest=manifest)
    managed_skills = set(manifest["managed"]["skills"]) | {sk.name for sk in hub_skills}
    if skill_filter:
        hub_skills = [s for s in hub_skills if s.name == skill_filter]
        managed_skills = {s for s in managed_skills if s == skill_filter}

    selected_targets = list(targets) if targets else list(HUB_TARGETS)
    selected_kinds = _select_kinds(kind)
    results: list[dict[str, Any]] = []
    any_ext_mod = False
    all_ok = True
    combined_diffs: list[str] = []

    for ad in list_target_adapters(selected_targets):
        tid = ad.capability.id
        if "mcp" in selected_kinds:
            desired = [s for s in mcp_servers if s.applies_to(tid, active_profile)]
            fp = ad.plan_mcp(paths, desired, managed_mcps)
            r = apply_file_plan(paths, fp, yes=yes, dry_run=dry_run, force=force)
            results.append(r.to_dict())
            any_ext_mod = any_ext_mod or r.external_modified
            if not r.ok:
                all_ok = False
            if r.diff:
                combined_diffs.append(f"=== {tid}/mcp ===\n{r.diff.rstrip()}")

        if "skills" in selected_kinds:
            if not ad.capability.supports_skills:
                results.append(SyncItemResult(
                    ok=True, target=tid, kind="skills", item="",
                    status="unsupported", message=ad.capability.notes or "不支持 Skills 同步",
                ).to_dict())
            else:
                applicable = [sk for sk in hub_skills if sk.applies_to(tid)]
                applicable_names = {sk.name for sk in applicable}
                for sk in applicable:
                    sp = _plan_skill_for_target(paths, tid, sk, desired_mode=mode)
                    r = apply_skill_sync(paths, sp, dry_run=dry_run, yes=yes, force=force, junction_fn=junction_fn)
                    results.append(r.to_dict())
                    any_ext_mod = any_ext_mod or r.external_modified
                    if not r.ok:
                        all_ok = False
                for sname in sorted(managed_skills - applicable_names):
                    rm_plan = _plan_skill_removal_for_target(paths, tid, sname)
                    if rm_plan is not None:
                        r = apply_skill_sync(paths, rm_plan, dry_run=dry_run, yes=yes, force=force, junction_fn=junction_fn)
                        results.append(r.to_dict())
                        any_ext_mod = any_ext_mod or r.external_modified
                        if not r.ok:
                            all_ok = False

        if "rules" in selected_kinds:
            rendered = render_rules(paths, tid, manifest=manifest)
            fp = ad.plan_rules(paths, rendered["wrapped_block"], rendered["has_content"])
            r = apply_file_plan(paths, fp, yes=yes, dry_run=dry_run, force=force)
            results.append(r.to_dict())
            any_ext_mod = any_ext_mod or r.external_modified
            if not r.ok:
                all_ok = False
            if r.diff:
                combined_diffs.append(f"=== {tid}/rules ===\n{r.diff.rstrip()}")

    applied_count = sum(1 for r in results if r.get("applied"))
    changed_count = sum(1 for r in results if r.get("changed"))
    if dry_run or not yes:
        msg = f"预览模式（未写入）：共 {changed_count} 项变更待同步；确认执行请加 --yes"
        if any_ext_mod:
            msg += "（部分目标存在外部修改或冲突，覆盖需 --force）"
    elif all_ok:
        msg = f"同步完成：实际写入 {applied_count} 项"
    else:
        msg = f"同步存在失败/冲突项：已写入 {applied_count} 项"

    return {
        "ok": all_ok,
        "profile": active_profile,
        "skill_sync_mode": mode,
        "applied": bool(yes and not dry_run and applied_count > 0),
        "applied_count": applied_count,
        "changed_count": changed_count,
        "external_modified": any_ext_mod,
        "diff": "\n\n".join(combined_diffs),
        "results": results,
        "message": msg,
        "errors": [e for r in results for e in (r.get("errors") or [])],
    }


def build_hub_view(
    paths: AppPaths,
    *,
    profile: str | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    """Read-only aggregation payload for WadeCliHub's `hub-view` dashboard."""
    manifest = load_manifest(paths)
    active_profile = _resolve_profile(manifest, profile)
    mcps = load_mcp_servers(paths)
    skills: list[dict[str, Any]] = []
    skill_specs: list[SkillSpec] = []
    if paths.hub_skills_dir.exists():
        for child in sorted(paths.hub_skills_dir.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                chk = check_skill(child, manifest=manifest)
                skills.append(chk.to_dict())
                if chk.has_skill_md:
                    skill_specs.append(
                        SkillSpec(
                            name=chk.name,
                            source_dir=child,
                            description=chk.description,
                            enabled=chk.enabled,
                            targets=list(chk.targets),
                            content_hash=chk.content_hash,
                            file_count=chk.file_count,
                        )
                    )
    frags = [f.to_dict() for f in list_rule_fragments(paths, manifest=manifest)]
    status = compute_status(
        paths,
        targets=[target] if target else None,
        profile=active_profile,
        manifest=manifest,
        preloaded_hub_skills=skill_specs,
    )

    adapters = list_target_adapters()
    rules_previews: dict[str, Any] = {}
    for ad in adapters:
        if ad.capability.supports_rules:
            rules_previews[ad.capability.id] = render_rules(paths, ad.capability.id, manifest=manifest)
    preview_target = target or "claude"
    rendered_rules = rules_previews.get(preview_target) or render_rules(paths, preview_target, manifest=manifest)
    backups_by_target: dict[str, list[dict[str, Any]]] = {}
    for tid in HUB_TARGETS:
        backups_by_target[tid] = [b.to_dict() for b in list_hub_backups(paths, tid)]

    profiles_set = {"default"}
    for srv in mcps:
        for p in srv.profiles:
            if p:
                profiles_set.add(p)

    capabilities = [ad.capability.to_dict() for ad in adapters]
    env_check = check_mcp_env_vars(paths)

    return {
        "ok": True,
        "hub_initialized": paths.hub_manifest_path.exists(),
        "hub_dir": str(paths.hub_dir),
        "profile": active_profile,
        "profiles": sorted(profiles_set),
        "skill_sync_mode": manifest.get("skill_sync_mode", "junction"),
        "capabilities": capabilities,
        "matrix": status["targets"],
        "status_items": status["items"],
        "mcp_servers": [s.to_dict() for s in mcps],
        "env_check": env_check,
        "skills": skills,
        "rule_fragments": frags,
        "rules_preview": rendered_rules,
        "rules_previews": rules_previews,
        "backups": backups_by_target,
    }
