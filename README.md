# WadeToolbox

Wade 个人本地效率工具箱（统一单 Git 仓库管理，按技术栈分区、各工具独立目录）：零配置、默认不联网、MIT License。

> **ChanlunScanner 当前进度（2026-12-31 命令核验）**：对照“每日买卖点/模拟盘选优/每日数据/性能/管理后台/个股策略推荐/5m 与聚合/入库导出/定时推送”九项目标，整体约 **60%**：日K 10,586,065 行（5,596 只，2022-06-08~2026-12-30）、模拟盘逐日状态机与 15 张业务表、4,823 只全市场流式回放（约 316s）、Web 后台与外部 cron 17:30 实跑均已落地并通过 418 个测试；主要缺口为 Wind 5m 分钟数据与每日增量自动抓取、主流策略接入生产模拟盘、个股适配推荐、日志/配置全入库与业务库全表导出、精确停牌/退市/公司事件。完整九项矩阵、表结构、每日链路、部署迁移与下一步批次见 [`cli/tools/ChanlunScanner/docs/DEV_STATUS.md`](cli/tools/ChanlunScanner/docs/DEV_STATUS.md) §0；历史批次报告见 `docs/strategy-backtest/DELIVERY_STATUS_20261231.md`。

## 目录架构

- `desktop/<Tool>/`：.NET 10 + WPF 本地桌面工具（11 个），统一挂入 `WadeToolbox.slnx` 与 `build-to-desktop.ps1`
- `cli/`：Python 3.13 零第三方依赖 CLI 统一框架（本地回环 Web 控制台）；其 `tools/<Tool>/` 为各独立命令行工具（5 个，后续新 CLI 工具均落此处，每个工具目录自带 `web_manifest.json`）
- `web/`：Vite + TypeScript 纯前端站点集合（每个站点一个独立目录，自带 `package.json` / 构建脚本 / `README.md`；当前 2 个：`web/toolbox/`、`web/knowviz/`）

> **独立维护原则**：每个工具目录完全自包含（自带源码、单测、`README.md` 与运行入口）。后续优化单个工具时，**直接进入对应工具子目录即可独立开发、运行与测试**，无需操作整个仓库。

## 工具总览

### 1. Windows 桌面工具（`desktop/` · .NET 10 + WPF）

| 工具 | 目录 | 形态 |
| --- | --- | --- |
| 上班鼓励器 | [desktop/WorkEnc](desktop/WorkEnc/README.md) | WPF |
| 表格比对器 | [desktop/TableDiff](desktop/TableDiff/README.md) | WPF |
| 表格拆合器 | [desktop/SheetSplitter](desktop/SheetSplitter/README.md) | WPF |
| 财务小算盘 | [desktop/MoneyCalc](desktop/MoneyCalc/README.md) | WPF |
| Markdown 阅读器 | [desktop/MdViewer](desktop/MdViewer/README.md) | WPF + WebView2 |
| 项目工作区启动台 | [desktop/WorkspaceLauncher](desktop/WorkspaceLauncher/README.md) | WPF |
| 技术交付文档工厂 | [desktop/DocForge](desktop/DocForge/README.md) | WPF + CLI + WebView2 |
| 本地大数据表 SQL 快查器 | [desktop/DuckLens](desktop/DuckLens/README.md) | WPF + DuckDB |
| AI CLI 快切面板 | [desktop/AiCliConsoleTray](desktop/AiCliConsoleTray/README.md) | WPF + 托盘（调用 `cli/tools/AiCliConsole`） |
| Edge 图标融合 | [desktop/EdgeIconFusion](desktop/EdgeIconFusion/README.md) | WPF + SkiaSharp/Svg.Skia（任意图标 → Edge Profile.ico） |
| .NET 反编译与差异工作台 | [desktop/NetPeek](desktop/NetPeek/README.md) | WPF + CLI + SQLite FTS5 |

### 2. 本地 CLI 框架与工具（`cli/` · Python 3.13 零依赖）

