# MdViewer（Markdown / EPUB 阅读编辑器）

WPF + WebView2 桌面程序（每用户安装到 `%LOCALAPPDATA%\Programs\MdViewer\`，数据目录 `%APPDATA%\MdViewer\`）。默认零联网。

- **能力**：GFM/Callout/Front Matter/KaTeX/离线 Mermaid/代码高亮/20 主题/自定义 CSS/Wiki 双链与反链/侧栏大纲+书库检索+笔记/EPUB 只读；从压缩包内直接双击 md 自动找回原压缩包并解出图片等同包资源；正文图片右键「复制图片」直接粘贴到微信/飞书/Word；阅读/分屏/Vditor 即时渲染编辑；多色标注/书签/TTS 朗读；导出 PDF/长图 PNG/无脚本 HTML/OOXML `.docx`/CF_HTML；多标签单实例。
- **结构**：`MainWindow*.cs`（WPF 壳）+ `WebViewSurface.cs` / `WebViewHost.cs`（DWMWA_CLOAK 原子首帧呈现与壳页复用）+ `MdViewer.Core/` + `.Tests`/`.UiTests`/`PageTests`/`installer/`。第三方许可见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

```powershell
dotnet test desktop/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj
dotnet test desktop/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj
npm test --prefix desktop/MdViewer/PageTests
pwsh -File desktop/MdViewer/installer/build-setup.ps1   # -Portable 独立包
```
