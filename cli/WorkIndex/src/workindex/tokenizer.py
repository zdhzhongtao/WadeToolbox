"""Shared tokenizer and FTS5 query builder for WorkIndex.

Both indexing and querying MUST go through this module so CJK bigrams,
single-character CJK handling, and ASCII/code identifier rules stay aligned.

P1 分词增强：ASCII 标识符在保留整词的同时按下划线与驼峰边界拆分出子词
（例：`Pro_IndependentDemand` -> `pro` / `independent` / `demand`，
`buildQuery` -> `build` / `query`），索引侧与查询侧共用同一套拆分规则；
索引侧额外保留整词 token，使旧的整词/合并写法仍可检索，查询侧只使用子词，
因此搜 `query` 也能命中 `BuildQuery`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

MAX_ASCII_TOKEN_LEN = 64

# CJK Unified Ideographs + Extension A + Compatibility Ideographs, or ASCII word/identifier.
_SEGMENT_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+|[A-Za-z0-9_]+")
_HAS_ALNUM_RE = re.compile(r"[a-z0-9]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")

# 驼峰边界：小写/数字 -> 大写（buildQuery），连续大写 -> 大写+小写（XMLParser）
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

# Parse quoted phrases ("...") or unquoted whitespace-delimited chunks.
_QUERY_PART_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')


@dataclass(slots=True)
class QueryPlan:
    raw: str
    fts_query: str
    terms: list[str] = field(default_factory=list)       # unquoted raw terms
    phrases: list[str] = field(default_factory=list)     # quoted raw phrases
    tokens: list[str] = field(default_factory=list)      # unique tokens used in FTS5
    highlight_terms: list[str] = field(default_factory=list)  # display/snippet needles


def is_cjk_char(ch: str) -> bool:
    return bool(_CJK_RE.fullmatch(ch))


def _split_identifier_parts(seg: str) -> list[str]:
    """Split an ASCII identifier segment into lowercase subtokens.

    Both underscore and camelCase boundaries are treated as separators.
    Single-character fragments are dropped when a longer subtoken exists;
    order is preserved and duplicates within the segment are removed.
    """
    raw_parts: list[str] = []
    for chunk in seg.split("_"):
        if not chunk:
            continue
        for part in _CAMEL_BOUNDARY_RE.split(chunk):
            if part:
                raw_parts.append(part.lower())

    parts: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        if not _HAS_ALNUM_RE.search(part):
            continue
        if len(part) < 2:
            continue
        token = part[:MAX_ASCII_TOKEN_LEN]
        if token not in seen:
            seen.add(token)
            parts.append(token)
    return parts


def _append_ascii_tokens(tokens: list[str], seg: str, *, include_full: bool) -> None:
    lower_full = seg.lower()
    if not _HAS_ALNUM_RE.search(lower_full):
        return
    full_token = lower_full[:MAX_ASCII_TOKEN_LEN]
    parts = _split_identifier_parts(seg)
    if not parts:
        parts = [full_token]
    tokens.extend(parts)
    if include_full and full_token not in parts:
        tokens.append(full_token)


def tokenize(text: str, *, include_full: bool = False, include_cjk_unigrams: bool = False) -> list[str]:
    """Tokenize text into CJK bigrams (single chars kept intact) and ASCII subtokens.

    Query-side default (`include_full=False`): ASCII identifiers are split on
    underscores and camelCase boundaries. Index-side calls pass
    `include_full=True` (or use `tokenize_to_text`) to additionally store the
    whole lowercase identifier so concatenated/lowercase forms remain searchable.

    `include_cjk_unigrams=True` additionally emits every single CJK character of
    multi-character runs. The index side uses this so one-character CJK queries
    (`wi search 锁`) can match text like `锁竞争`, while query-side tokenization
    keeps the bigram-only form so two-character queries remain exact-adjacent.
    """
    if not text:
        return []
    tokens: list[str] = []
    for match in _SEGMENT_RE.finditer(text):
        seg = match.group(0)
        first = seg[0]
        if "\u3400" <= first <= "\u9fff" or "\uf900" <= first <= "\ufaff":
            length = len(seg)
            if length == 1:
                tokens.append(seg)
            else:
                for i in range(length - 1):
                    tokens.append(seg[i : i + 2])
                if include_cjk_unigrams:
                    tokens.extend(seg)
        else:
            _append_ascii_tokens(tokens, seg, include_full=include_full)
    return tokens


def tokenize_to_text(text: str) -> str:
    """Return space-joined tokens ready for SQLite FTS5 insertion (with full tokens)."""
    return " ".join(tokenize(text, include_full=True, include_cjk_unigrams=True))


def _escape_fts_term(token: str) -> str:
    return '"' + token.replace('"', '""') + '"'


def _extract_raw_needles(raw_item: str) -> list[str]:
    """Extract readable highlight needles (preserving whole CJK runs and ASCII words)."""
    needles: list[str] = []
    for match in _SEGMENT_RE.finditer(raw_item):
        seg = match.group(0)
        first = seg[0]
        if "\u3400" <= first <= "\u9fff" or "\uf900" <= first <= "\ufaff":
            needles.append(seg)
        else:
            if _HAS_ALNUM_RE.search(seg.lower()):
                # 保留原始大小写，供片段定位时继续做驼峰/下划线子词拆分。
                needles.append(seg[:MAX_ASCII_TOKEN_LEN])
    return needles


def parse_query(raw_query: str) -> QueryPlan:
    """Parse user query into an FTS5 MATCH string (AND semantics + quoted phrases)."""
    terms: list[str] = []
    phrases: list[str] = []
    fts_parts: list[str] = []
    unique_tokens: list[str] = []
    seen_tokens: set[str] = set()
    highlight_terms: list[str] = []
    seen_highlights: set[str] = set()

    def add_unique_token(tok: str) -> None:
        if tok not in seen_tokens:
            seen_tokens.add(tok)
            unique_tokens.append(tok)

    def add_highlight(needle: str) -> None:
        norm = needle.strip()
        if not norm:
            return
        key = norm.lower()
        if key not in seen_highlights:
            seen_highlights.add(key)
            highlight_terms.append(norm)

    for match in _QUERY_PART_RE.finditer(raw_query):
        quoted = match.group(1)
        plain = match.group(2)
        if quoted is not None:
            phrase_text = quoted.replace('\\"', '"').replace("\\\\", "\\").strip()
            if not phrase_text:
                continue
            phrase_tokens = tokenize(phrase_text)
            if not phrase_tokens:
                continue
            phrases.append(phrase_text)
            add_highlight(phrase_text)
            for tok in phrase_tokens:
                add_unique_token(tok)
            # Join phrase tokens into a single FTS5 phrase so order/adjacency is enforced.
            joined = " ".join(tok.replace('"', '""') for tok in phrase_tokens)
            fts_parts.append(f'"{joined}"')
        elif plain is not None:
            term_tokens = tokenize(plain)
            if not term_tokens:
                continue
            terms.append(plain)
            raw_needles = _extract_raw_needles(plain)
            if raw_needles:
                for needle in raw_needles:
                    add_highlight(needle)
            for tok in term_tokens:
                add_unique_token(tok)
                fts_parts.append(_escape_fts_term(tok))

    # Deduplicate exact duplicate FTS clauses while preserving order.
    dedup_fts: list[str] = []
    seen_fts: set[str] = set()
    for part in fts_parts:
        if part not in seen_fts:
            seen_fts.add(part)
            dedup_fts.append(part)

    return QueryPlan(
        raw=raw_query,
        fts_query=" ".join(dedup_fts),
        terms=terms,
        phrases=phrases,
        tokens=unique_tokens,
        highlight_terms=highlight_terms,
    )
