using System.Collections.Generic;
using System.Text.Json.Serialization;
using DocForge.Core.Config;
using DocForge.Core.Packager;
using DocForge.Core.Sanitizer;
using DocForge.Core.Scanning;

namespace DocForge.Core.Config
{
    public sealed class CliScanReport
    {
        public string SourcePath { get; set; } = string.Empty;
        public string ActiveCustomerProfile { get; set; } = string.Empty;
        public int ScannedFileCount { get; set; }
        public int BlockCount { get; set; }
        public int WarningCount { get; set; }
        public int IgnoredCount { get; set; }
        public int SkippedBinaryCount { get; set; }
        public List<string> SkippedFiles { get; set; } = new List<string>();
        public int ImageCount { get; set; }
        public string ImageReminder { get; set; } = string.Empty;
        public long DurationMs { get; set; }
        public List<ScanFinding> Findings { get; set; } = new List<ScanFinding>();
    }

    public sealed class CliSanitizeReport
    {
        public string SessionId { get; set; } = string.Empty;
        public string SourcePath { get; set; } = string.Empty;
        public string OutputDir { get; set; } = string.Empty;
        public string MapFilePath { get; set; } = string.Empty;
        public int TotalFiles { get; set; }
        public int ModifiedFiles { get; set; }
        public int TotalReplacements { get; set; }
        public int UniqueEntitiesMapped { get; set; }
        public int UnresolvedManualReviewBlocks { get; set; }
        public int ImageCount { get; set; }
        public string ImageReminder { get; set; } = string.Empty;
        public int UncopiedCount { get; set; }
        public List<string> UncopiedFiles { get; set; } = new List<string>();
        public string UncopiedReminder { get; set; } = string.Empty;
        public int UnsanitizedOoxmlCount { get; set; }
        public List<string> UnsanitizedOoxmlFiles { get; set; } = new List<string>();
        public string UnsanitizedOoxmlReminder { get; set; } = string.Empty;
        public int UnsanitizedTruncatedCount { get; set; }
        public List<string> UnsanitizedTruncatedFiles { get; set; } = new List<string>();
        public string UnsanitizedTruncatedReminder { get; set; } = string.Empty;
    }

    public sealed class CliBuildReport
    {
        public bool Success { get; set; }
        public bool BlockedByGate { get; set; }
        public string Message { get; set; } = string.Empty;
        public string OutputDocxPath { get; set; } = string.Empty;
        public string OutputHtmlPath { get; set; } = string.Empty;
        public string MapFilePath { get; set; } = string.Empty;
        public string TemplateId { get; set; } = string.Empty;
        public bool SanitizedInPipeline { get; set; }
        public int BlockCount { get; set; }
        public int WarningCount { get; set; }
        public int ImageCount { get; set; }
        public int EmbeddedImageCount { get; set; }
        public int MermaidTotalCount { get; set; }
        public int MermaidRenderedCount { get; set; }
        public int MermaidFallbackCount { get; set; }
        public List<string> Warnings { get; set; } = new List<string>();
        public string OutputPdfPath { get; set; } = string.Empty;
        public string PdfMethod { get; set; } = string.Empty;
        public string PdfWarning { get; set; } = string.Empty;
    }

    public sealed class CliPackReport
    {
        public string OutputZipPath { get; set; } = string.Empty;
        public string ReleaseName { get; set; } = string.Empty;
        public string GeneratedAtUtc { get; set; } = string.Empty;
        public int AddedCount { get; set; }
        public int ModifiedCount { get; set; }
        public int DeletedCount { get; set; }
        public int UnchangedCount { get; set; }
        public int TotalChangedCount { get; set; }
        public long DurationMs { get; set; }
        public List<BaselineDiffItem> Items { get; set; } = new List<BaselineDiffItem>();
        public List<string> Warnings { get; set; } = new List<string>();
    }

    public sealed class CliPdfReport
    {
        public bool Success { get; set; }
        public string OutputPath { get; set; } = string.Empty;
        public string Method { get; set; } = string.Empty;
        public string MethodLabel { get; set; } = string.Empty;
        public string Message { get; set; } = string.Empty;
        public List<string> Warnings { get; set; } = new List<string>();
    }

    [JsonSourceGenerationOptions(WriteIndented = true, PropertyNamingPolicy = JsonKnownNamingPolicy.CamelCase, Converters = new[] { typeof(JsonStringEnumConverter<ScanSeverity>), typeof(JsonStringEnumConverter<ReplacementKind>) })]
    [JsonSerializable(typeof(AppSettings))]
    [JsonSerializable(typeof(CustomRulesConfig))]
    [JsonSerializable(typeof(TemplateManifest))]
    [JsonSerializable(typeof(MappingTable))]
    [JsonSerializable(typeof(CliScanReport))]
    [JsonSerializable(typeof(CliSanitizeReport))]
    [JsonSerializable(typeof(CliBuildReport))]
    [JsonSerializable(typeof(CliPackReport))]
    [JsonSerializable(typeof(CliPdfReport))]
    [JsonSerializable(typeof(ReleaseManifest))]
    public partial class DocForgeJsonContext : JsonSerializerContext
    {
    }
}
