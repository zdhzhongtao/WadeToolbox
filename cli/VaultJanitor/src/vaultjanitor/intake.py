"""收件箱归档引擎（F-07 / M7）：预览、frontmatter 补齐、随迁图片附件与可选移至回收站。"""

from __future__ import annotations

from datetime import date
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import unquote

from .config import VaultConfig
from .mdparse import (
    _build_line_starts,
    _extract_markdown_links,
    _extract_wiki_links,
    mask_code_regions,
    parse_frontmatter,
    read_text_with_encoding,
)
from .resolver import file_uri_or_abs_to_path, is_absolute_local_path, is_external_target
from .safety import SafetyError, append_log, ensure_rel_in_vault_writable
from .utils import atomic_write_bytes, atomic_write_json, norm_rel_path, now_iso, now_stamp, sha256_bytes, sha256_file


_NOTE_TXT_RE = re.compile(r"^Note\..*\.txt$", re.IGNORECASE)
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff"}
_SKIP_RECURSIVE_DIRS = {".obsidian", ".git", "__pycache__"}
_PROJECT_KEYWORDS = {
    "fcp-pp": ("fcp", "fcp-pp", "fcpcore", "关账", "反冲", "申请单", "bu "),
    "d365": ("d365", "dynamics", "crm", "xslt", "dataverse", "多语言", "solution", "plugin"),
    "tools": ("脚本", "工具", "pat", "powershell", "python", "cli", "cmd", "obsidian", "vault"),
}


_YAML_SAFE_SCALAR_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff][A-Za-z0-9_.\-/\u4e00-\u9fff]*$")
_YAML_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "~"}


def _yaml_scalar(value: str) -> str:
    """把 frontmatter 标量值安全序列化，避免 --source-tag 等输入注入额外 YAML 键。"""
    text = str(value)
    if (
        _YAML_SAFE_SCALAR_RE.match(text)
        and text.lower() not in _YAML_RESERVED
        and not re.match(r"^[+-]?\d+(?:\.\d+)?$", text)
    ):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "\\n") + '"'


def _guess_project(name: str, text_sample: str, cfg: VaultConfig | None = None) -> str:
    hay = (name + "\n" + text_sample[:2000]).lower()
    best_proj = "tools"
    best_score = 0
    for proj, kws in _PROJECT_KEYWORDS.items():
        sc = sum(1 for kw in kws if kw in hay)
        if sc > best_score:
            best_score = sc
            best_proj = proj
    if cfg is not None and cfg.project_dirs:
        if best_proj in cfg.project_dirs:
            return best_proj
        # 用户自定义/删减了项目键时，回退到同关键词命中的自定义键或默认目录
        if best_proj == "tools" and len(cfg.project_dirs) == 1:
            return next(iter(cfg.project_dirs))
        return next(iter(cfg.project_dirs)) if best_score == 0 else best_proj
    return best_proj


def _is_note_source(p: Path) -> bool:
    ext = p.suffix.lower()
    return ext in (".md", ".markdown") or bool(_NOTE_TXT_RE.match(p.name))


def _is_image_source(p: Path) -> bool:
    return p.suffix.lower() in _IMAGE_EXTS


def _collect_source_files(
    source: Path,
    *,
    recursive: bool = False,
    include_images: bool = False,
) -> list[Path]:
    def accepted(p: Path) -> bool:
        return _is_note_source(p) or (include_images and _is_image_source(p))

    if source.is_symlink():
        raise SafetyError(f"拒绝处理符号链接作为入库来源：{source}")
    if source.is_file():
        # 单文件入口也必须遵守扩展名白名单，避免把二进制/Office 文件当文本入库
        if not accepted(source):
            raise SafetyError(
                f"不支持的文件类型：{source.name}（仅支持 .md/.markdown/Note.*.txt，"
                "或配合 --include-images 的图片文件）"
            )
        return [source]
    if not source.is_dir():
        raise FileNotFoundError(f"收件箱路径不存在: {source}")

    items: list[Path] = []
    if recursive:
        for root, dirs, files in os.walk(source, followlinks=False):
            root_path = Path(root)
            dirs[:] = sorted(
                d for d in dirs
                if not d.startswith(".")
                and d not in _SKIP_RECURSIVE_DIRS
                and not (root_path / d).is_symlink()
            )
            for name in sorted(files):
                if name.startswith("."):
                    continue
                p = root_path / name
                if p.is_symlink() or not p.is_file():
                    continue
                if accepted(p):
                    items.append(p)
        return items

    for p in sorted(source.iterdir()):
        if p.name.startswith("."):
            continue
        if not p.is_symlink() and p.is_file() and accepted(p):
            items.append(p)
    return items


