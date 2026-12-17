# Markdown 阅读器 MdViewer

Windows 本地 Markdown / EPUB 阅读器与轻量编辑器：WPF + WebView2 单文件桌面程序，Inno Setup 每用户安装包（免管理员），默认不联网。完整用法见 [docs/使用说明.md](docs/使用说明.md)。

- **依赖**：.NET 10 桌面运行时（便携包自带）、WebView2 Runtime
- **数据目录**：`%APPDATA%\MdViewer\`（`settings.json`、`history.json`、`notes.json`、`cache\`、`epub\`、`WebView2\`、`themes\`、`app.log`）
- **联网策略**：默认零联网；仅用户主动检查更新/下载 WebView2 或开启启动检查时联网，正文远程图片由 CSP 拦截

## 核心能力

- **阅读**：GFM（表格排序/吸顶）、25 种 Callout（支持折叠）、Front Matter、图片图注、Pangu 留白、KaTeX 公式、离线 Mermaid（灯箱缩放/导出 SVG）、代码高亮/行号/折叠、20 套主题 + 自定义 CSS、大纲/书库/全文检索、Wiki 双链与反链、`[TOC]`、查找替换、跳行、自动滚动、幻灯片、专注/无干扰/宽屏、EPUB 2/3
- **编辑**：阅读 / 分屏（400ms 防抖 + 双向行号同步）/ Vditor 即时渲染三模式；内置 5 套模板；原子保存；粘贴/拖入图片自动落盘至 `<文档名>.assets/`
- **标注与朗读**：5 色标注 + 批注 + 书签 + 导出 Markdown；系统 TTS 分段朗读、高亮、看门狗
- **导出**：PDF、长图 PNG（>16000px 自动降采样）、无脚本 HTML、OOXML `.docx`（altChunk）、富文本剪贴板（CF_HTML）
- **桌面**：多标签（固定/拖拽/恢复）、命令面板 `Ctrl+Shift+P`、快切 `Ctrl+K`、单实例、离线 Web 工具箱、`.md/.markdown/.mdown/.epub` 文件关联

## 构建、测试与打包

```powershell
dotnet build src/MdViewer/MdViewer.csproj -c Release
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj      # Core 单测
dotnet test  src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj  # WPF 资源
npm test --prefix src/MdViewer/PageTests                            # Node + JSDOM

# 生成安装包并复制到桌面（-Portable 为自带运行时便携包）
pwsh -File src/MdViewer/installer/build-setup.ps1
pwsh -File src/MdViewer/installer/build-setup.ps1 -Portable
```

- 调试参数：`--demo` 打开内置样例；`--snapshot <png> [文件]` 输出自检截图
- 本地安装辅助：`install.ps1`（首次用户态安装）、`devrun.ps1`（快速覆盖运行）

## 目录结构与渲染链路

```
src/MdViewer/
├── MainWindow*.cs / *.xaml    WPF 壳层（按职责拆 partial）
├── WebViewHost.cs             WebView2 生命周期、虚拟域名、postMessage
├── MdViewer.Core/             纯逻辑（Markdown/清洗/EPUB/主题/存储/Wiki/导出）
├── MdViewer.Tests/            xUnit Core 测试
├── MdViewer.UiTests/          WPF 资源/窗口加载测试
├── PageTests/                 Node + JSDOM 脚本测试
├── installer/                 Inno Setup 打包脚本
└── docs/使用说明.md            用户手册
```

渲染链路：`Markdig → 任务列表字形 → HTML 清洗 → Callout → 图注 → 标题锚点/[TOC] → 整页 HTML`（第三方库按需走虚拟域加载；状态集中在 `DocumentSession`）。

## 许可

第三方组件许可见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。
