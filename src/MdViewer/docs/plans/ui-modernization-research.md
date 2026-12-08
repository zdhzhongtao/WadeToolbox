# MdViewer UI 现代化：竞品调研报告

> 调研时间：2026-12-06
> 调研对象：VS Code、Obsidian、Typora，以及 Apple HIG / GitHub Primer / SAP Fiori 的通用工具栏规范
> 结论用于：`docs/MdViewer-UI现代化-plan.md`（实施 plan）与 `docs/prompts/MdViewer-UI现代化-实施提示词.md`
> 用户已确认的四项决策：目标为 WPF MdViewer；整体精简工具栏；模式改为下拉单选菜单；Ctrl+Shift+M 改为打开模式菜单。

---

## 1. 现状：问题在哪里

以 `src/MdViewer/MainWindow.xaml` 的 Toolbar 为准，当前顶部工具栏从左到右实际是：

| 段 | 控件 | 形态 |
| --- | --- | --- |
| 左 | 打开、最近 | 带文字按钮 |
| 左 | 上一份、下一份 | 图标按钮 |
| 左 | 侧栏、宽屏 | 带图标的 CheckBox |
| 左 | 重新读取 | 图标按钮 |
| 左 | 字号 − / 数字 / + | 三个控件 |
| 左 | 朗读、书签、无干扰、主题 | 图标按钮 |
| 右 | 模式、保存、插入图片、工具箱 | 带文字按钮 |
| 右 | 更新徽章、设置、更多 | 图标按钮 |

共约 20 个可点元素。对照截图 `src/MdViewer/obj/verify/102-ui-split-toolbar.png`：阅读态还不算太挤，进入分屏后右侧又冒出「保存」「插入图片」，整条工具栏的功能密度明显超标。

核心问题不是“按钮不好看”，而是三类设计错误：

1. **状态和动作混在一起**：「侧栏」「宽屏」「模式」本质是互斥或二态设置，却做成了可循环点击的普通按钮；用户看不出当前处于什么状态，只能读文字。
2. **低频动作占了最高价值的屏幕位置**：字号、朗读、书签、宽屏、刷新、前进后退的使用频率远低于「打开」，却和「打开」并列平铺。
3. **没有溢出层**：所有功能都必须常驻工具栏，导致 `...` 之外的信息架构完全缺失；`BuildMoreMenu()` 里其实已经藏了一批动作，但工具栏又重复放了一遍（保存、工具箱、设置），形成双份入口。

---

## 2. 竞品逐项分析

### 2.1 VS Code：工具栏极简 + 溢出菜单 + 命令面板

