# Electron 版 MdViewer 评审：可搬运清单与避坑记录

> **评审对象**：`src/MdViewer/docs/mdviewer.zip`，解压后为 Electron + React 19 + TypeScript + Vite + Tailwind v4 项目，版本 v1.0.0（2026-12-13）。
> **评审日期**：2026-12-14。
> **评审方式**：解压到仓库外独立临时目录，**只读静态审阅，未安装、未运行、未执行其中任何脚本**。下文路径均相对该工程根；行号以压缩包内快照为准。
> **证据标记**：✅ 已由本会话二次核对源码；○ 为子代理静态审阅结论，建议按行号复核。
> **目的**：回答“它有什么写得好、什么值得搬到本库、什么要避坑”，不评价作品来源，也不建议整库合并。

---

## 0. 结论速览

1. **两边重合度很高。** 20 套主题（连 ID、名称都一致）、Callout、KaTeX/Mermaid、表格三态排序与宽表紧凑、代码折叠、5 种高亮样式、TTS 暂停续播、批注导出、命令面板、Aa 浮层、30+ 离线工具箱、自定义 CSS 皮肤、EPUB nav/NCX、PDF/长图/HTML/富文本导出——你现有 WPF 版基本都有，部分实现更稳（EPUB 单条目/总量上限、真实设置备份、单实例管道等）。
2. **真正值得搬的是“增量功能 + 交互细节 + 少量算法/工程做法”**，不是代码本身。React/markdown-it/localStorage/preload 与 WPF + WebView2 + Markdig 架构不兼容，整段翻译的收益很低。
3. **对方最大的价值其实是“反面清单”。** 静态审阅确认了多处会丢数据、绕过离线安全策略、与文档宣称不符的问题（见第 5 节）；其中若干在本库对应路径上也值得自查（见 7.3）。
4. **交付物要打折看。** 压缩包缺构建所需图标/安装位图，未声明 `electron`/`electron-builder` 依赖，`win-kit` 不能直接运行，并夹带 AI Studio 脚手架与完整任务书；README/TEST_REPORT 的若干能力与代码不符（见 1.2）。

### 0.1 最值得搬的增量（按优先级）

| 优先级 | 项 | 为什么值得 | 成本 |
| :--- | :--- | :--- | :--- |
| **P0** | `Ctrl+H` 查找与替换 | 本库只有查找，没有替换；这是高频编辑器能力 | 中 |
| **P0** | `Ctrl+G` 行号直达 | 本库已有 `data-source-line` 基础设施，只差入口 | 低 |
| **P1** | 模板库（空白/会议纪要/RFC/读书笔记/周报） | 新建文档从“空白”升级为“可启动” | 低 |
| **P1** | `[TOC]` 占位符渲染、插入静态目录、一键规范化 | 长文写作/阅读的实用闭环 | 低 |
| **P1** | EPUB 封面、出版信息、扉页、上一章/下一章 | 本库 EPUB 只有书名/作者/语言与合并正文 | 中 |
| **P1** | 标签固定、拖拽排序（恢复关闭已有） | 多标签高频操作；本库已有打开/关闭/切页/`Ctrl+Shift+T`，缺固定与拖拽排序 | 中 |
| **P1** | 专注段落、状态栏日夜/朗读按钮 | 纯 WebView/CSS 改动，阅读气质提升明显 | 低 |
| **P2** | 自动平滑滚动（1x/2x/3x）、导出 `.docx`、幻灯片、图片图注 | 锦上添花，互不依赖 | 低-中 |
| **P2** | Wiki 双链 + 反向链接（已落地） | 产品方向变化最大，单独设计；本库已按“当前目录/书库扫描”实现 | 高 |

### 0.2 本库已具备，不要重复造

以下能力经现有代码核对已存在，文档后文不再推荐：20 套主题与单一数据源、25 个 Callout 关键字（9 种视觉类别，含 `+/-` 折叠）、KaTeX/Mermaid/灯箱、表格三态排序/≥8 列紧凑/吸顶表头、代码语言标签/行号/换行/复制/长块折叠、黄绿蓝粉+下划线 5 种标注、标注/书签/笔记导出、TTS 分段暂停续播/段落高亮/划词朗读/5 秒看门狗、分屏双向滚动同步/多行 Tab/400ms 防抖/贴图、Vditor IR、字体/行高/段距/栏宽/Aa 浮层、命令面板 `Ctrl+Shift+P`/`Ctrl+K`/`@` 标题/快捷键速查、书库全文检索、GBK/UTF-16 编码识别、Pangu 间距、定时护眼、自定义 CSS 皮肤、EPUB nav+NCX/跨章锚点/坏章跳过、PDF/长图/HTML/CF_HTML 导出、外部编辑器、自动刷新/位置记忆/会话恢复、重新打开关闭的标签（`Ctrl+Shift+T`）、顶部进度条/回到顶部、欢迎页/最近打开/Toast、30+ 离线工具箱、设置 5 份真实备份、单实例管道、Inno Setup 安装器。

### 0.3 实施进度（2026-12-14）

第一批已落地并进入测试/打包：`Ctrl+G` 行号浮层（阅读态按比例、分屏态按行）、`[TOC]` / `[[toc]]` 占位符渲染、插入静态目录、5 个内置模板（文件菜单 + 命令面板）、状态栏日夜/朗读按钮、专注段落模式、描述性 alt 图片图注。模板入口目前做到文件菜单与命令面板，欢迎页卡片未做；吸顶章节面包屑经确认**不采用**，已移除。

### 0.4 第二、三批次实施进度（2026-12-14）

已落地：`Ctrl+H` 查找与替换（分屏/IR 改源码，阅读态改内存源码后 Ctrl+S 保存）、`Ctrl+G`、自动滚动 1x/2x/3x、`Shift+F5` 幻灯片（按 `---`/H1/H2 分页）、标签固定/拖拽排序（恢复关闭已有）、EPUB 封面/出版社/日期/简介/扉页与章末上一章/下一章。Word 导出已升级为真正 OOXML `.docx`（altChunk 导入 HTML 快照，Word/WPS 打开时导入正文）。第三批 Wiki 双链/反向链接已落地：`[[目标]]`、别名、锚点、缺省建稿，文末反链；完整 25 类 Callout 独立视觉未做。

