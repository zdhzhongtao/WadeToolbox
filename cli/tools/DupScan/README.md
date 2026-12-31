# DupScan（重复文件扫描）

Python 3.11+ 标准库零依赖、跨平台、**全程只读**的重复文件扫描 CLI（大小分组 + SHA-256 分块哈希）。不提供删除/移动/清理命令。

## 边界与数据路径
- 对被扫描路径严格只读；符号链接一律跳过（防重复计数）。
- 默认报告目录：`%LOCALAPPDATA%\DupScan\reports`（Linux：`$XDG_DATA_HOME/DupScan/reports`；macOS：`~/Library/Application Support/DupScan/reports`），可用 `DUPSCAN_DATA_DIR` 或 `--out-dir` 覆盖。

## 结构与入口
- `dupscan.cmd`（Windows）/ `PYTHONPATH=src python -m dupscan`（跨平台）；清单：`web_manifest.json`。
- 模块：`src/dupscan/{cli.py, scanner.py, report.py, paths.py}`。

## 命令与参数
```powershell
cli\tools\DupScan\dupscan.cmd scan <root> [--no-recursive] [--exclude <dir>] [--ext <.txt>] [--min-size 1] [--json]
cli\tools\DupScan\dupscan.cmd report <root> [同 scan 参数] [--out-dir <dir>]
```
- `report` 产物：`findings.json` + 单文件离线 `dupscan-report.html`（无外联，深浅自适应）。
- JSON 关键字段：`summary.{scanned_files, candidate_files, duplicate_groups, duplicate_files, wasted_bytes, skipped_empty, skipped_symlinks, skipped_excluded, skipped_unreadable}`、`groups[].{digest, size, file_count, wasted_bytes, files[].{path, abs_path, size, mtime_ns}}`。

## 测试
```powershell
python -m unittest discover -s cli/tools/DupScan/tests -v
```
