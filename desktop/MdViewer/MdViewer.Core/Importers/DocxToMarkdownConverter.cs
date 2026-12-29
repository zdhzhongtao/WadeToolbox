using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Xml.Linq;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 纯 C# 零依赖 .docx → Markdown 转换器（ZipArchive + XDocument）。
    /// 支持标题（Heading1~6 / 标题 1~6 / outlineLvl）、加粗/斜体/删除线/代码、超链接、有序/无序列表与 GFM 表格。
    /// </summary>
    public static class DocxToMarkdownConverter
    {
        private static readonly XNamespace W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
        private static readonly XNamespace R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
        private static readonly XNamespace RelNs = "http://schemas.openxmlformats.org/package/2006/relationships";

        public static ImportResult ConvertFile(string path)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 DOCX 转换器"
            };

            try
            {
                using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (var zip = new ZipArchive(fs, ZipArchiveMode.Read))
                {
                    var docEntry = zip.GetEntry("word/document.xml");
                    if (docEntry == null)
                        return ImportResult.Fail(path, result.EngineName, "无效的 Word 文档：缺少 word/document.xml。");

                    var budget = new XmlSizeBudget();
                    var rels = LoadRelationships(zip.GetEntry("word/_rels/document.xml.rels"), budget);
                    var styles = LoadHeadingStyles(zip.GetEntry("word/styles.xml"), budget);
                    var numbering = LoadNumbering(zip.GetEntry("word/numbering.xml"), budget);

                    XDocument doc = XmlStreamHelper.LoadSafe(docEntry, budget: budget);

                    var body = doc.Root?.Element(W + "body");
                    if (body == null)
                        return ImportResult.Fail(path, result.EngineName, "无效的 Word 文档：缺少正文节点。");

                    var sb = new StringBuilder(4096);
                    var listCounters = new Dictionary<string, int>();
                    bool prevWasList = false;

                    foreach (XElement child in body.Elements())
                    {
                        if (child.Name == W + "p")
                        {
                            string line = RenderParagraph(child, styles, numbering, rels, listCounters, out bool isList);
                            if (line == null) continue;
                            if (sb.Length > 0)
                            {
                                sb.Append(isList && prevWasList ? "\n" : "\n\n");
                            }
                            sb.Append(line);
                            prevWasList = isList;
                            if (!isList) listCounters.Clear();
                        }
                        else if (child.Name == W + "tbl")
                        {
                            string tbl = RenderTable(child, rels);
                            if (!string.IsNullOrEmpty(tbl))
                            {
                                if (sb.Length > 0) sb.Append("\n\n");
                                sb.Append(tbl);
                            }
                            prevWasList = false;
                            listCounters.Clear();
                        }
                    }

                    result.Markdown = sb.ToString().Trim() + "\n";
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
                return ImportResult.Fail(path, result.EngineName, "无法解析 .docx 压缩包（文件可能损坏或并非标准 OOXML 格式）。");
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 DOCX 失败：" + ex.Message);
            }
        }

        private static Dictionary<string, string> LoadRelationships(ZipArchiveEntry entry, XmlSizeBudget budget)
        {
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            if (entry == null) return map;
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(entry, budget: budget);
                    foreach (var rel in doc.Descendants(RelNs + "Relationship"))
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

        private static Dictionary<string, int> LoadHeadingStyles(ZipArchiveEntry entry, XmlSizeBudget budget)
        {
            var map = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            if (entry == null) return map;
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(entry, budget: budget);
                    foreach (var style in doc.Descendants(W + "style"))
                    {
                        string styleId = (string)style.Attribute(W + "styleId");
                        if (string.IsNullOrEmpty(styleId)) continue;

                        string name = (string)style.Element(W + "name")?.Attribute(W + "val") ?? string.Empty;
                        int level = DetectHeadingLevelFromName(styleId);
                        if (level == 0) level = DetectHeadingLevelFromName(name);
                        if (level == 0)
                        {
                            var outline = style.Element(W + "pPr")?.Element(W + "outlineLvl");
                            if (outline != null && int.TryParse((string)outline.Attribute(W + "val"), out int lvl) && lvl >= 0 && lvl <= 5)
                                level = lvl + 1;
                        }
                        if (level >= 1 && level <= 6) map[styleId] = level;
                    }
                }
            }
            catch (FriendlyException) { throw; }
            catch (Exception) { }
            return map;
        }

        private static int DetectHeadingLevelFromName(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return 0;
            string s = raw.Trim();
            if (s.StartsWith("Heading", StringComparison.OrdinalIgnoreCase))
            {
                string rest = s.Substring(7).Trim();
                if (int.TryParse(rest, out int n) && n >= 1 && n <= 6) return n;
            }
            if (s.StartsWith("标题", StringComparison.Ordinal))
            {
                string rest = s.Substring(2).Trim();
                if (int.TryParse(rest, out int n) && n >= 1 && n <= 6) return n;
            }
            if (string.Equals(s, "Title", StringComparison.OrdinalIgnoreCase)) return 1;
            return 0;
        }

        private static Dictionary<string, Dictionary<int, bool>> LoadNumbering(ZipArchiveEntry entry, XmlSizeBudget budget)
        {
            // numId -> (ilvl -> isOrdered)
            var result = new Dictionary<string, Dictionary<int, bool>>(StringComparer.Ordinal);
            if (entry == null) return result;
            try
            {
                {
                    var doc = XmlStreamHelper.LoadSafe(entry, budget: budget);
                    var abstractMap = new Dictionary<string, Dictionary<int, bool>>(StringComparer.Ordinal);
                    foreach (var abs in doc.Descendants(W + "abstractNum"))
                    {
                        string absId = (string)abs.Attribute(W + "abstractNumId");
                        if (string.IsNullOrEmpty(absId)) continue;
                        var lvls = new Dictionary<int, bool>();
                        foreach (var lvl in abs.Elements(W + "lvl"))
                        {
                            if (!int.TryParse((string)lvl.Attribute(W + "ilvl"), out int ilvl)) continue;
                            string fmt = (string)lvl.Element(W + "numFmt")?.Attribute(W + "val") ?? "bullet";
                            bool ordered = !string.Equals(fmt, "bullet", StringComparison.OrdinalIgnoreCase)
                                && !string.Equals(fmt, "none", StringComparison.OrdinalIgnoreCase);
                            lvls[ilvl] = ordered;
                        }
                        abstractMap[absId] = lvls;
                    }

                    foreach (var num in doc.Descendants(W + "num"))
                    {
                        string numId = (string)num.Attribute(W + "numId");
                        string absId = (string)num.Element(W + "abstractNumId")?.Attribute(W + "val");
                        if (!string.IsNullOrEmpty(numId) && !string.IsNullOrEmpty(absId)
                            && abstractMap.TryGetValue(absId, out var lvls))
                        {
                            result[numId] = lvls;
                        }
                    }
                }
            }
            catch (FriendlyException) { throw; }
            catch (Exception) { }
            return result;
        }

        private static string RenderParagraph(
            XElement p,
            Dictionary<string, int> headingStyles,
            Dictionary<string, Dictionary<int, bool>> numbering,
            Dictionary<string, string> rels,
            Dictionary<string, int> listCounters,
            out bool isList)
        {
            isList = false;
            string content = RenderInlines(p, rels).Trim();
            if (content.Length == 0) return null;

            var pPr = p.Element(W + "pPr");
            int headingLevel = 0;
            if (pPr != null)
            {
                string styleId = (string)pPr.Element(W + "pStyle")?.Attribute(W + "val");
                if (!string.IsNullOrEmpty(styleId))
                {
                    if (!headingStyles.TryGetValue(styleId, out headingLevel))
                        headingLevel = DetectHeadingLevelFromName(styleId);
                }
                if (headingLevel == 0)
                {
                    var outline = pPr.Element(W + "outlineLvl");
                    if (outline != null && int.TryParse((string)outline.Attribute(W + "val"), out int lvl) && lvl >= 0 && lvl <= 5)
                        headingLevel = lvl + 1;
                }
            }

            if (headingLevel >= 1 && headingLevel <= 6)
            {
                string cleanHeading = content.Replace("\n", " ").Trim();
                return new string('#', headingLevel) + " " + cleanHeading;
            }

            var numPr = pPr?.Element(W + "numPr");
            if (numPr != null)
            {
                isList = true;
                int ilvl = 0;
                int.TryParse((string)numPr.Element(W + "ilvl")?.Attribute(W + "val"), out ilvl);
                if (ilvl < 0) ilvl = 0;
                if (ilvl > 6) ilvl = 6;
                string numId = (string)numPr.Element(W + "numId")?.Attribute(W + "val") ?? "0";
                bool ordered = false;
                if (numbering.TryGetValue(numId, out var lvls) && lvls.TryGetValue(ilvl, out bool ord))
                    ordered = ord;

                string indent = new string(' ', ilvl * 2);
                if (ordered)
                {
                    string key = numId + ":" + ilvl;
                    int next = listCounters.TryGetValue(key, out int cur) ? cur + 1 : 1;
                    listCounters[key] = next;
                    return indent + next + ". " + content;
                }
                return indent + "- " + content;
            }

            return content;
        }

        private static string RenderInlines(XElement container, Dictionary<string, string> rels)
        {
            var sb = new StringBuilder();
            foreach (XElement node in container.Elements())
            {
                if (node.Name == W + "r")
                {
                    sb.Append(RenderRun(node));
                }
                else if (node.Name == W + "hyperlink")
                {
                    string relId = (string)node.Attribute(R + "id");
                    string anchor = (string)node.Attribute(W + "anchor");
                    string inner = RenderInlines(node, rels).Trim();
                    if (inner.Length == 0) continue;

                    string url = null;
                    if (!string.IsNullOrEmpty(relId) && rels.TryGetValue(relId, out string target))
                        url = target;
                    else if (!string.IsNullOrEmpty(anchor))
                        url = "#" + anchor;

                    if (!string.IsNullOrEmpty(url))
                        sb.Append('[').Append(inner).Append("](").Append(url).Append(')');
                    else
                        sb.Append(inner);
                }
                else if (node.Name == W + "ins" || node.Name == W + "smartTag" || node.Name == W + "sdt")
                {
                    var sdtContent = node.Name == W + "sdt" ? node.Element(W + "sdtContent") : node;
                    if (sdtContent != null) sb.Append(RenderInlines(sdtContent, rels));
                }
            }
            return sb.ToString();
        }

        private static string RenderRun(XElement run)
        {
            var sb = new StringBuilder();
            foreach (XElement child in run.Elements())
            {
                if (child.Name == W + "t") sb.Append(child.Value);
                else if (child.Name == W + "tab") sb.Append("    ");
                else if (child.Name == W + "br" || child.Name == W + "cr") sb.Append('\n');
            }
            string text = sb.ToString();
            if (text.Length == 0) return string.Empty;

            var rPr = run.Element(W + "rPr");
            if (rPr == null) return text;

            bool bold = IsToggleOn(rPr.Element(W + "b"));
            bool italic = IsToggleOn(rPr.Element(W + "i"));
            bool strike = IsToggleOn(rPr.Element(W + "strike")) || IsToggleOn(rPr.Element(W + "dstrike"));
            bool isCode = IsMonospaceRun(rPr);

            if (string.IsNullOrWhiteSpace(text)) return text;

            string trimmed = text.Trim();
            int leadLen = text.IndexOf(trimmed, StringComparison.Ordinal);
            string lead = leadLen > 0 ? text.Substring(0, leadLen) : string.Empty;
            string trail = leadLen + trimmed.Length < text.Length ? text.Substring(leadLen + trimmed.Length) : string.Empty;

            if (isCode)
            {
                string fence = trimmed.Contains("`") ? "``" : "`";
                return lead + fence + trimmed + fence + trail;
            }

            string wrapped = trimmed;
            if (strike) wrapped = "~~" + wrapped + "~~";
            if (bold && italic) wrapped = "***" + wrapped + "***";
            else if (bold) wrapped = "**" + wrapped + "**";
            else if (italic) wrapped = "*" + wrapped + "*";

            return lead + wrapped + trail;
        }

        private static bool IsToggleOn(XElement el)
        {
            if (el == null) return false;
            string val = (string)el.Attribute(W + "val");
            if (string.IsNullOrEmpty(val)) return true;
            return !string.Equals(val, "0", StringComparison.OrdinalIgnoreCase)
                && !string.Equals(val, "false", StringComparison.OrdinalIgnoreCase)
                && !string.Equals(val, "none", StringComparison.OrdinalIgnoreCase);
        }

        private static bool IsMonospaceRun(XElement rPr)
        {
            var rFonts = rPr.Element(W + "rFonts");
            if (rFonts == null) return false;
            string font = ((string)rFonts.Attribute(W + "ascii") ?? (string)rFonts.Attribute(W + "hAnsi") ?? string.Empty).ToLowerInvariant();
            return font.Contains("consolas") || font.Contains("courier") || font.Contains("mono") || font.Contains("menlo");
        }

        private static string RenderTable(XElement tbl, Dictionary<string, string> rels)
        {
            var rows = new List<List<string>>();
            int maxCols = 0;

            foreach (XElement tr in tbl.Elements(W + "tr"))
            {
                var cells = new List<string>();
                foreach (XElement tc in tr.Elements(W + "tc"))
                {
                    var parts = new List<string>();
                    foreach (XElement p in tc.Elements(W + "p"))
                    {
                        string t = RenderInlines(p, rels).Trim();
                        if (t.Length > 0) parts.Add(t);
                    }
                    string cellText = string.Join("<br>", parts)
                        .Replace("\r\n", "<br>")
                        .Replace("\n", "<br>")
                        .Replace("|", "\\|");
                    cells.Add(cellText);
                }
                if (cells.Count > 0)
                {
                    if (cells.Count > maxCols) maxCols = cells.Count;
                    rows.Add(cells);
                }
            }

            if (rows.Count == 0 || maxCols == 0) return string.Empty;
            return FormatPipeTable(rows, maxCols);
        }

        internal static string FormatPipeTable(List<List<string>> rows, int colCount)
        {
            var sb = new StringBuilder(rows.Count * colCount * 16);
            for (int r = 0; r < rows.Count; r++)
            {
                sb.Append('|');
                for (int c = 0; c < colCount; c++)
                {
                    string val = c < rows[r].Count ? (rows[r][c] ?? string.Empty) : string.Empty;
                    sb.Append(' ').Append(val).Append(" |");
                }
                sb.Append('\n');
                if (r == 0)
                {
                    sb.Append('|');
                    for (int c = 0; c < colCount; c++) sb.Append(" --- |");
                    sb.Append('\n');
                }
            }
            return sb.ToString().TrimEnd();
        }
    }
}
