"""检查规则汇总入口与共享扫描上下文。"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import VaultConfig
from ..models import FileEntry, ParsedNote, ResolvedLink, RuleResult
from ..resolver import VaultResolver


@dataclass
class ScanContext:
    cfg: VaultConfig
    entries: list[FileEntry]
    notes: list[FileEntry]
    html_files: list[FileEntry]
    attachments: list[FileEntry]
    parsed_notes: dict[str, ParsedNote]  # rel_key -> ParsedNote
    resolved_links: list[ResolvedLink]
    resolver: VaultResolver
    file_hashes: dict[str, str]  # rel_key -> sha256（仅含同大小重复候选）
    html_asset_refs: dict[str, set[str]] = field(default_factory=dict)  # target_rel_key -> set(html_rel_path)
    inbound_note_links: dict[str, set[str]] = field(default_factory=dict)  # target_note_rel_key -> set(src_rel_path)
    outbound_note_links: dict[str, set[str]] = field(default_factory=dict)  # src_note_rel_key -> set(target_rel_path)
    referenced_attachments: dict[str, set[str]] = field(default_factory=dict)  # target_att_rel_key -> set(src_md_rel_path)


from .assets_content import (  # noqa: E402
    check_r03_orphan_attachments,
    check_r04_orphan_notes,
    check_r05_duplicates_and_similar,
    check_r06_empty_notes,
    check_r11_large_attachments,
)
from .links import (  # noqa: E402
    check_r01_broken_links,
    check_r02_name_conflicts,
    check_r10_link_syntax,
)
from .metadata_naming import (  # noqa: E402
    check_r07_frontmatter,
    check_r08_tags,
    check_r09_paths_and_names,
)


RULE_REGISTRY = {
    "R-01": check_r01_broken_links,
    "R-02": check_r02_name_conflicts,
    "R-03": check_r03_orphan_attachments,
    "R-04": check_r04_orphan_notes,
    "R-05": check_r05_duplicates_and_similar,
    "R-06": check_r06_empty_notes,
    "R-07": check_r07_frontmatter,
    "R-08": check_r08_tags,
    "R-09": check_r09_paths_and_names,
    "R-10": check_r10_link_syntax,
    "R-11": check_r11_large_attachments,
}


def run_all_rules(ctx: ScanContext) -> list[RuleResult]:
    results: list[RuleResult] = []
    for rule_id, fn in RULE_REGISTRY.items():
        if ctx.cfg.is_rule_enabled(rule_id):
            results.append(fn(ctx))
    return results
