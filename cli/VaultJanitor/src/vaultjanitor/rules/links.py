"""链接与同名冲突相关检查规则：R-01、R-02、R-10。"""

from __future__ import annotations

from collections import Counter, defaultdict
import re
from urllib.parse import unquote

from ..models import FileEntry, Finding, RuleResult
from ..resolver import is_absolute_local_path, is_external_target, is_file_uri
from . import ScanContext


_PERCENT_ENC_RE = re.compile(r"%[0-9A-Fa-f]{2}")


def check_r01_broken_links(ctx: ScanContext) -> RuleResult:
    """R-01: 断链、失效嵌入与同名歧义链接。"""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()

    for rl in ctx.resolved_links:
        if rl.status not in ("broken", "ambiguous", "outside_vault"):
            continue
        lk = rl.link
        if rl.status == "ambiguous":
            code = "ambiguous"
            severity = "warn"
            msg = f"链接目标存在同名歧义：{lk.raw_target}（候选 {len(rl.candidates)} 个）"
            manual = True
            detail = {
                "link_kind": lk.kind,
                "raw_target": lk.raw_target,
                "target_path": lk.target_path,
                "anchor": lk.anchor,
                "candidates": rl.candidates[:20],
                "candidate_count": len(rl.candidates),
                "raw_match": lk.raw_match,
                "start": lk.start,
                "end": lk.end,
            }
        elif rl.status == "outside_vault":
            code = "outside_vault"
            severity = "error"
            msg = f"链接指向库外路径：{lk.raw_target}（{rl.reason}）"
            manual = True
            detail = {
                "link_kind": lk.kind,
                "raw_target": lk.raw_target,
                "target_path": lk.target_path,
                "reason": rl.reason,
                "raw_match": lk.raw_match,
                "start": lk.start,
                "end": lk.end,
            }
        else:
            is_placeholder = "资源 ID 占位符" in rl.reason
            if is_placeholder:
                code = "youdao_placeholder"
                severity = "info"
                msg = f"疑似旧笔记平台资源占位符：{lk.raw_target}"
                manual = True
                unique_match = []
            else:
                code = "missing_embed" if lk.kind in ("wiki_embed", "md_image") else "missing_link"
                severity = "error"
                msg = f"找不到链接目标：{lk.raw_target}"
                # 计算 F-03 唯一匹配建议（仅按去扩展名唯一命中笔记时标记可修复候选）；
                # 嵌入类断链 F-03 不自动处理，统一标记为待人工
                if code == "missing_embed":
                    note_hits = []
                    unique_match = []
                    manual = True
                else:
                    note_hits = ctx.resolver.unique_note_matches_by_stem(lk.target_path)
                    unique_match = [h.rel_path for h in note_hits]
                    manual = len(note_hits) != 1

            detail = {
                "link_kind": lk.kind,
                "raw_target": lk.raw_target,
                "target_path": lk.target_path,
                "anchor": lk.anchor,
                "reason": rl.reason,
                "raw_match": lk.raw_match,
                "start": lk.start,
                "end": lk.end,
                "unique_note_candidates": unique_match[:10],
            }

        counts[code] += 1
        findings.append(
            Finding(
                rule_id="R-01",
                severity=severity,
                code=code,
                path=rl.source_path,
                message=msg,
                line=lk.line,
                detail=detail,
                manual=manual,
            )
        )

    return RuleResult(
        rule_id="R-01",
        title="断链与失效嵌入",
        description="覆盖 wiki 链接、嵌入、Markdown 行内链接/图片与引用式链接；识别缺失目标、同名歧义与库外路径。",
        findings=findings,
        summary={
            "total": len(findings),
            "by_code": dict(counts),
            "total_links_checked": len(ctx.resolved_links),
            "auto_fixable_f03_candidates": sum(
                1 for f in findings if f.code == "missing_link" and not f.manual
            ),
        },
    )


