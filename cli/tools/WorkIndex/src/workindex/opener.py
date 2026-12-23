"""Open search results via MdViewer, Obsidian URI, or system default handler."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import subprocess
from urllib.parse import quote

from .config import Config, default_mdviewer_path
from .ocr import OCR_IMAGE_EXTS, discover_snapview_exe
from .search import load_last_results


class OpenerError(Exception):
    """Raised when a search result cannot be opened safely."""


@dataclass(slots=True)
class OpenOutcome:
    rank: int
    mode: str  # "mdviewer" | "obsidian" | "default" | "default_fallback"
    target: str
    path: str
    message: str


def resolve_mdviewer(cfg: Config) -> str | None:
    if cfg.mdviewer_path:
        candidate = Path(cfg.mdviewer_path)
        if candidate.is_file():
            return str(candidate)

    detected = default_mdviewer_path()
    if detected:
        return detected

    for name in ("MdViewer.exe", "mdviewer"):
        found = shutil.which(name)
        if found:
            return found
    return None


def build_obsidian_uri(abs_path: str, vault_root: Path, vault_name: str) -> str:
    resolved_file = Path(abs_path).resolve()
    resolved_vault = vault_root.resolve()
    try:
        rel = resolved_file.relative_to(resolved_vault)
    except ValueError as exc:
        raise OpenerError(
            f"该文件不在 Obsidian 库（{resolved_vault}）内，无法使用 --obsidian 打开：{resolved_file}"
        ) from exc

    rel_posix = rel.as_posix()
    encoded_vault = quote(vault_name, safe="")
    encoded_file = quote(rel_posix, safe="/")
    return f"obsidian://open?vault={encoded_vault}&file={encoded_file}"


def _launch_with_default(target: str) -> None:
    if hasattr(os, "startfile"):
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        raise OpenerError(f"当前平台不支持系统默认打开：{target}")


def _launch_mdviewer(exe_path: str, file_path: str) -> None:
    subprocess.Popen(
        [exe_path, file_path],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def open_search_result(
    cfg: Config,
    rank: int,
    *,
    obsidian: bool = False,
    use_default: bool = False,
    reveal: bool = False,
    last_path: Path | None = None,
) -> OpenOutcome:
    if sum(bool(flag) for flag in (obsidian, use_default, reveal)) > 1:
        raise OpenerError("--obsidian、--default 与 --reveal 不能同时使用。")

    data = load_last_results(last_path)
    results = data.get("results")
    if not isinstance(results, list) or not results:
        raise OpenerError("上次搜索结果为空，请先运行 `wi search <关键词>`。")

    if rank < 1 or rank > len(results):
        raise OpenerError(f"序号超出范围：{rank}（有效范围 1..{len(results)}）。")

    item = results[rank - 1]
    if not isinstance(item, dict):
        raise OpenerError("last.json 格式无效，请重新运行 `wi search`。")

    abs_path = str(item.get("abs_path") or "")
    rel_path = str(item.get("path") or abs_path)
    if not abs_path:
        raise OpenerError("结果记录缺少文件路径，请重新运行 `wi search`。")

    if item.get("stale"):
        raise OpenerError(
            f"索引已过期（{rel_path}），请先运行 `wi index` 并重新搜索后再打开。"
        )

    # 不信任 last.json 中的绝对路径：--default / MdViewer 分支也要求文件仍位于索引根目录内。
    # 优先使用 last.json 记录的 root（即产生该结果时的索引根，兼容 `wi index --root`）。
    indexed_root = str(data.get("root") or "").strip() or cfg.root
    try:
        root_path = Path(indexed_root).resolve()
        resolved_abs = Path(abs_path).resolve()
        resolved_abs.relative_to(root_path)
    except ValueError as exc:
        raise OpenerError(
            f"结果路径不在索引根目录内（{indexed_root}），已拒绝打开：{abs_path}"
        ) from exc
    except OSError as exc:
        raise OpenerError(f"无法解析文件路径（{abs_path}）：{exc}") from exc

    expected_size = item.get("size")
    expected_mtime = item.get("mtime_ns")
    try:
        st = os.lstat(abs_path)
    except FileNotFoundError as exc:
        raise OpenerError(
            f"索引已过期：文件已不存在（{abs_path}），请先运行 `wi index` 并重新搜索。"
        ) from exc
    except OSError as exc:
        raise OpenerError(f"无法访问文件（{abs_path}）：{exc.strerror or exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise OpenerError(f"拒绝打开符号链接：{abs_path}")

    if expected_size is not None and st.st_size != int(expected_size):
        raise OpenerError(
            f"索引已过期：文件大小已变更（{rel_path}），请先运行 `wi index` 并重新搜索后再打开。"
        )
    if expected_mtime is not None and st.st_mtime_ns != int(expected_mtime):
        raise OpenerError(
            f"索引已过期：文件修改时间已变更（{rel_path}），请先运行 `wi index` 并重新搜索后再打开。"
        )

    if obsidian:
        vault_root = cfg.resolved_vault_path()
        # 若索引根被 --root 覆盖，按实际索引根重算默认库路径
        if not cfg.obsidian_vault_path and indexed_root:
            vault_root = Path(indexed_root) / Path(*cfg.normalized_vault_prefix().split("/"))
        uri = build_obsidian_uri(abs_path, vault_root, cfg.obsidian_vault_name)
        _launch_with_default(uri)
        return OpenOutcome(
            rank=rank,
            mode="obsidian",
            target=uri,
            path=abs_path,
            message=f"已通过 Obsidian 打开 #{rank}: {abs_path}\n  URI: {uri}",
        )

    if reveal:
        subprocess.Popen(
            ["explorer.exe", f"/select,{abs_path}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
        return OpenOutcome(
            rank=rank,
            mode="reveal",
            target="explorer.exe",
            path=abs_path,
            message=f"已在资源管理器中定位 #{rank}: {abs_path}",
        )

    if use_default:
        _launch_with_default(abs_path)
        return OpenOutcome(
            rank=rank,
            mode="default",
            target=abs_path,
            path=abs_path,
            message=f"已通过系统默认程序打开 #{rank}: {abs_path}",
        )

    # 图片命中优先用 SnapView 打开，找不到时回退系统默认程序
    if Path(abs_path).suffix.lower() in OCR_IMAGE_EXTS:
        snapview_exe, _ = discover_snapview_exe(cfg.ocr_snapview_path)
        if snapview_exe is not None and snapview_exe.is_file():
            _launch_mdviewer(str(snapview_exe), abs_path)
            return OpenOutcome(
                rank=rank,
                mode="snapview",
                target=str(snapview_exe),
                path=abs_path,
                message=f"已通过 SnapView 打开 #{rank}: {abs_path}",
            )
        _launch_with_default(abs_path)
        return OpenOutcome(
            rank=rank,
            mode="default_fallback",
            target=abs_path,
            path=abs_path,
            message=f"未检测到 SnapView，已回退为系统默认程序打开 #{rank}: {abs_path}",
        )

    mdviewer_exe = resolve_mdviewer(cfg)
    if mdviewer_exe:
        _launch_mdviewer(mdviewer_exe, abs_path)
        return OpenOutcome(
            rank=rank,
            mode="mdviewer",
            target=mdviewer_exe,
            path=abs_path,
            message=f"已通过 MdViewer 打开 #{rank}: {abs_path}",
        )

    _launch_with_default(abs_path)
    return OpenOutcome(
        rank=rank,
        mode="default_fallback",
        target=abs_path,
        path=abs_path,
        message=f"未检测到 MdViewer，已回退为系统默认程序打开 #{rank}: {abs_path}",
    )
