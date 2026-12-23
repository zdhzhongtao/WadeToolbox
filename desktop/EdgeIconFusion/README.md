# EdgeIconFusion（Edge 图标融合）

把任意来源图标（SVG / ICO / PNG / JPG / BMP / GIF / WebP）与 Edge 徽标合成为多尺寸 `Edge Profile.ico`，一键替换本机 Edge 某个 Profile 的图标，让多 Profile 窗口/任务栏一眼区分。由原独立仓库 `EdgeIconFusion` 的 Python 脚本整理重写为 WPF 桌面工具。

## 结构

- `EdgeIconFusion.csproj`：WPF 界面（拖拽 / 浏览 / `Ctrl+V` 剪贴板粘贴源图标、替换前后对比、浅/深任务栏实景模拟、棋盘格/浅/深预览背景切换、8 尺寸全量实时预览、Profile 选择、替换/导出/恢复），支持深浅色主题与原生深色标题栏。
- `EdgeIconFusion.Core/`：纯逻辑（零 WPF）：
  - `IconImageLoader`：SkiaSharp 单次编解码读取 PNG/JPG/BMP/GIF/WebP/ICO（多帧取最大帧），Svg.Skia 矢量渲染 SVG；自动应用 EXIF 方向、限制超大图、零分配裁透明边距。
  - `EdgeIconComposer`：缓存解码后的内嵌 Edge 徽标（`Assets/edge-logo.png`）与不可变源图像，把用户图标作为左下角角标（可选白色圆角底板 / 透明裁剪 / 角标比例），每个尺寸独立绘制。
  - `IcoWriter`：写入 16/20/24/32/40/48/64/256 共 8 个尺寸（与 Edge 自带 `Edge Profile.ico` 帧结构一致：小尺寸 32bpp DIB + AND 掩码，256 为 PNG）。
  - `EdgeProfileService`：以共享读模式只读解析 Edge `Local State` 的 `profile.info_cache` 并自然排序枚举 Profile；替换前备份原图标与原头像 PNG（首次分别保留 `Edge Profile.original.ico` / `Edge Profile Picture.original.png`），原子写入并支持「恢复原图标」同步还原。
  - `CommandLineOptions` / `CliRunner`：无界面命令行（自动化/脚本）。
  - `IconFusionSettingsStore` / `Theme` / `IconFusionLog`。
- `EdgeIconFusion.Tests/`：xunit 单元测试（解码/裁剪/合成/ICO 帧/Profile 解析/备份恢复/命令行/设置/主题）。

## 使用

```powershell
# 界面模式（可直接把图标文件拖进窗口）
dotnet run --project desktop/EdgeIconFusion/EdgeIconFusion.csproj -c Release

# 编译到桌面（单文件 exe）
pwsh -File build-to-desktop.ps1 -Tool EdgeIconFusion
```

界面流程：① 选择源图标 → ② 选择 Edge Profile（或手动填目录名）→ ③ 调整底板/裁剪/角标大小 → ④ 点击「替换到所选 Edge Profile 图标」（或「导出 ICO 文件…」）。替换后请**完全退出并重新启动 Edge** 使图标生效；任务栏固定项如仍显示旧图标，取消固定后重新固定即可。

### 命令行（无界面）

```powershell
EdgeIconFusion.exe --input logo.svg --output "D:\Edge Profile.ico"
EdgeIconFusion.exe --input logo.png --profile "Profile 1" --apply
EdgeIconFusion.exe --list-profiles
```

- `--scale <25-75>`：角标占画布比例（默认 50，原脚本为主图一半宽度）。
- `--no-plate`：不使用白色圆角底板（原脚本的直接叠加）。
- `--no-trim`：不自动裁掉源图标透明边距。
- `--overwrite-picture`：同时替换 `Edge Profile Picture.png`（若该 Profile 存在）。
- `--user-data-dir <目录>`：指定 Edge User Data 目录（默认 `%LOCALAPPDATA%\Microsoft\Edge\User Data`）。
- 命令行模式下结果同时写入 `%APPDATA%\WadeToolbox\EdgeIconFusion\cli-result.txt`（退出码 0/1）。

## 与 WorkspaceLauncher 联动

WorkspaceLauncher 的「项目图标（Edge 图标融合）」按钮会启动本程序并带上项目配置的 `--profile <目录名>` 预选 Profile；程序路径优先取 WorkspaceLauncher 设置，留空则自动在数据目录、桌面（`EdgeIconFusion-*.exe`）、PATH 中查找。

## 运行数据

| 路径 | 说明 |
| --- | --- |
| `%APPDATA%\WadeToolbox\EdgeIconFusion\settings.json` | 主题、上次源图标/Profile、底板/裁剪/角标比例（原子写 + `.bak`） |
| `%APPDATA%\WadeToolbox\EdgeIconFusion\backups\<Profile>\` | 替换前备份：`Edge Profile.original.ico`（首次原图，可一键恢复）与最近 10 份时间戳备份 |
| `%APPDATA%\WadeToolbox\EdgeIconFusion\app.log` | 诊断日志（512 KB 轮转） |

> 只替换所选 Profile 目录下的 `Edge Profile.ico`（可选 `Edge Profile Picture.png`），不修改 Edge 的 `Local State` 或其他配置。

## 测试

```powershell
dotnet test desktop/EdgeIconFusion/EdgeIconFusion.Tests/EdgeIconFusion.Tests.csproj -c Release
```
