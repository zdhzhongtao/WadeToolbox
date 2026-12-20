"""CLI entry point for WadeCliHub (`wadehub`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .config import get_hub_paths
from .launch import launch_hub
from .scaffold import run_scaffold_cli


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wadehub",
        description="Wade 统一 CLI 可视化控制台（零依赖本地回环服务）",
    )
    parser.add_argument("--version", action="version", version=f"wadehub {__version__}")
    parser.add_argument("--root", help="覆盖自动发现根目录（默认为 cli/tools/）")
    parser.add_argument("--port", type=int, help="覆盖监听端口（默认 8765，冲突顺延 8766-8775）")
    parser.add_argument("--no-open", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--background", action="store_true", help="由 wadehub.cmd 触发无黑窗启动")
    parser.add_argument("--probe", action="store_true", help="启动时对每个工具执行 --help 健康探测")

    sub = parser.add_subparsers(dest="subcommand")
    p_scaf = sub.add_parser("scaffold", help="通过 build_parser() 子进程自省生成或增量合并 web_manifest.json")
    p_scaf.add_argument("tool", help="工具目录名（相对于 --root）或绝对路径")
    p_scaf.add_argument("--out", help="输出清单路径（默认 <tool>/web_manifest.json）")
    p_scaf.add_argument("--apply", action="store_true", help="对已有清单执行增量合并并写盘")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    discovery_root = Path(args.root).resolve() if args.root else None
    paths = get_hub_paths(discovery_root=discovery_root)

    if args.subcommand == "scaffold":
        return run_scaffold_cli(
            tool_target=args.tool,
            discovery_root=paths.discovery_root,
            out_path=Path(args.out) if args.out else None,
            apply_write=bool(args.apply),
        )

    return launch_hub(
        paths=paths,
        port_override=args.port,
        no_open=bool(args.no_open),
        probe_cli_help=bool(args.probe),
    )


if __name__ == "__main__":
    raise SystemExit(main())
