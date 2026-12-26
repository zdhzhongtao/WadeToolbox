"""Safe managed-block injector and backup/rollback engine for ContextPack (`aicli pack inject`)."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..chat.redact import redact_chat_text
from ..paths import AppPaths
from .budget import compile_context_pack
from .models import (
    MAX_PACK_BACKUPS,
    PACK_MARKER_END,
    PACK_MARKER_START,
    PACK_TARGETS,
    TARGET_FILENAMES,
    PackBackupEntry,
    PackError,
)
from .scanner import estimate_tokens

_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _repo_slug(repo_path: Path) -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", repo_path.resolve().name.strip()).strip("-")
    return (cleaned[:48] or "repo").lower()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _make_redacted_diff(old_bytes: bytes | None, new_bytes: bytes, target_path: Path) -> str:
    old_text = old_bytes.decode("utf-8", errors="replace") if old_bytes is not None else ""
    new_text = new_bytes.decode("utf-8", errors="replace")
    diff_lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{target_path.name}",
        tofile=f"b/{target_path.name}",
    )
    return redact_chat_text("".join(diff_lines))


def _append_history(paths: AppPaths, entry: dict[str, Any]) -> None:
    paths.history_log_path.parent.mkdir(parents=True, exist_ok=True)
    safe_json = redact_chat_text(json.dumps(entry, ensure_ascii=False))
    with paths.history_log_path.open("a", encoding="utf-8") as fh:
        fh.write(safe_json + "\n")


def _prune_backups(backup_dir: Path, keep: int, protect: set[str] | None = None) -> None:
    if not backup_dir.exists():
        return
    protected = protect or set()
    dirs = sorted((p for p in backup_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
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


def create_pack_backup(
    paths: AppPaths,
    repo_slug: str,
    target: str,
    target_path: Path,
    *,
    protect_backup_ids: Iterable[str] = (),
) -> str | None:
    if not target_path.exists():
        return None
    backup_root = paths.pack_backup_dir_for(repo_slug)
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_id = f"{_timestamp_id()}-{target}"
    dest_dir = backup_root / backup_id
    suffix = 1
    while dest_dir.exists():
        backup_id = f"{_timestamp_id()}-{target}-{suffix}"
        dest_dir = backup_root / backup_id
        suffix += 1
    dest_dir.mkdir(parents=True, exist_ok=False)
    dest_file = dest_dir / target_path.name
    try:
        shutil.copy2(target_path, dest_file)
        if dest_file.stat().st_size != target_path.stat().st_size:
            raise RuntimeError("备份文件大小与原文件不一致")
        meta = {
            "backup_id": backup_id,
            "repo_slug": repo_slug,
            "target": target,
            "filename": target_path.name,
            "target_path": str(target_path),
            "created_at": _now_iso(),
        }
        (dest_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except BaseException:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise
    _prune_backups(backup_root, MAX_PACK_BACKUPS, protect=set(protect_backup_ids))
    return backup_id


def list_pack_backups(
    paths: AppPaths,
    repo_path: Path | str,
    *,
    target: str | None = None,
) -> list[PackBackupEntry]:
    slug = _repo_slug(Path(repo_path)) if isinstance(repo_path, (Path, str)) and (Path(repo_path).exists() or "\\" in str(repo_path) or "/" in str(repo_path)) else _SAFE_SLUG_RE.sub("-", str(repo_path).strip()).strip("-").lower()
    backup_root = paths.pack_backup_dir_for(slug)
    if not backup_root.exists():
        return []
    entries: list[PackBackupEntry] = []
    for d in sorted((p for p in backup_root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True):
        meta_path = d / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = {}
        entry_target = str(meta.get("target") or "")
        if target and entry_target != target:
            continue
        fname = str(meta.get("filename") or "")
        fpath = d / fname if fname else None
        if fpath is None or not fpath.is_file():
            files = [f for f in d.iterdir() if f.is_file() and f.name != "meta.json"]
            if not files:
                continue
            fpath = files[0]
        raw = fpath.read_bytes()
        entries.append(
            PackBackupEntry(
                backup_id=d.name,
                repo_slug=slug,
                target=entry_target,
                file_path=fpath,
                target_path=str(meta.get("target_path") or ""),
                size=fpath.stat().st_size,
                sha256=_sha256(raw),
                created_at=str(meta.get("created_at") or ""),
            )
        )
    return entries


def _wrap_block(markdown: str, *, budget: int) -> str:
    """Wrap compiled markdown inside start/end markers while staying within `budget` tokens."""
    body = redact_chat_text(markdown.strip())
    wrapped = f"{PACK_MARKER_START}\n{body}\n{PACK_MARKER_END}"
    if estimate_tokens(wrapped) <= budget:
        return wrapped
    marker_tok = estimate_tokens(f"{PACK_MARKER_START}\n\n{PACK_MARKER_END}")
    body_lines = body.splitlines()
    note = "\n\n> [受托管区块已按预算截断]"
    used = marker_tok + estimate_tokens(note)
    kept: list[str] = []
    for line in body_lines:
        t = estimate_tokens(line) + 1
        if used + t > budget:
            break
        kept.append(line)
        used += t
    wrapped = f"{PACK_MARKER_START}\n" + "\n".join(kept).rstrip() + note + f"\n{PACK_MARKER_END}"
    while kept and estimate_tokens(wrapped) > budget:
        kept.pop()
        wrapped = f"{PACK_MARKER_START}\n" + "\n".join(kept).rstrip() + note + f"\n{PACK_MARKER_END}"
    return wrapped


def merge_context_pack_bytes(
    orig_bytes: bytes | None,
    wrapped_block: str,
    target_path: Path,
) -> tuple[bytes, bytes, bytes, bool]:
    """Merge `wrapped_block` into `orig_bytes` preserving ALL bytes outside the managed block.

    Returns ``(new_bytes, expected_prefix_bytes, expected_suffix_bytes, changed)``.
    """
    start_b = PACK_MARKER_START.encode("utf-8")
    end_b = PACK_MARKER_END.encode("utf-8")

    if orig_bytes is None:
        new_b = (wrapped_block.replace("\r\n", "\n") + "\n").encode("utf-8")
        return new_b, b"", b"\n", True

    # Detect newline style from original bytes without decoding/re-encoding untouched regions
    nl_b = b"\r\n" if b"\r\n" in orig_bytes else b"\n"
    nl_str = "\r\n" if nl_b == b"\r\n" else "\n"
    norm_block_b = wrapped_block.replace("\r\n", "\n").replace("\n", nl_str).encode("utf-8")

    s_idx = orig_bytes.find(start_b)
    e_idx = orig_bytes.find(end_b)
    has_start = s_idx >= 0
    has_end = e_idx >= 0

    if has_start != has_end:
        raise PackError(f"{target_path} 的 ContextPack 受托管标记不成对，已拒绝修改")
    if has_start and has_end:
        if e_idx < s_idx:
            raise PackError(f"{target_path} 的 ContextPack 受托管标记顺序倒置，已拒绝修改")
        if orig_bytes.find(start_b, s_idx + 1) >= 0 or orig_bytes.find(end_b, e_idx + 1) >= 0:
            raise PackError(f"{target_path} 存在重复的 ContextPack 受托管标记，已拒绝修改")
        prefix_b = orig_bytes[:s_idx]
        suffix_b = orig_bytes[e_idx + len(end_b) :]
        new_b = prefix_b + norm_block_b + suffix_b
        return new_b, prefix_b, suffix_b, (new_b != orig_bytes)

    # Append to end of file while guaranteeing original bytes stay byte-identical
    if not orig_bytes:
        sep = b""
    elif orig_bytes.endswith(nl_b + nl_b):
        sep = b""
    elif orig_bytes.endswith(nl_b):
        sep = nl_b
    else:
        sep = nl_b + nl_b
    prefix_b = orig_bytes + sep
    suffix_b = nl_b
    new_b = prefix_b + norm_block_b + suffix_b
    return new_b, prefix_b, suffix_b, True


def _verify_outside_bytes(rb: bytes, expected_prefix: bytes, expected_suffix: bytes) -> list[str]:
    start_b = PACK_MARKER_START.encode("utf-8")
    end_b = PACK_MARKER_END.encode("utf-8")
    s_idx = rb.find(start_b)
    e_idx = rb.find(end_b)
    if s_idx < 0 or e_idx < 0 or e_idx < s_idx:
        return ["回读校验失败：受托管区块标记缺失或顺序倒置"]
    got_prefix = rb[:s_idx]
    got_suffix = rb[e_idx + len(end_b) :]
    if got_prefix != expected_prefix or got_suffix != expected_suffix:
        return ["回读校验失败：受托管区块之外的手写内容发生字节变更"]
    return []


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


def _resolve_targets(repo_path: Path, targets: Sequence[str] | None) -> list[str]:
    if targets:
        cleaned: list[str] = []
        for t in targets:
            norm = t.strip().lower()
            if not norm:
                continue
            if norm not in TARGET_FILENAMES:
                raise PackError(f"不支持的 inject 目标: {t}（可选: {', '.join(PACK_TARGETS)}）")
            if norm not in cleaned:
                cleaned.append(norm)
        return cleaned
    existing = [t for t in PACK_TARGETS if (repo_path / TARGET_FILENAMES[t]).is_file()]
    return existing if existing else list(PACK_TARGETS)


def inject_context_pack(
    paths: AppPaths,
    repo_path: Path,
    *,
    targets: Sequence[str] | None = None,
    budget: int = 8000,
    task: str = "",
    dry_run: bool = False,
    yes: bool = False,
    create: bool = False,
) -> dict[str, Any]:
    """Safely preview or inject the compiled ContextPack managed block into repo rules files."""
    resolved = Path(repo_path).resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise PackError(f"仓库目录不存在或不是文件夹: {repo_path}")

    selected = _resolve_targets(resolved, targets)
    compiled = compile_context_pack(resolved, budget=budget, task=task)
    wrapped = _wrap_block(compiled.markdown, budget=budget)
    slug = _repo_slug(resolved)

    results: list[dict[str, Any]] = []
    combined_diffs: list[str] = []
    all_ok = True
    applied_count = 0
    changed_count = 0

    for tid in selected:
        fname = TARGET_FILENAMES[tid]
        target_file = resolved / fname
        exists = target_file.is_file()
        if not exists and not create:
            results.append({
                "ok": True,
                "target": tid,
                "file": str(target_file),
                "status": "missing",
                "changed": False,
                "applied": False,
                "diff": "",
                "backup_id": None,
                "message": f"目标文件不存在，已跳过（如需新建请加 --create）: {fname}",
            })
            continue

        orig_bytes = target_file.read_bytes() if exists else None
        try:
            new_bytes, exp_prefix, exp_suffix, changed = merge_context_pack_bytes(
                orig_bytes, wrapped, target_file
            )
        except PackError as exc:
            all_ok = False
            results.append({
                "ok": False,
                "target": tid,
                "file": str(target_file),
                "status": "error",
                "changed": False,
                "applied": False,
                "diff": "",
                "backup_id": None,
                "message": str(exc),
                "errors": [str(exc)],
            })
            continue

        if not changed:
            results.append({
                "ok": True,
                "target": tid,
                "file": str(target_file),
                "status": "unchanged",
                "changed": False,
                "applied": False,
                "diff": "",
                "backup_id": None,
                "message": f"{fname} 受托管区块已是最新，无需写入",
            })
            continue

        changed_count += 1
        diff = _make_redacted_diff(orig_bytes, new_bytes, target_file)
        if diff:
            combined_diffs.append(f"=== {tid} ({fname}) ===\n{diff.rstrip()}")

        if dry_run or not yes:
            results.append({
                "ok": True,
                "target": tid,
                "file": str(target_file),
                "status": "preview",
                "changed": True,
                "applied": False,
                "diff": diff,
                "backup_id": None,
                "message": f"预览模式（未写入）：{fname} 将更新受托管区块（区块外内容字节不变）",
            })
            continue

        backup_id: str | None = None
        try:
            if exists:
                backup_id = create_pack_backup(paths, slug, tid, target_file)
        except Exception as exc:
            all_ok = False
            results.append({
                "ok": False,
                "target": tid,
                "file": str(target_file),
                "status": "error",
                "changed": True,
                "applied": False,
                "diff": diff,
                "backup_id": None,
                "message": f"备份失败，已中止写入 {fname}",
                "errors": [redact_chat_text(str(exc))],
            })
            continue

        try:
            _atomic_write_bytes(target_file, new_bytes)
            rb = target_file.read_bytes()
            verr = _verify_outside_bytes(rb, exp_prefix, exp_suffix)
        except Exception as exc:
            verr = [f"原子写入或回读失败: {exc}"]

        if verr:
            rolled = _rollback_from_bytes(target_file, orig_bytes)
            all_ok = False
            results.append({
                "ok": False,
                "target": tid,
                "file": str(target_file),
                "status": "error",
                "changed": True,
                "applied": False,
                "rolled_back": rolled,
                "diff": diff,
                "backup_id": backup_id,
                "message": f"校验失败，已{'还原' if rolled else '尝试还原'} {fname}",
                "errors": [redact_chat_text(e) for e in verr],
            })
            continue

        applied_count += 1
        try:
            _append_history(paths, {
                "time": _now_iso(),
                "action": "pack_inject",
                "repo": str(resolved),
                "target": tid,
                "file": str(target_file),
                "budget": budget,
                "estimated_tokens": estimate_tokens(wrapped),
                "backup_id": backup_id,
            })
        except Exception:
            pass
        results.append({
            "ok": True,
            "target": tid,
            "file": str(target_file),
            "status": "applied",
            "changed": True,
            "applied": True,
            "diff": diff,
            "backup_id": backup_id,
            "message": f"已更新 {fname} 受托管区块（备份: {backup_id or '首次创建'}）",
        })

    if dry_run or not yes:
        msg = f"预览模式（未写入）：{changed_count} 个目标文件待更新；确认写入请加 --yes"
    elif all_ok:
        msg = f"注入完成：实际写入 {applied_count} 个文件"
    else:
        msg = f"注入存在失败项：已写入 {applied_count} 个文件"

    return {
        "ok": all_ok,
        "repo_path": str(resolved),
        "repo_name": resolved.name,
        "repo_slug": slug,
        "budget": budget,
        "estimated_tokens": estimate_tokens(wrapped),
        "applied": bool(yes and not dry_run and applied_count > 0),
        "applied_count": applied_count,
        "changed_count": changed_count,
        "diff": "\n\n".join(combined_diffs),
        "results": results,
        "message": msg,
        "errors": [e for r in results for e in (r.get("errors") or [])],
    }


def restore_pack_backup(
    paths: AppPaths,
    repo_path: Path,
    target: str,
    backup_id: str | None = None,
    *,
    dry_run: bool = False,
    yes: bool = False,
) -> dict[str, Any]:
    """Restore a repository's `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` from pack backup history."""
    norm_target = target.strip().lower()
    if norm_target not in TARGET_FILENAMES:
        raise PackError(f"不支持的回滚目标: {target}（可选: {', '.join(PACK_TARGETS)}）")

    resolved = Path(repo_path).resolve()
    slug = _repo_slug(resolved)
    backups = list_pack_backups(paths, resolved, target=norm_target)
    if not backups:
        return {
            "ok": False,
            "repo_path": str(resolved),
            "target": norm_target,
            "applied": False,
            "changed": False,
            "message": f"{resolved.name}/{norm_target} 暂无可用 ContextPack 备份",
            "errors": ["未找到备份记录"],
        }

    chosen: PackBackupEntry | None = backups[0] if backup_id is None else next(
        (b for b in backups if b.backup_id == backup_id), None
    )
    if chosen is None:
        return {
            "ok": False,
            "repo_path": str(resolved),
            "target": norm_target,
            "applied": False,
            "changed": False,
            "message": f"未找到备份编号: {backup_id}",
            "errors": [f"未知备份编号: {backup_id}"],
        }

    target_file = Path(chosen.target_path) if chosen.target_path else (resolved / TARGET_FILENAMES[norm_target])
    backup_bytes = chosen.file_path.read_bytes()
    current_bytes = target_file.read_bytes() if target_file.exists() else None
    diff = _make_redacted_diff(current_bytes, backup_bytes, target_file)

    if current_bytes is not None and current_bytes == backup_bytes:
        return {
            "ok": True,
            "repo_path": str(resolved),
            "target": norm_target,
            "backup_id": chosen.backup_id,
            "target_path": str(target_file),
            "changed": False,
            "applied": False,
            "diff": "",
            "message": f"当前 {target_file.name} 已与备份 {chosen.backup_id} 字节一致",
            "errors": [],
        }

    if dry_run or not yes:
        return {
            "ok": True,
            "repo_path": str(resolved),
            "target": norm_target,
            "backup_id": chosen.backup_id,
            "target_path": str(target_file),
            "changed": True,
            "applied": False,
            "diff": diff,
            "message": f"预览回滚 {target_file.name} 到备份 {chosen.backup_id}（未写入）；确认请加 --yes",
            "errors": [],
        }

    pre_backup_id: str | None = None
    try:
        if target_file.exists():
            pre_backup_id = create_pack_backup(
                paths, slug, norm_target, target_file, protect_backup_ids=(chosen.backup_id,)
            )
        _atomic_write_bytes(target_file, backup_bytes)
        rb = target_file.read_bytes()
        if _sha256(rb) != chosen.sha256:
            rolled = _rollback_from_bytes(target_file, current_bytes)
            return {
                "ok": False,
                "repo_path": str(resolved),
                "target": norm_target,
                "backup_id": chosen.backup_id,
                "pre_restore_backup_id": pre_backup_id,
                "rolled_back": rolled,
                "message": "回滚校验失败，已自动还原当前状态",
                "errors": ["回滚后 SHA256 与备份不一致"],
            }
    except Exception as exc:
        rolled = _rollback_from_bytes(target_file, current_bytes)
        return {
            "ok": False,
            "repo_path": str(resolved),
            "target": norm_target,
            "backup_id": chosen.backup_id,
            "pre_restore_backup_id": pre_backup_id,
            "rolled_back": rolled,
            "message": "回滚写入失败",
            "errors": [redact_chat_text(str(exc))],
        }

    try:
        _append_history(paths, {
            "time": _now_iso(),
            "action": "pack_restore",
            "repo": str(resolved),
            "target": norm_target,
            "backup_id": chosen.backup_id,
            "pre_restore_backup_id": pre_backup_id,
        })
    except Exception:
        pass

    return {
        "ok": True,
        "repo_path": str(resolved),
        "target": norm_target,
        "backup_id": chosen.backup_id,
        "pre_restore_backup_id": pre_backup_id,
        "target_path": str(target_file),
        "changed": True,
        "applied": True,
        "diff": diff,
        "message": f"已回滚 {target_file.name} 到备份 {chosen.backup_id}（回滚前已备份为 {pre_backup_id}）",
        "errors": [],
    }
