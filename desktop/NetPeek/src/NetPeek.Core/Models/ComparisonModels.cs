namespace NetPeek.Core.Models;

public enum DifferenceType
{
    Added,
    Removed,
    Modified,
    Unchanged,
    Unknown
}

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

public enum ComparisonSourceKind
{
    File,
    Directory,
    Archive
}

public sealed record ComparisonSource(
    string Path,
    ComparisonSourceKind Kind,
    string DisplayName)
{
    public static ComparisonSource FromPath(string path)
    {
        if (Directory.Exists(path))
            return new ComparisonSource(path, ComparisonSourceKind.Directory, System.IO.Path.GetFileName(path.TrimEnd('\\', '/')) is { Length: > 0 } n ? n : path);

        var ext = System.IO.Path.GetExtension(path).ToLowerInvariant();
        var kind = ext is ".zip" or ".nupkg" or ".snupkg"
            ? ComparisonSourceKind.Archive
            : ComparisonSourceKind.File;
        return new ComparisonSource(path, kind, System.IO.Path.GetFileName(path));
    }
}

public sealed record DifferenceModel(
    string Id,
    DifferenceType DifferenceType,
    string AssemblyName,
    string? RelativePathA,
    string? RelativePathB,
    string? ModulePathA,
    string? ModulePathB,
    int? TokenA,
    int? TokenB,
    string? TypeFullName,
    string? MemberName,
    string? MethodSignatureKey,
    ChangeCategory ChangeCategory,
    string ChangeDescription,
    string? OldValue,
    string? NewValue,
    AnalysisConfidence Confidence,
    AnalysisStatus AnalysisStatus);

public sealed record AssemblyComparisonItem(
    string AssemblyName,
    string? RelativePathA,
    string? RelativePathB,
    string? FilePathA,
    string? FilePathB,
    DifferenceType OverallDifference,
    ChangeCategory PrimaryCategory,
    AnalysisConfidence Confidence,
    AnalysisStatus Status,
    string? DiagnosticMessage,
    int AddedCount,
    int RemovedCount,
    int ModifiedCount,
    int NoiseCount,
    int UnknownCount,
    IReadOnlyList<DifferenceModel> Differences);

public sealed record ComparisonFailure(
    string SourceSide,
    string RelativePath,
    string FullPath,
    string ErrorCode,
    string Message,
    bool CanRetry);

public sealed record ComparisonSummary(
    int TotalAssembliesPaired,
    int AddedAssemblies,
    int RemovedAssemblies,
    int ModifiedAssemblies,
    int CompilationNoiseAssemblies,
    int UnchangedAssemblies,
    int UnknownAssemblies,
    int TotalDifferences,
    int HeuristicCount,
    int FailureCount,
    int L1HashCacheHits,
    int L3IlCacheHits,
    TimeSpan TotalDuration,
    TimeSpan PairingAndHashDuration,
    TimeSpan DeepAnalysisDuration);

public sealed record ComparisonReportModel(
    string SessionId,
    ComparisonSource SourceA,
    ComparisonSource SourceB,
    string EngineVersion,
    string AnalysisVersion,
    DateTimeOffset CreatedAtUtc,
    ComparisonOptions Options,
    ComparisonSummary Summary,
    int ExitCode,
    IReadOnlyList<AssemblyComparisonItem> Assemblies,
    IReadOnlyList<ComparisonFailure> Failures,
    IReadOnlyList<string>? RetainedTempDirectories = null);

public sealed record ComparisonOptions
{
    public bool UseCache { get; init; } = true;
    public bool KeepExtractedArchives { get; init; } = false;
    public int MaxDegreeOfParallelism { get; init; } = Math.Clamp(Environment.ProcessorCount, 2, 8);
    public bool IncludeUnchangedInReport { get; init; } = false;
    public bool IncludeCompilationNoise { get; init; } = true;
    public ArchiveSecurityOptions ArchiveSecurity { get; init; } = new();
    public IReadOnlyList<string> AdditionalSearchPaths { get; init; } = Array.Empty<string>();

    public string ComputeOptionsHash()
    {
        var raw = $"noise={IncludeCompilationNoise};arch={ArchiveSecurity.MaxNestingDepth}:{ArchiveSecurity.MaxSingleFileBytes}";
        return Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(raw)))[..16];
    }
}

public sealed record ComparisonProgress(
    string Stage,
    int Completed,
    int Total,
    string? CurrentItem,
    AssemblyComparisonItem? CompletedAssembly = null);

public enum DiffLineKind
{
    Unchanged,
    Added,
    Removed,
    Modified,
    Imaginary
}

public sealed record DiffLineModel(
    int? LineNumber,
    string Text,
    DiffLineKind Kind);

public sealed record SideBySideDiffModel(
    string LeftTitle,
    string RightTitle,
    IReadOnlyList<DiffLineModel> LeftLines,
    IReadOnlyList<DiffLineModel> RightLines,
    int AddedLines,
    int RemovedLines,
    int ModifiedLines);
