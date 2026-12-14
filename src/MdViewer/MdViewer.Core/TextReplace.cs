using System;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>查找替换的纯文本实现，区分大小写/全量替换都可单测。</summary>
    public static class TextReplace
    {
        public static string ReplaceAll(string text, string find, string replacement, bool matchCase, out int count)
        {
            count = 0;
            if (string.IsNullOrEmpty(text) || string.IsNullOrEmpty(find)) return text ?? string.Empty;

            StringComparison comparison = matchCase ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            var sb = new StringBuilder(text.Length);
            int pos = 0;
            while (pos <= text.Length)
            {
                int index = text.IndexOf(find, pos, comparison);
                if (index < 0) break;
                sb.Append(text, pos, index - pos);
                sb.Append(replacement ?? string.Empty);
                count++;
                pos = index + find.Length;
            }

            if (count == 0) return text;
            sb.Append(text, pos, text.Length - pos);
            return sb.ToString();
        }

        public static string ReplaceFirst(string text, string find, string replacement, bool matchCase,
            int startIndex, out int foundIndex)
        {
            foundIndex = -1;
            if (string.IsNullOrEmpty(text) || string.IsNullOrEmpty(find)) return text ?? string.Empty;

            if (startIndex < 0) startIndex = 0;
            if (startIndex > text.Length) startIndex = text.Length;

            StringComparison comparison = matchCase ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;
            int index = text.IndexOf(find, startIndex, comparison);
            if (index < 0) return text;

            foundIndex = index;
            return text.Substring(0, index) + (replacement ?? string.Empty) + text.Substring(index + find.Length);
        }
    }
}
