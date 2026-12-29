"""Command-line interface for DupScan (argparse, stdlib only)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .paths import get_reports_dir
from .report import build_report, human_size, write_reports
from .scanner import ScanResult, scan


def _add_root_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("root", help="待扫描目录（或单个文件）")
    parser.add_argument("--no-recursive", action="store_true", help="仅扫描顶层目录，不递归子目录")
    parser.add_argument("--exclude", action="append", default=[], help="排除目录名（可多次指定）")
    parser.add_argument("--ext", action="append", default=[], help="仅保留指定扩展名（可多次，如 .txt .png）")
    parser.add_argument("--min-size", type=int, default=1, help="纳入比对的最小文件字节数（默认 1）")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dupscan",
        description="只读重复文件扫描器：先按大小分组，再用 SHA-256 哈希比对（Python 标准库零依赖）。",
    )
    parser.add_argument("--version", action="version", version=f"dupscan {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_scan = subparsers.add_parser("scan", help="只读扫描并输出重复文件分组")
    _add_root_options(p_scan)

    p_report = subparsers.add_parser("report", help="生成离线 HTML 报告与 findings.json")
    _add_root_options(p_report)
    p_report.add_argument("--out-dir", help="报告输出目录（默认本地数据目录 reports/）")

    return parser


def _print_summary(result: ScanResult, report: dict) -> None:
    summary = report["summary"]
    print(f"扫描目录: {result.root}")
    print(
        f"扫描文件 {summary['scanned_files']} · 候选 {summary['candidate_files']} · "
        f"重复分组 {summary['duplicate_groups']} · 重复文件 {summary['duplicate_files']} · "
        f"可节省 {human_size(summary['wasted_bytes'])}"
    )
    for index, group in enumerate(report["groups"], start=1):
        print(
            f"  {index}. {group['file_count']} 份 · {human_size(group['size'])} · "
            f"可节省 {human_size(group['wasted_bytes'])}"
        )
        for record in group["files"]:
            print(f"      - {record['path']}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser()
    if not root.exists():
        print(f"dupscan: 路径不存在: {root}", file=sys.stderr)
        return 2

    result = scan(
        root,
        recursive=not args.no_recursive,
        exclude=args.exclude,
        extensions=args.ext,
        min_size=args.min_size,
    )
    report = build_report(result)

    if args.command == "scan":
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            _print_summary(result, report)
        return 0

    out_dir = Path(args.out_dir).expanduser() if args.out_dir else get_reports_dir()
    artifacts = write_reports(out_dir, report)

    if args.json:
        print(
            json.dumps(
                {"status": "ok", "summary": report["summary"], "artifacts": artifacts},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _print_summary(result, report)
        print(f"报告已生成: {artifacts['html']}")
        print(f"JSON 结果: {artifacts['json']}")
    return 0
