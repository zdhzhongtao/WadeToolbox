"""扫描编排器：遍历、增量缓存、按需哈希、链接解析与全规则执行。"""

from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from .cache import VaultCache, deserialize_parsed_note, serialize_parsed_note
from .config import VaultConfig
from .mdparse import extract_html_resource_refs, parse_note_entry
from .models import FileEntry, ParsedNote, ResolvedLink, RuleResult
from .resolver import VaultResolver
from .rules import ScanContext, run_all_rules
from .utils import format_bytes, now_iso, sha256_file, sha256_text


@dataclass
class ScanReportData:
    meta: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    rules: list[RuleResult] = field(default_factory=list)
    context: ScanContext | None = None

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "stats": self.stats,
            "rules": [r.to_dict() for r in self.rules],
        }


def _quick_fingerprint(path: Path, size: int, chunk: int = 65536) -> tuple[str, bool]:
    """返回 (hex_digest, is_full_sha256)。<= 2*chunk 时一次读完直接得到完整 SHA-256。"""
    if size <= chunk * 2:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            digest.update(fh.read())
        return digest.hexdigest(), True
    digest = hashlib.sha256()
    digest.update(size.to_bytes(8, "little", signed=False))
    with path.open("rb") as fh:
        digest.update(fh.read(chunk))
        fh.seek(size - chunk)
        digest.update(fh.read(chunk))
    return digest.hexdigest(), False


def _config_fingerprint(cfg: VaultConfig) -> str:
    payload = json.dumps(
        {
            "date_keys": cfg.date_keys,
            "markdown_exts": cfg.markdown_exts,
            "html_exts": cfg.html_exts,
        },
        sort_keys=True,
    )
    return sha256_text(payload)[:16]


