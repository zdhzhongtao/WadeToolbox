using System;
using System.Collections.Generic;
using System.Text;

namespace DuckLens.Core.Export
{
    /// <summary>将单列值去重后格式化为 SQL IN ('a', 'b', 'c') 条件片段。</summary>
    public static class SqlInFormatter
    {
        public static string Format(
            IEnumerable<string> values,
            bool skipNullOrEmpty = true,
            bool quoteAsString = true,
            bool unicodePrefix = false,
            int itemsPerLine = 8)
        {
            if (values == null) return "()";

            var seen = new HashSet<string>(StringComparer.Ordinal);
            var list = new List<string>();
            foreach (var v in values)
            {
                if (skipNullOrEmpty && string.IsNullOrEmpty(v)) continue;
                string key = v ?? string.Empty;
                if (seen.Add(key)) list.Add(v);
            }

            if (list.Count == 0) return "()";

            var sb = new StringBuilder();
            sb.Append('(');
            int perLine = itemsPerLine <= 0 ? int.MaxValue : itemsPerLine;
            bool multiLine = list.Count > perLine;
            if (multiLine) sb.AppendLine().Append("    ");

            for (int i = 0; i < list.Count; i++)
            {
                if (i > 0)
                {
                    sb.Append(", ");
                    if (multiLine && (i % perLine == 0))
                        sb.AppendLine().Append("    ");
                }

                string item = list[i];
                if (item == null)
                {
                    sb.Append("NULL");
                }
                else if (quoteAsString)
                {
                    if (unicodePrefix) sb.Append('N');
                    sb.Append('\'').Append(item.Replace("'", "''")).Append('\'');
                }
                else
                {
                    sb.Append(item);
                }
            }

            if (multiLine) sb.AppendLine();
            sb.Append(')');
            return sb.ToString();
        }
    }
}
