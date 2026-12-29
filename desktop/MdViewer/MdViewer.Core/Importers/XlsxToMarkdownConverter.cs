using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Xml.Linq;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 纯 C# 零依赖 .xlsx → Markdown 转换器（ZipArchive + XDocument）。
    /// 支持多工作表、sharedStrings、稀疏列字母坐标解码与单表行数上限截断提示。
    /// </summary>
    public static class XlsxToMarkdownConverter
    {
        public const int DefaultMaxRowsPerSheet = 2000;

        private static readonly XNamespace MainNs = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
        private static readonly XNamespace RelAttrNs = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
        private static readonly XNamespace PkgRelNs = "http://schemas.openxmlformats.org/package/2006/relationships";

        public static ImportResult ConvertFile(string path, int maxRowsPerSheet = DefaultMaxRowsPerSheet)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 XLSX 转换器"
            };

            try
            {
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var zip = new ZipArchive(fs, ZipArchiveMode.Read))
                {
                    var wbEntry = zip.GetEntry("xl/workbook.xml");
                    if (wbEntry == null)
                        return ImportResult.Fail(path, result.EngineName, "无效的 Excel 文件：缺少 xl/workbook.xml。");

                    var budget = new XmlSizeBudget();
                    var sharedStrings = LoadSharedStrings(zip.GetEntry("xl/sharedStrings.xml"), budget);
                    var rels = LoadRels(zip.GetEntry("xl/_rels/workbook.xml.rels"), budget);

                    XDocument wbDoc = XmlStreamHelper.LoadSafe(wbEntry, budget: budget);

                    var sb = new StringBuilder(4096);
                    sb.Append("# ").Append(Path.GetFileNameWithoutExtension(path)).Append("\n\n");

                    int sheetIndex = 0;
                    foreach (XElement sheet in wbDoc.Descendants(MainNs + "sheet"))
                    {
                        sheetIndex++;
                        string name = (string)sheet.Attribute("name") ?? ("Sheet" + sheetIndex);
                        string relId = (string)sheet.Attribute(RelAttrNs + "id");
                        string target = (!string.IsNullOrEmpty(relId) && rels.TryGetValue(relId, out string t))
                            ? t
                            : ("worksheets/sheet" + sheetIndex + ".xml");

                        string entryPath = target.TrimStart('/').Replace('\\', '/');
                        if (!entryPath.StartsWith("xl/", StringComparison.OrdinalIgnoreCase))
                            entryPath = "xl/" + entryPath;

                        var sheetEntry = zip.GetEntry(entryPath);
                        if (sheetEntry == null) continue;

                        sb.Append("## ").Append(name).Append("\n\n");
                        string sheetMd = RenderSheet(sheetEntry, sharedStrings, maxRowsPerSheet, out int truncatedRows, budget);
                        if (string.IsNullOrEmpty(sheetMd))
                        {
                            sb.Append("_（空工作表）_\n\n");
                        }
                        else
                        {
                            sb.Append(sheetMd).Append("\n\n");
                            if (truncatedRows > 0)
                            {
                                string note = string.Format("工作表「{0}」已截断剩余 {1} 行", name, truncatedRows);
                                result.Warnings.Add(note);
                                sb.Append("> 已截断剩余 ").Append(truncatedRows).Append(" 行\n\n");
                            }
                        }
                    }

                    result.Markdown = sb.ToString().TrimEnd() + "\n";
                    result.Success = true;
                    return result;
                }
            }
            catch (FriendlyException ex)
            {
                return ImportResult.Fail(path, result.EngineName, ex.Message);
            }
            catch (InvalidDataException)
            {
                return ImportResult.Fail(path, result.EngineName, "无法解析 .xlsx 压缩包（文件可能损坏或并非标准 OOXML 格式）。");
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 XLSX 失败：" + ex.Message);
            }
        }

        private static List<string> LoadSharedStrings(ZipArchiveEntry entry, XmlSizeBudget budget)
        {
            var list = new List<string>();
            if (entry == null) return list;
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(entry, budget: budget);
                    foreach (XElement si in doc.Descendants(MainNs + "si"))
                    {
                        var sb = new StringBuilder();
                        foreach (XElement t in si.Descendants(MainNs + "t"))
                            sb.Append(t.Value);
                        list.Add(sb.ToString());
                    }
                }
            }
            catch (FriendlyException) { throw; }
            catch (Exception) { }
            return list;
        }

        private static Dictionary<string, string> LoadRels(ZipArchiveEntry entry, XmlSizeBudget budget)
        {
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            if (entry == null) return map;
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(entry, budget: budget);
                    foreach (XElement rel in doc.Descendants(PkgRelNs + "Relationship"))
                    {
                        string id = (string)rel.Attribute("Id");
                        string target = (string)rel.Attribute("Target");
                        if (!string.IsNullOrEmpty(id) && !string.IsNullOrEmpty(target))
                            map[id] = target;
                    }
                }
            }
            catch (FriendlyException) { throw; }
            catch (Exception) { }
            return map;
        }

        private static string RenderSheet(
            ZipArchiveEntry entry,
            List<string> sharedStrings,
            int maxRows,
            out int truncatedRows,
            XmlSizeBudget budget)
        {
            truncatedRows = 0;
            XDocument doc = XmlStreamHelper.LoadSafe(entry, budget: budget);

            var rows = new List<List<string>>();
            int maxCols = 0;
            int totalDataRows = 0;

            foreach (XElement rowEl in doc.Descendants(MainNs + "row"))
            {
                totalDataRows++;
                if (rows.Count >= maxRows)
                {
                    truncatedRows++;
                    continue;
                }

                var rowCells = new List<string>();
                int nextCol = 0;

                foreach (XElement cell in rowEl.Elements(MainNs + "c"))
                {
                    string cellRef = (string)cell.Attribute("r");
                    int colIdx = !string.IsNullOrEmpty(cellRef) ? DecodeColumnIndex(cellRef) : nextCol;
                    if (colIdx < 0) colIdx = nextCol;

                    while (rowCells.Count < colIdx) rowCells.Add(string.Empty);

                    string value = ReadCellValue(cell, sharedStrings);
                    string escaped = EscapePipeCell(value);
                    if (colIdx < rowCells.Count) rowCells[colIdx] = escaped;
                    else rowCells.Add(escaped);

                    nextCol = colIdx + 1;
                }

                // 去掉整行空白
                bool anyNonEmpty = false;
                for (int i = 0; i < rowCells.Count; i++)
                {
                    if (!string.IsNullOrWhiteSpace(rowCells[i])) { anyNonEmpty = true; break; }
                }
                if (!anyNonEmpty) continue;

                if (rowCells.Count > maxCols) maxCols = rowCells.Count;
                rows.Add(rowCells);
            }

            if (rows.Count == 0 || maxCols == 0) return string.Empty;
            if (maxCols > 64) maxCols = 64; // 防异常宽表爆炸
            return DocxToMarkdownConverter.FormatPipeTable(rows, maxCols);
        }

        private static string ReadCellValue(XElement cell, List<string> sharedStrings)
        {
            string type = (string)cell.Attribute("t") ?? string.Empty;
            if (type == "inlineStr")
            {
                var sb = new StringBuilder();
                foreach (var t in cell.Descendants(MainNs + "t")) sb.Append(t.Value);
                return sb.ToString();
            }

            string raw = cell.Element(MainNs + "v")?.Value ?? string.Empty;
            if (type == "s")
            {
                if (int.TryParse(raw, out int idx) && idx >= 0 && idx < sharedStrings.Count)
                    return sharedStrings[idx];
                return string.Empty;
            }
            if (type == "b") return raw == "1" ? "TRUE" : "FALSE";
            return raw;
        }

        internal static int DecodeColumnIndex(string cellRef)
        {
            int col = 0;
            bool seenLetter = false;
            for (int i = 0; i < cellRef.Length; i++)
            {
                char ch = cellRef[i];
                if (ch >= 'A' && ch <= 'Z')
                {
                    col = col * 26 + (ch - 'A' + 1);
                    seenLetter = true;
                }
                else if (ch >= 'a' && ch <= 'z')
                {
                    col = col * 26 + (ch - 'a' + 1);
                    seenLetter = true;
                }
                else break;
            }
            return seenLetter ? col - 1 : -1;
        }

        internal static string EscapePipeCell(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return string.Empty;
            return raw.Replace("\r\n", "<br>")
                      .Replace("\r", "<br>")
                      .Replace("\n", "<br>")
                      .Replace("|", "\\|")
                      .Trim();
        }
    }
}
