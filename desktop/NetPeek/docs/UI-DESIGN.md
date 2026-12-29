# NetPeek UI 视觉与交互设计规范 (UI-DESIGN.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 目标：**操作习惯对齐 Telerik JustDecompile，视觉达到原生专业工程工作台水准（默认浅色主题、零 AI 模板感、全状态完备、万级节点流畅滚动）。**

---

## 1. 设计方向（Product Direction）

- **产品（Product）**：面向 .NET、D365 F&O 与 Dataverse 工程师的静态反编译与程序集差异诊断桌面工作台。
- **性格（Character）**：精确、克制、高信息密度但层次分明。
- **素材（World）**：精密电子示波器与专业代码调试工作台（Cool Graphite Slate 冷静工业灰阶 + 清晰墨水语法色）。
- **核心视觉焦点（Moments）**：
  1. **代码反编译阅读器**：支持 `C#`、`IL`、`C# | IL 并排联动` 与符号跳转，高对比度语法高亮、行号、折叠、面包屑定位。
  2. **智能差异对比双栏（Side-by-Side Diff）**：顶部清晰呈现变化统计条与置信度标签，下方双栏同步滚动高亮增删改代码块。
- **产品签名细节（Signature）**：在树节点、差异列表行与卡片左侧使用 **2px 语义状态竖条**，配合右侧 **Tabular 等宽数字徽标**（如 `+12 / ~4 / -1 / ?0`），形成一眼可扫读的诊断信号体系。
- **字体体系（Typography）**：
  - UI 界面：`Segoe UI, Microsoft YaHei UI`（仅使用 `Normal (400)` 与 `SemiBold (600)` 两档真实字重，通过字号与灰阶建立层级，绝不使用 12pt 以下字号）。
  - 代码 / IL / Hash / 计数 / 耗时：`Cascadia Mono, Consolas` + `Typography.NumeralAlignment="Tabular"`。

---

## 2. 整体布局与 JustDecompile 对齐

采用经典三区工程工作台布局（无臃肿 Ribbon，主工作区占比 >= 82%）：

```
┌───────────────────────────────────────────────────────────────────────────────────────┐
│ [NetPeek] 打开 DLL/EXE 打开目录 Dataverse [新建比对] 导出代码 HTML CSV │ 历史 诊断 清缓存 帮助 │ ☀/☾ ─ □ × │ 36px WindowChrome
├─────────────────────────────┬─────────────────────────────────────────────────────────┤
│ [程序集] [搜索] [差异] [DV]   │ Tab1: OrderValidationGuard ×  │ Tab2: Diff: A↔B ×       │ 32px TabStrip
│ ┌─────────────────────────┐ │ ← →  Dataverse › DemoPlugins › OrderValidationGuard     │ 28px Breadcrumb
│ │ 过滤程序集 / 类型 / 方法...│ ├─────────────────────────────────────────────────────────┤
│ └─────────────────────────┘ │ [可选 DV 步骤与静态上下文横幅：Message/Stage/脱敏 SHA256] │
│ ▸ Demo.Assembly (net10)     │                                                         │
│   ├ References (14)         │   AvalonEdit 代码/IL 视图 / C#|IL 分栏 / 资源预览        │
│   ├ Resources (2)           │   或 Side-by-Side 双栏同步 Diff 视图                     │
│   └ Demo.Analysis           │                                                         │
│     ▾ OrderProcessor<T>     ├─────────────────────────────────────────────────────────┤
│       ▪ ComputeScore()      │ [依赖日志] [引用分析] [历史会话] [失败与安全]          ▾ │ 可折叠 200px
├─────────────────────────────┴─────────────────────────────────────────────────────────┤
│ 就绪 │ 缓存: X 哈希 / Y 程序集 (Z MB) │ [████░░ 取消] │ 内存 142 MB │ .NET 10         │ 24px StatusBar
└───────────────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 尺寸与 4px 网格规范
- 全部 `Margin`、`Padding`、控件高度严格落在 `4 / 8 / 12 / 16 / 20 / 24 / 32 / 36` 网格上（1px `BorderThickness` 例外）。
- **WindowChrome 标题栏**：高 `36`，`ResizeBorderThickness="6"`，`GlassFrameThickness="0"`，保留原生 Aero Snap 与拖拽体验；最大化时通过 `WindowState=Maximized` Trigger 补齐外框防裁切边距。
- **左侧导航面板**：默认宽 `312`，`MinWidth="240"`，`MaxWidth="600"`，包含 4 段切换（`程序集` / `搜索` / `差异` / `DV`），通过 4px 可拖拽 `GridSplitter` 与右侧分隔。
- **树形与列表行高**：紧凑工程密度 `28`（TreeViewItem）/ `32`（结果表格行），行间距 `2`。
- **按钮高度**：工具栏按钮 `26`～`28`，常规对话框操作按钮 `32`，圆角 `CornerRadius="4"`（小按钮/徽标）与 `6`～`8`（输入框/卡片/对话框）。

---

## 3. 色彩令牌体系（Cool Graphite 双主题）

所有颜色严格收敛到 `Themes/Tokens.Dark.xaml` 与 `Themes/Tokens.Light.xaml`，XAML 视图层**零硬编码 `#RRGGBB`**，运行时通过 `DynamicResource` 切换深浅主题（并同步切换 AvalonEdit 语法高亮配色）。

