# WorkspaceLauncher（项目工作区启动台）

按项目组织测试链接、生产链接、目录、笔记与本地工具的 WPF 桌面启动台。零凭据存储、默认不联网、支持深浅色、单实例与常驻托盘（`Alt+Space`）。

## 结构
- `WorkspaceLauncher.csproj`：WPF 界面与内嵌脱敏示例 `projects.example.json`（互斥量 `Local\WadeToolbox-WorkspaceLauncher`）。
- `WorkspaceLauncher.Core/`：纯逻辑（零 WPF/第三方依赖，源生成 JSON、原子写、配置校验、生产隔离、白名单启动、Edge Profile 读取、只读 TCP/DNS 探测、CR 脚手架、工具箱联动）。
- `WorkspaceLauncher.Tests/`：xunit 单元测试。

## 运行数据（`%APPDATA%\WadeToolbox\WorkspaceLauncher\`）
| 文件 | 说明 |
| --- | --- |
| `projects.json` | 项目配置（`schemaVersion: 1`，高版本拒加载） |
| `settings.json` | 主题、外部工具路径、热键、`productionHosts` 生产主机清单 |
| `usage.json` / `launch.log` / `app.log` | 统计与轮转日志（`launch.log` 最近 100 条，`app.log` 512 KB） |
| `backups\` | 保存前历史备份（最多 10 份） |

## 关键约束（`projects.json`）
- **生产隔离**：含 `prod`/`production`/`prd`/`live` 特征、跨项目 `prodUrls` 已出现主机、或命中 `productionHosts` 的地址禁入 `testUrls`（`pre-prod` 仅 Warning）；`ActionPlanner` 永不输出 `prodUrls`，点击必弹二次确认且默认焦点在「取消」。
- **工具白名单**：`tools[].exe` 仅允许本机绝对路径 `.exe`/`.com`/`.lnk`（拒 UNC/设备路径），`args` 数组传参不经 shell。
- **Edge Profile**：留空走默认浏览器；配置但目录不存在时报错不静默回退；支持从 `%LOCALAPPDATA%\Microsoft\Edge\User Data\Local State` 读取并联动 `EdgeIconFusion --profile`。
- **其他**：`crScaffold` 仅限 `workRoot` 内且不覆盖已有目录；`workIndexProject` 启动 `wi.cmd search --project <token>`；`Save(onlyProjectIds)` 避免旧项目错误阻塞其它项目保存。

## 快捷键与命令
- `Alt+Space` 呼出/隐藏 ｜ `Ctrl+F` 搜索 ｜ `Ctrl+N` 新建 ｜ `Ctrl+Shift+V` 剪贴板地址反查 ｜ `F5` 重载。
```powershell
dotnet test desktop/WorkspaceLauncher/WorkspaceLauncher.Tests/WorkspaceLauncher.Tests.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool WorkspaceLauncher
```
