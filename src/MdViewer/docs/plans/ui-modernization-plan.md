# MdViewer 工具栏与模式菜单现代化 Plan

> **目标**：把 MdViewer 顶部工具栏从「功能平铺」改成「高频常驻 + 低频进溢出 + 状态用单选菜单」的现代布局。
> **状态**：方案已定，实施者按本文件做，不要重新评估技术选型。
> **依据**：`docs/MdViewer-UI现代化-竞品调研报告.md`；用户已确认：整体精简、模式下拉单选、Ctrl+Shift+M 改为打开菜单。
> **范围**：只改 `src/MdViewer/**` 的 UI 层；三态行为、图片链路、导出、主题、文件监听一律保持可用。

---

## 1. 已定设计决策（照做，不要再讨论）

| 项 | 决策 |
| --- | --- |
| 目标文件 | WPF MdViewer（`src/MdViewer`），不是 web 版 Markdown 工具 |
| 工具栏常驻 | 只留 **打开 / 模式 / 保存（条件显示）/ 工具箱 / 更多**；更新徽章按需出现 |
| 移出工具栏 | 最近、前进后退、侧栏、宽屏、刷新、字号、朗读、书签、无干扰、主题、插入图片、设置 → 全部进「更多」菜单，带快捷键提示 |
| 模式入口 | 「模式」按钮打开 ContextMenu，三个 `IsCheckable` 菜单项（阅读 / 分屏 / 即时渲染）互斥勾选，点哪项进哪态；按钮本身保留当前模式短标签 + 下拉箭头 |
| Ctrl+Shift+M | 改为**打开模式菜单**，不再循环切换；WPF 菜单本身支持方向键 + 回车选择 |
| 保存 | 30×28 纯图标按钮（复用 `IconButton` 样式），tooltip = 「保存 (Ctrl+S)」；仅编辑态（分屏/IR）显示，Ctrl+S 行为不变 |
| 状态展示 | 模式当前值同时显示在工具栏按钮短标签和状态栏 `EditStatus`，不重复堆文字 |
| 快捷键 | 除 Ctrl+Shift+M 外全部保持不变；所有移进菜单的动作继续保留原快捷键 |
| 「更多」菜单 | 复用并重构现有 `BuildMoreMenu()`，按「视图 / 文档 / 编辑 / 导出 / 工具与设置」分五个子菜单，菜单项用 `InputGestureText` 显示快捷键 |
| 技术约束 | .NET 10；`ImplicitUsings` / `Nullable` 关闭；不用第三方 UI 控件库；不新增网络请求；界面全中文；遵守 `docs/共享约定.md` |

---

## 2. 现状代码锚点（按这些改，别猜）

| 位置 | 现状 |
| --- | --- |
| `MainWindow.xaml` 134–289 行 | 工具栏。左侧 139–239 行，右侧 241–287 行 |
| `MainWindow.xaml` 246–258 行 | `ModeButton`（文字按钮）、`SaveButton`（文字、Collapsed）、`InsertImageButton`（文字、Collapsed） |
| `MainWindow.xaml` 281–286 行 | `MoreButton`（⋮），`Click="More_Click"` |
| `MainWindow.Edit.cs` 45–68 行 | `Mode_Click` → `CycleMode()`，阅读→分屏→IR 循环 |
| `MainWindow.Edit.cs` 70–94 行 | `SwitchModeAsync(string next)`：收源码、收滚动、切模式、Render、`UpdateEditChrome()` |
| `MainWindow.Edit.cs` 97–124 行 | `UpdateEditChrome()`：模式按钮文字/tooltip、保存与插入图片的显隐、状态栏文字 |
| `MainWindow.Recent.cs` 314–400 行 | `More_Click()` / `BuildMoreMenu()`，已有保存、另存为、导出、外部编辑、工具箱、设置、关于等 |
| `MainWindow.Shortcuts.cs` 83–85、124 行 | `case "mode": CycleMode();`，由 Ctrl+Shift+M 触发 |
| `MainWindow.xaml.cs` 1247–1268 行 | `UpdateChrome()`：字号、宽屏、主题图标、关联状态、主题面板刷新 |
| `Styles.xaml` 459–465 行 | `IconButton`：30×28、Padding 0，直接复用 |
| `Styles.xaml` 497 行起 | 全局 `ContextMenu` 样式（深色主题），子菜单直接复用 |
| `MainWindow.xaml` 683–753 行 | `RecentPopup`（锚 RecentButton）与 `ThemePopup`（锚 ThemeButton） |

