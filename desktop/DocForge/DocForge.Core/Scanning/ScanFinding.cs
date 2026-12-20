using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Serialization;

namespace DocForge.Core.Scanning
{
    public sealed class ScanFinding
    {
        public string FilePath { get; set; } = string.Empty;
        public string RelativePath { get; set; } = string.Empty;
        public int Line { get; set; }
        public int Column { get; set; }
        public int StartOffset { get; set; }
        public int Length { get; set; }
        public string RuleId { get; set; } = string.Empty;
        public string RuleGroup { get; set; } = string.Empty;
        public string RuleName { get; set; } = string.Empty;
        public ScanSeverity Severity { get; set; } = ScanSeverity.Warning;
        public ReplacementKind Replacement { get; set; } = ReplacementKind.None;

        /// <summary>仅保留在内存中用于一致脱敏，不序列化到 JSON 报告、不写入审计日志。</summary>
        [JsonIgnore]
        public string MatchedValue { get; set; } = string.Empty;

        public string MaskedPreview { get; set; } = string.Empty;
        public string ContextSnippet { get; set; } = string.Empty;
        public string Message { get; set; } = string.Empty;
        public string SuggestedAction { get; set; } = string.Empty;
        public bool IsIgnored { get; set; }
        public bool ManualReviewRequired { get; set; }

        public string SeverityLabel => Severity == ScanSeverity.Block ? "阻断" : "警告";

        public static string MaskValue(string raw, ReplacementKind kind)
        {
            if (string.IsNullOrEmpty(raw)) return string.Empty;
            if (kind == ReplacementKind.ManualReview) return raw; // 禁用词/串客户名本身需要顾问直观核对
            if (kind == ReplacementKind.Email)
            {
                int at = raw.IndexOf('@');
                if (at > 1) return raw.Substring(0, 1) + "***" + raw.Substring(at);
            }
            if (kind == ReplacementKind.Phone && raw.Length == 11)
            {
                return raw.Substring(0, 3) + "****" + raw.Substring(7);
            }
            if (raw.Length <= 4) return "****";
            if (raw.Length <= 8) return raw.Substring(0, 1) + "****" + raw.Substring(raw.Length - 1);
            return raw.Substring(0, 2) + "****" + raw.Substring(raw.Length - 2);
        }

        public static string BuildMaskedContext(string line, int colStart, int matchLen, string maskedValue)
        {
            if (string.IsNullOrEmpty(line)) return string.Empty;
            int safeStart = Math.Max(0, Math.Min(colStart, line.Length));
            int safeLen = Math.Max(0, Math.Min(matchLen, line.Length - safeStart));
            string replaced = line.Substring(0, safeStart) + maskedValue + line.Substring(safeStart + safeLen);

            int contextStart = Math.Max(0, safeStart - 28);
            int contextEnd = Math.Min(replaced.Length, safeStart + maskedValue.Length + 28);
            string snippet = replaced.Substring(contextStart, contextEnd - contextStart).Trim();
            if (contextStart > 0) snippet = "…" + snippet;
            if (contextEnd < replaced.Length) snippet += "…";
            return snippet;
        }
    }

    public sealed class ScanResult
    {
        public string SourcePath { get; set; } = string.Empty;
        public string ActiveCustomerProfile { get; set; } = string.Empty;
        public int ScannedFileCount { get; set; }
        public int SkippedBinaryCount { get; set; }
        public long DurationMs { get; set; }
        public List<string> ScannedFiles { get; set; } = new List<string>();
        /// <summary>已扫描的 OOXML 文件（.docx/.xlsx/.pptx）；这些是 zip 二进制，不能按文本做脱敏回写。</summary>
        public List<string> OoxmlFiles { get; set; } = new List<string>();
        /// <summary>未纳入文本扫描的非文本/二进制文件（相对路径），脱敏副本不会复制它们。</summary>
        public List<string> SkippedFiles { get; set; } = new List<string>();
        public List<string> ImageFiles { get; set; } = new List<string>();
        public List<ScanFinding> Findings { get; set; } = new List<ScanFinding>();

        public int BlockCount => Findings.Count(f => !f.IsIgnored && f.Severity == ScanSeverity.Block);
        public int WarningCount => Findings.Count(f => !f.IsIgnored && f.Severity == ScanSeverity.Warning);
        public int IgnoredCount => Findings.Count(f => f.IsIgnored);
        public int ImageCount => ImageFiles.Count;
        public bool HasBlockingFindings => BlockCount > 0;

        public string ImageReminder => ImageFiles.Count > 0
            ? $"检测到 {ImageFiles.Count} 张图片，机器扫描无法识别截图内文字，请人工确认无敏感截图。"
            : string.Empty;
    }
}
