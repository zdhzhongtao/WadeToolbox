"""元数据、标签与路径命名规则：R-07、R-08、R-09。"""

from __future__ import annotations

from collections import Counter, defaultdict
import re

from ..models import Finding, RuleResult
from . import ScanContext


_WIN_INVALID_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_WIN_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_PERCENT_ENC_RE = re.compile(r"%[0-9A-Fa-f]{2}")
_TAG_NORM_SPLIT_RE = re.compile(r"[\s_\-]+")


def _canonical_tag_key(tag: str) -> str:
    return _TAG_NORM_SPLIT_RE.sub("-", tag.strip().lower()).strip("-")


def check_r07_frontmatter(ctx: ScanContext) -> RuleResult:
    """R-07: frontmatter 规范检查（BOM、分隔符异常、重复键、日期格式、tags 字符串、复杂 YAML）。"""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()
    missing_fm_count = 0

    for ent in ctx.notes:
        pn = ctx.parsed_notes.get(ent.rel_key)
        if not pn:
            continue
        fm = pn.frontmatter

        if pn.has_bom:
            counts["bom"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="warn",
                    code="bom",
                    path=ent.rel_path,
                    message="文件含 UTF-8 BOM 头",
                    line=1,
                    detail={"encoding": pn.encoding, "auto_fixable": True},
                    manual=False,
                )
            )

        if fm.status == "none":
            missing_fm_count += 1
            continue

        if fm.status == "invalid" and fm.has_missing_open:
            counts["missing_open_delimiter"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="error",
                    code="missing_open_delimiter",
                    path=ent.rel_path,
                    message="frontmatter 疑似缺失开头 '---' 分隔符",
                    line=1,
                    detail={"line_count": fm.line_count},
                    manual=True,
                )
            )
            continue

        if fm.status == "unclosed":
            counts["unclosed_delimiter"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="error",
                    code="unclosed_delimiter",
                    path=ent.rel_path,
                    message="frontmatter 开头 '---' 未闭合",
                    line=1,
                    detail={},
                    manual=True,
                )
            )
            continue

        if fm.status == "complex":
            counts["complex_yaml"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="info",
                    code="complex_yaml",
                    path=ent.rel_path,
                    message="包含复杂嵌套 YAML 结构，已保留原文并标记为待人工检查（F-04 不改写）",
                    line=1,
                    detail={"reasons": fm.complex_reasons[:10]},
                    manual=True,
                )
            )
            continue

        # 以下均为 simple 结构，可由 F-04 保守安全规范化
        if fm.duplicate_keys:
            counts["duplicate_key"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="warn",
                    code="duplicate_key",
                    path=ent.rel_path,
                    message=f"frontmatter 存在重复键：{', '.join(fm.duplicate_keys)}",
                    line=1,
                    detail={"duplicate_keys": fm.duplicate_keys, "auto_fixable": True},
                    manual=False,
                )
            )

        if fm.tags_is_string:
            counts["tags_as_string"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="warn",
                    code="tags_as_string",
                    path=ent.rel_path,
                    message="frontmatter 中 tags 写成字符串而非列表",
                    line=1,
                    detail={"parsed_tags": fm.tags, "auto_fixable": True},
                    manual=False,
                )
            )

        for di in fm.date_issues:
            counts["date_format"] += 1
            findings.append(
                Finding(
                    rule_id="R-07",
                    severity="info",
                    code="date_format",
                    path=ent.rel_path,
                    message=f"日期格式不统一：{di['key']} = {di['value']}（建议 {di['suggested']}）",
                    line=1,
                    detail={**di, "auto_fixable": True},
                    manual=False,
                )
            )

    return RuleResult(
        rule_id="R-07",
        title="frontmatter 规范",
        description="检查 UTF-8 BOM、开闭分隔符缺失、重复键、日期格式不统一、tags 字符串写法；复杂嵌套 YAML 仅标待人工。",
        findings=findings,
        summary={
            "total": len(findings),
            "by_code": dict(counts),
            "notes_without_frontmatter": missing_fm_count,
            "auto_fixable_f04_count": sum(1 for f in findings if not f.manual),
        },
    )


