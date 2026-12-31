# NetPeek

> Windows 桌面端 .NET 反编译、全文搜索、Dataverse 插件分析与智能差异比对平台（`.NET 10` + `WPF` + `SQLite WAL/FTS5`，**v0.1.1**）

默认采用明亮清爽的 **Cool Graphite Light（白天）** 工程工作台主题（右上角可一键切换深色并自动持久化），内嵌自定义多分辨率等轴棱镜应用图标 `src/NetPeek.App/Assets/app.ico`。内置 **帮助** 窗口（快捷键 `F1`）与离线指南 [USER-GUIDE.md](docs/USER-GUIDE.md)。

## v0.1.1 新增（P8 实用阅读打磨）

- **A1 — 编辑器内 `F12` / `Ctrl+Click` 符号跳转定义**：在 C# 单遍反编译输出时通过自定义 `ITokenWriter` 捕获 `SymbolReferenceSpan`（随 128 MB LRU 一同按字节计费缓存，零二次反编译开销，IL 视图不受影响）；支持光标处 `F12` 二分定位与 `Ctrl` 悬停高亮下划线左键跳转（优先命中已加载程序集树，缺失时尝试 6 级 `AssemblyDependencyResolver` 只读载入，无缝衔接 `Alt+Left` / `Alt+Right` 导航栈）。
- **A2 — 最近打开历史下拉菜单（MRU）**：`UserPreferencesStore` 原子持久化 `RecentOpenEntries`（最多 15 条，按规范化路径去重并区分 `File` / `Folder` / `SolutionZip`，启动静默剔除坏记录）；顶栏新增「最近」下拉按钮，失效路径灰显禁用并可单项移除，支持「清空历史」。
- **A3 — SQLite 缓存磁盘配额自动淘汰**：`SqliteAnalysisCacheStore` 新增 `CacheMaxSizeMb`（默认 `512 MB`，范围 `64–4096 MB`），按 `LastAccessedAtUtc` 升序分批 LRU 淘汰并按需 `PRAGMA incremental_vacuum` 回收空间；「设置」弹窗显示缓存路径、当前占用、上限滑块/数值框与「立即清理」。

## v0.1.0 已定稿里程碑

- **P0 — 基础架构与静态加载**：纯静态 `System.Reflection.Metadata` / `PEReader` 读取（严禁 `Assembly.Load`）、多模块 `.netmodule` 支持、6 级依赖解析、非托管/损坏 PE 隔离、虚拟化惰性程序集树。
- **P1 — C# / IL 按需反编译**：`ICSharpCode.Decompiler` 集成、多标签、前进/后退、面包屑、`C#` / `IL` / `C# | IL 双栏`、AvalonEdit 语法高亮与折叠、`Ctrl+F` 页内查找、全量 6 项反编译选项与自定义依赖目录设置弹窗（`设置`）、SHA-256 键控 128 MB 字节计费内存 LRU 缓存。
- **P2 — 7 层程序集差异引擎与 SQLite WAL 缓存**：文件配对、全模块 SHA-256、Metadata + 资源哈希比对、4 步确定性成员配对、完整 Normalized IL（Token 解析 + 指令索引分支 + 异常区域 + 三级编译器生成成员归并）、编译噪声隔离、双栏同步 `MyersTextDiffService` Diff、数据库损坏自恢复。
- **P3 — 文件夹/压缩包批量比对与 CLI**：ZIP / NUPKG / 嵌套压缩包、`SafeArchiveExtractor`（ZIP Slip / ZIP Bomb / 符号链接 / 嵌套深度防护）、HTML & UTF-8 BOM CSV 报告、退出码优先级 `2 > 3 > 1 > 0`。
- **P4 — SQLite FTS5 全文搜索与静态引用分析**：按 `(FileHash, IndexVersion)` 增量索引、类型 / 成员 / 字符串常量(`ldstr`) / 反编译代码检索、入站/出站调用、字段读写、接口实现与方法重写分析（双击直达定位）。
- **P6 — Dataverse 插件与解决方案 ZIP 专项分析（交互式闭环）**：
  - 无需安装或调用 `pac.exe`，直接安全解析 Solution ZIP（亦兼容 `pac solution unpack` 解包目录）；
  - 识别 `IPlugin` / `CodeActivity` / 基类 / 辅助类，静态提取实体/字段/OrgService/QueryExpression/FetchXML/ExecutionContext 调用；
  - 解析注册步骤与 Pre/Post Image（未知 `SdkMessageId` 显式标 `Unknown`），**Secure / Unsecure Configuration 仅比对 SHA-256 并全程脱敏**；
  - 交互式 `DV` 面板：点击插件类型或注册步骤直接反编译 C# / IL 代码并在顶部横幅展示上下文与脱敏步骤详情；支持 **载入程序集树**、**提取 DLL**（含 `solution.xml` / `customizations.xml`）、**方案比对**（底部独立展示 `Dataverse 步骤配置差异`）；
  - 会话期间按需保留临时解压 DLL 以支持即时反编译与 ZIP vs ZIP 双栏 Diff，切换或退出自动清理（启动清扫超 24 小时孤立目录）。
