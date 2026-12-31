# NetPeek

Windows 桌面端 .NET 静态反编译、全文搜索、引用分析、Dataverse 插件分析与智能差异比对工作台（`.NET 10` + `WPF` + `SQLite WAL/FTS5`，GUI + CLI）。默认 Cool Graphite Light 主题（可切换深色），内置帮助（`F1`）与 [USER-GUIDE.md](docs/USER-GUIDE.md)。

## 核心能力
- **静态加载与反编译**：纯静态 `PEReader`/`MetadataReader`（禁 `Assembly.Load`）、多模块 `.netmodule`、6 级依赖解析、`C#`/`IL`/双栏查看、`F12`/`Ctrl+Click` 符号跳转、128 MB 内存 LRU 缓存、MRU 最近打开（15 条）。
- **7 层差异引擎与批量比对**：文件配对 → SHA-256 → Metadata → 4 步签名配对 → Normalized IL → 编译噪声隔离 → 按需 `MyersTextDiffService` 双栏 Diff；支持目录/ZIP/NUPKG（`SafeArchiveExtractor` 安全解压）、HTML 与 UTF-8 BOM CSV 报告。
- **搜索与导出**：SQLite FTS5 全文搜索、静态调用/读写/重写引用图、`.sln`/`.csproj`/`.cs` 导出（失败单类型隔离至 `EXPORT-FAILURES.txt`）、嵌入式资源预览。
- **Dataverse 专项**：免 `pac.exe` 直读 Solution ZIP/解包目录，静态提取插件实体/字段/SDK 调用与步骤，支持方案比对（代码 + 步骤配置）；`Secure`/`Unsecure Configuration` 仅存 SHA-256 脱敏指纹。

## 数据目录
- 缓存与 FTS5 索引：`%LOCALAPPDATA%\NetPeek\Cache\netpeek-cache.db`（默认配额 `512 MB`，`64–4096 MB` LRU 自动淘汰）
- 临时解压隔离区：`%LOCALAPPDATA%\NetPeek\Temp\session_<guid>\`（退出清理，启动清扫 >24h 孤儿目录）

## 常用命令
```powershell
dotnet build desktop/NetPeek/NetPeek.slnx -c Release
dotnet test desktop/NetPeek/tests/NetPeek.Tests/NetPeek.Tests.csproj -c Release
pwsh -File build-to-desktop.ps1 -Tool NetPeek
# CLI 用法见 docs/USER-GUIDE.md（cli\netpeek.exe）
```

## 文档
- [docs/DESIGN.md](docs/DESIGN.md) — 架构、安全、算法、存储、UI 令牌与并发设计
- [docs/USER-GUIDE.md](docs/USER-GUIDE.md) — 界面工作流、快捷键与 CLI 手册
- [docs/THIRD-PARTY-NOTICES.md](docs/THIRD-PARTY-NOTICES.md) — 依赖与许可证
- [AGENTS.md](AGENTS.md) — AI 开发红线与索引