def check_r08_tags(ctx: ScanContext) -> RuleResult:
    """R-08: 标签规范（大小写/下划线/连字符/空格混用 + 仅出现一次的长尾标签）。"""
    variant_to_notes: dict[str, set[str]] = defaultdict(set)
    variant_count: Counter[str] = Counter()
    norm_to_variants: dict[str, set[str]] = defaultdict(set)
    inline_occurrences = 0
    fm_occurrences = 0

    for ent in ctx.notes:
        pn = ctx.parsed_notes.get(ent.rel_key)
        if not pn:
            continue
        for tag in pn.frontmatter.tags:
            t = tag.strip().lstrip("#")
            if not t:
                continue
            fm_occurrences += 1
            variant_to_notes[t].add(ent.rel_path)
            variant_count[t] += 1
            norm_to_variants[_canonical_tag_key(t)].add(t)
        for tag, _ln in pn.inline_tags:
            t = tag.strip().lstrip("#")
            if not t:
                continue
            inline_occurrences += 1
            variant_to_notes[t].add(ent.rel_path)
            variant_count[t] += 1
            norm_to_variants[_canonical_tag_key(t)].add(t)

    findings: list[Finding] = []
    inconsistent_groups = 0
    for nkey, variants in sorted(norm_to_variants.items()):
        if not nkey or len(variants) <= 1:
            continue
        inconsistent_groups += 1
        sorted_vars = sorted(variants, key=lambda v: (-variant_count[v], v))
        sample_notes = sorted(variant_to_notes[sorted_vars[0]])[:10]
        findings.append(
            Finding(
                rule_id="R-08",
                severity="warn",
                code="tag_inconsistent",
                path=sample_notes[0] if sample_notes else "",
                message=f"标签写法不统一：{' / '.join(sorted_vars)}",
                detail={
                    "normalized": nkey,
                    "variants": {v: variant_count[v] for v in sorted_vars},
                    "note_samples": sample_notes,
                },
                manual=True,
            )
        )

    singleton_tags = [
        (t, next(iter(variant_to_notes[t])))
        for t, cnt in variant_count.items()
        if cnt == 1
    ]
    singleton_tags.sort(key=lambda pair: pair[0].lower())
    # 最多列前 300 个长尾标签明细，总数在 summary 里完整记录
    for t, sample_path in singleton_tags[:300]:
        findings.append(
            Finding(
                rule_id="R-08",
                severity="info",
                code="tag_singleton",
                path=sample_path,
                message=f"仅出现一次的长尾标签：#{t}",
                detail={"tag": t, "count": 1},
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-08",
        title="标签规范",
        description="汇总 frontmatter 与正文行内标签，识别大小写/连字符/下划线/空格混用与单次出现的长尾标签。",
        findings=findings,
        summary={
            "unique_tags": len(variant_count),
            "frontmatter_tag_occurrences": fm_occurrences,
            "inline_tag_occurrences": inline_occurrences,
            "inconsistent_groups": inconsistent_groups,
            "singleton_tag_count": len(singleton_tags),
            "singleton_reported": min(len(singleton_tags), 300),
            "top_tags": [
                {"tag": t, "count": c} for t, c in variant_count.most_common(30)
            ],
        },
    )


def check_r09_paths_and_names(ctx: ScanContext) -> RuleResult:
    """R-09: 路径与命名检查（非法字符、结尾点/空格、超长路径、残留 URL 编码、Windows 保留名）。"""
    limit = ctx.cfg.path_length_limit
    findings: list[Finding] = []
    counts: Counter[str] = Counter()

    for ent in ctx.entries:
        rel = ent.rel_path
        segments = rel.split("/")
        issues: list[tuple[str, str]] = []

        if len(rel) > limit:
            issues.append(("path_too_long", f"相对路径超过 {limit} 字符（{len(rel)}）"))

        if _PERCENT_ENC_RE.search(rel):
            issues.append(("url_encoded_name", "路径含疑似 URL 编码残留（如 %20）"))

        for seg in segments:
            if _WIN_INVALID_CHARS_RE.search(seg):
                issues.append(("invalid_char", f"名称含 Windows 非法字符：{seg}"))
                break
            if seg.endswith(".") or seg.endswith(" "):
                issues.append(("trailing_dot_or_space", f"名称以点或空格结尾：{seg}"))
                break
            stem = seg.split(".", 1)[0].upper()
            if stem in _WIN_RESERVED_NAMES:
                issues.append(("reserved_name", f"命中 Windows 保留名：{seg}"))
                break

        if not issues:
            continue

        for code, _ in issues:
            counts[code] += 1
        primary_code, _ = issues[0]
        severity = "error" if primary_code in ("invalid_char", "reserved_name", "trailing_dot_or_space") else "warn"
        findings.append(
            Finding(
                rule_id="R-09",
                severity=severity,
                code=primary_code,
                path=rel,
                message="；".join(msg for _, msg in issues),
                detail={
                    "issues": [c for c, _ in issues],
                    "rel_length": len(rel),
                    "kind": ent.kind,
                },
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-09",
        title="路径与命名",
        description="检查 Windows 非法字符、保留名、末尾点或空格、超长相对路径及残留 URL 编码。",
        findings=findings,
        summary={
            "total": len(findings),
            "by_code": dict(counts),
            "path_length_limit": limit,
        },
    )