def _unique_assets_dir_name(dest_dir_abs: Path, note_stem: str, reserved_dirs: set[str]) -> str:
    """为笔记分配批内唯一且磁盘上不存在的附件目录名（避免 a.md 与 a.markdown 共用 a_assets）。"""
    cand = f"{note_stem}_assets"
    idx = 2
    while (
        str((dest_dir_abs / cand).resolve()).lower() in reserved_dirs
        or (dest_dir_abs / cand).exists()
    ):
        cand = f"{note_stem} ({idx})_assets"
        idx += 1
    reserved_dirs.add(str((dest_dir_abs / cand).resolve()).lower())
    return cand


def _unique_dest_file(target_dir: Path, filename: str, reserved: set[str] | None = None) -> Path:
    """返回不冲突的目标路径；reserved 为同批次已占用的路径集合（小写绝对路径）。"""
    def is_taken(p: Path) -> bool:
        return p.exists() or (reserved is not None and str(p.resolve()).lower() in reserved)

    cand = target_dir / filename
    if not is_taken(cand):
        return cand
    stem = cand.stem
    suffix = cand.suffix
    idx = 2
    while True:
        alt = target_dir / f"{stem} ({idx}){suffix}"
        if not is_taken(alt):
            return alt
        idx += 1


def _enrich_frontmatter(
    text: str,
    date_keys: list[str],
    *,
    source_tag: str,
    project: str,
    archived_date: str,
) -> tuple[str, list[str], list[str]]:
    """补齐 source/project/archived frontmatter；复杂 YAML 原样保留并给出警告。"""
    fm = parse_frontmatter(text, date_keys)
    nl = "\r\n" if "\r\n" in text else "\n"
    added: list[str] = []
    warnings: list[str] = []

    desired: list[tuple[str, str]] = [
        ("source", source_tag),
        ("project", project),
        ("archived", archived_date),
    ]

    if fm.status == "none":
        header_lines = ["---", *(f"{k}: {_yaml_scalar(v)}" for k, v in desired if v), "---", ""]
        added = [k for k, v in desired if v]
        return nl.join(header_lines) + text, added, warnings

    if fm.status in ("complex", "unclosed", "invalid"):
        warnings.append(f"原文件 frontmatter 状态为 {fm.status}，未自动改写，请人工补充 source/project/archived")
        return text, added, warnings

    # simple frontmatter：仅补充缺失字段，不覆盖已有值
    existing_keys_low = {k.lower() for k in fm.keys}
    to_insert = [f"{k}: {_yaml_scalar(v)}" for k, v in desired if v and k.lower() not in existing_keys_low]
    if not to_insert:
        return text, added, warnings
    added = [line.split(":", 1)[0] for line in to_insert]

    block = text[fm.start_offset : fm.end_offset]
    lines = block.splitlines(keepends=True)
    if len(lines) < 2:
        return text, [], warnings
    new_block = "".join(lines[:-1]) + "".join(item + nl for item in to_insert) + lines[-1]
    return new_block + text[fm.end_offset :], added, warnings


