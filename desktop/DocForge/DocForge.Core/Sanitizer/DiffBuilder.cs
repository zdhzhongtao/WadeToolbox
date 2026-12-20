using System;
using System.Collections.Generic;

namespace DocForge.Core.Sanitizer
{
    public sealed class DiffLine
    {
        public string RelativePath { get; set; } = string.Empty;
        public int LineNumber { get; set; }
        public string OriginalPreview { get; set; } = string.Empty;
        public string SanitizedLine { get; set; } = string.Empty;
        public string RuleSummary { get; set; } = string.Empty;
    }

    public static class DiffBuilder
    {
        public static List<DiffLine> BuildChangedLines(
            string relativePath,
            string originalText,
            string sanitizedText,
            Dictionary<int, List<string>> lineRuleTags = null)
        {
            var result = new List<DiffLine>();
            string[] oldLines = SplitLines(originalText);
            string[] newLines = SplitLines(sanitizedText);
            int max = Math.Max(oldLines.Length, newLines.Length);

            for (int i = 0; i < max; i++)
            {
                string before = i < oldLines.Length ? oldLines[i] : string.Empty;
                string after = i < newLines.Length ? newLines[i] : string.Empty;
                if (string.Equals(before, after, StringComparison.Ordinal))
                    continue;

                int lineNo = i + 1;
                string tags = string.Empty;
                if (lineRuleTags != null && lineRuleTags.TryGetValue(lineNo, out var list) && list.Count > 0)
                {
                    tags = string.Join(", ", list);
                }

                result.Add(new DiffLine
                {
                    RelativePath = relativePath ?? string.Empty,
                    LineNumber = lineNo,
                    OriginalPreview = before,
                    SanitizedLine = after,
                    RuleSummary = tags
                });
            }

            return result;
        }

        private static string[] SplitLines(string text)
        {
            if (string.IsNullOrEmpty(text)) return Array.Empty<string>();
            return text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        }
    }
}
