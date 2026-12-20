"""附件、孤儿、重复/跨源相似聚类与空笔记规则：R-03、R-04、R-05、R-06、R-11。"""

from __future__ import annotations

from collections import Counter, defaultdict
import fnmatch
import posixpath
import re

from ..models import FileEntry, Finding, RuleResult
from ..utils import format_bytes
from . import ScanContext


_TITLE_NOISE_RE = re.compile(r"[\s\-_—–:：/\\|()（）\[\]【】《》\"'.,，。!！?？]+")
_DUP_SUFFIX_RE = re.compile(r"\s*\(\d+\)\s*$")
_CONFLICT_PREFIX_RE = re.compile(r"^(?:[（(]?冲突笔记[)）]?\s*|冲突\s*[-_]\s*)")


def _normalize_title_for_cluster(title: str) -> str:
    t = title.strip().lower()
    t = _CONFLICT_PREFIX_RE.sub("", t)
    t = _DUP_SUFFIX_RE.sub("", t)
    t = _TITLE_NOISE_RE.sub("", t)
    return t


def _char_bigrams(s: str) -> set[str]:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i : i + 2] for i in range(len(s) - 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / (len(a) + len(b) - inter)


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _matches_any_whitelist(rel_path: str, patterns: list[str]) -> bool:
    rel_low = rel_path.lower()
    base_low = posixpath.basename(rel_low)
    for pat in patterns:
        p = pat.replace("\\", "/").lower()
        if fnmatch.fnmatch(rel_low, p) or ("/" not in p and fnmatch.fnmatch(base_low, p)):
            return True
    return False


def check_r03_orphan_attachments(ctx: ScanContext) -> RuleResult:
    """R-03: 孤儿附件（未被笔记引用；结合 HTML 剪藏资源引用降低误报）。"""
    orphans: list[FileEntry] = []
    html_only_refs = 0
    total_orphan_bytes = 0
    by_dir_bytes: dict[str, int] = defaultdict(int)
    by_dir_count: Counter[str] = Counter()

    for ent in ctx.attachments:
        md_refs = ctx.referenced_attachments.get(ent.rel_key)
        if md_refs:
            continue
        html_refs = ctx.html_asset_refs.get(ent.rel_key)
        if html_refs:
            # 仅被剪藏 HTML 引用，未直接被 md 引用，单列统计而不误标成无用孤儿
            html_only_refs += 1
            continue
        orphans.append(ent)
        total_orphan_bytes += ent.size
        parent_dir = posixpath.dirname(ent.rel_path) or "(root)"
        # 归并到前两级目录方便看全局分布
        parts = parent_dir.split("/")
        bucket = "/".join(parts[:2]) if len(parts) >= 2 else parent_dir
        by_dir_bytes[bucket] += ent.size
        by_dir_count[bucket] += 1

    orphans_sorted = sorted(orphans, key=lambda e: e.size, reverse=True)
    # 报告明细按体积降序最多输出前 1000 条到 findings，避免 4 万附件把单文件 HTML 撑爆
    max_items = 1000
    findings: list[Finding] = []
    for ent in orphans_sorted[:max_items]:
        findings.append(
            Finding(
                rule_id="R-03",
                severity="info",
                code="orphan_attachment",
                path=ent.rel_path,
                message=f"孤儿附件（未被任何笔记或剪藏 HTML 引用）：{format_bytes(ent.size)}",
                detail={
                    "size": ent.size,
                    "size_human": format_bytes(ent.size),
                    "ext": ent.ext,
                    "top_zone": ent.top_zone,
                    "dir": posixpath.dirname(ent.rel_path) or "(root)",
                },
                manual=True,
            )
        )

    dir_summary = [
        {
            "dir": d,
            "count": by_dir_count[d],
            "bytes": b,
            "size_human": format_bytes(b),
        }
        for d, b in sorted(by_dir_bytes.items(), key=lambda kv: kv[1], reverse=True)[:30]
    ]

    return RuleResult(
        rule_id="R-03",
        title="孤儿附件",
        description="未被任何 Markdown 笔记（或开启 html 资源解析后的剪藏 HTML）引用的附件；按目录与体积汇总。",
        findings=findings,
        summary={
            "total_attachments": len(ctx.attachments),
            "orphan_count": len(orphans),
            "orphan_bytes": total_orphan_bytes,
            "orphan_size_human": format_bytes(total_orphan_bytes),
            "html_only_referenced_count": html_only_refs,
            "reported_top_items": len(findings),
            "truncated": len(orphans) > max_items,
            "by_dir_top": dir_summary,
        },
    )


def check_r04_orphan_notes(ctx: ScanContext) -> RuleResult:
    """R-04: 孤儿笔记（既无入链也无出链，支持白名单排除）。"""
    patterns = ctx.cfg.orphan_note_whitelist
    findings: list[Finding] = []
    whitelisted = 0
    by_zone: Counter[str] = Counter()

    for ent in ctx.notes:
        if _matches_any_whitelist(ent.rel_path, patterns):
            whitelisted += 1
            continue
        inbound = ctx.inbound_note_links.get(ent.rel_key, set())
        outbound = ctx.outbound_note_links.get(ent.rel_key, set())
        if inbound or outbound:
            continue
        by_zone[ent.top_zone] += 1
        findings.append(
            Finding(
                rule_id="R-04",
                severity="info",
                code="orphan_note",
                path=ent.rel_path,
                message="孤儿笔记（既无入链也无出链）",
                detail={
                    "top_zone": ent.top_zone,
                    "size": ent.size,
                    "size_human": format_bytes(ent.size),
                },
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-04",
        title="孤儿笔记",
        description="既无其他笔记指向它、也不指向其他库内文件的笔记；可配置白名单（README/index/模板等）。",
        findings=findings,
        summary={
            "total": len(findings),
            "whitelisted_skipped": whitelisted,
            "by_zone": dict(by_zone),
        },
    )


def check_r05_duplicates_and_similar(ctx: ScanContext) -> RuleResult:
    """R-05: 重复附件（同体积+SHA-256）、完全副本笔记、跨源相似标题/正文聚类。"""
    findings: list[Finding] = []

    # 1) 重复附件（仅依赖同大小候选哈希缓存）
    att_by_hash: dict[str, list[FileEntry]] = defaultdict(list)
    for ent in ctx.attachments:
        if ent.size <= 0:
            continue
        h = ctx.file_hashes.get(ent.rel_key)
        if h:
            att_by_hash[h].append(ent)

    dup_att_groups = 0
    wasted_bytes = 0
    dup_att_list: list[tuple[int, str, list[FileEntry]]] = []
    for h, grp in att_by_hash.items():
        if len(grp) > 1:
            waste = grp[0].size * (len(grp) - 1)
            dup_att_list.append((waste, h, grp))

    dup_att_list.sort(key=lambda t: t[0], reverse=True)
    for waste, h, grp in dup_att_list[:500]:
        dup_att_groups += 1
        wasted_bytes += waste
        paths = [e.rel_path for e in grp]
        findings.append(
            Finding(
                rule_id="R-05",
                severity="warn",
                code="duplicate_attachment",
                path=paths[0],
                message=f"内容完全重复的附件：{len(grp)} 份，冗余 {format_bytes(waste)}",
                detail={
                    "sha256": h,
                    "count": len(grp),
                    "file_size": grp[0].size,
                    "wasted_bytes": waste,
                    "wasted_human": format_bytes(waste),
                    "paths": paths[:30],
                    # F-06 需要完整路径列表（不受展示截断影响），避免 >30 份的重复组漏处理
                    "all_paths": paths,
                },
                manual=True,
            )
        )
    # 若超过 500 组，仍累加总冗余空间统计
    total_dup_att_groups = len(dup_att_list)
    total_wasted_bytes = sum(t[0] for t in dup_att_list)

    # 2) 完全重复笔记（按规范化正文哈希）
    notes_by_hash: dict[str, list[FileEntry]] = defaultdict(list)
    for ent in ctx.notes:
        pn = ctx.parsed_notes.get(ent.rel_key)
        if pn and pn.norm_body_hash and pn.body_char_count >= 20:
            notes_by_hash[pn.norm_body_hash].append(ent)

    dup_note_groups = 0
    exact_note_pairs_seen: set[frozenset[str]] = set()
    for h, grp in sorted(notes_by_hash.items(), key=lambda kv: len(kv[1]), reverse=True):
        if len(grp) <= 1:
            continue
        dup_note_groups += 1
        paths = [e.rel_path for e in grp]
        exact_note_pairs_seen.add(frozenset(e.rel_key for e in grp))
        zones = sorted({e.top_zone for e in grp})
        findings.append(
            Finding(
                rule_id="R-05",
                severity="warn",
                code="duplicate_note_exact",
                path=paths[0],
                message=f"正文完全一致的笔记：{len(grp)} 篇（分区: {', '.join(zones)}）",
                detail={
                    "body_sha256": h,
                    "count": len(grp),
                    "zones": zones,
                    "cross_source": len(zones) > 1,
                    "paths": paths[:30],
                },
                manual=True,
            )
        )

    # 3) 跨源（_wiz / _youdao / _work 等不同 top_zone）标题与正文指纹相似聚类
    threshold = ctx.cfg.cross_source_similarity_threshold
    items: list[tuple[FileEntry, str, set[str], set[str], str]] = []
    for ent in ctx.notes:
        pn = ctx.parsed_notes.get(ent.rel_key)
        if not pn:
            continue
        norm_title = _normalize_title_for_cluster(pn.title or ent.stem)
        if len(norm_title) < 3 or norm_title in ("readme", "index", "未命名", "untitled", "新建笔记"):
            continue
        title_bg = _char_bigrams(norm_title)
        body_toks = set(pn.body_tokens)
        items.append((ent, norm_title, title_bg, body_toks, pn.norm_body_hash))

    # 倒排索引加速跨源标题候选召回
    by_norm_title: dict[str, list[int]] = defaultdict(list)
    by_bigram: dict[str, list[int]] = defaultdict(list)
    for idx, (_ent, nt, tbg, _bt, _nh) in enumerate(items):
        by_norm_title[nt].append(idx)
        for bg in tbg:
            by_bigram[bg].append(idx)

    # 过滤过于高频的 bigram（停用片）以防 O(n^2)
    max_df = 120
    candidate_pairs: dict[tuple[int, int], float] = {}

    for idxs in by_norm_title.values():
        if len(idxs) > 1:
            for i in range(len(idxs)):
                for j in range(i + 1, len(idxs)):
                    a, b = idxs[i], idxs[j]
                    if items[a][0].top_zone == items[b][0].top_zone:
                        continue
                    candidate_pairs[(a, b)] = 1.0

    for bg, idxs in by_bigram.items():
        if len(idxs) < 2 or len(idxs) > max_df:
            continue
        for i in range(len(idxs)):
            a = idxs[i]
            za = items[a][0].top_zone
            for j in range(i + 1, len(idxs)):
                b = idxs[j]
                if za == items[b][0].top_zone:
                    continue
                pair = (a, b) if a < b else (b, a)
                if pair in candidate_pairs:
                    continue
                candidate_pairs[pair] = 0.0

    uf = _UnionFind(len(items))
    edge_scores: dict[tuple[int, int], float] = {}
    for (a, b), exact_flag in candidate_pairs.items():
        ent_a, nt_a, tbg_a, bt_a, nh_a = items[a]
        ent_b, nt_b, tbg_b, bt_b, nh_b = items[b]
        # 跳过已经作为完全副本完全同组的对
        if nh_a and nh_a == nh_b:
            continue
        if exact_flag == 1.0:
            title_sim = 1.0
        else:
            title_sim = _jaccard(tbg_a, tbg_b)
            if title_sim < 0.45:
                continue
        if bt_a and bt_b:
            body_sim = _jaccard(bt_a, bt_b)
            score = 0.65 * title_sim + 0.35 * body_sim
        else:
            body_sim = 0.0
            score = title_sim if len(nt_a) >= 5 and len(nt_b) >= 5 else title_sim * 0.8
        if score >= threshold:
            uf.union(a, b)
            edge_scores[(a, b)] = round(score, 3)

    clusters: dict[int, list[int]] = defaultdict(list)
    involved: set[int] = set()
    for a, b in edge_scores:
        involved.add(a)
        involved.add(b)
    for idx in involved:
        clusters[uf.find(idx)].append(idx)

    cross_clusters = 0
    cluster_rows: list[tuple[float, list[int]]] = []
    for members in clusters.values():
        zones = {items[m][0].top_zone for m in members}
        if len(zones) < 2:
            continue
        member_set = set(members)
        max_sc = max(
            sc for (a, b), sc in edge_scores.items() if a in member_set and b in member_set
        )
        cluster_rows.append((max_sc, members))

    cluster_rows.sort(key=lambda t: (t[0], len(t[1])), reverse=True)
    for max_sc, members in cluster_rows[:300]:
        cross_clusters += 1
        ents = [items[m][0] for m in members]
        zones = sorted({e.top_zone for e in ents})
        titles = [ctx.parsed_notes[e.rel_key].title or e.stem for e in ents]
        findings.append(
            Finding(
                rule_id="R-05",
                severity="info",
                code="cross_source_similar_note",
                path=ents[0].rel_path,
                message=f"跨源相似笔记簇（{', '.join(zones)}，最高相似度 {max_sc:.2f}，共 {len(ents)} 篇）：{titles[0]}",
                detail={
                    "max_similarity": max_sc,
                    "zones": zones,
                    "count": len(ents),
                    "paths": [e.rel_path for e in ents[:20]],
                    "titles": titles[:20],
                },
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-05",
        title="重复与跨源相似内容",
        description="附件先按体积分组再仅对同体积候选算 SHA-256；笔记查完全副本，并对不同分区做标题/正文指纹相似聚类。",
        findings=findings,
        summary={
            "duplicate_attachment_groups": total_dup_att_groups,
            "duplicate_attachment_wasted_bytes": total_wasted_bytes,
            "duplicate_attachment_wasted_human": format_bytes(total_wasted_bytes),
            "duplicate_note_groups": dup_note_groups,
            "cross_source_similar_clusters": len(cluster_rows),
            "reported_cross_source_clusters": cross_clusters,
            "reported_duplicate_attachment_groups": dup_att_groups,
        },
    )


def check_r06_empty_notes(ctx: ScanContext) -> RuleResult:
    """R-06: 空笔记与残篇（0 字节、去 frontmatter 与空白后为空、仅标题加空行）。"""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()

    for ent in ctx.notes:
        pn = ctx.parsed_notes.get(ent.rel_key)
        if not pn:
            continue
        if pn.is_empty_file:
            code = "empty_file"
            msg = "0 字节空笔记"
            manual = False  # F-01 可默认归档
            sev = "warn"
        elif pn.is_empty_body:
            code = "empty_body"
            msg = "正文为空（仅含 frontmatter 或空白）"
            manual = False  # F-01 可默认归档
            sev = "warn"
        elif pn.is_heading_only:
            code = "heading_only"
            msg = "残篇（仅剩单个标题与空行）"
            manual = True  # 默认标待人工确认
            sev = "info"
        else:
            continue
        counts[code] += 1
        findings.append(
            Finding(
                rule_id="R-06",
                severity=sev,
                code=code,
                path=ent.rel_path,
                message=msg,
                detail={
                    "size": ent.size,
                    "has_frontmatter": pn.frontmatter.status != "none",
                    "frontmatter_status": pn.frontmatter.status,
                    "auto_archive_eligible": code in ("empty_file", "empty_body"),
                },
                manual=manual,
            )
        )

    return RuleResult(
        rule_id="R-06",
        title="空笔记与残篇",
        description="检测 0 字节文件、去 frontmatter 与空白后为空的笔记，以及仅剩单个标题的残篇。",
        findings=findings,
        summary={
            "total": len(findings),
            "by_code": dict(counts),
            "auto_archive_f01_candidates": counts["empty_file"] + counts["empty_body"],
        },
    )


def check_r11_large_attachments(ctx: ScanContext) -> RuleResult:
    """R-11: 大文件与闲置附件排行。"""
    top_n = max(1, ctx.cfg.large_file_top_n)
    min_bytes = ctx.cfg.large_file_min_bytes
    sorted_atts = sorted(ctx.attachments, key=lambda e: e.size, reverse=True)

    candidates = [e for e in sorted_atts if e.size >= min_bytes]
    candidates = candidates[:top_n]

    findings: list[Finding] = []
    orphan_large = 0
    total_large_bytes = 0
    for ent in candidates:
        md_refs = ctx.referenced_attachments.get(ent.rel_key, set())
        html_refs = ctx.html_asset_refs.get(ent.rel_key, set())
        is_orphan = (not md_refs) and (not html_refs)
        if is_orphan:
            orphan_large += 1
        total_large_bytes += ent.size
        status_label = "孤儿" if is_orphan else ("仅HTML引用" if not md_refs else f"被 {len(md_refs)} 篇笔记引用")
        findings.append(
            Finding(
                rule_id="R-11",
                severity="warn" if is_orphan else "info",
                code="large_orphan_attachment" if is_orphan else "large_attachment",
                path=ent.rel_path,
                message=f"大附件：{format_bytes(ent.size)}（{status_label}）",
                detail={
                    "size": ent.size,
                    "size_human": format_bytes(ent.size),
                    "ext": ent.ext,
                    "is_orphan": is_orphan,
                    "md_ref_count": len(md_refs),
                    "html_ref_count": len(html_refs),
                },
                manual=True,
            )
        )

    return RuleResult(
        rule_id="R-11",
        title="大文件与闲置附件",
        description="按体积列出最大的附件并标注是否同时为孤儿，便于人工决定是否外置归档。",
        findings=findings,
        summary={
            "reported": len(findings),
            "orphan_large_count": orphan_large,
            "total_listed_bytes": total_large_bytes,
            "total_listed_human": format_bytes(total_large_bytes),
            "min_bytes_threshold": min_bytes,
        },
    )
