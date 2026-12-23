"""Text decoding, binary gating, Markdown frontmatter parsing, and HTML stripping."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import io
import os
from pathlib import Path
import re
import stat
import xml.etree.ElementTree as ET
import zipfile

from .scanner import has_utf16_bom, is_binary_bytes

ENCODING_ORDER: tuple[str, ...] = ("utf-8-sig", "utf-8", "utf-16", "gb18030")
MARKDOWN_EXTS = frozenset({".md", ".markdown"})
HTML_EXTS = frozenset({".html", ".htm"})
OFFICE_EXTS = frozenset({".docx", ".xlsx", ".pptx"})

# OOXML（zip + XML）安全上限：避免压缩炸弹占用过多内存/时间
_OOXML_MAX_ENTRIES = 500
_OOXML_MAX_TOTAL_UNCOMPRESSED = 64 * 1024 * 1024
_OOXML_MAX_PART_BYTES = 16 * 1024 * 1024
_SNIPPET_CACHE_MAX_LINES = 50_000

_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_FRONTMATTER_MAX_LINES = 250
_HTML_SKIP_TAGS = frozenset({"script", "style", "noscript"})
_HTML_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "title",
        "tr",
        "ul",
    }
)


class ExtractionError(Exception):
    """Raised when a file cannot be read or decoded as text."""


@dataclass(slots=True)
class ExtractedDocument:
    content_hash: str
    encoding: str
    line_count: int
    index_text: str
    source: str | None
    title: str | None


def decode_bytes(raw: bytes) -> tuple[str, str]:
    """Decode bytes strictly in utf-8-sig -> utf-8 -> utf-16 -> gb18030 order.

    UTF-16 is attempted only when a valid UTF-16 BOM is present; otherwise
    Python's utf-16 codec happily mis-decodes arbitrary even-length GB18030
    byte streams as Hangul mojibake on Windows.
    """
    if is_binary_bytes(raw):
        raise ExtractionError("binary_file (contains NUL byte)")

    if has_utf16_bom(raw):
        # UTF-16 BOM files contain NUL bytes; avoid falling back to gb18030 if corrupt.
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError as exc:
            raise ExtractionError(f"decode_error (utf-16): {exc.reason}") from exc

    has_utf8_bom = raw.startswith(b"\xef\xbb\xbf")
    last_error: str = "unknown encoding error"
    for enc in ENCODING_ORDER:
        if enc == "utf-16":
            continue
        try:
            decoded = raw.decode(enc)
            label = "utf-8-sig" if (enc == "utf-8-sig" and has_utf8_bom) else (
                "utf-8" if enc == "utf-8-sig" else enc
            )
            return decoded, label
        except UnicodeDecodeError as exc:
            last_error = f"{enc}: {exc.reason}"
            continue

    raise ExtractionError(f"decode_error: {last_error}")


def _unquote_yaml_scalar(value: str) -> str:
    s = value.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\").strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'").strip()
    return s


def _parse_inline_yaml_list(value: str) -> list[str]:
    inner = value.strip()[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    for part in inner.split(","):
        cleaned = _unquote_yaml_scalar(part)
        if cleaned:
            items.append(cleaned)
    return items


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse lightweight YAML frontmatter from the top of a Markdown document.

    Returns (metadata_dict, body_text).
    """
    lines = text.splitlines(keepends=True)
    if not lines:
        return {}, text
    first = lines[0].rstrip("\r\n")
    if first.strip() != "---":
        return {}, text

    end_idx: int | None = None
    max_scan = min(len(lines), _FRONTMATTER_MAX_LINES)
    for i in range(1, max_scan):
        stripped = lines[i].strip()
        if stripped in ("---", "..."):
            end_idx = i
            break

    if end_idx is None:
        return {}, text

    meta: dict[str, object] = {}
    current_list_key: str | None = None
    for raw_line in lines[1:end_idx]:
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if current_list_key is not None and stripped.startswith("- "):
            item = _unquote_yaml_scalar(stripped[2:])
            existing = meta.get(current_list_key)
            if isinstance(existing, list) and item:
                existing.append(item)
            continue

        if ":" in line and not line[0].isspace():
            key, _, val = line.partition(":")
            key_norm = key.strip().lower()
            val_stripped = val.strip()
            if not key_norm:
                current_list_key = None
                continue
            if not val_stripped:
                meta[key_norm] = []
                current_list_key = key_norm
            elif val_stripped.startswith("[") and val_stripped.endswith("]"):
                meta[key_norm] = _parse_inline_yaml_list(val_stripped)
                current_list_key = None
            else:
                meta[key_norm] = _unquote_yaml_scalar(val_stripped)
                current_list_key = None
        else:
            current_list_key = None

    body = "".join(lines[end_idx + 1 :])
    return meta, body