---

## 1. 对方项目画像

| 维度 | 事实 |
| :--- | :--- |
| 形态 | Electron 1.0.0；React 19 + TypeScript + Vite + Tailwind v4；主进程 `electron/main.cjs`，预加载 `electron/preload.cjs` |
| 渲染 | 正文 markdown-it + KaTeX + Mermaid + highlight.js；EPUB 用 JSZip；TTS 用 Web Speech；存储用 localStorage |
| 编辑 | 分屏是 textarea；所谓“即时渲染”是“按空行切块 → 点块变 textarea → 失焦重排”，不是真正 WYSIWYG |
| 规模 | TS/TSX 约 60 万字符；`src/App.tsx` 111 KB、`ReaderViewport.tsx` 101 KB，属于超大单文件 |
| 测试 | Vitest 4 个套件、实际约 35 个用例；大量 `expect(html).toContain(...)`，偏字符串级回归 |
| 文档 | README / CHANGELOG / USER_MANUAL / DECISION_RECORD / TEST_REPORT 齐全，排版与结构都不错 |
| 交付 | `dist-release` 只有一个 4.1 MB `win-kit.zip`：含 `dist/` 与 electron 源码，**没有 Electron 运行时/安装包**；仓库无 `dist/`、无 `build/icon.*` |
| 依赖声明 | `package.json` **没有** `electron` / `electron-builder`；构建脚本运行时临时 `npm install -D`，版本未锁定；锁文件是 `bun.lock`，命令却是 npm |
| 来源痕迹 | 含 `.aistudio/`、`metadata.json`（声明 Gemini 能力）、`.env.example`（GEMINI_API_KEY）、未使用的 `@google/genai`/`express`/`dotenv` 生产依赖；`public/assets/aistudio/` 里还打进了 113 KB 的完整产品任务书 |

### 1.1 真正写得好的地方

1. **统一的设计 token 与桌面壳。** 20 套主题同时驱动正文与 UI 外壳；38px 标题栏 + 36px 标签栏 + 30px 状态栏，层级紧凑；浮层统一毛玻璃、140ms 弹出、`prefers-reduced-motion` 降级（`src/index.css:48-116`、`TitleBar.tsx:74-87`、`StatusBar.tsx:86-300`）。
2. **阅读交互围绕正文。** 划选气泡（5 种高亮/批注/朗读/复制）、已有批注气泡（改色/删除/编辑）、自定义右键菜单、顶部进度条、回顶按钮、TTS 段落高亮、EPUB 章节导航，动作都不离开正文（`ReaderViewport.tsx:1295-1307`、`:1484-1514`、`:2058-2289`）。
3. **源码行号映射。** Markdown token 的 `token.map` 注入 `data-source-line`，Front Matter 额外返回 `lineOffset`，为分屏滚动同步与批注定位打基础（`src/core/markdownEngine.ts:501-536`、`:87-164`）。本库已有类似能力，但 Front Matter 行偏移可借鉴。
4. **任务写回从源文件出发。** `toggleTaskCheckboxInSource` 扫描原文、跳过围栏代码、保留 CRLF，而不是从渲染 DOM 猜回原文（`markdownEngine.ts:435-471`）。方向正确；索引方案有坑，见 5.1。
5. **批注重定位有打分。** `relocateAnnotationQuote` 先精确 offset，再全文找候选，用前后 12 字符与距离打分（`storage.ts:403-453`）。本库已有类似“字符偏移 + 原文兜底”，可对齐口径。
6. **消毒器的威胁模型清楚。** 逐字符扫描、寻找 `>` 时尊重引号、危险标签“连内容删”与“只删标签”分级、URL 实体/控制字符归一化、内联样式 denylist（`position:fixed/absolute/sticky`、`z-index`、`inset`、`expression()`）、任务 checkbox 窄白名单（`src/core/sanitizer.ts:56-116`、`:246-318`、`:340-415`）。
7. **路径与链接策略分层。** Windows 路径归一化、`classifyLink` 五态（锚点/外链/拦截/Markdown/确认本地）、图片扩展名+MIME+8MB 校验、Windows 保留设备名净化、SemVer 比较（`security.ts:32-44`、`:85-136`、`:144-202`、`:223-266`）。
8. **EPUB 骨架完整。** container → OPF → manifest/spine → nav（EPUB3）→ NCX（EPUB2）→ 章节 ID 前缀 → 跨章锚点改写 → 坏章跳过（`epubParser.ts:96-219`、`:275-293`、`:259-329`）。
9. **TTS 的 token 失效机制。** 每次启动/暂停/停止递增 `runToken`，旧 utterance 回调直接返回；暂停用 `cancel()` 保留段落+字符偏移，绕开 Windows 语音 `pause()` 卡死（`ttsEngine.ts:147-169`、`:190-284`）。本库已有等价实现。
10. **安装器的礼貌关联策略。** NSIS 先备份 HKCU 原默认值，只登记 `OpenWithProgids`，卸载时恢复，不删用户文档（`build/installer.nsh:16-42`、`:71-88`）。本库 Inno Setup 目前直接写默认值，值得补。
11. **文档与测试组织值得借鉴。** 用户手册/决策记录/测试报告结构清晰；安全测试用表驱动载荷、EPUB 测试用代码生成 fixture、性能测试有预算（`tests/security.test.ts`、`tests/epub_and_storage.test.ts:13-53`、`tests/perf.test.ts`）。

### 1.2 文档与交付的可信度

