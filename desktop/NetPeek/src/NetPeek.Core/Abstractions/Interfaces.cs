using NetPeek.Core.Models;

namespace NetPeek.Core.Abstractions;

public interface IMetadataReaderService
{
    Task<AssemblyModel> ReadAssemblyAsync(
        string filePath,
        AssemblyReadOptions? options = null,
        CancellationToken cancellationToken = default);
}

public interface IAssemblyDependencyResolver
{
    DependencyResolutionResult Resolve(
        AssemblyReferenceModel reference,
        string requestingAssemblyPath,
        IReadOnlyList<string>? additionalSearchPaths = null);

    IReadOnlyList<DependencyResolutionResult> ResolveAll(
        AssemblyModel assembly,
        IReadOnlyList<string>? additionalSearchPaths = null);
}

public interface IDecompilerService
{
    Task<DecompileResult> DecompileAssemblyHeaderAsync(
        string moduleFilePath,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default);

    Task<DecompileResult> DecompileTypeAsync(
        string moduleFilePath,
        int typeMetadataToken,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default);

    Task<DecompileResult> DecompileMemberAsync(
        string moduleFilePath,
        int memberMetadataToken,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default);

    void ClearMemoryCache();
}

public interface IAssemblyComparisonEngine
{
    Task<ComparisonReportModel> CompareAsync(
        ComparisonSource sourceA,
        ComparisonSource sourceB,
        ComparisonOptions? options = null,
        IProgress<ComparisonProgress>? progress = null,
        CancellationToken cancellationToken = default);
}

public interface IComparisonReportExporter
{
    Task ExportHtmlAsync(ComparisonReportModel report, string outputPath, CancellationToken cancellationToken = default);
    Task ExportCsvAsync(ComparisonReportModel report, string outputPath, CancellationToken cancellationToken = default);
}

public interface ISafeArchiveExtractor
{
    Task<ArchiveExtractionResult> ExtractAssembliesAsync(
        string archivePath,
        ArchiveSecurityOptions? options = null,
        CancellationToken cancellationToken = default);
}

public interface ITextDiffService
{
    SideBySideDiffModel ComputeSideBySide(string leftTitle, string leftText, string rightTitle, string rightText);
}

public interface IAnalysisCacheStore : IAsyncDisposable
{
    Task InitializeAsync(CancellationToken cancellationToken = default);

    Task<string?> TryGetFileHashAsync(
        string filePath,
        long fileSize,
        long lastModifiedTicks,
        CancellationToken cancellationToken = default);

    Task SaveFileHashAsync(
        string filePath,
        long fileSize,
        long lastModifiedTicks,
        string sha256,
        CancellationToken cancellationToken = default);

    Task<AssemblyModel?> TryGetAssemblyAsync(
        string fileHash,
        string engineVersion,
        string analysisVersion,
        string optionsHash,
        CancellationToken cancellationToken = default);

    Task SaveAssemblyAsync(
        AssemblyModel assembly,
        string engineVersion,
        string analysisVersion,
        string optionsHash,
        CancellationToken cancellationToken = default);

    Task SaveComparisonSessionAsync(
        ComparisonReportModel report,
        CancellationToken cancellationToken = default);

    Task<CacheStats> GetStatsAsync(CancellationToken cancellationToken = default);
    Task ClearAllAsync(CancellationToken cancellationToken = default);
}

/// <summary>
/// Extension point for P5 (D365 F&O) and P6 (Dataverse) platform-specific analyzers.
/// Generic .NET analysis must never depend directly on platform rules.
/// </summary>
public interface IPlatformAdapter
{
    string AdapterId { get; }
    string DisplayName { get; }
    bool CanHandle(string sourcePath, IReadOnlyList<AssemblyModel> assemblies);
}
