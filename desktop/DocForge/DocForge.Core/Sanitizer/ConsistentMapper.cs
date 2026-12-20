using System;
using System.Collections.Generic;
using System.Linq;
using DocForge.Core.Scanning;

namespace DocForge.Core.Sanitizer
{
    public sealed class MappingEntry
    {
        public string Category { get; set; } = string.Empty;
        public string Original { get; set; } = string.Empty;
        public string Replacement { get; set; } = string.Empty;
        public int Occurrences { get; set; }
    }

    public sealed class MappingTable
    {
        public string SessionId { get; set; } = string.Empty;
        public string CreatedAtUtc { get; set; } = string.Empty;
        public string SourcePath { get; set; } = string.Empty;
        public string TargetCustomerProfile { get; set; } = string.Empty;
        public List<MappingEntry> Entries { get; set; } = new List<MappingEntry>();
    }

    /// <summary>
    /// 会话级一致性脱敏映射器：
    /// 同一邮箱、手机号、身份证、域名、内网 IP、密钥、主机名或单号在同一会话的所有文件中
    /// 始终映射为完全一致的假名，保留排查报告与日志的因果关系链。
    /// </summary>
    public sealed class ConsistentMapper
    {
        private readonly Dictionary<string, MappingEntry> _byKey = new Dictionary<string, MappingEntry>(StringComparer.Ordinal);
        private readonly Dictionary<ReplacementKind, int> _counters = new Dictionary<ReplacementKind, int>();

        public ConsistentMapper(string sessionId = null)
        {
            SessionId = string.IsNullOrWhiteSpace(sessionId)
                ? Guid.NewGuid().ToString("N").Substring(0, 12)
                : sessionId.Trim();
            CreatedAtUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ");
        }

        public string SessionId { get; }

        public string CreatedAtUtc { get; }

        public int EntryCount => _byKey.Count;

        public string GetOrCreate(ReplacementKind kind, string original)
        {
            if (string.IsNullOrEmpty(original)) return original ?? string.Empty;

            if (kind == ReplacementKind.None || kind == ReplacementKind.ManualReview)
                return original;

            // Secret 与 ConnectionStringSecret 统一编号，保证同一凭据出现在 JSON 和连接串中映射一致
            ReplacementKind canonicalKind = kind == ReplacementKind.ConnectionStringSecret
                ? ReplacementKind.Secret
                : kind;

            bool caseInsensitive = canonicalKind == ReplacementKind.Email
                || canonicalKind == ReplacementKind.DynamicsDomain
                || canonicalKind == ReplacementKind.LocalUserPath
                || canonicalKind == ReplacementKind.Hostname;

            string normalized = caseInsensitive ? original.Trim().ToLowerInvariant() : original;
            if (canonicalKind == ReplacementKind.LocalUserPath)
            {
                // 统一路径分隔与 JSON 双反斜杠转义，保证同一用户路径在 JSON/Markdown 中映射一致
                while (normalized.Contains("\\\\"))
                    normalized = normalized.Replace("\\\\", "\\");
                normalized = normalized.Replace('/', '\\');
            }

            string lookupKey = canonicalKind + "|" + normalized;

            if (_byKey.TryGetValue(lookupKey, out var existing))
            {
                existing.Occurrences++;
                return FormatForOriginalStyle(canonicalKind, existing.Replacement, original);
            }

            int next = _counters.TryGetValue(canonicalKind, out int current) ? current + 1 : 1;
            _counters[canonicalKind] = next;

            string replacement = GeneratePlaceholder(canonicalKind, next);
            var entry = new MappingEntry
            {
                Category = canonicalKind.ToString(),
                Original = original,
                Replacement = replacement,
                Occurrences = 1
            };
            _byKey[lookupKey] = entry;

            return FormatForOriginalStyle(canonicalKind, replacement, original);
        }

        public MappingTable ExportTable(string sourcePath = "", string targetCustomerProfile = "")
        {
            return new MappingTable
            {
                SessionId = SessionId,
                CreatedAtUtc = CreatedAtUtc,
                SourcePath = sourcePath ?? string.Empty,
                TargetCustomerProfile = targetCustomerProfile ?? string.Empty,
                Entries = _byKey.Values
                    .OrderBy(e => e.Category, StringComparer.Ordinal)
                    .ThenBy(e => e.Replacement, StringComparer.Ordinal)
                    .Select(e => new MappingEntry
                    {
                        Category = e.Category,
                        Original = e.Original,
                        Replacement = e.Replacement,
                        Occurrences = e.Occurrences
                    })
                    .ToList()
            };
        }

        private static string GeneratePlaceholder(ReplacementKind kind, int index)
        {
            switch (kind)
            {
                case ReplacementKind.Secret:
                    return $"<REDACTED_SECRET_#{index}>";
                case ReplacementKind.Email:
                    return $"user_{index:D2}@example.com";
                case ReplacementKind.Phone:
                    return $"138****{index:D4}";
                case ReplacementKind.IdCard:
                    return $"ID_REDACTED_{index:D2}";
                case ReplacementKind.DynamicsDomain:
                    return $"org-demo-{index:D2}.crm.example";
                case ReplacementKind.PrivateIp:
                {
                    // 使用 RFC 5737 文档保留网段，避免与原文中真实存在的 10.x 内网地址冲突造成歧义
                    int slot = (index - 1) % (254 * 3);
                    int block = slot / 254;
                    int fourth = (slot % 254) + 1;
                    if (block == 0) return $"198.51.100.{fourth}";
                    if (block == 1) return $"192.0.2.{fourth}";
                    return $"203.0.113.{fourth}";
                }
                case ReplacementKind.LocalUserPath:
                    return $@"C:\Work\user{index:D2}";
                case ReplacementKind.Hostname:
                    return $"host-{index:D2}.internal.example";
                case ReplacementKind.OrderId:
                    return $"ORD-DEMO-{index:D4}";
                default:
                    return $"<REDACTED_{index}>";
            }
        }

        private static string FormatForOriginalStyle(ReplacementKind kind, string canonicalReplacement, string original)
        {
            if (kind == ReplacementKind.LocalUserPath)
            {
                if (original.Contains("\\\\", StringComparison.Ordinal))
                    return canonicalReplacement.Replace("\\", "\\\\");
                if (original.Contains('/'))
                    return canonicalReplacement.Replace('\\', '/');
            }
            return canonicalReplacement;
        }
    }
}
