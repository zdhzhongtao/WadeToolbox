using System;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>通用搜索选项（命令面板 / 文件快切 / 全文检索 / CLI / MCP 共用）。</summary>
    public sealed class SearchOptions
    {
        public bool CaseSensitive { get; set; }
        public bool UseRegex { get; set; }
        public bool Fuzzy { get; set; } = true;

        public static readonly SearchOptions Default = new SearchOptions();
    }

    /// <summary>
    /// 纯 C# 通用匹配器：统一支持大小写（Aa）、正则（.*，带超时保护）、模糊子序列（~）与普通子串匹配。
    /// </summary>
    public static class SearchMatcher
    {
        private static readonly TimeSpan RegexTimeout = TimeSpan.FromMilliseconds(200);

        public static bool TryValidateRegex(string pattern, bool caseSensitive, out Regex regex, out string error)
        {
            regex = null;
            error = null;
            if (string.IsNullOrEmpty(pattern))
            {
                error = "正则表达式为空";
                return false;
            }

            try
            {
                RegexOptions opts = RegexOptions.CultureInvariant;
                if (!caseSensitive) opts |= RegexOptions.IgnoreCase;
                regex = new Regex(pattern, opts, RegexTimeout);
                return true;
            }
            catch (ArgumentException ex)
            {
                error = "正则语法错误：" + ex.Message;
                return false;
            }
        }

        /// <summary>在正文文本中查找匹配位置（用于摘录上下文片段）。</summary>
        public static bool MatchText(string text, string query, SearchOptions options, out int matchIndex, out int matchLength)
        {
            matchIndex = -1;
            matchLength = 0;
            if (string.IsNullOrEmpty(text) || string.IsNullOrEmpty(query)) return false;

            options = options ?? SearchOptions.Default;
            if (options.UseRegex)
            {
                if (!TryValidateRegex(query, options.CaseSensitive, out Regex rx, out _)) return false;
                try
                {
                    Match m = rx.Match(text);
                    if (!m.Success) return false;
                    matchIndex = m.Index;
                    matchLength = Math.Max(1, m.Length);
                    return true;
                }
                catch (RegexMatchTimeoutException)
                {
                    return false;
                }
            }

            StringComparison cmp = options.CaseSensitive ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            int idx = text.IndexOf(query, cmp);
            if (idx >= 0)
            {
                matchIndex = idx;
                matchLength = query.Length;
                return true;
            }

            if (options.Fuzzy)
            {
                return TryFuzzyMatchSpan(text, query, options.CaseSensitive, out matchIndex, out matchLength, out _);
            }

            return false;
        }

        /// <summary>计算命令面板 / 文档快切候选条目相关性分值；不匹配返回 -1。</summary>
        public static int Score(string title, string subtitle, string badge, string query, SearchOptions options)
        {
            if (string.IsNullOrEmpty(query)) return 10;
            options = options ?? SearchOptions.Default;

            string t = title ?? string.Empty;
            string s = subtitle ?? string.Empty;
            string b = badge ?? string.Empty;

            if (options.UseRegex)
            {
                if (!TryValidateRegex(query, options.CaseSensitive, out Regex rx, out _)) return -1;
                try
                {
                    Match mt = rx.Match(t);
                    if (mt.Success)
                        return mt.Index == 0 ? 600 : 350 - Math.Min(mt.Index, 120);
                    Match ms = rx.Match(s);
                    if (ms.Success) return 180;
                    Match mb = rx.Match(b);
                    if (mb.Success) return 120;
                    return -1;
                }
                catch (RegexMatchTimeoutException)
                {
                    return -1;
                }
            }

            StringComparison cmp = options.CaseSensitive ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            if (t.Equals(query, cmp)) return 1000;

            int idxTitle = t.IndexOf(query, cmp);
            if (idxTitle == 0) return 500;
            if (idxTitle > 0) return 300 - Math.Min(idxTitle, 100);

            if (s.IndexOf(query, cmp) >= 0) return 150;
            if (b.IndexOf(query, cmp) >= 0) return 100;

            if (options.Fuzzy)
            {
                if (TryFuzzyMatchSpan(t, query, options.CaseSensitive, out _, out _, out int titleBonus))
                    return 60 + titleBonus;
                string combined = t + " " + s;
                if (TryFuzzyMatchSpan(combined, query, options.CaseSensitive, out _, out _, out int comboBonus))
                    return 30 + comboBonus / 2;
            }

            return -1;
        }

        private static bool TryFuzzyMatchSpan(
            string text,
            string pattern,
            bool caseSensitive,
            out int firstIndex,
            out int spanLength,
            out int bonus)
        {
            firstIndex = -1;
            spanLength = 0;
            bonus = 0;
            if (string.IsNullOrEmpty(text) || string.IsNullOrEmpty(pattern)) return false;

            int ti = 0;
            int lastMatched = -2;
            int scoreBonus = 0;

            for (int pi = 0; pi < pattern.Length; pi++)
            {
                char pc = caseSensitive ? pattern[pi] : char.ToLowerInvariant(pattern[pi]);
                bool found = false;
                while (ti < text.Length)
                {
                    char tc = caseSensitive ? text[ti] : char.ToLowerInvariant(text[ti]);
                    if (tc == pc)
                    {
                        if (firstIndex < 0) firstIndex = ti;
                        if (ti == lastMatched + 1) scoreBonus += 8;
                        if (ti == 0 || text[ti - 1] == '/' || text[ti - 1] == '\\' || text[ti - 1] == '-' || text[ti - 1] == '_' || text[ti - 1] == ' ')
                            scoreBonus += 5;
                        lastMatched = ti;
                        ti++;
                        found = true;
                        break;
                    }
                    ti++;
                }
                if (!found)
                {
                    firstIndex = -1;
                    spanLength = 0;
                    bonus = 0;
                    return false;
                }
            }

            spanLength = Math.Max(1, lastMatched - firstIndex + 1);
            bonus = Math.Min(scoreBonus, 80);
            return true;
        }
    }
}
