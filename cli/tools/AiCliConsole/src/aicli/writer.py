"""Controlled configuration writer: masked diff, external mtime guard, backup, atomic write, verify, rollback."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .format import mask_diff, redact_text
from .paths import AppPaths
from .secrets import strip_secret_transport_prefix
from .specs.base import WritePlan

MAX_BACKUPS_PER_TOOL = 20


@dataclass
class BackupEntry:
    backup_id: str
    tool: str
    file_path: Path
    size: int
    mtime_ns: int
    sha256: str


@dataclass
class WriteResult:
    ok: bool
    changed: bool
    applied: bool
    tool: str
    action: str  # "use" | "restore"
    target_path: str
    diff: str = ""
    backup_id: str | None = None
    pre_restore_backup_id: str | None = None
    external_modified: bool = False
    rolled_back: bool = False
    message: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "changed": self.changed,
            "applied": self.applied,
            "tool": self.tool,
            "action": self.action,
            "target_path": self.target_path,
            "diff": self.diff,
            "backup_id": self.backup_id,
            "pre_restore_backup_id": self.pre_restore_backup_id,
            "external_modified": self.external_modified,
            "rolled_back": self.rolled_back,
            "message": self.message,
            "errors": list(self.errors),
        }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_path(path: Path | str) -> str:
    """Case-insensitive normalized absolute path (Windows drive/dir casing must not bypass guards)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _replace_with_retry(src: Path, dst: Path, *, attempts: int = 3, delay: float = 0.05) -> None:
    """os.replace with brief retries for transient Windows sharing violations (AV/editor locks)."""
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


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def to_utc_iso_z(raw: Any) -> str:
    """Normalize an ISO timestamp (Z, +08:00, or naive local) to canonical UTC 'YYYY-MM-DDTHH:MM:SS.mmmZ'."""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _key_fingerprint_of(value: Any) -> str:
    if not value:
        return ""
    cleaned = strip_secret_transport_prefix(str(value)).strip()
    if not cleaned:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]


def _derive_history_key_meta(paths: AppPaths, tool: str, target_path: Path) -> dict[str, str]:
    """Best-effort extraction of key_fingerprint / profile_id / provider / model from written config."""
    meta = {"key_fingerprint": "", "profile_id": "", "provider": "", "model": ""}
    try:
        from .providers import load_catalog
        from .secrets import SecretStore
        from .specs import extract_probe_target

        providers, _presets = load_catalog(paths.config_path)
        store = SecretStore(paths.secrets_path)
        probe = extract_probe_target(tool, target_path, providers, store)
        raw_key = str(probe.get("api_key") or "").strip()
        meta["key_fingerprint"] = _key_fingerprint_of(raw_key)
        prov_obj = probe.get("provider")
        meta["provider"] = str(getattr(prov_obj, "id", "") or "")
        meta["model"] = str(probe.get("model") or "").strip()
        if meta["key_fingerprint"] and paths.keys_path.exists():
            # Match a profile for profile_id (prefer same tool with identical secret)
            reg = json.loads(paths.keys_path.read_text(encoding="utf-8-sig"))
            profiles = reg.get("profiles") if isinstance(reg, dict) else []
            same_tool_hit = ""
            any_hit = ""
            for p in profiles or []:
                if not isinstance(p, dict):
                    continue
                sname = str(p.get("secret_name") or f"key:{p.get('id')}")
                try:
                    sval = store.get(sname) or ""
                except Exception:
                    sval = ""
                if _key_fingerprint_of(sval) != meta["key_fingerprint"]:
                    continue
                if not any_hit:
                    any_hit = str(p.get("id") or "")
                if str(p.get("tool") or "") == tool and not same_tool_hit:
                    same_tool_hit = str(p.get("id") or "")
            meta["profile_id"] = same_tool_hit or any_hit
    except Exception:
        pass
    return meta


def iter_key_switch_history(paths: AppPaths) -> list[dict[str, Any]]:
    """Read history.jsonl and return normalized key-switch events sorted by tool & ts_utc (never contains secrets)."""
    out: list[dict[str, Any]] = []
    if not paths.history_log_path.exists():
        return out
    try:
        text = paths.history_log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        fp = str(obj.get("key_fingerprint") or "").strip()
        tool = str(obj.get("tool") or "").strip()
        if not fp or not tool:
            continue
        ts_utc = to_utc_iso_z(obj.get("ts") or obj.get("ts_utc") or obj.get("time"))
        if not ts_utc:
            continue
        out.append(
            {
                "ts_utc": ts_utc,
                "tool": tool,
                "key_fingerprint": fp,
                "profile_id": str(obj.get("profile_id") or ""),
                "provider": str(obj.get("provider") or ""),
                "model": str(obj.get("model") or ""),
                "action": str(obj.get("source_action") or obj.get("action") or ""),
            }
        )
    out.sort(key=lambda e: (e["tool"], e["ts_utc"]))
    return out


