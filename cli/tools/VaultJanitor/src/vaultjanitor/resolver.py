"""Obsidian 链接解析器：相对路径、库根路径、最短路径与同名歧义判定。"""

from __future__ import annotations

import os
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote

from .models import FileEntry, LinkRef, ResolvedLink


_EXT_SCHEME_RE = re.compile(
    r"^(?:(?:https?|mailto|tel|data|javascript|javacript|obsidian|app|ftp|about|blob):|(?!file://)[A-Za-z][A-Za-z0-9+.\-]{1,24}://)",
    re.IGNORECASE,
)
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_FILE_URI_RE = re.compile(r"^file://", re.IGNORECASE)


def is_external_target(raw: str) -> bool:
    t = raw.strip()
    return bool(_EXT_SCHEME_RE.match(t)) or t.startswith("//")


def is_file_uri(raw: str) -> bool:
    return bool(_FILE_URI_RE.match(raw.strip()))


def is_absolute_local_path(raw: str) -> bool:
    t = raw.strip()
    if is_file_uri(t):
        return True
    if _WIN_ABS_RE.match(t):
        return True
    if t.startswith("\\\\"):
        return True
    # 类 Unix 绝对路径（排除库根 /folder/note 形态，仅把常见系统/挂载前缀视作绝对磁盘路径）
    low = t.lower()
    if low.startswith("~/"):
        return True
    if low.startswith(
        (
            "/users/", "/home/", "/var/", "/tmp/", "/etc/", "/opt/", "/mnt/",
            "/volumes/", "/data/", "/private/", "/root/", "/srv/", "/media/",
            "/usr/", "/dev/", "/proc/", "/sys/", "/cygdrive/",
        )
    ):
        return True
    return False


def file_uri_or_abs_to_path(raw: str) -> Path | None:
    """将 file:/// URI 或 Windows 绝对路径转换为本地 Path 对象。"""
    t = raw.strip()
    if is_file_uri(t):
        rest = re.sub(r"^file://+", "", t, flags=re.IGNORECASE)
        rest = unquote(rest)
        # Windows: file:///C:/foo -> C:/foo
        if re.match(r"^[A-Za-z]:[\\/]", rest):
            return Path(rest)
        if re.match(r"^/[A-Za-z]:[\\/]", rest):
            return Path(rest[1:])
        return Path("/" + rest.lstrip("/"))
    if _WIN_ABS_RE.match(t) or t.startswith("\\\\"):
        return Path(unquote(t))
    return None


