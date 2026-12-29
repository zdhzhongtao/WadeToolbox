namespace NetPeek.Core.Models;

public enum AssemblyLoadStatus
{
    Succeeded,
    NativeOrNonManaged,
    CorruptedPE,
    MissingModules,
    TimedOut,
    Failed
}

public enum TypeKind
{
    Class,
    Interface,
    Struct,
    Enum,
    Delegate,
    Module
}

public enum MemberVisibility
{
    Public,
    Internal,
    Protected,
    ProtectedInternal,
    PrivateProtected,
    Private
}

public enum MemberKind
{
    Method,
    Constructor,
    Field,
    Property,
    Event
}

public enum ResourceTypeKind
{
    Embedded,
    LinkedFile,
    AssemblyLinked
}

public enum AnalysisConfidence
{
    Exact,
    Normalized,
    Heuristic,
    Partial,
    Unknown
}

public enum AnalysisStatus
{
    Completed,
    Degraded,
    Failed,
    Unknown,
    Cancelled
}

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

public sealed record AssemblyReferenceModel(
    string Name,
    string Version,
    string Culture,
    string PublicKeyToken,
    string FullName);

public sealed record CustomAttributeModel(
    string AttributeType,
    string CanonicalValue,
    string RawValueHash);

public sealed record GenericParameterModel(
    int Index,
    string Name,
    uint Attributes,
    IReadOnlyList<string> Constraints);

public sealed record ParameterModel(
    int SequenceNumber,
    string Name,
    string TypeFullName,
    uint Attributes,
    string? DefaultValue,
    IReadOnlyList<CustomAttributeModel> CustomAttributes);

public sealed record PInvokeInfoModel(
    string ModuleName,
    string EntryPoint,
    uint Attributes);

public sealed record ResourceModel(
    string Name,
    ResourceTypeKind ResourceType,
    long Length,
    string? ContentSha256,
    string? LinkedFileName,
    AnalysisConfidence Confidence,
    string? DiagnosticMessage = null);

public sealed record FieldModel(
    int MetadataToken,
    string Name,
    string DeclaringTypeFullName,
    string FieldType,
    MemberVisibility Visibility,
    uint RawFieldAttributes,
    bool IsStatic,
    bool IsLiteral,
    bool IsInitOnly,
    string? ConstantValue,
    bool IsCompilerGenerated,
    IReadOnlyList<CustomAttributeModel> Attributes);

public sealed record PropertyModel(
    int MetadataToken,
    string Name,
    string DeclaringTypeFullName,
    string PropertyType,
    IReadOnlyList<string> IndexerParameterTypes,
    string? GetterMethodKey,
    string? SetterMethodKey,
    uint RawPropertyAttributes,
    IReadOnlyList<CustomAttributeModel> Attributes);

public sealed record EventModel(
    int MetadataToken,
    string Name,
    string DeclaringTypeFullName,
    string EventHandlerType,
    string? AddMethodKey,
    string? RemoveMethodKey,
    string? RaiseMethodKey,
    uint RawEventAttributes,
    IReadOnlyList<CustomAttributeModel> Attributes);

public sealed record MethodModel(
    int MetadataToken,
    string Name,
    string DeclaringTypeFullName,
    string SignatureKey,
    string ReturnType,
    IReadOnlyList<ParameterModel> Parameters,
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
    string? LogicalOwnerKey,
    AnalysisConfidence BodyConfidence,
    string? BodyDiagnostic = null);

public sealed record TypeModel(
    int MetadataToken,
    string ModuleName,
    string ModuleFilePath,
    string FullName,
    string Namespace,
    string Name,
    TypeKind TypeKind,
    MemberVisibility Visibility,
    uint RawTypeAttributes,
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

public sealed record ModuleModel(
    string Name,
    string FilePath,
    long FileSize,
    string FileHash,
    Guid Mvid,
    bool IsMainModule,
    bool IsMissing,
    string? DiagnosticMessage,
    IReadOnlyList<TypeModel> Types);

public sealed record AssemblyModel(
    string Name,
    string FullName,
    string Version,
    string Culture,
    string PublicKeyToken,
    Guid Mvid,
    string? TargetFramework,
    string FilePath,
    long FileSize,
    string FileHash,
    string? CompositeAssemblyHash,
    int ModuleCount,
    bool HasMissingModules,
    AssemblyLoadStatus LoadStatus,
    string? DiagnosticMessage,
    AnalysisSnapshot? Snapshot,
    IReadOnlyList<ModuleModel> Modules,
    IReadOnlyList<AssemblyReferenceModel> AssemblyReferences,
    IReadOnlyList<ResourceModel> Resources,
    IReadOnlyList<CustomAttributeModel> CustomAttributes)
{
    public IEnumerable<TypeModel> AllTypes => Modules.SelectMany(m => m.Types);
}
