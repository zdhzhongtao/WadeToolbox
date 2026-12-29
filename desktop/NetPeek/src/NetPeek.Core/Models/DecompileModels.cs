namespace NetPeek.Core.Models;

public enum DecompileLanguage
{
    CSharp,
    IL
}

public sealed record DecompilerOptions
{
    public bool ShowNamespaces { get; init; } = true;
    public bool ShowCompilerGenerated { get; init; } = false;
    public bool DecompileAttributes { get; init; } = true;
    public bool DecompileAsyncAwait { get; init; } = true;
    public bool DecompileLambdas { get; init; } = true;
    public bool DecompilePropertiesAndEvents { get; init; } = true;
    public IReadOnlyList<string> AdditionalSearchPaths { get; init; } = Array.Empty<string>();

    public string ComputeOptionsHash()
    {
        var raw = $"{ShowNamespaces}|{ShowCompilerGenerated}|{DecompileAttributes}|{DecompileAsyncAwait}|{DecompileLambdas}|{DecompilePropertiesAndEvents}";
        return Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(raw)))[..12];
    }
}

public sealed record DecompileResult(
    bool Succeeded,
    DecompileLanguage Language,
    string Code,
    string? ErrorMessage,
    bool FromCache,
    TimeSpan Elapsed,
    AnalysisConfidence Confidence = AnalysisConfidence.Exact);

public sealed record AssemblyReadOptions
{
    public bool ComputeNormalizedIL { get; init; } = true;
    public bool ComputeResourceHashes { get; init; } = true;
    public IReadOnlyList<string> AdditionalSearchPaths { get; init; } = Array.Empty<string>();
}

public sealed record DependencyResolutionResult(
    AssemblyReferenceModel Reference,
    bool Resolved,
    string? ResolvedPath,
    string ResolutionSource,
    bool VersionMismatch,
    string? Diagnostic);

public sealed record ArchiveSecurityOptions
{
    public int MaxNestingDepth { get; init; } = 4;
    public long MaxSingleFileBytes { get; init; } = 256L * 1024 * 1024;
    public long MaxTotalExtractedBytes { get; init; } = 4L * 1024 * 1024 * 1024;
    public int MaxEntryCount { get; init; } = 20_000;
    public double MaxCompressionRatio { get; init; } = 100.0;
    public TimeSpan PerArchiveTimeout { get; init; } = TimeSpan.FromSeconds(120);
}

public sealed record ExtractedEntryInfo(
    string RelativePath,
    string ExtractedFilePath,
    long SizeBytes,
    int NestingDepth);

public sealed record ArchiveExtractionResult(
    string WorkspaceDirectory,
    IReadOnlyList<ExtractedEntryInfo> Entries,
    IReadOnlyList<ComparisonFailure> Failures,
    bool HadUnknownLimitHit) : IAsyncDisposable
{
    public ValueTask DisposeAsync()
    {
        try
        {
            if (Directory.Exists(WorkspaceDirectory))
                Directory.Delete(WorkspaceDirectory, recursive: true);
        }
        catch
        {
            // Best-effort cleanup; orphaned temp dirs are swept on next startup
        }
        return ValueTask.CompletedTask;
    }
}

public sealed record CacheStats(
    string DatabasePath,
    long DatabaseSizeBytes,
    int FileHashEntryCount,
    int AssemblyCacheCount,
    int ComparisonSessionCount);
