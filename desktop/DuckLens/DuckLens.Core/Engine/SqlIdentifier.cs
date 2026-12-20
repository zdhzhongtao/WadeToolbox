using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace DuckLens.Core.Engine
{
    /// <summary>DuckDB 标识符与字面量安全转义工具。</summary>
    public static class SqlIdentifier
    {
        private static readonly Regex SafeBareName = new Regex("^[A-Za-z_][A-Za-z0-9_]*$", RegexOptions.Compiled);

        /// <summary>双引号包裹表名 / 列名（内部双引号翻倍）。</summary>
        public static string Quote(string identifier)
        {
            string name = identifier ?? string.Empty;
            return "\"" + name.Replace("\"", "\"\"") + "\"";
        }

        /// <summary>仅在必要时加双引号（用于生成的 SQL 模板保持简洁可读）。</summary>
        public static string QuoteIfNeeded(string identifier)
        {
            string name = identifier ?? string.Empty;
            if (SafeBareName.IsMatch(name) && !IsCommonKeyword(name))
                return name;
            return Quote(name);
        }

        /// <summary>单引号字符串字面量转义。</summary>
        public static string QuoteLiteral(string value)
        {
            string text = value ?? string.Empty;
            return "'" + text.Replace("'", "''") + "'";
        }

        /// <summary>将 Windows 文件路径标准化为正斜杠并转义为 SQL 字面量。</summary>
        public static string QuoteFilePath(string path)
        {
            string normalized = (path ?? string.Empty).Replace('\\', '/');
            return QuoteLiteral(normalized);
        }

        /// <summary>是否为合法的短表别名。</summary>
        public static bool IsSafeAlias(string alias)
        {
            return !string.IsNullOrWhiteSpace(alias) && SafeBareName.IsMatch(alias);
        }

        /// <summary>对查询结果或表头中的空名/重名列进行去重，避免 DataGrid 或导出冲突。</summary>
        public static List<string> DeduplicateColumnNames(IList<string> rawNames, string fallbackPrefix = "列")
        {
            var result = new List<string>(rawNames == null ? 0 : rawNames.Count);
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (rawNames == null) return result;

            for (int i = 0; i < rawNames.Count; i++)
            {
                string cleaned = CleanHeader(rawNames[i]);
                if (cleaned.Length == 0) cleaned = fallbackPrefix + (i + 1);

                string candidate = cleaned;
                int suffix = 1;
                while (!used.Add(candidate))
                {
                    candidate = cleaned + "_" + suffix++;
                }
                result.Add(candidate);
            }
            return result;
        }

        private static string CleanHeader(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return string.Empty;
            string s = raw.Trim('\uFEFF', ' ', '\t', '\r', '\n');
            if (s.IndexOf('\r') >= 0 || s.IndexOf('\n') >= 0)
                s = s.Replace("\r\n", " ").Replace('\r', ' ').Replace('\n', ' ').Trim();
            return s;
        }

        private static readonly HashSet<string> CommonKeywords = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "SELECT", "FROM", "WHERE", "GROUP", "ORDER", "BY", "HAVING", "LIMIT", "OFFSET",
            "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "FULL", "CROSS", "ON", "AS", "AND", "OR",
            "NOT", "NULL", "TRUE", "FALSE", "TABLE", "VIEW", "INDEX", "COLUMN", "VALUES", "SET",
            "USER", "KEY", "DEFAULT", "DESC", "ASC", "CASE", "WHEN", "THEN", "ELSE", "END",
            "UNION", "ALL", "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX", "CAST", "IN", "IS",
            "DATE", "TIME", "TIMESTAMP", "TYPE", "NAME", "STATUS", "VALUE", "ROW", "ROWS",
            // 补充 DuckDB 常见保留字，避免模板生成的列名（如 range/filter/window）解析报错
            "RANGE", "PIVOT", "UNPIVOT", "FILTER", "OVER", "WINDOW", "PARTITION", "QUALIFY",
            "EXCLUDE", "REPLACE", "TEMP", "TEMPORARY", "RETURNING", "SAMPLE", "SHOW", "DESCRIBE",
            "SUMMARIZE", "EXPLAIN", "QUALIFY", "USING", "NATURAL", "LATERAL", "POSITION",
            "PRECEDING", "FOLLOWING", "UNBOUNDED", "CURRENT", "GROUPS", "ANTI", "SEMI", "ASOF",
            "ATTACH", "DETACH", "COPY", "EXPORT", "IMPORT", "INSTALL", "LOAD", "PRAGMA", "CALL"
        };

        private static bool IsCommonKeyword(string word) => CommonKeywords.Contains(word);
    }
}
