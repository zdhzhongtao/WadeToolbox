namespace NetPeek.Core.Models;

public enum DataversePluginRole
{
    IPlugin,
    CodeActivity,
    PluginBaseClass,
    PluginHelper,
    Other
}

/// <summary>
/// Statically extracted constant or SDK call from Dataverse plugin IL.
/// Represents compile-time constants and static call sites only (not runtime dynamic strings).
/// </summary>
public sealed record DataverseStaticUsage(
    string Kind,
    string Value,
    string DeclaringType,
    string MethodName);

public sealed record DataversePluginTypeInfo(
    string FullName,
    string AssemblyName,
    string ModulePath,
    int MetadataToken,
    DataversePluginRole Role,
    string? BaseType,
    IReadOnlyList<string> Interfaces,
    IReadOnlyList<DataverseStaticUsage> StaticUsages);

public sealed record DataverseStepImageInfo(
    string ImageId,
    string Name,
    string ImageTypeName,
    string EntityAlias,
    string MessagePropertyName,
    IReadOnlyList<string> Attributes);

public sealed record DataversePluginStepInfo(
    string StepId,
    string Name,
    string PluginTypeName,
    string PluginTypeId,
    string MessageName,
    string RawMessageId,
    string PrimaryEntity,
    string SecondaryEntity,
    int? StageCode,
    string StageName,
    int? ModeCode,
    string ModeName,
    int? Rank,
    IReadOnlyList<string> FilteringAttributes,
    string EnabledState,
    string? UnsecureConfigHash,
    bool HasUnsecureConfig,
    string? SecureConfigHash,
    bool HasSecureConfig,
    IReadOnlyList<DataverseStepImageInfo> Images,
    AnalysisConfidence Confidence,
    string? Diagnostic = null)
{
    public string MaskedUnsecureConfig => HasUnsecureConfig && !string.IsNullOrEmpty(UnsecureConfigHash)
        ? $"[REDACTED - SHA256: {UnsecureConfigHash[..Math.Min(12, UnsecureConfigHash.Length)]}]"
        : "<none>";

    public string MaskedSecureConfig => HasSecureConfig && !string.IsNullOrEmpty(SecureConfigHash)
        ? $"[REDACTED - SHA256: {SecureConfigHash[..Math.Min(12, SecureConfigHash.Length)]}]"
        : "<none>";
}

public sealed record DataversePluginAssemblyInfo(
    string AssemblyId,
    string FullName,
    string Name,
    string Version,
    string RelativeFilePath,
    string? ExtractedFilePath,
    string? IsolationMode,
    IReadOnlyList<string> RegisteredPluginTypes);

public sealed record DataverseSolutionModel(
    string SourcePath,
    string UniqueName,
    string Version,
    bool? IsManaged,
    IReadOnlyList<DataversePluginAssemblyInfo> PluginAssemblies,
    IReadOnlyList<DataversePluginTypeInfo> AnalyzedPluginTypes,
    IReadOnlyList<DataversePluginStepInfo> Steps,
    IReadOnlyList<ComparisonFailure> Diagnostics,
    string? ExtractedWorkspaceDirectory = null);

public sealed record DataverseArtifactExtractionResult(
    string OutputDirectory,
    int ExtractedDllCount,
    bool SolutionXmlExtracted,
    bool CustomizationsXmlExtracted,
    IReadOnlyList<string> ExtractedFiles,
    IReadOnlyList<ComparisonFailure> Diagnostics);

public sealed record DataverseStepDiffItem(
    DifferenceType DifferenceType,
    string StepName,
    string PluginTypeName,
    string ChangeField,
    string? OldValue,
    string? NewValue,
    AnalysisConfidence Confidence);

public sealed record DataverseSolutionComparisonReport(
    DataverseSolutionModel SolutionA,
    DataverseSolutionModel SolutionB,
    ComparisonReportModel AssemblyCodeReport,
    IReadOnlyList<DataverseStepDiffItem> StepDifferences,
    int ExitCode);