---

## 3. 目标布局

```
左                                                        右
[打开] │ [阅读 ▾] [💾]  ……  [工具箱] [更新徽章] [⋮]
```

- 「打开」保留 `PrimaryButton` + 图标 + 文字，是唯一 emphasized 动作。
- 「模式」按钮：显示 `阅读 ▾` / `分屏 ▾` / `即时渲染 ▾`，`ContextMenu` 由代码构建；菜单项三项，带 ✓ 勾选。
- 「保存」：`IconButton` + 磁盘图标；`Visibility` 由 `_currentMode` 决定；脏状态靠 tooltip 后缀和状态栏表达，不在按钮上画红点。
- 「工具箱」保留在工具栏（用户确认项），可改成纯图标 + tooltip 以省空间；「更多」菜单里保留同名项作为第二条路。
- 分隔线只在「打开」和「模式」之间、以及右侧「工具箱」之前各一条，别在每两项之间都放。

---

## 4. 任务分解（T1→T5，按依赖顺序）

```
T1 XAML 骨架 → T2 模式菜单 → T3 更多菜单重构 → T4 快捷键与锚点 → T5 验收与文档
```

### T1. XAML：收敛工具栏

文件：`src/MdViewer/MainWindow.xaml`

1. 重写 Toolbar 的 `DockPanel`：只留 `OpenButton`、`ModeButton`、`SaveButton`、`ToolboxButton`、`UpdateBadge`、`MoreButton` 和两条分隔线。
2. 从可视工具栏移除：`RecentButton`、`BackButton`、`ForwardButton`、`TocToggle`、`WideToggle`、`ReloadButton`、字号 `TextBlock`/`Button`/`FontLabel`、`SpeakButton`、`BookmarkButton`、`ZenButton`、`ThemeButton`、`InsertImageButton`、`SettingsButton`。
3. **不要删掉这些 x:Name 控件**：把它们整体放进 Toolbar 内的一个 `<StackPanel x:Name="LegacyToolbarHost" Visibility="Collapsed">`。理由：`UpdateChrome()`、`HandleShortcut()`、`BuildMoreMenu()` 仍在引用这些字段（如 `FontLabel.Text`、`WideToggle.IsChecked`、`RecentPopup.PlacementTarget`），保留它们可以把本次改造限制在 UI 层，不动状态逻辑。
4. `ModeButton`：保留 `GhostButton` 样式，内容改成带下拉箭头的短标签；`ToolTip` 改为「切换阅读 / 分屏 / 即时渲染 (Ctrl+Shift+M)」，不要再写“再点一下进入…”这类循环提示。
5. `SaveButton`：改用 `IconButton` 样式，`Content` 换成磁盘图标 `<Path>`，`ToolTip="保存 (Ctrl+S)"`，默认 `Visibility="Collapsed"`。
6. `Click` 事件改名按 T2 落地；`Save_Click` 保持不变。

✅ 完成标准：XAML 可编译；阅读态工具栏可见按钮 ≤ 4 个（打开、模式、工具箱、更多），进入分屏后多一个保存图标按钮。

### T2. 模式：循环按钮 → 下拉单选菜单

文件：`src/MdViewer/MainWindow.Edit.cs`（新建 partial `MainWindow.ModeMenu.cs` 也可以，但不要超过 2000 行）

1. 从 `CycleMode()` 里抽出 `private bool CanSwitchMode(out string reason)`：复用现有两条守卫——没打开 md（`"先打开一篇 Markdown 文档，再切换编辑模式"`）、EPUB（`EPUB 这一版只能阅读，不能切编辑模式`）。`CycleMode()` 删除，不留死代码。
2. 新增 `private ContextMenu BuildModeMenu()`：按 `阅读 / 分屏 / 即时渲染` 顺序建三个 `MenuItem`，`IsCheckable = true`，`IsChecked = (_currentMode == 对应值)`；`Header` 分别为「阅读」「分屏」「即时渲染」；`InputGestureText` 只在第一项写 `Ctrl+Shift+M` 或全部不写（菜单本身由该快捷键打开，不要误导成“直达该项”）。`Click` 里取对应 mode 字符串调 `SwitchModeAsync(target)`。
3. 新增 `private void OpenModeMenu()`：先 `CanSwitchMode` 判断，不满足就写 `StatusRight` 并返回；否则 `var menu = BuildModeMenu(); menu.PlacementTarget = ModeButton; menu.Placement = Bottom; menu.IsOpen = true;`。`Mode_Click` 改为调用它。
4. `UpdateEditChrome()`：
   - `ModeButton.Content` 改成 `label + " ▾"`（用一个 `StackPanel` 放文本和箭头更好，箭头用 Segoe MDL2 Assets 的 `ChevronDown`）；
   - tooltip 改成静态说明，不再写“再点一下”；
   - `SaveButton` 只在 `editing` 时 `Visible`，`canSave` 逻辑不变；`InsertImageButton` 从工具栏移走后，这里不再操作它的显隐，改由「更多」菜单的 `IsEnabled` 控制；
   - `EditStatus` 保持 `label + " · " + state`，不动。