def extract_markdown_metadata(meta: dict[str, object], body: str) -> tuple[str | None, str | None, list[str]]:
    """Extract (source, title, tags) from parsed frontmatter and body."""
    source: str | None = None
    raw_source = meta.get("source")
    if isinstance(raw_source, str) and raw_source.strip():
        source = raw_source.strip().lower()
    elif any(k.startswith("wiz_") for k in meta):
        # PersonalNote\_wiz notes carry wiz_doc_guid / wiz_kb_guid rather than source: wiz.
        source = "wiz"

    title: str | None = None
    raw_title = meta.get("title")
    if isinstance(raw_title, str) and raw_title.strip():
        title = raw_title.strip()
    else:
        in_fence = False
        for line in body.splitlines():
            if _FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = _MD_HEADING_RE.match(line)
            if m:
                title = m.group(1).strip()
                break

    tags: list[str] = []
    raw_tags = meta.get("tags")
    if isinstance(raw_tags, list):
        tags = [str(x).strip() for x in raw_tags if str(x).strip()]
    elif isinstance(raw_tags, str) and raw_tags.strip():
        tags = [raw_tags.strip()]

    return source, title, tags


class _HTMLTextExtractor(HTMLParser):
    """Strip HTML tags, drop script/style/noscript, and track original line numbers."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._line_chunks: dict[int, list[str]] = {}
        self._last_line = 1

    def _append(self, text: str, line_no: int | None = None) -> None:
        if not text:
            return
        ln = line_no if line_no and line_no > 0 else self._last_line
        self._last_line = ln
        self._line_chunks.setdefault(ln, []).append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        ln = self.getpos()[0]
        if tag_l in _HTML_SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0:
            if tag_l == "title":
                self._in_title = True
            if tag_l in _HTML_BLOCK_TAGS:
                self._append(" ", ln)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if self._skip_depth == 0 and tag_l in _HTML_BLOCK_TAGS:
            self._append(" ", self.getpos()[0])

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        ln = self.getpos()[0]
        if tag_l in _HTML_SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth == 0:
            if tag_l == "title":
                self._in_title = False
            if tag_l in _HTML_BLOCK_TAGS:
                self._append(" ", ln)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        ln = self.getpos()[0]
        if self._in_title:
            self._title_parts.append(data)
        # Collapse embedded newlines inside a single text node while preserving spacing.
        parts = data.splitlines()
        for offset, part in enumerate(parts):
            if part:
                self._append(part, ln + offset)

    def get_title(self) -> str | None:
        raw = " ".join(self._title_parts)
        cleaned = " ".join(raw.split())
        return cleaned or None

    def get_lines(self) -> list[tuple[int, str]]:
        lines: list[tuple[int, str]] = []
        for ln in sorted(self._line_chunks):
            text = " ".join("".join(self._line_chunks[ln]).split())
            if text:
                lines.append((ln, text))
        return lines


def extract_html(text: str) -> tuple[list[tuple[int, str]], str | None]:
    parser = _HTMLTextExtractor()
    try:
        parser.feed(text)
        parser.close()
    except Exception as exc:
        raise ExtractionError(f"html_parse_error: {exc}") from exc
    return parser.get_lines(), parser.get_title()


def _read_raw_bytes(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise ExtractionError(f"read_error: {exc.strerror or exc}") from exc


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _read_zip_part(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ExtractionError(f"office_parse_error (缺少部件 {name})") from exc
    if info.file_size > _OOXML_MAX_PART_BYTES:
        raise ExtractionError(
            f"office_parse_error (部件 {name} 解压后 {info.file_size} 字节，超过上限 {_OOXML_MAX_PART_BYTES})"
        )
    data = zf.read(info)
    if len(data) > _OOXML_MAX_PART_BYTES:
        raise ExtractionError(f"office_parse_error (部件 {name} 超出大小上限)")
    return data


def _check_zip_limits(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > _OOXML_MAX_ENTRIES:
        raise ExtractionError(f"office_parse_error (zip 条目过多: {len(infos)})")
    total = sum(info.file_size for info in infos)
    if total > _OOXML_MAX_TOTAL_UNCOMPRESSED:
        raise ExtractionError(
            f"office_parse_error (zip 解压总量 {total} 字节，超过上限 {_OOXML_MAX_TOTAL_UNCOMPRESSED})"
        )


def _open_ooxml(raw: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(raw))
    except Exception as exc:
        raise ExtractionError(f"office_parse_error (不是有效的 OOXML/zip 文件): {exc}") from exc


def _parse_xml(data: bytes, part: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ExtractionError(f"office_parse_error ({part} XML 解析失败): {exc}") from exc


def _extract_docx_lines(zf: zipfile.ZipFile) -> list[str]:
    root = _parse_xml(_read_zip_part(zf, "word/document.xml"), "word/document.xml")
    lines: list[str] = []
    for para in root.iter():
        if _local_name(para.tag) != "p":
            continue
        buf: list[str] = []
        for el in para.iter():
            tag = _local_name(el.tag)
            if tag == "t" and el.text:
                buf.append(el.text)
            elif tag == "tab":
                buf.append("\t")
            elif tag in ("br", "cr"):
                buf.append("\n")
        para_text = "".join(buf)
        if not para_text.strip():
            continue
        for sub in para_text.splitlines():
            if sub.strip():
                lines.append(sub.strip())
    return lines


def _pptx_slide_sort_key(name: str) -> tuple[int, str]:
    m = re.search(r"slide(\d+)\.xml$", name)
    return (int(m.group(1)) if m else 0, name)


def _extract_pptx_lines(zf: zipfile.ZipFile) -> list[str]:
    slide_parts = sorted(
        (n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=_pptx_slide_sort_key,
    )
    if not slide_parts:
        raise ExtractionError("office_parse_error (pptx 中未找到 ppt/slides/slideN.xml)")
    lines: list[str] = []
    for part in slide_parts:
        root = _parse_xml(_read_zip_part(zf, part), part)
        for para in root.iter():
            if _local_name(para.tag) != "p":
                continue
            buf: list[str] = []
            for el in para.iter():
                tag = _local_name(el.tag)
                if tag == "t" and el.text:
                    buf.append(el.text)
                elif tag == "br":
                    buf.append("\n")
            para_text = "".join(buf)
            if not para_text.strip():
                continue
            for sub in para_text.splitlines():
                if sub.strip():
                    lines.append(sub.strip())
    return lines


def _extract_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        data = _read_zip_part(zf, "xl/sharedStrings.xml")
    except ExtractionError:
        return []
    root = _parse_xml(data, "xl/sharedStrings.xml")
    strings: list[str] = []
    for si in root.iter():
        if _local_name(si.tag) != "si":
            continue
        buf: list[str] = []
        for el in si.iter():
            if _local_name(el.tag) == "t" and el.text:
                buf.append(el.text)
        strings.append("".join(buf))
    return strings


def _xlsx_sheet_order(zf: zipfile.ZipFile) -> list[str]:
    """Resolve workbook sheet order via workbook.xml + rels; fall back to name sort."""
    try:
        wb_data = _read_zip_part(zf, "xl/workbook.xml")
        rels_data = _read_zip_part(zf, "xl/_rels/workbook.xml.rels")
    except ExtractionError:
        return sorted(
            n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)
        )
    wb_root = _parse_xml(wb_data, "xl/workbook.xml")
    rels_root = _parse_xml(rels_data, "xl/_rels/workbook.xml.rels")
    rel_map: dict[str, str] = {}
    for rel in rels_root.iter():
        if _local_name(rel.tag) != "Relationship":
            continue
        rid = rel.get("Id") or ""
        target = rel.get("Target") or ""
        if not rid or not target:
            continue
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        rel_map[rid] = target

    ordered: list[str] = []
    for sheet in wb_root.iter():
        if _local_name(sheet.tag) != "sheet":
            continue
        rid = ""
        for key, value in sheet.attrib.items():
            if key.endswith("}id") or key == "id":
                rid = value
                break
        target = rel_map.get(rid)
        if target and target in zf.namelist() and target not in ordered:
            ordered.append(target)
    if not ordered:
        ordered = sorted(
            n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)
        )
    return ordered


def _extract_xlsx_lines(zf: zipfile.ZipFile) -> list[str]:
    shared = _extract_shared_strings(zf)
    sheets = _xlsx_sheet_order(zf)
    if not sheets:
        raise ExtractionError("office_parse_error (xlsx 中未找到工作表)")
    lines: list[str] = []
    for part in sheets:
        root = _parse_xml(_read_zip_part(zf, part), part)
        for row in root.iter():
            if _local_name(row.tag) != "row":
                continue
            cells: list[str] = []
            for cell in row:
                if _local_name(cell.tag) != "c":
                    continue
                ctype = cell.get("t") or ""
                value = ""
                if ctype == "inlineStr":
                    buf: list[str] = []
                    for el in cell.iter():
                        if _local_name(el.tag) == "t" and el.text:
                            buf.append(el.text)
                    value = "".join(buf)
                else:
                    raw_val = ""
                    for el in cell.iter():
                        if _local_name(el.tag) == "v":
                            raw_val = el.text or ""
                            break
                    if ctype == "s":
                        try:
                            idx = int(raw_val)
                        except ValueError:
                            idx = -1
                        value = shared[idx] if 0 <= idx < len(shared) else ""
                    elif ctype == "b":
                        value = "TRUE" if raw_val == "1" else "FALSE"
                    else:
                        value = raw_val
                cells.append(value)
            while cells and not cells[-1].strip():
                cells.pop()
            if any(c.strip() for c in cells):
                lines.append("\t".join(cells))
    return lines


def extract_office_lines(raw: bytes, ext: str) -> list[tuple[int, str]]:
    """Extract (1-based line_no, line_text) pairs from docx/xlsx/pptx using stdlib only."""
    ext_l = ext.lower()
    zf = _open_ooxml(raw)
    try:
        _check_zip_limits(zf)
        if ext_l == ".docx":
            lines = _extract_docx_lines(zf)
        elif ext_l == ".pptx":
            lines = _extract_pptx_lines(zf)
        elif ext_l == ".xlsx":
            lines = _extract_xlsx_lines(zf)
        else:
            raise ExtractionError(f"office_parse_error (不支持的 Office 扩展名: {ext})")
    except ExtractionError:
        raise
    except Exception as exc:
        # zipfile/zlib 对损坏或截断的压缩流可能抛出 zlib.error / EOFError /
        # NotImplementedError / OSError 等非标准异常，统一转成 ExtractionError，
        # 由索引器记入 failures，避免单个坏文件中断整次索引。
        raise ExtractionError(f"office_parse_error: {exc}") from exc
    finally:
        zf.close()
    return [(idx, text) for idx, text in enumerate(lines, start=1)]


def extract_for_index(path: str, ext: str) -> ExtractedDocument:
    """Read, decode, and extract indexable text + metadata for a candidate file."""
    raw = _read_raw_bytes(path)
    content_hash = hashlib.sha256(raw).hexdigest()
    ext_l = ext.lower()

    if ext_l in OFFICE_EXTS:
        lines = extract_office_lines(raw, ext_l)
        visible_text = "\n".join(text for _, text in lines)
        return ExtractedDocument(
            content_hash=content_hash,
            encoding="ooxml",
            line_count=len(lines),
            index_text=visible_text,
            source=None,
            title=None,
        )

    text, encoding = decode_bytes(raw)
    line_count = len(text.splitlines())

    if ext_l in MARKDOWN_EXTS:
        meta, body = parse_markdown_frontmatter(text)
        source, title, tags = extract_markdown_metadata(meta, body)
        parts: list[str] = []
        if title:
            parts.append(title)
        if tags:
            parts.append(" ".join(tags))
        parts.append(body)
        return ExtractedDocument(
            content_hash=content_hash,
            encoding=encoding,
            line_count=line_count,
            index_text="\n".join(parts),
            source=source,
            title=title,
        )

    if ext_l in HTML_EXTS:
        html_lines, title = extract_html(text)
        visible_text = "\n".join(line for _, line in html_lines)
        return ExtractedDocument(
            content_hash=content_hash,
            encoding=encoding,
            line_count=line_count,
            index_text=visible_text,
            source=None,
            title=title,
        )

    return ExtractedDocument(
        content_hash=content_hash,
        encoding=encoding,
        line_count=line_count,
        index_text=text,
        source=None,
        title=None,
    )


def read_lines_for_snippet(path: str, ext: str) -> list[tuple[int, str]]:
    """Return 1-based (line_no, line_text) pairs for snippet lookup."""
    raw = _read_raw_bytes(path)
    ext_l = ext.lower()
    if ext_l in OFFICE_EXTS:
        return extract_office_lines(raw, ext_l)
    text, _ = decode_bytes(raw)
    if ext_l in HTML_EXTS:
        html_lines, _ = extract_html(text)
        return html_lines
    return [(idx, line) for idx, line in enumerate(text.splitlines(), start=1)]


class SnippetLineCache:
    """一次搜索内的已解码行缓存（E-9）。

    按 abs_path -> (size, mtime_ns, lines) 保存，命中缓存前会重新 stat 校验；
    默认在一次 `search_index` 调用内共享，`wi ask` 多轮查询也会复用同一实例。
    超出条目上限按 LRU 淘汰，单个超大文件（行数超过阈值）不缓存以控制内存。
    """

    def __init__(self, max_entries: int = 32) -> None:
        self.max_entries = max(1, max_entries)
        self._entries: OrderedDict[str, tuple[int, int, list[tuple[int, str]]]] = OrderedDict()
        self._seeded: dict[str, tuple[int, int, list[tuple[int, str]]]] = {}
        self.hits = 0
        self.misses = 0

    def seed(self, abs_path: str, size: int, mtime_ns: int, lines: list[tuple[int, str]]) -> None:
        """Preload pre-extracted lines (e.g., cached image OCR lines from SQLite)."""
        self._seeded[abs_path] = (size, mtime_ns, lines)

    def get(self, abs_path: str, ext: str) -> list[tuple[int, str]]:
        st = os.lstat(abs_path)
        if stat.S_ISLNK(st.st_mode):
            raise OSError(f"拒绝读取符号链接：{abs_path}")
        seeded = self._seeded.get(abs_path)
        if seeded is not None and seeded[0] == st.st_size and seeded[1] == st.st_mtime_ns:
            self.hits += 1
            return seeded[2]
        cached = self._entries.get(abs_path)
        if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
            self.hits += 1
            self._entries.move_to_end(abs_path)
            return cached[2]
        self.misses += 1
        lines = read_lines_for_snippet(abs_path, ext)
        if len(lines) <= _SNIPPET_CACHE_MAX_LINES:
            self._entries[abs_path] = (st.st_size, st.st_mtime_ns, lines)
            self._entries.move_to_end(abs_path)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)
        return lines

    def clear(self) -> None:
        self._entries.clear()
        self._seeded.clear()
        self.hits = 0
        self.misses = 0

