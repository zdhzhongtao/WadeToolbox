using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace DocForge.Core.Markdown
{
    public sealed class FrontMatter
    {
        public bool Found { get; set; }
        public string Raw { get; set; } = string.Empty;
        public Dictionary<string, string> Values { get; } = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        public List<string> Tags { get; } = new List<string>();

        public string Title => FirstNonEmpty("title", "name");
        public string Subtitle => FirstNonEmpty("subtitle", "summary", "description");
        public string Project => FirstNonEmpty("project", "module", "system");
        public string Customer => FirstNonEmpty("customer", "client", "account");
        public string Author => FirstNonEmpty("author", "owner", "creator");
        public string Version => FirstNonEmpty("version", "ver", "revision");
        public string Date => FirstNonEmpty("date", "updated", "created");
        public string Category => FirstNonEmpty("category", "type", "doc_type");
        public string Confidential => FirstNonEmpty("confidential", "classification", "level");

        public string Get(string key)
        {
            return Values.TryGetValue(key, out string val) ? val : string.Empty;
        }

        private string FirstNonEmpty(params string[] keys)
        {
            for (int i = 0; i < keys.Length; i++)
            {
                if (Values.TryGetValue(keys[i], out string v) && !string.IsNullOrWhiteSpace(v))
                    return v.Trim();
            }
            return string.Empty;
        }
    }

    /// <summary>
    /// YAML Front Matter 解析器：抽出标题、副标题、项目、客户、作者、版本、日期、级别与标签，
    /// 同时防误判普通开头的 `---` 分隔线。
    /// </summary>
    public static class FrontMatterParser
    {
        private static readonly Regex ClosingRegex = new Regex(@"^(-{3}|\.{3})\s*$", RegexOptions.Compiled);

        public static string Split(string markdown, out FrontMatter frontMatter)
        {
            frontMatter = new FrontMatter();
            if (string.IsNullOrEmpty(markdown)) return markdown ?? string.Empty;

            string text = markdown.Replace("\r\n", "\n").Replace('\r', '\n');
            if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);

            int start = 0;
            while (start < text.Length && (text[start] == '\n' || text[start] == ' ' || text[start] == '\t')) start++;
            if (start >= text.Length) return markdown;

            int firstLineEnd = text.IndexOf('\n', start);
            if (firstLineEnd < 0) return markdown;
            if (text.Substring(start, firstLineEnd - start).Trim() != "---") return markdown;

            int pos = firstLineEnd + 1;
            int end = -1;
            int endLineStart = -1;
            while (pos <= text.Length)
            {
                int lineEnd = text.IndexOf('\n', pos);
                if (lineEnd < 0) lineEnd = text.Length;
                string line = text.Substring(pos, lineEnd - pos);
                if (ClosingRegex.IsMatch(line))
                {
                    end = lineEnd;
                    endLineStart = pos;
                    break;
                }
                if (lineEnd >= text.Length) break;
                pos = lineEnd + 1;
            }

            if (end < 0) return markdown;

            string raw = text.Substring(firstLineEnd + 1, Math.Max(0, endLineStart - firstLineEnd - 1));
            if (!LooksLikeYaml(raw)) return markdown;

            frontMatter.Found = true;
            frontMatter.Raw = raw;
            ParseYaml(raw, frontMatter);

            return end >= text.Length ? string.Empty : text.Substring(end + 1);
        }

        private static bool LooksLikeYaml(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return true;

            string[] lines = raw.Split('\n');
            bool hasKey = false;
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i].Trim();
                if (line.Length == 0 || line[0] == '#') continue;
                if (line.StartsWith("-", StringComparison.Ordinal)) continue;
                if (line[0] == '>' || line.StartsWith("```", StringComparison.Ordinal)) return false;

                int colon = line.IndexOf(':');
                if (colon <= 0) continue;
                if (colon + 2 < line.Length && line[colon + 1] == '/' && line[colon + 2] == '/')
                    continue;

                string key = line.Substring(0, colon).Trim();
                if (key.Length == 0 || key.Length > 40) continue;
                bool valid = char.IsLetter(key[0]) || key[0] == '_';
                for (int k = 1; valid && k < key.Length; k++)
                {
                    char ch = key[k];
                    if (!(char.IsLetterOrDigit(ch) || ch == '_' || ch == '-' || ch == ' '))
                        valid = false;
                }
                if (valid) hasKey = true;
            }
            return hasKey;
        }

        private static void ParseYaml(string raw, FrontMatter fm)
        {
            string[] lines = raw.Split('\n');
            string pendingListKey = null;

            for (int i = 0; i < lines.Length; i++)
            {
                string trimmed = lines[i].Trim();
                if (trimmed.Length == 0 || trimmed[0] == '#') continue;

                if (trimmed.StartsWith("- ", StringComparison.Ordinal) || trimmed == "-")
                {
                    string item = Unquote(trimmed.Length > 2 ? trimmed.Substring(2).Trim() : string.Empty);
                    if (item.Length == 0) continue;
                    if (pendingListKey != null && IsTagKey(pendingListKey) && !fm.Tags.Contains(item))
                        fm.Tags.Add(item);
                    continue;
                }

                int colon = trimmed.IndexOf(':');
                if (colon <= 0) continue;

                string key = trimmed.Substring(0, colon).Trim();
                string value = trimmed.Substring(colon + 1).Trim();
                if (value.Length == 0)
                {
                    pendingListKey = key;
                    continue;
                }

                pendingListKey = null;
                value = Unquote(value);
                fm.Values[key] = value;

                if (IsTagKey(key)) AddTags(value, fm);
            }
        }

        private static bool IsTagKey(string key)
        {
            return string.Equals(key, "tags", StringComparison.OrdinalIgnoreCase)
                || string.Equals(key, "keywords", StringComparison.OrdinalIgnoreCase)
                || string.Equals(key, "categories", StringComparison.OrdinalIgnoreCase);
        }

        private static void AddTags(string value, FrontMatter fm)
        {
            string text = value.Trim();
            if (text.StartsWith("[", StringComparison.Ordinal) && text.EndsWith("]", StringComparison.Ordinal))
                text = text.Substring(1, text.Length - 2);

            foreach (var piece in text.Split(','))
            {
                string tag = Unquote(piece.Trim());
                if (tag.Length > 0 && !fm.Tags.Contains(tag)) fm.Tags.Add(tag);
            }
        }

        private static string Unquote(string value)
        {
            if (value.Length >= 2)
            {
                char first = value[0];
                char last = value[value.Length - 1];
                if ((first == '"' && last == '"') || (first == '\'' && last == '\''))
                    return value.Substring(1, value.Length - 2);
            }
            return value;
        }
    }
}
