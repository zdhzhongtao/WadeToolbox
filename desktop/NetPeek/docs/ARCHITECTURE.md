# NetPeek 总体架构设计 (ARCHITECTURE.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> Target Platform: Windows Desktop (.NET 10 LTS + WPF)

---

## 1. 架构分层与项目拓扑

NetPeek 严格遵循“核心逻辑与 UI 彻底解耦、通用 .NET 分析与平台适配器分离、GUI 与 CLI 共享同一套分析内核”的设计原则。

### 1.1 正式代码目录结构（P0 起建立）

```
desktop/NetPeek/
├── docs/                       架构、数据模型、算法、缓存、性能、安全、UI、实施计划
├── spikes/                     Task 0 可丢弃技术验证原型（不随发行版打包）
├── Directory.Build.props       统一 .NET 10 / Nullable / TreatWarningsAsErrors / 版本常量
├── Directory.Packages.props    中央包管理（全部固定精确版本号）
├── NetPeek.slnx                独立解决方案（后期同步挂入 WadeToolbox.slnx）
├── src/
│   ├── NetPeek.Core/           领域模型、公共接口、版本常量与扩展点定义（零 WPF/SQLite/Decompiler 依赖）
│   ├── NetPeek.Analysis/       静态元数据读取、Normalized IL、反编译封装、差异引擎、搜索/导出/资源、平台适配器
│   │   ├── Metadata/           PEReader + System.Reflection.Metadata 读取器、CanonicalTypeProvider 与依赖解析器
│   │   ├── Decompiler/         ICSharpCode.Decompiler C#/IL 封装、128MB LRU 内存缓存、异步取消
│   │   ├── IL/                 NormalizedILEncoder（Token 解析、指令索引标准化、EH 区域）
│   │   ├── Diff/               AssemblyComparisonEngine、MyersTextDiffService、ComparisonReportExporter（HTML/CSV）
│   │   ├── Archives/           SafeArchiveExtractor（ZIP/NUPKG/Solution ZIP 安全解压与临时目录清理）
│   │   ├── Search/             StaticReferenceAnalyzer（FTS5 符号文档与调用/读写/重写引用图提取）
│   │   ├── Export/             CodeExporterService（.sln / .csproj / .cs 导出与 EXPORT-FAILURES.txt 隔离）
│   │   ├── Resources/          ResourceContentService（嵌入式资源图片/文本/Hex 读取与另存）
│   │   └── Adapters/Dataverse/ DataverseAnalyzer（Solution ZIP 解析、插件静态分析与步骤配置脱敏比对）
│   ├── NetPeek.Storage/        SqliteAnalysisCacheStore（SQLite WAL + Schema v2/FTS5 + 损坏自恢复）、UserPreferencesStore
│   ├── NetPeek.Cli/            `netpeek` 命令行工具（零依赖手写 CliRunner：compare / decompile / search / export / dataverse / cache）
│   └── NetPeek.App/            WPF + CommunityToolkit.Mvvm 桌面工作台（AvalonEdit + Cool Graphite 双主题，默认浅色）
├── tests/
│   └── NetPeek.Tests/          xUnit 单元测试（34/34 通过），通过 TestAssemblyCompiler 动态编译真实 C# 样本（不提交客户 DLL）
└── dist/publish/               本地构建发布输出（app/NetPeek.exe 与 cli/netpeek.exe，不入库）
```

> 注：`benchmarks/NetPeek.Benchmarks`（`BenchmarkDotNet` 独立基准项目）与 `Adapters/D365FO`（P5）按规划延后至后续版本。

### 1.2 模块依赖关系图

```mermaid
flowchart TD
    App["NetPeek.App (WPF / MVVM / AvalonEdit)"]
    Cli["NetPeek.Cli (Console / Zero-Dep CliRunner)"]
    Analysis["NetPeek.Analysis (Metadata / IL / Decompiler / Diff / Archives / Adapters)"]
    Storage["NetPeek.Storage (SQLite / WAL / Cache / FTS5)"]
    Core["NetPeek.Core (Domain Models / Interfaces / Options)"]

    App --> Core
    App --> Analysis
    App --> Storage

    Cli --> Core
    Cli --> Analysis
    Cli --> Storage

    Analysis --> Core
    Storage --> Core
```