| 文档宣称 | 代码实际 | 证据 |
| :--- | :--- | :--- |
| EPUB 自动解析封面/出版社 | 只提取 `dc:title`/`dc:creator`/`dc:language`，无封面字段，UI 也不显示封面 | `epubParser.ts:115-119`、`types.ts:107-111`、`ReaderViewport.tsx:1524-1548` |
| PDF 强制浅色、合理分页 | 打印 CSS 只强制 body/article/代码块；引用、Callout、Front Matter、表头仍用暗色主题变量；打印的是整个窗口，浮层可能一起进 PDF | `index.css:768-825`、`:267-274`、`:324-332`、`electron/main.cjs:379-393` |
| TTS 5 秒卡死自动恢复/续播 | 看门狗只看 `speaking/pending`，为真就无限续命；不判断“上次进度时间”，不会自动续播 | `ttsEngine.ts:231-243`、`:268-274` |
| 重置设置 5 份备份轮转（有测试） | 备份只写 localStorage，没有恢复函数/UI；测试没有引用 `resetSettingsWithBackup` | `storage.ts:205-245`、`tests/epub_and_storage.test.ts:55-154` |
| 32 个测试全部通过 | 仓库实际约 35 个（core 15、security 10、epub 7、perf 3）；core 报告写 12 | `docs/TEST_REPORT.md:10,21`、`tests/` |
| `Ctrl+1/2/3` = 阅读/分屏/即时渲染 | 实际 `Ctrl+1…9` 是切第 1…9 个标签；模式循环是 `Ctrl+Shift+M` | `README.md:15`、`App.tsx:1791-1798`、`:1827-1834` |
| 离线二维码 | 生成的是“带三个定位图案的哈希矩阵”，没有 QR 版本/格式信息/纠错/掩码，扫码器无法识别 | `OfflineToolboxModal.tsx:28-60` |
| 默认拦截一切远程请求 | 主进程放行 `http://localhost:*` 与 `127.0.0.1:*`；`file://` 全放行，raw HTML 可发起 UNC/SMB 请求 | `electron/main.cjs:121-135`、`sanitizer.ts:349-353` |
| `--demo` 打开内置样例 | 帮助文本写了，但 CLI 只收集存在的文件路径，`--demo` 被跳过 | `electron/main.cjs:14-20`、`:33-43` |
| 构建资源已生成并集成 | 压缩包内 `build/` 只有 `installer.nsh`；`icon.ico`/`icon.png`/`installerSidebar.bmp`/`installerHeader.bmp` 全部缺失，且 `.gitignore` 忽略 `build/` | 实际文件清单、`.gitignore`、`electron-builder.yml:17-18,42-44` |

> 结论：文档的“产品叙事”明显强于“交付验证”。把它当产品灵感来源可以，当工程可信来源不行。

---

## 2. UI/UX 可搬运清单

| 优先级 | 细节 | 对方实现 | 本库现状 | 建议 |
| :--- | :--- | :--- | :--- | :--- |
| **P1** | 专注段落模式 | 非当前悬停段落降透明度（`index.css:147-158`） | 有无干扰 F11，无段落聚焦 | WebView 内 IntersectionObserver/鼠标位置加类，CSS 过渡；入口放 Aa 浮层或视图菜单 |
| **P1** | 状态栏日夜 + 朗读按钮 | 状态栏直接放日/夜快切与 TTS 按钮（`StatusBar.tsx:86-300`） | 有 Aa 入口、朗读状态文字，无独立按钮 | 复用 `StatusIconButton` 加两个按钮，调用 `Ctrl+Shift+D`/`Ctrl+Shift+R` 同一命令 |
| **P1** | 标签固定/拖拽（恢复关闭已有） | 图钉、拖拽排序、`Ctrl+Shift+T`、中键关闭、滚轮横滚、顶部 2px 指示条（`TabBar.tsx:62-267`、`App.tsx:2262-2307`） | 有中键关闭、右键菜单、切页、`Ctrl+Shift+T`；缺固定与拖拽排序 | `TabControl` 自定义模板 + `ObservableCollection` 手动重排；固定状态进 `AppSettings` 或 `HistoryStore` |
| **P1** | 笔记页关键词搜索 + 五色筛选 + 行内编辑 | 当前文档/全部、关键词过滤、五色筛选、行内改批注、hover 删除（`Sidebar.tsx:564-853`） | 有当前/全部聚合、删除、导出；无搜索/筛选/行内编辑 | `CollectionViewSource` 过滤 + 行内 TextBox；数据仍在 `notes.json` |
| **P2** | 大纲自动跟随 + 层级引导线 | 当前标题高亮并 `scrollIntoView({block:'nearest'})`；层级缩进+竖线（`Sidebar.tsx:377-443`） | 有当前章节高亮、折叠；未确认自动滚动跟随 | `ListBox.ScrollIntoView`/`BringIntoView`，成本很低 |
| **P2** | 图片图注 | 描述性 alt 自动包 `<figure>/<figcaption>`，排除 `paste-*`（`markdownEngine.ts:678-681`） | 无 figure/figcaption 渲染 | 在 Markdig 图片渲染/后处理里按 alt 包图注；CSS 居中 |
| **P2** | 排版细节 | `font-kerning`/`liga`、标题 `text-wrap: balance`、暗色模式字距补偿、标题负字距（`index.css:126-200`、`themes.ts:590-643`） | 部分已有 | 纯 CSS 增补，几乎零风险 |
| **P2** | 欢迎页模板入口 | 双栏欢迎页 + 最近 + 模板新建 + 样例（`WelcomeView.tsx:82-153`） | 有欢迎页/最近/样例；无模板 | 与模板库功能一起做 |
| **P3** | 毛玻璃浮层/动效/reduced-motion | 14px blur、140ms 弹出、自定义滚动条、`focus-visible`（`index.css:48-116`） | 有 Toast/浮层，风格不同 | 可选，按现有视觉体系统一，不建议整体换皮 |

> 不建议照搬的 UI：模拟安装向导弹窗、假二维码、“放弃改动”按钮（无确认直接回滚）、浏览器回退分支。

---

## 3. 功能增量清单

