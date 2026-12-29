# NetPeek 核心领域模型与 SQLite 数据模型 (DATA-MODEL.md)

> Version: 0.1.0 (已定稿，与代码对齐)
> 覆盖范围：`NetPeek.Core` 统一领域模型 + `NetPeek.Storage` SQLite Schema v2 持久化与 FTS5 索引。

---

## 1. 核心领域模型（`NetPeek.Core.Models`）

所有模型采用不可变 `record` / `IReadOnlyList<T>` 设计，严格与 WPF `ObservableObject` 解耦（UI 节点模型在 `NetPeek.App` 中按需包装）。

### 1.1 分析快照（`AnalysisSnapshot`）
对应 `ClaudePlan2.md` 文件一致性要求：

```csharp
public sealed record AnalysisSnapshot(
    string FilePath,
    long FileSize,
    DateTimeOffset LastModifiedUtc,
    string Sha256,
    DateTimeOffset AnalysisStartUtc,
    DateTimeOffset AnalysisEndUtc,
    string EngineVersion,
    string AnalysisVersion,
    bool IntegrityVerified);
```

### 1.2 程序集与模块模型（`AssemblyModel` / `ModuleModel`）

```csharp
public sealed record AssemblyModel(
    string Name,
    string FullName,
    Version Version,
    string Culture,
    string PublicKeyToken,
    Guid Mvid,
    string? TargetFramework,
    string FilePath,
    long FileSize,
    string FileHash,                  // 主模块 SHA-256
    string CompositeAssemblyHash,     // 主模块 + 所有 .netmodule 联合 SHA-256（缺失子模块时为 null）
    int ModuleCount,
    bool HasMissingModules,
    AssemblyLoadStatus LoadStatus,
    string? DiagnosticMessage,
    IReadOnlyList<ModuleModel> Modules,
    IReadOnlyList<AssemblyReferenceModel> AssemblyReferences,
    IReadOnlyList<ResourceModel> Resources,
    IReadOnlyList<CustomAttributeModel> CustomAttributes);

public sealed record ModuleModel(
    string Name,
    string FilePath,
    long FileSize,
    string FileHash,
    Guid Mvid,
    bool IsMainModule,
    bool IsMissing,
    IReadOnlyList<TypeModel> Types);

public sealed record ResourceModel(
    string Name,
    ResourceTypeKind ResourceType,    // Embedded, LinkedFile, AssemblyLinked
    long Length,
    string? ContentSha256,            // 资源内容哈希，不能只比名称
    string? LinkedFileName,
    AnalysisConfidence Confidence);
```

> **重要约定**：`Mvid` 仅记录用于编译身份诊断，严禁作为跨版本代码是否相同的判定依据。

### 1.3 类型与成员模型（`TypeModel` / `MethodModel` / `FieldModel` / `PropertyModel` / `EventModel`）

```csharp
public enum TypeKind { Class, Interface, Struct, Enum, Delegate, Module }
public enum MemberVisibility { Public, Internal, Protected, ProtectedInternal, PrivateProtected, Private }

public sealed record TypeModel(
    int MetadataToken,
    string FullName,
    string Namespace,
    string Name,
    TypeKind TypeKind,
    MemberVisibility Visibility,
    uint RawTypeAttributes,           // 保留原始标志位用于 Metadata 比对
    string? BaseType,
    IReadOnlyList<string> Interfaces,
    IReadOnlyList<GenericParameterModel> GenericParameters,
    IReadOnlyList<CustomAttributeModel> Attributes,
    IReadOnlyList<MethodModel> Methods,
    IReadOnlyList<FieldModel> Fields,
    IReadOnlyList<PropertyModel> Properties,
    IReadOnlyList<EventModel> Events,
    IReadOnlyList<TypeModel> NestedTypes,
    bool IsCompilerGenerated);

public sealed record MethodModel(
    int MetadataToken,
    string Name,
    string DeclaringTypeFullName,
    string ReturnType,
    IReadOnlyList<ParameterModel> Parameters, // 含名称、类型、Modifier、默认值
    IReadOnlyList<GenericParameterModel> GenericParameters,
    IReadOnlyList<CustomAttributeModel> Attributes,
    MemberVisibility Visibility,
    uint RawMethodAttributes,
    uint RawImplAttributes,
    PInvokeInfoModel? PInvokeInfo,
    bool IsStatic,
    bool IsVirtual,
    bool IsAbstract,
    bool IsConstructor,
    bool IsCompilerGenerated,
    bool HasMethodBody,
    string? NormalizedILHash,
    string? NormalizedILCanonicalKey, // 归并后的逻辑归属键
    AnalysisConfidence BodyConfidence,
    string? BodyDiagnostic);
```