5. 每次 `SwitchModeAsync` 完成后调用 `UpdateEditChrome()`（现状已有），保证下次打开菜单勾选是最新的。

✅ 完成标准：点模式按钮弹出三项菜单，当前项带 ✓，点选后直达；无文档 / EPUB 时不弹菜单并给出状态提示；Ctrl+Shift+M 也弹同一个菜单。

### T3. 「更多」菜单：重构为分组菜单

文件：`src/MdViewer/MainWindow.Recent.cs`

把 `BuildMoreMenu()` 从平铺改成分组。建议结构（顺序固定）：

| 子菜单 | 项目 |
| --- | --- |
| 视图 | 侧栏 (Ctrl+T，可勾选)、宽屏 (Ctrl+Shift+W，可勾选)、无干扰 (F11)、字号增大 (Ctrl++) / 减小 (Ctrl+-) / 重置 (Ctrl+0)、重新读取 (F5) |
| 文档 | 最近打开 (Ctrl+E)、上一份 (Alt+←)、下一份 (Alt+→)、打开所在文件夹、复制文件路径 |
| 编辑 | 插入图片（仅编辑态可用）、保存 (Ctrl+S)、另存为…、用外部程序编辑 (Ctrl+Shift+E) |
| 导出 | 导出 PDF (Ctrl+P)、导出长图 (Ctrl+Shift+S)、导出 HTML |
| 工具与设置 | 主题…、打开 Web 工具箱（浏览器）、关联 / 取消关联 .md、设置… (Ctrl+,)、关于 |

落地要求：

- 可勾选的状态项（`侧栏`、`宽屏`）用 `IsCheckable = true` + `IsChecked = App.Settings.TocVisible / WideMode`；点击处理器直接复用 `HandleShortcut("toc")` / `HandleShortcut("wide")`，不要再写一份状态切换逻辑。
- 「主题…」点击后复用现有 `ThemePopup`：先把 `ThemePopup.PlacementTarget = MoreButton`，再 `ThemePopup.IsOpen = true`（见 T4 的焦点注意事项）。
- 「最近打开」点击后复用 `Recent_Click()`，同样在 T4 里处理锚点。
- 现有 `SaveAsync`、`ExportPdf_Click` 等业务逻辑一个字都不改，只是换入口。

✅ 完成标准：顶部被移走的功能全部能从「更多」菜单到达；每个状态项显示正确勾选；深色主题下子菜单可读（全局 `ContextMenu` 样式已覆盖）。

### T4. 快捷键与弹窗锚点

文件：`src/MdViewer/MainWindow.Shortcuts.cs`、`src/MdViewer/MainWindow.Recent.cs`（或新建 `MainWindow.ModeMenu.cs`）

1. `case "mode"` 从 `CycleMode()` 改为 `OpenModeMenu()`；WPF `ContextMenu` 天然支持方向键和回车，不需要自己写键盘导航。
2. `HandleShortcut` 里其余 case 全部保留：`save` 仍是 `_ = SaveAsync(false)`；`toc` / `wide` / `fontUp` 等继续操作隐藏控件，行为不变。
3. `Page` 转发的 `mode` 动作（`HandlePageShortcut`）也走 `OpenModeMenu()`，确保正文有焦点时 Ctrl+Shift+M 同样生效。
4. 弹窗锚点：`RecentPopup` 和 `ThemePopup` 原来锚在被隐藏的 `RecentButton` / `ThemeButton` 上。`Visibility=Collapsed` 的元素没有可定位尺寸，必须在打开前把 `PlacementTarget` 动态指向 `MoreButton`。
5. **焦点顺序**：`ContextMenu` 关闭时可能连带关掉 `StaysOpen=false` 的 Popup。若出问题，用 `Dispatcher.BeginInvoke` 延迟一拍再 `IsOpen = true`，先让菜单关闭；不要改成 `StaysOpen=true` 兜底（会破坏点击外部关闭的行为）。