**严格依赖红线**：
- `NetPeek.Core` **不引用**任何第三方重型框架（仅 BCL + `Microsoft.Extensions.Logging.Abstractions`）。
- `NetPeek.Analysis` **不引用** WPF (`PresentationFramework`)，确保纯后台执行与 CLI 100% 复用。
- `NetPeek.Analysis.Metadata` / `IL` / `Diff` **不直接引用** `Adapters.D365FO` 或 `Adapters.Dataverse`；所有平台能力通过 `IPlatformAdapter` 在 DI 组合根注册。
- `NetPeek.App` 的 View (`.xaml` / `.xaml.cs`) 不包含任何元数据读取、反编译或比对逻辑；ViewModel 只调用服务接口并负责 UI 状态编排与节流绑定。

---

## 2. 核心接口契约（`NetPeek.Core.Abstractions/Interfaces.cs`）

以下为 v0.1.0 实际落地的全部核心接口（IL 标准化由 `NetPeek.Analysis.IL.NormalizedILEncoder` 直接提供）：

| 接口 | 核心职责 |
| --- | --- |
| `IMetadataReaderService` | `ReadAssemblyAsync`：纯静态 `PEReader` 读取程序集元数据（绝不 `Assembly.Load`） |
| `IAssemblyDependencyResolver` | `Resolve` / `ResolveAll`：6 级优先级依赖探测与版本/Token 隔离 |
| `IDecompilerService` | `DecompileAssemblyHeaderAsync` / `DecompileTypeAsync` / `DecompileMemberAsync` / `ClearMemoryCache` |
| `IAssemblyComparisonEngine` | `CompareAsync`：支持单文件、目录、ZIP/NUPKG、混合源，以及 `KeepExtractedArchives` 供 GUI 按需 Diff |
| `IComparisonReportExporter` | `ExportHtmlAsync` / `ExportCsvAsync`：HTML（实体防 XSS）与 UTF-8 BOM CSV 报告 |
| `ISafeArchiveExtractor` | `ExtractAssembliesAsync`：防护 ZIP Slip / 符号链接 / ZIP Bomb / 嵌套炸弹的安全解压 |
| `ITextDiffService` | `ComputeSideBySide`：零依赖 Myers 行级双栏同步 Diff（`MyersTextDiffService`） |
| `IAnalysisCacheStore` | `IAsyncDisposable`：L1 哈希缓存、L2+L3 `AssemblyCache`（GZip）、历史 `ComparisonSessions` 持久化与回放、统计与清理 |
| `IStaticReferenceAnalyzer` | `AnalyzeAssemblyAsync`：提取类型/成员/字符串常量文档与静态引用关系图 |
| `ISearchIndexStore` | `IsIndexedAsync` / `IndexAssemblyAsync` / `IndexDecompiledTextAsync` / `SearchAsync` / `FindReferencesAsync`（SQLite FTS5） |
| `IDataverseAnalyzer` | `AnalyzePluginAssemblyAsync` / `AnalyzeSolutionAsync(..., keepExtractedFiles)` / `ExtractSolutionArtifactsAsync` / `CompareSolutionsAsync` |
| `ICodeExporterService` | `ExportAsync`：导出 `.sln` / `.csproj` / `.cs` 与 `EXPORT-FAILURES.txt` 单类型隔离清单 |
| `IResourceContentService` | `ReadEmbeddedResourceAsync` / `SaveResourceAsync`：嵌入式资源图片/文本/Hex 预览与另存 |
| `IPlatformAdapter` | `AdapterId` / `DisplayName` / `CanHandle(sourcePath, assemblies)`：平台专属适配器扩展点（当前已接入 `dataverse`） |

---

## 3. 依赖解析策略（P0 即落地）

依赖解析严格按优先级顺序探查，且按 `(Name, Version, PublicKeyToken)` 精确隔离同名不同版本：

