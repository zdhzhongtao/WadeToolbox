using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace DocForge.Core.Scanning
{
    /// <summary>
    /// Shannon 信息熵检测与启发式误报过滤（排除 GUID、占位符、已知安全示例串）。
    /// </summary>
    public static class EntropyCheck
    {
        private static readonly Regex GuidRegex = new Regex(
            @"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
            RegexOptions.Compiled);

        private static readonly Regex ContextKeyValueRegex = new Regex(
            @"(?i)\b[A-Za-z0-9_\-]*(?:secret|token|apikey|api[_-]?key|password|passwd|pwd|credential|auth|sas|sig|signature|access[_-]?key|client[_-]?secret|signing[_-]?key)[A-Za-z0-9_\-]*\b[""']?\s*(?:[:=]|=>)\s*[""']?([^\s""'<>,;)\]}\r\n]{20,})[""']?",
            RegexOptions.Compiled);

        private static readonly Regex PlaceholderTokens = new Regex(
            @"(?i)(?:REDACTED|PLACEHOLDER|YOUR[_-]|CHANGEME|REPLACE[_-]|TODO|XXXX|\*{3,}|<[^>]+>|\{\{[^}]+\}\}|\$\{[^}]+\}|^(?:example|sample|dummy|fake|mock)$|(?:^|[_-])(?:example|sample|dummy|fake|mock)(?:[_-]|$))",
            RegexOptions.Compiled);

        private static readonly Regex AllSameChar = new Regex(@"^(.)\1+$", RegexOptions.Compiled);

        public static double ShannonEntropy(string input)
        {
            if (string.IsNullOrEmpty(input)) return 0.0;

            var counts = new Dictionary<char, int>();
            for (int i = 0; i < input.Length; i++)
            {
                char ch = input[i];
                if (counts.TryGetValue(ch, out int c)) counts[ch] = c + 1;
                else counts[ch] = 1;
            }

            double entropy = 0.0;
            double len = input.Length;
            foreach (var kv in counts)
            {
                double p = kv.Value / len;
                entropy -= p * Math.Log2(p);
            }
            return entropy;
        }

        public static bool IsGuid(string value)
        {
            return !string.IsNullOrWhiteSpace(value) && GuidRegex.IsMatch(value.Trim());
        }

        public static bool IsPlaceholderOrBenign(string value)
        {
            if (string.IsNullOrWhiteSpace(value)) return true;
            string trimmed = value.Trim().Trim('"', '\'');
            if (trimmed.Length == 0) return true;
            if (AllSameChar.IsMatch(trimmed)) return true;
            if (PlaceholderTokens.IsMatch(trimmed)) return true;
            if (IsGuid(trimmed)) return true;
            if (trimmed.Equals("null", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("true", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("false", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("none", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("string", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("undefined", StringComparison.OrdinalIgnoreCase)
                || trimmed.Equals("empty", StringComparison.OrdinalIgnoreCase))
                return true;

            // 全部是重复短模式（例如 abcdefabcdef 或 01234567890123456789）不视为高熵密钥
            if (trimmed.Length >= 8 && trimmed.StartsWith("0123456789", StringComparison.Ordinal))
                return true;

            return false;
        }

        public static bool HasMixedCharClasses(string value)
        {
            if (string.IsNullOrEmpty(value)) return false;
            bool upper = false, lower = false, digit = false, symbol = false;
            for (int i = 0; i < value.Length; i++)
            {
                char ch = value[i];
                if (ch >= 'A' && ch <= 'Z') upper = true;
                else if (ch >= 'a' && ch <= 'z') lower = true;
                else if (ch >= '0' && ch <= '9') digit = true;
                else symbol = true;
            }
            int classes = (upper ? 1 : 0) + (lower ? 1 : 0) + (digit ? 1 : 0) + (symbol ? 1 : 0);
            return classes >= 2;
        }

        public static bool IsLikelyHighEntropySecret(string value, double threshold = 4.0)
        {
            if (string.IsNullOrWhiteSpace(value)) return false;
            if (value.Length < 20) return false;
            if (IsPlaceholderOrBenign(value)) return false;
            if (value.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                || value.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
                return false;
            if (!HasMixedCharClasses(value)) return false;
            return ShannonEntropy(value) >= threshold;
        }

        public static IEnumerable<(int Index, int Length, string Value, double Entropy)> FindContextualHighEntropy(string line, double threshold = 4.0)
        {
            if (string.IsNullOrEmpty(line)) yield break;

            var matches = ContextKeyValueRegex.Matches(line);
            for (int i = 0; i < matches.Count; i++)
            {
                var g = matches[i].Groups[1];
                if (!g.Success) continue;
                string value = g.Value;
                if (IsLikelyHighEntropySecret(value, threshold))
                {
                    yield return (g.Index, g.Length, value, ShannonEntropy(value));
                }
            }
        }
    }
}