✅ 完成标准：正文焦点下 Ctrl+Shift+M 能弹菜单；从「更多」里打开主题面板和最近列表，位置正确、深色主题不刺眼、点击外部能关闭。

### T5. 验收、截图与文档

1. 按第 5 节跑构建、测试和手动验收。
2. 截图存 `src/MdViewer/obj/verify/`：`300-ui-read-toolbar.png`（阅读态）、`301-ui-split-toolbar.png`（分屏态）、`302-mode-menu.png`（模式菜单展开）、`303-more-menu.png`、`304-more-submenu-view.png`。
3. 更新 `src/MdViewer/docs/开发记录.md`：追加一条「UI 精简：模式改单选菜单、保存改图标、低频项进更多菜单」，写明日期和本次验收结果。
4. **不要 git commit / push**；工作区当前已有大量未提交改动，实施者只改本次相关文件，提交由用户自己决定。

✅ 完成标准：构建测试全绿、截图齐全、开发记录已追加。

---

## 5. 验收清单

命令：

```powershell
dotnet build src/MdViewer/MdViewer.csproj
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj
```

手动逐条：

1. 默认打开仍是阅读态；20 套主题、目录、标注、朗读、导出、EPUB 全部照常。
2. 工具栏阅读态只有「打开 / 模式 / 工具箱 / 更多」；分屏态多一个保存图标按钮；保存按钮是纯图标，tooltip 带 Ctrl+S。
3. 点「模式」弹出三项菜单，当前项带 ✓；点「分屏」直达分屏，点「即时渲染」直达 IR，点「阅读」回阅读；不是循环。
4. Ctrl+Shift+M 在 WPF 工具栏焦点和 WebView2 正文焦点下都能打开同一个菜单；方向键 + 回车可选。
5. 没打开文档时点模式按钮不弹菜单，状态栏给出「先打开一篇 Markdown 文档…」；打开 EPUB 时提示「EPUB 这一版只能阅读…」。
6. 字号、朗读、书签、宽屏、侧栏、刷新、前进后退、主题、设置、另存为、导出、外部编辑、插入图片，全部能从「更多」菜单到达；状态项勾选正确；快捷键提示可见。
7. 「更多 → 主题…」和「更多 → 最近打开」弹窗定位正确，深色主题下可读，点击外部可关闭。
8. 进入分屏改源码 → 预览 ~400ms 内更新；Ctrl+S 保存 → 关掉重开内容还在；粘贴截图仍落 `<名>.assets/`；未保存改动切标签仍会确认。
9. 外部程序改动文件：编辑中不打断，保存后才同步（文件监听逻辑未被本次改动影响）。
10. 导出 PDF / HTML / 长图三种都正常，导出物与改造前一致。

---

## 6. 风险与红线（遇到就停）

1. **不要把隐藏控件真的删掉**：`x:Name` 字段被 `UpdateChrome()` / `HandleShortcut()` / 弹窗锚点引用，删除会引发连锁编译错误。放 `Visibility="Collapsed"` 的容器里即可。
2. **不要碰 `MarkdownRenderer.BuildPage` / CSP / nonce**：阅读态页面要求与改造前逐字节一致（除新增分支外无回归）。
3. **不要改 `SwitchModeAsync` 的滚动恢复和草稿逻辑**：这是最容易翻车的地方；本次只换“谁调用它”，不换它本身。
4. **菜单勾选不同步**：`SwitchModeAsync` 是 async，菜单项 `IsChecked` 必须在切换完成后重建；不要在点击时提前勾上。
5. **Popup 焦点竞争**：见 T4 第 5 条；不要用 `StaysOpen=true` 硬解。
6. **工作区基线脏**：当前 git status 有几十个未提交文件；实施者不得执行 `git add -A` / `git commit`，避免把别人的改动裹进来。
7. **只改 `src/MdViewer/**`**：不碰 WorkEnc / TableDiff / SheetSplitter / MoneyCalc / `web/`。

---

## 7. 交付报告格式（实施者最后输出）

- 改了哪些文件，按 T1~T5 分组
- `dotnet build` / `dotnet test` 结果（通过数 / 失败数）
- 手动验收 1~10 逐条：通过 / 未通过 / 无法自测（附原因）
- 截图文件路径
- 遗留问题与偏离 plan 之处（如有，说明原因）