| 优先级 | 功能 | 对方实现 | 本库现状与落点 | 成本 |
| :--- | :--- | :--- | :--- | :--- |
| **P0** | 查找与替换 `Ctrl+H` | 查找条常驻右上：区分大小写、正则（替换时）、上/下、匹配计数、逐个替换、全部替换（`ReaderViewport.tsx:1310-1460`、`:452-552`） | 只有 WebView2 Find 查找（`MainWindow.Commands.cs:239-301`）。落点：`MainWindow.xaml:408 FindBar` 加替换输入/按钮；阅读态必须改源文件并重渲染，不能只改 DOM；分屏/IR 走源码通道 | 中 |
| **P0** | `Ctrl+G` 行号直达 | 分屏编辑器行号列号 + Ctrl+G 跳行（`ReaderViewport.tsx:952-1071`） | 已有 `data-source-line` 与行号锚点（`MarkdownRenderer.cs:229-236`、`app.js:267`）。落点：`MainWindow.Shortcuts.cs` + `app.js` 注册，阅读态滚动到最近块 | 低 |
| **P1** | 模板库 | 空白/会议纪要/技术方案 RFC/读书笔记/工作周报（`templates.ts:17-175`、`TemplatePickerModal.tsx:67-97`） | 新建只有空白草稿（`MainWindow.Edit.cs:56`）。落点：`%APPDATA%\MdViewer\templates` + 命令面板“从模板新建” | 低 |
| **P1** | `[TOC]` 渲染/插入/规范化 | 识别 `[TOC]`/`[[toc]]`，插入静态目录，一键规范化空行/ATX 标题（`markdownEngine.ts:792-880`） | 只有侧栏大纲（`MarkdownRenderer.cs:264`、`MainWindow.xaml.cs:1036`），正文不识别占位符。落点：`HeadingAnchors.Process` 之后替换占位符；插入命令复用 `app.js:76 insertAtCursor` | 低 |
| **P1** | EPUB 封面/出版信息/扉页/上下章 | 解析封面与元信息、扉页 hero、章节底部上一章/下一章（`ReaderViewport.tsx:1524-1565`、`:1615-1667`） | 元信息只有 title/creator/language（`EpubReader.cs:428-440`）；nav/NCX/跨章锚点已有；无封面提取与翻章按钮 | 中 |
| **P1** | 标签固定/拖拽排序（恢复关闭已有） | 图钉、拖拽、`Ctrl+Shift+T`（`TabBar.tsx:207-267`、`App.tsx:1784`） | 已有恢复关闭（`MainWindow.Tabs.cs`）；缺固定/拖拽排序，落点 `MainWindow.Tabs.cs` + `AppSettings`/`HistoryStore` | 中 |
| **P1** | 自动平滑滚动 | 1x/2x/3x 与停止（`ReaderViewport.tsx:1669-1705`） | 无。落点：`app.js:2080` 滚动循环旁加 rAF 自动滚动，宿主命令走 `listenHost` | 低 |
| **P2** | 导出 Word `.doc` | Word 兼容 HTML + `.doc` 后缀，复用导出快照（`exportEngine.ts:300-324`） | 无；有 HTML 快照（`MainWindow.Commands.cs:407`）与 CF_HTML。低成本方案：快照加 `.doc` 后缀；真正 `.docx` 需 OpenXML，成本高 | 低（HTML .doc） |
| **P2** | 幻灯片演示 `Shift+F5` | 按 `---`/H1/H2 切页，方向键/空格/Home/End（`SlideshowModal.tsx:34-175`、`markdownEngine.ts:905-952`） | 无；只有阅读/分屏/IR 三模式。落点：`MainWindow.ModeMenu.cs` + `MarkdownRenderer` 扩展 `body.slides` + `app.js` | 中 |
| **P2** | 图片图注 | 见 UI 清单 | 无 | 低 |
| **P2** | 完整主题配对 | 20 套均有 `pairId`（个别不对称，见 5.3） | `themes.json` 不少 `pairId` 为空，靠 `-light/-dark` 后缀兜底（`MarkdownTheme.cs:250-263`） | 低 |
| **P2** | Wiki 双链 + 反链 | `[[文档名]]`/`[[文档名|别名]]`、缺省建稿、文末反链（`markdownEngine.ts:685-706`） | 无。落点：Markdig 自定义 inline 扩展 + `MainWindow.xaml.cs:580 OpenLinkedFile` + 复用工作区扫描做反链索引 | 高 |

> 标注“5 色高亮”并不是增量：对方实际也是黄/绿/蓝/粉 + 下划线，与本库一致（`ReaderViewport.tsx:89-92`、`storage.ts:354`）。

---

## 4. 代码/算法可借鉴清单

| 主题 | 对方做法 | 本库现状 | 建议 |
| :--- | :--- | :--- | :--- |
| Front Matter 行偏移 | 防误判（首行 `---`、闭合后必须换行、至少一个 key）+ 返回 `lineOffset`（`markdownEngine.ts:87-164`） | `FrontMatter.Split` 已解析并渲染信息卡（`FrontMatter.cs:223`） | 增加行偏移输出，供分屏同步/批注定位 |
| 任务写回 | 源文件扫描、跳过围栏、保留 CRLF（`markdownEngine.ts:435-471`） | `TaskListToggler.cs:24-79` 已实现，且支持 `>` 前缀 | **不要照搬“第 N 个任务”索引**；建议用 Markdig TaskList 的源码 `Span` 定位行/列，顺带修缩进代码块误判（见 7.3） |
| 批注重定位 | offset → 全文候选 → 前后 12 字符 + 距离打分（`storage.ts:403-453`） | `app.js:1506-1513` 有类似“字符偏移 + 原文兜底” | 统一“内容文本”口径：不要把标题锚点/代码工具栏文本算进偏移 |
| 设置校验/夹取 | `sanitizeSettings` 逐项校验、兼容旧字段（`storage.ts:90-164`） | `AppSettings` 有设置与默认值 | 可对照补“异常字段降级”与旧版本迁移测试 |
| 备份轮转 | localStorage 存 5 份 JSON（无恢复入口） | `AppSettings.Backup` 已有真实文件 + 5 份轮转（`AppSettings.cs:452-491`） | 本库更稳；只需补“恢复备份”UI，不要学对方的 localStorage 方案 |
| EPUB 预检 | 有条目/总量上限，但**在解压后**才检查（`epubParser.ts:233-270`） | `EpubReader` 已用 `ZipArchiveEntry.Length` 预检 + 流式计数（`EpubReader.cs:48-52`、`:277-313`、`:383-396`） | 本库更稳；可再补“条目数上限 + 压缩比上限” |
| 主题数据结构 | 20 套完整 token + `previewColors` + Mermaid 主题（`themes.ts:3-514`） | `themes.json` 单一数据源 + `MarkdownTheme` 生成 CSS | 补全 `pairId` 配对；其余已对齐 |
| TTS 续播 | 分段 + `cancel()` + `charOffset` + `runToken`（`ttsEngine.ts:147-169`、`:190-284`） | `app.js:1883-1997` 已等价实现 | 学它的 token 失效思路即可；看门狗要改成“最后进度时间”而不是只看 `speaking`（见 5.3） |
| 导出前清理 | 克隆 DOM，去 UI/搜索标记/专注/折叠态，等图片，内联 KaTeX/hljs 样式（`ReaderViewport.tsx:505-526`、`exportEngine.ts:18-33`、`:168-208`） | PDF/PNG/HTML 已有；清理清单未完整确认 | 按清单自查：搜索标记、专注透明度、代码折叠、懒加载图片、KaTeX/hljs CSS |
| 安装器关联 | NSIS 备份原默认值 → 只登记 OpenWithProgids → 卸载恢复（`build/installer.nsh:16-42`） | Inno Setup 直接写 `.md/.markdown/.mdown/.epub` 默认值，卸载删除（`installer/MdViewer.iss:99-114`） | 学“备份 + 恢复 + 只动自己的键”；避免覆盖用户已有默认应用 |
| SemVer 更新比较 | `compareVersions` 实现完整但**未被使用**，主进程用字符串不等（`security.ts:223-266`、`electron/main.cjs:517-521`） | `UpdateChecker` 已有自己的版本比较 | 保持本库实现；别学对方的字符串比较 |
| 安全规则 | URL 实体/控制字符归一化、危险后缀、保留设备名、`classifyLink` 五态（`security.ts:32-202`） | `ImagePathResolver`/`HtmlSanitizer` 已有并修过多轮绕过 | 只借鉴规则清单，不建议替换现有消毒器实现 |
| 测试思路 | 表驱动 XSS 载荷、代码生成 EPUB fixture、1MB/宽表性能预算 | 已有 ~300 Core + UI/PageTests | 可补：blockquote/缩进代码任务写回、raw HTML 远程图/UNC、无 BOM 纯中文 UTF-16、导出清理回归 |

