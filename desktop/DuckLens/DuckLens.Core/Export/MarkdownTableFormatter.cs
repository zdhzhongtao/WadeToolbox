using System;
using System.Collections.Generic;
using System.Text;

namespace DuckLens.Core.Export
{
    /// <summary>将查询结果格式化为可直接贴入 Obsidian / MdViewer 的 Markdown 表格。</summary>
    public static class MarkdownTableFormatter
    {
        public static string Format(IList<string> headers, IEnumerable<string[]> rows, int maxRows = 500)
        {
            if (headers == null || headers.Count == 0) return string.Empty;

            var sb = new StringBuilder();
            sb.Append('|');
            for (int c = 0; c < headers.Count; c++)
                sb.Append(' ').Append(EscapeCell(headers[c])).Append(" |");
            sb.AppendLine();

            sb.Append('|');
            for (int c = 0; c < headers.Count; c++)
                sb.Append(" --- |");
            sb.AppendLine();

            int count = 0;
            if (rows != null)
            {
                foreach (var row in rows)
                {
                    if (maxRows > 0 && count >= maxRows) break;
                    sb.Append('|');
                    for (int c = 0; c < headers.Count; c++)
                    {
                        string val = (row != null && c < row.Length) ? row[c] : string.Empty;
                        sb.Append(' ').Append(EscapeCell(val ?? string.Empty)).Append(" |");
                    }
                    sb.AppendLine();
                    count++;
                }
            }

            return sb.ToString();
        }

        private static string EscapeCell(string text)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            return text.Replace("\r\n", "<br>")
                       .Replace("\n", "<br>")
                       .Replace("\r", "<br>")
                       .Replace("|", "\\|");
        }
    }
}
