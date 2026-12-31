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
        var extraPaths = AdditionalSearchPaths.Count == 0
            ? ""
            : string.Join(";", AdditionalSearchPaths
                .Where(p => !string.IsNullOrWhiteSpace(p))
                .Select(p => p.Trim())
                .Distinct(StringComparer.OrdinalIgnoreCase));
        var raw = $"{ShowNamespaces}|{ShowCompilerGenerated}|{DecompileAttributes}|{DecompileAsyncAwait}|{DecompileLambdas}|{DecompilePropertiesAndEvents}|{extraPaths}";
        return Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(raw)))[..12];
    }
}

public enum SymbolKind
{
    Type,
    Method,
    Property,
    Field,
    Event
}

public sealed record SymbolReferenceSpan(
    int StartOffset,
    int Length,
    string TargetAssemblyName,
    string? TargetModulePath,
    int TargetMetadataToken,
    string FullName,
    SymbolKind Kind)
{
    public int EndOffset => StartOffset + Length;
}

public static class SymbolSpanLookup
{
    public static SymbolReferenceSpan? FindAtOffset(
        IReadOnlyList<SymbolReferenceSpan>? spans,
        int offset,
        bool allowEndBoundary = false)
    {
        if (spans is null || spans.Count == 0 || offset < 0)
            return null;

        var direct = BinarySearch(spans, offset);
        if (direct is not null)
            return direct;

        if (allowEndBoundary && offset > 0)
        {
            var prev = BinarySearch(spans, offset - 1);
            if (prev is not null && prev.EndOffset == offset)
                return prev;
        }

        return null;
    }

    private static SymbolReferenceSpan? BinarySearch(IReadOnlyList<SymbolReferenceSpan> spans, int offset)
    {
        int low = 0;
        int high = spans.Count - 1;
        while (low <= high)
        {
            int mid = low + ((high - low) >> 1);
            var span = spans[mid];
            if (offset < span.StartOffset)
            {
                high = mid - 1;
            }
            else if (offset >= span.EndOffset)
            {
                low = mid + 1;
            }
            else
            {
                return span;
            }
        }
        return null;
    }
}

public sealed record DecompileResult(
    bool Succeeded,
    DecompileLanguage Language,
    string Code,
    string? ErrorMessage,
    bool FromCache,
    TimeSpan Elapsed,
    AnalysisConfidence Confidence = AnalysisConfidence.Exact)
{
    public IReadOnlyList<SymbolReferenceSpan> SymbolSpans { get; init; } = Array.Empty<SymbolReferenceSpan>();
}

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
    int ComparisonSessionCount,
    int MaxSizeMb = 512);
