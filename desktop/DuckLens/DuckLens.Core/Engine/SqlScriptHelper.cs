using System;
using System.Collections.Generic;
using System.Text;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 轻量 SQL 语句拆分与分类（正确跳过单/双引号字符串与 -- / /* */ 注释）。
    /// </summary>
    public static class SqlScriptHelper
    {
        public static List<string> SplitStatements(string sql)
        {
            var statements = new List<string>();
            if (string.IsNullOrWhiteSpace(sql)) return statements;

            var sb = new StringBuilder();
            bool inSingle = false;
            bool inDouble = false;
            bool inLineComment = false;
            int blockCommentDepth = 0;
            string dollarTag = null; // 非 null 表示处于 $tag$ ... $tag$ 字符串内

            for (int i = 0; i < sql.Length; i++)
            {
                char ch = sql[i];
                char next = i + 1 < sql.Length ? sql[i + 1] : '\0';

                if (inLineComment)
                {
                    sb.Append(ch);
                    if (ch == '\n') inLineComment = false;
                    continue;
                }
                if (blockCommentDepth > 0)
                {
                    sb.Append(ch);
                    if (ch == '/' && next == '*') { sb.Append(next); i++; blockCommentDepth++; }
                    else if (ch == '*' && next == '/') { sb.Append(next); i++; blockCommentDepth--; }
                    continue;
                }
                if (dollarTag != null)
                {
                    if (ch == '$' && string.CompareOrdinal(sql, i, dollarTag, 0, dollarTag.Length) == 0)
                    {
                        sb.Append(dollarTag);
                        i += dollarTag.Length - 1;
                        dollarTag = null;
                    }
                    else
                    {
                        sb.Append(ch);
                    }
                    continue;
                }
                if (inSingle)
                {
                    sb.Append(ch);
                    if (ch == '\'')
                    {
                        if (next == '\'') { sb.Append(next); i++; }
                        else inSingle = false;
                    }
                    continue;
                }
                if (inDouble)
                {
                    sb.Append(ch);
                    if (ch == '"')
                    {
                        if (next == '"') { sb.Append(next); i++; }
                        else inDouble = false;
                    }
                    continue;
                }

                if (ch == '-' && next == '-')
                {
                    sb.Append(ch).Append(next);
                    i++;
                    inLineComment = true;
                    continue;
                }
                if (ch == '/' && next == '*')
                {
                    sb.Append(ch).Append(next);
                    i++;
                    blockCommentDepth = 1;
                    continue;
                }
                if (ch == '\'')
                {
                    inSingle = true;
                    sb.Append(ch);
                    continue;
                }
                if (ch == '"')
                {
                    inDouble = true;
                    sb.Append(ch);
                    continue;
                }
                if (ch == '$')
                {
                    string tag = TryReadDollarTag(sql, i);
                    if (tag != null)
                    {
                        dollarTag = tag;
                        sb.Append(tag);
                        i += tag.Length - 1;
                        continue;
                    }
                }
                if (ch == ';')
                {
                    string stmt = sb.ToString().Trim();
                    if (HasExecutableSql(stmt)) statements.Add(stmt);
                    sb.Clear();
                    continue;
                }
                sb.Append(ch);
            }

            string tail = sb.ToString().Trim();
            if (HasExecutableSql(tail)) statements.Add(tail);
            return statements;
        }

        /// <summary>在 $ 处尝试读取 $tag$ 形式的 dollar-quoted 定界符（tag 可为空或标识符）。</summary>
        private static string TryReadDollarTag(string sql, int pos)
        {
            int i = pos + 1;
            while (i < sql.Length && (char.IsLetterOrDigit(sql[i]) || sql[i] == '_'))
            {
                if (i == pos + 1 && char.IsDigit(sql[i])) return null; // $1 占位符不是 dollar quote
                i++;
            }
            if (i < sql.Length && sql[i] == '$') return sql.Substring(pos, i - pos + 1);
            return null;
        }

        public static string StripLeadingComments(string sql)
        {
            if (string.IsNullOrEmpty(sql)) return string.Empty;
            int i = 0;
            int len = sql.Length;
            while (i < len)
            {
                char ch = sql[i];
                if (char.IsWhiteSpace(ch)) { i++; continue; }
                if (ch == '-' && i + 1 < len && sql[i + 1] == '-')
                {
                    i += 2;
                    while (i < len && sql[i] != '\n') i++;
                    continue;
                }
                if (ch == '/' && i + 1 < len && sql[i + 1] == '*')
                {
                    i += 2;
                    int depth = 1;
                    while (i < len && depth > 0)
                    {
                        if (i + 1 < len && sql[i] == '/' && sql[i + 1] == '*') { depth++; i += 2; }
                        else if (i + 1 < len && sql[i] == '*' && sql[i + 1] == '/') { depth--; i += 2; }
                        else i++;
                    }
                    continue;
                }
                break;
            }
            return i < len ? sql.Substring(i) : string.Empty;
        }

        public static bool HasExecutableSql(string sql)
        {
            return !string.IsNullOrWhiteSpace(StripLeadingComments(sql));
        }

        /// <summary>判断是否返回结果集（适合做分页与流式导出）。</summary>
        public static bool IsResultSetQuery(string sql)
        {
            string head = StripLeadingComments(sql);
            if (head.Length == 0) return false;
            if (head[0] == '(') return true; // (SELECT ...) UNION ... 等括号起始查询

            string kw = ReadLeadingKeyword(head);
            if (kw == "WITH")
            {
                // WITH 开头可能是 SELECT 查询，也可能是 WITH ... INSERT/UPDATE/DELETE 写语句；
                // 只有顶层出现写语句主关键字时才不算结果集；带 RETURNING 的写语句仍返回结果集
                if (HasTopLevelKeyword(head, "INSERT") || HasTopLevelKeyword(head, "UPDATE")
                    || HasTopLevelKeyword(head, "DELETE") || HasTopLevelKeyword(head, "MERGE"))
                    return HasTopLevelKeyword(head, "RETURNING");
                return true;
            }
            if (kw == "INSERT" || kw == "UPDATE" || kw == "DELETE" || kw == "MERGE")
                return HasTopLevelKeyword(head, "RETURNING");
            switch (kw)
            {
                case "SELECT":
                case "WITH":
                case "FROM":
                case "VALUES":
                case "DESCRIBE":
                case "DESC":
                case "SUMMARIZE":
                case "SHOW":
                case "PRAGMA":
                case "EXPLAIN":
                case "TABLE":
                case "PIVOT":
                case "UNPIVOT":
                    return true;
                default:
                    return false;
            }
        }

        /// <summary>判断是否适合直接包裹成子查询分页 (SELECT COUNT(*) FROM (sql))。</summary>
        public static bool CanWrapAsSubquery(string sql)
        {
            string head = StripLeadingComments(sql);
            if (head.Length == 0) return false;
            if (head[0] == '(') return true;

            string kw = ReadLeadingKeyword(head);
            return kw == "SELECT" || kw == "WITH" || kw == "FROM" || kw == "VALUES"
                   || kw == "TABLE" || kw == "PIVOT" || kw == "UNPIVOT";
        }

        /// <summary>在顶层（括号外、字符串外）是否出现指定关键字。</summary>
        private static bool HasTopLevelKeyword(string sql, string keyword)
        {
            int depth = 0;
            bool inSingle = false, inDouble = false;
            for (int i = 0; i < sql.Length; i++)
            {
                char ch = sql[i];
                if (inSingle) { if (ch == '\'') { if (i + 1 < sql.Length && sql[i + 1] == '\'') i++; else inSingle = false; } continue; }
                if (inDouble) { if (ch == '"') { if (i + 1 < sql.Length && sql[i + 1] == '"') i++; else inDouble = false; } continue; }
                if (ch == '\'') { inSingle = true; continue; }
                if (ch == '"') { inDouble = true; continue; }
                if (ch == '(') { depth++; continue; }
                if (ch == ')') { depth = Math.Max(0, depth - 1); continue; }
                if (depth > 0) continue;
                if ((ch == '-' && i + 1 < sql.Length && sql[i + 1] == '-') || (ch == '/' && i + 1 < sql.Length && sql[i + 1] == '*'))
                {
                    // 跳过注释
                    int saved = i;
                    if (ch == '-') { i += 2; while (i < sql.Length && sql[i] != '\n') i++; }
                    else { i += 2; int d = 1; while (i < sql.Length && d > 0) { if (i + 1 < sql.Length && sql[i] == '/' && sql[i + 1] == '*') { d++; i += 2; } else if (i + 1 < sql.Length && sql[i] == '*' && sql[i + 1] == '/') { d--; i += 2; } else i++; } i--; }
                    if (saved < 0) return false;
                    continue;
                }
                if (char.IsLetter(ch) || ch == '_')
                {
                    int start = i;
                    while (i < sql.Length && (char.IsLetterOrDigit(sql[i]) || sql[i] == '_')) i++;
                    string word = sql.Substring(start, i - start);
                    if (string.Equals(word, keyword, StringComparison.OrdinalIgnoreCase)) return true;
                    i--;
                }
            }
            return false;
        }

        private static string ReadLeadingKeyword(string head)
        {
            int end = 0;
            while (end < head.Length && (char.IsLetter(head[end]) || head[end] == '_')) end++;
            return head.Substring(0, end).ToUpperInvariant();
        }
    }
}
