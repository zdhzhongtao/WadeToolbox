using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public enum UrlMatchKind
    {
        NoUrlInText,
        NoMatch,
        UniqueMatch,
        MultipleMatches
    }

    public sealed class UrlMatchCandidate
    {
        public ProjectConfig Project { get; set; }
        public UrlEntry Entry { get; set; }
        public bool IsProduction { get; set; }
        public int Score { get; set; }
        public string MatchedConfigUrl { get; set; } = string.Empty;
    }

    public sealed class UrlMatchResult
    {
        public UrlMatchKind Kind { get; set; }
        public string ExtractedUrl { get; set; } = string.Empty;
        public IReadOnlyList<UrlMatchCandidate> Matches { get; set; } = Array.Empty<UrlMatchCandidate>();
    }

    /// <summary>
    /// 剪贴板地址反查：提取 URL 后与所有项目的 prodUrls / testUrls 做主机名 + 路径前缀（及可选查询参数）匹配。
    /// 唯一命中时定位并高亮；多命中时返回全部候选，绝不猜。
    /// </summary>
    public static class UrlMatcher
    {
        private static readonly Regex UrlExtractRegex = new Regex(
            @"https?://[^\s""'<>]+",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly char[] TrailingTrimChars = { '.', ',', ';', ':', '!', '?', ']', '}', '>', '。', '，', '；', '：', '！', '？', '）', '】' };

        public static string ExtractFirstUrl(string text)
        {
            IReadOnlyList<string> urls = ExtractAllUrls(text);
            return urls.Count > 0 ? urls[0] : null;
        }

        /// <summary>提取文本中的全部 http/https 链接（去重、保留出现顺序）。</summary>
        public static IReadOnlyList<string> ExtractAllUrls(string text)
        {
            var list = new List<string>();
            if (string.IsNullOrWhiteSpace(text)) return list;

            foreach (Match m in UrlExtractRegex.Matches(text))
            {
                string candidate = TrimTrailingUrlPunctuation(m.Value);
                if (Uri.TryCreate(candidate, UriKind.Absolute, out Uri uri)
                    && (string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase)))
                {
                    string normalized = uri.AbsoluteUri;
                    if (!list.Contains(normalized)) list.Add(normalized);
                }
            }
            return list;
        }

        private static string TrimTrailingUrlPunctuation(string value)
        {
            string candidate = value.TrimEnd(TrailingTrimChars);
            // 保留链接内部成对的括号（如 https://x/app(detail)），只裁掉多余未配对的尾部 )
            while (candidate.EndsWith(")", StringComparison.Ordinal)
                && candidate.Count(c => c == ')') > candidate.Count(c => c == '('))
            {
                candidate = candidate.Substring(0, candidate.Length - 1).TrimEnd(TrailingTrimChars);
            }
            return candidate;
        }

        public static UrlMatchResult Match(string clipboardText, IEnumerable<ProjectConfig> projects, bool includeDisabled = false)
        {
            IReadOnlyList<string> urls = ExtractAllUrls(clipboardText);
            if (urls.Count == 0)
            {
                return new UrlMatchResult
                {
                    Kind = UrlMatchKind.NoUrlInText,
                    ExtractedUrl = string.Empty,
                    Matches = Array.Empty<UrlMatchCandidate>()
                };
            }
            return MatchUrl(urls[0], projects, includeDisabled);
        }

        public static UrlMatchResult MatchUrl(string url, IEnumerable<ProjectConfig> projects, bool includeDisabled = false)
        {
            string extracted = (url ?? string.Empty).Trim();
            if (!Uri.TryCreate(extracted, UriKind.Absolute, out Uri targetUri)
                || (!string.Equals(targetUri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
                    && !string.Equals(targetUri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase)))
            {
                return new UrlMatchResult
                {
                    Kind = UrlMatchKind.NoUrlInText,
                    ExtractedUrl = string.Empty,
                    Matches = Array.Empty<UrlMatchCandidate>()
                };
            }
            extracted = targetUri.AbsoluteUri;
            string targetHost = targetUri.IdnHost.ToLowerInvariant();
            string targetPath = NormalizePath(targetUri.AbsolutePath);
            var targetQuery = BuildQueryMap(targetUri.Query);

            var candidates = new List<UrlMatchCandidate>();
            if (projects != null)
            {
                foreach (ProjectConfig project in projects)
                {
                    if (project == null) continue;
                    if (!includeDisabled && project.Disabled) continue;

                    EvaluateEntries(project, project.ProdUrls, true, targetUri, targetHost, targetPath, targetQuery, candidates);
                    EvaluateEntries(project, project.TestUrls, false, targetUri, targetHost, targetPath, targetQuery, candidates);
                }
            }

            if (candidates.Count == 0)
            {
                return new UrlMatchResult
                {
                    Kind = UrlMatchKind.NoMatch,
                    ExtractedUrl = extracted,
                    Matches = Array.Empty<UrlMatchCandidate>()
                };
            }

            int bestScore = candidates.Max(c => c.Score);
            List<UrlMatchCandidate> top = candidates
                .Where(c => c.Score == bestScore)
                .OrderBy(c => c.Project.Name, StringComparer.OrdinalIgnoreCase)
                .ThenBy(c => c.IsProduction ? 0 : 1)
                .ToList();

            return new UrlMatchResult
            {
                Kind = top.Count == 1 ? UrlMatchKind.UniqueMatch : UrlMatchKind.MultipleMatches,
                ExtractedUrl = extracted,
                Matches = top
            };
        }

        private static void EvaluateEntries(
            ProjectConfig project,
            List<UrlEntry> entries,
            bool isProduction,
            Uri targetUri,
            string targetHost,
            string targetPath,
            Dictionary<string, string> targetQuery,
            List<UrlMatchCandidate> candidates)
        {
            if (entries == null) return;

            foreach (UrlEntry entry in entries)
            {
                if (entry == null || string.IsNullOrWhiteSpace(entry.Url)) continue;
                if (!ConfigValidator.TryValidateHttpUrl(entry.Url, out Uri cfgUri, out _)) continue;

                if (!string.Equals(cfgUri.IdnHost, targetHost, StringComparison.OrdinalIgnoreCase)) continue;
                if (cfgUri.Port != targetUri.Port && !AreEquivalentDefaultPorts(cfgUri, targetUri)) continue;

                string cfgPath = NormalizePath(cfgUri.AbsolutePath);
                if (!IsPathPrefixMatch(cfgPath, targetPath)) continue;

                int score = cfgPath == "/" ? 1 : 10 + cfgPath.Length;

                // 若配置 URL 带查询参数（例如 Dynamics 的 appid=...），要求全部匹配并额外加权以区分同域名多应用
                var cfgQuery = BuildQueryMap(cfgUri.Query);
                if (cfgQuery.Count > 0)
                {
                    bool allMatch = true;
                    foreach (var kv in cfgQuery)
                    {
                        if (!targetQuery.TryGetValue(kv.Key, out string targetVal)
                            || !string.Equals(targetVal, kv.Value, StringComparison.OrdinalIgnoreCase))
                        {
                            allMatch = false;
                            break;
                        }
                    }

                    if (!allMatch) continue;
                    score += 100 * cfgQuery.Count;
                }

                candidates.Add(new UrlMatchCandidate
                {
                    Project = project,
                    Entry = entry,
                    IsProduction = isProduction,
                    Score = score,
                    MatchedConfigUrl = entry.Url
                });
            }
        }

        private static bool AreEquivalentDefaultPorts(Uri a, Uri b)
        {
            // 不同 scheme 的默认端口不相等，仅在同 scheme 且各自默认端口时视为兼容
            return string.Equals(a.Scheme, b.Scheme, StringComparison.OrdinalIgnoreCase)
                && a.IsDefaultPort && b.IsDefaultPort;
        }

        private static string NormalizePath(string path)
        {
            if (string.IsNullOrEmpty(path)) return "/";
            string p = Uri.UnescapeDataString(path);
            if (!p.StartsWith("/", StringComparison.Ordinal)) p = "/" + p;
            if (p.Length > 1) p = p.TrimEnd('/');
            return p.ToLowerInvariant();
        }

        private static bool IsPathPrefixMatch(string configPath, string targetPath)
        {
            if (configPath == "/") return true;
            if (string.Equals(configPath, targetPath, StringComparison.OrdinalIgnoreCase)) return true;
            return targetPath.StartsWith(configPath + "/", StringComparison.OrdinalIgnoreCase);
        }

        private static Dictionary<string, string> BuildQueryMap(string query)
        {
            var dict = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (var kv in ConfigValidator.ParseQueryParameters(query))
            {
                if (!string.IsNullOrEmpty(kv.Key))
                    dict[kv.Key] = kv.Value;
            }
            return dict;
        }
    }
}