### 1.4 差异与置信度模型（`DifferenceModel`）

```csharp
public enum DifferenceType { Added, Removed, Modified, Unchanged, Unknown }

public enum ChangeCategory
{
    Binary,
    Metadata,
    Signature,
    Attribute,
    IL,
    Resource,
    Reference,
    Configuration,
    CompilationNoise
}

public enum AnalysisConfidence
{
    Exact,       // 确定结果（如全模块 SHA-256 一致、元数据明确增删）
    Normalized,  // 经过 Token/分支/状态机标准化后确认
    Heuristic,   // 启发式判断（如单同名重载签名修改、弱关联归并），UI/报告强制醒目标识
    Partial,     // 部分成员或依赖缺失导致不完整分析
    Unknown      // 无法确定（损坏方法体、缺失 .netmodule、超深度嵌套压缩包等）
}

public sealed record DifferenceModel(
    string Id,
    DifferenceType DifferenceType,
    string AssemblyName,
    string? RelativePathA,
    string? RelativePathB,
    string? TypeFullName,
    string? MemberName,
    string? MethodSignatureKey,
    ChangeCategory ChangeCategory,
    string ChangeDescription,
    string? OldValue,
    string? NewValue,
    AnalysisConfidence Confidence,
    AnalysisStatus AnalysisStatus);
```

### 1.5 差异引擎选项与 P4 / P6 / P7 扩展模型
- **`ComparisonModels.cs`**：`ComparisonOptions` 包含 `KeepExtractedArchives`（GUI 默认 `true`，CLI 默认 `false`，不参与缓存键哈希）；`ComparisonReportModel` 包含 `RetainedTempDirectories` 用于交互式按需 C# / IL 双栏 Diff。
- **`SearchAndAnalysisModels.cs`（P4）**：`SearchEntityKind`、`SearchQuery`、`SearchHit`、`ReferenceKind`、`SymbolReferenceRecord`、`SymbolReferenceHit`、`AssemblyIndexDocument`、`ReferenceAnalysisResult`。
- **`DataverseModels.cs`（P6）**：`DataversePluginRole`、`DataverseStaticUsage`、`DataversePluginTypeInfo`、`DataverseStepImageInfo`、`DataversePluginStepInfo`（含 `MaskedUnsecureConfig` / `MaskedSecureConfig` SHA-256 脱敏属性）、`DataversePluginAssemblyInfo`、`DataverseSolutionModel`（含 `ExtractedWorkspaceDirectory`）、`DataverseArtifactExtractionResult`、`DataverseStepDiffItem`、`DataverseSolutionComparisonReport`。
- **`ExportAndResourceModels.cs`（P7）**：`CodeExportScope`、`CodeExportOptions`、`CodeExportFailure`、`CodeExportResult`、`ResourcePreviewKind`、`ResourcePayload`、`ComparisonSessionSummary`、`RecentComparisonEntry`、`UserPreferences`。

---

## 2. SQLite 持久化数据库模型（`NetPeek.Storage/SqliteAnalysisCacheStore.cs` · Schema v2）

数据库文件位置：`%LOCALAPPDATA%\NetPeek\Cache\netpeek-cache.db`（WAL 模式）。

### 2.1 核心缓存与会话表（Schema Migration v1）

