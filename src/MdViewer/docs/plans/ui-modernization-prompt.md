你现在在仓库 `C:\1A.Work\Tool.Code\WadeToolbox` 里工作。本次任务是改造 **WPF MdViewer**（`src/MdViewer`）的顶部工具栏和模式切换交互，不是 web 版 Markdown 工具。用户已确认方案，按下面做，不要重新评估技术选型。

## 背景与目标

当前顶部工具栏约 20 个可点元素，问题是「功能平铺 + 状态做成循环按钮 + 低频动作占高位」。用户已拍板四项：**整体精简工具栏；模式改为下拉单选菜单；Ctrl+Shift+M 改为打开模式菜单；保存改纯图标按钮。**

改造后目标形态：

```
左                                                      右
[打开] │ [阅读 ▾] [💾]  ……  [工具箱] [更新徽章] [⋮]
```

- 常驻只留：**打开 / 模式 / 保存（仅编辑态、纯图标）/ 工具箱 / 更多**；更新徽章按需出现，不计入常规按钮
- 「模式」按钮显示 `阅读 ▾` / `分屏 ▾` / `即时渲染 ▾`，点开是 ContextMenu，三个 `IsCheckable` 菜单项（阅读 / 分屏 / 即时渲染）互斥勾选，点哪项进哪态，不是循环切换
- Ctrl+Shift+M 和页面转发的 mode 动作都改为**打开同一个模式菜单**（WPF 菜单天然支持方向键 + 回车），不再循环
- 「保存」30×28 纯图标（复用 `IconButton` 样式 + 磁盘图标），tooltip = 「保存 (Ctrl+S)」，只在分屏 / IR 编辑态显示；Ctrl+S 行为不变
- 状态栏 `EditStatus` 继续显示 `阅读 · 只读 / 分屏 · 有未保存改动`，与按钮短标签双处呈现状态
- 移出工具栏：最近、前进后退、侧栏、宽屏、刷新、字号、朗读、书签、无干扰、主题、插入图片、设置 → 全部进「更多」菜单，按下面五组分类，每项带 `InputGestureText` 快捷键提示：

| 子菜单 | 项目 |
| --- | --- |
| 视图 | 侧栏(Ctrl+T，可勾选)、宽屏(Ctrl+Shift+W，可勾选)、无干扰(F11)、字号增大/减小/重置、重新读取(F5) |
| 文档 | 最近打开(Ctrl+E)、上一份(Alt+←)、下一份(Alt+→)、打开所在文件夹、复制文件路径 |
| 编辑 | 插入图片(仅编辑态可用)、保存(Ctrl+S)、另存为…、用外部程序编辑(Ctrl+Shift+E) |
| 导出 | PDF(Ctrl+P)、长图(Ctrl+Shift+S)、HTML |
| 工具与设置 | 主题…、打开 Web 工具箱、关联/取消关联 .md、设置…(Ctrl+,)、关于 |

## 硬底线（破一条就算没做完）

- **只改 `src/MdViewer/**`**。不碰 `web/`、`WorkEnc`、`TableDiff`、`SheetSplitter`、`MoneyCalc`
- 不要删掉被移出工具栏的那些 `x:Name` 控件；把它们整体放进 `<StackPanel x:Name="LegacyToolbarHost" Visibility="Collapsed">`。`UpdateChrome()` / `HandleShortcut()` / 弹窗锚点还在引用这些字段，删了会连锁编译错误
- 不要改 `MarkdownRenderer.BuildPage`、CSP、nonce；阅读态页面必须与改造前逐字节一致
- 不要改 `SwitchModeAsync` 的滚动恢复、草稿和图片搬迁逻辑；本次只换「谁调用它」
- `.NET 10`，`ImplicitUsings` / `Nullable` 关闭；不用第三方 UI 控件库；不新增网络请求
- 界面文案全中文；按钮动词开头；报错说人话；遵守 `docs/共享约定.md`
- 单个文件别超 2000 行；UI 拆 partial
- **禁止 `git add -A`、禁止 `git commit`、禁止 `git push`**。工作区当前已有大量未提交改动，提交由用户自己做

## 代码锚点（现状，按这些改）