def _plan_and_rewrite_attachments(
    src_file: Path,
    text: str,
    dest_note_path: Path,
    date_keys: list[str],
    *,
    assets_dir_name: str | None = None,
    assets_parent_rel: str | None = None,
    source_root: Path | None = None,
) -> tuple[str, list[dict[str, str]], list[str]]:
    """识别引用的本地图片/附件，生成随迁计划并重写正文中的相对引用。

    仅迁移位于 source_root（默认 src_file.parent）之内的本地附件；指向目录外的
    `../outside.png` 或绝对路径一律不迁移、不移入回收站，只给出警告。
    """
    fm = parse_frontmatter(text, date_keys)
    body_start = fm.end_offset if fm.status in ("simple", "complex", "invalid") else 0
    if fm.status == "unclosed":
        return text, [], []

    masked = mask_code_regions(text, start_offset=body_start)
    ls = _build_line_starts(text)
    wiki_links, _ = _extract_wiki_links(masked, text, ls, body_start)
    md_links, _ = _extract_markdown_links(masked, text, ls, body_start)

    if not assets_dir_name:
        assets_dir_name = f"{dest_note_path.stem}_assets"
    replacements: list[tuple[int, int, str, str]] = []
    migrations: list[dict[str, str]] = []
    warnings: list[str] = []
    used_names: dict[str, str] = {}  # src_resolved_lower -> dest_filename
    source_root_resolved = (source_root or src_file.parent).resolve()

    for lk in wiki_links + md_links:
        if lk.kind not in ("md_image", "wiki_embed", "md_link", "md_ref"):
            continue
        raw_tp = lk.target_path.strip()
        if not raw_tp or is_external_target(raw_tp) or raw_tp.startswith("#"):
            continue

        # md_link 仅随迁明确存在的本地非 md 附件（避免误迁外部项目文档）
        src_asset: Path | None = None
        if is_absolute_local_path(raw_tp):
            src_asset = file_uri_or_abs_to_path(raw_tp)
        else:
            cand_rel = unquote(raw_tp.replace("\\", "/"))
            src_asset = (src_file.parent / cand_rel).resolve()

        if src_asset is None or not src_asset.is_file():
            continue
        # 库外/收件箱外的附件只警告，绝不复制也不进入回收站候选
        try:
            src_asset.resolve().relative_to(source_root_resolved)
        except ValueError:
            warnings.append(f"引用位于收件箱之外的本地文件，未随迁：{raw_tp}")
            continue
        if lk.kind == "md_link" and src_asset.suffix.lower() in (".md", ".markdown"):
            warnings.append(f"引用的 Markdown 文档未随迁，请确认：{raw_tp}")
            continue

        src_key = str(src_asset).lower()
        if src_key in used_names:
            asset_filename = used_names[src_key]
        else:
            base_name = src_asset.name
            existing_targets = set(used_names.values())
            if base_name in existing_targets:
                stem = src_asset.stem
                suf = src_asset.suffix
                i = 2
                while f"{stem} ({i}){suf}" in existing_targets:
                    i += 1
                asset_filename = f"{stem} ({i}){suf}"
            else:
                asset_filename = base_name
            used_names[src_key] = asset_filename
            migrations.append(
                {
                    "src_abs": str(src_asset),
                    "dest_rel_to_note_dir": f"{assets_dir_name}/{asset_filename}",
                    "dest_filename": asset_filename,
                    "assets_dir_name": assets_dir_name,
                }
            )

        if lk.kind in ("wiki", "wiki_embed"):
            # Obsidian wiki 链接使用库内相对路径（不带 ./ 前缀）
            rel_link = (
                f"{assets_parent_rel}/{assets_dir_name}/{asset_filename}"
                if assets_parent_rel
                else f"{assets_dir_name}/{asset_filename}"
            )
        else:
            rel_link = f"./{assets_dir_name}/{asset_filename}"
        if lk.anchor:
            rel_link += f"#{lk.anchor}"
        if lk.kind in ("md_image", "md_link", "md_ref") and " " in rel_link:
            left_angle = lk.start > 0 and text[lk.start - 1] == "<"
            right_angle = lk.end < len(text) and text[lk.end] == ">"
            if not (left_angle and right_angle):
                rel_link = f"<{rel_link}>"
        replacements.append((lk.start, lk.end, lk.raw_match, rel_link))

    if not replacements:
        return text, migrations, warnings

    # 逆序应用替换，跳过重叠区间
    new_text = text
    replacements.sort(key=lambda t: (t[0], t[1]), reverse=True)
    prev_start: int | None = None
    for s, e, old, new in replacements:
        if prev_start is not None and e > prev_start:
            continue
        if new_text[s:e] == old:
            new_text = new_text[:s] + new + new_text[e:]
            prev_start = s
    return new_text, migrations, warnings


def _powershell_executable() -> str:
    """优先使用 PowerShell 7（pwsh），未安装时回退到系统自带 Windows PowerShell。"""
    return shutil.which("pwsh") or shutil.which("powershell") or "powershell"


