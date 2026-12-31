# WadeToolbox

Wade 个人本地效率工具箱（Monorepo，零配置、默认不联网、MIT License）。AI 规则见 [AGENTS.md](AGENTS.md)。

## 目录结构
- `desktop/`：11 个 .NET 10 + WPF 桌面工具，挂入 `WadeToolbox.slnx` 与 `build-to-desktop.ps1`。
- `cli/`：`WadeCliHub`（Python 3.13 零依赖 Web 控制台）及 `cli/tools/` 下 5 个独立 CLI 工具。
- `web/`：Vite 7 + React 19 + TS 统一工作区（`web/apps/` + `web/shared/` + `web/package.json`）。

## 工具总览

### Desktop（`desktop/` · .NET 10 + WPF）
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
| AI CLI 快切面板 | [desktop/AiCliConsoleTray](desktop/AiCliConsoleTray/README.md) | WPF 托盘 |
| Edge 图标融合 | [desktop/EdgeIconFusion](desktop/EdgeIconFusion/README.md) | WPF + SkiaSharp |
| .NET 反编译与差异工作台 | [desktop/NetPeek](desktop/NetPeek/README.md) | WPF + CLI + SQLite FTS5 |

### CLI（`cli/` · Python 3.13 零依赖）
| 工具 | 目录 | 入口 | 说明 |
| --- | --- | --- | --- |
| WadeCliHub（框架） | [cli](cli/README.md) | `cli/wadehub.cmd` | 本地回环 Web 控制台，自动发现 `cli/tools/*/web_manifest.json` |
| AI CLI 控制台 | [cli/tools/AiCliConsole](cli/tools/AiCliConsole/README.md) | `aicli.cmd` | 多 Agent Key/模型/用量/会话/Hub/记忆/ContextPack |
| Obsidian 笔记库管家 | [cli/tools/VaultJanitor](cli/tools/VaultJanitor/README.md) | `vault-janitor.cmd` | 只读体检、离线报告、可回滚修复与收件箱入库 |
| 工作目录全局检索 | [cli/tools/WorkIndex](cli/tools/WorkIndex/README.md) | `wi.cmd` | SQLite FTS5 全文秒搜（含 Office 与 OCR） |
| 局域网扫码快传 | [cli/tools/DeskDrop](cli/tools/DeskDrop/README.md) | `deskdrop.cmd` | QR 扫码双向流式快传、APK 热更与内存剪贴板 |
| 重复文件扫描 | [cli/tools/DupScan](cli/tools/DupScan/README.md) | `dupscan.cmd` | 只读大小分组 + SHA-256 重复文件报告 |

### Web（`web/` · Vite + React + TS）
| 站点 | 目录 | 说明 |
| --- | --- | --- |
| Portal / 统一入口 | [web](web/README.md) | 导航首页与 `start.cmd` 一键启动 |
| WadeToolbox Web | [web/apps/toolbox](web/apps/toolbox/README.md) | 开发者工具箱（支持单文件离线版） |
| KnowViz | [web/apps/knowviz](web/apps/knowviz/README.md) | 交互式知识点 SPA + PWA |

## 核心约束
- **WPF**：独立目录、禁跨工具 `ProjectReference`、纯逻辑放 `.Core/`（禁引 WPF、关 `ImplicitUsings`/`Nullable`）、数据写 `%APPDATA%\<产品名>\`（原子写 + 日志轮转）、CSV 用 UTF-8 BOM、支持深浅色。
- **CLI**：纯 Python 3.13 标准库零依赖、自带 `pyproject.toml`/`*.cmd`/`web_manifest.json`、数据写 `%APPDATA%`/`%LOCALAPPDATA%`。
- **版本与提交**：禁 `git tag`；版本仅写 `.csproj` / `pyproject.toml` / `package.json`；详见 [AGENTS.md](AGENTS.md)。

## 常用命令
```powershell
# Desktop 全量与单工具
dotnet build WadeToolbox.slnx -c Release
dotnet test WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1
dotnet test desktop/<Tool>/<Tool>.Tests/<Tool>.Tests.csproj -c Release

# CLI 框架与单工具
python -m unittest discover -s cli/tests -v
python -m unittest discover -s cli/tools/<Tool>/tests -v

# MdViewer 前端页测 & Web 统一工作区
npm test --prefix desktop/MdViewer/PageTests
npm --prefix web run check
npm --prefix web run test
npm --prefix web run build
npm --prefix web run build:standalone
npm --prefix web run fetch:embeds
```
