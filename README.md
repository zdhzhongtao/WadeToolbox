# WadeToolbox

本地 Windows 桌面（.NET 10 + WPF）与纯前端（Vite + TS）工具箱：零配置、默认不联网、各工具独立。MIT License。

| 工具 | 目录 | 形态 |
| --- | --- | --- |
| 上班鼓励器 | [src/WorkEnc](src/WorkEnc/README.md) | WPF |
| 表格比对器 | [src/TableDiff](src/TableDiff/README.md) | WPF |
| 表格拆合器 | [src/SheetSplitter](src/SheetSplitter/README.md) | WPF |
| 财务小算盘 | [src/MoneyCalc](src/MoneyCalc/README.md) | WPF |
| Markdown 阅读器 | [src/MdViewer](src/MdViewer/README.md) | WPF + WebView2 |
| WadeToolbox Web | [web](web/README.md) | Vite + TS（34 工具） |

## 约束

- 独立目录，禁跨工具 `ProjectReference`；纯逻辑放 `<Tool>.Core/`（禁引 WPF），关闭 `ImplicitUsings`/`Nullable`，自带 `.Tests/`。
- 运行数据写 `%APPDATA%\<产品名>\`（配置/历史用 `.tmp` → `.bak` 原子写，日志 `app.log` 轮转，不入库）；导出 CSV 用 UTF-8 BOM；必支持深浅色。
- 版本号仅写 `.csproj` `<Version>` 与 git tag（`<Tool>-v<版本>`），文档不写版本/变更日志。

## 常用命令

```bash
dotnet build WadeToolbox.slnx -c Release && dotnet test WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1
npm test --prefix src/MdViewer/PageTests
npm run typecheck --prefix web && npm run check --prefix web
```
