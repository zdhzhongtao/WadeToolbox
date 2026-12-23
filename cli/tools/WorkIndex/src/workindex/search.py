"""Full-text search engine, SQL filtering, sorting, stale detection, and snippet generation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dt_time
import json
import os
from pathlib import Path
import stat
import time

from .config import Config, get_db_path, get_last_results_path, normalize_ext
from .extract import ExtractionError, SnippetLineCache, read_lines_for_snippet
from .index import open_db, utc_now_iso
from .ocr import OCR_IMAGE_EXTS
from .tokenizer import QueryPlan, parse_query, tokenize

SNIPPET_CONTEXT_BEFORE = 60
SNIPPET_CONTEXT_AFTER = 60
SNIPPET_FULL_LINE_THRESHOLD = 140
MAX_EXTRA_SNIPPET_LINES = 2  # 多词跨行片段：主行 + 至多 2 个补充命中行
VALID_SORTS = ("relevance", "recent", "path")


@dataclass(slots=True)
class SearchFilters:
    vault: bool = False
    sources: list[str] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    exts: list[str] = field(default_factory=list)
    path_substr: str | None = None
    after: str | None = None
    before: str | None = None
    limit: int = 20
    sort: str = "relevance"


@dataclass(slots=True)
class SearchHit:
    rank: int
    path: str
    abs_path: str
    project: str
    source: str | None
    ext: str
    size: int
    mtime_ns: int
    line: int | None
    score: float
    title: str | None
    stale: bool
    stale_reason: str | None
    snippet: str
    matches: list[list[int]] = field(default_factory=list)
    hit_lines: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["modified_at"] = datetime.fromtimestamp(self.mtime_ns / 1_000_000_000).strftime(
            "%Y-%m-%d %H:%M"
        )
        return data


@dataclass(slots=True)
class SearchResponse:
    query: str
    fts_query: str
    elapsed_ms: float
    root: str
    sort: str
    results: list[SearchHit] = field(default_factory=list)
    total_matched: int = 0
    stale_count: int = 0
    relaxed_hint: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "fts_query": self.fts_query,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "root": self.root,
            "sort": self.sort,
            "total_matched": self.total_matched,
            "stale_count": self.stale_count,
            "relaxed_hint": self.relaxed_hint,
            "results": [hit.to_dict() for hit in self.results],
        }


def _list_documents(
    cfg: Config,
    raw_query: str,
    filters: SearchFilters,
    sort_mode: str,
    target_db: Path,
    started: float,
    save_last: bool,
    last_path: Path | None,
) -> SearchResponse:
    limit = max(1, filters.limit)
    clauses, params = _build_filter_sql(cfg, filters)
    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    if sort_mode == "recent":
        order_sql = " ORDER BY d.mtime_ns DESC, d.path ASC"
    elif sort_mode == "path":
        order_sql = " ORDER BY d.path ASC"
    else:
        order_sql = " ORDER BY d.mtime_ns DESC, d.path ASC"

    conn = open_db(target_db, ensure_schema=False)
    try:
        meta_root_row = conn.execute("SELECT value FROM meta WHERE key = 'root_dir'").fetchone()
        root_str = meta_root_row["value"] if meta_root_row else str(Path(cfg.root).resolve())
        root_path = Path(root_str)
        total_matched = int(conn.execute(f"SELECT COUNT(*) FROM docs d{where_sql}", params).fetchone()[0])
        rows = conn.execute(
            "SELECT d.id, d.path, d.project, d.source, d.ext, d.size, d.mtime_ns, d.title "
            f"FROM docs d{where_sql}{order_sql} LIMIT ?",
            [*params, limit],
        ).fetchall()
    finally:
        conn.close()

    hits: list[SearchHit] = []
    stale_count = 0
    for rank, row in enumerate(rows, start=1):
        rel_path = row["path"]
        abs_path = str(root_path / Path(*rel_path.split("/")))
        stale = False
        stale_reason: str | None = None
        try:
            st = os.lstat(abs_path)
            if stat.S_ISLNK(st.st_mode):
                stale, stale_reason = True, "unreadable"
            elif st.st_size != int(row["size"]) or st.st_mtime_ns != int(row["mtime_ns"]):
                stale, stale_reason = True, "modified"
        except FileNotFoundError:
            stale, stale_reason = True, "missing"
        except OSError:
            stale, stale_reason = True, "unreadable"
        if stale:
            stale_count += 1
        hits.append(SearchHit(
            rank=rank, path=rel_path, abs_path=abs_path, project=row["project"],
            source=row["source"], ext=row["ext"], size=int(row["size"]),
            mtime_ns=int(row["mtime_ns"]), line=None, score=0.0, title=row["title"],
            stale=stale, stale_reason=stale_reason,
            snippet=(row["title"] or "") if row["title"] else "",
        ))

    response = SearchResponse(
        query=raw_query,
        fts_query="",
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        root=root_str,
        sort=sort_mode,
        results=hits,
        total_matched=total_matched,
        stale_count=stale_count,
    )
    if save_last:
        save_last_results(response, last_path)
    return response


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_date_bound(raw: str, *, is_end: bool) -> int:
    """Parse YYYY-MM-DD or ISO datetime string into local epoch nanoseconds."""
    text = raw.strip()
    if not text:
        raise ValueError("Empty date value")

    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        d = datetime.strptime(text, "%Y-%m-%d").date()
        t = dt_time(23, 59, 59) if is_end else dt_time(0, 0, 0)
        dt = datetime.combine(d, t)
        base_ns = int(dt.timestamp()) * 1_000_000_000
        return base_ns + (999_999_999 if is_end else 0)

    normalized = text.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    return int(dt.timestamp() * 1_000_000_000)


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _find_all_lower(haystack_lower: str, needle_lower: str) -> list[tuple[int, int]]:
    """在已小写化的文本中查找全部（可重叠的）匹配区间。"""
    if not needle_lower:
        return []
    spans: list[tuple[int, int]] = []
    start = 0
    step = len(needle_lower)
    while True:
        idx = haystack_lower.find(needle_lower, start)
        if idx < 0:
            break
        spans.append((idx, idx + step))
        start = idx + 1
    return spans


def _build_match_groups(plan: QueryPlan) -> list[tuple[str, list[str]]]:
    """Return scoring groups; each group is (exact_needle_lower, fallback_tokens).

    CJK needles fall back to bigrams when the exact run is not found on a line;
    ASCII identifiers fall back to camelCase/underscore subtokens so a query
    like `Pro_IndependentDemand` still locates a line where only the split
    identifier parts appear.
    """
    groups: list[tuple[str, list[str]]] = []
    seen_group_keys: set[str] = set()
    for needle in plan.highlight_terms:
        low = needle.lower()
        if not low or low in seen_group_keys:
            continue
        seen_group_keys.add(low)
        fallback: list[str] = []
        # 用原始大小写分词，保留驼峰/下划线子词拆分的依据（如 BuildQuery → build/query）。
        tokens = tokenize(needle)
        if len(tokens) > 1:
            dedup: list[str] = []
            seen: set[str] = set()
            for tok in tokens:
                if tok not in seen:
                    seen.add(tok)
                    dedup.append(tok)
            fallback = dedup
        groups.append((low, fallback))

    return groups


def _choose_window(line: str, spans: list[tuple[int, int]], distinct_spans: list[tuple[int, int]]) -> tuple[int, int]:
    line_len = len(line)
    if line_len <= SNIPPET_FULL_LINE_THRESHOLD:
        return 0, line_len

    candidates = distinct_spans or spans
    if not candidates:
        return 0, min(line_len, SNIPPET_FULL_LINE_THRESHOLD)

    anchor_start = candidates[0][0]
    anchor_end = candidates[0][1]
    if len(candidates) > 1:
        # Pick the tightest span pair / cluster center covering the most match spans.
        window_width = SNIPPET_CONTEXT_BEFORE + SNIPPET_CONTEXT_AFTER
        best_count = -1
        best_center = (anchor_start + anchor_end) // 2
        for s, e in candidates:
            win_lo = max(0, s - SNIPPET_CONTEXT_BEFORE)
            win_hi = min(line_len, win_lo + window_width)
            count = sum(1 for cs, ce in candidates if cs >= win_lo and ce <= win_hi)
            if count > best_count:
                best_count = count
                best_center = (s + e) // 2
        win_start = max(0, best_center - SNIPPET_CONTEXT_BEFORE)
        win_end = min(line_len, best_center + SNIPPET_CONTEXT_AFTER)
    else:
        win_start = max(0, anchor_start - SNIPPET_CONTEXT_BEFORE)
        win_end = min(line_len, anchor_end + SNIPPET_CONTEXT_AFTER)

    # Expand to keep at least the target span intact.
    if win_end - win_start < SNIPPET_CONTEXT_BEFORE + SNIPPET_CONTEXT_AFTER:
        if win_start == 0:
            win_end = min(line_len, SNIPPET_CONTEXT_BEFORE + SNIPPET_CONTEXT_AFTER)
        elif win_end == line_len:
            win_start = max(0, line_len - (SNIPPET_CONTEXT_BEFORE + SNIPPET_CONTEXT_AFTER))
    return win_start, win_end


def _lower_keep_len(text: str) -> str:
    low = text.lower()
    # Python str.lower() can change length for rare Unicode chars (e.g. Turkish dotted I).
    if len(low) != len(text):
        low = text.casefold()
        if len(low) != len(text):
            low = text
    return low


def _eval_line(low: str, groups: list[tuple[str, list[str]]]) -> tuple[int, int, int, frozenset[int]]:
    exact_groups_hit = 0
    fallback_tokens_hit = 0
    total_hits = 0
    matched: set[int] = set()
    for gi, (exact_needle, fallback) in enumerate(groups):
        found = _find_all_lower(low, exact_needle)
        if found:
            exact_groups_hit += 1
            total_hits += len(found)
            matched.add(gi)
            continue
        group_hits = 0
        for bg in fallback:
            bg_found = _find_all_lower(low, bg)
            if bg_found:
                fallback_tokens_hit += 1
                group_hits += len(bg_found)
        if group_hits:
            total_hits += group_hits
            matched.add(gi)
    return exact_groups_hit, fallback_tokens_hit, total_hits, frozenset(matched)


def _collect_line_spans(low: str, groups: list[tuple[str, list[str]]]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    line_spans: list[tuple[int, int]] = []
    first_per_group: list[tuple[int, int]] = []
    for exact_needle, fallback in groups:
        found = _find_all_lower(low, exact_needle)
        if found:
            line_spans.extend(found)
            first_per_group.append(found[0])
            continue
        hit_any = False
        for bg in fallback:
            bg_found = _find_all_lower(low, bg)
            if bg_found:
                line_spans.extend(bg_found)
                if not hit_any:
                    first_per_group.append(bg_found[0])
                    hit_any = True
    return line_spans, first_per_group


def _render_snippet_line(
    line_text: str,
    spans: list[tuple[int, int]],
    first_spans: list[tuple[int, int]],
) -> tuple[str, list[tuple[int, int]]]:
    merged = _merge_spans(spans)
    win_start, win_end = _choose_window(line_text, merged, first_spans)
    prefix = "..." if win_start > 0 else ""
    suffix = "..." if win_end < len(line_text) else ""
    raw_snippet = line_text[win_start:win_end]

    # Replace tabs/newlines for neat terminal alignment while adjusting offsets cleanly.
    chars: list[str] = []
    pos_map: list[int] = []
    running_len = len(prefix)
    for ch in raw_snippet:
        pos_map.append(running_len)
        if ch == "\t" or ch == "\r" or ch == "\n":
            chars.append(" ")
        else:
            chars.append(ch)
        running_len += 1
    pos_map.append(running_len)
    piece = f"{prefix}{''.join(chars)}{suffix}"

    adjusted: list[tuple[int, int]] = []
    for s, e in merged:
        cs = max(s, win_start)
        ce = min(e, win_end)
        if cs >= ce:
            continue
        adj_s = pos_map[cs - win_start]
        adj_e = pos_map[ce - win_start]
        if adj_e > adj_s:
            adjusted.append((adj_s, adj_e))
    return piece, adjusted


def _locate_snippet(
    abs_path: str,
    ext: str,
    plan: QueryPlan,
    line_cache: SnippetLineCache | None = None,
) -> tuple[int | None, str, list[list[int]], list[int]]:
    """Locate matching lines and build snippet(s).

    E-5：多词查询时主行取命中最集中的单行；若还有其它命中词组未出现在主行，
    再从剩余行中补选至多 `MAX_EXTRA_SNIPPET_LINES` 行，按行号升序以换行拼接
    片段，`matches` 为拼接片段内的偏移，`hit_lines` 给出片段包含的行号列表。
    """
    try:
        lines = (
            line_cache.get(abs_path, ext)
            if line_cache is not None
            else read_lines_for_snippet(abs_path, ext)
        )
    except (ExtractionError, OSError):
        return None, "", [], []

    if not lines:
        return 1, "", [], []

    groups = _build_match_groups(plan)

    # 第一遍只保留轻量评估结果（不存每行全量 spans，避免大文件内存膨胀）。
    line_evals: list[tuple[tuple[int, int, int, int], int, str, str, frozenset[int]]] = []
    for line_no, text in lines:
        if not text:
            continue
        low = _lower_keep_len(text)
        exact_hit, fallback_hit, total_hits, matched = _eval_line(low, groups)
        if total_hits == 0:
            continue
        score = (exact_hit, fallback_hit, total_hits, -line_no)
        line_evals.append((score, line_no, text, low, matched))

    if not line_evals:
        # If no single line matched (e.g. match came from frontmatter title or wrapped lines),
        # show the first non-empty line cleanly.
        for line_no, text in lines:
            if text.strip():
                piece, _ = _render_snippet_line(text.strip(), [], [])
                return line_no, piece, [], [line_no]
        return lines[0][0], "", [], [lines[0][0]]

    primary = max(line_evals, key=lambda item: item[0])
    primary_score, primary_no, primary_text, primary_low, primary_matched = primary
    del primary_score, primary_text, primary_low

    selected = [primary]
    selected_nos = {primary_no}
    remaining = set(range(len(groups))) - set(primary_matched)

    while remaining and len(selected) < 1 + MAX_EXTRA_SNIPPET_LINES:
        best_cand = None
        best_key: tuple[int, int, int, int, int] | None = None
        for item in line_evals:
            score, line_no, _text, _low, matched = item
            if line_no in selected_nos:
                continue
            newly = matched & remaining
            if not newly:
                continue
            key = (len(newly), score[0], score[1], score[2], -line_no)
            if best_key is None or key > best_key:
                best_key = key
                best_cand = item
        if best_cand is None:
            break
        selected.append(best_cand)
        selected_nos.add(best_cand[1])
        remaining -= set(best_cand[4]) & remaining

    selected.sort(key=lambda item: item[1])

    combined_parts: list[str] = []
    combined_matches: list[list[int]] = []
    hit_lines: list[int] = []
    offset = 0
    for _score, line_no, text, low, _matched in selected:
        spans, first_spans = _collect_line_spans(low, groups)
        piece, adjusted = _render_snippet_line(text, spans, first_spans)
        if combined_parts:
            offset += 1  # newline separator
        for s, e in adjusted:
            combined_matches.append([offset + s, offset + e])
        combined_parts.append(piece)
        hit_lines.append(line_no)
        offset += len(piece)

    return primary_no, "\n".join(combined_parts), combined_matches, hit_lines


def save_last_results(response: SearchResponse, last_path: Path | None = None) -> None:
    target = last_path or get_last_results_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "query": response.query,
            "created_at": utc_now_iso(),
            "root": response.root,
            "results": [hit.to_dict() for hit in response.results],
        }
        tmp_path = target.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, target)
    except OSError:
        pass


def load_last_results(last_path: Path | None = None) -> dict[str, object]:
    target = last_path or get_last_results_path()
    if not target.is_file():
        raise FileNotFoundError(
            f"No previous search results found at {target}. Run `wi search <query>` first."
        )
    return json.loads(target.read_text(encoding="utf-8"))


def _build_filter_sql(cfg: Config, filters: SearchFilters) -> tuple[list[str], list[object]]:
    clauses: list[str] = []
    params: list[object] = []

    if filters.vault:
        vault_prefix = cfg.normalized_vault_prefix().lower()
        vault_like = f"{_escape_like(vault_prefix)}/%"
        clauses.append(
            "("
            "LOWER(d.path) LIKE ? ESCAPE '\\' "
            "OR (LOWER(d.path) LIKE 'note.%.txt' AND d.path NOT LIKE '%/%') "
            "OR (LOWER(d.path) LIKE '%/note.%.txt' AND "
            "(LENGTH(d.path) - LENGTH(REPLACE(d.path, '/', ''))) = 1)"
            ")"
        )
        params.append(vault_like)

    if filters.sources:
        norm_sources = [s.strip().lower() for s in filters.sources if s.strip()]
        if norm_sources:
            placeholders = ",".join("?" for _ in norm_sources)
            clauses.append(f"LOWER(COALESCE(d.source, '')) IN ({placeholders})")
            params.extend(norm_sources)

    if filters.projects:
        norm_projects = [p.strip().lower() for p in filters.projects if p.strip()]
        if norm_projects:
            placeholders = ",".join("?" for _ in norm_projects)
            clauses.append(f"LOWER(d.project) IN ({placeholders})")
            params.extend(norm_projects)

    if filters.exts:
        norm_exts = [norm for norm in (normalize_ext(e) for e in filters.exts) if norm]
        if norm_exts:
            placeholders = ",".join("?" for _ in norm_exts)
            clauses.append(f"LOWER(d.ext) IN ({placeholders})")
            params.extend(norm_exts)

    if filters.path_substr:
        norm_sub = filters.path_substr.replace("\\", "/").strip().lower()
        if norm_sub:
            clauses.append("LOWER(d.path) LIKE ? ESCAPE '\\'")
            params.append(f"%{_escape_like(norm_sub)}%")

    if filters.after:
        after_ns = parse_date_bound(filters.after, is_end=False)
        clauses.append("d.mtime_ns >= ?")
        params.append(after_ns)

    if filters.before:
        before_ns = parse_date_bound(filters.before, is_end=True)
        clauses.append("d.mtime_ns <= ?")
        params.append(before_ns)

    return clauses, params


def search_index(
    cfg: Config,
    raw_query: str,
    filters: SearchFilters | None = None,
    *,
    db_path: Path | None = None,
    last_path: Path | None = None,
    save_last: bool = True,
    plan: QueryPlan | None = None,
    line_cache: SnippetLineCache | None = None,
) -> SearchResponse:
    active_filters = filters or SearchFilters()
    sort_mode = active_filters.sort.lower()
    if sort_mode not in VALID_SORTS:
        raise ValueError(f"Invalid --sort value '{active_filters.sort}'. Expected one of: {', '.join(VALID_SORTS)}")

    limit = max(1, active_filters.limit)
    target_db = db_path or get_db_path()
    if not target_db.is_file():
        raise FileNotFoundError(f"Index database not found: {target_db}. Run `wi index --full` first.")

    started = time.perf_counter()
    plan = plan or parse_query(raw_query)
    if not plan.fts_query:
        # 空查询：不报错，按过滤条件列出最近文档（方便 WorkspaceLauncher 等终端只按项目过滤）
        return _list_documents(cfg, raw_query, active_filters, sort_mode, target_db, started, save_last, last_path)

    where_clauses = ["docs_fts MATCH ?"]
    params: list[object] = [plan.fts_query]
    filter_clauses, filter_params = _build_filter_sql(cfg, active_filters)
    where_clauses.extend(filter_clauses)
    params.extend(filter_params)
    where_sql = " AND ".join(where_clauses)

    if sort_mode == "relevance":
        order_sql = "ORDER BY score ASC, d.mtime_ns DESC, d.path ASC"
    elif sort_mode == "recent":
        order_sql = "ORDER BY d.mtime_ns DESC, score ASC, d.path ASC"
    else:
        order_sql = "ORDER BY d.path ASC"

    conn = open_db(target_db, ensure_schema=False)
    try:
        meta_root_row = conn.execute("SELECT value FROM meta WHERE key = 'root_dir'").fetchone()
        root_str = meta_root_row["value"] if meta_root_row else str(Path(cfg.root).resolve())
        root_path = Path(root_str)

        count_sql = (
            f"SELECT COUNT(*) FROM docs_fts "
            f"JOIN docs d ON d.id = docs_fts.rowid "
            f"WHERE {where_sql}"
        )
        total_matched = int(conn.execute(count_sql, params).fetchone()[0])

        select_sql = (
            f"SELECT d.id, d.path, d.project, d.source, d.ext, d.size, d.mtime_ns, "
            f"d.title, bm25(docs_fts) AS score "
            f"FROM docs_fts "
            f"JOIN docs d ON d.id = docs_fts.rowid "
            f"WHERE {where_sql} "
            f"{order_sql} "
            f"LIMIT ?"
        )
        rows = conn.execute(select_sql, [*params, limit]).fetchall()
        active_line_cache = line_cache if line_cache is not None else SnippetLineCache()
        # Seed cached OCR lines for matched image rows so snippet generation & `wi ask` work seamlessly.
        ocr_rows = [r for r in rows if str(r["ext"]).lower() in OCR_IMAGE_EXTS]
        if ocr_rows:
            has_ocr_lines = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_lines'"
            ).fetchone()
            if has_ocr_lines:
                for r in ocr_rows:
                    rel_p = str(r["path"])
                    abs_p = str(root_path / Path(*rel_p.split("/")))
                    lr = conn.execute(
                        "SELECT line_no, text FROM ocr_lines WHERE path = ? ORDER BY line_no ASC",
                        (rel_p,),
                    ).fetchall()
                    active_line_cache.seed(
                        abs_p,
                        int(r["size"]),
                        int(r["mtime_ns"]),
                        [(int(x["line_no"]), str(x["text"])) for x in lr],
                    )
    finally:
        conn.close()

    hits: list[SearchHit] = []
    stale_count = 0
    for rank, row in enumerate(rows, start=1):
        rel_path: str = row["path"]
        abs_path = str(root_path / Path(*rel_path.split("/")))
        stale = False
        stale_reason: str | None = None
        line_no: int | None = None
        snippet = ""
        matches: list[list[int]] = []
        hit_lines: list[int] = []

        try:
            st = os.lstat(abs_path)
            if stat.S_ISLNK(st.st_mode):
                stale = True
                stale_reason = "unreadable"
            elif st.st_size != int(row["size"]) or st.st_mtime_ns != int(row["mtime_ns"]):
                stale = True
                stale_reason = "modified"
        except FileNotFoundError:
            stale = True
            stale_reason = "missing"
        except OSError:
            stale = True
            stale_reason = "unreadable"

        if stale:
            stale_count += 1
        else:
            line_no, snippet, matches, hit_lines = _locate_snippet(
                abs_path, row["ext"], plan, line_cache=active_line_cache
            )

        hits.append(
            SearchHit(
                rank=rank,
                path=rel_path,
                abs_path=abs_path,
                project=row["project"],
                source=row["source"],
                ext=row["ext"],
                size=int(row["size"]),
                mtime_ns=int(row["mtime_ns"]),
                line=line_no,
                score=float(row["score"]),
                title=row["title"],
                stale=stale,
                stale_reason=stale_reason,
                snippet=snippet,
                matches=matches,
                hit_lines=hit_lines,
            )
        )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    relaxed_hint: list[dict[str, str]] = []
    if not hits and len(plan.tokens) > 1 and " OR " not in plan.fts_query.upper():
        relaxed_hint = _relaxed_candidates(target_db, plan, active_filters, where_sql, params, limit=3)
    response = SearchResponse(
        query=raw_query,
        fts_query=plan.fts_query,
        elapsed_ms=elapsed_ms,
        root=root_str,
        sort=sort_mode,
        results=hits,
        total_matched=total_matched,
        stale_count=stale_count,
        relaxed_hint=relaxed_hint,
    )
    if save_last:
        save_last_results(response, last_path)
    return response


def _relaxed_candidates(
    target_db: Path,
    plan: QueryPlan,
    filters: SearchFilters,
    where_sql: str,
    params: list[object],
    *,
    limit: int = 3,
) -> list[dict[str, str]]:
    """在 AND 查询无命中时，用 OR 放宽取前几条候选（仅路径/标题提示，不改动排序/结果）。"""
    or_query = " OR ".join(
        '"' + tok.replace('"', '""') + '"' for tok in plan.tokens if tok
    )
    if not or_query or or_query == plan.fts_query:
        return []
    try:
        conn = open_db(target_db, ensure_schema=False)
    except Exception:
        return []
    try:
        # where_sql 的首个谓词为 docs_fts MATCH ?，把参数替换为 OR 查询
        relaxed_params = [or_query, *params[1:]]
        rows = conn.execute(
            "SELECT d.path, d.title, bm25(docs_fts) AS score FROM docs_fts "
            f"JOIN docs d ON d.id = docs_fts.rowid WHERE {where_sql} "
            "ORDER BY score ASC, d.path ASC LIMIT ?",
            [*relaxed_params, limit],
        ).fetchall()
        return [
            {
                "path": str(row["path"]),
                "title": row["title"] or "",
                "score": f"{float(row['score']):.2f}",
            }
            for row in rows
        ]
    except Exception:
        return []
    finally:
        conn.close()
