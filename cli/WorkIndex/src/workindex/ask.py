"""Local hybrid semantic-ish search for WorkIndex (`wi ask`).

Zero-dependency fallback:
1. Extract keywords from a natural-language question (Chinese/English stopwords removed).
2. Run an AND search first; if fewer than `limit` hits (or a plugin expanded the
   query), relax to an OR query over all keyword tokens.
3. Re-rank candidates by keyword coverage + title hit + bm25, and save the
   final list to last.json so `wi open N` keeps working.

Optional plugin: install any package that provides a top-level module named
`workindex_semantic` with either/both:

    expand_query(question: str, keywords: list[str]) -> list[str]
    rerank(question: str, candidates: list[dict]) -> list[float]

If the plugin is absent or fails, `wi ask` falls back to the local keyword
hybrid ranking and records a warning.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import importlib
import importlib.util
import math
from pathlib import Path
import re
import sys
import time

from .config import Config, get_last_results_path
from .extract import ExtractionError, SnippetLineCache
from .search import (
    SearchFilters,
    SearchHit,
    SearchResponse,
    save_last_results,
    search_index,
)
from .tokenizer import QueryPlan, parse_query, tokenize

PLUGIN_MODULE = "workindex_semantic"
MAX_KEYWORDS = 8
MAX_RERANK_CANDIDATES = 60

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+")
_TERM_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]+|[A-Za-z][A-Za-z0-9_]*")

_CN_STOP_PHRASES: tuple[str, ...] = tuple(
    sorted(
        {
            "请问",
            "帮我",
            "帮忙",
            "查一下",
            "查查",
            "找一下",
            "查找",
            "搜索",
            "一下",
            "怎么样",
            "怎么",
            "如何",
            "为什么",
            "是什么",
            "什么",
            "哪些",
            "哪个",
            "哪里",
            "有没有",
            "是否",
            "可以",
            "能不能",
            "关于",
            "以及",
            "还有",
            "相关",
            "或者",
            "我们",
            "你们",
            "他们",
            "这个",
            "那个",
            "需要",
            "应该",
            "的",
            "了",
            "吗",
            "呢",
            "吧",
            "啊",
            "么",
            "和",
            "与",
            "及",
        },
        key=len,
        reverse=True,
    )
)
_CN_TRIM_CHARS = "的了吗呢吧啊么"

_EN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "to",
        "of",
        "for",
        "and",
        "or",
        "in",
        "on",
        "at",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "how",
        "what",
        "why",
        "where",
        "when",
        "which",
        "who",
        "whom",
        "do",
        "does",
        "did",
        "i",
        "my",
        "me",
        "we",
        "you",
        "it",
        "its",
        "can",
        "could",
        "should",
        "would",
        "please",
        "about",
        "with",
        "from",
        "into",
        "this",
        "that",
        "these",
        "those",
        "any",
        "all",
        "some",
    }
)


@dataclass(slots=True)
class AskHit:
    rank: int
    hit: SearchHit
    coverage: float
    matched_keywords: list[str]
    answer_score: float

    def to_dict(self) -> dict[str, object]:
        data = self.hit.to_dict()
        data.update(
            {
                "rank": self.rank,
                "coverage": round(self.coverage, 4),
                "matched_keywords": self.matched_keywords,
                "answer_score": round(self.answer_score, 4),
            }
        )
        return data


@dataclass(slots=True)
class AskResponse:
    question: str
    keywords: list[str]
    expanded_keywords: list[str]
    mode: str  # and | or | plugin
    plugin_used: bool
    plugin_name: str
    warnings: list[str]
    elapsed_ms: float
    root: str
    fts_query: str
    total_candidates: int
    results: list[AskHit] = field(default_factory=list)

    def to_search_response(self) -> SearchResponse:
        return SearchResponse(
            query=self.question,
            fts_query=self.fts_query,
            elapsed_ms=self.elapsed_ms,
            root=self.root,
            sort="relevance",
            results=[item.hit for item in self.results],
            total_matched=self.total_candidates,
            stale_count=sum(1 for item in self.results if item.hit.stale),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "question": self.question,
            "keywords": self.keywords,
            "expanded_keywords": self.expanded_keywords,
            "mode": self.mode,
            "plugin_used": self.plugin_used,
            "plugin_name": self.plugin_name,
            "warnings": self.warnings,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "root": self.root,
            "fts_query": self.fts_query,
            "total_candidates": self.total_candidates,
            "results": [item.to_dict() for item in self.results],
        }


def extract_keywords(question: str) -> list[str]:
    """Extract search keywords from a natural-language question."""
    keywords: list[str] = []
    seen: set[str] = set()
    single_cjk: list[str] = []

    def push(value: str) -> None:
        key = value.lower()
        if key and key not in seen:
            seen.add(key)
            keywords.append(value)

    for match in _TERM_RE.finditer(question or ""):
        term = match.group(0)
        if _CJK_RUN_RE.fullmatch(term):
            parts = [term]
            for phrase in _CN_STOP_PHRASES:
                next_parts: list[str] = []
                for part in parts:
                    next_parts.extend(part.split(phrase))
                parts = next_parts
            for part in parts:
                cleaned = part.strip(_CN_TRIM_CHARS)
                if len(cleaned) >= 2:
                    push(cleaned)
                elif len(cleaned) == 1:
                    single_cjk.append(cleaned)
        else:
            lower = term.lower()
            if lower in _EN_STOPWORDS:
                continue
            if len(lower) >= 2 or any(ch.isdigit() for ch in lower):
                push(term)

    if not keywords and single_cjk:
        for ch in single_cjk:
            push(ch)
    return keywords[:MAX_KEYWORDS]


def build_or_plan(keywords: list[str], raw_question: str) -> QueryPlan | None:
    tokens: list[str] = []
    seen: set[str] = set()
    for kw in keywords:
        for tok in tokenize(kw):
            if tok not in seen:
                seen.add(tok)
                tokens.append(tok)
    if not tokens:
        return None
    fts = " OR ".join('"' + tok.replace('"', '""') + '"' for tok in tokens)
    return QueryPlan(
        raw=raw_question,
        fts_query=fts,
        terms=list(keywords),
        phrases=[],
        tokens=tokens,
        highlight_terms=list(keywords),
    )


def _load_plugin():
    """加载可选语义插件；仅从显式配置或已安装位置加载，避免从被索引目录任意执行代码。"""
    if PLUGIN_MODULE in sys.modules:
        module = sys.modules[PLUGIN_MODULE]
        if module is None:
            return None, None
        return module, None
    try:
        spec = importlib.util.find_spec(PLUGIN_MODULE)
    except (ImportError, ValueError):
        return None, None
    if spec is None:
        return None, None
    # 拒绝从当前工作目录或索引目录下的同名 .py 自动导入（缩小任意代码执行面）
    origin = getattr(spec, "origin", None) or ""
    if origin:
        try:
            origin_path = Path(origin).resolve()
            cwd = Path.cwd().resolve()
            if origin_path.parent == cwd or origin_path.parent in cwd.parents:
                return None, f"已忽略工作目录中的语义插件 {origin_path}（请安装为正式包或显式配置路径）。"
        except OSError:
            pass
    try:
        module = importlib.import_module(PLUGIN_MODULE)
    except ImportError:
        return None, None
    except Exception as exc:  # pragma: no cover - defensive for broken plugins
        return None, f"可选语义插件 {PLUGIN_MODULE} 加载失败，已回退本地关键词检索：{exc}"
    return module, None


def _plugin_expand(plugin, question: str, keywords: list[str], warnings: list[str]) -> list[str]:
    if plugin is None or not hasattr(plugin, "expand_query"):
        return []
    try:
        extra = plugin.expand_query(question, list(keywords))
    except Exception as exc:
        warnings.append(f"可选语义插件 expand_query 执行失败，已忽略扩展词：{exc}")
        return []
    if not isinstance(extra, (list, tuple)):
        warnings.append("可选语义插件 expand_query 返回值不是列表，已忽略扩展词。")
        return []
    expanded: list[str] = []
    seen = {kw.lower() for kw in keywords}
    for item in extra:
        text = str(item).strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            expanded.append(text)
    return expanded[:MAX_KEYWORDS]


def _keyword_coverage(text_lower: str, keywords: list[str]) -> tuple[float, list[str]]:
    fractions: list[float] = []
    matched: list[str] = []
    for kw in keywords:
        tokens = []
        seen: set[str] = set()
        for tok in tokenize(kw):
            if tok not in seen:
                seen.add(tok)
                tokens.append(tok)
        if not tokens:
            continue
        present = sum(1 for tok in tokens if tok in text_lower)
        frac = present / len(tokens)
        fractions.append(frac)
        if frac >= 0.5:
            matched.append(kw)
    coverage = sum(fractions) / len(fractions) if fractions else 0.0
    return coverage, matched


def _candidate_lines_lower(hit: SearchHit, line_cache: SnippetLineCache) -> str:
    lines = line_cache.get(hit.abs_path, hit.ext)
    return "\n".join(text for _, text in lines).lower()


def ask_index(
    cfg: Config,
    question: str,
    filters: SearchFilters | None = None,
    *,
    db_path=None,
    last_path=None,
    save_last: bool = True,
    line_cache: SnippetLineCache | None = None,
) -> AskResponse:
    started = time.perf_counter()
    active_filters = filters or SearchFilters()
    limit = max(1, active_filters.limit)
    keywords = extract_keywords(question)
    if not keywords:
        raise ValueError("无法从问题中提取检索关键词，请补充更具体的名词或代码标识符。")

    warnings: list[str] = []
    plugin, plugin_warning = _load_plugin()
    if plugin_warning:
        warnings.append(plugin_warning)
    expanded = _plugin_expand(plugin, question, keywords, warnings)
    cache = line_cache if line_cache is not None else SnippetLineCache()
    candidate_limit = min(200, max(limit * 4, 20))
    search_filters = replace(active_filters, limit=candidate_limit, sort="relevance")

    # 1) AND 精确检索（关键词全部命中）
    and_plan = parse_query(" ".join(keywords))
    and_resp = search_index(
        cfg,
        " ".join(keywords),
        search_filters,
        db_path=db_path,
        last_path=last_path,
        save_last=False,
        plan=and_plan,
        line_cache=cache,
    )
    candidates: list[SearchHit] = list(and_resp.results)
    seen_paths = {h.path for h in candidates}
    total_candidates = and_resp.total_matched
    used_fts = and_plan.fts_query
    mode = "and"

    # 2) 不足 limit 或有语义扩展词时放宽为 OR，补足候选
    need_relax = len(candidates) < limit or bool(expanded)
    if need_relax:
        or_plan = build_or_plan(keywords + expanded, question)
        if or_plan is not None and or_plan.fts_query and or_plan.fts_query != and_plan.fts_query:
            or_resp = search_index(
                cfg,
                question,
                search_filters,
                db_path=db_path,
                last_path=last_path,
                save_last=False,
                plan=or_plan,
                line_cache=cache,
            )
            added = False
            for hit in or_resp.results:
                if hit.path not in seen_paths:
                    seen_paths.add(hit.path)
                    candidates.append(hit)
                    added = True
            total_candidates = max(total_candidates, or_resp.total_matched)
            if added or not candidates:
                mode = "or"
                used_fts = or_plan.fts_query

    # 3) 覆盖率重排（读取候选文件文本，用共享行缓存避免重复解码）
    candidates = candidates[:MAX_RERANK_CANDIDATES]
    scored: list[tuple[SearchHit, float, list[str], float]] = []
    for hit in candidates:
        coverage = 0.0
        matched: list[str] = []
        if not hit.stale:
            try:
                text_lower = _candidate_lines_lower(hit, cache)
            except (OSError, ExtractionError):
                text_lower = ""
            coverage, matched = _keyword_coverage(text_lower, keywords)
        title_bonus = 0.0
        if hit.title:
            title_lower = hit.title.lower()
            if any(kw.lower() in title_lower for kw in keywords):
                title_bonus = 5.0
        bm25_term = max(-20.0, min(20.0, -hit.score)) * 0.5
        answer_score = coverage * 100.0 + len(matched) * 2.0 + title_bonus + bm25_term
        scored.append((hit, coverage, matched, answer_score))

    plugin_used = False
    if plugin is not None and hasattr(plugin, "rerank") and scored:
        payload = [
            {
                "path": hit.path,
                "title": hit.title,
                "snippet": hit.snippet,
                "matched_keywords": matched,
                "coverage": round(coverage, 4),
                "bm25": hit.score,
                "answer_score": round(score, 4),
            }
            for hit, coverage, matched, score in scored
        ]
        try:
            rerank_scores = plugin.rerank(question, payload)
            if not isinstance(rerank_scores, (list, tuple)) or len(rerank_scores) != len(scored):
                raise ValueError("rerank 返回的分数数量与候选数不一致")
            numeric: list[float] = []
            for value in rerank_scores:
                if isinstance(value, bool):
                    raise ValueError("rerank 分数不能是布尔值")
                num = float(value)
                if not math.isfinite(num):
                    raise ValueError("rerank 分数必须是有限数值")
                numeric.append(num)
            plugin_order = sorted(
                range(len(scored)),
                key=lambda i: (
                    -numeric[i],
                    -scored[i][1],
                    scored[i][0].score,
                    scored[i][0].path,
                ),
            )
            new_scored: list[tuple[SearchHit, float, list[str], float]] = []
            for idx in plugin_order:
                hit, coverage, matched, _old_score = scored[idx]
                new_scored.append((hit, coverage, matched, numeric[idx] * 100.0 + coverage))
            scored = new_scored
            plugin_used = True
            mode = "plugin"
        except Exception as exc:
            warnings.append(f"可选语义插件 rerank 执行失败，已回退本地混合排序：{exc}")
    elif plugin is not None and hasattr(plugin, "rerank"):
        plugin_used = True
        mode = "plugin"

    if not plugin_used:
        scored.sort(key=lambda item: (-item[1], -len(item[2]), item[0].score, item[0].path))

    selected = scored[:limit]
    ask_hits: list[AskHit] = []
    for rank, (hit, coverage, matched, answer_score) in enumerate(selected, start=1):
        hit.rank = rank
        ask_hits.append(
            AskHit(
                rank=rank,
                hit=hit,
                coverage=coverage,
                matched_keywords=matched,
                answer_score=answer_score,
            )
        )

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    root = and_resp.root
    response = AskResponse(
        question=question,
        keywords=keywords,
        expanded_keywords=expanded,
        mode=mode,
        plugin_used=plugin_used,
        plugin_name=PLUGIN_MODULE if plugin is not None else "",
        warnings=warnings,
        elapsed_ms=elapsed_ms,
        root=root,
        fts_query=used_fts,
        total_candidates=total_candidates,
        results=ask_hits,
    )
    if save_last:
        save_last_results(
            SearchResponse(
                query=question,
                fts_query=used_fts,
                elapsed_ms=elapsed_ms,
                root=root,
                sort="relevance",
                results=[item.hit for item in ask_hits],
                total_matched=total_candidates,
                stale_count=sum(1 for item in ask_hits if item.hit.stale),
            ),
            last_path or get_last_results_path(),
        )
    return response
