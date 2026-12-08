# MdViewer 编辑能力扩展 Plan（Phase 1）

> **目标**：把 MdViewer 从「纯阅读器」扩成「阅读优先 + 三态编辑面」工具。现有零联网、单文件 exe、
> 20 套主题、目录、标注、朗读、EPUB、导出全部保持可用。
> **状态**：方案已定。实施者不要改方向、不要重新评估技术选型，按本文件做。
> **范围**：Phase 1 = 阅读 + 分屏 SV + 图片本地存储。Phase 2（IR 单屏即时渲染）本轮不做，只占位。

---

## 1. 产品定位与 UI 规定（先读这节）

**不是 Obsidian。** 只借它「每篇笔记一个附件目录」这一个习惯。
不做 Obsidian 式工作区：无双链、无关系图谱、无多窗格、无右侧属性面板、无命令面板、无云同步/账号/协作。

三态来源：**阅读态 = MdViewer 现状**；**分屏态 = VS Code 布局**；**IR 态 = Typora/MarkText 手感（本轮占位）**。

### 1.1 骨架（沿用现状，不重做）
- 顶部工具栏 + 左侧目录/文件树侧栏 + 主内容区 + 底部状态栏，四块位置不变
- 主题变量全覆盖：新增的源码编辑区也走主题 `--font-code` 等变量，不另起配色
- 只增加三个控件：「模式」「保存」「插入图片」，放工具栏右侧
- 字号/间距/圆角沿用 `docs/共享约定.md`（正文 13~14、说明 12、内边距 16、圆角 8）

### 1.2 三态与模式按钮
| 态 | 界面 | 行为 |
| --- | --- | --- |
| 阅读（默认） | 与现在完全一致，打开即排版正文，左侧目录 | 只读；标注/搜索/朗读/导出照常；正文不接受输入 |
| 分屏 SV | 主内容区左右对半：左源码 `textarea`（等宽字体），右 `.markdown-body` | 源码改动防抖 400ms 重渲染；滚动按比例同步；中间可拖分隔条并记住比例 |
| IR | 单栏，标记自动隐去 | **本轮只做占位提示** |

- 模式按钮文字直接标当前状态，如「模式：阅读」，不要只放图标
- 点击循环：阅读 → 分屏 →（IR 提示「单屏即时渲染将在下个版本开放」）→ 阅读
- 快捷键 `Ctrl+Shift+M`；切换时保存并恢复滚动比例（复用现有 `scrollRatio` 通道）
- 切到 IR 只显示一条提示，不留半坏界面

### 1.3 图片入口
- 两个入口：工具栏「插入图片」选本地文件；源码区 `Ctrl+V` / 拖入图片
- 两者统一走 `ImageStore`，落盘后把 `![](相对路径)` 插到光标处
- 状态栏显示「已保存 / 有未保存改动」和当前模式

---

## 2. 已定设计决策（照做，不要再讨论）

| 项 | 决策 |
| --- | --- |
| 技术路线 | 分阶段。Phase 1 几乎全复用现有代码；左侧源码用 WebView2 内 `<textarea>`，**不引** Monaco / CodeMirror / Vditor |
| 图片目录 | `<文档名>.assets/`，与 md 同级；每篇笔记独立一个文件夹 |
| 图片命名 | `paste-yyyyMMdd-HHmmss.png`，同秒冲突加 3 位序号 |
| 草稿/未保存 | 图片先落 `%TEMP%\MdViewer\drafts\<draft-id>\assets\`；保存/另存为时整体搬到目标 md 旁 |
| 保存/另存为 | 搬 assets 目录 → 正则替换 md 路径前缀 → 原子写盘（`AtomicFile`）→ 恢复文件监听 |
| 导出 | 图片走已有 `ImageRewriter.ToDataUri` 内联，导出物不依赖本地文件 |
| IR（Phase 2） | 优先自研 contenteditable + 块映射；成本失控再评估 Vditor IR 并对齐主题。开工前单独出 plan |

---

## 3. 任务清单（按依赖顺序；每项完成标准见「✅」）

```
T1 Core ImageStore ──→ T2 页面骨架 ──→ T3 模式切换 ──→ T4 图片链路 ──→ T5 保存迁移 ──→ T6 IR 占位
 (纯逻辑+单测)        (BuildPage/app.js)   (宿主 partial)   (paste/drop)    (Ctrl+S/另存)     (提示)
