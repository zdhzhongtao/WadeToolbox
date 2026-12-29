namespace NetPeek.Core.Models;

public enum SearchEntityKind
{
    All,
    Type,
    Member,
    StringLiteral,
    DecompiledCode
}

public sealed record SearchQuery(
    string Query,
    SearchEntityKind Kind = SearchEntityKind.All,
    string? AssemblyFilter = null,
    int Limit = 200);

public sealed record SearchHit(
    string AssemblyName,
    string ModuleFilePath,
    int MetadataToken,
    bool IsType,
    SearchEntityKind Kind,
    string DisplayName,
    string ContainerName,
    string Snippet);

public enum ReferenceKind
{
    MethodCall,
    FieldRead,
    FieldWrite,
    TypeReference,
    InterfaceImplementation,
    MethodOverride
}

public sealed record SymbolReferenceHit(
    string SourceAssemblyName,
    string SourceModulePath,
    int SourceMemberToken,
    string SourceTypeFullName,
    string SourceMemberName,
    string TargetKey,
    ReferenceKind Kind);

public sealed record ReferenceAnalysisResult(
    string TargetKey,
    IReadOnlyList<SymbolReferenceHit> IncomingReferences,
    IReadOnlyList<SymbolReferenceHit> OutgoingReferences,
    IReadOnlyList<SymbolReferenceHit> ImplementationsOrOverrides);

public sealed record IndexedSymbolEntry(
    string FileHash,
    string AssemblyName,
    string ModuleFilePath,
    int MetadataToken,
    bool IsType,
    SearchEntityKind Kind,
    string DisplayName,
    string ContainerName,
    string BodyText);

public sealed record IndexedReferenceEntry(
    string FileHash,
    string SourceAssemblyName,
    string SourceModulePath,
    int SourceMemberToken,
    string SourceTypeFullName,
    string SourceMemberName,
    string TargetKey,
    ReferenceKind Kind);

public sealed record AssemblyIndexDocument(
    string FileHash,
    string AssemblyName,
    string ModuleFilePath,
    IReadOnlyList<IndexedSymbolEntry> Symbols,
    IReadOnlyList<IndexedReferenceEntry> References);