def check_r02_name_conflicts(ctx: ScanContext) -> RuleResult:
    """R-02: 同名冲突（多个笔记或附件同名位于不同目录）。"""
    by_note_stem: dict[str, list[FileEntry]] = defaultdict(list)
    by_att_name: dict[str, list[FileEntry]] = defaultdict(list)

    for ent in ctx.entries:
        if ent.kind == "note":
            by_note_stem[ent.stem_key].append(ent)
        else:
            by_att_name[ent.name_key].append(ent)

    findings: list[Finding] = []
    note_groups = 0
    att_groups = 0

    for key, group in sorted(by_note_stem.items()):
        if len(group) <= 1:
            continue
        note_groups += 1
        paths = [e.rel_path for e in group]
        findings.append(
            Finding(
                rule_id="R-02",
                severity="warn",
                code="duplicate_note_name",
                path=paths[0],
                message=f"同名笔记冲突：{group[0].stem}（共 {len(group)} 处）",
                detail={
                    "name": group[0].name,
                    "stem": group[0].stem,
                    "kind": "note",
                    "count": len(group),
                    "paths": paths[:50],
                },
                manual=True,
            )
        )

    for key, group in sorted(by_att_name.items()):
        if len(group) <= 1:
            continue
        att_groups += 1
        paths = [e.rel_path for e in group]
        findings.append(
            Finding(
                rule_id="R-02",
                severity="info",
                code="duplicate_attachment_name",
                path=paths[0],
                message=f"同名附件：{group[0].name}（共 {len(group)} 处）",
                detail={
                    "name": group[0].name,
                    "kind": group[0].kind,
                    "count": len(group),
                    "paths": paths[:50],
                },
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-02",
        title="同名冲突",
        description="多个笔记（按去扩展名）或附件（按完整文件名）同名但位于不同目录，可能导致短链接解析歧义。",
        findings=findings,
        summary={
            "total_groups": len(findings),
            "note_conflict_groups": note_groups,
            "attachment_conflict_groups": att_groups,
        },
    )


def check_r10_link_syntax(ctx: ScanContext) -> RuleResult:
    """R-10: 链接写法问题（反斜杠、绝对路径、file:///、%20/未编码空格、越出库外）。"""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()

    for rl in ctx.resolved_links:
        lk = rl.link
        raw_t = lk.target_path.strip()
        if not raw_t or is_external_target(raw_t):
            continue

        issues: list[str] = []
        if is_file_uri(raw_t):
            issues.append("file_uri")
        elif is_absolute_local_path(raw_t):
            issues.append("absolute_path")

        if "\\" in raw_t:
            issues.append("backslash")

        if _PERCENT_ENC_RE.search(raw_t):
            decoded = unquote(raw_t)
            if decoded != raw_t:
                issues.append("url_encoded")

        if lk.kind in ("md_link", "md_image", "md_ref") and " " in raw_t:
            issues.append("raw_space")

        if rl.status == "outside_vault":
            issues.append("outside_vault")

        if not issues:
            continue

        # 判定是否具备 F-02 安全自动修复条件
        auto_fixable = False
        if "outside_vault" not in issues:
            if rl.status == "ok" and rl.resolved_path:
                if any(k in issues for k in ("backslash", "url_encoded", "absolute_path", "file_uri")):
                    auto_fixable = True

        for code in issues:
            counts[code] += 1

        primary = issues[0]
        severity = "error" if "outside_vault" in issues else "warn"
        label_map = {
            "file_uri": "file:/// 前缀",
            "absolute_path": "绝对路径",
            "backslash": "反斜杠",
            "url_encoded": "URL 编码残留",
            "raw_space": "未编码空格",
            "outside_vault": "相对路径越出库外",
        }
        issue_desc = "、".join(label_map.get(c, c) for c in issues)
        findings.append(
            Finding(
                rule_id="R-10",
                severity=severity,
                code=primary,
                path=rl.source_path,
                message=f"链接写法问题（{issue_desc}）：{lk.raw_target}",
                line=lk.line,
                detail={
                    "issues": issues,
                    "link_kind": lk.kind,
                    "raw_target": lk.raw_target,
                    "target_path": lk.target_path,
                    "anchor": lk.anchor,
                    "resolved_status": rl.status,
                    "resolved_path": rl.resolved_path,
                    "raw_match": lk.raw_match,
                    "start": lk.start,
                    "end": lk.end,
                    "auto_fixable": auto_fixable,
                },
                manual=not auto_fixable,
            )
        )

    return RuleResult(
        rule_id="R-10",
        title="链接写法问题",
        description="检测反斜杠、绝对路径、file:/// 前缀、URL 编码残留（如 %20）、Markdown 未编码空格及库外相对路径。",
        findings=findings,
        summary={
            "total": len(findings),
            "by_issue": dict(counts),
            "auto_fixable_count": sum(1 for f in findings if not f.manual),
        },
    )