def scan_vault(cfg: VaultConfig, *, include_context: bool = False) -> ScanReportData:
    """严格只读扫描笔记库，读写仅发生在 cfg.cache_db_path。"""
    t0 = time.perf_counter()
    from .walker import walk_vault

    walk = walk_vault(cfg)
    t_walk = time.perf_counter()

    # 仅在 data_dir 下读写 SQLite 缓存
    with VaultCache(cfg.cache_db_path) as cache:
        cache.reset_for_vault(str(cfg.vault_path))
        cfg_fp = _config_fingerprint(cfg)
        prev_fp = cache.get_meta("parser_fingerprint", "")
        fp_changed = prev_fp != cfg_fp

        old_hashes = cache.load_file_hashes()
        old_notes = {} if fp_changed else cache.load_note_cache_map()
        old_html = cache.load_html_refs_map()

        # 1) 解析 Markdown 笔记（增量命中缓存 + 大批冷解析并发）
        parsed_notes: dict[str, ParsedNote] = {}
        note_cache_hits = 0
        note_cache_misses = 0
        note_upserts: list[tuple[str, int, int, str]] = []
        to_parse: list[FileEntry] = []

        for ent in walk.notes:
            cached = old_notes.get(ent.rel_key)
            if cached and cached[0] == ent.size and cached[1] == ent.mtime_ns:
                try:
                    pn = deserialize_parsed_note(cached[2])
                    parsed_notes[ent.rel_key] = pn
                    note_cache_hits += 1
                    continue
                except Exception:
                    pass
            to_parse.append(ent)

        if len(to_parse) >= 50:
            with ThreadPoolExecutor(max_workers=8) as pool:
                parsed_list = list(
                    pool.map(
                        lambda e: (e, parse_note_entry(e, cfg.date_keys, keep_body=False)),
                        to_parse,
                    )
                )
        else:
            parsed_list = [
                (e, parse_note_entry(e, cfg.date_keys, keep_body=False))
                for e in to_parse
            ]

        for ent, pn in parsed_list:
            parsed_notes[ent.rel_key] = pn
            note_upserts.append(
                (ent.rel_key, ent.size, ent.mtime_ns, serialize_parsed_note(pn))
            )
            note_cache_misses += 1
        t_parse = time.perf_counter()

        # 2) 解析剪藏 HTML 相对资源引用（降低 R-03 误报）
        html_refs_raw: dict[str, list[str]] = {}
        html_cache_hits = 0
        html_cache_misses = 0
        html_upserts: list[tuple[str, int, int, str]] = []

        if cfg.parse_html_resources:
            for ent in walk.html_files:
                cached = old_html.get(ent.rel_key)
                if cached and cached[0] == ent.size and cached[1] == ent.mtime_ns:
                    try:
                        html_refs_raw[ent.rel_key] = json.loads(cached[2])
                        html_cache_hits += 1
                        continue
                    except Exception:
                        pass
                refs = extract_html_resource_refs(ent)
                html_refs_raw[ent.rel_key] = refs
                html_upserts.append(
                    (ent.rel_key, ent.size, ent.mtime_ns, json.dumps(refs, ensure_ascii=False))
                )
                html_cache_misses += 1
        t_html = time.perf_counter()

        # 3) 附件仅对同体积重复候选做“头尾快速指纹 -> 碰撞项完整 SHA-256”，零漏报且结果缓存
        att_by_size: dict[int, list[FileEntry]] = defaultdict(list)
        for ent in walk.attachments:
            if ent.size > 0:
                att_by_size[ent.size].append(ent)

        file_hashes: dict[str, str] = {}
        hash_cache_hits = 0
        hash_computed = 0
        hash_errors = 0

        # 先保留所有未变更文件的旧完整 SHA-256（即使目前不再重复）
        for ent in walk.entries:
            oh = old_hashes.get(ent.rel_key)
            if oh and oh[0] == ent.size and oh[1] == ent.mtime_ns:
                file_hashes[ent.rel_key] = oh[2]

        uncached_candidates: list[FileEntry] = []
        for size, grp in att_by_size.items():
            if len(grp) < 2:
                continue
            for ent in grp:
                if ent.rel_key in file_hashes:
                    hash_cache_hits += 1
                else:
                    uncached_candidates.append(ent)

        if uncached_candidates:
            def _fp_worker(ent: FileEntry) -> tuple[FileEntry, str, bool, bool]:
                try:
                    sig, is_full = _quick_fingerprint(Path(ent.abs_path), ent.size)
                    return ent, sig, is_full, False
                except OSError:
                    return ent, "", False, True

            if len(uncached_candidates) >= 32:
                with ThreadPoolExecutor(max_workers=8) as pool:
                    fp_results = list(pool.map(_fp_worker, uncached_candidates))
            else:
                fp_results = [_fp_worker(e) for e in uncached_candidates]

            # 小文件（<=128KB）已得完整 SHA-256；大文件按 (size, quick_sig) 分组二次确认
            large_by_sig: dict[tuple[int, str], list[FileEntry]] = defaultdict(list)
            for ent, sig, is_full, failed in fp_results:
                if failed:
                    hash_errors += 1
                    continue
                if is_full:
                    file_hashes[ent.rel_key] = sig
                    hash_computed += 1
                else:
                    large_by_sig[(ent.size, sig)].append(ent)

            # 若某个大文件与同体积已缓存项可能撞指纹，保守补算；通常同组至少 2 个大文件未命中才需算完整 SHA-256
            full_needed: list[FileEntry] = []
            cached_sizes = {ent.size for ent in walk.attachments if ent.rel_key in file_hashes}
            for (sz, _sig), grp in large_by_sig.items():
                if len(grp) >= 2 or sz in cached_sizes:
                    full_needed.extend(grp)

            def _full_worker(ent: FileEntry) -> tuple[FileEntry, str, bool]:
                try:
                    return ent, sha256_file(Path(ent.abs_path)), False
                except OSError:
                    return ent, "", True

            if full_needed:
                if len(full_needed) >= 16:
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        full_results = list(pool.map(_full_worker, full_needed))
                else:
                    full_results = [_full_worker(e) for e in full_needed]
                for ent, digest, failed in full_results:
                    if failed:
                        hash_errors += 1
                        continue
                    file_hashes[ent.rel_key] = digest
                    hash_computed += 1
        t_hash = time.perf_counter()

        # 4) 写入缓存快照
        file_rows = [
            (
                ent.rel_key,
                ent.rel_path,
                ent.size,
                ent.mtime_ns,
                ent.kind,
                ent.top_zone,
                file_hashes.get(ent.rel_key),
            )
            for ent in walk.entries
        ]
        cache.save_files_snapshot(file_rows)
        if note_upserts:
            cache.upsert_note_cache_batch(note_upserts)
        if html_upserts:
            cache.upsert_html_refs_batch(html_upserts)
        cache.set_meta("parser_fingerprint", cfg_fp)
        cache.set_meta("last_scan_at", now_iso())
        cache.conn.commit()
    t_cache = time.perf_counter()

    # 5) 链接解析与引用关系图
    resolver = VaultResolver(cfg.vault_path, walk.entries, cfg.markdown_exts)
    resolved_links: list[ResolvedLink] = []
    inbound_note_links: dict[str, set[str]] = defaultdict(set)
    outbound_note_links: dict[str, set[str]] = defaultdict(set)
    referenced_attachments: dict[str, set[str]] = defaultdict(set)

    for ent in walk.notes:
        pn = parsed_notes[ent.rel_key]
        for lk in pn.links:
            rl = resolver.resolve(ent.rel_path, lk)
            resolved_links.append(rl)
            if rl.status == "ok" and rl.resolved_path:
                target_key = rl.resolved_path.lower()
                if target_key != ent.rel_key:
                    outbound_note_links[ent.rel_key].add(rl.resolved_path)
                target_ent = resolver.by_rel.get(target_key)
                if target_ent:
                    if target_ent.kind == "note":
                        if target_key != ent.rel_key:
                            inbound_note_links[target_key].add(ent.rel_path)
                    else:
                        referenced_attachments[target_key].add(ent.rel_path)

    html_asset_refs: dict[str, set[str]] = defaultdict(set)
    if cfg.parse_html_resources:
        for ent in walk.html_files:
            for ref in html_refs_raw.get(ent.rel_key, ()):
                hit = resolver.resolve_html_ref(ent.rel_path, ref)
                if hit:
                    html_asset_refs[hit.lower()].add(ent.rel_path)

    t_resolve = time.perf_counter()

    ctx = ScanContext(
        cfg=cfg,
        entries=walk.entries,
        notes=walk.notes,
        html_files=walk.html_files,
        attachments=walk.attachments,
        parsed_notes=parsed_notes,
        resolved_links=resolved_links,
        resolver=resolver,
        file_hashes=file_hashes,
        html_asset_refs=html_asset_refs,
        inbound_note_links=inbound_note_links,
        outbound_note_links=outbound_note_links,
        referenced_attachments=referenced_attachments,
    )
    rules = run_all_rules(ctx)
    t_rules = time.perf_counter()

    zone_counts = Counter(e.top_zone for e in walk.notes)
    att_ext_counts = Counter(e.ext or "(no_ext)" for e in walk.attachments)

    elapsed = {
        "total_sec": round(t_rules - t0, 3),
        "walk_sec": round(t_walk - t0, 3),
        "parse_notes_sec": round(t_parse - t_walk, 3),
        "parse_html_sec": round(t_html - t_parse, 3),
        "hash_candidates_sec": round(t_hash - t_html, 3),
        "save_cache_sec": round(t_cache - t_hash, 3),
        "resolve_links_sec": round(t_resolve - t_cache, 3),
        "rules_sec": round(t_rules - t_resolve, 3),
    }

    stats = {
        "total_files": len(walk.entries),
        "total_dirs_visited": walk.dir_count,
        "skipped_dirs_count": len(walk.skipped_dirs),
        "skipped_dirs": walk.skipped_dirs[:50],
        "symlinks_skipped_count": len(walk.symlinks_skipped),
        "symlinks_skipped": walk.symlinks_skipped[:50],
        "notes_count": len(walk.notes),
        "html_count": len(walk.html_files),
        "attachments_count": len(walk.attachments),
        "total_bytes": walk.total_bytes,
        "total_size_human": format_bytes(walk.total_bytes),
        "notes_by_zone": dict(zone_counts.most_common()),
        "attachments_by_ext_top": dict(att_ext_counts.most_common(15)),
        "links_total": len(resolved_links),
        "hash_candidates_computed": hash_computed,
        "hash_candidates_cache_hits": hash_cache_hits,
        "hash_errors": hash_errors,
        "note_cache_hits": note_cache_hits,
        "note_cache_misses": note_cache_misses,
        "html_cache_hits": html_cache_hits,
        "html_cache_misses": html_cache_misses,
        "walk_errors": walk.errors[:50],
        "walk_errors_count": len(walk.errors),
    }

    meta = {
        "tool": "vault-janitor",
        "version": "0.1.0",
        "scanned_at": now_iso(),
        "vault_path": str(cfg.vault_path),
        "vault_name": cfg.vault_name,
        "cache_db": str(cfg.cache_db_path),
        "exclude_dirs": cfg.effective_exclude_dirs(),
        "enabled_rules": cfg.enabled_rules,
        "parse_html_resources": cfg.parse_html_resources,
        "elapsed": elapsed,
    }

    return ScanReportData(
        meta=meta,
        stats=stats,
        rules=rules,
        context=ctx if include_context else None,
    )