| 位置 | 现状 |
| --- | --- |
| `MainWindow.xaml` 134–289 | 工具栏：左 139–239，右 241–287 |
| `MainWindow.xaml` 246–258 | `ModeButton`（文字）、`SaveButton`（文字/Collapsed）、`InsertImageButton`（文字/Collapsed） |
| `MainWindow.xaml` 281–286 | `MoreButton`（⋮），`Click="More_Click"` |
| `MainWindow.xaml` 683–753 | `RecentPopup`（锚 RecentButton）、`ThemePopup`（锚 ThemeButton） |
| `MainWindow.Edit.cs` 45–68 | `Mode_Click` → `CycleMode()` 循环 |
| `MainWindow.Edit.cs` 70–94 | `SwitchModeAsync(string next)`：收源码、收滚动、切模式、Render、`UpdateEditChrome()` |
| `MainWindow.Edit.cs` 97–124 | `UpdateEditChrome()`：模式按钮文字/tooltip、保存与插入图片显隐、状态栏 |
| `MainWindow.Recent.cs` 314–400 | `More_Click()` / `BuildMoreMenu()`，已有保存、另存为、导出、外部编辑、工具箱、设置、关于等 |
| `MainWindow.Shortcuts.cs` 83–85、124 | `case "mode": CycleMode();`，由 Ctrl+Shift+M 触发 |
| `MainWindow.xaml.cs` 1247–1268 | `UpdateChrome()`：字号、宽屏、主题图标、关联状态、主题面板刷新 |
| `Styles.xaml` 459–465 | `IconButton`：30×28、Padding 0，直接复用 |
| `Styles.xaml` 497 起 | 全局 `ContextMenu` 样式（深色主题），子菜单直接复用 |

## 执行顺序（T1→T5，按依赖做）

**T1｜XAML 骨架**：重写 Toolbar 的 `DockPanel`，只留 `OpenButton`、`ModeButton`、`SaveButton`、`ToolboxButton`、`UpdateBadge`、`MoreButton` + 两条分隔线（「打开」与「模式」之间、右侧「工具箱」之前各一条，别在每两项之间都放）。其余控件整体移入 `LegacyToolbarHost`（Visibility=Collapsed，不要删 x:Name）。`ModeButton` 内容改成短标签 + 下拉箭头（`ChevronDown`），tooltip 改成静态说明「切换阅读 / 分屏 / 即时渲染 (Ctrl+Shift+M)」，删掉「再点一下进入…」这类循环提示。`SaveButton` 改 `IconButton` + 磁盘 `<Path>` 图标，`ToolTip="保存 (Ctrl+S)"`，默认 Collapsed。`Save_Click` 保持不变。✅ 阅读态可见按钮 ≤ 4 个，分屏态多一个保存图标按钮。

**T2｜模式菜单**：从 `CycleMode()` 里抽出 `private bool CanSwitchMode(out string reason)`，复用现有两条守卫——没打开 md（提示「先打开一篇 Markdown 文档，再切换编辑模式」）、EPUB（提示「EPUB 这一版只能阅读，不能切编辑模式」）；`CycleMode()` 整个删掉，不留死代码。新增 `private ContextMenu BuildModeMenu()`：按顺序建三个 `MenuItem`，`IsCheckable = true`，`IsChecked = (_currentMode == 对应值)`，`Header` 为「阅读 / 分屏 / 即时渲染」，`Click` 里取对应 mode 字符串调 `SwitchModeAsync(target)`；`InputGestureText` 不要写成「直达该项」（菜单本身是 Ctrl+Shift+M 打开的）。新增 `private void OpenModeMenu()`：先 `CanSwitchMode` 判断，不满足写 `StatusRight` 并返回；否则 `menu.PlacementTarget = ModeButton; menu.Placement = Bottom; menu.IsOpen = true;`。`Mode_Click` 改为调用它。`UpdateEditChrome()`：`ModeButton.Content` = `label + " ▾"`，tooltip 改静态说明，保存按钮只在 `editing` 时 Visible（`canSave` 逻辑不变），`InsertImageButton` 从工具栏移走后不再在这里改显隐（改由「更多」菜单项 `IsEnabled` 控制），`EditStatus` 文本不动。每次切换完成后 `UpdateEditChrome()` 已会调用，保证下次打开菜单勾选是最新的。✅ 菜单三项互斥勾选、点选直达、无文档/EPUB 有守卫提示。

