# DupScan（`dupscan`）

零第三方依赖的本地重复文件扫描命令行工具：先按字节大小分组（大小不同的文件不可能重复），再只对大小相同的候选用 **SHA-256** 分块哈希比对，输出重复文件分组、每份文件路径与可节省空间，并可生成单文件离线 HTML 报告。Python 标准库实现，跨 Windows / Linux / macOS。

与现有 CLI 工具互补：`WorkIndex` 负责全文检索，`VaultJanitor` 负责笔记库卫生，DupScan 负责磁盘上的重复文件盘点；**全程只读，不提供删除、移动或清理命令**，去重动作交由用户在报告之外自行决定。

## 安全与目录红线

- **扫描目录零污染**：对被扫描路径全程只读——文件仅以二进制方式打开做哈希，绝不删除、移动、重命名或改写任何文件。
- **报告输出目录**：默认本机用户数据目录下的 `reports/`（Windows：`%LOCALAPPDATA%\DupScan\reports`；Linux：`$XDG_DATA_HOME/DupScan/reports` 或 `~/.local/share/DupScan/reports`；macOS：`~/Library/Application Support/DupScan/reports`）；也可用 `--out-dir` 指定。
- **离线运行**：不发起任何网络请求，不读取账号或凭据；哈希仅用于本地文件比对。
- 可用环境变量 `DUPSCAN_DATA_DIR` 覆盖数据目录（用于隔离测试与 CI）。

## 工程结构

```text
cli/tools/DupScan/
├─ dupscan.cmd                   Windows 入口（自动注入 src 到 PYTHONPATH）
├─ pyproject.toml                包元数据（零第三方依赖）
├─ web_manifest.json             CLI 框架工具清单（命令、参数、产物、分组）
├─ src/dupscan/
│  ├─ __init__.py / __main__.py  包入口（python -m dupscan）
│  ├─ cli.py                     参数解析与子命令分发
│  ├─ scanner.py                 大小分组、候选哈希、重复组归并（只读）
│  ├─ report.py                  JSON findings、离线 HTML 报告、原子写盘
│  └─ paths.py                   跨平台本地数据目录解析
├─ tests/                       单元测试（扫描归并、过滤、符号链接、报告与 CLI）
└─ README.md
```

## 快速开始

```powershell
# Windows 入口
cli\tools\DupScan\dupscan.cmd scan C:\Users\you\Downloads

# 跨平台直接调用（Python 3.11+）
PYTHONPATH=src python -m dupscan scan /home/you/Downloads

# 生成离线报告（findings.json + dupscan-report.html）
PYTHONPATH=src python -m dupscan report /home/you/Downloads --out-dir ./dup-report

# JSON 输出，便于脚本接管
PYTHONPATH=src python -m dupscan scan /home/you/Downloads --json
```

如需在任意目录直接输入 `dupscan`，可将本工具目录加入 `PATH`，或执行 `pip install -e cli/tools/DupScan`。

## 命令与参数

### `scan` — 只读扫描重复文件

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `root`（位置参数） | path | 待扫描目录（也支持单个文件） |
| `--no-recursive` | flag | 仅扫描顶层目录，不递归子目录 |
| `--exclude <目录名>` | option（可重复） | 排除指定目录名，作用于任意层级子目录 |
| `--ext <扩展名>` | option（可重复） | 仅保留指定扩展名（如 `.txt`、`.png`） |
| `--min-size <字节>` | int | 纳入比对的最小文件大小，默认 `1`；空文件自动跳过并计入 `skipped_empty` |
| `--json` | flag | 以 JSON 输出完整结果（默认输出终端摘要） |

### `report` — 生成重复文件报告

参数与 `scan` 相同，另加：

| 参数 | 类型 | 说明 |
| --- | --- | --- |
| `--out-dir <目录>` | option | 报告输出目录；省略时使用默认本地数据目录 `reports/` |

产物：

- `findings.json`：结构化结果（元信息、汇总统计、重复组与文件清单）；
- `dupscan-report.html`：单文件离线报告，内联样式、深浅色自适应，无外部资源请求。

## 输出字段（JSON 摘要）

- `summary.scanned_files`：纳入比对的文件数；
- `summary.candidate_files`：大小存在碰撞、进入哈希阶段的文件数；
- `summary.duplicate_groups` / `summary.duplicate_files`：重复组数与重复文件总数；
- `summary.wasted_bytes`：保留每组一份副本时可节省的字节数；
- `summary.skipped_empty` / `skipped_symlinks` / `skipped_excluded` / `skipped_unreadable`：各类跳过计数；
- `groups[]`：`digest`（SHA-256）、`size`、`file_count`、`wasted_bytes`、`files[]`（`path` 相对路径、`abs_path`、`size`、`mtime_ns`）。

## 测试

```bash
cd cli/tools/DupScan
python -m unittest discover -s tests -v
```

测试全部写入临时目录；符号链接用例在不支持符号链接的平台自动跳过。

## 依赖与兼容性

- Python 3.11 及以上；仅使用标准库（`argparse`、`hashlib`、`json`、`pathlib`、`dataclasses`、`html`、`tempfile`、`os`、`sys`、`datetime`）。
- 路径处理基于 `pathlib`，不依赖 Windows 专属 API；符号链接一律跳过，避免跨链接重复计数。
- 不使用数据库、网络请求或第三方包，因此无安装期原生编译步骤。
