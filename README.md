# WadeToolbox · 日常工作小工具箱

一组本地运行的 Windows 桌面与前端小工具：零配置、不联网、不上传数据，工具间相互独立。

- 仓库：<https://github.com/zdhzhongtao/WadeToolbox>
- 网页版：<https://zdhzhongtao.github.io/WadeToolbox/>

## 工具清单

| 工具 | 说明 | 形态 |
| --- | --- | --- |
| [上班鼓励器 WorkEncourager](src/WorkEnc/README.md) | 桌面悬浮窗，实时算今日已赚并记录工时报表 | WPF |
| [表格比对器 TableDiff](src/TableDiff/README.md) | xlsx / csv 差异比对（按主键/行位置/整行），导出 CSV / 高亮 xlsx | WPF |
| [表格拆合器 SheetSplitter](src/SheetSplitter/README.md) | 按列值/行数拆分、多文件/多 sheet 合并，源文件只读 | WPF |
| [财务小算盘 MoneyCalc](src/MoneyCalc/README.md) | 人民币大写、工作日、含税换算、日期推算、汇率换算 | WPF |
| [Markdown 阅读器 MdViewer](src/MdViewer/README.md) | .md / .epub 阅读与分屏/即时编辑、标注朗读、Wiki 双链、导出 PDF/HTML/长图/.docx | WPF + WebView2 |
| [网页工具箱 WadeToolbox Web](web/README.md) | 34 个纯前端开发者工具，支持工具接力、深链、片段库、PWA 与单文件离线版 | 静态网页 |

## 目录与规范

- `src/<工具名>/`：独立桌面工具（主程序 + `.Core` + `.Tests` + `docs/使用说明.md`），`src/_template/` 为新工具模板
- `web/`：独立前端工程（Vite + TS）
- `docs/`：[库结构说明](docs/库结构说明.md) ｜ [共享约定](docs/共享约定.md)
- `.github/workflows/`：各工具独立 CI 与 GitHub Pages 发布
- 运行数据统一存 `%APPDATA%\<产品名>\`，构建产物落 `dist/`（均不入库）

## 常用命令

```bash
# 编译与测试全部 .NET 工具
dotnet build WadeToolbox.slnx -c Release
dotnet test  WadeToolbox.slnx -c Release

# MdViewer 前端脚本测试
npm test --prefix src/MdViewer/PageTests

# 网页工具箱检查与开发
npm run typecheck --prefix web && npm run check --prefix web
npm run dev --prefix web
```

技术栈：.NET 10 + WPF（手写 XAML，xUnit 单测，单文件发布）；前端 Vite + 原生 TypeScript。MIT License。