### 3.1 表面与文本色阶

| Token Key | Light Theme（默认白天主题） | Dark Theme（可选切换） | 用途 |
| --- | --- | --- | --- |
| `Color.Surface.Deep` | `#F1F3F6` | `#0E1013` | 左侧程序集树背景、状态栏 |
| `Color.Surface.Window` | `#F7F8FA` | `#131518` | 主窗口底色、标题栏、标签栏底 |
| `Color.Surface.Editor` | `#FFFFFF` | `#15181C` | 代码编辑器与 Diff 画布背景 |
| `Color.Surface.Card` | `#FFFFFF` | `#191D22` | 悬浮面板、弹窗、摘要条、工具栏卡片 |
| `Color.Surface.Raised` | `#EAECEF` | `#22272E` | Hover 态、激活标签、输入框底 |
| `Color.Border.Hairline` | `#1415191E` | `#14E8EDF2` | 1px 细腻分割线与边框 |
| `Color.Border.Strong` | `#2615191E` | `#28E8EDF2` | 焦点框外缘、选中边框 |
| `Color.Text.Primary` | `#15191E` | `#E8EDF2` | 主正文、类名、激活标签 |
| `Color.Text.Secondary` | `#4E5866` | `#9CA6B2` | 次要信息、命名空间、参数类型 |
| `Color.Text.Muted` | `#6E7887` | `#76818F` | 行号、路径、元数据计数 |
| `Color.Accent` | `#2563EB` | `#3B82F6` | 选中高亮、主操作按钮、跳转链接 |
| `Color.Accent.Subtle` | `#1A2563EB` | `#243B82F6` | 树选中行底色、焦点背景 |

### 3.2 差异与诊断语义色（与主强调色严格区分）

| 语义状态 | Dark 前景 | Dark 行背景 | Light 前景 | Light 行背景 |
| --- | --- | --- | --- | --- |
| `Added`（新增） | `#3FB97C` | `#1E3FB97C` | `#15803D` | `#1A15803D` |
| `Removed`（删除） | `#E05252` | `#1EE05252` | `#C81E1E` | `#1AC81E1E` |
| `Modified`（修改） | `#D99B26` | `#1ED99B26` | `#B45309` | `#1AB45309` |
| `CompilationNoise`（编译噪声） | `#7D8896` | `#147D8896` | `#64748B` | `#1464748B` |
| `Unknown / Heuristic`（未知/启发式） | `#C084FC` | `#1EC084FC` | `#7E22CE` | `#1A7E22CE` |

