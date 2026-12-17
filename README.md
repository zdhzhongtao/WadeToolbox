# WadeToolbox

本地 Windows 桌面与纯前端日常工具箱：零配置、不联网、不上传数据，各工具相互独立。

- 仓库：<https://github.com/zdhzhongtao/WadeToolbox> ｜ 网页版：<https://zdhzhongtao.github.io/WadeToolbox/>

## 工具

| 工具 | 职责 | 形态 |
| --- | --- | --- |
| [WorkEncourager](src/WorkEnc/README.md) | 上班鼓励器：悬浮窗算今日已赚、工时统计与 CSV 导入导出 | WPF |
| [TableDiff](src/TableDiff/README.md) | 表格比对器：xlsx/csv 按主键/行号/整行比对，导出 CSV/高亮 xlsx | WPF |
| [SheetSplitter](src/SheetSplitter/README.md) | 表格拆合器：按列值/行数拆分、多文件/多 sheet 合并（源文件只读） | WPF |
| [MoneyCalc](src/MoneyCalc/README.md) | 财务小算盘：人民币大写、工作日、含税换算、日期、手动汇率 | WPF |
| [MdViewer](src/MdViewer/README.md) | Markdown/EPUB 阅读与分屏/Vditor 编辑、标注朗读、双链、多格式导出 | WPF + WebView2 |
| [WadeToolbox Web](web/README.md) | 34 个纯前端开发者工具，支持接力、深链、片段库、PWA 与单文件离线版 | Vite + TS |

## 结构与命令

- `src/<Tool>/` 独立桌面工具（`主程序 + .Core + .Tests + README.md`），`src/_template/` 为模板；`web/` 独立前端；规范见 [库结构说明](docs/库结构说明.md) ｜ [共享约定](docs/共享约定.md)。
- 运行数据存 `%APPDATA%\<产品名>\`，构建产物落 `dist/`（均不入库）。

```bash
dotnet build WadeToolbox.slnx -c Release && dotnet test WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1   # 弹窗勾选工具，先测试再编译到桌面（也可双击 编译到桌面.cmd）
npm test --prefix src/MdViewer/PageTests
npm run typecheck --prefix web && npm run check --prefix web && npm run dev --prefix web
```

技术栈：.NET 10 + WPF（xUnit、单文件发布）；Vite + 原生 TS。MIT License。
