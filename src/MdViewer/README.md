# Markdown 阅读器 MdViewer

双击 `.md` 或 `.epub` 直接打开，排版按阅读优化（正文宽度可调、行高 1.7、代码块带语法高亮和复制按钮），
左边目录侧栏，`Ctrl+F` 页内搜索，能导出 PDF / HTML / 长图，**20 套主题随时切换**（含护眼米黄、报纸衬线），
数学公式、Mermaid 图表、脚注、Task list 都能正常渲染。

- **版本**：0.9.1
- **形态**：WPF 桌面程序，单文件 exe；带安装脚本（装到用户目录 + 开始菜单 + 文件关联）
- **数据目录**：`%APPDATA%\MdViewer\`（配置、标注书签、日志、WebView2 缓存、EPUB 解压、`--demo` 样例）
- **依赖**：.NET 10；渲染用 WebView2，需要本机有 WebView2 运行时（Win11 自带，装了 Edge 的 Win10 一般也有）
- **联网**：默认不联网。全程序只有三个地方会发请求 —— 你点「去下载 WebView2」、你在设置里点「检查更新」、
  你打开了「启动时检查更新」。md 里的远程图片会被 CSP 挡掉，不会偷偷加载

## 0.9.1：Wiki 双链 / 反向链接、真 .docx

| 分类 | 内容 |
| --- | --- |
| Wiki 双链 | `[[目标]]` / `[[目标|别名]]` / `[[目标#标题]]`；目标不存在时询问是否在当前目录新建；相对路径与省略扩展名都能解析 |
| 反向链接 | 阅读态文末列出引用当前文档的文件，显示相对路径与引用片段；点击直接打开来源文档 |
| Word 导出 | 升级为真正 OOXML `.docx`（`altChunk` 导入 HTML 快照）；Word / WPS 打开时会导入正文、表格、公式与代码高亮 |
| UI 细节 | 右下角日夜切换图标缩小到与其他状态栏图标一致的光学尺寸 |

## 0.9.0：第二批次（从 Electron 参考版搬运）

| 分类 | 内容 |
| --- | --- |
| 编辑效率 | 新增 `Ctrl+H` 查找与替换（区分大小写、逐个/全部替换）；分屏/IR 直接改源码，阅读态改内存源码后 `Ctrl+S` 保存；`Ctrl+G` 行号跳转（阅读态按比例、分屏态按行） |
| 文书导出 | 新增「导出 Word 文档（.doc）」：复用 HTML 快照，包成 Word 兼容格式 |
| 阅读体验 | 新增自动滚动（1x/2x/3x，滚轮/按键即停）；新增幻灯片演示 `Shift+F5`（按 `---` 或 H1/H2 分页，方向键/空格翻页，Esc 退出） |
| 标签页 | 新增标签固定、拖拽排序；固定标签排在最左，关闭其他时保留，状态跨会话恢复 |
| EPUB | 新增封面、出版社/日期/简介、扉页信息卡；每章底部新增「上一章 / 下一章」翻章导航 |
| 第一批回顾 | 模板库、`[TOC]`/`[[toc]]`、插入静态目录、专注段落、图片图注、状态栏日夜/朗读按钮 |

## 0.8.0：第一批（从 Electron 参考版搬运）

- 文件 → 从模板新建：空白 / 会议纪要 / 技术方案 RFC / 读书笔记 / 工作周报；命令面板同步接入。
- `[TOC]` / `[[toc]]` 在阅读/分屏预览渲染成目录卡片；编辑 → 插入静态目录。
- `Ctrl+G` 跳转到行；状态栏新增日/夜快切与朗读按钮。
- 视图 → 专注段落；描述性 alt 图片自动生成图注。

## 0.6.0：全量审计修复、Vditor IR 闭环、深色/Win11 UI 与阅读编辑升级

基于对 `MdViewer.Core`、前端资源、WPF 壳层与安装脚本的系统审计，0.6.0 一次性修复了全部 P0/P1 缺陷并补齐主流 Markdown 工具体验：

| 分类 | 主要变更 |
| --- | --- |
| 安全与数据完整性 | 修复关闭未保存文档的按钮语义反转（改为 `是=保存并关闭 / 否=丢弃 / 取消`）；修复 `NewWindowRequested` 绕过协议/危险后缀校验；修复 `ImagePathResolver` 百分号编码与混用斜杠绕过 UNC/SMB 拦截；修复 `HtmlSanitizer` 引号内属性误删、孤立 `<` 截断、无分号 HTML5 实体与 SVG 动画清洗；修复 `install.ps1` `New-Item -Force` 覆盖已有 `.md` 注册表子键；`AtomicFile` 改为 64 分片锁并区分 `JsonException` 与瞬态 `IOException`（不再误隔离健康配置文件） |
| Vditor IR 与分屏编辑闭环 | Vditor IR 传入 `preview.markdown.linkBase` 彻底打通相对路径图片加载，镜像内置 `mermaid.min.js` 打通 IR 图表渲染，修正 `setTheme` 三参数高亮切换、剥离 `ir-` 目录前缀、补齐 `replaceAssetLinks` 路径替换与导出 HTML 预览保留；分屏编辑器改为按行号 `[data-source-line]` 双向同步滚动、支持多行 `Tab/Shift+Tab`、支持撤回的文本插入与多图粘贴/拖放、动态按需加载 KaTeX/Mermaid/hljs、修复 `splitRatio` 归一化；新增 `Ctrl+N` 新建空白文档与草稿图片闭环 |
| 深色模式与 Win11 UI 升级 | 新增 `DwmHelper` 启用 Win10/11 沉浸式深色标题栏与 Win11 原生圆角；在 `Styles.xaml` 补齐 `ComboBox` / `CheckBox` / `RadioButton` 全深色控件模板与键盘焦点态；修正主窗体顶边 4px 拉伸热区、WebView2 暗色底色防闪白、未保存标签圆点 `●`、多屏负坐标记忆与最小化恢复、Toast 跟随主窗体生命周期、笔记逐行删除按钮、WCAG AA 主题对比度与 `monochrome`/`newsprint` 主题细节 |
| 主流阅读与效率功能 | 新增 GFM / Obsidian 风格 Callouts（`[!NOTE]` / `[!TIP]` / `[!IMPORTANT]` / `[!WARNING]` / `[!CAUTION]`）；新增本地文件夹全文检索；新增 Mermaid 灯箱点击放大与一键保存/复制 SVG；新增代码块自动换行开关；新增 `Ctrl+Shift+C` 复制为富文本（CF_HTML，适配 Word/飞书/微信）；新增中英混排字数与阅读时长估算；新增 `Ctrl+W` / `Ctrl+Tab` / `Ctrl+1..9` 标签快捷键；优化单实例空参数唤醒与 AltGr 快捷键兼容 |

## 0.5.8：结构性重构

这一版不动阅读功能，只把上一轮列出的结构性债做掉：

| 项 | 现在的结构 |
| --- | --- |
| MainWindow god class | 文档状态抽到 `MdViewer.Core/DocumentSession`（路径、模式、脏标记、seq、草稿、滚动比例集中管理，可单测）；WebView2 生命周期 / 虚拟域名 / postMessage / 导航 / Dispose 抽到 `WebViewHost`。MainWindow 的 partial 仍负责界面，但不再自己持有这两类状态 |
| 20 套主题三处重复 | 新增 `MdViewer.Core/Assets/themes.json` 单一数据源；`MarkdownTheme.cs` 加载它并生成 `MarkdownThemes.Css`，`MarkdownRenderer` 注入页面。`style.css` 里不再有 20 块主题变量，打印浅色覆盖也由同一份数据生成 |
| vendor 9.5MB / toolbox 3.7MB | 删除重复的顶层 KaTeX/hljs，阅读态改用 Vditor 自带的同一份；删掉 Vditor 的 ttf/woff、未用语言包、material 图标和多余 CSS。vendor 从 9.5MB 降到 8.0MB，local exe 从 15.5MB 降到 11.4MB。toolbox 仍是单文件离线页（不拆功能），改为 gzip 内嵌（3.6MB → 1.0MB）；第三方许可随 Release 附件发布 |
| 自动化测试缺 UI / app.js | 新增 `MdViewer.UiTests`（STA 加载 `Styles.xaml`、校验主题资源键）和 `src/MdViewer/PageTests`（Node + JSDOM：分屏输入、IR 兜底、导出 HTML 去脚本）。CI 同时跑 292 个 Core + 3 个 WPF + 3 个页面脚本 |

验证：`dotnet build` 0 warning / 0 error；三套测试全过；阅读 / IR / 公式 / 代码高亮 / 主题切换截图核对。

## 0.5.7 改了什么

第一轮是 UI 细节收口，第二轮按审计结果把结构性问题也处理掉了：

| 问题 | 现在的行为 |
| --- | --- |
| 状态栏右下角图标大小 / 风格不一，还套着原生复选框 | 四个图标统一 16×16、1.5 描边、26×22 热区；侧栏 / 宽屏改成纯图标开关，刷新图标缩到同一光学尺寸，多余的缩放手柄去掉 |
| 保存图标只在编辑时出现，看不出到底存没存 | 图标常驻状态栏：有未保存改动时用强调色、可点；已保存 / 只读时灰色、不可点，tooltip 直接写状态 |
| 标题按「菜单右边剩下的空间」居中，看着偏 | 改成按整个窗口宽度居中；长标题截断，窗口窄于 1000px 时收起标题组 |
| 标签栏最左边留 8px 空白 | 标签从窗口左边缘开始；菜单、标签、状态栏的左内边距统一，照着 VS Code 的紧凑感收 |
| 最大化后任务栏盖住底部状态栏 | 最大化按当前显示器的工作区算，状态栏始终露在任务栏上方；窗口跑到屏幕外时自动回到居中 |
| 一进「即时渲染」就显示「有未保存改动」 | 以 Vditor 初始化后的序列化值为基准，不再把 Markdown 规范化差异当成用户改动 |
| 即时渲染里的表格只有内容宽度 | 表格恢复全宽，和阅读态一致 |
| 旧工具栏 / 「更多」菜单 / 皮肤列表等死代码 | 整块删除；模式菜单改为锚在顶部「模式」项，`Ctrl+Shift+M` 不会落到隐藏控件上 |
| 即时渲染保留两套实现 | 只保留 Vditor 一套；旧 textarea 块编辑 JS/CSS 全部删除，Vditor 加载失败时显示源码兜底 |
| 保存会在用户文档旁生成 `.md.bak` | 用户文档改为不备份的原子写入；配置 / 缓存仍然保留 `.bak` |
| HTML 清洗器事件属性区分大小写，导出 HTML 又删掉 CSP | 事件属性 / `srcdoc` 改为忽略大小写，style 值重新转义；导出保留最小 CSP（`script-src 'none'`） |
| 保存 / 预览 / EPUB 切换的竞态 | 预览有版本号、模式切换有重入闸、EPUB 的 `seq` 由调用方传入；保存会让在途预览作废 |
| 渲染 / 读盘全在 UI 线程 | 打开、重新读取、分屏预览的 Markdig 渲染移到后台线程；大文档不再卡半秒 |
| WebView2 虚拟域名只增不减、关闭不释放 | 每次 Render / 开 EPUB 前清掉上一个 host，关闭窗口时 Dispose |
| 帮助窗口仍用 IE WebBrowser | 换成 WebView2，支持暗色和现代 CSS |
| 设置里「启动恢复上次文档 / 朗读语速」只有字段没有 UI | 设置 → 阅读补上开关和 0.5～2.0× 语速下拉 |
| 安装脚本 5.1 下关联备份静默失效、卸载半途、临时目录不清理 | 加 `#Requires -Version 7.0`；备份先合并再写、只在自己接管默认值时写 Content Type；卸载先停进程；安装走 `.new → .old → 就位` 并清理 stage |
| 发布链 0.5.4–0.5.7 没有 Release | 0.5.7 打 tag 走 CI 发 Release；README 的版本 / 测试数 / 体积按实际值更新 |

验证：`dotnet build` 0 warning / 0 error；`dotnet test` **286 条全过**；界面截图核对阅读 / 分屏 / 即时渲染 / 深色 / 780px 窄窗 / 最大化六种状态。

> 下面的 0.5.5 / 0.5.4 / 0.5.3 / 0.5.2 / 0.5.1 / 0.5.0 / 0.4.0 是历史版本记录，保留用于回溯；当前行为以本节、功能一览和使用说明为准。

## 0.5.5 补完了 P2/P3

| 问题 | 现在的行为 |
| --- | --- |
| 点 md 里的相对链接会直接启动本地 exe/脚本 | `.exe/.bat/.ps1/.lnk` 等一律拦截；没有扩展名的先问一句，其余才交给系统 |
| 表格排序后标注跑到别的行 | 排序后重新量一遍标注位置，按 Id 写回 `notes.json` |
| 关灯箱又发一次图片请求 | 改成 `removeAttribute('src')` |
| 长文档滚动每帧都在查标题、发章节消息 | 标题节点缓存，章节只在变化时上报 |
| 页面初始化失败一律提示"没装 WebView2" | 先检查运行时是否真的存在，已存在时提示"初始化失败"并给日志路径 |
| 冷启动时双击第二个文件可能没反应 | 最多重试 6 次；仍失败会明确提示，不再静默退出 |
| 阿拉伯语/希伯来语整篇按 LTR 排 | 块级元素用 `unicode-bidi: plaintext`，表格排序改用系统 locale |
| 大 Mermaid 图被缩到看不清 | 保留原始尺寸，容器横向滚动；打印时再收回去 |
| 没有 BOM 的 UTF-16 文档乱码 | 按 NUL 字节分布猜 LE/BE |
| 多线程同时写 settings（理论上） | 同一路径串行化，临时文件带随机后缀 |
| 大量 `<script` 会让清洗器回溯卡住 | 整块元素改为线性扫描删除，不再用 `.*?` 回溯 |
| `style=position:fixed`（不带引号）能盖住界面 | 行内样式解析支持无引号值，遮罩属性照样剥掉 |

## 0.5.4 修了什么（2026-11-28 通读评审后的一轮修复）

| 问题 | 现在的行为 |
| --- | --- |
| 点过正文后 Ctrl+F / F5 / F11 / Alt+← 全部失效 | 加了低级键盘钩子（只在本程序前台时生效），正文焦点下快捷键照常可用；Ctrl+Shift+E 也不会再被 Ctrl+E 抢走 |
| 两条以上标注错位/丢失 | 重写标注回放：一次扫描、按区间落位，重叠只保留前一条；跨代码块选区的引文不再混入"复制"按钮文字 |
| 切主题后 Mermaid 图退化成源码 | 按 `data-src` 重画，并清掉 mermaid 的 `data-processed` 标记 |
| GBK 文档全是乱码 | `Encoding.GetEncoding(18030)` 不是合法代码页（应为 54936），已修正并补了 GBK 用例 |
| 导出 HTML 丢公式/图表/代码高亮/字体 | 改成快照当前已渲染的 DOM：KaTeX 节点、内联 SVG、hljs 着色直接带出去，并把 KaTeX 样式与字体转 data URI 内联 |
| 打印/导 PDF 时长代码行被裁 | 打印样式里 `pre`/`pre code` 强制换行 |
| 导出成功通知被 WebView2 盖住 | Toast 改成 Popup（独立顶层窗口），`正在解析 EPUB` 期间先隐藏正文 |
| 卸载后 .md 关联被写坏 | 卸载时删除空的默认值，并清掉安装时写的 `Content Type` |
| F11 退出后仍宽屏、目录消失 | 退出无干扰时还原进入前的宽屏/目录状态；zen 的 `"0"` 也能真正关掉 |
| 切文档/关窗口时阅读位置被清零 | 页面定期回报滚动比例，切文档/关窗口同步落盘；关窗不再用 `async void` 抢时间 |
| 打开以 `---` 分隔线开头的文档会丢正文 | front matter 必须至少有一个 `key:` 才认 |
| EPUB 单引号属性可注入整页假 UI | URL 重写后转义属性值，并在重写后再清洗一次；章节读取也加了大小上限 |
| 清洗器把正文/代码里的 `onerror=` 删掉 | 改为逐标签处理，只改标签内部；同时支持 `src="x"onerror=` 这类缺空格写法、剥掉能盖住界面的行内样式 |
| 深层嵌套文档打不开且无提示 | Markdig 抛异常时退回纯文本显示并给出提示 |
| 含 UNC 图片的文档卡 20 秒 | `\\host\share` 按远程处理，不再在 UI 线程探测网络 |
| 缓存 `.bak` 越堆越多 | 渲染缓存清理时一并删掉孤儿 `.bak` |

## 0.5.3 改了什么

| 改动 | 说明 |
| --- | --- |
| 检查更新不再调用 GitHub API | 现在只拼一条地址：`https://github.com/<仓库>/releases.atom`。走网页边缘，不占「匿名查询每小时 60 次」的配额，也就不会再出现「GitHub 拒绝了请求（查询太频繁）」 |
| 下载地址同样直接拼 | `.../releases/download/<tag>/MdViewer-<版本>-portable.exe`，不问接口要，按 CI 的命名约定拼出来就能下 |
| 删掉整套 JSON 解析 | `PickBest` 那一串代码和 8 条只测 JSON 的用例一并移除 |

代价：RSS 没有附件清单、也没有预发布标记，所以发版时**产物文件名不能改**，预发布会被当成正式版。

## 0.5.2 修了什么

| 问题 | 现在的行为 |
| --- | --- |
| 「检查更新」报「GitHub 拒绝了请求（查询太频繁）」 | GitHub 的匿名 API 每小时只给 60 次，共用代理的出口 IP 很容易一早就用光。这一版加了 RSS 备用通道（被限流时改读 `releases.atom`）；0.5.3 起主路也走 RSS，API 完全不碰了 |

RSS 里没有更新说明正文和安装包大小这两样，所以更新对话框只显示版本号、发布页链接和下载按钮。

## 0.5.1 修了什么

| 问题 | 现在的行为 |
| --- | --- |
| 点了暂停，声音还在读 | 不再依赖 `speechSynthesis.pause()`（它在 WebView2 上经常不生效）。暂停 = 取消当前语句并记住读到第几段第几个字，继续时从那个字接着念 |
| 暂停后状态栏还写着「● 朗读中」 | 三种状态分开显示：`● 朗读中` / `已暂停` / `朗读结束` |
| 换文档、关标签、关窗口，旧文档还在念 | 页面重载前、回到欢迎页、退出程序时都会先停掉朗读 |
| 偶尔按钮卡在「朗读中」不动 | 加了看门狗：连续 5 秒引擎既不在说也没有排队，就当读完了，自动收尾 |

## 0.5.0 做了什么

三个批次一起上，目标是"能当主力阅读器用"：

| 功能 | 说明 |
| --- | --- |
| 壳色跟着主题走 | 每套主题自带底色 / 文字色 / 边线 / 卡片色，窗口、侧栏、工具栏、按钮全部由它派生（36 个资源键）。切主题不再是"只换一个按钮颜色" |
| 主题从 10 套到 20 套 | 新增 One Light、Catppuccin Latte / Mocha、Gruvbox Light / Dark、Rosé Pine Dawn、Tokyo Night、Everforest Dark、高对比、纯黑白 |
| 主题缩略图 | 设置里的主题下拉带小色板（底色 + 边线 + 强调色），不用逐个试 |
| 字体可选 | 正文 / 代码 / 标题三个字体槽，下拉列系统字体也能直接敲名字；留空就跟随主题 |
| 定时换肤 | 设置里指定时间段（比如 19:00 → 07:00），到点自动切深色，跨夜支持；只覆盖显示，不改你的明暗偏好 |
| 无干扰阅读 | `F11` 收掉工具栏 / 状态栏 / 侧栏，只留正文，顺带打开宽屏；`Esc` 退出 |
| 外部程序编辑 | `Ctrl+Shift+E` 用 VS Code / Typora / Notepad++ / Sublime 打开当前文件（可指定，找不到退记事本） |
| 多标签 | 单 WebView 多文档，标签栏可中键关闭、右键菜单；重启恢复上次开着的标签 |
| 文件树侧栏 | 指定一个文件夹当书库，递归列 `.md` / `.epub`，改文件自动刷新（防抖 900ms） |
| 标注与书签 | 选中正文弹出气泡（高亮 / 批注 / 朗读）；书签记住位置和当时章节名；存在 `notes.json`，按文档聚合 |
| 朗读 | `Ctrl+Shift+R` 从当前位置念下去，语速可调，念到的段落会高亮 |
| 数学公式 | KaTeX 0.16.11，`$...$` 行内、`$$...$$` 块级，矩阵 / 积分 / 多行对齐都行 |
| Mermaid 图表 | Mermaid 11.4.1，流程图 / 时序图 / 类图 / 状态图，配色跟着主题变量走 |
| 代码高亮 | 换成 highlight.js 11.10，语言覆盖比原来多，色板仍然走主题变量 |
| front matter 信息卡 | 文档头的 YAML 变成一张卡（标题 / 作者 / 日期 / 标签），只显示读者关心的字段 |
| 导出长图 | `Ctrl+Shift+S` 整页 PNG，走 DevTools 的 `captureBeyondViewport`；超长自动降采样而不是失败 |
| 表格 | 点表头三态排序（升 / 降 / 还原），行数多的表纵向 sticky 表头 |
| 图片灯箱 | 点图放大，滚轮缩放、拖动、双击还原、`Esc` 关闭 |

三方库（KaTeX / Mermaid / highlight.js，共 3.2MB）是**内嵌资源**：首次运行释放到缓存目录，
页面按需 `<script src>` 加载。仍然零联网，也不会让每篇文档都背 3MB。

## 0.4.0 做了什么

| 功能 | 说明 |
| --- | --- |
| 10 套主题 | GitHub 浅 / GitHub 深 / Vue 绿 / Solarized 浅 / Solarized 深 / 护眼米黄 / 报纸衬线 / Nord / Dracula / One Dark。工具栏面板一键切换，**只换 CSS 变量不重渲染**，滚动位置不跳 |
| 界面跟着主题走 | 每套主题自带主色，「打开」按钮、目录选中项、进度条跟着变；不再出现深色正文配刺眼浅色按钮 |
| 浅深各选一套 | 设置里可以分别指定「浅色时用哪套」「深色时用哪套」，两个下拉各自只列对应明暗的主题 |
| 跟随系统实时生效 | 挂 `SystemEvents.UserPreferenceChanged`，Windows 切深浅后窗口立刻跟着变，不用重启 |
| 主题包结构 | 配色写在 `style.css` 的 `html[data-theme="<id>"]` 变量块里，主题清单在 `MarkdownTheme.cs`，加一套主题 = 加一块变量 + 加一条元数据 |

## 阅读 / 分屏 / 即时渲染

- **阅读**：默认模式，只读；目录、标注、朗读、导出都可用。
- **分屏**：左边源码 `textarea`，右边实时预览（400ms 防抖）。
- **即时渲染**：单屏 Typora 式直接编辑，正文由 Vditor 接管；点正文即可改，Markdown 标记即时排版。旧版的 textarea 块编辑路径已经删除；Vditor 加载失败时显示源码兜底。
- 顶部 **模式** 菜单单选，`Ctrl+Shift+M` 打开同一个菜单；状态栏左侧显示当前模式。
- 保存图标常驻状态栏：有未保存改动才亮起、可点；已保存 / 只读时灰色、点不动。用户文档不生成 `.md.bak`。

## 功能一览

| 功能 | 说明 |
| --- | --- |
| 自动刷新 | 文档被别的程序（编辑器、git、同步盘）改动后自动重新渲染，并保持你读到的那一行。可在设置里关 |
| 手动刷新 | 状态栏刷新图标 / `F5` / **视图 → 重新读取** |
| 记忆阅读位置 | 同一篇文档下次打开直接跳回上次读到的位置 |
| 最近打开 | **文件 → 最近打开**（`Ctrl+E`）：搜索过滤、↑↓ 选择、Enter 打开、Del 移除、缺失文件置灰；起始页也有最近列表 |
| EPUB | 支持 EPUB 2/3：解析 OPF、nav/ncx 两种目录、按 spine 顺序合并章节、图片走本地虚拟域名加载 |
| 目录过滤 | 侧栏大纲顶部输入关键字只留匹配标题，回车跳到第一条，`Esc` 清空 |
| 设置窗口 | 外观（深浅模式、浅色/深色各用哪套主题、字号、字体、正文宽度）、阅读（自动刷新、记忆位置、目录、启动恢复、朗读语速、定时换肤、外部编辑器）、文件关联、更新、重置、关于 |
| 恢复默认设置 | 设置 → 重置：外观与阅读开关回到出厂值，最近打开、阅读位置、窗口大小、打开过的标签保留；重置前自动备份 `settings.json`（留最近 5 份） |
| 自动更新 | 从 GitHub Release 取最新版本，下载后原地替换并重启；仓库地址可在设置里改 |
| 前进后退 | `Alt+←` / `Alt+→`，对应 **文件 → 上一份 / 下一份**；菜单项会按历史状态启用/禁用 |
| 阅读 / 分屏 / 即时渲染 | 顶部 **模式** 菜单单选；分屏左源码右预览，即时渲染由 Vditor Typora 式直接编辑，`Ctrl+Shift+M` 打开同一菜单 |
| Web 工具箱 | **工具 → 打开 Web 工具箱**，把内嵌的单文件 HTML 释放到 `%LocalAppData%\MdViewer\web\toolbox.html`，用默认浏览器打开（JSON / 编解码 / JWT / 哈希 / 时间戳 / 正则 / UUID / 颜色 / 二维码）。纯前端离线运行，也可以直接在网页版用同一套 |
| 两种发布 | `local` 约 11.4 MB（依赖本机 .NET 10）/ `portable` 约 62.9 MB（自带运行时） |

## 安装到本机

```powershell
.\src\MdViewer\install.ps1
```

默认 `-Mode auto`：本机有 .NET 10 桌面运行时就用约 11.4 MB 的精简版，没有就用自带运行时的便携版。

```powershell
.\src\MdViewer\install.ps1 -Mode portable   # 强制便携版
.\src\MdViewer\install.ps1 -NoDesktop       # 不放桌面快捷方式
.\src\MdViewer\install.ps1 -KeepExisting    # 不抢 .md 默认程序，只加右键菜单
.\src\MdViewer\install.ps1 -Uninstall       # 卸载（会还原被顶掉的关联）
```

装之前会把原来的默认关联合并写进 `%APPDATA%\MdViewer\assoc-backup.json`，卸载时还原；安装 / 卸载都要求 PowerShell 7（脚本里有 `#Requires -Version 7.0`）。
只写 HKCU，不需要管理员。

## 只想要 exe

```powershell
.\src\MdViewer\publish.ps1              # 两个都出，放在 dist\
.\src\MdViewer\publish.ps1 -Mode local  # 只出 local
```

| 产物 | 大小（约） | 适用 |
| --- | --- | --- |
| `MdViewer-<版本>-local.exe` | 11.4 MB | 自己的机器（已装 .NET 10 桌面运行时） |
| `MdViewer-<版本>-portable.exe` | 62.9 MB | 发给别人，任何 Win10/11 双击就跑 |

两个都是真正的单文件：没有 dll、没有 runtimes 目录。

## 改完代码想立刻用上（本地开发）

别用「检查更新」——那是发给别人用的。改完源码直接跑：

```powershell
.\src\MdViewer\devrun.ps1
```

四步：编译单文件 → 关掉正在跑的实例 → 把安装目录里的 exe 走 `.new → .old → 就位` 替换 →
带着刚才那个文档重新打开。

```powershell
.\src\MdViewer\devrun.ps1 -NoStart        # 只覆盖，不启动
.\src\MdViewer\devrun.ps1 -File .\a.md    # 指定打开哪个文件
.\src\MdViewer\devrun.ps1 -Portable       # 编自带运行时的 portable 版
```

- 只替换一枚 exe：不碰注册表、不碰快捷方式、不碰 `.md` 关联，装一次 `install.ps1` 之后一直有效
- 覆盖前把旧版改名成 `MdViewer.exe.old`，新版起不来就把它改回 `MdViewer.exe` 退回去；新版启动后不会自动删 `.old`
- 默认编 local，十来秒。成品约 11.4 MB —— 20 套主题、KaTeX、Mermaid、highlight.js、Vditor 都嵌在里面
- 默认**不**勾「启动时检查更新」，所以本地版不会自己弹新版本提示

## 快捷键

| 按键 | 作用 |
| --- | --- |
| `Ctrl+N` | 新建空白文档 |
| `Ctrl+O` | 打开文件 |
| `Ctrl+S` | 保存 |
| `Ctrl+W` | 关闭当前标签 |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | 下一个 / 上一个标签 |
| `Ctrl+1` ~ `Ctrl+9` | 切换到第 1～9 个标签 |
| `Ctrl+E` | 最近打开面板 |
| `Ctrl+F` | 页内搜索（Enter 下一个，Shift+Enter 上一个，Esc 关闭） |
| `Ctrl+P` | 导出 PDF |
| `Ctrl+Shift+S` | 导出长图（整页 PNG） |
| `Ctrl+Shift+C` | 复制为富文本（CF_HTML，适配 Word / 飞书 / 微信） |
| `Ctrl+Shift+E` | 用外部程序编辑当前文件 |
| `Ctrl+Shift+R` | 朗读 / 暂停 / 继续 |
| `Ctrl+Shift+B` | 在当前位置加书签 |
| `Ctrl+Shift+M` | 打开模式菜单 |
| `F5` | 重新读取当前文件 |
| `F11` / `Esc` | 无干扰模式开关 |
| `Ctrl+,` | 设置 |
| `Ctrl+T` | 显示/隐藏侧栏 |
| `Ctrl+Shift+W` | 宽屏开关（正文铺满窗口 + 收起目录，看多列表格用） |
| `Ctrl+Shift+D` | 浅色/深色快切（在同一套主题的明暗版本之间） |
| `Ctrl+加/减`、`Ctrl+滚轮` | 正文字号 |
| `Ctrl+0` | 字号回 16 |
| `Alt+←` / `Alt+→` | 上一份 / 下一份文档 |

标签栏：中键关闭，右键菜单有「关闭 / 关闭其他 / 打开所在文件夹」。

## 自检

```powershell
.\src\MdViewer\bin\Release\net10.0-windows\MdViewer.exe --snapshot out.png 文档.md
```

会输出两张图：`out.png`（WPF 界面部分）和 `out.page.png`（WebView2 正文区域，
用浏览器自己的 `CapturePreviewAsync` 截，WPF 的 `RenderTargetBitmap` 截不到原生子窗口）。

其他命令行参数：`--demo` 生成并打开样例、`--help`、`--make-shortcut <lnk>`。这些都不弹窗，
结果写到 `%APPDATA%\MdViewer\cli-result.txt`，方便脚本调用。

## 内存占用

WebView2 是 Chromium 内核，代价在这里。实测（Win11 / 16 进程桌面）：

| 状态 | 进程数 | 工作集 |
| --- | --- | --- |
| 启动后没打开文件 | 1 | ~94 MB |
| 打开一篇文档 | 7 | ~426 MB |

启动时**不会**创建 WebView2 —— 只有真要显示内容时才建，所以「打开程序丢在那里」的成本是 94 MB。
传进去 13 个 Chromium 参数关掉了联网、后台更新、崩溃上报等常驻组件，但渲染进程组本身省不下来，
这是浏览器架构决定的，调参只能省 10 MB 左右。

## 已知边界

- **EPUB 不支持书里的原始 CSS**：出版社的固定版式（6 寸屏的死值字体、分栏、竖排）会丢掉，
  统一用本程序的排版规则。图片、表格、代码块、脚注都保留。
- **EPUB 是整本拼一页**：上百章的大书首次打开会慢一点（解压 + 合并），之后走缓存。
- **加一套主题的成本**：只改 `MdViewer.Core/Assets/themes.json` 一条（id / 名称 / 明暗 / 配对 / 说明 / 一组 CSS 变量）。`MarkdownThemes.Css` 自动生成，`style.css` 和打印块不再需要同步改。
- **标注按字符偏移存**：正文改动后偏移会漂，程序会用当时选中的原文在全文里重新搜一次定位；
  原文也被改了的那条会跳过（不破坏排版），但那条高亮就看不见了。
- **朗读用系统自带的语音**（SAPI / OneCore）。中文得系统里装了中文语音包，否则会念成英文腔或没声音。
- **长图有像素上限**：整页超过 16000px 会自动降采样（最小 0.25 倍），宁可小一点也不让整张失败。
- **`local` 版换机器要装运行时**：发给别人请用 `portable`。
- **自动更新需要仓库里有 Release**，并且附件里要有 `.exe`。tag 必须带 `mdviewer-v` 前缀（如 `mdviewer-v0.6.0`）；自动更新只在带该前缀、且标题/标签含 `MdViewer` 的 Release 里找最新一条。
- **公式 / 高亮只有一份**：阅读态和即时渲染都用 `vendor/vditor/dist/js` 下的 KaTeX / highlight.js（Vditor 4.0.1 自带版本），不再维护两套；顶层 `vendor/katex`、`vendor/hljs` 已删除。
- **导出 HTML 的图片是相对路径**（EPUB 导出则指向本机缓存），分享时要连图片一起拷；导出文件带最小 CSP，脚本被禁止。
- **导出跟着宽屏走**：宽屏模式下导出 HTML 铺满浏览器窗口、导出 PDF 用 A4 横向；普通模式是 880 阅读栏 + A4 竖版。

## 开发

```powershell
dotnet build src/MdViewer/MdViewer.csproj
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj     # 307 条 Core
dotnet test  src/MdViewer/MdViewer.UiTests/MdViewer.UiTests.csproj # 3 条 WPF 资源
npm ci --prefix src/MdViewer/PageTests
npm test --prefix src/MdViewer/PageTests                           # 10 条页面脚本
.\src\MdViewer\compress-toolbox.ps1                                # 改完 web 工具箱后重新压缩
```

工程结构：`MdViewer`（WPF 界面）/ `MdViewer.Core`（纯逻辑，不引用 WPF）/ `MdViewer.Tests`（xUnit Core 单测）/ `MdViewer.UiTests`（xUnit WPF 资源测试）/ `PageTests`（Node + JSDOM 页面脚本测试）。
Core 里的东西都能脱离界面测试：Markdown 渲染、HTML 清洗、EPUB 解析、最近列表、设置迁移、版本比较、
front matter、标注存储、阅读字数与时长统计、第三方库释放。

文档会话状态在 `MdViewer.Core/DocumentSession`（路径 / 模式 / 脏标记 / seq / 草稿 / 滚动比例），
WebView2 生命周期在 `MdViewer/WebViewHost`（创建、虚拟域名、postMessage、导航、Dispose），
Win10/11 深色标题栏与圆角在 `MdViewer/DwmHelper`；MainWindow 的 partial 只负责界面编排。

主窗口按职责拆成 partial：`MainWindow.xaml.cs`（打开/渲染/滚动）、`.Commands.cs`（命令、拖放、导出、复制富文本）、
`.Shortcuts.cs`（WPF 与页面统一快捷键路由）、`.MenuBar.cs`（顶部菜单状态同步）、`.Recent.cs`（最近打开面板）、
`.Reading.cs`（字体、无干扰、外部编辑、朗读、导出长图）、`.Annotations.cs`（标注书签）、
`.Tabs.cs`（多标签与标签快捷键）、`.Folder.cs`（文件树与本地全文检索）、`.Shell.cs`（侧栏页签、多文件拖入、定时换肤）、
`.Edit.cs`（模式 / 新建 / 保存 / 图片）、`.ModeMenu.cs`（模式菜单）、`.Caption.cs`（自绘标题栏）、
`.Toast.cs`（浮层通知）、`.Toolbox.cs`（内嵌 Web 工具箱解压释放）、`.Watch.cs`（文件监听自动刷新）。

`HelpWindow` 用 WebView2 渲染 `Assets/help.html`；`--snapshot` 是自检截图钩子，不是用户功能。

改界面前可以先跑一次自检截图（见上），`src/MdViewer/samples/` 下有两篇覆盖全部新功能的样例文档。

细节踩坑见 [docs/开发记录.md](docs/开发记录.md)，面向使用的说明见 [docs/使用说明.md](docs/使用说明.md)。
第三方组件的完整许可文本见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)，每个 Release 也附带同一份。
