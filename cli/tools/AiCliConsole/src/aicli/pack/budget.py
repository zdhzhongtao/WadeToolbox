"""Token-budget compiler (Tier 1/2/3), `--task` weighting, stats, and report writer."""

from __future__ import annotations

import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from ..chat.redact import redact_chat_text
from ..paths import AppPaths
from .git_hotspot import collect_git_hotspots
from .models import (
    FileSummary,
    GitHotspotResult,
    PackBuildResult,
    PackError,
    ScanResult,
)
from .scanner import estimate_tokens, scan_repository

_MIN_BUDGET = 500
_HEADROOM_RATIO = 0.90
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_TASK_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_TASK_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_SOURCE_LANGS = frozenset({
    "python", "csharp", "typescript", "javascript", "rust", "powershell", "sql",
})


def _repo_slug(repo_name: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", repo_name.strip()).strip("-")
    return (cleaned[:48] or "repo").lower()


def _atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{os.getpid()}.tmp"
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
        raise


def _tokenize_task(task: str) -> list[str]:
    if not task:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for w in _TASK_WORD_RE.findall(task.lower()):
        if w not in seen:
            seen.add(w)
            tokens.append(w)
    for run in _TASK_CJK_RE.findall(task):
        if run not in seen:
            seen.add(run)
            tokens.append(run)
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in seen:
                seen.add(bg)
                tokens.append(bg)
    return tokens


def _score_files(
    scan: ScanResult,
    hotspots: GitHotspotResult,
    task_tokens: list[str],
) -> None:
    task_mentions_tests = any(t in ("test", "tests", "spec", "unittest", "pytest", "xunit") for t in task_tokens)
    for f in scan.files:
        hs = hotspots.counts.get(f.rel_path, 0)
        f.hotspot_score = hs
        if f.oversized or f.is_binary:
            f.weight = -10.0
            continue

        score = 0.0
        if f.is_entry:
            score += 35.0
        if f.is_manifest:
            score += 18.0
        if f.language in _SOURCE_LANGS:
            score += 12.0
        if f.symbols:
            score += min(len(f.symbols), 20) * 1.4
        if f.routes:
            score += min(len(f.routes), 10) * 2.5
        if hs > 0:
            score += min(hs, 30) * 2.0

        depth = f.rel_path.count("/")
        score -= min(depth, 8) * 1.2

        base_low = f.rel_path.rsplit("/", 1)[-1].lower()
        if base_low in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.lock"):
            score -= 25.0
        if f.is_test and not task_mentions_tests:
            score -= 14.0

        matches = 0
        if task_tokens:
            path_low = f.rel_path.lower()
            sym_blob = " ".join(
                [f.docstring] + f.namespaces + [s.name for s in f.symbols] + f.routes
            ).lower()
            for tok in task_tokens:
                if tok in path_low:
                    matches += 2
                    score += 45.0
                elif tok in sym_blob:
                    matches += 1
                    score += 24.0
        f.task_matches = matches
        f.weight = score


def _collect_tech_stack(scan: ScanResult) -> list[str]:
    stack: list[str] = []
    seen: set[str] = set()
    for m in scan.manifests:
        for item in m.tech_stack:
            if item and item not in seen:
                seen.add(item)
                stack.append(item)
    for lang, cnt in list(scan.language_counts.items())[:5]:
        if lang in ("binary", "other") or cnt <= 0:
            continue
        label = lang.capitalize() if lang != "csharp" else "C#"
        if label not in seen and not any(label.lower() in s.lower() for s in seen):
            seen.add(label)
            stack.append(label)
    return stack[:14]


def _collect_commands(scan: ScanResult) -> list[str]:
    cmds: list[str] = []
    seen: set[str] = set()
    for m in scan.manifests:
        for c in m.commands:
            if c and c not in seen:
                seen.add(c)
                cmds.append(c)
                if len(cmds) >= 12:
                    return cmds
    return cmds


def _render_dir_tree(scan: ScanResult, *, max_depth: int = 3, max_lines: int = 55) -> str:
    """Build a compact pruned directory tree showing folder counts."""
    dir_counts: Counter[str] = Counter()
    for f in scan.files:
        parts = f.rel_path.split("/")
        for d in range(1, len(parts)):
            dir_counts["/".join(parts[:d])] += 1

    lines: list[str] = [f"{scan.repo_name}/"]
    candidates = [d for d in scan.directories if d.count("/") + 1 <= max_depth]
    # Keep dirs with files or shallow structural dirs
    shown = 0
    for d in candidates:
        if shown >= max_lines:
            lines.append(f"  ...（其余 {len(candidates) - shown} 个目录已折叠）")
            break
        parts = d.split("/")
        depth = len(parts)
        indent = "  " * depth
        cnt = dir_counts.get(d, 0)
        suffix = f" ({cnt} 文件)" if cnt else ""
        lines.append(f"{indent}{parts[-1]}/{suffix}")
        shown += 1
    return "\n".join(lines)


def _render_tier1(scan: ScanResult, task: str, tier1_cap: int) -> str:
    lang_items = [
        f"{lang}:{cnt}"
        for lang, cnt in list(scan.language_counts.items())[:10]
        if cnt > 0
    ]
    stack = _collect_tech_stack(scan)
    cmds = _collect_commands(scan)
    entries = [f.rel_path for f in scan.files if f.is_entry][:16]
    manifests = [
        m for m in scan.manifests if m.kind != "readme"
    ]

    unreadable_note = f"、不可读 {scan.skipped_unreadable}" if scan.skipped_unreadable else ""
    header_lines: list[str] = [
        f"# ContextPack: {scan.repo_name}",
        "",
        "## Tier 1 · 项目概况与结构骨架",
        f"- **仓库**：`{scan.repo_name}` | 文件数：{len(scan.files)}（跳过敏感 {scan.skipped_sensitive}、符号链接/联接 {scan.skipped_symlinks}、忽略目录 {scan.skipped_ignored_dirs}、>1MB {len(scan.oversized_files)}{unreadable_note}）",
        f"- **原始 Token 估算**：~{scan.total_raw_tokens:,} | **语言分布**：{', '.join(lang_items) or '-'}",
    ]
    if stack:
        header_lines.append(f"- **技术栈**：{', '.join(stack)}")
    if task:
        header_lines.append(f"- **定向任务**：{redact_chat_text(task.strip())}")
    if scan.readme_summary:
        header_lines.append(f"- **README 摘要**：{scan.readme_summary}")
    if entries:
        header_lines.append(f"- **入口文件**：{', '.join(f'`{e}`' for e in entries[:12])}")
    if cmds:
        header_lines.append(f"- **构建/测试命令提示**：{'; '.join(f'`{c}`' for c in cmds[:8])}")

    base_text = "\n".join(header_lines)

    # Compact manifest / subproject table if room allows
    base_tok = estimate_tokens(base_text)
    manifest_budget = int(tier1_cap * 0.72)
    if manifests and base_tok < manifest_budget:
        sub_head = "\n\n### 项目清单（Manifest）"
        sub_lines: list[str] = [sub_head]
        running_tok = base_tok + estimate_tokens(sub_head)
        max_m = 20 if tier1_cap >= 4000 else 10
        added = 0
        for m in manifests[:max_m]:
            desc = f" — {m.description}" if m.description else ""
            ver = f" v{m.version}" if m.version else ""
            label = f"{m.name}{ver}" if m.name else m.kind
            candidate = f"- `{m.rel_path}` ({m.kind}): {label}{desc}"
            ctok = estimate_tokens(candidate) + 1
            if running_tok + ctok > manifest_budget:
                sub_lines.append(f"- ...（其余 {len(manifests) - added} 个清单已省略）")
                break
            sub_lines.append(candidate)
            running_tok += ctok
            added += 1
        if added > 0:
            base_text += "\n".join(sub_lines[:1]) + "\n" + "\n".join(sub_lines[1:])

    # Dynamic pruned directory tree
    for max_depth, max_lines in ((3, 60), (2, 35), (2, 18), (1, 12)):
        tree = _render_dir_tree(scan, max_depth=max_depth, max_lines=max_lines)
        block = f"\n\n### 目录结构（已剪枝）\n```text\n{tree}\n```"
        if estimate_tokens(base_text + block) <= tier1_cap:
            return base_text + block

    return base_text


def _format_file_entry(f: FileSummary, *, max_syms: int = 12) -> str:
    tags: list[str] = []
    if f.is_entry:
        tags.append("入口")
    if f.task_matches > 0:
        tags.append(f"任务命中×{f.task_matches}")
    if f.hotspot_score > 0:
        tags.append(f"热点 {f.hotspot_score}次")
    tag_s = f" [{', '.join(tags)}]" if tags else ""
    lines = [f"- **`{f.rel_path}`** ({f.language}, {f.line_count}L){tag_s}"]
    if f.docstring:
        lines.append(f"  - 说明：{f.docstring}")
    if f.namespaces:
        lines.append(f"  - 命名空间：{', '.join(f.namespaces[:4])}")
    if f.routes:
        lines.append(f"  - 路由/子命令：{', '.join(f'`{r}`' for r in f.routes[:6])}")
    if f.symbols:
        shown_syms = f.symbols[:max_syms]
        sym_text = "; ".join(f"`{s.format_short()}`" for s in shown_syms)
        more = len(f.symbols) - len(shown_syms)
        suffix = f" 等 +{more}" if more > 0 else ""
        lines.append(f"  - 符号：{sym_text}{suffix}")
    return "\n".join(lines)


def _render_tier2(
    scan: ScanResult,
    remaining_tokens: int,
) -> tuple[str, int, int]:
    """Fill Tier 2 with highest-weighted source files & public symbols. Returns (text, included_files, included_symbols)."""
    if remaining_tokens < 80:
        return "", 0, 0

    candidates = [
        f
        for f in scan.files
        if not f.oversized
        and not f.is_binary
        and (f.language in _SOURCE_LANGS or f.symbols or f.routes or f.is_entry or f.task_matches > 0)
    ]
    candidates.sort(key=lambda f: (-f.task_matches, -f.weight, -f.hotspot_score, f.rel_path))
    if not candidates:
        return "", 0, 0

    lines: list[str] = ["", "## Tier 2 · 核心模块与公开符号骨架"]
    used = estimate_tokens("\n".join(lines))
    included_files = 0
    included_symbols = 0

    for f in candidates:
        max_syms = 14 if (f.task_matches > 0 or f.is_entry or f.weight >= 35.0) else 8
        block = _format_file_entry(f, max_syms=max_syms)
        tok = estimate_tokens(block) + 1
        if used + tok > remaining_tokens:
            # Try compact single-line fallback with fewer symbols
            compact = _format_file_entry(f, max_syms=3)
            ctok = estimate_tokens(compact) + 1
            if used + ctok <= remaining_tokens:
                lines.append(compact)
                used += ctok
                included_files += 1
                included_symbols += min(len(f.symbols), 3)
            continue
        lines.append(block)
        used += tok
        included_files += 1
        included_symbols += min(len(f.symbols), max_syms)

    if included_files == 0:
        return "", 0, 0
    skipped = len(candidates) - included_files
    if skipped > 0:
        note = f"\n> 受 Token 预算约束，其余 {skipped} 个低权重源码文件已折叠。"
        if used + estimate_tokens(note) <= remaining_tokens:
            lines.append(note)
    return "\n".join(lines), included_files, included_symbols


def _build_dependency_edges(scan: ScanResult, limit: int = 18) -> list[str]:
    """Summarize high-frequency internal/external import dependencies across modules."""
    edges: Counter[str] = Counter()
    for f in scan.files:
        if not f.imports or f.is_test:
            continue
        src_mod = f.rel_path.split("/", 1)[0] if "/" in f.rel_path else "(root)"
        for imp in f.imports[:8]:
            target = imp.lstrip(".").split(".", 1)[0].split("/", 1)[0].strip()
            if not target or target == src_mod:
                continue
            edges[f"{src_mod} → {target}"] += 1
    return [f"{edge} ({cnt})" for edge, cnt in edges.most_common(limit)]


def _render_tier3(
    scan: ScanResult,
    hotspots: GitHotspotResult,
    remaining_tokens: int,
) -> str:
    if remaining_tokens < 80:
        return ""
    sections: list[str] = []
    used = 0
    header = "\n## Tier 3 · 热点变更、依赖与扫描边界"
    used += estimate_tokens(header)
    if used >= remaining_tokens:
        return ""

    # Git hotspots
    if hotspots.available and hotspots.counts:
        hs_lines = ["", "### 近 90 天 Git 变更热点"]
        hs_tok = estimate_tokens("\n".join(hs_lines))
        for item in hotspots.top(18):
            row = f"- `{item['path']}` ({item['changes']} 次)"
            t = estimate_tokens(row) + 1
            if used + hs_tok + t > remaining_tokens:
                break
            hs_lines.append(row)
            hs_tok += t
        if len(hs_lines) > 2:
            sections.append("\n".join(hs_lines))
            used += hs_tok
    elif not hotspots.available:
        note = f"\n- **Git 热点**：已降级跳过（原因：{hotspots.reason or 'unavailable'}）"
        if used + estimate_tokens(note) <= remaining_tokens:
            sections.append(note)
            used += estimate_tokens(note)

    # Dependency summary
    dep_edges = _build_dependency_edges(scan, limit=18)
    if dep_edges and used + 40 < remaining_tokens:
        dep_lines = ["", "### 高频模块依赖"]
        dep_text = ", ".join(dep_edges)
        candidate = "\n".join(dep_lines + [f"- {dep_text}"])
        cand_tok = estimate_tokens(candidate)
        if used + cand_tok <= remaining_tokens:
            sections.append(candidate)
            used += cand_tok

    # Oversized files (metadata only)
    if scan.oversized_files and used + 40 < remaining_tokens:
        ov_lines = ["", "### 超大文件（>1MB，仅记元数据未读正文）"]
        ov_tok = estimate_tokens("\n".join(ov_lines))
        for ov in scan.oversized_files[:12]:
            mb = ov["size_bytes"] / (1024 * 1024)
            row = f"- `{ov['path']}` ({mb:.2f} MB, {ov['language']})"
            rt = estimate_tokens(row) + 1
            if used + ov_tok + rt > remaining_tokens:
                break
            ov_lines.append(row)
            ov_tok += rt
        if len(ov_lines) > 2:
            sections.append("\n".join(ov_lines))

    if not sections:
        return ""
    return header + "\n" + "\n".join(sections)


def _enforce_hard_budget(markdown: str, budget: int) -> str:
    """Guarantee `estimate_tokens(markdown) <= budget` via line-level tail truncation."""
    if estimate_tokens(markdown) <= budget:
        return markdown
    lines = markdown.splitlines()
    suffix = "\n\n> [已按预算上限截断]"
    suffix_tok = estimate_tokens(suffix)
    kept: list[str] = []
    used = suffix_tok
    for line in lines:
        t = estimate_tokens(line) + 1
        if used + t > budget:
            break
        kept.append(line)
        used += t
    out = "\n".join(kept).rstrip() + suffix
    while out and estimate_tokens(out) > budget and kept:
        kept.pop()
        out = "\n".join(kept).rstrip() + suffix
    if estimate_tokens(out) > budget:
        # Extreme fallback
        out = out[: max(0, int(budget / 1.5))]
    return out


def _scan_and_collect_hotspots(repo_path: Path) -> tuple[ScanResult, GitHotspotResult]:
    """Validate `repo_path`, then overlap read-only Git hotspot collection with repository scanning."""
    resolved = Path(repo_path).resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise PackError(f"仓库目录不存在或不是文件夹: {repo_path}")
    with ThreadPoolExecutor(max_workers=1) as pool:
        hs_future = pool.submit(collect_git_hotspots, resolved)
        scan = scan_repository(resolved)
        hotspots = hs_future.result()
    return scan, hotspots


def compile_context_pack(
    repo_path: Path,
    *,
    budget: int = 16000,
    task: str = "",
) -> PackBuildResult:
    """Pure in-memory compilation of repository context within `budget` estimated tokens."""
    if budget < _MIN_BUDGET:
        raise PackError(f"Token 预算过小: {budget}（最低 {_MIN_BUDGET}）")

    t0 = time.perf_counter()
    scan, hotspots = _scan_and_collect_hotspots(repo_path)
    task_tokens = _tokenize_task(task)
    _score_files(scan, hotspots, task_tokens)

    effective_budget = int(budget * _HEADROOM_RATIO)
    tier1_cap = max(300, int(effective_budget * 0.34))
    tier1_text = _render_tier1(scan, task, tier1_cap)
    t1_tok = estimate_tokens(tier1_text)

    rem_after_t1 = max(0, effective_budget - t1_tok)
    tier2_cap = int(rem_after_t1 * 0.80)
    tier2_text, included_files, included_symbols = _render_tier2(scan, tier2_cap)
    t2_tok = estimate_tokens(tier2_text)

    rem_after_t2 = max(0, effective_budget - t1_tok - t2_tok)
    tier3_text = _render_tier3(scan, hotspots, rem_after_t2)
    t3_tok = estimate_tokens(tier3_text)

    parts = [tier1_text]
    if tier2_text:
        parts.append(tier2_text)
    if tier3_text:
        parts.append(tier3_text)
    raw_md = "\n".join(parts).rstrip() + "\n"
    final_md = _enforce_hard_budget(redact_chat_text(raw_md), budget)
    est_tokens = estimate_tokens(final_md)
    ratio = round(scan.total_raw_tokens / max(est_tokens, 1), 2) if scan.total_raw_tokens > 0 else 1.0
    duration_ms = int((time.perf_counter() - t0) * 1000)

    return PackBuildResult(
        repo_path=str(scan.repo_path),
        repo_name=scan.repo_name,
        budget=budget,
        effective_budget=effective_budget,
        estimated_tokens=est_tokens,
        raw_tokens=scan.total_raw_tokens,
        compression_ratio=ratio,
        task=task.strip(),
        markdown=final_md,
        file_count=len(scan.files),
        included_files=included_files,
        symbol_count=included_symbols,
        language_counts=scan.language_counts,
        entry_files=[f.rel_path for f in scan.files if f.is_entry][:20],
        skipped_sensitive=scan.skipped_sensitive,
        skipped_symlinks=scan.skipped_symlinks,
        skipped_unreadable=scan.skipped_unreadable,
        oversized_count=len(scan.oversized_files),
        git_hotspots=hotspots.to_dict(),
        duration_ms=duration_ms,
        tier_tokens={"tier1": t1_tok, "tier2": t2_tok, "tier3": t3_tok},
    )


def build_context_pack(
    paths: AppPaths,
    repo_path: Path,
    *,
    budget: int = 16000,
    task: str = "",
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Compile a context pack and atomically write the report to `reports/pack-<repo>-<ts>.md`."""
    res = compile_context_pack(repo_path, budget=budget, task=task)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = (
        Path(out_path)
        if out_path is not None
        else paths.reports_dir / f"pack-{_repo_slug(res.repo_name)}-{stamp}.md"
    )
    _atomic_write_text(dest, res.markdown)

    return {
        "ok": True,
        "repo_path": res.repo_path,
        "repo_name": res.repo_name,
        "report_path": str(dest),
        "path": str(dest),
        "budget": res.budget,
        "effective_budget": res.effective_budget,
        "estimated_tokens": res.estimated_tokens,
        "raw_tokens": res.raw_tokens,
        "compression_ratio": res.compression_ratio,
        "task": res.task,
        "file_count": res.file_count,
        "included_files": res.included_files,
        "symbol_count": res.symbol_count,
        "language_counts": res.language_counts,
        "entry_files": res.entry_files,
        "skipped_sensitive": res.skipped_sensitive,
        "skipped_symlinks": res.skipped_symlinks,
        "skipped_unreadable": res.skipped_unreadable,
        "oversized_count": res.oversized_count,
        "git_hotspots": res.git_hotspots,
        "tier_tokens": res.tier_tokens,
        "duration_ms": res.duration_ms,
        "preview": res.markdown[:2000],
        "message": (
            f"已生成 ContextPack：{dest}（{res.estimated_tokens:,}/{res.budget:,} token，"
            f"压缩比 {res.compression_ratio}x，耗时 {res.duration_ms} ms）"
        ),
    }


def get_repo_stats(repo_path: Path, *, sample_budget: int = 16000) -> dict[str, Any]:
    """Return read-only repository statistics, Git hotspots, and compression ratio estimate."""
    t0 = time.perf_counter()
    scan, hotspots = _scan_and_collect_hotspots(repo_path)
    _score_files(scan, hotspots, [])

    # Quick compression preview against sample budget
    effective_budget = int(sample_budget * _HEADROOM_RATIO)
    t1 = _render_tier1(scan, "", max(300, int(effective_budget * 0.34)))
    t1_tok = estimate_tokens(t1)
    t2, inc_files, inc_syms = _render_tier2(scan, int(max(0, effective_budget - t1_tok) * 0.80))
    t3 = _render_tier3(scan, hotspots, max(0, effective_budget - t1_tok - estimate_tokens(t2)))
    md = _enforce_hard_budget(redact_chat_text("\n".join(x for x in (t1, t2, t3) if x).rstrip() + "\n"), sample_budget)
    est_tok = estimate_tokens(md)
    ratio = round(scan.total_raw_tokens / max(est_tok, 1), 2) if scan.total_raw_tokens > 0 else 1.0
    total_ms = int((time.perf_counter() - t0) * 1000)

    return {
        "ok": True,
        "repo_path": str(scan.repo_path),
        "repo_name": scan.repo_name,
        "file_count": len(scan.files),
        "directory_count": len(scan.directories),
        "total_bytes": scan.total_bytes,
        "raw_tokens": scan.total_raw_tokens,
        "sample_budget": sample_budget,
        "estimated_pack_tokens": est_tok,
        "compression_ratio": ratio,
        "included_files": inc_files,
        "included_symbols": inc_syms,
        "language_counts": scan.language_counts,
        "language_bytes": scan.language_bytes,
        "entry_files": [f.rel_path for f in scan.files if f.is_entry][:20],
        "manifest_count": len(scan.manifests),
        "skipped_sensitive": scan.skipped_sensitive,
        "skipped_symlinks": scan.skipped_symlinks,
        "skipped_ignored_dirs": scan.skipped_ignored_dirs,
        "skipped_unreadable": scan.skipped_unreadable,
        "oversized_count": len(scan.oversized_files),
        "binary_count": scan.binary_count,
        "git_hotspots": hotspots.to_dict(),
        "duration_ms": total_ms,
        "message": (
            f"{scan.repo_name}: {len(scan.files)} 文件，原始 ~{scan.total_raw_tokens:,} token → "
            f"{sample_budget:,} 预算压缩 ~{est_tok:,} token（{ratio}x，耗时 {total_ms} ms）"
        ),
    }
