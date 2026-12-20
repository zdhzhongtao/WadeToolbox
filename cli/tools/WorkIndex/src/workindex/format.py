"""Terminal and JSON formatting helpers for WorkIndex."""

from __future__ import annotations

from datetime import datetime
import json
import os
import sys
import unicodedata

from .index import FailureRow, IndexSummary
from .search import SearchResponse

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_CYAN = "\x1b[36m"
_YELLOW = "\x1b[1;33m"
_RED = "\x1b[31m"
_GREEN = "\x1b[32m"


def enable_windows_vt() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


def should_use_color(no_color: bool = False) -> bool:
    if no_color or os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    enable_windows_vt()
    return True


def _display_width(text: str) -> int:
    """Terminal display width: CJK wide chars count 2 columns, combining chars 0."""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _pad_display(text: str, width: int) -> str:
    text = str(text)
    pad = max(0, width - _display_width(text))
    return text + " " * pad


def human_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024.0 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def highlight_snippet(snippet: str, matches: list[list[int]], use_color: bool) -> str:
    if not use_color or not snippet or not matches:
        return snippet
    parts: list[str] = []
    cursor = 0
    length = len(snippet)
    for pair in sorted(matches):
        s = max(cursor, min(length, int(pair[0])))
        e = max(s, min(length, int(pair[1])))
        if e <= s:
            continue
        if s > cursor:
            parts.append(snippet[cursor:s])
        parts.append(f"{_YELLOW}{snippet[s:e]}{_RESET}")
        cursor = e
    if cursor < length:
        parts.append(snippet[cursor:])
    return "".join(parts)