class VaultResolver:
    """基于全库 FileEntry 索引解析 Wiki 链接、嵌入、Markdown 链接与 HTML 资源引用。"""

    def __init__(self, vault_root: Path, entries: list[FileEntry], markdown_exts: list[str]) -> None:
        self.vault_root = vault_root.resolve()
        self.vault_root_str = str(self.vault_root)
        self.markdown_exts = tuple(e.lower() for e in markdown_exts)

        self.by_rel: dict[str, FileEntry] = {}
        self.by_rel_no_ext: dict[str, list[FileEntry]] = {}
        self.by_name: dict[str, list[FileEntry]] = {}
        self.by_stem_note: dict[str, list[FileEntry]] = {}
        self.by_stem_all: dict[str, list[FileEntry]] = {}

        for ent in entries:
            self.by_rel[ent.rel_key] = ent
            self.by_name.setdefault(ent.name_key, []).append(ent)
            self.by_stem_all.setdefault(ent.stem_key, []).append(ent)
            if ent.kind == "note":
                no_ext = ent.rel_key[: -len(ent.ext)] if ent.ext else ent.rel_key
                self.by_rel_no_ext.setdefault(no_ext, []).append(ent)
                self.by_stem_note.setdefault(ent.stem_key, []).append(ent)

    def try_map_absolute_to_rel(self, raw_target: str) -> tuple[str | None, bool]:
        """尝试把绝对路径/file:/// 映射到库内相对路径。返回 (rel_path_or_none, is_inside_vault)。"""
        p = file_uri_or_abs_to_path(raw_target)
        if p is None:
            return None, False
        try:
            resolved = p.resolve()
            rel = resolved.relative_to(self.vault_root)
            return str(rel).replace("\\", "/"), True
        except (ValueError, OSError):
            return None, False

    def _lookup_rel(self, candidate: str, *, allow_no_ext: bool) -> list[FileEntry]:
        key = candidate.lower().lstrip("/")
        if key in self.by_rel:
            return [self.by_rel[key]]
        if allow_no_ext and key in self.by_rel_no_ext:
            return self.by_rel_no_ext[key]
        if allow_no_ext:
            for ext in self.markdown_exts:
                k2 = key + ext
                if k2 in self.by_rel:
                    return [self.by_rel[k2]]
        return []

    def _suffix_match(self, candidate: str, *, is_wiki: bool) -> list[FileEntry]:
        """基于 basename 倒排索引 O(1) 处理 Obsidian 后缀相对路径，例如 [[sub/note]] 匹配 _wiz/sub/note.md。"""
        clean = candidate.lower().lstrip("/")
        base = posixpath.basename(clean)
        key = "/" + clean
        hits: list[FileEntry] = []
        seen: set[str] = set()

        for ent in self.by_name.get(base, ()):
            if ("/" + ent.rel_key).endswith(key) and ent.rel_key not in seen:
                seen.add(ent.rel_key)
                hits.append(ent)

        if is_wiki and not hits:
            stem, ext = os.path.splitext(base)
            stem_key = stem if ext in self.markdown_exts else base
            for ent in self.by_stem_note.get(stem_key, ()):
                no_ext = ent.rel_key[: -len(ent.ext)] if ent.ext else ent.rel_key
                if ("/" + no_ext).endswith(key) and ent.rel_key not in seen:
                    seen.add(ent.rel_key)
                    hits.append(ent)
        return hits

    def _normalize_relative(self, source_dir: str, rel_target: str) -> tuple[str | None, bool]:
        """返回 (库内归一化路径, 是否越出库外)。"""
        joined = posixpath.join(source_dir, rel_target) if source_dir else rel_target
        norm = posixpath.normpath(joined)
        if norm == "..":
            return None, True
        if norm.startswith("../"):
            return None, True
        if norm == ".":
            return "", False
        if norm.startswith("./"):
            norm = norm[2:]
        return norm, False

    def unique_note_matches_by_stem(self, target_path: str) -> list[FileEntry]:
        """供 F-03 使用：按文件名（去扩展名）查找库内匹配笔记列表。"""
        cleaned = unquote(target_path.replace("\\", "/")).strip()
        if not cleaned:
            return []
        base = posixpath.basename(cleaned)
        stem, ext = os.path.splitext(base)
        if ext.lower() in self.markdown_exts:
            key = stem.lower()
        else:
            key = base.lower()
        return list(self.by_stem_note.get(key, []))

    def unique_match_by_name(self, target_path: str) -> list[FileEntry]:
        cleaned = unquote(target_path.replace("\\", "/")).strip()
        if not cleaned:
            return []
        base = posixpath.basename(cleaned).lower()
        return list(self.by_name.get(base, []))

    def resolve(self, source_rel_path: str, link: LinkRef) -> ResolvedLink:
        raw_t = link.target_path.strip()
        # 纯锚点 [[#标题]]、[跳](#标题) 或网页剪藏占位空锚点 [x](#)
        if not raw_t:
            if link.anchor or link.raw_target.strip() == "#":
                return ResolvedLink(source_rel_path, link, "self_anchor", source_rel_path)
            return ResolvedLink(source_rel_path, link, "broken", reason="空链接目标")

        if is_external_target(raw_t):
            return ResolvedLink(source_rel_path, link, "external")

        # 绝对路径 / file:/// URI
        if is_absolute_local_path(raw_t):
            rel_in_vault, inside = self.try_map_absolute_to_rel(raw_t)
            if inside and rel_in_vault:
                hits = self._lookup_rel(rel_in_vault, allow_no_ext=(link.kind in ("wiki", "wiki_embed")))
                if len(hits) == 1:
                    return ResolvedLink(
                        source_rel_path,
                        link,
                        "ok",
                        hits[0].rel_path,
                        reason="absolute_in_vault",
                    )
                if len(hits) > 1:
                    return ResolvedLink(
                        source_rel_path,
                        link,
                        "ambiguous",
                        candidates=[h.rel_path for h in hits],
                        reason="绝对路径匹配到多个文件",
                    )
                return ResolvedLink(
                    source_rel_path,
                    link,
                    "broken",
                    reason="库内绝对路径指向的文件不存在",
                )
            return ResolvedLink(
                source_rel_path,
                link,
                "outside_vault",
                reason="链接指向笔记库外部绝对路径",
            )

        is_wiki = link.kind in ("wiki", "wiki_embed")
        source_dir = posixpath.dirname(source_rel_path)

        # 生成候选目标写法：原样 + 反斜杠转正斜杠 + URL 解码
        normalized_slash = raw_t.replace("\\", "/")
        decoded = unquote(normalized_slash)
        variants: list[str] = []
        for v in (normalized_slash, decoded):
            # 去掉查询串（部分 HTML/MD 引用含 ?v=1）
            v_clean = v.split("?", 1)[0]
            if v_clean and v_clean not in variants:
                variants.append(v_clean)

        # 依次对候选尝试解析
        saw_outside = False
        for cand in variants:
            # 1) 以 '/' 开头的库根路径
            if cand.startswith("/"):
                norm_root = posixpath.normpath(cand.lstrip("/"))
                if norm_root.startswith("../") or norm_root == "..":
                    saw_outside = True
                    continue
                hits = self._lookup_rel(norm_root, allow_no_ext=is_wiki)
                if len(hits) == 1:
                    return ResolvedLink(source_rel_path, link, "ok", hits[0].rel_path)
                if len(hits) > 1:
                    return ResolvedLink(
                        source_rel_path,
                        link,
                        "ambiguous",
                        candidates=[h.rel_path for h in hits],
                        reason="库根路径匹配到多个文件",
                    )
                continue

            # 2) 相对源目录路径
            norm_rel, is_outside = self._normalize_relative(source_dir, cand)
            if is_outside:
                saw_outside = True
                continue
            if norm_rel:
                hits = self._lookup_rel(norm_rel, allow_no_ext=is_wiki)
                if len(hits) == 1:
                    return ResolvedLink(source_rel_path, link, "ok", hits[0].rel_path)
                if len(hits) > 1:
                    return ResolvedLink(
                        source_rel_path,
                        link,
                        "ambiguous",
                        candidates=[h.rel_path for h in hits],
                        reason="相对路径匹配到多个文件",
                    )

            # 3) 库根直接匹配（如 [[_work/01-D365平台/xxx]] 或 [a](_wiz/foo.md)）
            if cand != norm_rel:
                hits = self._lookup_rel(cand, allow_no_ext=is_wiki)
                if len(hits) == 1:
                    return ResolvedLink(source_rel_path, link, "ok", hits[0].rel_path)
                if len(hits) > 1:
                    return ResolvedLink(
                        source_rel_path,
                        link,
                        "ambiguous",
                        candidates=[h.rel_path for h in hits],
                        reason="库根路径匹配到多个文件",
                    )

            # 4) Wiki 最短路径与后缀路径规则
            if is_wiki:
                if "/" not in cand:
                    base_low = cand.lower()
                    # 带扩展名优先查 by_name（如 ![[image.png]]）
                    name_hits = self.by_name.get(base_low, [])
                    if name_hits:
                        if len(name_hits) == 1:
                            return ResolvedLink(source_rel_path, link, "ok", name_hits[0].rel_path)
                        return ResolvedLink(
                            source_rel_path,
                            link,
                            "ambiguous",
                            candidates=[h.rel_path for h in name_hits],
                            reason=f"同名冲突（共 {len(name_hits)} 个同名文件）",
                        )
                    # 无扩展名查笔记 stem
                    stem_hits = self.by_stem_note.get(base_low, [])
                    if stem_hits:
                        if len(stem_hits) == 1:
                            return ResolvedLink(source_rel_path, link, "ok", stem_hits[0].rel_path)
                        return ResolvedLink(
                            source_rel_path,
                            link,
                            "ambiguous",
                            candidates=[h.rel_path for h in stem_hits],
                            reason=f"同名笔记冲突（共 {len(stem_hits)} 篇同名笔记）",
                        )
                    # 最后查所有文件 stem（兜底）
                    all_stem_hits = self.by_stem_all.get(base_low, [])
                    if all_stem_hits:
                        if len(all_stem_hits) == 1:
                            return ResolvedLink(source_rel_path, link, "ok", all_stem_hits[0].rel_path)
                        return ResolvedLink(
                            source_rel_path,
                            link,
                            "ambiguous",
                            candidates=[h.rel_path for h in all_stem_hits],
                            reason=f"同名文件冲突（共 {len(all_stem_hits)} 个）",
                        )
                else:
                    # 含斜杠但非完整相对路径（如 [[folder/note]]）
                    norm_cand = posixpath.normpath(cand)
                    if not norm_cand.startswith("../") and norm_cand != "..":
                        suf_hits = self._suffix_match(norm_cand, is_wiki=True)
                        if len(suf_hits) == 1:
                            return ResolvedLink(source_rel_path, link, "ok", suf_hits[0].rel_path)
                        if len(suf_hits) > 1:
                            return ResolvedLink(
                                source_rel_path,
                                link,
                                "ambiguous",
                                candidates=[h.rel_path for h in suf_hits],
                                reason=f"路径后缀匹配到 {len(suf_hits)} 个文件",
                            )

        if saw_outside:
            return ResolvedLink(
                source_rel_path,
                link,
                "outside_vault",
                reason="相对路径越出笔记库根目录",
            )

        # 未命中：提示可能的有道占位符或同名建议
        reason = "未找到目标文件"
        if link.kind == "md_image" and "/" not in raw_t and "." not in raw_t and len(raw_t) >= 16:
            reason = "未找到目标文件（疑似旧笔记平台资源 ID 占位符）"
        return ResolvedLink(source_rel_path, link, "broken", reason=reason)

    def resolve_html_ref(self, html_rel_path: str, ref: str) -> str | None:
        """解析 HTML 剪藏里的相对资源引用，返回命中的库内 rel_path。"""
        if is_external_target(ref) or is_absolute_local_path(ref):
            return None
        source_dir = posixpath.dirname(html_rel_path)
        norm_rel, is_outside = self._normalize_relative(source_dir, ref)
        if is_outside or not norm_rel:
            return None
        hits = self._lookup_rel(norm_rel, allow_no_ext=False)
        if hits:
            return hits[0].rel_path
        return None