```sql
-- 1. Schema 迁移记录
CREATE TABLE IF NOT EXISTS SchemaMigrations (
    Version         INTEGER PRIMARY KEY,
    AppliedAtUtc    TEXT NOT NULL,
    Description     TEXT NOT NULL
);

-- 2. 文件哈希缓存（L1）
CREATE TABLE IF NOT EXISTS FileHashCache (
    FilePath            TEXT NOT NULL,
    FileSize            INTEGER NOT NULL,
    LastModifiedTicks   INTEGER NOT NULL,
    Sha256              TEXT NOT NULL,
    UpdatedAtUtc        TEXT NOT NULL,
    PRIMARY KEY (FilePath, FileSize, LastModifiedTicks)
);
CREATE INDEX IF NOT EXISTS IX_FileHashCache_Sha256 ON FileHashCache(Sha256);

-- 3. 程序集元数据与 Normalized IL 压缩快照缓存（L2 + L3）
CREATE TABLE IF NOT EXISTS AssemblyCache (
    FileHash            TEXT NOT NULL,
    EngineVersion       TEXT NOT NULL,
    AnalysisVersion     TEXT NOT NULL,
    OptionsHash         TEXT NOT NULL,
    AssemblyName        TEXT NOT NULL,
    PayloadGzip         BLOB NOT NULL,
    PayloadBytes        INTEGER NOT NULL,
    CreatedAtUtc        TEXT NOT NULL,
    LastAccessedAtUtc   TEXT NOT NULL,
    PRIMARY KEY (FileHash, EngineVersion, AnalysisVersion, OptionsHash)
);
CREATE INDEX IF NOT EXISTS IX_AssemblyCache_LRU ON AssemblyCache(LastAccessedAtUtc);

-- 4. 历史比对会话（P2/P3/P7）
CREATE TABLE IF NOT EXISTS ComparisonSessions (
    SessionId           TEXT PRIMARY KEY,
    SourceAPath         TEXT NOT NULL,
    SourceBPath         TEXT NOT NULL,
    EngineVersion       TEXT NOT NULL,
    AnalysisVersion     TEXT NOT NULL,
    SummaryJson         TEXT NOT NULL,
    ExitCode            INTEGER NOT NULL,
    CreatedAtUtc        TEXT NOT NULL
);

-- 5. 比对差异明细
CREATE TABLE IF NOT EXISTS ComparisonResults (
    ResultId            INTEGER PRIMARY KEY AUTOINCREMENT,
    SessionId           TEXT NOT NULL REFERENCES ComparisonSessions(SessionId) ON DELETE CASCADE,
    DifferenceType      TEXT NOT NULL,
    ChangeCategory      TEXT NOT NULL,
    Confidence          TEXT NOT NULL,
    AssemblyName        TEXT NOT NULL,
    TypeFullName        TEXT,
    MemberName          TEXT,
    Description         TEXT NOT NULL,
    OldValue            TEXT,
    NewValue            TEXT
);
CREATE INDEX IF NOT EXISTS IX_CompResults_Session ON ComparisonResults(SessionId, DifferenceType, ChangeCategory);
```

### 2.2 P4 静态引用与 FTS5 全文索引表（Schema Migration v2）

```sql
-- 已索引程序集版本登记
CREATE TABLE IF NOT EXISTS IndexedAssemblies (
    FileHash        TEXT NOT NULL,
    IndexVersion    TEXT NOT NULL,
    AssemblyName    TEXT NOT NULL,
    ModuleFilePath  TEXT NOT NULL,
    IndexedAtUtc    TEXT NOT NULL,
    PRIMARY KEY (FileHash, IndexVersion)
);

-- 静态符号引用关系图（入站/出站调用、字段读写、接口实现、重写）
CREATE TABLE IF NOT EXISTS SymbolReferences (
    RefId               INTEGER PRIMARY KEY AUTOINCREMENT,
    FileHash            TEXT NOT NULL,
    SourceAssemblyName  TEXT NOT NULL,
    SourceModulePath    TEXT NOT NULL,
    SourceMemberToken   INTEGER NOT NULL,
    SourceTypeFullName  TEXT NOT NULL,
    SourceMemberName    TEXT NOT NULL,
    TargetKey           TEXT NOT NULL,
    ReferenceKind       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_SymRefs_Target ON SymbolReferences(TargetKey, ReferenceKind);
CREATE INDEX IF NOT EXISTS IX_SymRefs_Source ON SymbolReferences(SourceTypeFullName, SourceMemberName);
CREATE INDEX IF NOT EXISTS IX_SymRefs_FileHash ON SymbolReferences(FileHash);

-- SQLite FTS5 全文索引
CREATE VIRTUAL TABLE IF NOT EXISTS SearchIndex USING fts5(
    FileHash UNINDEXED,
    AssemblyName UNINDEXED,
    ModuleFilePath UNINDEXED,
    MetadataToken UNINDEXED,
    IsType UNINDEXED,
    EntityKind UNINDEXED,
    DisplayName,
    ContainerName,
    BodyText,
    tokenize = 'unicode61 tokenchars ''._$<>'''
);
```
