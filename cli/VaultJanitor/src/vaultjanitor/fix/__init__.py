"""修复计划生成器总入口（只生成计划 JSON，绝不写笔记库）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import VaultConfig
from ..utils import atomic_write_json, now_iso, now_stamp, read_json
from .planners import (
    plan_f01_empty_notes,
    plan_f02_link_syntax,
    plan_f03_unique_broken_links,
    plan_f04_frontmatter,
    plan_f05_tag_aliases,
    plan_f06_duplicate_attachments,
)


ALL_SUPPORTED_ACTIONS = ("F-01", "F-02", "F-03", "F-04", "F-05", "F-06")


def _compose_inner_edit(
    outer: dict[str, Any], inner: dict[str, Any]
) -> dict[str, Any] | None:
    """若 inner 的编辑区间完全落在 outer 的 replace_span 内，尝试把 inner 合成进 outer.new_text。"""
    if outer.get("type") != "replace_span" or inner.get("type") != "replace_span":
        return None
    try:
        os_, oe = int(outer["start"]), int(outer["end"])
        is_, ie = int(inner["start"]), int(inner["end"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (os_ <= is_ and ie <= oe):
        return None
    old_outer = str(outer.get("old_text", ""))
    old_inner = str(inner.get("old_text", ""))
    new_inner = str(inner.get("new_text", ""))
    new_outer = str(outer.get("new_text", ""))
    if not old_inner or old_inner == new_inner:
        return {**outer}
    # 先在 inner 原始相对位置的附近尝试，再退回在 outer.new_text 中全局唯一匹配
    rel_s = is_ - os_
    rel_e = ie - os_
    if 0 <= rel_s <= rel_e <= len(new_outer) and new_outer[rel_s:rel_e] == old_inner:
        composed = new_outer[:rel_s] + new_inner + new_outer[rel_e:]
        return {**outer, "new_text": composed}
    if new_outer.count(old_inner) == 1:
        composed = new_outer.replace(old_inner, new_inner, 1)
        return {**outer, "new_text": composed}
    del old_outer, old_inner
    return None


def _resolve_overlapping_edits(
    plan_actions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    manual: list[dict[str, Any]] = []
    by_file: dict[str, list[int]] = {}
    for idx, act in enumerate(plan_actions):
        if act.get("op") != "rewrite_file":
            continue
        key = str(act.get("path", "")).lower()
        by_file.setdefault(key, []).append(idx)

    dropped: set[int] = set()
    for _key, indices in by_file.items():
        if len(indices) < 2:
            continue
        # 逐对动作处理：只合并/丢弃真正重叠的那条 edit，保留动作中不重叠的其他 edit
        for i_pos in range(len(indices)):
            i_idx = indices[i_pos]
            if i_idx in dropped:
                continue
            act_i = plan_actions[i_idx]
            for j_pos in range(i_pos + 1, len(indices)):
                j_idx = indices[j_pos]
                if j_idx in dropped or i_idx in dropped:
                    continue
                act_j = plan_actions[j_idx]
                edits_i = list(act_i.get("edits") or [])
                edits_j = list(act_j.get("edits") or [])
                remaining_j: list[dict[str, Any]] = []
                merged_any = False
                for ej in edits_j:
                    if "start" not in ej or "end" not in ej:
                        remaining_j.append(ej)
                        continue
                    ej_s, ej_e = int(ej["start"]), int(ej["end"])
                    conflict_idx = -1
                    for k, ei in enumerate(edits_i):
                        if "start" not in ei or "end" not in ei:
                            continue
                        ei_s, ei_e = int(ei["start"]), int(ei["end"])
                        if ei_s < ej_e and ej_s < ei_e:
                            conflict_idx = k
                            break
                    if conflict_idx < 0:
                        remaining_j.append(ej)
                        continue
                    composed = _compose_inner_edit(edits_i[conflict_idx], ej)
                    if composed is not None:
                        edits_i[conflict_idx] = composed
                        merged_any = True
                        continue
                    # 无法合并该编辑：丢弃这一条 edit 并记入待人工，保留其余不冲突编辑
                    manual.append(
                        {
                            "fix_id": str(act_j.get("fix_id", "")),
                            "path": str(act_j.get("path", "")),
                            "reason": (
                                f"与同文件上另一修复动作（{act_i.get('fix_id')}）的编辑区间重叠且无法自动合并，"
                                "该处已跳过；请分次执行"
                            ),
                        }
                    )
                if merged_any:
                    act_i["edits"] = edits_i
                    act_i["summary"] = (
                        str(act_i.get("summary") or "") + "；" + str(act_j.get("summary") or "")
                    ).strip("；")
                act_j["edits"] = remaining_j
                if not remaining_j:
                    dropped.add(j_idx)
    result = [act for idx, act in enumerate(plan_actions) if idx not in dropped]
    return result, manual


def build_fix_plan(
    cfg: VaultConfig,
    findings_json_path: Path,
    *,
    actions: list[str] | None = None,
    include_heading_only: bool = False,
    out_path: Path | None = None,
    keep_duplicate_attachments: list[str] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """读取 findings.json（只读）并生成待确认的修复计划 JSON（写入 data_dir/plans/）。"""
    report = read_json(findings_json_path)
    report_vault = Path(report.get("meta", {}).get("vault_path", ""))
    if report_vault.resolve() != cfg.vault_path.resolve():
        raise ValueError(
            f"报告目标库与当前库不一致: report={report_vault} current={cfg.vault_path}"
        )

    requested = [a.upper().strip() for a in (actions if actions else cfg.default_fix_actions)]
    rules_by_id: dict[str, dict[str, Any]] = {
        r["rule_id"]: r for r in report.get("rules", [])
    }

    plan_actions: list[dict[str, Any]] = []
    manual_notes: list[dict[str, Any]] = []
    counter = 0

    def next_id(fix_id: str) -> str:
        nonlocal counter
        counter += 1
        return f"{fix_id}-{counter:04d}"

    for act_code in requested:
        if act_code == "F-01":
            a_list, m_list = plan_f01_empty_notes(
                cfg, rules_by_id.get("R-06"), next_id, include_heading_only=include_heading_only
            )
        elif act_code == "F-02":
            a_list, m_list = plan_f02_link_syntax(cfg, rules_by_id.get("R-10"), next_id)
        elif act_code == "F-03":
            a_list, m_list = plan_f03_unique_broken_links(cfg, rules_by_id.get("R-01"), next_id)
        elif act_code == "F-04":
            a_list, m_list = plan_f04_frontmatter(cfg, rules_by_id.get("R-07"), next_id)
        elif act_code == "F-05":
            a_list, m_list = plan_f05_tag_aliases(cfg, next_id)
        elif act_code == "F-06":
            a_list, m_list = plan_f06_duplicate_attachments(
                cfg,
                rules_by_id.get("R-05"),
                next_id,
                keep_paths=keep_duplicate_attachments,
            )
        else:
            a_list = []
            m_list = [
                {
                    "fix_id": act_code,
                    "path": "",
                    "reason": f"未知或暂不支持的修复动作: {act_code}",
                }
            ]
        plan_actions.extend(a_list)
        manual_notes.extend(m_list)

    # 解决同一文件上不同修复动作的编辑区间重叠（如 F-04 整块改写 frontmatter 与 F-05 行内标签）。
    # 优先把内层编辑合成进外层 replace_span，无法安全合成时把后者转待人工，避免 apply 中途失败回滚。
    plan_actions, overlap_notes = _resolve_overlapping_edits(plan_actions)
    manual_notes.extend(overlap_notes)

    # 合并同一文件的多条 edit 冲突标记说明（实际 apply 时按 file 分组逆序应用）
    stamp = now_stamp()
    plan_id = f"plan-{stamp}"
    plan = {
        "plan_id": plan_id,
        "created_at": now_iso(),
        "vault_path": str(cfg.vault_path),
        "vault_name": cfg.vault_name,
        "source_findings": str(findings_json_path),
        "requested_actions": requested,
        "summary": {
            "total_actions": len(plan_actions),
            "unique_files": len({a["path"].lower() for a in plan_actions}),
            "quarantine_count": sum(1 for a in plan_actions if a["op"] == "quarantine"),
            "rewrite_count": sum(1 for a in plan_actions if a["op"] == "rewrite_file"),
            "manual_skipped_count": len(manual_notes),
        },
        "actions": plan_actions,
        "manual_skipped": manual_notes,
    }

    target_path = out_path if out_path else (cfg.plans_dir / f"{plan_id}.json")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target_path, plan)
    return target_path, plan