> **禁止清单**：禁止色彩到色彩渐变、禁止霓虹发光（`DropShadowEffect` 彩色光晕）、禁止任何文本容器加 `Effect`（保护 ClearType 清晰度）、禁止在界面标签中使用 Emoji 替代矢量图标、禁止无意义循环动画（`RepeatBehavior="Forever"` 仅限真实进行中状态指示器）。

---

## 4. 图标与符号规范

1. **工具栏与导航动作**：统一使用 `Segoe Fluent Icons, Segoe MDL2 Assets`（16px，对齐 `Width="16"` 固定盒）。
2. **.NET 符号矢量图标（Path Geometry）**：自绘一套 16×16 清晰几何图标（绝不复用 JustDecompile 专有图标）：
   - `Assembly`（立方模块）、`Namespace`（大括号）、`Class`（实心块）、`Interface`（圆环连接）、`Struct`（双框）、`Enum`（三横条）、`Delegate`（箭头函数）、`Method`（棱镜）、`Property`（扳手/键值）、`Field`（菱形）、`Event`（闪电折线）、`Reference`（链环）、`Resource`（文档页）、`NetModule`（子模块拼块）。
   - 访问修饰符叠加微标（`private` 锁、`protected` 盾、`internal` 虚框）仅以 1px 清晰几何体现，不堆砌杂乱彩色。

---

## 5. 控件全状态与无障碍规范

每个交互控件必须在 `Themes/Controls.xaml` 提供完整自定义 `ControlTemplate`（清除默认 Aero 蓝框与虚线焦点框）：
- `Button`（`Primary` / `Secondary` / `Ghost` / `Icon`）：Normal / MouseOver / Pressed / KeyboardFocus(`FocusVisualStyle`) / Disabled。
- `TreeViewItem` & `ListViewItem` & `DataGridRow`：Normal / MouseOver / Selected / Selected+Inactive / KeyboardFocus。
- `TextBox` & `ComboBox`：Normal / MouseOver / KeyboardFocused / Disabled / ValidationError。
- `TabItem`：Normal / MouseOver / Selected（底部 2px Accent 指示条）+ 关闭按钮独立 Hover。
- `ScrollBar`：纤细 8px 轨道、无上下冗余箭头按钮、Hover 自动加宽至 10px。
- 所有纯图标按钮必须配置 `ToolTip` 与 `AutomationProperties.Name`；当前已绑定的快捷键：`Ctrl+O` 打开、`Ctrl+T` 过滤程序集树、`Ctrl+F` 页内查找、`Ctrl+Shift+F` 全局 FTS5 搜索、`Ctrl+Shift+D` 新建比对、`Alt+Left/Right` 前进后退、`F1` 打开内置帮助窗口（编辑器内 `F12` 符号跳转定义为后续可选增强）。

---

## 6. UI 性能硬性约束

1. **全量虚拟化**：所有 `TreeView`、`ListView`、`DataGrid` 强制启用 `VirtualizingStackPanel.IsVirtualizing="True"`、`VirtualizationMode="Recycling"`、`ScrollUnit="Pixel"`。
2. **惰性节点展开**：加载 500 个程序集时，左侧树仅创建顶层 Assembly 节点；展开 Assembly 时再按需生成 Namespace 节点，展开 Type 时再加载成员。
3. **非阻塞反编译与渐进展示**：点击类型/方法时立即显示骨架占位与“正在反编译...（可取消）”，旧请求通过 `CancellationTokenSource` 自动取消，绝不堆积过时渲染任务。
4. **批量 UI 节流**：后台扫描/比对产生进度与结果时，通过 `Channel<T>` + 50ms 节流批次刷新 `ObservableCollection`，避免高频 `Dispatcher.Invoke` 拖慢 UI 线程。
5. **自动化视觉质量门禁**：P0/P1/P2 每个 UI 里程碑完成后，均使用静态 XAML 审计（检查硬编码颜色、非 4px 间距、缺失控件状态、Emoji 残留）与离屏渲染截图进行视觉验收。
