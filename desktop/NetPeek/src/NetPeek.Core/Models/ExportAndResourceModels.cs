namespace NetPeek.Core.Models;

public enum CodeExportScope
{
    Assembly,
    Namespace,
    Type
}

public sealed record CodeExportOptions(
    string OutputDirectory,
    CodeExportScope Scope,
    string? NamespaceFilter = null,
    int? TypeMetadataToken = null,
    bool GenerateProjectAndSolution = true,
    DecompilerOptions? DecompilerOptions = null);

public sealed record CodeExportFailure(
    string TypeFullName,
    string ErrorMessage);

public sealed record CodeExportResult(
    string OutputDirectory,
    string? SolutionPath,
    string? ProjectPath,
    int ExportedFileCount,
    IReadOnlyList<CodeExportFailure> Failures,
    TimeSpan Elapsed);

public enum ResourceContentKind
{
    Image,
    Text,
    Binary
}

public sealed record ResourcePayload(
    string Name,
    ResourceContentKind Kind,
    long Length,
    byte[] RawBytes,
    string? TextPreview,
    string? Diagnostic = null);

public sealed record ComparisonSessionSummary(
    string SessionId,
    string SourceAPath,
    string SourceBPath,
    string EngineVersion,
    string AnalysisVersion,
    int ExitCode,
    DateTimeOffset CreatedAtUtc,
    ComparisonSummary Summary);

public enum RecentOpenKind
{
    File,
    Folder,
    SolutionZip
}

public sealed record RecentOpenEntry(
    string Path,
    RecentOpenKind Kind,
    DateTimeOffset LastOpenedUtc);

public sealed record RecentComparisonEntry(
    string SourceAPath,
    string SourceBPath,
    DateTimeOffset LastUsedUtc);

public sealed class UserPreferences
{
    public bool IsDarkTheme { get; set; } = false;
    public bool WordWrap { get; set; } = false;
    public double EditorFontSize { get; set; } = 13.0;
    public bool ShowNamespaces { get; set; } = true;
    public bool ShowCompilerGenerated { get; set; } = false;
    public bool DecompileAttributes { get; set; } = true;
    public bool DecompileAsyncAwait { get; set; } = true;
    public bool DecompileLambdas { get; set; } = true;
    public bool DecompilePropertiesAndEvents { get; set; } = true;
    public List<string> AdditionalSearchPaths { get; set; } = new();
    public List<string> RecentFiles { get; set; } = new();
    public List<RecentOpenEntry> RecentOpenEntries { get; set; } = new();
    public List<RecentComparisonEntry> RecentComparisons { get; set; } = new();
    public int CacheMaxSizeMb { get; set; } = 512;
}