---

## 5. 对方 bug / 风险清单（避坑）

> 这一节不是“评审挑刺”，而是给你做本库自查用的。✅ 表示我二次核对过源码；○ 表示子代理静态审阅结论。

### 5.1 会丢用户数据

| # | 问题 | 证据 | 对本库的启示 |
| :--- | :--- | :--- | :--- |
| D1 ✅ | 点标题栏关闭只找**第一个**脏标签弹确认；保存后直接关窗，其余脏标签丢失。`Alt+F4` 走 OS 关闭，完全绕过确认（无 `beforeunload`、主进程不拦截 close） | `App.tsx:2247-2257`、`:2694-2712`、`electron/main.cjs:192` | 本库 `MainWindow` 有统一未保存确认，继续保持；关窗/Alt+F4 都要走同一入口 |
| D2 ✅ | “关闭其他标签”只检查第一个脏标签，确认后过滤掉全部其他标签，第二个脏标签丢失 | `App.tsx:2276-2290` | 批量关闭前收集所有脏标签，逐个或合并确认 |
| D3 ✅ | 标签上限 20，打开第 21 个时 `next.shift()` 静默移除最旧标签，不检查脏状态、不提示 | `App.tsx:321-324` | 上限时阻止打开或弹确认；绝不能静默丢脏文档 |
| D4 ✅ | 状态栏“放弃改动”立即把 `content` 回滚到 `savedContent`，无确认、无撤销 | `App.tsx:2565-2575` | **不要搬这个按钮**；若要做，复用未保存确认或给撤销 Toast |
| D5 ✅ | 图片资产链路断裂：菜单插图只存 `draftAssets` data URL，不写 `.assets`；分屏粘贴只在“已保存文档”写盘；重开后相对路径不按文档目录解析，图片丢失 | `ReaderViewport.tsx:887-942`、`App.tsx:2184-2226`、`markdownEngine.ts:675-677`、`:910-986` | 本库已有草稿图片→`.assets` 落盘闭环（`ImageStore.cs:70`、`MainWindow.Edit.cs:330`），保持并补“另存为后相对路径重写”回归测试 |
| D6 ✅ | 即时渲染把整篇按空行分块后 `join('\n\n')`，编辑任意块会把连续空行压成一个，并标脏 | `ReaderViewport.tsx:1258-1288` | 本库用 Vditor IR，不涉及；但“规范化”类命令必须只改目标区域 |
| D7 ✅ | 未保存确认持有旧标签快照；确认层无 focus trap，后台 textarea 仍可输入；点“保存”保存旧内容后关闭 | `App.tsx:1014-1018`、`:2703-2710`、`Overlays.tsx:867-915` | 确认期间禁用背景编辑；保存按 tab id 取最新状态 |
| D8 ○ | 脏文档按 F5“重新读取”只回滚内存，不重新读盘，却提示“已重新读取” | `App.tsx:1036-1051` | 本库 F5 走真实重读（`MainWindow.Watch.cs`），保持 |
| D9 ✅ | 批注偏移用 `article.textContent`（含标题锚点 `#`、代码工具栏按钮文本），回放 TreeWalker 又排除这些节点，offset 与文本流不一致；重复引文可能错位 | `ReaderViewport.tsx:121`、`:135-163`、`:835-842` | 本库也有“字符偏移 + 原文兜底”；建议把锚点/工具栏文本从内容文本口径中排除，并加重复引文测试 |
| D10 ○ | 任务勾选：渲染端按“第 N 个任务”编号，源文件端只匹配行首任务；blockquote 内任务/缩进代码会导致索引错位，点击写错行 | `markdownEngine.ts:565-590`、`:435-470` | 本库正则已支持 `>` 前缀，但仍会把 4 空格缩进代码当任务；建议换 Markdig Span/行号定位（见 7.3） |
| D11 ✅ | 打开 GBK/UTF-16 文件后，保存固定写 UTF-8（无 BOM），检测到的编码只用于显示；库搜索也固定按 UTF-8 读 | `electron/main.cjs:57-72`、`App.tsx:405-417`、`:932` | 本库 `AtomicFile.WriteAllText` 同样统一写 UTF-8（`AtomicFile.cs:54`）；建议产品层面决定“保留原编码”还是首次保存时提示 |

### 5.2 安全边界