def to_json(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def format_search_results(response: SearchResponse, *, use_color: bool = False) -> str:
    if not response.fts_query and not response.results:
        return "查询词为空或不包含可检索字符（可按 --project 等过滤条件列出最近文档）。"

    lines: list[str] = []
    header = (
        f"命中 {response.total_matched} 条"
        f"（展示 {len(response.results)} 条，耗时 {response.elapsed_ms:.1f} ms，排序: {response.sort}）"
    )
    if response.stale_count > 0:
        header += f"  [注意: {response.stale_count} 条结果已过期，请运行 `wi index` 更新]"
    lines.append(header)

    if not response.results:
        lines.append("未找到匹配结果。可尝试减少关键词、放宽过滤条件或先运行 `wi index`。")
        if response.relaxed_hint:
            lines.append("")
            lines.append("放宽为任一词匹配（AND→OR）的前几条候选：")
            for item in response.relaxed_hint:
                win_path = str(item.get("path", "")).replace("/", "\\")
                title = str(item.get("title", "")).strip()
                suffix = f"  {title}" if title else ""
                lines.append(f"  {win_path}{suffix}")
            lines.append("提示: 可用空格分隔多个词或减少关键词重试。")
        return "\n".join(lines)

    for hit in response.results:
        win_path = hit.path.replace("/", "\\")
        loc = f"{win_path}:{hit.line}" if hit.line is not None else win_path
        modified = datetime.fromtimestamp(hit.mtime_ns / 1_000_000_000).strftime("%Y-%m-%d %H:%M")

        meta_parts = [f"bm25={hit.score:.2f}"]
        if hit.source:
            meta_parts.append(f"source={hit.source}")
        meta_parts.append(modified)
        meta_str = " | ".join(meta_parts)

        if use_color:
            prefix = f"{_BOLD}#{hit.rank}{_RESET}"
            loc_str = f"{_CYAN}{loc}{_RESET}"
            tail = f"{_DIM}[{meta_str}]{_RESET}"
        else:
            prefix = f"#{hit.rank}"
            loc_str = loc
            tail = f"[{meta_str}]"

        if hit.stale:
            reason_label = {
                "missing": "文件已不存在",
                "modified": "文件已变更",
                "unreadable": "文件无法读取",
            }.get(hit.stale_reason or "", "索引已过期")
            stale_tag = f"[过期: {reason_label}，请先运行 wi index]"
            if use_color:
                stale_tag = f"{_RED}{stale_tag}{_RESET}"
            lines.append(f"{prefix}  {loc_str}  {tail}  {stale_tag}")
            lines.append("    (索引已过期，已跳过可能错位的片段)")
        else:
            lines.append(f"{prefix}  {loc_str}  {tail}")
            if hit.snippet:
                rendered = highlight_snippet(hit.snippet, hit.matches, use_color)
                for part in rendered.split("\n"):
                    lines.append(f"    {part}")

    lines.append("")
    lines.append("提示: 执行 `wi open <序号>` 用 MdViewer 打开，`--obsidian` 打开 PersonalNote 笔记，`--default` 用系统默认程序。")
    return "\n".join(lines)


def format_ask_response(response, *, use_color: bool = False) -> str:
    from .ask import AskResponse

    if not isinstance(response, AskResponse):
        raise TypeError("format_ask_response expects an AskResponse")
    lines = [f"问题: {response.question}"]
    kw_line = "关键词: " + " | ".join(response.keywords)
    if response.expanded_keywords:
        kw_line += " | 扩展: " + " | ".join(response.expanded_keywords)
    kw_line += f"  模式: {response.mode}"
    lines.append(kw_line)
    for warning in response.warnings:
        lines.append(f"提示: {warning}")
    lines.append(format_search_results(response.to_search_response(), use_color=use_color))
    return "\n".join(lines)


def format_index_summary(summary: IndexSummary, *, use_color: bool = False) -> str:
    mode = "全量重建" if summary.full else "增量更新"
    title = f"WorkIndex {mode}完成"
    if use_color:
        title = f"{_GREEN}{_BOLD}{title}{_RESET}"
    return "\n".join(
        [
            title,
            f"  根目录:   {summary.root}",
            f"  索引库:   {summary.db_path} ({human_bytes(summary.db_size_bytes)})",
            f"  耗时:     {summary.duration_ms / 1000.0:.2f} s ({summary.duration_ms:.0f} ms)",
            f"  扫描文件: {summary.scanned_files} (候选 {summary.candidates})",
            f"  变更统计: 新增 {summary.added} / 更新 {summary.updated} / 删除 {summary.deleted} / 未变 {summary.unchanged}"
            + (f" (仅元数据刷新 {summary.meta_updated})" if summary.meta_updated else ""),
            f"  跳过统计: 排除目录 {summary.skipped_dirs} / 忽略规则 {summary.skipped_ignored} / "
            f"非白名单扩展名 {summary.skipped_ext} / 符号链接 {summary.skipped_symlinks}",
            f"  失败记录: {summary.failures} (可用 `wi failures` 查看详情)",
        ]
    )


def format_stats(stats: dict[str, object]) -> str:
    doc_count = int(stats["doc_count"])
    total_src = int(stats["total_source_bytes"])
    db_size = int(stats["db_size_bytes"])
    dur_ms = stats.get("last_index_duration_ms")
    dur_str = f"{float(dur_ms) / 1000.0:.2f} s" if dur_ms is not None else "未知"

    lines = [
        "WorkIndex 索引统计",
        f"  根目录:     {stats['root_dir']}",
        f"  索引库:     {stats['db_path']}",
        f"  索引体积:   {human_bytes(db_size)}",
        f"  原文总量:   {human_bytes(total_src)}",
        f"  入库文档:   {doc_count}",
        f"  失败记录:   {stats['failure_count']}",
        f"  上次索引:   {stats['last_indexed_at'] or '未知'} (耗时 {dur_str})",
        f"  Schema:     v{stats['schema_version']}",
    ]

    by_source = stats.get("by_source") or []
    if by_source:
        lines.append("")
        lines.append("按来源 (frontmatter source):")
        for row in by_source:
            lines.append(f"  {_pad_display(row['source'], 16)} {row['count']:>6}")

    by_ext = stats.get("by_ext") or []
    if by_ext:
        lines.append("")
        lines.append("按扩展名 (Top):")
        for row in by_ext:
            lines.append(f"  {_pad_display(row['ext'], 12)} {row['count']:>6}  ({human_bytes(int(row['bytes']))})")

    by_project = stats.get("by_project") or []
    if by_project:
        lines.append("")
        lines.append("按项目 (Top):")
        for row in by_project:
            lines.append(f"  {_pad_display(row['project'], 38)} {row['count']:>6}  ({human_bytes(int(row['bytes']))})")

    return "\n".join(lines)


def format_failures(failures: list[FailureRow]) -> str:
    if not failures:
        return "无失败记录。"
    lines = [f"失败记录（展示 {len(failures)} 条）:"]
    for row in failures:
        win_path = row.path.replace("/", "\\")
        lines.append(f"  {win_path}  ({human_bytes(row.size)})")
        lines.append(f"    原因: {row.reason}  [{row.seen_at}]")
    return "\n".join(lines)
