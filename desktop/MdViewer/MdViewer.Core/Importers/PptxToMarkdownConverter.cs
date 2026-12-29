using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Xml.Linq;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 纯 C# 零依赖 .pptx → Markdown 转换器（ZipArchive + XDocument）。
    /// 按页号排序提取幻灯片标题、文本要点、表格与演讲者备注。
    /// </summary>
    public static class PptxToMarkdownConverter
    {
        private static readonly XNamespace A = "http://schemas.openxmlformats.org/drawingml/2006/main";
        private static readonly XNamespace P = "http://schemas.openxmlformats.org/presentationml/2006/main";
        private static readonly Regex SlideNumberRegex = new Regex(@"^ppt/slides/slide(\d+)\.xml$", RegexOptions.IgnoreCase | RegexOptions.Compiled);

        public static ImportResult ConvertFile(string path)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 PPTX 转换器"
            };

            try
            {
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var zip = new ZipArchive(fs, ZipArchiveMode.Read))
                {
                    var slides = new List<Tuple<int, ZipArchiveEntry>>();
                    foreach (var entry in zip.Entries)
                    {
                        var m = SlideNumberRegex.Match(entry.FullName.Replace('\\', '/'));
                        if (m.Success && int.TryParse(m.Groups[1].Value, out int num))
                            slides.Add(Tuple.Create(num, entry));
                    }

                    if (slides.Count == 0)
                        return ImportResult.Fail(path, result.EngineName, "无效的 PowerPoint 文件：未找到 ppt/slides/slide*.xml。");

                    slides.Sort((a, b) => a.Item1.CompareTo(b.Item1));

                    var budget = new XmlSizeBudget();
                    var sb = new StringBuilder(4096);
                    sb.Append("# ").Append(Path.GetFileNameWithoutExtension(path)).Append("\n\n");

                    for (int i = 0; i < slides.Count; i++)
                    {
                        int slideNum = slides[i].Item1;
                        var entry = slides[i].Item2;

                        XDocument doc = XmlStreamHelper.LoadSafe(entry, budget: budget);

                        var paragraphs = new List<string>();
                        foreach (XElement sp in doc.Descendants(P + "sp"))
                        {
                            foreach (XElement p in sp.Descendants(A + "p"))
                            {
                                string text = string.Concat(p.Descendants(A + "t").Select(t => t.Value)).Trim();
                                if (text.Length > 0) paragraphs.Add(text);
                            }
                        }

                        string title = paragraphs.Count > 0 ? paragraphs[0] : string.Empty;
                        sb.Append("## 第 ").Append(i + 1).Append(" 页");
                        if (!string.IsNullOrWhiteSpace(title))
                            sb.Append("：").Append(title.Replace("\n", " "));
                        sb.Append("\n\n");

                        for (int k = 1; k < paragraphs.Count; k++)
                        {
                            sb.Append("- ").Append(paragraphs[k].Replace("\n", " ")).Append('\n');
                        }
                        if (paragraphs.Count > 1) sb.Append('\n');

                        // 提取幻灯片中的表格
                        foreach (XElement tbl in doc.Descendants(A + "tbl"))
                        {
                            string tblMd = RenderDrawingTable(tbl);
                            if (!string.IsNullOrEmpty(tblMd))
                                sb.Append(tblMd).Append("\n\n");
                        }

                        // 提取对应的演讲者备注
                        var notesEntry = zip.GetEntry("ppt/notesSlides/notesSlide" + slideNum + ".xml");
                        if (notesEntry != null)
                        {
                            string notes = ExtractNotesText(notesEntry, budget);
                            if (!string.IsNullOrWhiteSpace(notes))
                            {
                                sb.Append("> **演讲者备注**：");
                                sb.Append(notes.Replace("\n", "\n> ")).Append("\n\n");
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
                return ImportResult.Fail(path, result.EngineName, "无法解析 .pptx 压缩包（文件可能损坏或并非标准 OOXML 格式）。");
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 PPTX 失败：" + ex.Message);
            }
        }

        private static string RenderDrawingTable(XElement tbl)
        {
            var rows = new List<List<string>>();
            int maxCols = 0;

            foreach (XElement tr in tbl.Elements(A + "tr"))
            {
                var cells = new List<string>();
                foreach (XElement tc in tr.Elements(A + "tc"))
                {
                    var parts = new List<string>();
                    foreach (XElement p in tc.Descendants(A + "p"))
                    {
                        string t = string.Concat(p.Descendants(A + "t").Select(x => x.Value)).Trim();
                        if (t.Length > 0) parts.Add(t);
                    }
                    cells.Add(XlsxToMarkdownConverter.EscapePipeCell(string.Join("\n", parts)));
                }
                if (cells.Count > 0)
                {
                    if (cells.Count > maxCols) maxCols = cells.Count;
                    rows.Add(cells);
                }
            }

            if (rows.Count == 0 || maxCols == 0) return string.Empty;
            return DocxToMarkdownConverter.FormatPipeTable(rows, maxCols);
        }

        private static string ExtractNotesText(ZipArchiveEntry notesEntry, XmlSizeBudget budget)
        {
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(notesEntry, budget: budget);
                    var lines = new List<string>();
                    foreach (XElement p in doc.Descendants(A + "p"))
                    {
                        string text = string.Concat(p.Descendants(A + "t").Select(t => t.Value)).Trim();
                        // 过滤纯页码占位符
                        if (text.Length == 0 || int.TryParse(text, out _)) continue;
                        lines.Add(text);
                    }
                    return string.Join("\n", lines);
                }
            }
            catch (FriendlyException)
            {
                throw;
            }
            catch (Exception)
            {
                return string.Empty;
            }
        }
    }
}