来源：[Editor Actions UX Guidelines](https://code.visualstudio.com/api/ux-guidelines/editor-actions)、[Custom Layout](https://code.visualstudio.com/docs/editor/custom-layout)、[Modernizing the VS Code UI](https://code.visualstudio.com/blogs/2026/10/15/modern-ui)

关键事实：

- 编辑器工具栏的官方规则是：**按上下文显示，最多一个图标快捷动作，其余进 `...` 溢出菜单**；不要用自定义颜色、不要用 emoji。这条规则比“想放几个放几个”严格得多。
- 布局/视图切换不靠一个循环按钮：左侧 Activity Bar 用纯图标切换 Explorer / Search 等视图；标题栏的 **Customize Layout** 菜单里分组放布局密度、侧栏位置、Quick Input 位置等，属于“菜单 → 子项 → 勾选/单选”的形态。
- 命令面板 `Ctrl+Shift+P` 是所有低频动作的兜底入口：任何不常驻工具栏的功能都能通过它到达。
- 2026 年新版 UI 的重点是**统一设计 token**：间距、圆角、颜色、层级、标签栏与编辑区视觉相连；同时提供 Compact 密度选项，说明“密度可控”本身就是现代 UI 的一部分。

对 MdViewer 的启发：工具栏只留最高频动作；把「模式」做成菜单项而不是循环按钮；把低频动作收进 `...`；保证任何被收进去的动作都有快捷键或菜单兜底。

### 2.2 Obsidian：图标 Ribbon + 状态栏模式切换 + 设置里单选默认值

来源：[Ribbon](https://help.obsidian.md/ribbon)、[Settings](https://help.obsidian.md/settings)

关键事实：

- 桌面端常用命令放在左侧 **Ribbon** 里，**一个命令一个图标，hover 出 tooltip**；Ribbon 可隐藏，隐藏后大部分动作仍可从命令面板调用。
- 阅读 / 编辑视图的切换**不占工具栏**：一是状态栏里的模式切换控件，二是设置页里的「Default view for new tabs: Reading view / Editing view」和「Default editing mode: Live preview / Source mode」——典型的**单选默认值**，不是靠点按钮循环。
- 状态栏有「Show editing mode in status bar」开关，把当前模式放在状态栏这种低干扰区域，而不是顶部工具栏。
- 界面元素可以自定义显隐：右键 Ribbon 空白处取消勾选即可隐藏动作。

对 MdViewer 的启发：**模式是“状态”，适合放进可勾选的单选菜单，当前值可以在按钮上以短标签 + 状态栏双处呈现**；保存这种动作不需要常驻文字，图标 + tooltip + 快捷键即可。

### 2.3 Typora：默认没有工具栏，模式走菜单

来源：[Typora Windows 发布页](https://typora.io/releases/windows)

关键事实：

- Typora 长期以“无工具栏、极简写作界面”著称；直到 1.14.6 才新增 editor toolbar，而且入口是 **菜单栏 → View → Toolbar**，默认可以不显示。
- 源码模式 / 混合编辑模式的切换通过菜单和快捷键完成；1.13.2 的更新说明明确写了「View switch between source code mode and hybrid editing mode preserves scroll position」——切换是**选择目标模式**，不是循环，并且会保留滚动位置。
- 大纲（Outline）也是菜单项/侧栏面板，不占顶部按钮位。

对 MdViewer 的启发：MdViewer 已有滚动比例保存/恢复机制（见 `MainWindow.Edit.cs` 的 `CaptureScrollAsync` / `_restorePending`），与 Typora 的做法一致；模式切换应当“点哪个进哪个”，而不是“点一下换下一个”。

### 2.4 通用设计系统共识

来源：[Apple HIG - Toolbars（社区整理版）](https://github.com/theexperiencecompany/keyloom/blob/master/.claude/skills/apple-human-interface-skills/skills/components/toolbars.md)、[GitHub Primer - Action bar](https://primer-d1d8860820-26441320.drafts.github.io/components/action-bar)、[SAP Fiori - Toolbar Overview](https://experience.sap.com/fiori-design-web/v1-90/toolbar-overview/)

几条高度一致的规则：

| 规则 | 说明 |
| --- | --- |
| 只放高频动作 | 低频动作进溢出菜单、右键菜单或设置；工具栏不是功能仓库 |
| 图标优先 + tooltip | 图标按钮必须有清晰 tooltip，tooltip 写“动作”并带快捷键；不要用 tooltip 表达当前状态 |
| 溢出菜单（overflow） | 空间不够或优先级低时收入 `...`，保持顺序和分组；溢出项仍带快捷键提示 |
| 有选中态就不要用普通按钮 | Primer 明确写：action bar 里的按钮不应有 selected state；互斥状态用 segmented control 或单选菜单 |
| 分组而非堆砌 | 用分隔线或子菜单把“视图 / 文档 / 编辑 / 导出 / 工具设置”分开；不要在每两项之间都放分隔线 |
| 每个动作都要有第二条路 | 菜单、快捷键、命令面板至少其一；键盘用户可达 |
| 一个主行动点 | 每屏最多一个 emphasized 按钮（MdViewer 对应「打开」），其余用 ghost / icon |

补充：界面元素数量超过 7±2 时视觉搜索时间显著上升，这是「按钮堆砌」类文章反复引用的经验值（来源：[拒绝平庸的按钮堆砌](https://tsight.io/articles/17224903)），可作为精简目标的参考而非硬指标。

---

## 3. 竞品做法 → MdViewer 取舍映射

| 竞品做法 | 是否采纳 | MdViewer 落地形态 |
| --- | --- | --- |
| VS Code：编辑器工具栏最多一个图标动作 | 采纳 | 顶部只保留必要控件，保存改纯图标 |
| VS Code / Obsidian：低频动作进溢出菜单 | 采纳 | 复用并重构 `BuildMoreMenu()`，按「视图 / 文档 / 编辑 / 导出 / 工具设置」分组 |
| Obsidian：模式是状态，单选、可勾选 | 采纳 | 「模式」按钮打开 ContextMenu，三个 `IsCheckable` 菜单项互斥勾选 |
| Typora：切换到目标模式、保留滚动位置 | 采纳 | 直接调用 `SwitchModeAsync(target)`，保留现有滚动恢复通道 |
| Obsidian：当前模式放状态栏 | 采纳 | `EditStatus` 已显示「阅读 / 分屏 / 即时渲染」，保留并作为主状态展示 |
| VS Code：命令面板兜底 | 部分采纳 | 本项目不做命令面板；用「更多」菜单 + 现有快捷键兜底 |
| Primer：图标按钮不带选中态 | 采纳 | 「模式」用菜单项的勾选表达状态，按钮只显示当前模式短标签 |
| 设计系统：tooltip 带快捷键 | 采纳 | 保存 tooltip = 「保存 (Ctrl+S)」，其余菜单项用 `InputGestureText` |
| Typora：工具栏默认隐藏 | 不采纳 | MdViewer 已有工具栏且用户习惯可见；改为精简而非隐藏 |

---

## 4. 目标形态（一屏描述）

```
┌──────────────────────────────────────────────────────────────┐
│ [📁 打开]  [阅读 ▾]   [💾]   ······   [工具箱] [🔔] [⋮]      │
└──────────────────────────────────────────────────────────────┘
             │              │                         │
             │              │                         └─ 视图 / 文档 / 编辑 / 导出 / 工具与设置
             │              └─ 保存（仅编辑态出现，30×28 图标按钮，tooltip 带 Ctrl+S）
             └─ 点开：✓ 阅读 / 分屏 / 即时渲染（单选，直接点选）

状态栏：阅读 · 只读   /   分屏 · 有未保存改动   （沿用现有 EditStatus）
```

常驻控件收敛到 **5 个**：打开、模式、保存（条件显示）、工具箱、更多；更新徽章按需出现，不计入常规按钮。字号、朗读、书签、宽屏、侧栏、刷新、前进后退、主题、设置、另存为、导出、外部编辑、关联文件等全部进入「更多」菜单，保留快捷键提示。

---

## 5. 参考链接

1. https://code.visualstudio.com/api/ux-guidelines/editor-actions
2. https://code.visualstudio.com/docs/editor/custom-layout
3. https://code.visualstudio.com/blogs/2026/10/15/modern-ui
4. https://help.obsidian.md/ribbon
5. https://help.obsidian.md/settings
6. https://typora.io/releases/windows
7. https://github.com/theexperiencecompany/keyloom/blob/master/.claude/skills/apple-human-interface-skills/skills/components/toolbars.md
8. https://primer-d1d8860820-26441320.drafts.github.io/components/action-bar
9. https://experience.sap.com/fiori-design-web/v1-90/toolbar-overview/
10. https://tsight.io/articles/17224903