def _timestamp_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def make_masked_diff(
    old_bytes: bytes | None,
    new_bytes: bytes,
    target_path: Path,
    extra_secrets: Iterable[str] = (),
) -> str:
    old_text = old_bytes.decode("utf-8", errors="replace") if old_bytes is not None else ""
    new_text = new_bytes.decode("utf-8", errors="replace")
    diff_lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{target_path.name}",
        tofile=f"b/{target_path.name}",
    )
    return mask_diff("".join(diff_lines), extra_secrets=extra_secrets)


def _load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"files": {}}
    try:
        obj = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and isinstance(obj.get("files"), dict):
            return obj
    except Exception:
        pass
    return {"files": {}}


def _save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.parent / f".{state_path.name}.{os.getpid()}.tmp"
    data = json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
    try:
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _replace_with_retry(tmp, state_path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _record_file_state(paths: AppPaths, tool: str, target_path: Path, content: bytes) -> None:
    st = target_path.stat()
    state = _load_state(paths.state_path)
    state["files"][tool] = {
        "path": str(target_path),
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "sha256": _sha256(content),
        "updated_at": _now_iso(),
    }
    _save_state(paths.state_path, state)


def check_external_modification(paths: AppPaths, tool: str, target_path: Path) -> bool:
    """Return True if the file was modified externally since our last recorded write."""
    if not target_path.exists():
        return False
    state = _load_state(paths.state_path)
    rec = state["files"].get(tool)
    if not isinstance(rec, dict):
        return False
    if _norm_path(str(rec.get("path") or "")) != _norm_path(target_path):
        return False
    st = target_path.stat()
    if st.st_mtime_ns == rec.get("mtime_ns") and st.st_size == rec.get("size"):
        return False
    # Double-check content hash to avoid false positives when mtime touched identically
    try:
        cur_hash = _sha256(target_path.read_bytes())
    except OSError:
        return True
    return cur_hash != rec.get("sha256")


def _append_history(paths: AppPaths, entry: dict[str, Any], extra_secrets: Iterable[str] = ()) -> None:
    paths.history_log_path.parent.mkdir(parents=True, exist_ok=True)
    safe_json = redact_text(json.dumps(entry, ensure_ascii=False), extra_secrets=extra_secrets)
    with paths.history_log_path.open("a", encoding="utf-8") as fh:
        fh.write(safe_json + "\n")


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


def create_backup(
    paths: AppPaths,
    tool: str,
    target_path: Path,
    *,
    protect_backup_ids: Iterable[str] = (),
) -> str | None:
    """Copy `target_path` into `backups/<tool>/<timestamp>/<filename>` and prune older ones."""
    if not target_path.exists():
        return None
    tool_dir = paths.backup_dir_for(tool)
    tool_dir.mkdir(parents=True, exist_ok=True)
    backup_id = _timestamp_id()
    dest_dir = tool_dir / backup_id
    suffix = 1
    while dest_dir.exists():
        backup_id = f"{_timestamp_id()}-{suffix}"
        dest_dir = tool_dir / backup_id
        suffix += 1
    dest_dir.mkdir(parents=True, exist_ok=False)
    dest_file = dest_dir / target_path.name
    try:
        shutil.copy2(target_path, dest_file)
        # Verify backup byte count matches
        if dest_file.stat().st_size != target_path.stat().st_size:
            raise RuntimeError("备份文件大小与原文件不一致")
    except BaseException:
        # Never leave an orphan/partial backup directory behind
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    _prune_backups(tool_dir, MAX_BACKUPS_PER_TOOL, protect=set(protect_backup_ids))
    return backup_id


def _prune_backups(tool_dir: Path, keep: int, protect: set[str] | None = None) -> None:
    if not tool_dir.exists():
        return
    protected = protect or set()
    dirs = sorted((p for p in tool_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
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


def list_backups(paths: AppPaths, tool: str) -> list[BackupEntry]:
    tool_dir = paths.backup_dir_for(tool)
    if not tool_dir.exists():
        return []
    entries: list[BackupEntry] = []
    for d in sorted((p for p in tool_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        files = [f for f in d.iterdir() if f.is_file()]
        if not files:
            continue
        f = files[0]
        raw = f.read_bytes()
        st = f.stat()
        entries.append(
            BackupEntry(
                backup_id=d.name,
                tool=tool,
                file_path=f,
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                sha256=_sha256(raw),
            )
        )
    return entries


def _record_post_write(
    paths: AppPaths,
    tool: str,
    target_path: Path,
    content: bytes,
    history_entry: dict[str, Any],
    extra_secrets: Iterable[str] = (),
) -> list[str]:
    """Best-effort state/history bookkeeping after a successful config write."""
    errs: list[str] = []
    try:
        _record_file_state(paths, tool, target_path, content)
    except Exception as exc:
        errs.append(f"保存写入状态失败（下次可能提示外部修改）: {exc}")
    try:
        _append_history(paths, history_entry, extra_secrets=extra_secrets)
    except Exception as exc:
        errs.append(f"追加历史日志失败: {exc}")
    return errs


def apply_write_plan(
    paths: AppPaths,
    plan: WritePlan,
    *,
    yes: bool = False,
    dry_run: bool = False,
    force: bool = False,
    override_write_bytes: bytes | None = None,
    extra_verify_fn: Callable[[bytes], list[str]] | None = None,
    history_action: str | None = None,
) -> WriteResult:
    """Preview or apply a `WritePlan` with full backup/atomic-write/verify/rollback guarantees."""
    target = plan.config_path
    old_bytes = plan.original_bytes
    new_bytes = plan.new_bytes
    primary_changed = not (old_bytes is not None and old_bytes == new_bytes and override_write_bytes is None)
    changed_companions = [
        cw for cw in plan.companion_writes
        if not (cw.original_bytes is not None and cw.original_bytes == cw.new_bytes)
    ]

    diff_parts: list[str] = []
    if primary_changed:
        d = make_masked_diff(old_bytes, new_bytes, target, extra_secrets=plan.extra_secrets)
        if d:
            diff_parts.append(d)
    for cw in changed_companions:
        cd = make_masked_diff(cw.original_bytes, cw.new_bytes, cw.path, extra_secrets=plan.extra_secrets)
        if cd:
            diff_parts.append(cd)
    diff = "\n".join(diff_parts)

    if not primary_changed and not changed_companions:
        return WriteResult(
            ok=True,
            changed=False,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff="",
            message="已是该预设，无需写入",
        )

    ext_mod = check_external_modification(paths, plan.tool, target)

    if dry_run or not yes:
        msg = "预览模式（未写入）；确认写入请加 --yes"
        if ext_mod:
            msg = "检测到配置已被外部修改（可能来自旧脚本或手动编辑）；预览如上，确认覆盖请加 --yes --force"
        return WriteResult(
            ok=True,
            changed=True,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff=diff,
            external_modified=ext_mod,
            message=msg,
        )

    if ext_mod and not force:
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff=diff,
            external_modified=True,
            message="配置已被外部修改，请先查看差异再决定；如确认覆盖请同时传入 --yes --force",
            errors=["检测到外部修改（mtime/hash 与上次写入记录不一致）"],
        )

    # Step 3: backup original file (and any existing changed companions in companions/ subdir)
    backup_id: str | None = None
    try:
        backup_id = create_backup(paths, plan.tool, target)
        if changed_companions:
            comp_backup_id = backup_id or _timestamp_id()
            for cw in changed_companions:
                if cw.path.exists():
                    comp_dir = paths.backup_dir_for(plan.tool) / comp_backup_id / "companions"
                    comp_dir.mkdir(parents=True, exist_ok=True)
                    dest_comp = comp_dir / cw.path.name
                    shutil.copy2(cw.path, dest_comp)
                    if dest_comp.stat().st_size != cw.path.stat().st_size:
                        raise RuntimeError(f"伴随文件备份大小不一致: {cw.path.name}")
    except Exception as exc:
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff=diff,
            errors=[redact_text(f"备份失败，已中止写入: {exc}", plan.extra_secrets)],
            message="备份失败，原文件未修改",
        )

    # Step 4-5: atomic write (primary + changed companions)
    bytes_to_write = override_write_bytes if override_write_bytes is not None else new_bytes
    written_primary = False
    written_companions: list[Any] = []
    try:
        if primary_changed or override_write_bytes is not None:
            _atomic_write_bytes(target, bytes_to_write)
            written_primary = True
        for cw in changed_companions:
            _atomic_write_bytes(cw.path, cw.new_bytes)
            written_companions.append(cw)
    except Exception as exc:
        rolled_back = True
        if written_primary:
            rolled_back = _rollback_from_bytes(target, old_bytes) and rolled_back
        for cw in reversed(written_companions):
            rolled_back = _rollback_from_bytes(cw.path, cw.original_bytes) and rolled_back
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff=diff,
            backup_id=backup_id,
            rolled_back=rolled_back,
            errors=[redact_text(f"写入失败: {exc}", plan.extra_secrets)],
            message="原子写入失败，已尝试还原原文件",
        )

    # Step 6: read-back parse & verify (primary + companions)
    verify_errors: list[str] = []
    try:
        rb = target.read_bytes()
    except Exception as exc:
        verify_errors = [f"回读文件失败: {exc}"]
        rb = b""

    if not verify_errors and plan.verify_fn is not None:
        verify_errors.extend(plan.verify_fn(rb))
    if not verify_errors and extra_verify_fn is not None:
        verify_errors.extend(extra_verify_fn(rb))
    if not verify_errors:
        for cw in changed_companions:
            try:
                cw_rb = cw.path.read_bytes()
            except Exception as exc:
                verify_errors.append(f"回读伴随文件失败 ({cw.path.name}): {exc}")
                break
            if cw.verify_fn is not None:
                verify_errors.extend(cw.verify_fn(cw_rb))
                if verify_errors:
                    break

    if verify_errors:
        rolled_back = True
        if written_primary:
            rolled_back = _rollback_from_bytes(target, old_bytes) and rolled_back
        for cw in reversed(written_companions):
            rolled_back = _rollback_from_bytes(cw.path, cw.original_bytes) and rolled_back
        try:
            _append_history(
                paths,
                {
                    "time": _now_iso(),
                    "action": "use_failed_rollback",
                    "tool": plan.tool,
                    "preset": plan.preset_name,
                    "backup_id": backup_id,
                    "rolled_back": rolled_back,
                    "errors": [redact_text(e, plan.extra_secrets) for e in verify_errors],
                },
                extra_secrets=plan.extra_secrets,
            )
        except Exception:
            pass
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=plan.tool,
            action="use",
            target_path=str(target),
            diff=diff,
            backup_id=backup_id,
            rolled_back=rolled_back,
            errors=[redact_text(e, plan.extra_secrets) for e in verify_errors],
            message="回读校验失败，已自动还原备份" if rolled_back else "回读校验失败，自动还原未完全成功，请手工恢复备份",
        )

    # Step 7: record state + masked history (write already succeeded; bookkeeping errors are surfaced)
    key_meta = _derive_history_key_meta(paths, plan.tool, target)
    extra_secrets_for_log = list(plan.extra_secrets)
    post_errors = _record_post_write(
        paths,
        plan.tool,
        target,
        rb,
        {
            "time": _now_iso(),
            "ts": _utc_now_iso(),
            "action": "use",
            "source_action": history_action or "use",
            "tool": plan.tool,
            "preset": plan.preset_name,
            "key_fingerprint": key_meta["key_fingerprint"],
            "profile_id": key_meta["profile_id"],
            "provider": key_meta["provider"],
            "model": key_meta["model"],
            "config_path": str(target),
            "old": plan.old_summary,
            "new": plan.new_summary,
            "secret_status": plan.secret_status,
            "backup_id": backup_id,
        },
        extra_secrets_for_log,
    )
    message = f"已切换 {plan.tool} → {plan.preset_name}（备份编号: {backup_id or '首次创建'}）"
    if post_errors:
        message += "；提示：" + "；".join(post_errors)
    return WriteResult(
        ok=True,
        changed=True,
        applied=True,
        tool=plan.tool,
        action="use",
        target_path=str(target),
        diff=diff,
        backup_id=backup_id,
        message=message,
        errors=[redact_text(e, plan.extra_secrets) for e in post_errors],
    )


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


def restore_backup(
    paths: AppPaths,
    tool: str,
    backup_id: str | None = None,
    *,
    yes: bool = False,
    dry_run: bool = False,
    force: bool = False,
    extra_secrets: Iterable[str] = (),
) -> WriteResult:
    """Restore target CLI config from the latest or specified backup, backing up current state first."""
    target = paths.config_for(tool)
    backups = list_backups(paths, tool)
    if not backups:
        return WriteResult(
            ok=False,
            changed=False,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            message=f"{tool} 暂无可用备份",
            errors=["未找到备份记录"],
        )

    chosen: BackupEntry | None = None
    if backup_id is None:
        chosen = backups[0]
    else:
        for b in backups:
            if b.backup_id == backup_id:
                chosen = b
                break
    if chosen is None:
        return WriteResult(
            ok=False,
            changed=False,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            message=f"未找到备份编号: {backup_id}",
            errors=[f"未知备份编号: {backup_id}"],
        )

    backup_bytes = chosen.file_path.read_bytes()
    current_bytes = target.read_bytes() if target.exists() else None
    diff = make_masked_diff(current_bytes, backup_bytes, target, extra_secrets=extra_secrets)
    ext_mod = check_external_modification(paths, tool, target)

    if current_bytes is not None and current_bytes == backup_bytes:
        return WriteResult(
            ok=True,
            changed=False,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            backup_id=chosen.backup_id,
            message=f"当前配置已与备份 {chosen.backup_id} 字节一致，无需回滚",
        )

    if dry_run or not yes:
        msg = f"预览回滚到备份 {chosen.backup_id}（未写入）；确认回滚请加 --yes"
        if ext_mod:
            msg = (
                f"检测到配置已被外部修改；预览回滚到备份 {chosen.backup_id}（未写入）；"
                "确认覆盖请加 --yes --force"
            )
        return WriteResult(
            ok=True,
            changed=True,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            diff=diff,
            backup_id=chosen.backup_id,
            external_modified=ext_mod,
            message=msg,
        )

    if ext_mod and not force:
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            diff=diff,
            backup_id=chosen.backup_id,
            external_modified=True,
            message="配置已被外部修改，请先查看差异再决定；如确认覆盖请同时传入 --yes --force",
            errors=["检测到外部修改（mtime/hash 与上次写入记录不一致）"],
        )

    # Backup current state before restoring (even if current file is corrupted).
    # Protect the backup being restored so pruning cannot delete it when restoring the oldest one.
    pre_backup_id: str | None = None
    try:
        pre_backup_id = create_backup(paths, tool, target, protect_backup_ids=(chosen.backup_id,))
    except Exception as exc:
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            backup_id=chosen.backup_id,
            errors=[f"回滚前备份当前状态失败: {exc}"],
            message="回滚前备份失败，原文件未修改",
        )

    try:
        _atomic_write_bytes(target, backup_bytes)
        rb_bytes = target.read_bytes()
        if _sha256(rb_bytes) != chosen.sha256:
            rolled_back = _rollback_from_bytes(target, current_bytes)
            return WriteResult(
                ok=False,
                changed=True,
                applied=False,
                tool=tool,
                action="restore",
                target_path=str(target),
                backup_id=chosen.backup_id,
                pre_restore_backup_id=pre_backup_id,
                rolled_back=rolled_back,
                errors=["回滚后 SHA256 校验与备份不一致，已尝试还原当前状态"],
                message=(
                    "回滚校验失败，已自动还原当前状态"
                    if rolled_back
                    else "回滚校验失败，且还原当前状态失败，请手工恢复备份"
                ),
            )
    except Exception as exc:
        rolled_back = _rollback_from_bytes(target, current_bytes)
        return WriteResult(
            ok=False,
            changed=True,
            applied=False,
            tool=tool,
            action="restore",
            target_path=str(target),
            backup_id=chosen.backup_id,
            pre_restore_backup_id=pre_backup_id,
            rolled_back=rolled_back,
            errors=[f"回滚写入失败: {exc}"],
            message=(
                "回滚失败，已尝试还原当前状态"
                if rolled_back
                else "回滚失败，且还原当前状态失败，请手工恢复备份"
            ),
        )

    key_meta = _derive_history_key_meta(paths, tool, target)
    post_errors = _record_post_write(
        paths,
        tool,
        target,
        rb_bytes,
        {
            "time": _now_iso(),
            "ts": _utc_now_iso(),
            "action": "restore",
            "source_action": "restore",
            "tool": tool,
            "key_fingerprint": key_meta["key_fingerprint"],
            "profile_id": key_meta["profile_id"],
            "provider": key_meta["provider"],
            "model": key_meta["model"],
            "config_path": str(target),
            "backup_id": chosen.backup_id,
            "pre_restore_backup_id": pre_backup_id,
        },
        extra_secrets,
    )
    message = f"已回滚 {tool} 到备份 {chosen.backup_id}（回滚前状态已备份为 {pre_backup_id}）"
    if post_errors:
        message += "；提示：" + "；".join(post_errors)
    return WriteResult(
        ok=True,
        changed=True,
        applied=True,
        tool=tool,
        action="restore",
        target_path=str(target),
        diff=diff,
        backup_id=chosen.backup_id,
        pre_restore_backup_id=pre_backup_id,
        message=message,
        errors=[redact_text(e, extra_secrets) for e in post_errors],
    )
