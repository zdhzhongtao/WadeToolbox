# Markdown 阅读器 MdViewer

面向 Windows 的本地 Markdown / EPUB 阅读器与轻量编辑器：双击 `.md` / `.epub` 就能读，排版按阅读优化，支持标注、朗读、多标签、分屏/即时编辑、Wiki 双链、导出与 20 套主题。默认零联网。

- **版本**：0.9.1
- **形态**：WPF + WebView2 桌面程序，单文件 exe；Inno Setup 每用户安装包（不需要管理员）
- **数据目录**：`%APPDATA%\MdViewer\`（配置、历史、笔记、缓存、日志）
- **依赖**：.NET 10；WebView2 Runtime（Win11 自带，装了 Edge 的 Win10 一般也有）
- **联网**：默认不联网。只有用户主动「检查更新 / 下载 WebView2」或开启启动检查时才访问网络；正文里的远程图片由 CSP 和图片路径策略拦截

## 功能

### 阅读

- GFM：标题、表格、任务列表、脚注、上下标、自动链接；表格三态排序、≥8 列紧凑、吸顶表头
- 25 个 Callout 关键字（9 种视觉类别，支持 `+` / `-` 折叠）、YAML Front Matter 信息卡、图片图注、Pangu 中西文留白
- KaTeX 行内/块级公式、Mermaid 离线图表（灯箱缩放/平移/导出 SVG）、代码高亮/行号/换行/复制/长块折叠
- 20 套主题（11 浅 + 9 深），支持亮暗配对、跟随系统、定时护眼、自定义 CSS 皮肤
- 目录大纲、文件夹书库、全文检索、笔记面板、最近打开、阅读位置记忆、自动刷新、前进/后退
- 查找 `Ctrl+F`、查找与替换 `Ctrl+H`、跳转到行 `Ctrl+G`
- 自动滚动 1x/2x/3x；幻灯片演示 `Shift+F5`（按 `---` 或 H1/H2 分页）
- 专注段落、无干扰 `F11`、宽屏、字号缩放（12~32px）
- Wiki 双链：`[[目标]]` / `[[目标|别名]]` / `[[目标#标题]]`；目标不存在可在当前目录新建
- 反向链接：阅读态文末列出引用当前文档的文件，点击打开来源
- `[TOC]` / `[[toc]]` 目录卡片；编辑菜单可插入静态目录
- EPUB 2/3：nav + NCX 目录、封面/出版社/日期/简介扉页、跨章锚点、章末上一章/下一章、坏章容错

### 编辑

- 阅读 / 分屏 / 即时渲染三模式；即时渲染由 Vditor IR 提供
- 分屏 400ms 防抖、按源码行号双向滚动同步、多行 Tab/Shift+Tab、粘贴/拖入图片落盘
- 新建空白文档、5 个内置模板（会议纪要 / 技术方案 RFC / 读书笔记 / 工作周报 / 空白）
- 原子保存；未保存改动关闭前提示；外部编辑器打开
- 草稿图片保存时搬到 `<文档名>.assets/`

### 标注与朗读

- 黄 / 绿 / 蓝 / 粉 + 下划线，共 5 种标注样式；批注、书签、笔记聚合与导出 Markdown
- TTS：分段暂停/续播、当前段落高亮、划词朗读、5 秒无进度看门狗；语速 0.5~2.0×

### 导出

- PDF（A4，打印强制浅色）
- 整页长图 PNG（超 16000px 自动降采样）
- 无脚本 HTML 快照（带最小 CSP）
- 真正 OOXML `.docx`（altChunk 导入 HTML 快照，Word / WPS 打开时导入正文）
- 复制为富文本（CF_HTML，适配 Word / 飞书 / 微信）
- 笔记与批注导出 Markdown

### 桌面

- 多标签（同名父目录消歧、中键关闭、固定、拖拽排序、`Ctrl+Shift+T` 恢复关闭）
- 命令面板 `Ctrl+Shift+P`、快速切换 `Ctrl+K`、`@` 标题跳转、快捷键速查 `Ctrl+/`
- 状态栏：模式、进度、字数/阅读时长、日/夜快切、朗读、Aa 外观、侧栏、宽屏、刷新、保存
- 单实例、文件关联、离线 Web 工具箱（30+ 工具）、设置 5 份真实备份
- 安装包内置 `.md / .markdown / .mdown / .epub` 关联与「默认应用」注册

## 构建、测试与打包

```powershell
dotnet build src/MdViewer/MdViewer.csproj -c Release
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj      # Core
dotnet test  src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj  # WPF 资源
npm test --prefix src/MdViewer/PageTests                            # Node + JSDOM

# 生成安装包并复制到桌面（Inno Setup 6）
pwsh -File src/MdViewer/installer/build-setup.ps1

# 自带 .NET 运行时的便携安装包
pwsh -File src/MdViewer/installer/build-setup.ps1 -Portable
```

产物：`dist/MdViewer-Setup-<版本>.exe`，并自动复制到 `%USERPROFILE%\Desktop\`。

本地开发：首次用 `install.ps1` 安装到当前用户；之后用 `devrun.ps1` 覆盖已安装的 exe 并启动。`--demo` 生成内置样例，`--snapshot <png> [文件]` 输出界面/正文自检截图。

## 项目结构

```
src/MdViewer/
├── MainWindow*.cs / *.xaml    WPF 壳层，按职责拆 partial
├── WebViewHost.cs             WebView2 生命周期、虚拟域名、postMessage
├── MdViewer.Core/             纯逻辑：Markdown、清洗、EPUB、主题、存储、Wiki、导出
├── MdViewer.Tests/            xUnit Core 单测
├── MdViewer.UiTests/          WPF 资源/窗口加载测试
├── PageTests/                 Node + JSDOM 页面脚本测试
├── installer/                 Inno Setup 打包脚本
└── docs/使用说明.md            面向用户的完整说明
```

渲染链路：Markdig → 任务列表字形 → HTML 清洗 → Callout → 图注 → 标题锚点/`[TOC]` → 整页 HTML（内联 CSS/JS，第三方库按需从虚拟域加载）。正文与 shell 通过 `postMessage` 通信；阅读/编辑状态集中在 `DocumentSession`。

## 已知边界

- EPUB 不保留出版社原始 CSS；固定版式、分栏、竖排会统一成本程序排版
- EPUB 整本拼一页，大书首次打开会慢一点，之后走解压缓存
- 标注按字符偏移保存，正文大改后可能定位不到；程序会跳过而不是错位
- 朗读依赖系统语音包；中文需要装中文语音
- 长图超过 16000px 会自动降采样
- 查找替换是字面量匹配（区分大小写可选），暂不支持正则
- 自动滚动遇到滚轮/按键会停止；幻灯片只在阅读模式启用
- Wiki 反链扫描当前目录或设置里的书库根目录，最多 200 个文件、4 层目录；反链只在阅读态显示
- `.docx` 用 Word 原生 altChunk 导入 HTML 快照；Word / WPS 支持，极少数轻量查看器可能不解析
- 导出 HTML / Word 的图片仍是相对路径，跨目录分享需连图片一起拷走
- 远程图片默认被 CSP 拦截；导出 HTML 后由接收方浏览器决定

## 文档与许可

- 使用说明：[docs/使用说明.md](docs/使用说明.md)
- 第三方组件许可：[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)
