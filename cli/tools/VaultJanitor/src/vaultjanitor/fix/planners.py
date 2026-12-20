"""F-01 至 F-05 修复计划生成器（严格只读分析库文件并生成计划项）。"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import posixpath
import re
from typing import Any, Callable
from urllib.parse import unquote

from ..config import VaultConfig
from ..mdparse import (
    _HTML_ATTR_RE,
    _SKIP_SCHEME_RE,
    _build_line_starts,
    _check_date_value,
    _extract_markdown_links,
    _extract_wiki_links,
    _SIMPLE_KV_RE,
    _split_tags_string,
    _strip_inline_comment,
    _strip_quotes,
    mask_code_regions,
    parse_frontmatter,
    read_text_with_encoding,
)
from ..models import PlanAction
from ..safety import ensure_rel_in_vault_writable
from ..resolver import file_uri_or_abs_to_path, is_absolute_local_path
from ..utils import norm_rel_path, sha256_file
from ..walker import walk_vault


NextIdFn = Callable[[str], str]


def _stat_and_hash(cfg: VaultConfig, rel_path: str) -> tuple[Path, int, int, str] | None:
    target = ensure_rel_in_vault_writable(cfg.vault_path, rel_path)
    if not target.is_file():
        return None
    st = target.stat()
    return target, st.st_size, st.st_mtime_ns, sha256_file(target)


def _is_still_empty_kind(cfg: VaultConfig, target_path: Path, code: str) -> bool:
    """修复计划生成时重新核对：文件当前内容是否仍符合扫描时的“空/残篇”判定。"""
    try:
        text, _encoding, _bom, read_err = read_text_with_encoding(target_path)
    except OSError:
        return False
    if read_err:
        return False
    if code == "empty_file":
        return len(text) == 0
    fm = parse_frontmatter(text, cfg.date_keys)
    if fm.status == "unclosed":
        return False
    body = text[fm.end_offset :] if fm.status in ("simple", "complex", "invalid") else text
    stripped = [ln.strip() for ln in body.splitlines() if ln.strip()]
    if code == "empty_body":
        return len(stripped) == 0
    if code == "heading_only":
        return len(stripped) == 1 and re.match(r"^[ ]{0,3}#[ \t]+\S", stripped[0]) is not None
    return False


def plan_f01_empty_notes(
    cfg: VaultConfig,
    r06_rule: dict[str, Any] | None,
    next_id: NextIdFn,
    *,
    include_heading_only: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-01: 空笔记归档（移至隔离区）。默认仅归档 empty_file 与 empty_body。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    if not r06_rule:
        return actions, manual

    allowed_codes = {"empty_file", "empty_body"}
    if include_heading_only:
        allowed_codes.add("heading_only")

    for f in r06_rule.get("findings", []):
        rel = norm_rel_path(f["path"])
        code = str(f.get("code", ""))
        if code not in allowed_codes:
            manual.append(
                {
                    "fix_id": "F-01",
                    "path": rel,
                    "reason": f"残篇类型 {code} 默认不自动归档，需人工确认或加 --include-heading-only",
                }
            )
            continue
        info = _stat_and_hash(cfg, rel)
        if info is None:
            manual.append({"fix_id": "F-01", "path": rel, "reason": "文件当前已不存在"})
            continue
        _, size, mtime_ns, sha = info
        if not _is_still_empty_kind(cfg, cfg.vault_path / Path(*rel.split("/")), code):
            manual.append(
                {
                    "fix_id": "F-01",
                    "path": rel,
                    "reason": "文件内容在扫描后已变化，不再符合空笔记/残篇判定，已跳过并请重扫",
                }
            )
            continue
        act = PlanAction(
            action_id=next_id("F-01"),
            fix_id="F-01",
            op="quarantine",
            path=rel,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
            expected_sha256=sha,
            summary=f"隔离空笔记（{code}）至 quarantine 目录",
            before_preview=f"存在 ({size} B, {code})",
            after_preview="移动至 %LOCALAPPDATA%\\VaultJanitor\\quarantine\\<timestamp>\\" + rel.replace("/", "\\"),
            reason=f"F-01 {code}",
            risk="low",
        )
        actions.append(act.to_dict())
    return actions, manual


def _compute_relative_target(source_rel: str, dest_rel: str) -> str:
    src_dir = posixpath.dirname(norm_rel_path(source_rel)) or "."
    rel = posixpath.relpath(norm_rel_path(dest_rel), start=src_dir)
    return rel.replace("\\", "/")


def _format_link_target_replacement(
    link_kind: str,
    new_target_path: str,
    anchor: str,
    old_match: str,
    full_text: str,
    start: int,
    end: int,
) -> tuple[int, int, str, str]:
    """根据链接类型生成精确替换区间，若 Markdown 目标含空格则安全包裹 <...>。"""
    combined = f"{new_target_path}#{anchor}" if anchor else new_target_path
    if link_kind in ("md_link", "md_image", "md_ref") and " " in combined:
        has_angle_left = start > 0 and full_text[start - 1] == "<"
        has_angle_right = end < len(full_text) and full_text[end] == ">"
        if not (has_angle_left and has_angle_right):
            return start, end, old_match, f"<{combined}>"
    return start, end, old_match, combined


def plan_f02_link_syntax(
    cfg: VaultConfig,
    r10_rule: dict[str, Any] | None,
    next_id: NextIdFn,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-02: 链接写法修复（反斜杠改正斜杠、解码 %20、唯一可判定绝对路径转相对路径）。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    if not r10_rule:
        return actions, manual

    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in r10_rule.get("findings", []):
        by_file[norm_rel_path(f["path"])].append(f)

    for rel, f_list in sorted(by_file.items()):
        info = _stat_and_hash(cfg, rel)
        if info is None:
            continue
        target_path, size, mtime_ns, sha = info
        text, encoding, _has_bom, read_err = read_text_with_encoding(target_path)
        if read_err:
            manual.append({"fix_id": "F-02", "path": rel, "reason": f"编码读取异常跳过：{read_err}"})
            continue

        for f in f_list:
            d = f.get("detail") or {}
            issues = d.get("issues") or []
            if "outside_vault" in issues:
                manual.append(
                    {
                        "fix_id": "F-02",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": f"库外路径无法自动改为库内链接：{d.get('raw_target')}",
                    }
                )
                continue
            if not d.get("auto_fixable") or not d.get("resolved_path"):
                manual.append(
                    {
                        "fix_id": "F-02",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": f"目标未唯一确定，跳过自动修复：{d.get('raw_target')}",
                    }
                )
                continue

            s = int(d["start"])
            e = int(d["end"])
            old_match = str(d["raw_match"])
            if s < 0 or e > len(text) or text[s:e] != old_match:
                manual.append(
                    {
                        "fix_id": "F-02",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": "文件内容偏移与扫描报告不匹配，请重扫",
                    }
                )
                continue

            link_kind = str(d["link_kind"])
            anchor = str(d.get("anchor") or "")
            raw_tp = str(d.get("target_path") or "")
            resolved_rel = norm_rel_path(str(d["resolved_path"]))
            resolved_abs = cfg.vault_path / Path(*resolved_rel.split("/"))
            if not resolved_abs.is_file():
                manual.append(
                    {
                        "fix_id": "F-02",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": f"目标文件当前已不存在，跳过修复：{resolved_rel}",
                    }
                )
                continue

            if any(k in issues for k in ("absolute_path", "file_uri")):
                if link_kind in ("wiki", "wiki_embed"):
                    # Wiki 链接按库根/最短路径解析，不生成 ../ 相对路径
                    new_tp = (
                        posixpath.splitext(resolved_rel)[0]
                        if link_kind == "wiki" and posixpath.splitext(resolved_rel)[1].lower() in (".md", ".markdown")
                        else resolved_rel
                    )
                else:
                    new_tp = _compute_relative_target(rel, resolved_rel)
            else:
                new_tp = unquote(raw_tp.replace("\\", "/"))
                if new_tp != raw_tp.replace("\\", "/"):
                    # 解码 %20 后必须仍解析到同一目标；否则可能是真实文件名含 %20，跳过避免改坏
                    if link_kind not in ("wiki", "wiki_embed"):
                        candidate_rel = posixpath.normpath(
                            posixpath.join(posixpath.dirname(rel) or ".", new_tp)
                        )
                        if candidate_rel.lower() != resolved_rel.lower():
                            manual.append(
                                {
                                    "fix_id": "F-02",
                                    "path": rel,
                                    "line": f.get("line"),
                                    "reason": f"解码 %20 后会指向其他目标，已跳过（{raw_tp}）",
                                }
                            )
                            continue

            rep_s, rep_e, rep_old, rep_new = _format_link_target_replacement(
                link_kind, new_tp, anchor, old_match, text, s, e
            )
            if rep_new == rep_old:
                continue

            act = PlanAction(
                action_id=next_id("F-02"),
                fix_id="F-02",
                op="rewrite_file",
                path=rel,
                expected_size=size,
                expected_mtime_ns=mtime_ns,
                expected_sha256=sha,
                summary=f"第 {f.get('line')} 行修正链接写法：{rep_old} -> {rep_new}",
                before_preview=rep_old,
                after_preview=rep_new,
                edits=[
                    {
                        "type": "replace_span",
                        "start": rep_s,
                        "end": rep_e,
                        "old_text": rep_old,
                        "new_text": rep_new,
                    }
                ],
                reason=f"F-02 {','.join(issues)}",
                risk="low",
            ).to_dict()
            act["encoding"] = "utf-8" if encoding == "utf-8-sig" else encoding
            actions.append(act)

    return actions, manual


def plan_f03_unique_broken_links(
    cfg: VaultConfig,
    r01_rule: dict[str, Any] | None,
    next_id: NextIdFn,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-03: 断链修复（仅在去扩展名后于库内唯一匹配到一篇笔记时才产计划）。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    if not r01_rule:
        return actions, manual

    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in r01_rule.get("findings", []):
        if f.get("code") == "missing_link":
            by_file[norm_rel_path(f["path"])].append(f)

    for rel, f_list in sorted(by_file.items()):
        info = _stat_and_hash(cfg, rel)
        if info is None:
            continue
        target_path, size, mtime_ns, sha = info
        text, encoding, _has_bom, read_err = read_text_with_encoding(target_path)
        if read_err:
            manual.append({"fix_id": "F-03", "path": rel, "reason": f"编码读取异常跳过：{read_err}"})
            continue

        for f in f_list:
            d = f.get("detail") or {}
            cands = d.get("unique_note_candidates") or []
            if len(cands) != 1:
                manual.append(
                    {
                        "fix_id": "F-03",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": f"无法唯一确定目标笔记（候选 {len(cands)} 个）：{d.get('raw_target')}",
                    }
                )
                continue

            dest_rel = norm_rel_path(cands[0])
            if not (cfg.vault_path / Path(*dest_rel.split("/"))).is_file():
                manual.append(
                    {
                        "fix_id": "F-03",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": f"候选目标文件当前已不存在，跳过修复：{dest_rel}",
                    }
                )
                continue
            s = int(d["start"])
            e = int(d["end"])
            old_match = str(d["raw_match"])
            if s < 0 or e > len(text) or text[s:e] != old_match:
                manual.append(
                    {
                        "fix_id": "F-03",
                        "path": rel,
                        "line": f.get("line"),
                        "reason": "文件内容偏移与扫描报告不匹配，请重扫",
                    }
                )
                continue

            link_kind = str(d["link_kind"])
            anchor = str(d.get("anchor") or "")
            if link_kind in ("wiki", "wiki_embed"):
                no_ext = posixpath.splitext(dest_rel)[0]
                new_tp = no_ext
            else:
                new_tp = _compute_relative_target(rel, dest_rel)

            rep_s, rep_e, rep_old, rep_new = _format_link_target_replacement(
                link_kind, new_tp, anchor, old_match, text, s, e
            )
            if rep_new == rep_old:
                continue

            act = PlanAction(
                action_id=next_id("F-03"),
                fix_id="F-03",
                op="rewrite_file",
                path=rel,
                expected_size=size,
                expected_mtime_ns=mtime_ns,
                expected_sha256=sha,
                summary=f"第 {f.get('line')} 行唯一匹配修复断链：{rep_old} -> {rep_new}",
                before_preview=rep_old,
                after_preview=rep_new,
                edits=[
                    {
                        "type": "replace_span",
                        "start": rep_s,
                        "end": rep_e,
                        "old_text": rep_old,
                        "new_text": rep_new,
                    }
                ],
                reason=f"F-03 unique match -> {dest_rel}",
                risk="medium",
            ).to_dict()
            act["encoding"] = "utf-8" if encoding == "utf-8-sig" else encoding
            actions.append(act)

    return actions, manual


def _normalize_simple_frontmatter_block(
    fm_block_text: str,
    date_keys: list[str],
    newline: str,
) -> tuple[str, list[str]]:
    """保守重写 simple frontmatter：去重键（保留首个非空）、tags 转列表、日期转 YYYY-MM-DD。"""
    lines = fm_block_text.splitlines()
    if len(lines) < 2:
        return fm_block_text, []
    open_delim = lines[0]
    close_delim = lines[-1]
    body_lines = lines[1:-1]
    date_key_set = {k.lower() for k in date_keys}

    # 先按顶层键分段，保留原始顺序
    entries: list[tuple[str | None, list[str]]] = []  # (key_or_none_for_comment_blank, raw_lines)
    i = 0
    while i < len(body_lines):
        ln = body_lines[i]
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            entries.append((None, [ln]))
            i += 1
            continue
        m = _SIMPLE_KV_RE.match(ln)
        if not m:
            # 保守兜底：遇到意外行放弃重写
            return fm_block_text, []
        key = m.group(1).strip()
        chunk = [ln]
        i += 1
        while i < len(body_lines):
            nxt = body_lines[i]
            if (
                nxt.startswith("- ")
                or nxt.startswith("  -")
                or (nxt and nxt[0].isspace())
                or nxt.strip() == "[]"
            ):
                chunk.append(nxt)
                i += 1
            else:
                break
        entries.append((key, chunk))

    def chunk_is_nonempty(chunk: list[str]) -> bool:
        m0 = _SIMPLE_KV_RE.match(chunk[0])
        if not m0:
            return True
        val0 = _strip_inline_comment((m0.group(2) or "").strip())
        if val0 and val0 != "[]":
            return True
        return len(chunk) > 1

    # 去重键：若重复，保留第一个非空值；全为空则保留第一个
    best_idx_for_key: dict[str, int] = {}
    for idx, (k, chunk) in enumerate(entries):
        if k is None:
            continue
        if k not in best_idx_for_key:
            best_idx_for_key[k] = idx
        else:
            prev_idx = best_idx_for_key[k]
            if not chunk_is_nonempty(entries[prev_idx][1]) and chunk_is_nonempty(chunk):
                best_idx_for_key[k] = idx

    keep_indices = set(best_idx_for_key.values())
    changes: list[str] = []
    out_lines: list[str] = [open_delim]

    for idx, (k, chunk) in enumerate(entries):
        if k is None:
            out_lines.extend(chunk)
            continue
        if idx not in keep_indices:
            changes.append(f"去除重复键 {k}")
            continue

        m0 = _SIMPLE_KV_RE.match(chunk[0])
        assert m0 is not None
        val_raw = (m0.group(2) or "").strip()
        val_clean = _strip_inline_comment(val_raw)

        # tags 字符串 -> YAML 列表
        if k.lower() in ("tags", "tag") and len(chunk) == 1 and val_clean and not val_clean.startswith("["):
            tags = _split_tags_string(val_clean)
            if tags:
                rendered = "[" + ", ".join(tags) + "]"
                out_lines.append(f"{k}: {rendered}")
                changes.append(f"{k} 字符串改为列表")
                continue

        # 日期规范化 YYYY-MM-DD
        if k.lower() in date_key_set and len(chunk) == 1 and val_clean:
            di = _check_date_value(k, val_clean)
            if di:
                out_lines.append(f"{k}: {di['suggested']}")
                changes.append(f"{k} 日期规范化 {di['value']} -> {di['suggested']}")
                continue

        out_lines.extend(chunk)

    out_lines.append(close_delim)
    trailing_nl = ""
    if fm_block_text.endswith("\r\n"):
        trailing_nl = "\r\n"
    elif fm_block_text.endswith("\n"):
        trailing_nl = "\n"
    elif fm_block_text.endswith("\r"):
        trailing_nl = "\r"
    new_block = newline.join(out_lines) + trailing_nl
    return new_block, changes


def plan_f04_frontmatter(
    cfg: VaultConfig,
    r07_rule: dict[str, Any] | None,
    next_id: NextIdFn,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-04: 保守 frontmatter 规范化（去 BOM、重复键、tags 转列表、日期统一 YYYY-MM-DD）。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    if not r07_rule:
        return actions, manual

    by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in r07_rule.get("findings", []):
        by_file[norm_rel_path(f["path"])].append(f)

    for rel, f_list in sorted(by_file.items()):
        has_manual_fm_issue = any(
            f.get("code") in ("complex_yaml", "unclosed_delimiter", "missing_open_delimiter")
            for f in f_list
        )
        has_bom = any(f.get("code") == "bom" for f in f_list)

        info = _stat_and_hash(cfg, rel)
        if info is None:
            continue
        target_path, size, mtime_ns, sha = info
        text, encoding, actual_bom, read_err = read_text_with_encoding(target_path)
        if read_err:
            manual.append({"fix_id": "F-04", "path": rel, "reason": f"编码读取异常跳过：{read_err}"})
            continue

        fm = parse_frontmatter(text, cfg.date_keys)
        edits: list[dict[str, Any]] = []
        notes: list[str] = []
        before_parts: list[str] = []
        after_parts: list[str] = []

        if actual_bom or has_bom:
            if actual_bom:
                edits.append({"type": "strip_bom"})
                notes.append("移除 UTF-8 BOM")
                before_parts.append("[UTF-8 BOM]")
                after_parts.append("[无 BOM]")

        if has_manual_fm_issue or fm.status in ("complex", "unclosed", "invalid"):
            manual.append(
                {
                    "fix_id": "F-04",
                    "path": rel,
                    "reason": f"frontmatter 状态为 {fm.status}（复杂嵌套或分隔符异常），保留原文待人工检查",
                }
            )
        elif fm.status == "simple":
            nl = "\r\n" if "\r\n" in text[: fm.end_offset] else "\n"
            old_block = text[fm.start_offset : fm.end_offset]
            new_block, changes = _normalize_simple_frontmatter_block(old_block, cfg.date_keys, nl)
            if changes and new_block != old_block:
                edits.append(
                    {
                        "type": "replace_span",
                        "start": fm.start_offset,
                        "end": fm.end_offset,
                        "old_text": old_block,
                        "new_text": new_block,
                    }
                )
                notes.extend(changes)
                before_parts.append(old_block.strip()[:300])
                after_parts.append(new_block.strip()[:300])

        if not edits:
            continue

        act = PlanAction(
            action_id=next_id("F-04"),
            fix_id="F-04",
            op="rewrite_file",
            path=rel,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
            expected_sha256=sha,
            summary="；".join(notes),
            before_preview="\n".join(before_parts),
            after_preview="\n".join(after_parts),
            edits=edits,
            reason="F-04 frontmatter normalize",
            risk="low",
        ).to_dict()
        act["encoding"] = "utf-8" if encoding == "utf-8-sig" else encoding
        actions.append(act)

    return actions, manual


def plan_f05_tag_aliases(
    cfg: VaultConfig,
    next_id: NextIdFn,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-05: 按 config.toml 中显式配置的 tag_aliases 映射表归一标签。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    aliases = {k.strip().lstrip("#"): v.strip().lstrip("#") for k, v in cfg.tag_aliases.items() if k.strip() and v.strip()}
    if not aliases:
        manual.append(
            {
                "fix_id": "F-05",
                "path": "",
                "reason": "config.toml 未配置 [fix.tag_aliases] 显式映射表，仅报告不自动改写",
            }
        )
        return actions, manual

    # 按长到短匹配避免前缀误替换；行内标签与别名映射大小写不敏感
    inline_pat = re.compile(
        r"(?:(?<=^)|(?<=[\s(\[{（【，。；：、,!！?？\"'‘“]))#("
        + "|".join(re.escape(k) for k in sorted(aliases, key=len, reverse=True))
        + r")(?=$|[\s)\]}）】，。；：、,!！?？\"'’”/])",
        re.IGNORECASE,
    )
    aliases_for_inline = {k.lower(): v for k, v in aliases.items()}

    walk = walk_vault(cfg)
    for ent in walk.notes:
        info = _stat_and_hash(cfg, ent.rel_path)
        if info is None:
            continue
        target_path, size, mtime_ns, sha = info
        text, encoding, _has_bom, read_err = read_text_with_encoding(target_path)
        if read_err:
            continue

        fm = parse_frontmatter(text, cfg.date_keys)
        file_edits: list[dict[str, Any]] = []
        notes: list[str] = []

        # 1) simple frontmatter 里的 tags / tag 值替换（大小写不敏感匹配 Tags:/TAG: 与别名键）。
        #    采用逐行 replace_span 而不是整块替换，避免与 F-04 的 frontmatter 整块编辑区间重叠。
        if fm.status == "simple" and fm.tags:
            fm_lines = text[fm.start_offset : fm.end_offset].splitlines(keepends=True)
            in_tags_list = False
            aliases_lower = {k.lower(): (k, v) for k, v in aliases.items()}
            offset = fm.start_offset
            for ln in fm_lines:
                line_start = offset
                offset += len(ln)
                stripped = ln.strip()
                if stripped == "---" or stripped == "...":
                    in_tags_list = False
                    continue
                if ln.lower().startswith(("tags:", "tag:")):
                    in_tags_list = True
                    m = re.match(r"^(tags?:[ \t]*)(.*?)(\r?\n?)$", ln, re.IGNORECASE)
                    if m and m.group(2).strip():
                        prefix, rest = m.group(1), m.group(2)
                        new_rest = rest
                        for src_t, dst_t in aliases.items():
                            new_rest = re.sub(
                                rf"(?<![A-Za-z0-9_\-/\u4e00-\u9fff]){re.escape(src_t)}(?![A-Za-z0-9_\-/\u4e00-\u9fff])",
                                dst_t,
                                new_rest,
                                flags=re.IGNORECASE,
                            )
                        if new_rest != rest:
                            s = line_start + len(prefix)
                            e = s + len(rest)
                            file_edits.append(
                                {
                                    "type": "replace_span",
                                    "start": s,
                                    "end": e,
                                    "old_text": text[s:e],
                                    "new_text": new_rest,
                                }
                            )
                            notes.append("frontmatter 标签别名归一")
                        in_tags_list = False
                    continue
                if in_tags_list and (ln.startswith("- ") or ln.startswith("  -")):
                    m = re.match(r"^([ \t]*-[ \t]+)(['\"]?)([^'\"\r\n#]+)(['\"]?)(.*?)(\r?\n?)$", ln)
                    if m and m.group(3).strip().lower() in aliases_lower:
                        dst_t = aliases_lower[m.group(3).strip().lower()][1]
                        s = line_start + len(m.group(1)) + len(m.group(2))
                        e = s + len(m.group(3))
                        file_edits.append(
                            {
                                "type": "replace_span",
                                "start": s,
                                "end": e,
                                "old_text": text[s:e],
                                "new_text": dst_t,
                            }
                        )
                        notes.append("frontmatter 标签别名归一")
                        continue
                    continue
                if ln and not ln[0].isspace():
                    in_tags_list = False

        # 2) 正文行内标签替换（跳过代码块、行内代码、链接内部与裸 URL）
        body_start = fm.end_offset if fm.status in ("simple", "complex", "invalid") else 0
        if fm.status != "unclosed":
            masked = mask_code_regions(text, start_offset=body_start)
            ls = _build_line_starts(text)
            _, w_spans = _extract_wiki_links(masked, text, ls, body_start)
            _, m_spans = _extract_markdown_links(masked, text, ls, body_start)
            chars = list(masked)
            for sp_s, sp_e in w_spans + m_spans:
                for k in range(max(sp_s, body_start), min(sp_e, len(chars))):
                    if chars[k] not in ("\n", "\r"):
                        chars[k] = " "
            tag_surface = "".join(chars)
            for m_url in re.finditer(r"https?://\S+", tag_surface):
                for k in range(m_url.start(), m_url.end()):
                    if chars[k] not in ("\n", "\r"):
                        chars[k] = " "
            tag_surface = "".join(chars)
            for m in inline_pat.finditer(tag_surface, body_start):
                src_t = m.group(1)
                # 行内匹配大小写不敏感：按小写映射查找目标
                dst_t = aliases_for_inline.get(src_t.lower())
                if dst_t is None:
                    continue
                if src_t == dst_t:
                    continue
                s, e = m.start(1), m.end(1)
                if text[s:e] == src_t:
                    file_edits.append(
                        {
                            "type": "replace_span",
                            "start": s,
                            "end": e,
                            "old_text": src_t,
                            "new_text": dst_t,
                        }
                    )
                    notes.append(f"#{src_t} -> #{dst_t}")

        if not file_edits:
            continue

        act = PlanAction(
            action_id=next_id("F-05"),
            fix_id="F-05",
            op="rewrite_file",
            path=ent.rel_path,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
            expected_sha256=sha,
            summary="标签归一：" + "；".join(dict.fromkeys(notes)),
            before_preview="; ".join(f"{k}" for k in aliases),
            after_preview="; ".join(f"{v}" for v in aliases.values()),
            edits=file_edits,
            reason="F-05 explicit tag_aliases",
            risk="low",
        ).to_dict()
        act["encoding"] = "utf-8" if encoding == "utf-8-sig" else encoding
        actions.append(act)

    return actions, manual


def _html_attachment_refs(cfg: VaultConfig) -> dict[str, list[str]]:
    """建立 附件相对路径(小写) -> 引用它的剪藏 HTML 列表，供 F-06 避免隔离后留下坏引用。"""
    index: dict[str, list[str]] = {}
    try:
        walk = walk_vault(cfg)
    except Exception:
        return index
    for h in walk.html_files:
        if h.size == 0 or h.size > 10 * 1024 * 1024:
            continue
        try:
            text, _enc, _bom, _err = read_text_with_encoding(cfg.vault_path / Path(*h.rel_path.split("/")))
        except OSError:
            continue
        html_dir = posixpath.dirname(norm_rel_path(h.rel_path)) or "."
        for m in _HTML_ATTR_RE.finditer(text):
            raw = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            if not raw or raw.startswith(("#", "//")) or _SKIP_SCHEME_RE.match(raw):
                continue
            cleaned = unquote(raw.split("#", 1)[0].split("?", 1)[0].strip()).replace("\\", "/")
            if not cleaned:
                continue
            cand = (
                posixpath.normpath(cleaned.lstrip("/"))
                if cleaned.startswith("/")
                else posixpath.normpath(posixpath.join(html_dir, cleaned))
            )
            index.setdefault(cand.lower(), []).append(h.rel_path)
    return index


def plan_f06_duplicate_attachments(
    cfg: VaultConfig,
    r05_rule: dict[str, Any] | None,
    next_id: NextIdFn,
    *,
    keep_paths: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """F-06: 重复附件隔离（默认关闭）。需按组用 keep_paths 指定保留的一份，其余隔离并改写引用。"""
    actions: list[dict[str, Any]] = []
    manual: list[dict[str, Any]] = []
    if not r05_rule:
        return actions, manual

    keep_norm: dict[str, str] = {}
    for raw in keep_paths or []:
        if not raw or not str(raw).strip():
            continue
        cleaned = norm_rel_path(str(raw).strip())
        keep_norm[cleaned.lower()] = cleaned

    groups: list[list[str]] = []
    for f in r05_rule.get("findings", []):
        if f.get("code") != "duplicate_attachment":
            continue
        detail = f.get("detail") or {}
        raw_paths = detail.get("all_paths") or detail.get("paths") or []
        paths = [norm_rel_path(p) for p in raw_paths if p]
        if len(paths) >= 2:
            groups.append(paths)

    dup_to_keep: dict[str, str] = {}
    html_ref_index = _html_attachment_refs(cfg) if getattr(cfg, "parse_html_resources", True) else {}
    for paths in groups:
        selected = [p for p in paths if p.lower() in keep_norm]
        if not selected:
            manual.append(
                {
                    "fix_id": "F-06",
                    "path": paths[0],
                    "reason": (
                        f"重复附件组（{len(paths)} 份）需人工确认保留哪一份；"
                        "请用 fix --actions F-06 --keep-dup <相对路径> 指定保留项。候选："
                        + " | ".join(paths)
                    ),
                }
            )
            continue
        keep_rel = selected[0]
        keep_info = _stat_and_hash(cfg, keep_rel)
        if keep_info is None:
            manual.append({"fix_id": "F-06", "path": keep_rel, "reason": "指定的保留文件当前不存在"})
            continue
        if len(selected) > 1:
            manual.append(
                {
                    "fix_id": "F-06",
                    "path": paths[0],
                    "reason": "同一组重复附件指定了多个保留项，无法确定保留哪一份：" + " | ".join(selected),
                }
            )
            continue

        for rel in paths:
            if rel.lower() == keep_rel.lower():
                continue
            info = _stat_and_hash(cfg, rel)
            if info is None:
                manual.append({"fix_id": "F-06", "path": rel, "reason": "重复附件当前已不存在"})
                continue
            _, size, mtime_ns, sha = info
            if sha != keep_info[3]:
                manual.append({"fix_id": "F-06", "path": rel, "reason": "当前内容哈希与保留项不一致，已跳过"})
                continue
            # 若剪藏 HTML 相对引用该附件，隔离后无法安全改写 HTML 资源引用，转人工处理
            html_ref_files = html_ref_index.get(norm_rel_path(rel).lower(), [])
            if html_ref_files:
                manual.append(
                    {
                        "fix_id": "F-06",
                        "path": rel,
                        "reason": "该附件被剪藏 HTML 引用，隔离前请人工确认是否保留：" + " | ".join(html_ref_files),
                    }
                )
                continue
            act = PlanAction(
                action_id=next_id("F-06"),
                fix_id="F-06",
                op="quarantine",
                path=rel,
                expected_size=size,
                expected_mtime_ns=mtime_ns,
                expected_sha256=sha,
                summary=f"隔离内容重复附件（保留 {keep_rel}）",
                before_preview=f"重复副本 {rel}（与 {keep_rel} 内容相同）",
                after_preview="移动至 %LOCALAPPDATA%\\VaultJanitor\\quarantine\\<timestamp>\\" + rel.replace("/", "\\"),
                reason="F-06 duplicate attachment",
                risk="medium",
            ).to_dict()
            actions.append(act)
            dup_to_keep[rel.lower()] = keep_rel

    if not dup_to_keep:
        return actions, manual

    # 改写引用：把指向被隔离副本的 Markdown 链接 / Wiki 嵌入改到保留项
    walk = walk_vault(cfg)
    for ent in walk.notes:
        info = _stat_and_hash(cfg, ent.rel_path)
        if info is None:
            continue
        target_path, size, mtime_ns, sha = info
        text, encoding, _has_bom, read_err = read_text_with_encoding(target_path)
        if read_err:
            continue
        fm = parse_frontmatter(text, cfg.date_keys)
        body_start = fm.end_offset if fm.status in ("simple", "complex", "invalid") else 0
        if fm.status == "unclosed":
            continue

        masked = mask_code_regions(text, start_offset=body_start)
        ls = _build_line_starts(text)
        wiki_links, _ = _extract_wiki_links(masked, text, ls, body_start)
        md_links, _ = _extract_markdown_links(masked, text, ls, body_start)

        note_dir = posixpath.dirname(norm_rel_path(ent.rel_path)) or "."
        file_edits: list[dict[str, Any]] = []
        notes: list[str] = []
        for lk in wiki_links + md_links:
            if lk.kind not in ("md_image", "wiki_embed", "md_link", "md_ref"):
                continue
            raw_tp = (lk.target_path or "").strip()
            if not raw_tp or raw_tp.startswith("#"):
                continue

            dup_key: str | None = None
            resolved_rel: str | None = None
            if is_absolute_local_path(raw_tp):
                abs_p = file_uri_or_abs_to_path(raw_tp)
                if abs_p is not None:
                    try:
                        resolved_rel = str(abs_p.resolve().relative_to(cfg.vault_path.resolve())).replace("\\", "/")
                    except (ValueError, OSError):
                        resolved_rel = None
                if resolved_rel and resolved_rel.lower() in dup_to_keep:
                    dup_key = resolved_rel.lower()
            elif lk.kind in ("md_image", "md_link", "md_ref"):
                rel_candidate = posixpath.normpath(
                    posixpath.join(note_dir, unquote(raw_tp.replace("\\", "/")))
                )
                if not rel_candidate.startswith("../") and not rel_candidate.startswith("/"):
                    resolved_rel = rel_candidate
                    if rel_candidate.lower() in dup_to_keep:
                        dup_key = rel_candidate.lower()
            else:
                # Wiki 嵌入：支持完整相对路径、库根路径或仅文件名；同名多个候选时转人工不改写
                cleaned = raw_tp.replace("\\", "/").lstrip("/").lower()
                matched: list[str] = []
                for dup_rel in dup_to_keep:
                    base_name = posixpath.basename(dup_rel).lower()
                    if (
                        dup_rel == cleaned
                        or dup_rel.endswith("/" + cleaned)
                        or (base_name == posixpath.basename(cleaned) and not cleaned.startswith("."))
                    ):
                        matched.append(dup_rel)
                if len(matched) > 1:
                    manual.append(
                        {
                            "fix_id": "F-06",
                            "path": ent.rel_path,
                            "reason": f"同名附件存在多个重复候选，无法唯一改写 Wiki 链接：{raw_tp}",
                        }
                    )
                    continue
                if len(matched) == 1:
                    dup_key = matched[0]

            if dup_key is None:
                continue
            keep_rel = dup_to_keep[dup_key]
            if lk.kind in ("md_image", "md_link", "md_ref"):
                new_tp = _compute_relative_target(ent.rel_path, keep_rel)
            else:
                new_tp = keep_rel

            rep_s, rep_e, rep_old, rep_new = _format_link_target_replacement(
                lk.kind, new_tp, lk.anchor or "", lk.raw_match, text, lk.start, lk.end
            )
            if rep_new == rep_old:
                continue
            file_edits.append(
                {
                    "type": "replace_span",
                    "start": rep_s,
                    "end": rep_e,
                    "old_text": rep_old,
                    "new_text": rep_new,
                }
            )
            notes.append(f"第 {text.count(chr(10), 0, lk.start) + 1} 行 {rep_old} -> {rep_new}")

        if not file_edits:
            continue
        act = PlanAction(
            action_id=next_id("F-06"),
            fix_id="F-06",
            op="rewrite_file",
            path=ent.rel_path,
            expected_size=size,
            expected_mtime_ns=mtime_ns,
            expected_sha256=sha,
            summary="重复附件引用改写：" + "；".join(notes),
            before_preview="; ".join(notes),
            after_preview="引用改指向保留附件",
            edits=file_edits,
            reason="F-06 duplicate attachment reference",
            risk="medium",
        ).to_dict()
        act["encoding"] = "utf-8" if encoding == "utf-8-sig" else encoding
        actions.append(act)

    return actions, manual