- **P7 — 导出、资源预览、偏好、帮助与完整 CLI**：导出程序集/命名空间/类型为 `.sln` + `.csproj` + `.cs`（单类型异常隔离并输出 `EXPORT-FAILURES.txt`）、嵌入式资源图片/文本/Hex 预览与另存、用户偏好持久化、历史比对会话回放、内置 **帮助** 窗口（`F1`），以及完整零依赖 CLI 命令族。

## 后续暂缓 / 可选演进

- **P5 — D365 Finance & Operations 专属适配器**：暂缓（待提供真实 F&O 样例后独立接入 `IPlatformAdapter`）。
- **P8 — 进阶可选扩展**：Portable PDB 行号对照、`BenchmarkDotNet` 独立基准项目、安装包/CI 模板与持久化 L4 反编译缓存（`F12` 符号跳转、最近打开菜单与 SQLite 磁盘配额淘汰已在 v0.1.1 落地）。

## 常用构建、测试与发布命令

```powershell
# 编译整个 NetPeek 解决方案（Release，WarningsAsErrors）
dotnet build desktop/NetPeek/NetPeek.slnx -c Release

# 运行全部单元测试
dotnet test desktop/NetPeek/tests/NetPeek.Tests/NetPeek.Tests.csproj -c Release

# 发布 GUI 与 CLI（Windows 下区分输出目录避免 NetPeek.exe / netpeek.exe 大小写冲突）
dotnet publish desktop/NetPeek/src/NetPeek.App/NetPeek.App.csproj -c Release -o desktop/NetPeek/dist/publish/app
dotnet publish desktop/NetPeek/src/NetPeek.Cli/NetPeek.Cli.csproj -c Release -o desktop/NetPeek/dist/publish/cli
```

## CLI 用法（`cli\netpeek.exe`）

```powershell
netpeek compare <sourceA> <sourceB> [--report html|csv --out <path>] [--parallel <N>] [--cache|--no-cache] [--verbose]
netpeek decompile <assemblyPath> [--type <FullName>] [--lang cs|il] [--out <file>]
netpeek search <assemblyOrDir> <query> [--kind all|type|member|stringliteral] [--limit N]
netpeek export <assemblyPath> --out <dir> [--namespace <ns>] [--type <FullName>] [--no-proj]
netpeek dataverse inspect <solutionZip|unpackedDir|pluginDll>
netpeek dataverse compare <solutionA> <solutionB>
netpeek cache [--stats | --clear]
netpeek --version
```

退出码优先级（高 → 低）：`2`（分析失败/异常）> `3`（存在 `Unknown`）> `1`（存在代码或步骤差异）> `0`（无实质差异）。

## 文档索引

| 文档 | 说明 |
|------|------|
| [docs/USER-GUIDE.md](docs/USER-GUIDE.md) | 面向用户的完整操作指南与 Dataverse 工作流 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构、模块拓扑、核心接口与并发策略 |
| [docs/DATA-MODEL.md](docs/DATA-MODEL.md) | 领域模型与 SQLite Schema v3 / FTS5 结构 |
| [docs/COMPARISON-ALGORITHM.md](docs/COMPARISON-ALGORITHM.md) | 7 层差异引擎、4 步配对与 Normalized IL 算法 |
| [docs/CACHE-DESIGN.md](docs/CACHE-DESIGN.md) | 版本化缓存层、损坏自恢复与并发策略 |
| [docs/SECURITY.md](docs/SECURITY.md) | 纯静态分析红线、压缩包防护、临时目录生命周期与脱敏 |
| [docs/UI-DESIGN.md](docs/UI-DESIGN.md) | Cool Graphite 双主题（默认浅色）、布局与控件规范 |
| [docs/PERFORMANCE.md](docs/PERFORMANCE.md) | 500v500 基准口径、Task 0 实测数据与性能机制 |
| [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) | 阶段路线图、完成状态与风险矩阵 |
| [docs/THIRD-PARTY-NOTICES.md](docs/THIRD-PARTY-NOTICES.md) | `Directory.Packages.props` 精确锁定依赖与许可证 |
| [docs/SPIKE-REPORT.md](docs/SPIKE-REPORT.md) | Task 0 技术验证原型实测报告（历史基线） |
| [docs/PLAN.md](docs/PLAN.md) / [docs/PLAN-SUPPLEMENT.md](docs/PLAN-SUPPLEMENT.md) | 原始设计计划归档（历史基线） |
