using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>目录侧栏的一项。</summary>
    public sealed class TocItem
    {
        public int Level { get; set; }
        public string Text { get; set; }
        public string Id { get; set; }

        public override string ToString()
        {
            return Level + "|" + Id + "|" + Text;
        }
    }

    /// <summary>标题扫描结果：加了 id 的 html + 目录树。</summary>
    public sealed class HeadingScan
    {
        public string Html { get; set; }
        public List<TocItem> Toc { get; set; }
    }

    /// <summary>
    /// 给 h1~h6 补 id（Markdig 不生成 id 时由这里统一生成），同时抽出 h1~h3 做目录。
    /// id 由标题文本算 slug，重名自动加 -1 / -2 后缀。
    /// </summary>
    public static class HeadingAnchors
    {
        private const int TocMaxLevel = 3;

        private static readonly Regex HeadingTag = new Regex(
            @"<h([1-6])((?:""[^""]*""|'[^']*'|[^""'>])*)>(.*?)</h\1\s*>",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex ExistingId = new Regex(
            @"(?<![\w:-])id\s*=\s*(?:""([^""]*)""|'([^']*)')",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        public static HeadingScan Process(string html)
        {
            return Process(html, TocMaxLevel);
        }

        public static HeadingScan Process(string html, int maxLevel)
        {
            int limit = maxLevel < 1 ? 1 : (maxLevel > 6 ? 6 : maxLevel);
            var result = new HeadingScan { Html = html ?? string.Empty, Toc = new List<TocItem>() };
            if (string.IsNullOrEmpty(html)) return result;
            if (html.IndexOf("<h", StringComparison.OrdinalIgnoreCase) < 0) return result;

            var seen = new Dictionary<string, int>(StringComparer.Ordinal);
            var toc = result.Toc;

            result.Html = HeadingTag.Replace(html, match =>
            {
                int level = match.Groups[1].Value[0] - '0';
                string attrs = match.Groups[2].Value ?? string.Empty;
                string inner = match.Groups[3].Value ?? string.Empty;
                string plainText = null;

                string id = null;
                Match existing = attrs.Length > 0 ? ExistingId.Match(attrs) : Match.Empty;
                if (existing.Success)
                    id = existing.Groups[1].Success ? existing.Groups[1].Value : existing.Groups[2].Value;
                if (string.IsNullOrWhiteSpace(id))
                {
                    plainText = HtmlSanitizer.ToPlainText(inner);
                    id = Slug(plainText);
                }
                id = SanitizeId(id);
                if (string.IsNullOrWhiteSpace(id)) id = "section";
                id = Unique(seen, id);

                // 重复的显式 id 也要改写成唯一值，否则目录里是 "dup-1"、页面里还是两个 "dup"，
                // 点第二条目录永远跳不过去。
                attrs = SetId(attrs, id, existing);

                if (level <= limit)
                {
                    string text = plainText ?? HtmlSanitizer.ToPlainText(inner);
                    if (text.Length == 0) text = "（无标题）";
                    toc.Add(new TocItem { Level = level, Text = text, Id = id });
                }

                return "<h" + level + attrs + ">" + inner + "</h" + level + ">";
            });

            return result;
        }

        /// <summary>标题文本 → 锚点 id。保留汉字与字母数字，空白与连字转 -。</summary>
        public static string Slug(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) return "section";

            var sb = new StringBuilder(text.Length);
            bool prevDash = false;
            foreach (char ch in text.Trim().ToLowerInvariant())
            {
                if (char.IsLetterOrDigit(ch) || (ch >= 0x2E80 && !char.IsPunctuation(ch) && !char.IsSeparator(ch)))
                {
                    sb.Append(ch);
                    prevDash = false;
                }
                else if (ch == ' ' || ch == '\t' || ch == '-' || ch == '_' || ch == '.' || ch == '/')
                {
                    if (sb.Length > 0 && !prevDash)
                    {
                        sb.Append('-');
                        prevDash = true;
                    }
                }
            }

            if (sb.Length > 0 && sb[sb.Length - 1] == '-') sb.Length--;
            return sb.Length == 0 ? "section" : sb.ToString();
        }

        private static readonly char[] InvalidIdChars = { '"', '<', '>' };

        private static string SanitizeId(string id)
        {
            if (string.IsNullOrEmpty(id)) return string.Empty;
            if (id.IndexOfAny(InvalidIdChars) < 0) return id;
            var sb = new StringBuilder(id.Length);
            for (int i = 0; i < id.Length; i++)
            {
                char ch = id[i];
                if (ch == '"' || ch == '<' || ch == '>') continue;
                sb.Append(ch);
            }
            return sb.ToString();
        }

        /// <summary>把标签属性里的 id 换成给定值；没有就补一个（复用已匹配到的 ExistingId，避免重复跑正则）。</summary>
        private static string SetId(string attrs, string safeId, Match existing)
        {
            if (existing != null && existing.Success)
            {
                string prefix = existing.Index > 0 && !char.IsWhiteSpace(attrs[existing.Index - 1]) ? " " : string.Empty;
                return attrs.Substring(0, existing.Index) + prefix + "id=\"" + safeId + "\"" + attrs.Substring(existing.Index + existing.Length);
            }

            return attrs + " id=\"" + safeId + "\"";
        }

        private static string Unique(Dictionary<string, int> seen, string id)
        {            if (!seen.TryGetValue(id, out int used))
            {
                seen[id] = 0;
                return id;
            }
            int next = used + 1;
            seen[id] = next;
            string candidate = id + "-" + next.ToString(CultureInfo.InvariantCulture);
            // 万一 -1 也被别的标题占了，继续往后找
            while (seen.ContainsKey(candidate))
            {
                next++;
                seen[id] = next;
                candidate = id + "-" + next.ToString(CultureInfo.InvariantCulture);
            }
            seen[candidate] = 0;
            return candidate;
        }
    }
}
