# WadeToolbox

Wade 个人本地效率工具箱（统一单 Git 仓库管理，按技术栈分区、各工具独立目录）：零配置、默认不联网、MIT License。

## 目录架构

- `src/<Tool>/`：.NET 10 + WPF 本地桌面工具（9 个），统一挂入 `WadeToolbox.slnx` 与 `build-to-desktop.ps1`
- `cli/<Tool>/`：Python 3.13 零第三方依赖命令行工具（3 个，后续新 CLI 工具均落此处）
- `web/`：Vite + 原生 TypeScript 纯前端工具箱（34 工具）

> **独立维护原则**：每个工具目录完全自包含（自带源码、单测、`README.md` 与运行入口）。后续优化单个工具时，**直接进入对应工具子目录即可独立开发、运行与测试**，无需操作整个仓库。

## 工具总览

### 1. Windows 桌面工具（`src/` · .NET 10 + WPF）

| 工具 | 目录 | 形态 |
| --- | --- | --- |
| 上班鼓励器 | [src/WorkEnc](src/WorkEnc/README.md) | WPF |
| 表格比对器 | [src/TableDiff](src/TableDiff/README.md) | WPF |
| 表格拆合器 | [src/SheetSplitter](src/SheetSplitter/README.md) | WPF |
| 财务小算盘 | [src/MoneyCalc](src/MoneyCalc/README.md) | WPF |
| Markdown 阅读器 | [src/MdViewer](src/MdViewer/README.md) | WPF + WebView2 |
| 项目工作区启动台 | [src/WorkspaceLauncher](src/WorkspaceLauncher/README.md) | WPF |
| 技术交付文档工厂 | [src/DocForge](src/DocForge/README.md) | WPF + CLI + WebView2 |
| 本地大数据表 SQL 快查器 | [src/DuckLens](src/DuckLens/README.md) | WPF + DuckDB |
| AI CLI 快切面板 | [src/AiCliConsoleTray](src/AiCliConsoleTray/README.md) | WPF + 托盘（调用 `cli/AiCliConsole`） |

### 2. 本地命令行工具（`cli/` · Python 3.13 零依赖）

| 工具 | 目录 | 入口命令 | 说明 |
| --- | --- | --- | --- |
| AI CLI 控制台 | [cli/AiCliConsole](cli/AiCliConsole/README.md) | `aicli.cmd` | 统一管理 Claude Code / Codex / Kimi 模型预设、DPAPI 密钥、护栏与 token 用量 |
| Obsidian 笔记库管家 | [cli/VaultJanitor](cli/VaultJanitor/README.md) | `vault-janitor.cmd` | PersonalNote 只读体检、离线报告、可回滚修复与收件箱归档入库 |
| 工作目录全局检索 | [cli/WorkIndex](cli/WorkIndex/README.md) | `wi.cmd` | C:\1A.Work 与 PersonalNote SQLite FTS5 全文秒搜，直达 MdViewer / Obsidian |

### 3. 纯前端离线工具箱（`web/` · Vite + TS）

| 工具 | 目录 | 形态 |
| --- | --- | --- |
| WadeToolbox Web | [web](web/README.md) | Vite + TS（34 工具） |

## 约束

- **WPF 工具（`src/`）**：独立目录，禁跨工具 `ProjectReference`；纯逻辑放 `<Tool>.Core/`（禁引 WPF），关闭 `ImplicitUsings`/`Nullable`，自带 `.Tests/`；运行数据写 `%APPDATA%\<产品名>\`（配置/历史 `.tmp` → `.bak` 原子写，日志 `app.log` 轮转，不入库）；导出 CSV 用 UTF-8 BOM；必支持深浅色。
- **Python CLI 工具（`cli/`）**：独立目录，纯 Python 3.13 标准库零第三方依赖；自带 `pyproject.toml`、`<cmd>.cmd` 入口（相对 `%~dp0` 定位，支持随时加入 `PATH`）、`src/`、`tests/` 与 `README.md`；配置与缓存写 `%APPDATA%` / `%LOCALAPPDATA%`，不污染仓库与业务目录。
- **版本管理**：统一由本仓库 Git 管理；版本号仅写 `.csproj` `<Version>` / `pyproject.toml` 与 git tag（`<Tool>-v<版本>`），文档不写版本/变更日志。

## 常用命令

```powershell
# WPF 桌面工具：全量编译与测试 / 打包到桌面
dotnet build WadeToolbox.slnx -c Release
dotnet test WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1

# 单独维护某一个 WPF 工具（直接进入其目录即可）
dotnet test src/WorkspaceLauncher/WorkspaceLauncher.Tests/WorkspaceLauncher.Tests.csproj -c Release
dotnet test src/AiCliConsoleTray/AiCliConsoleTray.Tests/AiCliConsoleTray.Tests.csproj -c Release

# 单独维护某一个 Python CLI 工具（直接进入对应 cli/<Tool> 目录即可）
python -m unittest discover -s cli/AiCliConsole/tests -v
python -m unittest discover -s cli/VaultJanitor/tests -v
python -m unittest discover -s cli/WorkIndex/tests -v

# MdViewer 前端页测 & Web 工具箱校验
npm test --prefix src/MdViewer/PageTests
npm run typecheck --prefix web
npm run check --prefix web
```
