# NetPeek 核心领域模型与 SQLite 数据模型 (DATA-MODEL.md)

> Version: 1.0 (Task 0)
> 覆盖范围：`NetPeek.Core` 统一领域模型 + `NetPeek.Storage` SQLite 持久化与 FTS5 索引 Schema。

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

---

## 2. SQLite 持久化数据库模型（`NetPeek.Storage`）

数据库文件位置：`%LOCALAPPDATA%\NetPeek\Cache\netpeek-cache.db`（WAL 模式）。

### 2.1 P2 基础缓存与会话表（首个可用版本即建立）

```sql
-- 1. Schema 迁移记录
CREATE TABLE IF NOT EXISTS SchemaMigrations (
    Version         INTEGER PRIMARY KEY,
    AppliedAtUtc    TEXT NOT NULL,
    Description     TEXT NOT NULL
);

-- 2. 文件哈希与分析快照（L1）
CREATE TABLE IF NOT EXISTS FileHashCache (
    FilePath            TEXT NOT NULL,
    FileSize            INTEGER NOT NULL,
    LastModifiedTicks   INTEGER NOT NULL,
    Sha256              TEXT NOT NULL,
    UpdatedAtUtc        TEXT NOT NULL,
    PRIMARY KEY (FilePath, FileSize, LastModifiedTicks)
);
CREATE INDEX IF NOT EXISTS IX_FileHashCache_Sha256 ON FileHashCache(Sha256);

-- 3. 程序集元数据主表（L2）
CREATE TABLE IF NOT EXISTS Assemblies (
    AssemblyCacheId         INTEGER PRIMARY KEY AUTOINCREMENT,
    FileHash                TEXT NOT NULL,
    CompositeHash           TEXT,
    EngineVersion           TEXT NOT NULL,
    AnalysisVersion         TEXT NOT NULL,
    OptionsHash             TEXT NOT NULL,
    Name                    TEXT NOT NULL,
    FullName                TEXT NOT NULL,
    Version                 TEXT NOT NULL,
    PublicKeyToken          TEXT NOT NULL,
    Mvid                    TEXT NOT NULL,
    TargetFramework         TEXT,
    ModuleCount             INTEGER NOT NULL,
    HasMissingModules       INTEGER NOT NULL,
    LoadStatus              INTEGER NOT NULL,
    DiagnosticMessage       TEXT,
    MetadataPayloadJson     BLOB,       -- Zstd/GZip 压缩的 References/Resources/Attributes
    CreatedAtUtc            TEXT NOT NULL,
    LastAccessedAtUtc       TEXT NOT NULL,
    UNIQUE (FileHash, EngineVersion, AnalysisVersion, OptionsHash)
);

-- 4. 模块清单（含 .netmodule）
CREATE TABLE IF NOT EXISTS Modules (
    ModuleId            INTEGER PRIMARY KEY AUTOINCREMENT,
    AssemblyCacheId     INTEGER NOT NULL REFERENCES Assemblies(AssemblyCacheId) ON DELETE CASCADE,
    Name                TEXT NOT NULL,
    FileHash            TEXT,
    Mvid                TEXT,
    IsMainModule        INTEGER NOT NULL,
    IsMissing           INTEGER NOT NULL
);

-- 5. 类型定义表
CREATE TABLE IF NOT EXISTS Types (
    TypeId              INTEGER PRIMARY KEY AUTOINCREMENT,
    AssemblyCacheId     INTEGER NOT NULL REFERENCES Assemblies(AssemblyCacheId) ON DELETE CASCADE,
    ModuleId            INTEGER NOT NULL REFERENCES Modules(ModuleId) ON DELETE CASCADE,
    MetadataToken       INTEGER NOT NULL,
    FullName            TEXT NOT NULL,
    Namespace           TEXT NOT NULL,
    Name                TEXT NOT NULL,
    TypeKind            INTEGER NOT NULL,
    Visibility          INTEGER NOT NULL,
    BaseType            TEXT,
    SignatureHash       TEXT NOT NULL,
    IsCompilerGenerated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_Types_Asm_FullName ON Types(AssemblyCacheId, FullName);
CREATE INDEX IF NOT EXISTS IX_Types_Name ON Types(Name);

-- 6. 成员与标准化 IL 指纹表（L3）
CREATE TABLE IF NOT EXISTS Members (
    MemberId            INTEGER PRIMARY KEY AUTOINCREMENT,
    AssemblyCacheId     INTEGER NOT NULL REFERENCES Assemblies(AssemblyCacheId) ON DELETE CASCADE,
    TypeId              INTEGER NOT NULL REFERENCES Types(TypeId) ON DELETE CASCADE,
    MetadataToken       INTEGER NOT NULL,
    MemberKind          INTEGER NOT NULL, -- Method/Field/Property/Event/Constructor
    Name                TEXT NOT NULL,
    SignatureKey        TEXT NOT NULL,
    LogicalOwnerKey     TEXT,             -- 编译器生成成员归并目标
    Visibility          INTEGER NOT NULL,
    MetadataHash        TEXT NOT NULL,
    NormalizedIlHash    TEXT,
    Confidence          INTEGER NOT NULL,
    DiagnosticMessage   TEXT
);
CREATE INDEX IF NOT EXISTS IX_Members_Asm_Sig ON Members(AssemblyCacheId, SignatureKey);

-- 7. 通用键值分析缓存（含 L4 反编译缓存与扩展适配器缓存）
CREATE TABLE IF NOT EXISTS AnalysisCache (
    CacheKey            TEXT PRIMARY KEY, -- sha256(FileHash+Scope+EngineVer+AnalysisVer+Opts)
    CacheCategory       TEXT NOT NULL,    -- DecompileCSharp / DecompileIL / MethodBody
    FileHash            TEXT NOT NULL,
    Payload             BLOB NOT NULL,    -- GZip 压缩载荷
    PayloadBytes        INTEGER NOT NULL,
    CreatedAtUtc        TEXT NOT NULL,
    LastAccessedAtUtc   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_AnalysisCache_LRU ON AnalysisCache(LastAccessedAtUtc);

-- 8. 历史比对会话（P2/P3/P7）
CREATE TABLE IF NOT EXISTS ComparisonSessions (
    SessionId           TEXT PRIMARY KEY,
    SourceAPath         TEXT NOT NULL,
    SourceBPath         TEXT NOT NULL,
    SourceAType         TEXT NOT NULL,    -- File / Folder / Zip / Nupkg / SolutionZip
    SourceBType         TEXT NOT NULL,
    EngineVersion       TEXT NOT NULL,
    AnalysisVersion     TEXT NOT NULL,
    OptionsJson         TEXT NOT NULL,
    SummaryJson         TEXT NOT NULL,
    ExitCode            INTEGER NOT NULL,
    CreatedAtUtc        TEXT NOT NULL
);

-- 9. 比对差异明细（支持按分类/程序集/类型/置信度分页筛选）
CREATE TABLE IF NOT EXISTS ComparisonResults (
    ResultId            INTEGER PRIMARY KEY AUTOINCREMENT,
    SessionId           TEXT NOT NULL REFERENCES ComparisonSessions(SessionId) ON DELETE CASCADE,
    DifferenceType      INTEGER NOT NULL,
    ChangeCategory      INTEGER NOT NULL,
    Confidence          INTEGER NOT NULL,
    AnalysisStatus      INTEGER NOT NULL,
    AssemblyName        TEXT NOT NULL,
    TypeFullName        TEXT,
    MemberName          TEXT,
    MethodSignatureKey  TEXT,
    Description         TEXT NOT NULL,
    OldValue            TEXT,
    NewValue            TEXT
);
CREATE INDEX IF NOT EXISTS IX_CompResults_Session_Filter
    ON ComparisonResults(SessionId, DifferenceType, ChangeCategory, AssemblyName);
```