**T3｜更多菜单**：把 `BuildMoreMenu()` 从平铺改成分五组子菜单（结构见上表，顺序固定）。可勾选的「侧栏」「宽屏」用 `IsCheckable = true` + `IsChecked = App.Settings.TocVisible / WideMode`，点击处理器直接复用 `HandleShortcut("toc")` / `HandleShortcut("wide")`，不要另写状态切换逻辑。「主题…」点击后复用现有 `ThemePopup`（见 T4 锚点）。「最近打开」复用 `Recent_Click()`。现有 `SaveAsync`、`ExportPdf_Click` 等业务逻辑一个字不改，只换入口。✅ 移走的功能全部能从「更多」到达，状态项勾选正确，深色主题下子菜单可读。

**T4｜快捷键与锚点**：`case "mode"` 和 `HandlePageShortcut` 的 mode 都改调 `OpenModeMenu()`；WPF `ContextMenu` 天然支持方向键 + 回车，不用自己写导航。`HandleShortcut` 其余 case 全保留：`save` 仍是 `_ = SaveAsync(false)`，`toc`/`wide`/`fontUp` 等继续操作隐藏控件，行为不变。`RecentPopup` / `ThemePopup` 原来锚在被隐藏的 `RecentButton` / `ThemeButton` 上，Collapsed 元素没有可定位尺寸，打开前必须把 `PlacementTarget` 动态指向 `MoreButton`。若 `ContextMenu` 关闭时连带关掉 `StaysOpen=false` 的 Popup，用 `Dispatcher.BeginInvoke` 延迟一拍再 `IsOpen = true`，**不要改成 `StaysOpen=true` 硬解**。✅ 正文焦点下 Ctrl+Shift+M 能弹菜单；主题面板和最近列表定位正确、点击外部可关闭。

**T5｜验收与记录**：跑命令、手动过验收、截图、追加 `src/MdViewer/docs/开发记录.md` 一条「UI 精简：模式改单选菜单、保存改图标、低频项进更多菜单」。

## 卡住怎么办

同一个问题连续两轮修不好，就退到「能编译、测试能过、界面能开、工具栏已精简」的状态，把未完成项写进回复，不要硬做。任何需要用户拍板的变化（比如必须新增常驻按钮、必须改快捷键），先停下来问，不要自作主张。

## 验证（必须全跑）

```powershell
dotnet build src/MdViewer/MdViewer.csproj
dotnet test  src/MdViewer/MdViewer.Tests/MdViewer.Tests.csproj
```

手动验收逐条走：

1. 默认打开仍是阅读态；20 套主题、目录、标注、朗读、导出、EPUB 全部照常
2. 阅读态工具栏只有「打开 / 模式 / 工具箱 / 更多」；分屏态多一个保存图标按钮，tooltip 带 Ctrl+S
3. 点「模式」弹出三项菜单，当前项带 ✓；点分屏/IR/阅读都直达，不循环
4. Ctrl+Shift+M 在工具栏焦点和 WebView2 正文焦点下都能弹菜单，方向键 + 回车可选
5. 没打开文档时点模式按钮不弹菜单并给出状态提示；EPUB 时提示只能阅读
6. 字号、朗读、书签、宽屏、侧栏、刷新、前进后退、主题、设置、另存为、导出、外部编辑、插入图片全部能从「更多」到达，状态项勾选正确，快捷键提示可见
7. 「更多 → 主题…」和「更多 → 最近打开」弹窗定位正确，深色主题可读，点击外部可关闭
8. 分屏改源码 → 预览 ~400ms 更新；Ctrl+S 保存 → 关掉重开内容还在；粘贴截图仍落 `<名>.assets/`；未保存改动切标签仍会确认
9. 外部程序改文件：编辑中不打断，保存后才同步
10. 导出 PDF / HTML / 长图三种都与改造前一致

截图存 `src/MdViewer/obj/verify/`：`300-ui-read-toolbar.png`、`301-ui-split-toolbar.png`、`302-mode-menu.png`、`303-more-menu.png`、`304-more-submenu-view.png`。

## 最后输出

- 改了哪些文件，按 T1~T5 分组
- `dotnet build` / `dotnet test` 结果（通过数 / 失败数）
- 手动验收 1~10 逐条：通过 / 未通过 / 无法自测（附原因）
- 截图路径
- 遗留问题与偏离 plan 之处（如有，说明原因）

不要只回「已完成」三个字，实施者要把上面的报告完整输出。