def _move_files_to_recycle_bin(paths: list[Path]) -> None:
    """用 PowerShell 将一批文件移入回收站（非永久删除）；大批量按批分块避免命令行超长。"""
    if not paths:
        return
    for offset in range(0, len(paths), 40):
        chunk = paths[offset : offset + 40]
        commands = ["Add-Type -AssemblyName Microsoft.VisualBasic", "$failed = $false"]
        for path in chunk:
            escaped = str(path.resolve()).replace("'", "''")
            commands.append(
                "try { [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
                f"'{escaped}', 'OnlyErrorDialogs', 'SendToRecycleBin') }} "
                "catch { [Console]::Error.WriteLine($_.Exception.Message); $failed = $true }"
            )
        commands.append("if ($failed) { exit 1 }")
        proc = subprocess.run(
            [_powershell_executable(), "-NoProfile", "-Command", "; ".join(commands)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise SafetyError(f"移至回收站失败: {proc.stderr.strip()}")


def _move_file_to_recycle_bin(path: Path) -> None:
    """单文件入口（保留兼容）：使用 Windows VB FileSystem 移入回收站。"""
    _move_files_to_recycle_bin([path])


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def run_intake(
    cfg: VaultConfig,
    source_path: Path,
    *,
    project: str | None = None,
    target_dir_rel: str | None = None,
    source_tag: str = "desktop",
    apply_changes: bool = False,
    move_to_trash: bool = False,
    recursive: bool = False,
    include_images: bool = False,
) -> dict[str, Any]:
    """扫描收件箱并预览/复制入库；默认只预览，不写入也不删原件。"""
    source = source_path.resolve()
    vault_root_resolved = cfg.vault_path.resolve()
    # 硬边界：来源不能位于库内（否则递归 intake 会把库内笔记重新导入，--move-to-trash 还会绕过备份）
    try:
        source.relative_to(vault_root_resolved)
    except ValueError:
        pass
    else:
        raise SafetyError(f"收件箱来源位于笔记库内，拒绝 intake：{source}")
    if project:
        project_key = project.strip().lower()
        if cfg.project_dirs and project_key not in cfg.project_dirs:
            raise ValueError(
                f"未知的项目分区：{project}（可用：{', '.join(sorted(cfg.project_dirs))}，"
                "可在 config.toml 的 [intake.project_dirs] 中配置）"
            )
        project = project_key
    files = _collect_source_files(source, recursive=recursive, include_images=include_images)
    # 递归收件箱若包含笔记库（source 是 vault 的祖先），跳过库内文件，避免把库内笔记当收件箱
    files = [
        f for f in files
        if not _is_within(f.resolve(), vault_root_resolved)
    ]
    archived_date = date.today().isoformat()

    # 笔记先规划，便于识别已被笔记引用的图片，避免 --include-images 重复入库
    files.sort(key=lambda p: (1 if _is_image_source(p) and not _is_note_source(p) else 0, str(p).lower()))

    if not files:
        return {
            "status": "empty",
            "source": str(source),
            "applied": False,
            "items": [],
        }

    # 校验显式目标目录也在库内且不是 .obsidian
    if target_dir_rel:
        clean_target_rel = norm_rel_path(target_dir_rel)
        ensure_rel_in_vault_writable(cfg.vault_path, clean_target_rel + "/_check.md")

    planned_items: list[dict[str, Any]] = []
    reserved_paths: set[str] = set()
    reserved_asset_dirs: set[str] = set()
    referenced_asset_paths: set[str] = set()
    for src_file in files:
        is_image_item = _is_image_source(src_file) and not _is_note_source(src_file)
        if is_image_item and str(src_file.resolve()).lower() in referenced_asset_paths:
            # 同一批笔记已引用该图片并随迁，不再为它单独生成一篇图片笔记
            continue

        if is_image_item:
            text, encoding, read_err = f"![{src_file.stem}](<{src_file.name}>)", "image", ""
        else:
            text, encoding, _has_bom, read_err = read_text_with_encoding(src_file)
        if read_err:
            planned_items.append(
                {
                    "src_abs": str(src_file),
                    "status": "skipped",
                    "reason": f"编码读取失败：{read_err}",
                }
            )
            continue

        chosen_proj = project.strip().lower() if project else _guess_project(src_file.name, text, cfg)
        if target_dir_rel:
            dest_dir_rel = norm_rel_path(target_dir_rel)
        else:
            dest_dir_rel = norm_rel_path(
                cfg.project_dirs.get(chosen_proj, cfg.intake_default_dir)
            )

        # 硬边界校验目标落点
        dest_dir_abs = ensure_rel_in_vault_writable(cfg.vault_path, f"{dest_dir_rel}/__probe__.md").parent
        out_name = src_file.name
        if src_file.suffix.lower() == ".txt":
            out_name = src_file.stem + ".md"
        elif is_image_item:
            out_name = src_file.stem + ".md"
        dest_note_abs = _unique_dest_file(dest_dir_abs, out_name, reserved=reserved_paths)
        reserved_paths.add(str(dest_note_abs.resolve()).lower())
        dest_note_rel = str(dest_note_abs.relative_to(cfg.vault_path.resolve())).replace("\\", "/")

        enriched_text, added_fields, fm_warnings = _enrich_frontmatter(
            text,
            cfg.date_keys,
            source_tag=source_tag,
            project=chosen_proj,
            archived_date=archived_date,
        )
        assets_dir_name = _unique_assets_dir_name(dest_dir_abs, dest_note_abs.stem, reserved_asset_dirs)
        final_text, migrations, asset_warnings = _plan_and_rewrite_attachments(
            src_file,
            enriched_text,
            dest_note_abs,
            cfg.date_keys,
            assets_dir_name=assets_dir_name,
            assets_parent_rel=dest_dir_rel,
            source_root=source if source.is_dir() else src_file.parent,
        )

        # 校验每一个拟写入附件的目标路径都在库内且不在 .obsidian
        asset_plans: list[dict[str, str]] = []
        for mig in migrations:
            dest_asset_rel = posixpath.join(dest_dir_rel, mig["dest_rel_to_note_dir"])
            dest_asset_abs = ensure_rel_in_vault_writable(cfg.vault_path, dest_asset_rel)
            referenced_asset_paths.add(str(Path(mig["src_abs"]).resolve()).lower())
            asset_plans.append(
                {
                    "src_abs": mig["src_abs"],
                    "dest_rel": dest_asset_rel,
                    "dest_abs": str(dest_asset_abs),
                }
            )

        item_record = {
            "src_abs": str(src_file),
            # 预览阶段不读取整份源文件做哈希（大文件预览保持秒开）；--apply 时再补算写入清单
            "src_sha256": None,
            "dest_rel": dest_note_rel,
            "dest_abs": str(dest_note_abs),
            "project": chosen_proj,
            "source_tag": source_tag,
            "archived": archived_date,
            "added_frontmatter_fields": added_fields,
            "assets": asset_plans,
            "warnings": fm_warnings + asset_warnings,
            "status": "planned",
            "_final_bytes": final_text.encode("utf-8"),
            "_encoding": encoding,
        }
        planned_items.append(item_record)

    if not apply_changes:
        public_items = [
            {k: v for k, v in it.items() if not k.startswith("_")}
            for it in planned_items
        ]
        return {
            "status": "preview",
            "source": str(source),
            "applied": False,
            "move_to_trash": False,
            "item_count": len(public_items),
            "items": public_items,
            "note": "默认仅预览，未写入笔记库；确认无误后请加 --apply 复制入库（不删原件）。",
        }

    # 执行复制入库（绝不默认删原件）；先写清单（write-ahead），失败时回滚已写入文件
    stamp = now_stamp()
    cfg.logs_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = cfg.logs_dir / f"intake-{stamp}.json"
    trash_candidates: list[Path] = []
    public_items: list[dict[str, Any]] = []
    created_files: list[Path] = []
    source_root = source if source.is_dir() else source.parent
    result: dict[str, Any] = {
        "status": "applying",
        "intake_id": stamp,
        "created_at": now_iso(),
        "vault_path": str(cfg.vault_path),
        "source": str(source),
        "applied": False,
        "move_to_trash": False,
        "trashed_files": [],
        "item_count": len([it for it in planned_items if it.get("status") == "planned"]),
        "manifest_path": str(manifest_path),
        "items": [
            {k: v for k, v in it.items() if not k.startswith("_")}
            for it in planned_items
        ],
    }
    atomic_write_json(manifest_path, result)

    try:
        for it in planned_items:
            if it.get("status") != "planned":
                public_items.append(it)
                continue

            dest_note_abs = ensure_rel_in_vault_writable(cfg.vault_path, it["dest_rel"])
            final_bytes: bytes = it["_final_bytes"]
            # 计划阶段已为同批文件分配唯一占位路径；apply 时若目标位置出现外部并发同名文件，
            # 直接拒绝整项（不能只改文件名，否则正文里的附件引用会指向错误目录）
            if dest_note_abs.exists():
                raise SafetyError(
                    f"目标笔记在生成计划后已出现同名文件：{it['dest_rel']}，请重新运行 intake 生成最新计划"
                )

            # 1) 先复制随迁附件并校验哈希
            copied_assets: list[dict[str, str]] = []
            for ap in it["assets"]:
                src_a = Path(ap["src_abs"]).resolve()
                if not _is_within(src_a, source_root):
                    raise SafetyError(f"随迁附件位于收件箱之外，已拒绝：{src_a}")
                dst_a = ensure_rel_in_vault_writable(cfg.vault_path, ap["dest_rel"])
                if dst_a.exists():
                    raise SafetyError(
                        f"目标附件在生成计划后已出现同名文件：{ap['dest_rel']}，请重新运行 intake 生成最新计划"
                    )
                dst_a.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_a, dst_a)
                created_files.append(dst_a)
                h_src = sha256_file(src_a)
                h_dst = sha256_file(dst_a)
                if h_src != h_dst:
                    raise SafetyError(f"随迁附件哈希校验失败: {src_a} -> {dst_a}")
                copied_assets.append({**ap, "sha256": h_dst})

            # 2) 原子写入目标笔记
            atomic_write_bytes(dest_note_abs, final_bytes)
            created_files.append(dest_note_abs)
            if sha256_file(dest_note_abs) != sha256_bytes(final_bytes):
                raise SafetyError(f"入库笔记校验失败: {dest_note_abs}")

            it["status"] = "imported"
            it["src_sha256"] = sha256_file(Path(it["src_abs"]))
            it["dest_sha256"] = sha256_bytes(final_bytes)
            it["assets"] = copied_assets
            public_items.append({k: v for k, v in it.items() if not k.startswith("_")})

            # 3) 仅用户显式要求 --move-to-trash 时才把原件移到 Windows 回收站；
            #    等整批复制全部成功后再统一移入，避免中途失败时原件已被移走
            if move_to_trash:
                src_note = Path(it["src_abs"]).resolve()
                if _is_within(src_note, source_root):
                    trash_candidates.append(src_note)
                for ap in copied_assets:
                    sp = Path(ap["src_abs"]).resolve()
                    if sp.is_file() and _is_within(sp, source_root):
                        trash_candidates.append(sp)
    except Exception:
        # 回滚本次已写入的文件，避免半成品残留在库中
        for created in reversed(created_files):
            try:
                if created.is_file():
                    created.unlink()
            except OSError:
                pass
        try:
            result["status"] = "failed"
            result["items"] = [{k: v for k, v in it.items() if not k.startswith("_")} for it in planned_items]
            atomic_write_json(manifest_path, result)
        except OSError:
            pass
        raise

    trashed: list[str] = []
    if move_to_trash and trash_candidates:
        # 先将待回收清单写入 manifest，再执行回收，避免回收后 manifest 写失败导致无记录
        result["status"] = "trashed_pending"
        result["trashed_files"] = [str(p) for p in trash_candidates]
        atomic_write_json(manifest_path, result)
        unique_candidates = list(dict.fromkeys(p.resolve() for p in trash_candidates))
        _move_files_to_recycle_bin(unique_candidates)
        trashed = [str(p) for p in trash_candidates]

    result = {
        "status": "imported",
        "intake_id": stamp,
        "created_at": result["created_at"],
        "vault_path": str(cfg.vault_path),
        "source": str(source),
        "applied": True,
        "move_to_trash": move_to_trash,
        "trashed_files": trashed,
        "item_count": len(public_items),
        "manifest_path": str(manifest_path),
        "items": public_items,
    }
    atomic_write_json(manifest_path, result)
    append_log(
        cfg,
        {
            "event": "intake",
            "status": "ok",
            "intake_id": stamp,
            "item_count": len(public_items),
            "move_to_trash": move_to_trash,
            "manifest_path": str(manifest_path),
        },
    )
    return result