| # | 问题 | 证据 | 对本库的启示 |
| :--- | :--- | :--- | :--- |
| S1 ✅ | UNC/SMB/远程图片拦截只在 Markdown 图片渲染器生效；raw HTML `<img src="file://attacker/share/x">`、内联样式 `url(file://...)`、EPUB 未解析图片都能绕过；Electron 网络层又放行所有 `file://`。Windows 上可能触发 NTLM 哈希泄露 | `markdownEngine.ts:664-672`、`sanitizer.ts:72-88`、`:349-353`、`:90-116`、`electron/main.cjs:121-135`、`epubParser.ts:225-239` | 本库用 WebView2 虚拟主机 + `ImagePathResolver`，务必在网络层默认拒绝 `file:`/UNC，只放行自己的虚拟域与资源目录；消毒阶段对 `src/href/style url()` 统一走远程/UNC 策略 |
| S2 ✅ | 生产环境仍放行 `http://localhost:*` 与 `127.0.0.1:*`（开发白名单未按 `app.isPackaged` 关闭）；`file://` 全放行 | `electron/main.cjs:121-135` | 本库 CSP 只放行虚拟域名与 `data:`；保持，并检查 WebResourceRequested 是否同样严格 |
| S3 ✅ | preload 暴露任意路径 `readFile`/`writeFileAtomic`/`openPath`/`listDirectory`，主进程无路径白名单；`index.html` 无 CSP；无 `setWindowOpenHandler`/`will-navigate` 白名单。一旦消毒器被绕过，影响面是任意文件读写 | `electron/preload.cjs:3-44`、`electron/main.cjs:243-262`、`:396-400`、`index.html:1-18` | 本库不要给 WebView 暴露文件系统 host object；只给“打开当前文档/保存当前文档/导出到用户选择路径”等窄命令，C# 侧校验真实路径 |
| S4 ✅ | 导出 HTML 的 CSP 放行 `img-src https: http:`（对方）；本库导出也放行 `img-src * data: file:`（`app.js:2460`），脚本虽被 `script-src 'none'` 挡住，但快照打开后仍可能请求远程图片/UNC | `exportEngine.ts:161-167`、`app.js:2460` | 收紧为 `img-src data: file:`（或把远程图替换占位）；这是本库也值得改的点 |
| S5 ○ | 数学占位符在消毒之后做全局 `split().join()`，若占位符落在 `href`/`title`/`style` 属性内，KaTeX HTML 会插入属性中，破坏上下文；KaTeX 目前 `trust:false`，未见可直接执行证据 | `markdownEngine.ts:300-306`、`:708-735` | 本库 Markdig + KaTeX 链路不同；原则仍是“消毒后不再插入未消毒 HTML”，公式只替换文本节点/专用元素 |

### 5.3 功能正确性 / 性能

| # | 问题 | 证据 | 对本库的启示 |
| :--- | :--- | :--- | :--- |
| F1 ○ | EPUB 压缩炸弹在 `file.async()` **解压之后**才检查单条/总量；条目数上限也在 `JSZip.loadAsync` 之后才检查 | `epubParser.ts:80-85`、`:233-235`、`:266-270` | 本库已在读取前用 `entry.Length` 预检并流式计数（`EpubReader.cs:383-396`），更强；可再补条目数/压缩比 |
| F2 ○ | Pangu 的 `skipStack` 遇到 KaTeX `<span class="katex">` 后不会出栈（闭合 `</span>` 不带该 class），首个公式之后的所有文本永久失去中西文间距 | `markdownEngine.ts:177-190` | 本库用 CSS `text-autospace`（`style.css:131`），没有此问题；说明 Pangu 应在文本节点/DOM 层做，不要在 HTML 字符串上猜 |
| F3 ○ | 代码行号按 `\n` 切分 Highlight.js 输出，跨行注释/多行字符串会产生不平衡 span | `markdownEngine.ts:606-625` | 本库行号实现不同；若改造行号，建议用 CSS counter 或逐行高亮，不要切分已高亮 HTML |
| F4 ✅ | TTS 看门狗只看 `speaking/pending`，卡死但 `speaking=true` 时无限续命；暂停续播依赖 `onboundary`，部分语音不触发时退化为整段重读；`li` 与内部 `p` 同时选中会重复朗读 | `ttsEngine.ts:95-107`、`:231-243`、`:251-258` | 本库 TTS 结构类似；建议看门狗记录“最后进度时间”，并按叶子文本块收集 |
| F5 ○ | `fs.watch(filePath)` 在外部编辑器“临时文件 + rename”保存后失效，不会重挂 watcher | `electron/main.cjs:406-416` | 本库用 `FileSystemWatcher`；确认监听目录/`Renamed` 事件而非单文件句柄 |
| F6 ○ | 更新检查用 `latest !== APP_VERSION` 字符串比较，SemVer 比较函数未被使用；远端 `v1.0`/旧版本可能误报/提示降级；`silentUpdateCheck` 从未在启动时调用，发现新版本也没有下载入口 | `electron/main.cjs:517-524`、`App.tsx:1553-1566`、`SettingsModal.tsx:676-712` | 本库 `UpdateChecker` 已验证；保持并确认静默检查真的接线 |
| F7 ○ | 重置设置的 5 份备份只写不读，Toast 却说“已备份到 settings-backup-....json”，实际没有文件 | `storage.ts:205-245`、`App.tsx:2668-2670` | 本库已有真实文件与 5 份轮转；补“恢复备份”UI 即可 |
| F8 ○ | 批注达到 2000 条后，新批注被 `slice(0, MAX_NOTES)` 截掉（新项在末尾），无提示 | `storage.ts:369-376`、`App.tsx:1270` | 本库 `NoteStore` 上限策略需确认；满额时应删旧或明确提示，不能静默丢新 |
| F9 ✅ | 二维码是哈希矩阵，不是真 QR；正则测试无超时、JWT `atob` 中文乱码、UUID 在 render 中生成等小工具缺陷 | `OfflineToolboxModal.tsx:28-60`、`:462-495`、`:356-360` | **不要搬二维码实现**；如需二维码用成熟库；工具箱加正则超时/Worker |
| F10 ✅ | PDF 打印整个窗口，浮层打开时 Ctrl+P 会把弹窗一起导出；暗色 Callout/引用/表头仍用暗色变量，“强制浅色”不完整 | `electron/main.cjs:379-393`、`index.css:768-825`、`:267-332` | 本库打印 CSS/主题变量已单独处理（`MarkdownTheme.cs:166`），建议再做一次“暗色主题 + 浮层打开”实拍验收 |
| F11 ○ | 长图 PNG 导出只过滤 UI 节点，不清搜索标记/专注透明度/折叠代码；HTML/Word 导出不带 KaTeX/hljs 样式；图片 `loading=lazy` 可能导致长图下部空白 | `exportEngine.ts:90-112`、`ReaderViewport.tsx:505-526`、`markdownEngine.ts:677` | 本库 PNG 走 CDP 全页截图；建议导出前统一克隆/清理/强制 eager，并内联公式/高亮最小 CSS |
| F12 ○ | EPUB 目录中百分号编码的 fragment 未 `decodeURIComponent`，与正文 ID 不一致，点击目录可能跳不过去；非法 `%` 图片路径会抛 `URIError` 导致整章跳过 | `epubParser.ts:178-182`、`:208-212`、`:229`、`:326-328` | 本库 `EpubReader` 也处理锚点；补百分号编码/非法编码回归测试 |
| F13 ○ | 滚动一次触发全 App 重渲染、整篇 Markdown 重解析、批注全部重排、每次滚动两次 localStorage 写；拖拽侧栏/分屏每次 mousemove 都写设置；主进程同步文件 I/O 阻塞 | `App.tsx:2424-2435`、`:279-299`、`Sidebar.tsx:196-210`、`electron/main.cjs:205-320` | 本库已把渲染移后台线程、滚动用二分缓存；继续避免“滚动 → 全量状态更新” |

