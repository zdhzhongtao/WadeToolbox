# WorkspaceLauncher（项目工作区启动台）

按项目组织测试链接、生产链接、常用目录、笔记与本地工具的 WPF 桌面启动台。零凭据存储、默认不联网、支持深浅色主题，运行数据全部写在 `%APPDATA%\WadeToolbox\WorkspaceLauncher\`，程序目录保持只读。

## 结构

- `WorkspaceLauncher.csproj`：WPF 界面（`MainWindow`、`ProjectEditDialog`、`ProdConfirmDialog`、`SettingsWindow`、`Views/UrlPickerDialog`、`Views/ScaffoldDialog`、`Views/EdgeProfilePickerDialog`）与内嵌脱敏示例 `projects.example.json`；单实例（`Local\WadeToolbox-WorkspaceLauncher` 互斥量，二次启动激活已有窗口）；常驻托盘（左键显示、右键菜单退出）。
- `WorkspaceLauncher.Core/`：纯逻辑（零 WPF / 零第三方依赖），含 `Models`、`LauncherJsonContext`（`System.Text.Json` 源生成）、`AtomicFile`、`ConfigStore`、`ConfigValidator`、`ActionPlanner`、`ProcessLauncher`、`UrlMatcher`、`UsageStore`、`Theme`，以及 `EdgeProfileCatalog`、`ConnectivityProbe`、`CrScaffoldService`、`ToolboxIntegration`。
- `WorkspaceLauncher.Tests/`：xunit 单元测试（校验、备份与导入导出、生产拦截、白名单启动、地址反查、使用统计与日志轮转、场景计划、CR 脚手架、Edge Profile 读取、连通性探测与工具箱联动）。

## 运行数据

| 文件 | 说明 |
| --- | --- |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\projects.json` | 唯一需备份的项目配置（UTF-8 JSON，`schemaVersion: 1`） |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\settings.json` | 主题、排序开关、可选 Edge/MdViewer/WorkIndex/EdgeIconFusion 路径、托盘热键开关、个人笔记库路径、`productionHosts` 生产主机名清单 |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\usage.json` | 最近启动时间与次数（可删，自动重建） |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\launch.log` | 最近 100 条动作执行日志（自动轮转） |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\backups\` | 每次保存前的历史备份（最多保留 10 份） |
| `%APPDATA%\WadeToolbox\WorkspaceLauncher\app.log` | 诊断日志（512 KB 轮转） |

## 常用字段（`projects.json`）

- `schemaVersion`：固定为 `1`；读取到更高版本时拒绝加载并保留原文件。
- `projects[].id`：稳定标识（小写字母、数字、连字符）。
- `name` / `group` / `aliases` / `pinned` / `disabled`：列表展示、检索、置顶与停用控制。
- `browser.profileDirectory`：Edge Profile 目录名（如 `Default`、`Profile 1`）；留空使用系统默认浏览器。配置了但目录不存在时明确报错，不静默回退。
- `testUrls` / `prodUrls`：`{ id, label, url }`。含 `prod` / `production` / `prd` / `live` 等生产特征的 URL、以及任一项目 `prodUrls` 已出现的主机（跨项目查重）禁止录入 `testUrls`；设置页“生产主机名清单”（`productionHosts`，支持 host 或 host/path）命中的地址同样拒绝写入 `testUrls`；`testUrls` 保存前弹窗列出全部 host 供二次核对；`prodUrls` 永不进入“一键开工”，点击必弹二次确认且默认焦点在“取消”。
- `folders`：`{ id, label, path }`（绝对路径）。
- `tools`：`{ id, label, exe, args }`（`exe` 必须为本机绝对路径且扩展名仅允许 `.exe` / `.com` / `.lnk`，拒绝 UNC/设备路径；`args` 为参数数组，不经 shell 拼接）。
- `note`：`{ id, label, type: "obsidian" | "file", vault, path }`。
- `vpnHint`：测试主机提示文本，配合「检测测试主机连通性」按钮做只读 DNS + TCP 建连探测（3 秒超时，结果横幅显示 DNS/端口结论）。
- `crScaffold`：`{ workRoot, prefix, subDirs }`，配合「＋ 创建 CR / 排查目录」生成 `{prefix}{number}.{yyyyMMdd}` 目录与固定子目录、`排查记录.md`（frontmatter 含 `project/source: "workspacelauncher"`），可勾选登记到 PersonalNote；仅允许 workRoot 下，不覆盖已有目录。
- `workIndexProject`：安全 token，配合「WorkIndex 终端（仅本项目）」生成 `cmd /k "wi.cmd search --project <token>"`；找不到命令时提示配置路径。
- `scenes`：`{ id, name, actionIds }`，项目编辑对话框「扩展与场景」页签勾选动作、批量按 `ActionIds` 顺序执行（跳过未知/重复/生产动作），主窗口以卡片展示。
- `note` 的 `vault` 可由 Edge 之外读取 `%APPDATA%\obsidian\obsidian.json` 解析库路径；「打开笔记目录」直达本地笔记父目录。

## 生产隔离、URL 选择与保存行为

- **生产隔离**：跨项目 `prodUrls` 主机查重 + 可配置 `productionHosts` 清单 + 保存 `testUrls` 前 host 二次核对；`ActionPlanner` 永不输出 `prodUrls`。
- **剪贴板地址反查**：`Ctrl+Shift+V` 提取剪贴板内全部 URL；仅一个时直接反查，多个时弹 `UrlPickerDialog` 选择（支持含括号的链接）。
- **保存行为**：`Save(config, fs, onlyProjectIds)` 允许只保存本次修改的项目（旧项目里的非法值不再阻塞其它项目保存）；备份统一落在 `backups\projects-*.json`（最多 10 份），不再另写 `.bak`；保存/导入前执行全量校验。
- **生产标签规则**：`pre-prod` / `pre-production` / “类生产 UAT”等标签仍按 Warning 处理，不阻断保存（仅 `prod` / `production` 等明确生产特征作为 Error）。

## 托盘、热键与工具箱联动

- 设置页「托盘、全局热键与工具箱联动」可配置 `EnableTrayHotkey`（默认开启）、`WorkIndexCommandPath`、`EdgeIconFusionPath`、`PersonalNoteVaultPath`，并可一键读取 Edge `Local State` 的 Profile 候选。
- 主窗口常驻托盘：右键「显示主窗口 / 退出」，`Alt+Space` 全局热键呼出；关窗默认隐藏到托盘（关闭该设置后关窗即退出）。
- 项目编辑对话框「从 Edge 读取…」读取 `%LOCALAPPDATA%\Microsoft\Edge\User Data\Local State` 的 `profile.info_cache`，过滤非法目录名并排序；主窗口「项目图标（Edge 图标融合）」会启动 `EdgeIconFusion.exe` 并带上项目的 `--profile <目录名>` 预选 Edge Profile（未配置路径时自动在数据目录、桌面 `EdgeIconFusion-*.exe`、PATH 中查找）。
- 场景模板与 CR 脚手架均在工作区目录内完成，不写业务目录。

## 快捷键

- `Alt+Space`：全局热键呼出/隐藏主窗口
- `Ctrl+F`：聚焦左侧项目搜索框
- `Ctrl+N`：新建项目
- `Ctrl+Shift+V`：剪贴板地址反查
- `F5`：重新读取磁盘配置与路径状态

## 常用命令

```powershell
dotnet test desktop/WorkspaceLauncher/WorkspaceLauncher.Tests/WorkspaceLauncher.Tests.csproj -c Release
dotnet build WadeToolbox.slnx -c Release
pwsh -File build-to-desktop.ps1 -Tool WorkspaceLauncher
```

当前 82 项单元测试通过。