1. **同目录（含多模块同目录）**：请求程序集所在文件夹。
2. **用户配置的搜索路径列表**：如 F&O `PackagesLocalDirectory\...\bin` 或自定义 SDK 目录。
3. **当前已打开工作区内的程序集集合**：优先匹配完全相同的 `PublicKeyToken` + 最接近版本号。
4. **本地 NuGet 缓存**：`%USERPROFILE%\.nuget\packages\<name>\<version>\lib\...`。
5. **.NET Runtime & Targeting Packs**：`C:\Program Files\dotnet\packs\` 与 `shared\`。
6. **.NET Framework Reference Assemblies**：`C:\Program Files (x86)\Reference Assemblies\Microsoft\Framework\.NETFramework\` 与 GAC 只读探测（仅读文件路径，不加载）。

**降级规则**：
- 任何缺失依赖或版本冲突均写入 `DependencyResolutionLog` 面板展示，**绝不阻塞**程序集树浏览与元数据读取；
- `ICSharpCode.Decompiler` 显式配置 `ThrowOnAssemblyResolveErrors = false`，缺失基类/类型签名时在对应成员标记 `Partial` 提示而不影响其他类型反编译。

---

## 4. `ICSharpCode.Decompiler` 能力边界与应对

基于 Task 0 验证原型实测结论（详见 `docs/SPIKE-REPORT.md`）：

| 能力项 | 实测结论 | NetPeek 工程应对策略 |
| --- | --- | --- |
| 常规 .NET Framework 4.x / .NET 5～10 DLL/EXE | 完整支持 C# 与 IL 反编译，兼容 .NET 10 运行时（目标 `netstandard2.0`） | 统一通过 `IDecompilerService` 封装并缓存 |
| 多模块程序集（`.netmodule`） | `CSharpDecompiler(mainDll)` **不会**自动反编译外部 `.netmodule` 中定义的类型；但以 `new PEFile(netmodulePath)` 配合宿主 `UniversalAssemblyResolver` 独立反编译 `.netmodule` **完全成功** | NetPeek 通过 `MetadataReader.AssemblyFiles` 显式发现并挂载每个 `.netmodule`，为每个模块独立管理 `PEFile` 与反编译上下文；缺失 `.netmodule` 时标记 `Unknown` |
| C# ↔ IL 行级映射 | 无严格 1:1 语句映射 | UI 明确提供“方法/成员级联动”与近似块定位，不承诺逐语句精确高亮 |
| 混淆 / 畸形 IL 方法体 | 部分非法控制流可能抛异常或耗时极长 | 单成员 `try/catch` + `CancellationToken` 超时隔离，异常成员返回诊断注释并允许降级查看原始 IL，不影响同类型其他成员 |
| 导出 `.csproj`/`.sln` | 支持反编译项目生成，但复杂代码不保证零修改重编译 | P7 导出显式加注“反编译生成”头注释并输出失败类型清单 |

---

## 5. 多线程与并行调度架构

严禁无界 `Task.WhenAll`。v0.1.0 实际采用以下三级有界并发控制：

- **快速 I/O & 元数据/IL 通道**：`AssemblyComparisonEngine` 使用 `Parallel.ForEachAsync` + `MaxDegreeOfParallelism = Math.Clamp(Environment.ProcessorCount, 2, 8)`（可在 CLI `--parallel` 调整）。
- **重型反编译通道（大程序集保护）**：`IcsDecompilerService` 内置 `SemaphoreSlim(2, 2)` 并发闸门与 128 MB 字节计费内存 LRU 缓存（单文件超过 15 MB 的大程序集反编译自动串行化），防止多个大 DLL 同时展开 AST 导致内存峰值暴涨。
- **串行化 SQLite 写门禁**：`SqliteAnalysisCacheStore` 使用 WAL 模式 + `busy_timeout = 5000` + `SemaphoreSlim(1, 1)` (`_writeLock`) 保护全部写入事务，杜绝多线程 `SQLITE_BUSY` 竞争。
