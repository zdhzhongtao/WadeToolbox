"""Markdown、保守 YAML frontmatter 与剪藏 HTML 的轻量解析器。"""

from __future__ import annotations

from bisect import bisect_right
import datetime
import hashlib
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote

from .models import FileEntry, FrontmatterInfo, LinkRef, ParsedNote


_SIMPLE_KV_RE = re.compile(r"^([A-Za-z0-9_\-\u4e00-\u9fff][A-Za-z0-9_\-\s\.\u4e00-\u9fff]*?):(?:[ \t]+(.*)|[ \t]*)$")
_LIST_ITEM_RE = re.compile(r"^[ \t]{2,}-[ \t]+(.*)$")
_DATE_CANONICAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_CANDIDATE_PATTERNS = (
    # YYYY-MM-DD HH:MM(:SS)? 或 YYYY-MM-DDTHH:MM(:SS)?...
    re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$"),
    # YYYY/MM/DD 或 YYYY.MM.DD 带或不带时间
    re.compile(r"^(\d{4})[/.](\d{1,2})[/.](\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$"),
    # YYYY年M月D日
    re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日$"),
)

_WIKI_LINK_RE = re.compile(r"(!?)\[\[([^\]\r\n]+)\]\]")
_REF_DEF_RE = re.compile(
    r"^[ ]{0,3}\[([^\[\]\r\n]+)\]:[ \t]+(<[^>\r\n]+>|\S+)",
    re.MULTILINE,
)
_INLINE_TAG_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[{（【，。；：、,!！?？\"'‘“]))#([A-Za-z\u4e00-\u9fff][A-Za-z0-9_\-/\u4e00-\u9fff]*)"
)
_HEX_COLOR_RE = re.compile(r"^[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3}(?:[0-9a-fA-F]{2})?)?$")
_HEADING_LINE_RE = re.compile(r"^[ ]{0,3}#{1,6}[ \t]+\S.*$")
_H1_LINE_RE = re.compile(r"^[ ]{0,3}#[ \t]+(.+?)[ \t]*#*[ \t]*$")
_WS_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")
_HTML_ATTR_RE = re.compile(
    r"<(?:img|script|link|source|video|audio|iframe|embed|a)\b[^<>]*?\b(?:src|href)\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s\"'>]+))",
    re.IGNORECASE,
)
_SKIP_SCHEME_RE = re.compile(
    r"^(?:(?:https?|mailto|tel|data|javascript|javacript|obsidian|app|ftp|about|blob):|(?!file://)[A-Za-z][A-Za-z0-9+.\-]{1,24}://)",
    re.IGNORECASE,
)
_HTML_LAZY_ATTR_RE = re.compile(
    r"<(?:img|script|link|source|video|audio|iframe|embed)\b[^<>]*?\b(data-src|data-original|poster|srcset)\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s\"'>]+))",
    re.IGNORECASE,
)
_CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)([^)'\"\r\n]+?)\1\s*\)", re.IGNORECASE)
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")


def read_text_with_encoding(path: Path) -> tuple[str, str, bool, str]:
    """按 UTF BOM -> utf-8 -> gb18030 顺序探测编码并返回 (text, encoding, has_bom, error)。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw[3:].decode("utf-8"), "utf-8-sig", True, ""
        except UnicodeDecodeError as exc:
            return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig", True, str(exc)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            # UTF-16 的 BOM 不是“UTF-8 BOM”，R-07/F-04 的 BOM 规则只针对 UTF-8 BOM
            return raw.decode("utf-16"), "utf-16", False, ""
        except UnicodeDecodeError as exc:
            return raw.decode("utf-8", errors="replace"), "utf-8", True, str(exc)

    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc, False, ""
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8", False, "无法按 utf-8/gb18030 严格解码，已使用替换字符"


def _detect_newline(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    if "\r" in text:
        return "\r"
    return "\n"


def _build_line_starts(text: str) -> list[int]:
    starts = [0]
    for idx, ch in enumerate(text):
        if ch == "\n":
            starts.append(idx + 1)
    return starts


def _offset_to_line_col(line_starts: list[int], offset: int) -> tuple[int, int]:
    line_idx = bisect_right(line_starts, offset) - 1
    if line_idx < 0:
        line_idx = 0
    return line_idx + 1, (offset - line_starts[line_idx]) + 1


def _strip_quotes(val: str) -> str:
    v = val.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
        inner = v[1:-1]
        if v[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        else:
            inner = inner.replace("''", "'")
        return inner
    return v


def _strip_inline_comment(val: str) -> str:
    """保守去掉非引号内的 ' # 注释'。"""
    in_quote: str | None = None
    escaped = False
    for i, ch in enumerate(val):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quote == '"':
            escaped = True
            continue
        if ch in ('"', "'"):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
            continue
        if ch == "#" and in_quote is None and i > 0 and val[i - 1].isspace():
            return val[:i].rstrip()
    return val.strip()


def _parse_inline_list(val: str) -> list[str] | None:
    """保守解析 [a, b, "c"]；若含嵌套结构则返回 None。"""
    v = val.strip()
    if not (v.startswith("[") and v.endswith("]")):
        return None
    inner = v[1:-1].strip()
    if not inner:
        return []
    # 检测嵌套容器或内联字典
    items: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    escaped = False
    for ch in inner:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_quote == '"':
            buf.append(ch)
            escaped = True
            continue
        if ch in ('"', "'"):
            buf.append(ch)
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
            continue
        if in_quote is None and ch in "[]{}":
            return None
        if in_quote is None and ch == ",":
            token = "".join(buf).strip()
            if token:
                items.append(_strip_quotes(token))
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(_strip_quotes(tail))
    return items


def _check_date_value(key: str, raw_val: str) -> dict[str, str] | None:
    v = _strip_quotes(raw_val).strip()
    if not v or _DATE_CANONICAL_RE.match(v):
        return None
    for pat in _DATE_CANDIDATE_PATTERNS:
        m = pat.match(v)
        if m:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            try:
                datetime.date(y, mo, d)
            except ValueError:
                continue
            canonical = f"{y:04d}-{mo:02d}-{d:02d}"
            if canonical != v:
                return {"key": key, "value": v, "suggested": canonical}
    return None


def _split_tags_string(raw: str) -> list[str]:
    v = _strip_quotes(raw).strip()
    if not v:
        return []
    if "," in v:
        return [t.strip().lstrip("#") for t in v.split(",") if t.strip()]
    if "，" in v:
        return [t.strip().lstrip("#") for t in v.split("，") if t.strip()]
    return [t.strip().lstrip("#") for t in v.split() if t.strip()]


def parse_frontmatter(text: str, date_keys: list[str]) -> FrontmatterInfo:
    """保守解析 Markdown frontmatter；复杂结构原样保留并标记 complex。"""
    if not text:
        return FrontmatterInfo(status="none", raw="", start_offset=0, end_offset=0)

    lines = text.splitlines(keepends=True)
    if not lines:
        return FrontmatterInfo(status="none", raw="", start_offset=0, end_offset=0)

    first_stripped = lines[0].rstrip("\r\n")
    if first_stripped.strip() != "---":
        # 检查是否疑似“缺失开头 ---”：前 20 行内出现独立 --- 且前面每行都是简单 key: val
        closing_idx: int | None = None
        if len(lines) >= 2 and _SIMPLE_KV_RE.match(first_stripped) and not first_stripped.startswith("#"):
            kv_ok = True
            for i in range(1, min(len(lines), 25)):
                s = lines[i].rstrip("\r\n")
                if s.strip() == "---":
                    closing_idx = i
                    break
                if not s.strip() or s.lstrip().startswith("#") or _LIST_ITEM_RE.match(s):
                    continue
                if not _SIMPLE_KV_RE.match(s):
                    kv_ok = False
                    break
            if kv_ok and closing_idx is not None:
                raw_block = "".join(lines[:closing_idx])
                end_off = sum(len(x) for x in lines[: closing_idx + 1])
                return FrontmatterInfo(
                    status="invalid",
                    raw=raw_block,
                    start_offset=0,
                    end_offset=end_off,
                    has_missing_open=True,
                    line_count=closing_idx,
                )
        return FrontmatterInfo(status="none", raw="", start_offset=0, end_offset=0)

    # 开头是 '---'，寻找闭合 '---' 或 '...'
    close_idx: int | None = None
    for i in range(1, len(lines)):
        s = lines[i].rstrip("\r\n").strip()
        if s in ("---", "..."):
            close_idx = i
            break

    if close_idx is None:
        return FrontmatterInfo(
            status="unclosed",
            raw="".join(lines[1:]),
            start_offset=0,
            end_offset=len(text),
            line_count=len(lines) - 1,
        )

    fm_lines = [ln.rstrip("\r\n") for ln in lines[1:close_idx]]
    raw_block = "".join(lines[1:close_idx])
    end_off = sum(len(x) for x in lines[: close_idx + 1])

    keys: list[str] = []
    seen_keys: set[str] = set()
    dup_keys: list[str] = []
    values: dict[str, Any] = {}
    tags: list[str] = []
    tags_is_string = False
    date_issues: list[dict[str, str]] = []
    complex_reasons: list[str] = []
    current_list_key: str | None = None
    date_key_set = {k.lower() for k in date_keys}

    for ln in fm_lines:
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in ln[: len(ln) - len(ln.lstrip())]:
            complex_reasons.append("包含制表符缩进")
            continue

        # 合法的下一行 0 缩进空列表，例如 `_wiz` 导出的 "tags:\n[]"
        if current_list_key is not None and stripped == "[]" and not ln[0].isspace():
            values[current_list_key] = []
            current_list_key = None
            continue

        # 块列表项（含缩进 '- xxx' 或无缩进 '- xxx'）
        if ln.startswith("- ") or ln.startswith("  -") or _LIST_ITEM_RE.match(ln):
            if current_list_key is None:
                complex_reasons.append("孤立列表项或结构异常")
                continue
            item_raw = ln.lstrip()[1:].strip()
            item_clean = _strip_inline_comment(item_raw)
            if item_clean.startswith("{") or item_clean.startswith("["):
                complex_reasons.append(f"字段 {current_list_key} 含嵌套对象/列表")
                continue
            if ":" in item_clean and not (
                len(item_clean) >= 2 and item_clean[0] == item_clean[-1] and item_clean[0] in ('"', "'")
            ):
                # 排除 URL（如 https://）
                if re.match(r"^[A-Za-z0-9_\-]+:\s", item_clean):
                    complex_reasons.append(f"字段 {current_list_key} 列表项含映射结构")
                    continue
            item_val = _strip_quotes(item_clean)
            lst = values.get(current_list_key)
            if isinstance(lst, list):
                lst.append(item_val)
            else:
                values[current_list_key] = [item_val]
            continue

        # 其他缩进行 -> 视为嵌套 YAML，保守标记 complex
        if ln[0].isspace():
            complex_reasons.append("包含缩进嵌套结构")
            continue

        m = _SIMPLE_KV_RE.match(ln)
        if not m:
            complex_reasons.append(f"无法保守解析的行: {stripped[:40]}")
            current_list_key = None
            continue

        key = m.group(1).strip()
        val_raw = (m.group(2) or "").strip()
        val_clean = _strip_inline_comment(val_raw)

        # 检测多行块标量、锚点、流式对象
        if val_clean in ("|", "|-", "|+", ">", ">-", ">+"):
            complex_reasons.append(f"字段 {key} 使用多行块标量")
            current_list_key = None
        elif val_clean.startswith("{") and val_clean.endswith("}"):
            complex_reasons.append(f"字段 {key} 使用内联对象")
            current_list_key = None
        elif val_clean.startswith(("&", "*")) and len(val_clean) > 1:
            complex_reasons.append(f"字段 {key} 使用 YAML 锚点/别名")
            current_list_key = None

        keys.append(key)
        if key in seen_keys:
            if key not in dup_keys:
                dup_keys.append(key)
        else:
            seen_keys.add(key)

        if val_clean == "":
            # 可能是后续块列表或空值
            if key not in values:
                values[key] = []
            current_list_key = key
            continue

        current_list_key = None
        if val_clean.startswith("["):
            parsed_list = _parse_inline_list(val_clean)
            if parsed_list is None:
                complex_reasons.append(f"字段 {key} 含复杂内联列表")
            else:
                if key not in values or (isinstance(values[key], list) and not values[key]) or values[key] == "":
                    values[key] = parsed_list
        else:
            scalar = _strip_quotes(val_clean)
            if key not in values or values[key] == "" or values[key] == []:
                values[key] = scalar
            if key.lower() in ("tags", "tag") and val_clean:
                tags_is_string = True
            if key.lower() in date_key_set:
                issue = _check_date_value(key, val_clean)
                if issue:
                    date_issues.append(issue)

    # 提取统一 tags 视图
    for tk in ("tags", "tag"):
        for k, v in values.items():
            if k.lower() == tk:
                if isinstance(v, list):
                    for item in v:
                        s = str(item).strip().lstrip("#")
                        if s:
                            tags.append(s)
                elif isinstance(v, str) and v.strip():
                    tags.extend(_split_tags_string(v))

    # 把未被后续列表填充的空 list 归一化为 ""（保留语义区分，复杂块忽略）
    for k, v in list(values.items()):
        if v == [] and k.lower() not in ("tags", "tag"):
            values[k] = ""

    status = "complex" if complex_reasons else "simple"
    return FrontmatterInfo(
        status=status,
        raw=raw_block,
        start_offset=0,
        end_offset=end_off,
        keys=keys,
        duplicate_keys=dup_keys,
        values=values,
        tags=tags,
        tags_is_string=tags_is_string,
        date_issues=date_issues,
        line_count=len(fm_lines),
        complex_reasons=complex_reasons,
    )


def mask_code_regions(text: str, start_offset: int = 0) -> str:
    """将围栏代码块与行内代码替换为空格（保留换行符），保证行号与字符偏移完全一致。"""
    if not text:
        return text
    sub = text[start_offset:]
    if "```" not in sub and "~~~" not in sub and "`" not in sub:
        return text
    out = list(text)
    # 跳过 frontmatter 区间
    pos = start_offset
    n = len(text)

    # 第一遍：围栏代码块（``` 或 ~~~）
    in_fence = False
    fence_char = ""
    fence_len = 0
    while pos < n:
        nl = text.find("\n", pos)
        line_end = n if nl == -1 else nl
        line = text[pos:line_end]
        if not in_fence:
            m = _FENCE_OPEN_RE.match(line)
            if m:
                seq = m.group(1)
                in_fence = True
                fence_char = seq[0]
                fence_len = len(seq)
                for i in range(pos, line_end):
                    if out[i] != "\r":
                        out[i] = " "
        else:
            for i in range(pos, line_end):
                if out[i] != "\r":
                    out[i] = " "
            stripped = line.lstrip(" ").rstrip("\r\n ")
            if (
                stripped
                and len(stripped) >= fence_len
                and all(ch == fence_char for ch in stripped)
            ):
                in_fence = False
                fence_char = ""
                fence_len = 0
        if nl == -1:
            break
        pos = nl + 1

    # 第二遍：行内代码（支持多反引号定界）
    i = start_offset
    while i < n:
        if out[i] == "`" and (i == 0 or out[i - 1] != "\\"):
            tick_end = i
            while tick_end < n and out[tick_end] == "`":
                tick_end += 1
            tick_len = tick_end - i
            # 向后查找相同长度的闭合反引号（不跨空行）
            j = tick_end
            close_start = -1
            while j < n:
                if out[j] == "\n" and j + 1 < n and out[j + 1] in ("\n", "\r"):
                    break
                if out[j] == "`":
                    ce = j
                    while ce < n and out[ce] == "`":
                        ce += 1
                    if ce - j == tick_len:
                        close_start = j
                        break
                    j = ce
                    continue
                j += 1
            if close_start != -1:
                close_end = close_start + tick_len
                for k in range(i, close_end):
                    if out[k] not in ("\n", "\r"):
                        out[k] = " "
                i = close_end
                continue
            i = tick_end
            continue
        i += 1

    return "".join(out)


def _split_target_and_anchor(raw_target: str) -> tuple[str, str]:
    """拆分路径与 #heading / #^block 锚点。"""
    t = raw_target.strip()
    if "#" not in t:
        return t, ""
    path_part, anchor = t.split("#", 1)
    return path_part.strip(), anchor.strip()


def _extract_markdown_links(
    masked: str,
    orig: str,
    line_starts: list[int],
    start_offset: int,
    *,
    _end_offset: int | None = None,
) -> tuple[list[LinkRef], list[tuple[int, int]]]:
    """提取 Markdown 行内链接/图片（支持平衡圆括号如 `笔记 (2).md` 和 `<...>`）以及引用式链接。"""
    refs: list[LinkRef] = []
    spans: list[tuple[int, int]] = []
    n = len(masked) if _end_offset is None else min(len(masked), _end_offset)
    i = start_offset

    # 预先采集引用式链接定义，便于只报真正定义了 URL/路径的项
    ref_defs: dict[str, tuple[str, int, int, int, int]] = {}
    for m in _REF_DEF_RE.finditer(masked, start_offset, n):
        label = m.group(1).strip().lower()
        target_raw = m.group(2).strip()
        if target_raw.startswith("<") and target_raw.endswith(">"):
            target_val = target_raw[1:-1].strip()
            t_start = m.start(2) + 1
            t_end = m.end(2) - 1
        else:
            target_val = target_raw
            t_start = m.start(2)
            t_end = m.end(2)
        ref_defs[label] = (target_val, m.start(), m.end(), t_start, t_end)
        target_path, anchor = _split_target_and_anchor(target_val)
        line_no, col_no = _offset_to_line_col(line_starts, m.start(2))
        refs.append(
            LinkRef(
                kind="md_ref",
                raw_target=target_val,
                target_path=target_path,
                anchor=anchor,
                alias=m.group(1).strip(),
                line=line_no,
                col=col_no,
                raw_match=orig[t_start:t_end],
                start=t_start,
                end=t_end,
                ref_label=m.group(1).strip(),
            )
        )
        spans.append((m.start(), m.end()))

    while i < n:
        ch = masked[i]
        is_image = False
        bracket_start = -1
        if ch == "!" and i + 1 < n and masked[i + 1] == "[":
            # 跳过 ![[...]]（交给 wiki 提取器处理）
            if i + 2 < n and masked[i + 2] == "[":
                i += 2
                continue
            if i > 0 and orig[i - 1] == "\\":
                i += 1
                continue
            is_image = True
            bracket_start = i + 1
            full_start = i
        elif ch == "[":
            if i + 1 < n and masked[i + 1] == "[":
                i += 2
                continue
            if i > 0 and orig[i - 1] == "\\":
                i += 1
                continue
            bracket_start = i
            full_start = i
        else:
            i += 1
            continue

        # 查找匹配的 ']'（允许嵌套一级方括号，例如 ![a[b]](c)）
        depth = 0
        j = bracket_start
        label_end = -1
        while j < n:
            c = masked[j]
            if c == "\n" and j + 1 < n and masked[j + 1] in ("\n", "\r"):
                break
            if c == "\\" and j + 1 < n:
                j += 2
                continue
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    label_end = j
                    break
            j += 1

        if label_end == -1:
            i += 1
            continue

        after = label_end + 1
        if after < n and masked[after] == "(":
            # 解析行内目标 (...)
            p = after + 1
            while p < n and masked[p] in (" ", "\t"):
                p += 1
            if p >= n:
                i = after + 1
                continue
            if masked[p] == "<":
                gt = masked.find(">", p + 1)
                nl = masked.find("\n", p + 1)
                if gt == -1 or (nl != -1 and nl < gt):
                    i = after + 1
                    continue
                target_start = p + 1
                target_end = gt
                close_paren = masked.find(")", gt + 1)
                if close_paren == -1 or (nl != -1 and nl < close_paren):
                    i = after + 1
                    continue
                raw_target = orig[target_start:target_end]
                full_end = close_paren + 1
            else:
                # 平衡圆括号扫描，同时允许末尾带 "title" / 'title'
                target_start = p
                paren_depth = 0
                q = p
                close_paren = -1
                title_start = -1
                while q < n:
                    cq = masked[q]
                    if cq in ("\n", "\r"):
                        break
                    if cq == "\\" and q + 1 < n:
                        q += 2
                        continue
                    if cq == "(":
                        paren_depth += 1
                    elif cq == ")":
                        if paren_depth == 0:
                            close_paren = q
                            break
                        paren_depth -= 1
                    elif cq in ('"', "'") and paren_depth == 0 and q > p and masked[q - 1] in (" ", "\t"):
                        title_start = q
                        # 寻找到闭合 ')'
                        cp = masked.find(")", q + 1)
                        nl = masked.find("\n", q + 1)
                        if cp != -1 and (nl == -1 or nl > cp):
                            close_paren = cp
                        break
                    q += 1
                if close_paren == -1:
                    i = after + 1
                    continue
                raw_end = title_start if title_start != -1 else close_paren
                raw_target = orig[target_start:raw_end].rstrip(" \t")
                target_end = target_start + len(raw_target)
                full_end = close_paren + 1

            # 避免把空的 [a]() 当成有效路径忽略或记录
            if raw_target != "":
                target_path, anchor = _split_target_and_anchor(raw_target)
                line_no, col_no = _offset_to_line_col(line_starts, target_start)
                refs.append(
                    LinkRef(
                        kind="md_image" if is_image else "md_link",
                        raw_target=raw_target,
                        target_path=target_path,
                        anchor=anchor,
                        alias=orig[bracket_start + 1 : label_end],
                        line=line_no,
                        col=col_no,
                        raw_match=orig[target_start:target_end],
                        start=target_start,
                        end=target_end,
                    )
                )
            spans.append((full_start, full_end))
            # 链接标签内可能嵌套图片/链接（例如 [![alt](pic.png)](note.md)），
            # 递归提取标签范围内的内层链接，避免内层附件被漏检/误判为孤儿。
            if label_end > bracket_start + 1 and label_end - bracket_start > 2:
                inner_refs, inner_spans = _extract_markdown_links(
                    masked, orig, line_starts, bracket_start + 1, _end_offset=label_end
                )
                if inner_refs:
                    refs.extend(inner_refs)
                if inner_spans:
                    spans.extend(inner_spans)
            i = full_end
            continue

        # 如果是 [text][ref] 形态，记录占位 span，以免里面文字干扰行内标签
        if after < n and masked[after] == "[":
            ref_close = masked.find("]", after + 1, n)
            if ref_close != -1 and "\n" not in masked[after:ref_close]:
                spans.append((full_start, ref_close + 1))
                i = ref_close + 1
                continue

        i = label_end + 1

    return refs, spans


def _extract_wiki_links(
    masked: str,
    orig: str,
    line_starts: list[int],
    start_offset: int,
) -> tuple[list[LinkRef], list[tuple[int, int]]]:
    if "[[" not in masked[start_offset:]:
        return [], []
    refs: list[LinkRef] = []
    spans: list[tuple[int, int]] = []
    for m in _WIKI_LINK_RE.finditer(masked, start_offset):
        if m.start() > 0 and orig[m.start() - 1] == "\\":
            continue
        is_embed = m.group(1) == "!"
        inner_start, inner_end = m.start(2), m.end(2)
        inner = orig[inner_start:inner_end]
        # 别名处理（支持表格内转义 \| 与普通 |）
        pipe_idx = -1
        for idx, ch in enumerate(inner):
            if ch == "|":
                pipe_idx = idx
                break
        if pipe_idx != -1:
            escaped_pipe = pipe_idx > 0 and inner[pipe_idx - 1] == "\\"
            target_end_rel = pipe_idx - 1 if escaped_pipe else pipe_idx
            target_full = inner[:target_end_rel]
            alias = inner[pipe_idx + 1 :]
            # raw_match 不包含转义反斜杠，替换目标时保留 \|Alias 的写法
            raw_end = inner_start + target_end_rel
        else:
            target_full = inner
            alias = ""
            raw_end = inner_end

        # 去掉 Obsidian 表格内转义反斜杠（例如 [[a\|b]] 已在上面处理）
        target_clean = target_full.strip()
        if not target_clean:
            continue
        target_path, anchor = _split_target_and_anchor(target_clean)
        line_no, col_no = _offset_to_line_col(line_starts, m.start())
        refs.append(
            LinkRef(
                kind="wiki_embed" if is_embed else "wiki",
                raw_target=target_clean,
                target_path=target_path,
                anchor=anchor,
                alias=alias.strip(),
                line=line_no,
                col=col_no,
                raw_match=orig[inner_start:raw_end],
                start=inner_start,
                end=raw_end,
            )
        )
        spans.append((m.start(), m.end()))
    return refs, spans


def _extract_inline_tags(
    masked: str,
    line_starts: list[int],
    start_offset: int,
    exclude_spans: list[tuple[int, int]],
) -> list[tuple[str, int]]:
    if "#" not in masked[start_offset:]:
        return []
    chars = list(masked)
    for s, e in exclude_spans:
        for k in range(max(s, start_offset), min(e, len(chars))):
            if chars[k] not in ("\n", "\r"):
                chars[k] = " "
    # 遮蔽裸 URL，防止 https://x.com#anchor 被误判为行内标签
    for m in re.finditer(r"https?://\S+", "".join(chars)):
        for k in range(m.start(), m.end()):
            if chars[k] not in ("\n", "\r"):
                chars[k] = " "

    tag_text = "".join(chars)
    tags: list[tuple[str, int]] = []
    for m in _INLINE_TAG_RE.finditer(tag_text, start_offset):
        tag = m.group(1).strip("/")
        if not tag:
            continue
        # 过滤纯数字（如 #2024）与常见 CSS 十六进制颜色值（如 #fff / #abc123 / #aabbccdd）
        if tag.isdigit():
            continue
        if _HEX_COLOR_RE.match(tag) and len(tag) in (3, 6, 8):
            continue
        line_no, _ = _offset_to_line_col(line_starts, m.start())
        tags.append((tag, line_no))
    return tags


def _normalize_body_and_tokens(body: str) -> tuple[str, int, bool, bool, str, list[str]]:
    """计算正文规范化哈希、字符数、是否为空/仅标题、提取标题与相似度词集。"""
    stripped_lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    is_empty_body = len(stripped_lines) == 0
    is_heading_only = False
    title = ""

    if stripped_lines:
        # 抽取第一个 H1 作为标题
        for ln in stripped_lines[:10]:
            m = _H1_LINE_RE.match(ln)
            if m:
                title = m.group(1).strip()
                break
        if len(stripped_lines) == 1 and _H1_LINE_RE.match(stripped_lines[0]):
            # 仅剩一个一级标题（H1）加空行才算残篇；二级及以下标题不算
            is_heading_only = True

    # 规范化文本：去空白、小写，用于完全副本检测
    norm = _WS_RE.sub(" ", body).strip().lower()
    norm_hash = hashlib.sha256(norm.encode("utf-8")).hexdigest() if norm else ""

    # 精简词集：取前 4000 字符提取特征词（最多 160 个唯一 token）供跨源相似度聚类
    sample = body[:4000].lower()
    raw_tokens = _TOKEN_RE.findall(sample)
    tokens: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        if len(tok) > 24:
            continue
        if len(tok) >= 4 and re.match(r"^[\u4e00-\u9fff]+$", tok):
            # 中文连续串切 bigram 提高召回
            for k in range(0, min(len(tok) - 1, 16)):
                bg = tok[k : k + 2]
                if bg not in seen:
                    seen.add(bg)
                    tokens.append(bg)
                    if len(tokens) >= 160:
                        break
        elif tok not in seen:
            seen.add(tok)
            tokens.append(tok)
        if len(tokens) >= 160:
            break

    return norm_hash, len(norm), is_empty_body, is_heading_only, title, tokens


def parse_note_entry(
    entry: FileEntry,
    date_keys: list[str],
    *,
    keep_body: bool = False,
) -> ParsedNote:
    """读取并解析单篇 Markdown 笔记。"""
    if entry.size == 0:
        return ParsedNote(
            rel_path=entry.rel_path,
            encoding="utf-8",
            has_bom=False,
            size=0,
            mtime_ns=entry.mtime_ns,
            newline="\n",
            frontmatter=FrontmatterInfo(status="none", raw="", start_offset=0, end_offset=0),
            is_empty_file=True,
            is_empty_body=True,
            is_heading_only=False,
            title=entry.stem,
        )

    try:
        text, encoding, has_bom, read_err = read_text_with_encoding(Path(entry.abs_path))
    except OSError as exc:
        return ParsedNote(
            rel_path=entry.rel_path,
            encoding="utf-8",
            has_bom=False,
            size=entry.size,
            mtime_ns=entry.mtime_ns,
            newline="\n",
            frontmatter=FrontmatterInfo(status="none", raw="", start_offset=0, end_offset=0),
            read_error=str(exc),
        )

    newline = _detect_newline(text)
    fm = parse_frontmatter(text, date_keys)
    # 若 frontmatter 处于 unclosed 或 invalid 状态，不把未闭合内容当正文链接，保留诊断
    body_start = fm.end_offset if fm.status in ("simple", "complex", "invalid") else 0
    if fm.status == "unclosed":
        body = ""
    else:
        body = text[body_start:]

    line_starts = _build_line_starts(text)
    masked = mask_code_regions(text, start_offset=body_start if fm.status != "unclosed" else len(text))

    wiki_links, wiki_spans = _extract_wiki_links(masked, text, line_starts, body_start if fm.status != "unclosed" else len(text))
    md_links, md_spans = _extract_markdown_links(masked, text, line_starts, body_start if fm.status != "unclosed" else len(text))
    all_links = wiki_links + md_links
    all_links.sort(key=lambda lk: (lk.line, lk.col))

    inline_tags = _extract_inline_tags(
        masked,
        line_starts,
        body_start if fm.status != "unclosed" else len(text),
        wiki_spans + md_spans,
    )

    norm_hash, body_chars, is_empty_body, is_heading_only, h1_title, tokens = _normalize_body_and_tokens(body)
    fm_title = ""
    if isinstance(fm.values.get("title"), str):
        fm_title = fm.values["title"].strip()
    title = fm_title or h1_title or entry.stem

    return ParsedNote(
        rel_path=entry.rel_path,
        encoding=encoding,
        has_bom=has_bom,
        size=entry.size,
        mtime_ns=entry.mtime_ns,
        newline=newline,
        frontmatter=fm,
        links=all_links,
        inline_tags=inline_tags,
        body_text=body if keep_body else "",
        norm_body_hash=norm_hash,
        body_char_count=body_chars,
        is_empty_file=False,
        is_empty_body=is_empty_body and fm.status != "unclosed",
        is_heading_only=is_heading_only,
        title=title,
        body_tokens=tokens,
        read_error=read_err,
    )


def extract_html_resource_refs(entry: FileEntry) -> list[str]:
    """提取剪藏 htm/html 中的本地相对资源引用（用于降低 R-03 孤儿附件误报）。"""
    # 超过 10MB 的异常 html 跳过正文扫描以保速度
    if entry.size == 0 or entry.size > 10 * 1024 * 1024:
        return []
    try:
        text, _, _, _ = read_text_with_encoding(Path(entry.abs_path))
    except OSError:
        return []

    refs: list[str] = []
    seen: set[str] = set()
    for m in _HTML_ATTR_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not raw or raw.startswith("#") or raw.startswith("//"):
            continue
        if _SKIP_SCHEME_RE.match(raw):
            continue
        cleaned = raw.split("#", 1)[0].split("?", 1)[0].strip()
        if not cleaned:
            continue
        decoded = unquote(cleaned).replace("\\", "/")
        if decoded not in seen:
            seen.add(decoded)
            refs.append(decoded)
    # 剪藏页面常见的懒加载属性（data-src / data-original / poster / srcset 等）
    for m in _HTML_LAZY_ATTR_RE.finditer(text):
        attr = (m.group(1) or "").lower()
        value = (m.group(2) or m.group(3) or m.group(4) or "").strip()
        candidates = [value]
        if attr == "srcset":
            candidates = [part.strip().split(" ")[0] for part in value.split(",") if part.strip()]
        for raw in candidates:
            if not raw or raw.startswith(("#", "//", "data:")):
                continue
            if _SKIP_SCHEME_RE.match(raw):
                continue
            cleaned = raw.split("#", 1)[0].split("?", 1)[0].strip()
            if not cleaned:
                continue
            decoded = unquote(cleaned).replace("\\", "/")
            if decoded not in seen:
                seen.add(decoded)
                refs.append(decoded)
    # CSS url(...) 内联引用的本地资源
    for m in _CSS_URL_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").strip()
        if not raw or raw.startswith(("#", "//", "data:")) or _SKIP_SCHEME_RE.match(raw):
            continue
        cleaned = raw.split("#", 1)[0].split("?", 1)[0].strip()
        if not cleaned:
            continue
        decoded = unquote(cleaned).replace("\\", "/")
        if decoded not in seen:
            seen.add(decoded)
            refs.append(decoded)
    return refs