### 5.4 交付 / 工程

| # | 问题 | 证据 | 对本库的启示 |
| :--- | :--- | :--- | :--- |
| E1 ✅ | `package.json` 未声明 `electron`/`electron-builder`；README 的 `npm run build:win` 在干净 clone 上无法直接跑；构建脚本临时安装未锁版本；`bun.lock` 与 npm 流程混用 | `package.json:7-16`、`:41-51`、`scripts/build-win.ps1:15-21` | 本库明确锁定 .NET/Inno 版本即可；若引入前端构建，锁文件与脚本要一致 |
| E2 ✅ | 构建资源缺失：`build/icon.ico`、`icon.png`、`installerSidebar.bmp`、`installerHeader.bmp` 都不在压缩包；`.gitignore` 忽略 `build/`；`electron-builder.yml` 与 `installer.nsh` 却强依赖它们 | `.gitignore`、`electron-builder.yml:17-18,42-44`、`build/installer.nsh:5-7` | 本库安装器资源已随仓库/发布链管理；继续保持“发布资源可复现” |
| E3 ✅ | `win-kit.zip` 只有 `dist/` + electron 源码 + package/README，没有 Electron 运行时/安装包；仓库也没有 `dist/`，不能“解压即用” | `dist-release/MdViewer-1.0.0-win-kit.zip` 内容清单 | 本库以单文件 exe + Inno Setup 交付，路径更短；不要引入“半成品 kit”概念 |
| E4 ✅ | AI Studio 残留：`.aistudio/`、`metadata.json`（Gemini 能力）、`.env.example`（GEMINI_API_KEY）、未使用的 `@google/genai`/`express`/`dotenv` 生产依赖；113 KB 完整任务书被打进 `public/assets/aistudio/` 并进入 `dist` | 工程根文件清单、`package.json:17-40`、`public/assets/aistudio/` | 交付物只带运行所需文件；任务书/脚手架不要随安装包分发 |
| E5 ✅ | 生产依赖放在 `dependencies`，electron-builder 默认会打包生产依赖（`node_modules`），安装包体积与攻击面都会变大；且前端依赖本应由 Vite 打进 bundle | `package.json:17-40`、`electron-builder.yml:7-14` | 本库无此问题；若未来做 Web 前端，构建期依赖放 devDependencies |

---

## 6. 明确不建议搬运

- **不要整库合并/翻译。** Electron + React + markdown-it + localStorage + preload 与本库 WPF + WebView2 + Markdig 是两套架构。
- **不要照搬 React 组件代码。** `App.tsx`/`ReaderViewport.tsx` 都是 100 KB 级单文件，状态耦合很重，直接翻译会把对方的技术债带进来。
- **不要照搬 preload 的宽 API。** 任意路径读写/打开是对方最大的安全边界缺陷。
- **不要用 localStorage 存设置/笔记。** 本库 `%APPDATA%` 文件 + 原子写 + 5 份轮转更稳。
- **不要用 `html-to-image` 做长图。** 本库 WebView2 + CDP `captureBeyondViewport` 更可靠。
- **不要搬假二维码、模拟安装向导弹窗、浏览器回退分支。**
- **不要搬“放弃改动”按钮**（无确认直接回滚）。
- **吸顶章节面包屑不采用**（用户已明确不要，代码已移除）。
- **不要替换现有 HtmlSanitizer。** 对方的手写扫描器思路可参考，但本库已有大量回归测试；只借鉴规则清单。
- **20 套主题、Callout、TTS、5 种标注、命令面板、Aa 浮层、30+ 工具箱已具备**，不要重复实现。
- **不要对外照抄对方的 README 宣称**：EPUB 封面、PDF 强制浅色、TTS 自动恢复、5 份可恢复备份、32 个测试等均与实现有差距。

---

## 7. 建议落地路线

### 7.1 批次 1：低风险、当天可感知

1. `Ctrl+G` 行号直达（复用 `data-source-line` 与 `app.js:267`）。
2. `[TOC]` 占位符渲染 + 插入静态目录（`MarkdownRenderer.cs:264` 之后）。
3. 模板库（文件菜单 / 命令面板入口，`MainWindow.Edit.cs:56`）。
4. 状态栏日/夜 + 朗读按钮（`MainWindow.xaml:912-980`）。
6. 专注段落模式（WebView IntersectionObserver + CSS）。
7. 图片图注（Markdig 图片后处理）。
8. 补全 20 套主题 `pairId`（`themes.json`）。

### 7.2 批次 2：中等改动、需要设计

