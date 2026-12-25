using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Xml.Linq;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 结构化文本转 Markdown（RFC 4180 CSV/TSV → GFM 表格；JSON/XML → 格式化代码块）。
    /// </summary>
    public static class TabularToMarkdownConverter
    {
        public const int DefaultMaxRows = 2000;

        public static ImportResult ConvertDelimitedFile(string path, char delimiter, int maxRows = DefaultMaxRows)
        {
            string kind = delimiter == '\t' ? "TSV" : "CSV";
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 " + kind + " 转换器"
            };

            try
            {
                string raw = TextLoader.ReadAllText(path);
                List<List<string>> allRows = ParseDelimited(raw, delimiter);
                if (allRows.Count == 0)
                {
                    result.Markdown = "# " + Path.GetFileNameWithoutExtension(path) + "\n\n_（空表格）_\n";
                    result.Success = true;
                    return result;
                }

                int truncated = 0;
                if (allRows.Count > maxRows)
                {
                    truncated = allRows.Count - maxRows;
                    allRows.RemoveRange(maxRows, truncated);
                    result.Warnings.Add(string.Format("已截断剩余 {0} 行", truncated));
                }

                int maxCols = 0;
                for (int r = 0; r < allRows.Count; r++)
                {
                    if (allRows[r].Count > maxCols) maxCols = allRows[r].Count;
                    for (int c = 0; c < allRows[r].Count; c++)
                        allRows[r][c] = XlsxToMarkdownConverter.EscapePipeCell(allRows[r][c]);
                }

                var sb = new StringBuilder(4096);
                sb.Append("# ").Append(Path.GetFileNameWithoutExtension(path)).Append("\n\n");
                sb.Append(DocxToMarkdownConverter.FormatPipeTable(allRows, Math.Min(maxCols, 64))).Append('\n');
                if (truncated > 0)
                    sb.Append("\n> 已截断剩余 ").Append(truncated).Append(" 行\n");

                result.Markdown = sb.ToString();
                result.Success = true;
                return result;
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 " + kind + " 失败：" + ex.Message);
            }
        }

        /// <summary>遵循 RFC 4180 解析带引号、逗号、转义双引号与单元格内换行的 CSV/TSV。</summary>
        public static List<List<string>> ParseDelimited(string text, char delimiter)
        {
            var rows = new List<List<string>>();
            if (string.IsNullOrEmpty(text)) return rows;

            var row = new List<string>();
            var field = new StringBuilder();
            bool inQuotes = false;
            int i = 0;

            while (i < text.Length)
            {
                char ch = text[i];
                if (inQuotes)
                {
                    if (ch == '"')
                    {
                        if (i + 1 < text.Length && text[i + 1] == '"')
                        {
                            field.Append('"');
                            i += 2;
                            continue;
                        }
                        inQuotes = false;
                        i++;
                        continue;
                    }
                    field.Append(ch);
                    i++;
                }
                else
                {
                    if (ch == '"' && field.Length == 0)
                    {
                        inQuotes = true;
                        i++;
                    }
                    else if (ch == delimiter)
                    {
                        row.Add(field.ToString());
                        field.Clear();
                        i++;
                    }
                    else if (ch == '\r' || ch == '\n')
                    {
                        row.Add(field.ToString());
                        field.Clear();
                        if (row.Count > 1 || row[0].Length > 0) rows.Add(row);
                        row = new List<string>();
                        if (ch == '\r' && i + 1 < text.Length && text[i + 1] == '\n') i += 2;
                        else i++;
                    }
                    else
                    {
                        field.Append(ch);
                        i++;
                    }
                }
            }

            if (field.Length > 0 || row.Count > 0)
            {
                row.Add(field.ToString());
                if (row.Count > 1 || row[0].Length > 0) rows.Add(row);
            }

            return rows;
        }

        public static ImportResult ConvertJsonFile(string path)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 JSON 转换器"
            };

            try
            {
                string raw = TextLoader.ReadAllText(path);
                string formatted = raw.Trim();
                try
                {
                    using (var doc = JsonDocument.Parse(raw))
                    {
                        formatted = JsonSerializer.Serialize(doc.RootElement, new JsonSerializerOptions
                        {
                            WriteIndented = true,
                            Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
                        });
                    }
                }
                catch (JsonException ex)
                {
                    result.Warnings.Add("JSON 语法不规范，已按原样输出：" + ex.Message);
                }

                string fence = formatted.Contains("```") ? "~~~~" : "```";
                var info = new FileInfo(path);
                var sb = new StringBuilder(formatted.Length + 256);
                sb.Append("# ").Append(Path.GetFileName(path)).Append("\n\n");
                sb.Append("> 来源文件：`").Append(Path.GetFileName(path)).Append("` · 大小：")
                  .Append(info.Length.ToString("N0")).Append(" 字节\n\n");
                sb.Append(fence).Append("json\n").Append(formatted).Append('\n').Append(fence).Append('\n');

                result.Markdown = sb.ToString();
                result.Success = true;
                return result;
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 JSON 失败：" + ex.Message);
            }
        }

        public static ImportResult ConvertXmlFile(string path)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 XML 转换器"
            };

            try
            {
                string raw = TextLoader.ReadAllText(path);
                string formatted = raw.Trim();
                try
                {
                    var doc = XDocument.Parse(raw);
                    formatted = doc.ToString();
                }
                catch (Exception ex)
                {
                    result.Warnings.Add("XML 格式化失败，已按原样输出：" + ex.Message);
                }

                string fence = formatted.Contains("```") ? "~~~~" : "```";
                var info = new FileInfo(path);
                var sb = new StringBuilder(formatted.Length + 256);
                sb.Append("# ").Append(Path.GetFileName(path)).Append("\n\n");
                sb.Append("> 来源文件：`").Append(Path.GetFileName(path)).Append("` · 大小：")
                  .Append(info.Length.ToString("N0")).Append(" 字节\n\n");
                sb.Append(fence).Append("xml\n").Append(formatted).Append('\n').Append(fence).Append('\n');

                result.Markdown = sb.ToString();
                result.Success = true;
                return result;
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 XML 失败：" + ex.Message);
            }
        }
    }
}