### 2.2 P4 静态分析与 FTS5 索引扩展表（Schema Migration v2）

```sql
-- 引用关系图（调用方/调用目标/字段读写/类型引用/接口实现/重写）
CREATE TABLE IF NOT EXISTS References (
    RefId               INTEGER PRIMARY KEY AUTOINCREMENT,
    AssemblyCacheId     INTEGER NOT NULL REFERENCES Assemblies(AssemblyCacheId) ON DELETE CASCADE,
    SourceMemberId      INTEGER NOT NULL,
    TargetKey           TEXT NOT NULL,
    ReferenceKind       INTEGER NOT NULL  -- Call, FieldRead, FieldWrite, TypeRef, Implements, Overrides
);
CREATE INDEX IF NOT EXISTS IX_References_Target ON References(TargetKey, ReferenceKind);

-- 字符串常量与反编译文本归档
CREATE TABLE IF NOT EXISTS MethodBodies (
    MemberId            INTEGER PRIMARY KEY REFERENCES Members(MemberId) ON DELETE CASCADE,
    StringLiteralsJson  TEXT,
    DecompiledTextBlob  BLOB
);

-- SQLite FTS5 全文索引
CREATE VIRTUAL TABLE IF NOT EXISTS SearchIndex USING fts5(
    AssemblyHash UNINDEXED,
    EntityKind   UNINDEXED, -- Type / Member / StringLiteral / DecompiledCode
    EntityKey    UNINDEXED,
    DisplayName,
    BodyText,
    tokenize = 'unicode61 tokenchars ''._$<>'''
);
```
