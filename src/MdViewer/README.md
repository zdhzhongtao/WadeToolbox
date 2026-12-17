# Markdown 阅读器 MdViewer

Windows 本地 Markdown / EPUB 阅读与轻量编辑器：WPF + WebView2 单文件桌面程序，Inno Setup 每用户安装到 `%LOCALAPPDATA%\Programs\MdViewer\`（HKCU 注册 `.md/.markdown/.mdown/.epub` 打开方式，不抢默认程序）。默认零联网（仅主动检查更新/下载 WebView2 时联网，正文远程图片由 CSP 拦截）。

- **依赖**：.NET 10 桌面运行时（便携包自带）、WebView2 Runtime
- **数据目录**：`%APPDATA%\MdViewer\`（`settings.json`、`history.json`、`notes.json`、`cache\`、`epub\`、`WebView2\`、`themes\`、`app.log` 512 KB 轮转）；临时解压/草稿在 `%TEMP%\MdViewer\`

## 核心功能

- **阅读**：GFM（表头三态排序/吸顶）、25 种可折叠 Callout、Front Matter、图片图注、Pangu 留白、KaTeX、离线 Mermaid（灯箱/导出 SVG）、代码高亮/行号/折叠、20 套主题 + 自定义 CSS、侧栏（大纲/书库文件树/全文检索/笔记）、Wiki 双链 `[[目标|别名#标题]]` 与反链（阅读态最多扫 200 文件/4 层）、`[TOC]`、字面量查找替换、跳行、自动滚动、幻灯片（阅读态按 `---` 或 H1/H2）、专注/无干扰/宽屏、EPUB 2/3（只读）
- **编辑**：阅读 / 分屏（400ms 防抖 + 行号双向同步）/ Vditor 即时渲染三模式；5 套模板；原子保存（不留 `.md.bak`）；粘贴/拖入图片（`png/jpg/gif/bmp/webp`，禁 SVG，≤8 MB）自动存 `<文档名>.assets/`
- **标注与朗读**：划词 5 色高亮/批注/书签（按字符偏移存储，正文大改时跳过定位）与导出 Markdown；系统 TTS 分段朗读（0.5–2.0×）
- **导出**：PDF（A4 浅色，宽屏横向）、长图 PNG（>16000px 降采样）、无脚本 HTML、OOXML `.docx`（altChunk，图片保相对路径）、富文本剪贴板 CF_HTML
- **桌面**：多标签（固定/拖拽/恢复）、单实例、命令面板、离线 Web 工具箱

## 常用快捷键

`Ctrl+N/O/S/W` 新建/打开/保存/关标签 ｜ `Ctrl+Shift+T` 恢复标签 ｜ `Ctrl+E/K` 最近/快切 ｜ `Ctrl+Shift+P` 命令面板 ｜ `Ctrl+F/H/G` 查找/替换/跳行 ｜ `Ctrl+Shift+M/E` 模式/外部编辑 ｜ `Ctrl+P/Shift+S/Shift+C` 导 PDF/长图/富文本 ｜ `Ctrl+Shift+R/B/W/D` 朗读/书签/宽屏/日夜切 ｜ `Ctrl+T` 侧栏 ｜ `F11` 无干扰 ｜ `Shift+F5` 幻灯片 ｜ `Alt+←/→` 历史 ｜ `Alt+P` 置顶 ｜ `Ctrl+,` 设置 ｜ `Ctrl+/` 速查 ｜ `Ctrl+±/0` 字号

## 构建、测试与打包

```powershell
dotnet build src/MdViewer/MdViewer.csproj -c Release
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj
dotnet test  src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj
npm test --prefix src/MdViewer/PageTests
pwsh -File src/MdViewer/installer/build-setup.ps1              # 安装包到桌面（-Portable 便携包）
```

- 调试：`--demo`（内置样例）、`--snapshot <png> [文件]`（截图自检）；辅助脚本：`install.ps1`、`devrun.ps1`。
- **结构与链路**：`MainWindow*.cs`（WPF 壳层）+ `WebViewHost.cs`（虚拟域、Shell 热切换复用、`postMessage`）+ `MdViewer.Core/`（纯逻辑、LRU 文档缓存、`DocumentSession`）+ `.Tests`/`.UiTests`/`PageTests`/`installer/`。渲染链路：`Markdig → 任务列表 → HTML 清洗（快速通道）→ Callout → 图注 → 锚点/[TOC] → 壳页热替换 DOM`。
- 第三方许可：[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