1. `Ctrl+H` 查找替换：先做“编辑态/IR 态替换源码”，阅读态提示切分屏，避免直接改渲染 DOM。
2. EPUB 封面/出版信息/扉页/上一章/下一章：`EpubReader.ReadMetadata` + manifest 封面 + `RenderEpubPage`。
3. 标签固定/拖拽排序：`MainWindow.Tabs.cs` + 持久化（恢复关闭已具备）。
4. 自动平滑滚动：`app.js` rAF + 宿主命令。
5. 导出 `.docx`（已实现：OOXML + altChunk 导入 HTML 快照）。
6. 幻灯片模式：模式菜单 + `body.slides` + 键盘导航。

### 7.3 本库自查（受对方缺陷启发）

1. **任务写回转义代码块误判**：`TaskListToggler.cs:17` 的 `\s*` 会匹配 4 空格缩进代码里的 `- [ ]`，而 Markdig 不会把它渲染成任务；建议加回归测试，并优先改用 Markdig TaskList 的源码 `Span`/行号定位。
2. **导出 HTML 的 CSP**：`app.js:2460` 为 `img-src * data: file:`，会放行远程图片；建议收紧到 `img-src data: file:`，或导出时把远程图替换为占位。
3. **安装器关联礼貌性**：`installer/MdViewer.iss:99-114` 直接写默认值，卸载删除；建议学对方 `BackupAndRegisterExt`/`RestoreExt`，先备份再只登记 `OpenWithProgids`。
4. **保存编码策略**：`AtomicFile.cs:54` 统一写 UTF-8；与对方同样会改变 GBK/UTF-16 源文件。建议明确产品策略（保留原编码或首次保存提示）。
5. **设置备份恢复**：`AppSettings.Backup` 已有真实 5 份轮转，但设置页只有“重置后的提示”；可加“从备份恢复”入口。
6. **导出清理清单**：PNG/HTML 导出前确认折叠代码、标注高亮、专注态、搜索命中、懒加载图片是否被正确保留/清理；本库 PNG 走 CDP，重点看“折叠代码是否导出为折叠态”。
7. **TTS 看门狗**：本库 `app.js:1883-1890` 同样只看 `speaking/pending`；建议记录最后进度时间，避免 `speaking=true` 但无进度时无限等待。

### 7.4 批次 3：单独设计

- **Wiki 双链 + 反链**：已用 Markdig inline 扩展 + 当前目录/书库扫描实现；后续可扩展为全库索引、别名表与反向链接缓存。
- **25 类 Callout 的视觉细分**：本库已有 25 个关键字/9 种视觉；若追求每类独立配色，按主题变量扩展，成本可控但收益一般。
- **完整 `.docx` 导出**：已用 OOXML + altChunk 实现（Word/WPS 打开会把 HTML 快照导入为正文）；若后续要求所有编辑器都能直接看到正文，再考虑 OpenXML SDK 逐块转换。

---

## 8. 附录

### 8.1 对方关键文件地图

| 文件 | 作用 | 值得看 |
| :--- | :--- | :--- |
| `src/core/markdownEngine.ts` | markdown-it 管线、Front Matter、Callout、任务写回、Pangu、表格、KaTeX/Mermaid/hljs、TOC/幻灯片/格式化 | 行号映射、任务写回、图注、Callout 元数据 |
| `src/core/sanitizer.ts` | 手写 HTML/XSS 消毒器 | 标签/属性白名单、URL 归一化、样式 denylist、任务 input 窄口子 |
| `src/core/security.ts` | 路径/链接/图片/版本策略 | `classifyLink` 五态、UNC 归一化、保留设备名 |
| `src/core/epubParser.ts` | EPUB 2/3 解析 | OPF/manifest/spine、nav/NCX、章节前缀、坏章容错 |
| `src/core/ttsEngine.ts` | 可靠 TTS 控制器 | 分段、runToken、offset、看门狗（含缺陷） |
| `src/core/storage.ts` | 设置/笔记/书签/备份/模糊搜索 | 设置校验夹取、批注重定位、备份轮转（无恢复） |
| `src/core/exportEngine.ts` | PDF/PNG/HTML/Word/富文本导出 | 导出清理与 CSP（含缺陷） |
| `src/App.tsx` | 主控制器、快捷键、标签/弹窗/保存流程 | 标签上限、关窗确认、会话恢复、快捷键上下文 |
| `src/components/ReaderViewport.tsx` | 阅读/分屏/IR/标注/查找/灯箱 | 选区气泡、批注气泡、右键菜单、进度的 DOM 实现 |
| `src/components/Sidebar.tsx` | 大纲/文件/笔记三页签 | 大纲跟随、笔记筛选/行内编辑、书库检索 |
| `electron/main.cjs` | 单实例、网络拦截、文件 I/O、打印、关联、更新 | 网络白名单、preload 暴露面、同步 I/O、关联策略 |
| `build/installer.nsh` | NSIS 每用户安装/关联备份恢复 | `BackupAndRegisterExt`/`RestoreExt` |

### 8.2 评审限制

- 本次为**静态只读审阅**，未在 Windows 上安装运行；涉及 Electron 打印、系统语音包、文件监听、注册表恢复的条目，建议真机复核。
- 行号基于压缩包内快照；本库源码当前工作区有未提交修改，行号以实际文件为准。
- “对方 bug”中带 ○ 的条目来自子代理静态审阅，虽已给出行号，仍建议按行号复核后再作为结论引用。
- 原始 zip 仍在 `src/MdViewer/docs/mdviewer.zip`；解压目录只用于本次审阅，未写入仓库。

### 8.3 复看方式

1. 将 `mdviewer.zip` 解压到仓库外的独立空目录。
2. 不要在该目录执行 `npm install` / `npm run dev` / Electron，除非你明确信任来源；静态阅读即可。
3. 优先看：`src/core/markdownEngine.ts`、`sanitizer.ts`、`storage.ts`、`ReaderViewport.tsx`、`App.tsx`、`electron/main.cjs`。
4. 对照本文第 3 节看“增量”，对照第 5 节看“避坑”。

---

**一句话总结**：这套代码的“产品感”和“交互覆盖”值得学，但工程可信度与交付完整性明显不足；对你最有价值的是 8 个增量功能、一批阅读交互细节、几条算法/安装器做法，以及一份已经替你踩过的坑清单。