```
T1 与 T2 可并行；T3 依赖 T2；T4/T5 依赖 T1 + T3；T6 独立。

### T1. Core：图片写入侧 `ImageStore`
新文件：`src/MdViewer/MdViewer.Core/ImageStore.cs`（纯逻辑，不引用 WPF）

- `SaveImage(byte[] bytes, string extension, string docPathOrNull, string draftId)` → 返回**相对路径字符串**
  - `docPathOrNull` 有值 → 落 `<dir>/<name>.assets/`
  - 为空（草稿）→ 落 `%TEMP%/MdViewer/drafts/<draftId>/assets/`
  - 文件名 `paste-yyyyMMdd-HHmmss[-NNN].<ext>`；同秒冲突加序号
  - 写盘用 `AtomicFile` 风格：先写 .tmp 再 rename，失败不留半个文件
- `PromoteDraftAssets(string draftId, string targetMdPath)` → 草稿 assets 整目录搬到
  `<targetDir>/<targetName>.assets/`，返回路径映射（旧相对路径 → 新相对路径）供调用方替换 md
- `CleanupDraft(string draftId)` → 删除临时草稿目录（导出后可清理）
- `IsSafeImageExtension(string ext)` → 只放行 png/jpg/jpeg/gif/bmp/webp；**拒绝 svg**（脚本注入风险）
- 复用 `ImagePathResolver.IsUnderRoot` 防路径越界；`ImageRewriter.MimeOf`

✅ 完成标准：新文件 `MdViewer.Tests/ImageStoreTests.cs` 覆盖——落盘位置正确、同秒不重名、
草稿搬迁后路径映射正确、非法扩展名被拒、越界路径被拒；`dotnet test` 全绿。

### T2. WebView2 页面：编辑区骨架
文件：`src/MdViewer/MdViewer.Core/Assets/app.js`、`MarkdownRenderer.cs`（`PageOptions` / `BuildPage`）

- `PageOptions` 增加 `Editable`、`Mode`（`read`/`split`/`ir`）、`SourceText`
- BuildPage 在 split 模式渲染两栏：左 `<textarea id="source">`（源码用 `WebUtility.HtmlEncode` 转义后预填），
  右现有 `.markdown-body`
- **保留** CSP / nonce / 主题变量 / KaTeX / Mermaid / hljs 机制，不破坏零联网
- app.js 增加：
  - `insertAtCursor(text)` → 往 textarea 光标处插入字符串
  - `bindSourceInput()` → 源码变化 postMessage `sourceChanged`（宿主侧 400ms 防抖重渲染）
  - `syncScroll()` → 源码滚动按比例映射到预览（简单百分比即可）

✅ 完成标准：split 模式页面能显示源码与渲染两栏；改源码后预览按 400ms 防抖更新；
阅读态页面与改动前逐字节一致（除新增分支外无回归）。

### T3. 宿主：三态切换命令
文件：新建 `MainWindow.Edit.cs`（partial），必要处小改 `MainWindow.xaml` / `MainWindow.xaml.cs`

- `CurrentMode` 字段；模式按钮与 `Ctrl+Shift+M` 循环切换
- 切换时：保存当前滚动比例 → 重新 Render 对应模式页面 → 恢复滚动位置
- 三个新控件放工具栏右侧，文字随模式更新

✅ 完成标准：三态可循环；切换后滚动位置接近原处；IR 态显示占位提示而非坏界面。

### T4. 宿主：图片粘贴 / 拖入链路
文件：`MainWindow.Edit.cs`、`app.js`

- app.js 监听 textarea 的 `paste` / `drop`：有图片 → `postMessage('pasteImage', { base64, ext })`，阻止默认二进制插入
- 宿主 `Core_WebMessageReceived` 加 `pasteImage` 分支：Base64 解码 → `ImageStore.SaveImage` →
  `PostWebMessageAsJson({ kind: 'insertText', payload: '![](相对路径)' })` → app.js 调 `insertAtCursor`
- **阅读态正文的 paste 不拦截**，保持现有标注行为
- 「插入图片」按钮：宿主打开文件对话框 → 读字节 → 走同一 `ImageStore` 链路

✅ 完成标准：分屏左栏粘贴截图 → 落 `<名>.assets/`、md 出现相对路径、预览立刻可见；阅读态粘贴行为不变。

### T5. 宿主：保存 / 另存为 / 草稿迁移
文件：`MainWindow.Edit.cs`、`MainWindow.Watch.cs`

- `Ctrl+S`：textarea 当前源码写回 `_currentPath`（走 `AtomicFile` + `.bak`）
- 「另存为」：选目标路径 → `ImageStore.PromoteDraftAssets` → 替换 md 路径前缀 → 写新文件 → 恢复文件监听
- 编辑期间暂停 `MainWindow.Watch.cs` 自动刷新（否则外部 watch 重渲染会吞光标）
- 未保存改动标记；切换标签前若有未保存改动先确认

✅ 完成标准：Ctrl+S 后关掉重开内容还在；另存为到别处 assets 跟着搬、图片不丢；
编辑中外部改文件不打断，保存后才同步。

### T6. IR 占位
- 切到 IR 显示「单屏即时渲染将在下个版本开放」，不实现

✅ 完成标准：不易退、不报错、提示清晰。

---

## 4. 风险与回滚（遇到就停，别硬做）

1. **CSP 冲突**：源码 `textarea` 属于宿主页面，不在 Markdown 正文里，不要放宽 CSP；
   若图片因 CSP 不显示，查虚拟域名映射，不要加 `img-src *`。
2. **光标吞掉**：编辑中若有任何自动重渲染都会丢光标。任何「自动刷新」必须在编辑态禁用，
   保存完成才恢复。这是最容易翻车的一点。
3. **导出回归**：导出走的是当前 DOM 快照；改 BuildPage 后必须重测 PDF/HTML/长图三种导出。
4. **草稿残留**：草稿目录要有清理策略（程序退出或导出后），别无限堆积。
5. **回滚**：只改 `src/MdViewer/**`；改前确认 git 工作区干净，按 T 逐个提交，出问题回退单个 commit。

---

## 5. 验收清单（全部跑过再交付）

```powershell
dotnet build src/MdViewer/MdViewer.csproj
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj
.\src\MdViewer\devrun.ps1 -File .\src\MdViewer\samples\功能验收.md
```

手动逐条：
1. 默认打开仍是阅读态，20 套主题 / 目录 / 标注 / 朗读 / 导出 / EPUB 全部照常
2. 点按钮切分屏：左源码、右渲染；改源码后预览 ~400ms 内跟着变；滚动同步
3. 分屏左栏粘贴截图：落进 `<名>.assets/`、md 出现相对路径、预览立刻可见
4. Ctrl+S 保存 → 关掉重开 → 内容还在
5. 另存为到别的文件夹：assets 跟着搬、图片不丢
6. 未保存草稿直接导 PDF / 长图：图片内联进导出物，删临时目录后导出物照常显示
7. 外部程序改动文件：编辑中不打断，保存后才同步

---

## 6. 工程约束（改代码时别碰）

- .NET 10，`ImplicitUsings` / `Nullable` 关闭；Core 不引用 WPF
- 所有持久化写入走 `AtomicFile`，不要直接 `File.WriteAllText`
- CSP / nonce / 零联网不动；不新增任何网络请求
- 单个文件别超 2000 行；UI 拆 partial
- 界面文案全中文；注释中文；报错说人话；遵守 `docs/共享约定.md`
- 只改 `src/MdViewer/**`，不碰 WorkEnc / TableDiff / SheetSplitter / MoneyCalc

---

## 7. 交付报告格式（实施者最后输出）

- 改了哪些文件（按 T1~T6 分组）
- `dotnet build` / `dotnet test` 结果（通过数 / 失败数）
- 验收 1~7 逐条通过 / 未通过 / 无法自测（附原因）
- 遗留问题与偏离 plan 之处（如有，说明原因）
