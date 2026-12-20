"""安全执行引擎：路径硬边界、备份 zip、隔离区、原子写、幂等日志与回滚。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from typing import Any
import zipfile

from .config import VaultConfig
from .utils import (
    atomic_write_bytes,
    atomic_write_json,
    norm_rel_path,
    now_iso,
    now_stamp,
    read_json,
    sha256_bytes,
    sha256_file,
)


class SafetyError(RuntimeError):
    """违反安全红线或校验失败时抛出。"""


def ensure_in_vault_writable(vault_root: Path, target: Path) -> Path:
    """强制校验目标路径解析后必须严格位于库根之内，且不在 .obsidian 下。"""
    resolved_root = vault_root.resolve()
    resolved_target = target.resolve()

    if resolved_target == resolved_root:
        raise SafetyError(f"拒绝写入库根目录本身: {resolved_target}")

    try:
        rel = resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise SafetyError(
            f"路径越界，拒绝写入库根之外: {resolved_target} (vault={resolved_root})"
        ) from exc

    # 大小写不敏感拦截 .obsidian（防止 Windows 下 .OBSIDIAN 绕过）
    for part in rel.parts:
        if part.lower() == ".obsidian":
            raise SafetyError(f"硬边界拦截：.obsidian 目录严格只读，拒绝写入 {resolved_target}")

    return resolved_target


def ensure_rel_in_vault_writable(vault_root: Path, rel_path: str) -> Path:
    clean = norm_rel_path(rel_path)
    if not clean or clean.startswith("../") or "/../" in f"/{clean}/":
        raise SafetyError(f"非法相对路径（含越界片段）: {rel_path}")
    # 同时拦截原始相对路径里的 .obsidian（防止符号链接场景绕过）
    for part in clean.split("/"):
        if part.lower() == ".obsidian":
            raise SafetyError(f"硬边界拦截：.obsidian 目录严格只读，拒绝写入 {rel_path}")
    target = vault_root / Path(clean)
    return ensure_in_vault_writable(vault_root, target)


def ensure_in_data_dir(data_dir: Path, target: Path) -> Path:
    resolved_data = data_dir.resolve()
    resolved_target = target.resolve()
    try:
        resolved_target.relative_to(resolved_data)
    except ValueError as exc:
        raise SafetyError(f"工具输出路径越界: {resolved_target} (data_dir={resolved_data})") from exc
    return resolved_target


def append_log(cfg: VaultConfig, event: dict[str, Any]) -> None:
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = cfg.logs_dir / "operations.jsonl"
    record = {"timestamp": now_iso(), **event}
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_applied_ids(cfg: VaultConfig) -> set[str]:
    """读取操作日志中的 action_id + plan_id 组合，支撑幂等跳过。

    按时间顺序回放：apply_action/ok 加入，apply_action_rollback 移除
    （回退/还原后该计划项不再视为已完成，可被再次执行）。
    """
    log_file = cfg.logs_dir / "operations.jsonl"
    done: set[str] = set()
    if not log_file.is_file():
        return done
    with log_file.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            event = rec.get("event")
            if event == "apply_action" and rec.get("status") == "ok":
                key = f"{rec.get('plan_id','')}|{rec.get('action_id','')}"
                done.add(key)
            elif event == "apply_action_rollback":
                plan_id = str(rec.get("plan_id", ""))
                action_ids = rec.get("action_ids") or []
                if isinstance(action_ids, str):
                    action_ids = [s for s in action_ids.split(",") if s]
                for aid in action_ids:
                    done.discard(f"{plan_id}|{aid}")
    return done


def apply_edits_to_text(text: str, edits: list[dict[str, Any]]) -> str:
    """按 start/end 逆序应用文本替换，或执行整文件替换/BOM 剥离。"""
    result = text
    # 若包含 full_replace 直接替换
    full_edits = [e for e in edits if e.get("type") == "full_replace"]
    if full_edits:
        return str(full_edits[-1]["new_text"])

    span_edits = [e for e in edits if "start" in e and "end" in e]
    # 校验不重叠并逆序应用
    sorted_edits = sorted(span_edits, key=lambda e: (int(e["start"]), int(e["end"])), reverse=True)
    prev_start: int | None = None
    for edit in sorted_edits:
        s = int(edit["start"])
        e = int(edit["end"])
        old_val = edit.get("old_text")
        new_val = str(edit["new_text"])
        if prev_start is not None and e > prev_start:
            raise SafetyError(f"编辑区间重叠: [{s}, {e}) > {prev_start}")
        if s < 0 or e > len(result) or s > e:
            raise SafetyError(f"编辑区间越界: [{s}, {e}) (len={len(result)})")
        if old_val is not None and result[s:e] != old_val:
            raise SafetyError(
                f"编辑前文本不匹配，文件可能已变化: 预期 {old_val!r}，实际 {result[s:e]!r}"
            )
        result = result[:s] + new_val + result[e:]
        prev_start = s
    return result


def compute_action_bytes(action: dict[str, Any], raw_bytes: bytes) -> tuple[bytes, str]:
    """根据 plan action 的 edits 计算改写后的新字节与提示信息。"""
    edits = action.get("edits") or []
    strip_bom = any(e.get("type") == "strip_bom" for e in edits)
    encoding = str(action.get("encoding") or "utf-8")

    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        has_bom = True
        payload_bytes = raw_bytes[3:]
        text = payload_bytes.decode("utf-8")
    else:
        has_bom = False
        if encoding == "utf-8-sig":
            encoding = "utf-8"
        text = raw_bytes.decode(encoding)

    new_text = apply_edits_to_text(text, edits)
    out_bytes = new_text.encode(encoding)
    if has_bom and not strip_bom:
        out_bytes = b"\xef\xbb\xbf" + out_bytes
    return out_bytes, encoding


def _quarantine_move(
    src_path: Path,
    rel_path: str,
    quarantine_dir: Path,
    q_manifest_items: list[dict[str, Any]],
    reason: str,
    expected_sha256: str,
    size: int,
    mtime_ns: int,
    data_dir: Path,
    *,
    action_id: str = "",
    plan_id: str = "",
    vault_root: str = "",
) -> dict[str, Any]:
    """安全隔离文件：复制 -> 校验 SHA-256 -> 更新 manifest -> 移除原位置。"""
    q_rel = norm_rel_path(rel_path)
    dest_path = ensure_in_data_dir(data_dir, quarantine_dir / Path(q_rel))
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists():
        # 同批次内不应冲突；若有则加序号保护
        stem = dest_path.stem
        suffix = dest_path.suffix
        idx = 2
        while True:
            cand = dest_path.with_name(f"{stem} ({idx}){suffix}")
            if not cand.exists():
                dest_path = cand
                q_rel = str(dest_path.relative_to(quarantine_dir)).replace("\\", "/")
                break
            idx += 1

    shutil.copy2(src_path, dest_path)
    copied_hash = sha256_file(dest_path)
    if copied_hash != expected_sha256:
        raise SafetyError(
            f"隔离副本哈希校验失败: {rel_path} (expected={expected_sha256}, actual={copied_hash})"
        )

    entry = {
        "orig_rel_path": norm_rel_path(rel_path),
        "quarantine_rel_path": q_rel,
        "sha256": copied_hash,
        "size": size,
        "mtime_ns": mtime_ns,
        "reason": reason,
        "quarantined_at": now_iso(),
        "action_id": action_id,
        "plan_id": plan_id,
    }
    q_manifest_items.append(entry)
    # 持久化 manifest 后再移走源位置（非永久删除，文件已在隔离区并校验通过）
    try:
        atomic_write_json(
            quarantine_dir / "manifest.json",
            {
                "type": "quarantine",
                "created_at": now_iso(),
                "quarantine_dir": str(quarantine_dir),
                "vault_path": vault_root,
                "items": q_manifest_items,
            },
        )
        os.unlink(src_path)
    except Exception:
        # unlink 或 manifest 写入失败：回退隔离副本与 manifest 条目，避免同一文件同时留在两处
        q_manifest_items.pop()
        try:
            if dest_path.is_file():
                dest_path.unlink()
        except OSError:
            pass
        try:
            if q_manifest_items:
                atomic_write_json(
                    quarantine_dir / "manifest.json",
                    {
                        "type": "quarantine",
                        "created_at": now_iso(),
                        "quarantine_dir": str(quarantine_dir),
                        "items": q_manifest_items,
                    },
                )
            elif (quarantine_dir / "manifest.json").is_file():
                (quarantine_dir / "manifest.json").unlink()
        except OSError:
            pass
        raise
    return entry


def _restore_mtime(target: Path, mtime_ns: int | None) -> None:
    """回退/还原后恢复原文件的修改时间，使文件回到执行前状态（同一计划可被再次 apply）。"""
    if mtime_ns is None:
        return
    try:
        os.utime(target, ns=(int(mtime_ns), int(mtime_ns)))
    except OSError:
        pass


def _remove_quarantine_manifest_entry(quarantine_dir: Path, quarantine_rel_path: str | None) -> None:
    """回退已隔离文件后，从隔离区 manifest 中剔除对应条目；无剩余条目时删除 manifest。"""
    if not quarantine_rel_path:
        return
    manifest_path = quarantine_dir / "manifest.json"
    if not manifest_path.is_file():
        return
    try:
        data = read_json(manifest_path)
    except Exception:
        return
    items = [
        it
        for it in data.get("items", [])
        if it.get("quarantine_rel_path") != quarantine_rel_path
    ]
    if items:
        data["items"] = items
        try:
            atomic_write_json(manifest_path, data)
        except OSError:
            pass
    else:
        try:
            manifest_path.unlink()
        except OSError:
            pass
    # 清理空目录（仅删隔离目录内的空文件夹）
    try:
        q_file = quarantine_dir / Path(quarantine_rel_path)
        parent = q_file.parent
        while parent != quarantine_dir and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    except OSError:
        pass


def _rollback_partial(
    vault_root: Path,
    backup_zip: Path,
    applied_records: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    """apply 中途失败时，按备份 zip 与隔离区把本次已改动的文件立即回退。

    返回 (errors, rolled_back_records)。
    """
    errors: list[str] = []
    rolled_back: list[dict[str, Any]] = []
    with zipfile.ZipFile(backup_zip, "r") as zf:
        for rec in reversed(applied_records):
            rel = rec["path"]
            try:
                target = ensure_rel_in_vault_writable(vault_root, rel)
                if rec["op"] == "rewrite_file":
                    orig = zf.read(rec["backup_member"])
                    if sha256_bytes(orig) != rec["before_sha256"]:
                        raise SafetyError("备份内容哈希与执行前不一致")
                    atomic_write_bytes(target, orig)
                    if sha256_file(target) != rec["before_sha256"]:
                        raise SafetyError("回退后字节校验不一致")
                    _restore_mtime(target, rec.get("before_mtime_ns"))
                elif rec["op"] == "quarantine":
                    q_path = Path(rec["quarantine_file"])
                    if q_path.is_file():
                        raw = q_path.read_bytes()
                        if sha256_bytes(raw) != rec["before_sha256"]:
                            raise SafetyError("隔离副本哈希与执行前不一致")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_bytes(target, raw)
                        if sha256_file(target) != rec["before_sha256"]:
                            raise SafetyError("回退后字节校验不一致")
                        _restore_mtime(target, rec.get("before_mtime_ns"))
                        os.unlink(q_path)
                        _remove_quarantine_manifest_entry(
                            Path(rec["quarantine_dir"]), rec.get("quarantine_rel_path")
                        )
                    else:
                        orig = zf.read(rec["backup_member"])
                        atomic_write_bytes(target, orig)
                        _restore_mtime(target, rec.get("before_mtime_ns"))
                rolled_back.append(rec)
            except Exception as exc:
                errors.append(f"{rel}: {exc}")
    return errors, rolled_back


def apply_plan(
    cfg: VaultConfig,
    plan_path: Path,
    *,
    confirm_large: bool = False,
    confirm_moves: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """严格按计划文件执行修复：校验 -> 备份 zip -> 原子写/隔离 -> 失败回退。"""
    plan = read_json(plan_path)
    plan_vault = Path(plan.get("vault_path", ""))
    if plan_vault.resolve() != cfg.vault_path.resolve():
        raise SafetyError(
            f"计划文件目标库与当前库不一致: plan={plan_vault} current={cfg.vault_path}"
        )

    plan_id = str(plan.get("plan_id") or plan_path.stem)
    actions = [a for a in plan.get("actions", []) if a.get("enabled", True)]

    if not actions:
        return {
            "status": "noop",
            "plan_id": plan_id,
            "applied": 0,
            "skipped": 0,
            "errors": [],
            "backup_dir": None,
            "quarantine_dir": None,
        }

    # 硬边界预校验（任何一条越界直接整体终止，不写库）
    for act in actions:
        ensure_rel_in_vault_writable(cfg.vault_path, act["path"])

    # 幂等去重
    done_keys = _load_applied_ids(cfg)

    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    move_count = 0

    for act in actions:
        rel = norm_rel_path(act["path"])
        aid = str(act["action_id"])
        target = ensure_rel_in_vault_writable(cfg.vault_path, rel)

        if f"{plan_id}|{aid}" in done_keys:
            skipped.append({"action_id": aid, "path": rel, "reason": "幂等跳过：此计划项先前已完成"})
            continue

        if not target.is_file():
            skipped.append({"action_id": aid, "path": rel, "reason": "文件已不存在，请重扫"})
            continue

        st = target.stat()
        exp_size = int(act["expected_size"])
        exp_mtime = int(act["expected_mtime_ns"])
        if st.st_size != exp_size or st.st_mtime_ns != exp_mtime:
            skipped.append(
                {
                    "action_id": aid,
                    "path": rel,
                    "reason": (
                        f"文件自扫描后已变化（size {exp_size}->{st.st_size}, "
                        f"mtime {exp_mtime}->{st.st_mtime_ns}），已跳过并请重扫"
                    ),
                }
            )
            continue

        actual_sha = sha256_file(target)
        if act.get("expected_sha256") and actual_sha != act["expected_sha256"]:
            skipped.append(
                {
                    "action_id": aid,
                    "path": rel,
                    "reason": "文件 SHA-256 与计划不一致，已跳过并请重扫",
                }
            )
            continue

        if act["op"] == "quarantine":
            move_count += 1
        eligible.append({**act, "_actual_sha256": actual_sha, "_size": st.st_size, "_mtime_ns": st.st_mtime_ns})

    # 合并同一文件的多条 rewrite_file 动作（避免后一条跳过前一条导致旧偏移失效）
    unique_files = {norm_rel_path(a["path"]).lower() for a in eligible}
    if dry_run:
        # 预演模式只核对校验与统计，不写库也不应被数量保护拦住
        return {
            "status": "dry_run",
            "plan_id": plan_id,
            "applied": 0,
            "would_apply": len(eligible),
            "would_modify_files": len(unique_files),
            "would_move_files": move_count,
            "needs_large_confirmation": len(unique_files) > cfg.max_apply_files and not confirm_large,
            "needs_moves_confirmation": move_count > cfg.max_move_files and not confirm_moves,
            "skipped": skipped,
            "errors": [],
            "backup_dir": None,
            "quarantine_dir": None,
        }
    if len(unique_files) > cfg.max_apply_files and not confirm_large:
        raise SafetyError(
            f"单次待修改文件数 ({len(unique_files)}) 超过阈值 {cfg.max_apply_files}，"
            "请显式传入 --confirm-large 确认"
        )
    if move_count > cfg.max_move_files and not confirm_moves:
        raise SafetyError(
            f"单次待隔离/移动文件数 ({move_count}) 超过阈值 {cfg.max_move_files}，"
            "请显式传入 --confirm-moves 确认"
        )

    if not eligible:
        return {
            "status": "skipped_all",
            "plan_id": plan_id,
            "applied": 0,
            "would_apply": 0,
            "skipped": skipped,
            "errors": [],
            "backup_dir": None,
            "quarantine_dir": None,
        }

    # 按文件分组：若同一文件既有 quarantine 又有 rewrite，quarantine 优先，跳过 rewrite
    by_file: dict[str, list[dict[str, Any]]] = {}
    for act in eligible:
        key = norm_rel_path(act["path"]).lower()
        by_file.setdefault(key, []).append(act)

    stamp = now_stamp()
    backup_dir = ensure_in_data_dir(cfg.data_dir, cfg.backups_dir / stamp)
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_zip = backup_dir / "backup.zip"

    has_quarantine = any(a["op"] == "quarantine" for a in eligible)
    quarantine_dir: Path | None = None
    if has_quarantine:
        quarantine_dir = ensure_in_data_dir(cfg.data_dir, cfg.quarantine_dir / stamp)
        quarantine_dir.mkdir(parents=True, exist_ok=True)

    # 先完整打包备份 zip 与原文件元信息（任何失败直接中止，不触碰库内任何文件）。
    # 流式写 zip 避免把大附件整份读入内存；同时校验“资格检查后到打包前”文件未变化（防 TOCTOU）。
    file_snapshots: dict[str, dict[str, Any]] = {}
    try:
        with zipfile.ZipFile(backup_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for key, group in by_file.items():
                rel = norm_rel_path(group[0]["path"])
                target = ensure_rel_in_vault_writable(cfg.vault_path, rel)
                snap_sha = sha256_file(target)
                expected_sha = group[0].get("expected_sha256")
                if expected_sha and snap_sha != expected_sha:
                    raise SafetyError(
                        f"文件在资格检查后、备份前被外部修改，已中止且未改动笔记库: {rel}"
                    )
                st = target.stat()
                member = f"files/{rel}"
                zf.write(target, member)
                file_snapshots[key] = {
                    "rel_path": rel,
                    "backup_member": member,
                    "before_sha256": snap_sha,
                    "before_size": st.st_size,
                    "before_mtime_ns": group[0]["_mtime_ns"],
                }
            # 写入 plan 副本便于审计
            zf.writestr("plan.json", json.dumps(plan, ensure_ascii=False, indent=2))
    except SafetyError:
        raise
    except Exception as exc:
        raise SafetyError(f"创建备份 zip 失败，已中止且未改动笔记库: {exc}") from exc

    # 写前预置 manifest（write-ahead）：先登记备份与全部待执行条目，
    # 即使在改库途中被强杀/断电，restore 也能找到备份 zip 与每个文件的执行前哈希。
    manifest_path = backup_dir / "manifest.json"
    manifest_items: list[dict[str, Any]] = []
    item_by_key: dict[str, dict[str, Any]] = {}
    for key, group in by_file.items():
        snap = file_snapshots[key]
        rel = snap["rel_path"]
        q_acts_g = [a for a in group if a["op"] == "quarantine"]
        rw_acts_g = [a for a in group if a["op"] == "rewrite_file"]
        if q_acts_g:
            qact = q_acts_g[0]
            item: dict[str, Any] = {
                "action_id": str(qact["action_id"]),
                "fix_id": str(qact["fix_id"]),
                "op": "quarantine",
                "path": rel,
                "backup_member": snap["backup_member"],
                "before_sha256": snap["before_sha256"],
                "before_size": snap["before_size"],
                "before_mtime_ns": snap["before_mtime_ns"],
                "after_sha256": None,
                "quarantine_dir": str(quarantine_dir) if quarantine_dir else None,
                "quarantine_rel_path": None,
                "quarantine_file": None,
            }
        else:
            item = {
                "action_id": ",".join(str(a["action_id"]) for a in rw_acts_g),
                "fix_id": ",".join(sorted({str(a["fix_id"]) for a in rw_acts_g})),
                "op": "rewrite_file",
                "path": rel,
                "backup_member": snap["backup_member"],
                "before_sha256": snap["before_sha256"],
                "before_size": snap["before_size"],
                "before_mtime_ns": snap["before_mtime_ns"],
                "after_sha256": None,
            }
        manifest_items.append(item)
        item_by_key[key] = item

    manifest: dict[str, Any] = {
        "type": "backup",
        "status": "applying",
        "backup_id": stamp,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "plan_id": plan_id,
        "plan_path": str(plan_path),
        "vault_path": str(cfg.vault_path),
        "backup_zip": str(backup_zip),
        "quarantine_dir": str(quarantine_dir) if quarantine_dir else None,
        "item_count": len(manifest_items),
        "items": manifest_items,
    }

    applied_records: list[dict[str, Any]] = []
    q_manifest_items: list[dict[str, Any]] = []
    errors: list[str] = []

    def save_manifest(status: str | None = None, *, commit_applied: bool = False) -> None:
        if status is not None:
            manifest["status"] = status
        manifest["updated_at"] = now_iso()
        if commit_applied:
            manifest["items"] = list(applied_records)
            manifest["item_count"] = len(applied_records)
        else:
            manifest["item_count"] = len(manifest_items)
        atomic_write_json(manifest_path, manifest)

    save_manifest("applying")

    try:
        for key, group in by_file.items():
            snap = file_snapshots[key]
            rel = snap["rel_path"]
            target = ensure_rel_in_vault_writable(cfg.vault_path, rel)
            q_acts = [a for a in group if a["op"] == "quarantine"]
            rw_acts = [a for a in group if a["op"] == "rewrite_file"]
            item = item_by_key[key]

            # 写前二次校验（防 TOCTOU）：打包后到落笔前若文件被外部改动，整组跳过
            try:
                current_bytes = target.read_bytes()
            except FileNotFoundError:
                for act in group:
                    skipped.append(
                        {
                            "action_id": str(act["action_id"]),
                            "path": rel,
                            "reason": "文件在备份后已不存在，已跳过并请重扫",
                        }
                    )
                continue
            except OSError as exc:
                raise SafetyError(f"写入前读取失败: {rel}: {exc}") from exc
            if sha256_bytes(current_bytes) != snap["before_sha256"]:
                for act in group:
                    skipped.append(
                        {
                            "action_id": str(act["action_id"]),
                            "path": rel,
                            "reason": "文件在打包后已被外部修改，已跳过并请重扫",
                        }
                    )
                continue

            if q_acts:
                assert quarantine_dir is not None
                act = q_acts[0]
                q_entry = _quarantine_move(
                    src_path=target,
                    rel_path=rel,
                    quarantine_dir=quarantine_dir,
                    q_manifest_items=q_manifest_items,
                    reason=str(act.get("reason") or act.get("summary") or "F-01 quarantine"),
                    expected_sha256=snap["before_sha256"],
                    size=snap["before_size"],
                    mtime_ns=snap["before_mtime_ns"],
                    data_dir=cfg.data_dir,
                    action_id=str(act["action_id"]),
                    plan_id=plan_id,
                    vault_root=str(cfg.vault_path),
                )
                item["quarantine_dir"] = str(quarantine_dir)
                item["quarantine_rel_path"] = q_entry["quarantine_rel_path"]
                item["quarantine_file"] = str(quarantine_dir / Path(q_entry["quarantine_rel_path"]))
                applied_records.append(item)
                save_manifest()
                append_log(
                    cfg,
                    {
                        "event": "apply_action",
                        "status": "ok",
                        "plan_id": plan_id,
                        "action_id": act["action_id"],
                        "fix_id": act["fix_id"],
                        "op": "quarantine",
                        "path": rel,
                        "backup_dir": str(backup_dir),
                        "quarantine_dir": str(quarantine_dir),
                    },
                )
                for skipped_rw in rw_acts:
                    skipped.append(
                        {
                            "action_id": str(skipped_rw["action_id"]),
                            "path": rel,
                            "reason": "该文件已在同批次隔离，跳过后续改写",
                        }
                    )
                continue

            # 合并同一文件的所有 rewrite_file 编辑
            encodings = {str(a.get("encoding", "utf-8")) for a in rw_acts}
            if len(encodings) > 1:
                for act in rw_acts:
                    skipped.append(
                        {
                            "action_id": str(act["action_id"]),
                            "path": rel,
                            "reason": "同一文件的多条改写动作编码不一致，已跳过",
                        }
                    )
                continue
            merged_edits: list[dict[str, Any]] = []
            for act in rw_acts:
                merged_edits.extend(act.get("edits") or [])
            synthetic = {
                "edits": merged_edits,
                "encoding": rw_acts[0].get("encoding", "utf-8"),
            }
            new_bytes, _ = compute_action_bytes(synthetic, current_bytes)
            new_sha = sha256_bytes(new_bytes)
            if new_sha == snap["before_sha256"]:
                for act in rw_acts:
                    skipped.append(
                        {
                            "action_id": str(act["action_id"]),
                            "path": rel,
                            "reason": "计算后内容无变化（幂等跳过）",
                        }
                    )
                continue

            atomic_write_bytes(target, new_bytes)
            if sha256_file(target) != new_sha:
                raise SafetyError(f"写入后字节校验不一致: {rel}")
            item["after_sha256"] = new_sha
            applied_records.append(item)
            save_manifest()
            for act in rw_acts:
                append_log(
                    cfg,
                    {
                        "event": "apply_action",
                        "status": "ok",
                        "plan_id": plan_id,
                        "action_id": act["action_id"],
                        "fix_id": act["fix_id"],
                        "op": "rewrite_file",
                        "path": rel,
                        "backup_dir": str(backup_dir),
                    },
                )
    except Exception as exc:
        errors.append(str(exc))
        rb_errors, rolled_back = _rollback_partial(cfg.vault_path, backup_zip, applied_records)
        if rb_errors:
            errors.extend(f"rollback_error: {e}" for e in rb_errors)
        # 回退成功/部分成功的条目撤销幂等记录，避免再次 apply 被误判为“已完成”而永久漏修
        revoked_ids: list[str] = []
        for rec in rolled_back:
            revoked_ids.extend(s for s in str(rec.get("action_id", "")).split(",") if s)
        if revoked_ids:
            append_log(
                cfg,
                {
                    "event": "apply_action_rollback",
                    "plan_id": plan_id,
                    "action_ids": revoked_ids,
                    "paths": [str(r.get("path", "")) for r in rolled_back],
                },
            )
        manifest["rollback_errors"] = list(errors)
        try:
            save_manifest("rolled_back" if not rb_errors else "rollback_partial")
        except OSError:
            pass
        append_log(
            cfg,
            {
                "event": "apply_rollback",
                "status": "failed_and_rolled_back" if not rb_errors else "rollback_partial",
                "plan_id": plan_id,
                "errors": errors,
            },
        )
        raise SafetyError("执行中途失败，已尝试自动回退：" + "; ".join(errors)) from exc

    save_manifest("applied", commit_applied=True)

    # 同时把 manifest 写一份进 backup.zip；追加失败不影响已完成的修复（manifest 已独立落盘）
    try:
        with zipfile.ZipFile(backup_zip, "a", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception as exc:
        append_log(
            cfg,
            {
                "event": "apply_manifest_zip_warning",
                "status": "warning",
                "plan_id": plan_id,
                "backup_id": stamp,
                "error": str(exc),
            },
        )

    # 校验受影响数量与备份完整性
    if not backup_zip.is_file():
        raise SafetyError("备份 zip 意外缺失")

    _prune_old_backups(cfg)
    append_log(
        cfg,
        {
            "event": "apply_complete",
            "status": "ok",
            "plan_id": plan_id,
            "backup_id": stamp,
            "applied_files": len(applied_records),
            "skipped_count": len(skipped),
        },
    )

    return {
        "status": "applied",
        "plan_id": plan_id,
        "backup_id": stamp,
        "applied": len(applied_records),
        "skipped": skipped,
        "errors": errors,
        "backup_dir": str(backup_dir),
        "backup_zip": str(backup_zip),
        "quarantine_dir": str(quarantine_dir) if quarantine_dir else None,
        "restore_hint": f"vault-janitor restore {stamp}",
    }


def _prune_old_backups(cfg: VaultConfig) -> list[str]:
    """按配置 max_backups 清理最早的备份目录（只删 backups 目录，不动隔离区）。"""
    removed: list[str] = []
    keep = max(1, int(getattr(cfg, "max_backups", 10) or 10))
    if not cfg.backups_dir.is_dir():
        return removed
    dirs = sorted((p for p in cfg.backups_dir.iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in dirs[:-keep] if len(dirs) > keep else []:
        try:
            shutil.rmtree(old)
            removed.append(old.name)
        except OSError:
            pass
    return removed


def list_backups(cfg: VaultConfig) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not cfg.backups_dir.is_dir():
        return result
    for entry in sorted(cfg.backups_dir.iterdir(), reverse=True):
        if not entry.is_dir():
            continue
        mf = entry / "manifest.json"
        if mf.is_file():
            try:
                data = read_json(mf)
                result.append(
                    {
                        "backup_id": data.get("backup_id", entry.name),
                        "created_at": data.get("created_at", ""),
                        "plan_id": data.get("plan_id", ""),
                        "status": data.get("status", "applied"),
                        "item_count": data.get("item_count", len(data.get("items", []))),
                        "backup_dir": str(entry),
                        "quarantine_dir": data.get("quarantine_dir"),
                    }
                )
            except Exception:
                result.append({"backup_id": entry.name, "error": "manifest 损坏", "backup_dir": str(entry)})
    return result


def restore_backup(
    cfg: VaultConfig,
    backup_ref: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """根据 backup_id（或备份目录路径 / 隔离目录路径）校验并逐字节回滚。"""
    candidate = Path(backup_ref)
    if not candidate.is_dir():
        candidate = cfg.backups_dir / backup_ref
    if not candidate.is_dir():
        q_cand = cfg.quarantine_dir / backup_ref
        if q_cand.is_dir():
            candidate = q_cand
    if not candidate.is_dir():
        raise SafetyError(f"找不到备份或隔离目录: {backup_ref}")

    manifest_path = candidate / "manifest.json"
    if not manifest_path.is_file():
        raise SafetyError(f"缺少 manifest.json: {manifest_path}")
    manifest = read_json(manifest_path)

    mtype = manifest.get("type", "backup")
    if mtype == "quarantine":
        return _restore_from_quarantine_manifest(cfg, candidate, manifest, force=force)

    # 校验 manifest 记录的库与当前操作的库一致，避免把备份还原到另一个库
    manifest_vault = str(manifest.get("vault_path") or "").strip()
    if manifest_vault:
        try:
            same_vault = Path(manifest_vault).resolve() == cfg.vault_path.resolve()
        except OSError:
            same_vault = False
        if not same_vault:
            raise SafetyError(
                f"备份目标库与当前库不一致（manifest={manifest_vault} current={cfg.vault_path}），已拒绝回滚"
            )

    backup_zip = Path(manifest.get("backup_zip") or (candidate / "backup.zip"))
    if not backup_zip.is_file():
        raise SafetyError(f"备份压缩包不存在: {backup_zip}")

    items = manifest.get("items", [])
    conflicts: list[dict[str, str]] = []
    # 先做全量校验：确认当前内容仍是 apply 之后的状态
    for item in items:
        rel = norm_rel_path(item["path"])
        target = ensure_rel_in_vault_writable(cfg.vault_path, rel)
        op = item["op"]
        if op == "rewrite_file":
            if not target.is_file():
                conflicts.append({"path": rel, "reason": "文件当前不存在"})
            else:
                cur_sha = sha256_file(target)
                expected_after = item.get("after_sha256")
                if expected_after and cur_sha != expected_after and cur_sha != item["before_sha256"]:
                    conflicts.append(
                        {"path": rel, "reason": "文件在 apply 后被人工修改，内容与执行后哈希不一致"}
                    )
        elif op == "quarantine":
            if target.exists():
                cur_sha = sha256_file(target) if target.is_file() else ""
                if cur_sha != item["before_sha256"]:
                    conflicts.append({"path": rel, "reason": "原路径已出现新的同名文件"})

    if conflicts and not force:
        raise SafetyError(
            "回滚前校验发现人工修改冲突（默认拒绝覆盖，如需强制回滚请加 --force）："
            + "; ".join(f"{c['path']}: {c['reason']}" for c in conflicts)
        )

    # 先将备份包内所有成员一次性读出并校验哈希，任何缺失/损坏都在写库前失败
    prepared: list[tuple[dict[str, Any], str, Path, bytes]] = []
    with zipfile.ZipFile(backup_zip, "r") as zf:
        for item in items:
            rel = norm_rel_path(item["path"])
            target = ensure_rel_in_vault_writable(cfg.vault_path, rel)
            try:
                raw = zf.read(item["backup_member"])
            except (KeyError, zipfile.BadZipFile, RuntimeError, OSError) as exc:
                raise SafetyError(f"备份包内文件读取失败: {rel}: {exc}") from exc
            restored_sha = sha256_bytes(raw)
            if restored_sha != item["before_sha256"]:
                raise SafetyError(f"备份包内文件校验失败: {rel}")
            prepared.append((item, rel, target, raw))

    restored: list[str] = []
    for item, rel, target, raw in prepared:
        atomic_write_bytes(target, raw)
        # 核对落盘后字节级一致
        if sha256_file(target) != item["before_sha256"]:
            raise SafetyError(f"回滚后校验不一致: {rel}")
        _restore_mtime(target, item.get("before_mtime_ns"))
        if item.get("op") == "quarantine" and item.get("quarantine_file"):
            q_dir = Path(item["quarantine_dir"])
            q_file = Path(item["quarantine_file"])
            try:
                if q_dir.is_dir():
                    ensure_in_data_dir(q_dir, q_file)
                    if q_file.is_file():
                        os.unlink(q_file)
                _remove_quarantine_manifest_entry(q_dir, item.get("quarantine_rel_path"))
            except (SafetyError, OSError):
                pass
        restored.append(rel)

    # restore 抵消了这次 apply：撤销幂等记录，使同一计划可再次执行
    revoked_ids: list[str] = []
    for item in items:
        revoked_ids.extend(s for s in str(item.get("action_id", "")).split(",") if s)
    if revoked_ids:
        append_log(
            cfg,
            {
                "event": "apply_action_rollback",
                "plan_id": str(manifest.get("plan_id") or ""),
                "action_ids": revoked_ids,
                "paths": restored,
                "reason": "restore",
            },
        )

    append_log(
        cfg,
        {
            "event": "restore",
            "status": "ok",
            "backup_id": manifest.get("backup_id", candidate.name),
            "restored_count": len(restored),
            "forced": force,
        },
    )
    return {
        "status": "restored",
        "backup_id": manifest.get("backup_id", candidate.name),
        "restored_count": len(restored),
        "restored_files": restored,
        "conflicts_overridden": conflicts if force else [],
    }


def _restore_from_quarantine_manifest(
    cfg: VaultConfig,
    q_dir: Path,
    manifest: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any]:
    # 校验 manifest 记录的库与当前库一致
    manifest_vault = str(manifest.get("vault_path") or "").strip()
    if manifest_vault:
        try:
            same_vault = Path(manifest_vault).resolve() == cfg.vault_path.resolve()
        except OSError:
            same_vault = False
        if not same_vault:
            raise SafetyError(
                f"隔离区清单的目标库与当前库不一致（manifest={manifest_vault} current={cfg.vault_path}），已拒绝还原"
            )

    items = manifest.get("items", [])
    data_root = cfg.quarantine_dir.resolve()
    conflicts: list[dict[str, str]] = []
    prepared: list[tuple[dict[str, Any], str, Path, Path, bytes]] = []
    for item in items:
        rel = norm_rel_path(item["orig_rel_path"])
        target = ensure_rel_in_vault_writable(cfg.vault_path, rel)
        q_file = ensure_in_data_dir(data_root, q_dir / Path(item["quarantine_rel_path"]))
        if not q_file.is_file():
            conflicts.append({"path": rel, "reason": f"隔离文件缺失: {q_file}"})
            continue
        if target.exists() and not force:
            conflicts.append({"path": rel, "reason": "原路径已存在文件"})
        raw = q_file.read_bytes()
        if sha256_bytes(raw) != item["sha256"]:
            conflicts.append({"path": rel, "reason": "隔离文件哈希不匹配"})
            continue
        prepared.append((item, rel, target, q_file, raw))

    missing = [c for c in conflicts if "缺失" in c["reason"]]
    if missing:
        # 缺失文件无论如何都无法还原（--force 也不例外），在任何写库前直接失败
        raise SafetyError(
            "隔离区还原失败（存在缺失文件）："
            + "; ".join(f"{c['path']}: {c['reason']}" for c in missing)
        )
    if conflicts and not force:
        raise SafetyError(
            "隔离区还原冲突（默认拒绝覆盖，如需强制覆盖请加 --force）："
            + "; ".join(f"{c['path']}: {c['reason']}" for c in conflicts)
        )

    restored: list[str] = []
    for item, rel, target, q_file, raw in prepared:
        atomic_write_bytes(target, raw)
        if sha256_file(target) != item["sha256"]:
            raise SafetyError(f"还原后哈希不一致: {rel}")
        _restore_mtime(target, item.get("mtime_ns"))
        restored.append(rel)

    # 还原成功后清理已还原的隔离副本与 manifest，避免留下重复文件
    removed_q = 0
    for item, _rel, _target, q_file, _raw in prepared:
        try:
            if q_file.is_file():
                q_file.unlink()
                removed_q += 1
            _remove_quarantine_manifest_entry(q_dir, item.get("quarantine_rel_path"))
        except OSError:
            pass

    # 隔离区还原同样撤销幂等记录
    revoked_ids: list[str] = []
    plan_ids: set[str] = set()
    for item in items:
        aid = str(item.get("action_id") or "")
        if aid:
            revoked_ids.append(aid)
            if item.get("plan_id"):
                plan_ids.add(str(item["plan_id"]))
    if revoked_ids and len(plan_ids) == 1:
        append_log(
            cfg,
            {
                "event": "apply_action_rollback",
                "plan_id": next(iter(plan_ids)),
                "action_ids": revoked_ids,
                "paths": restored,
                "reason": "restore_quarantine",
            },
        )

    append_log(
        cfg,
        {
            "event": "restore_quarantine",
            "status": "ok",
            "quarantine_dir": str(q_dir),
            "restored_count": len(restored),
            "forced": force,
        },
    )
    return {
        "status": "restored",
        "backup_id": q_dir.name,
        "restored_count": len(restored),
        "restored_files": restored,
        "conflicts_overridden": conflicts if force else [],
    }