| 工具 | 目录 | 入口命令 | 说明 |
| --- | --- | --- | --- |
| 统一 CLI 可视化控制台（框架） | [WadeCliHub](cli/README.md) | `cli/wadehub.cmd` | 本地回环 Web 控制台，统一编排 `tools/` 下所有 Python CLI（CLI 业务代码零改动） |
| AI CLI 控制台 | [cli/tools/AiCliConsole](cli/tools/AiCliConsole/README.md) | `aicli.cmd` | 统一管理 Claude Code / Codex / Kimi 模型预设、DPAPI 密钥、护栏与 token 用量 |
| Obsidian 笔记库管家 | [cli/tools/VaultJanitor](cli/tools/VaultJanitor/README.md) | `vault-janitor.cmd` | PersonalNote 只读体检、离线报告、可回滚修复与收件箱归档入库 |
| 工作目录全局检索 | [cli/tools/WorkIndex](cli/tools/WorkIndex/README.md) | `wi.cmd` | C:\1A.Work 与 PersonalNote SQLite FTS5 全文秒搜，直达 MdViewer / Obsidian |
| 重复文件扫描 | [cli/tools/DupScan](cli/tools/DupScan/README.md) | `dupscan.cmd` | 只读按大小分组 + SHA-256 哈希盘点重复文件，输出分组与可节省空间，生成离线 HTML 报告 |
| 缠论买卖点扫描 | [cli/tools/ChanlunScanner](cli/tools/ChanlunScanner/README.md) | `chanlunascan.cmd` | 缠论结构识别一二类买卖点技术分析候选扫描，输出日报与历史台账；非投资建议，不提供下单通道 |

### 3. 纯前端站点（`web/<site>/` · Vite + TS）

| 站点 | 目录 | 形态 |
| --- | --- | --- |
| WadeToolbox Web（开发者工具箱） | [web/toolbox](web/toolbox/README.md) | Vite + TS（34 工具） |
| KnowViz 知识可视化（交互式知识点） | [web/knowviz](web/knowviz/README.md) | Vite + React + TS SPA + PWA（HashRouter） |

> 新增站点：在 `web/` 下新建 `<Site>/` 独立目录（自带 `package.json`、`src/`、`README.md`），互不依赖。

## 约束

- **WPF 工具（`desktop/`）**：独立目录，禁跨工具 `ProjectReference`；纯逻辑放 `<Tool>.Core/`（禁引 WPF），关闭 `ImplicitUsings`/`Nullable`，自带 `.Tests/`；运行数据写 `%APPDATA%\<产品名>\`（配置/历史 `.tmp` → `.bak` 原子写，日志 `app.log` 轮转，不入库）；导出 CSV 用 UTF-8 BOM；必支持深浅色。
- **Python CLI 框架与工具（`cli/`）**：框架代码位于 `cli/src/wadehub/`，入口 `cli/wadehub.cmd`，自动发现 `cli/tools/*/web_manifest.json`；各 CLI 工具独立位于 `cli/tools/<Tool>/`，纯 Python 3.13 标准库零第三方依赖，自带 `pyproject.toml`、`<cmd>.cmd` 入口（相对 `%~dp0` 定位，支持随时加入 `PATH`）、`src/`、`tests/`、`README.md` 与 `web_manifest.json`；配置与缓存写 `%APPDATA%` / `%LOCALAPPDATA%`，不污染仓库与业务目录。
- **版本管理**：统一由本仓库 Git 管理；版本号仅写 `.csproj` `<Version>` / `pyproject.toml` 与 git tag（`<Tool>-v<版本>`），文档不写版本/变更日志。

## 常用命令

```powershell
# WPF 桌面工具：全量编译与测试 / 打包到桌面
dotnet build WadeToolbox.slnx -c Release
dotnet test WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1

# 单独维护某一个 WPF 工具（直接进入其目录即可）
dotnet test desktop/WorkspaceLauncher/WorkspaceLauncher.Tests/WorkspaceLauncher.Tests.csproj -c Release
dotnet test desktop/AiCliConsoleTray/AiCliConsoleTray.Tests/AiCliConsoleTray.Tests.csproj -c Release
dotnet test desktop/EdgeIconFusion/EdgeIconFusion.Tests/EdgeIconFusion.Tests.csproj -c Release
dotnet test desktop/NetPeek/tests/NetPeek.Tests/NetPeek.Tests.csproj -c Release

# 单独维护某一个 Python CLI 框架/工具（直接进入对应 WadeCliHub 子目录即可）
python -m unittest discover -s cli/tests -v
python -m unittest discover -s cli/tools/AiCliConsole/tests -v
python -m unittest discover -s cli/tools/VaultJanitor/tests -v
python -m unittest discover -s cli/tools/WorkIndex/tests -v
python -m unittest discover -s cli/tools/DupScan/tests -v
python -m unittest discover -s cli/tools/ChanlunScanner/tests -v

# MdViewer 前端页测 & Web 工具箱校验
npm test --prefix desktop/MdViewer/PageTests
npm run typecheck --prefix web/toolbox
npm run check --prefix web/toolbox

# KnowViz 知识可视化（web/knowviz）
npm run fetch:embeds --prefix web/knowviz   # 按需拉取 PhET 单文件并校验 SHA256（不入库）
npm run check --prefix web/knowviz          # tsc --noEmit + 内容/许可/隔离检查
npm test --prefix web/knowviz               # Vitest 模型单测
npm run build --prefix web/knowviz          # 生成搜索索引并打包
```
