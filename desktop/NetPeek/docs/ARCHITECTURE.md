# NetPeek 总体架构设计 (ARCHITECTURE.md)

> Version: 1.0 (Task 0)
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
│   ├── NetPeek.Core/           领域模型、公共接口、取消与进度契约、扩展点定义（零 WPF/SQLite/Decompiler 依赖）
│   ├── NetPeek.Analysis/       静态元数据读取、Normalized IL、反编译封装、差异引擎、压缩包安全解压、平台适配器
│   │   ├── Metadata/           PEReader + System.Reflection.Metadata 读取器与依赖解析器
│   │   ├── Decompiler/         ICSharpCode.Decompiler C#/IL 封装、反编译选项、异步取消
│   │   ├── IL/                 IL 解码器、Token 解析、指令索引标准化、编译器生成成员归并
│   │   ├── Diff/               文件配对、逐层过滤比对引擎、Myers 文本比对、HTML/CSV 报告器
│   │   ├── Archives/           SafeArchiveExtractor（ZIP/NUPKG/Solution ZIP 安全流式读取）
│   │   └── Adapters/           平台专属适配器（P5: D365FO、P6: Dataverse），通过 IPlatformAdapter 注入
│   ├── NetPeek.Storage/        SQLite WAL、版本化缓存层、Schema 迁移、损坏恢复、FTS5 全文索引（P4）
│   ├── NetPeek.Cli/            `netpeek` 命令行工具（P3: compare / P7: decompile, search, export）
│   └── NetPeek.App/            WPF + CommunityToolkit.Mvvm 桌面工作台（AvalonEdit + 双主题令牌系统）
├── tests/
│   ├── NetPeek.Tests/          xUnit 单元测试、Golden 回归测试、ZIP 安全测试、CLI 一致性测试
│   └── NetPeek.TestAssets/     按需编译的真实 C# 测试程序集样本（绝不提交客户 DLL）
└── benchmarks/
    └── NetPeek.Benchmarks/     BenchmarkDotNet 基准项目（P2 起按需建立）
```

### 1.2 模块依赖关系图

```mermaid
flowchart TD
    App["NetPeek.App (WPF / MVVM / AvalonEdit)"]
    Cli["NetPeek.Cli (Console / System.CommandLine)"]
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

## 2. 核心接口契约（`NetPeek.Core.Abstractions`）

```csharp
// 1. 静态元数据读取（只读 PEReader，绝不 Assembly.Load）
public interface IMetadataReaderService
{
    Task<AssemblyModel> ReadAssemblyAsync(
        string filePath,
        AssemblyReadOptions options,
        CancellationToken cancellationToken = default);
}

// 2. 依赖解析（支持同目录 / 用户目录 / NuGet / .NET Framework / .NET Runtime）
public interface IAssemblyDependencyResolver
{
    DependencyResolutionResult Resolve(
        AssemblyReferenceModel reference,
        string requestingAssemblyPath,
        IReadOnlyList<string> additionalSearchPaths);
}

// 3. 按需反编译服务（C# / IL，支持取消与缓存）
public interface IDecompilerService
{
    Task<DecompileResult> DecompileTypeAsync(
        string moduleFilePath,
        int typeMetadataToken,
        DecompileLanguage language,
        DecompilerOptions options,
        CancellationToken cancellationToken = default);

    Task<DecompileResult> DecompileMemberAsync(
        string moduleFilePath,
        int memberMetadataToken,
        DecompileLanguage language,
        DecompilerOptions options,
        CancellationToken cancellationToken = default);
}

// 4. IL 标准化服务
public interface IILNormalizer
{
    NormalizedMethodResult NormalizeMethod(
        MetadataReader reader,
        MethodBodyBlock body,
        MethodNormalizationContext context);
}

// 5. 逐层差异引擎（支持单文件、目录、ZIP/NUPKG、混合源）
public interface IAssemblyComparisonEngine
{
    Task<ComparisonReportModel> CompareAsync(
        ComparisonSource sourceA,
        ComparisonSource sourceB,
        ComparisonOptions options,
        IProgress<ComparisonProgress>? progress = null,
        CancellationToken cancellationToken = default);
}

// 6. 缓存与持久化仓储
public interface IAnalysisCacheStore
{
    Task<string?> TryGetFileHashAsync(string filePath, long fileSize, long lastModifiedTicks, CancellationToken ct);
    Task<AssemblyCacheEntry?> TryGetAssemblyAsync(CacheLookupKey key, CancellationToken ct);
    ValueTask EnqueueWriteAsync(CacheWriteBatch batch, CancellationToken ct);
    Task SaveComparisonSessionAsync(ComparisonReportModel report, CancellationToken ct);
    Task ClearCacheAsync(CancellationToken ct);
}

// 7. 报告导出器（HTML / CSV，GUI 与 CLI 共用）
public interface IComparisonReportExporter
{
    Task ExportHtmlAsync(ComparisonReportModel report, string outputPath, CancellationToken ct = default);
    Task ExportCsvAsync(ComparisonReportModel report, string outputPath, CancellationToken ct = default);
}

// 8. 平台适配器扩展点（P5 F&O / P6 Dataverse）
public interface IPlatformAdapter
{
    string AdapterId { get; }
    bool CanHandle(PlatformProbeContext context);
    Task<PlatformEnrichmentResult> AnalyzeAsync(PlatformAnalysisContext context, CancellationToken ct);
}
```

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

严禁无界 `Task.WhenAll`。`NetPeek.Analysis` 统一通过 `BoundedAnalysisScheduler` 编排两级并发池：

- **快速 I/O & 元数据/IL 通道**：默认并发度 `Math.Clamp(Environment.ProcessorCount, 2, 8)`（可在设置与 CLI `--parallel` 调整），通过 `Parallel.ForEachAsync` + 有界 `Channel` 控制在飞文件数不超过 `Concurrency * 2`。
- **重型反编译通道（大程序集保护）**：独立信号量 `SemaphoreSlim(maxDecompileConcurrency = 2)` + 基于程序集大小的内存准入控制（> 15MB 的大程序集反编译自动串行化），彻底避免多个 20MB DLL 同时反编译导致 LOH 峰值暴涨。
- **单写者 SQLite 管线**：后台工作线程只读缓存、将写操作异步推入单写者批量事务队列，杜绝写锁争用。
