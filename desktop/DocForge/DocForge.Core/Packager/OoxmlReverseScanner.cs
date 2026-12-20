using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using System.Xml;
using System.Xml.Linq;

namespace DocForge.Core.Packager
{
    /// <summary>OOXML 包内提取出的一个文本分片（对应 Word/Excel/PPT 内部 XML 部件）。</summary>
    public sealed class OoxmlTextPart
    {
        public string PartName { get; set; } = string.Empty;
        public string Text { get; set; } = string.Empty;
    }

    public sealed class OoxmlExtractResult
    {
        public List<OoxmlTextPart> Parts { get; set; } = new List<OoxmlTextPart>();
        public bool Truncated { get; set; }
        public List<string> Warnings { get; set; } = new List<string>();
    }

    /// <summary>
    /// OOXML（.docx / .xlsx / .pptx）反向文本抽取器（F-08）：
    /// 以只读 ZipArchive 解压内部 XML，按段落/行/单元格还原可读文本，供 S-01~S-05 规则引擎扫描
    /// 人工编写的 Word / Excel / PPT 交付物。不执行宏、不写回源文件、限制单部件与总字符数防解压炸弹。
    /// </summary>
    public sealed class OoxmlReverseScanner : IOoxmlReverseScanner
    {
        public const int DefaultMaxPartChars = 4_000_000;
        public const int DefaultMaxTotalChars = 32_000_000;

        public static readonly HashSet<string> SupportedExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm"
        };

        public IReadOnlyList<string> ExtractTextParts(Stream ooxmlStream)
        {
            var result = ExtractParts(ooxmlStream);
            return result.Parts.Select(p => p.Text).ToList();
        }

        public static OoxmlExtractResult ExtractFile(string path, int maxPartChars = DefaultMaxPartChars, int maxTotalChars = DefaultMaxTotalChars)
        {
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                return ExtractParts(fs, maxPartChars, maxTotalChars);
        }

        public static OoxmlExtractResult ExtractParts(Stream stream, int maxPartChars = DefaultMaxPartChars, int maxTotalChars = DefaultMaxTotalChars)
        {
            if (stream == null) throw new ArgumentNullException(nameof(stream));
            var result = new OoxmlExtractResult();
            if (maxPartChars <= 0) maxPartChars = DefaultMaxPartChars;
            if (maxTotalChars <= 0) maxTotalChars = DefaultMaxTotalChars;

            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read, leaveOpen: true))
            {
                int totalChars = 0;
                // 固定顺序遍历，保证同一文档扫描结果稳定
                var entries = zip.Entries
                    .Where(e => IsInterestingPart(e.FullName))
                    .OrderBy(e => PartSortKey(e.FullName))
                    .ThenBy(e => e.FullName, StringComparer.OrdinalIgnoreCase)
                    .ToList();

                foreach (var entry in entries)
                {
                    if (totalChars >= maxTotalChars)
                    {
                        result.Truncated = true;
                        break;
                    }

                    string xml;
                    try
                    {
                        using (var es = entry.Open())
                        using (var reader = new StreamReader(es, Encoding.UTF8, detectEncodingFromByteOrderMarks: true))
                        {
                            // XML 字符数限制：每字符最多 2 字节场景留足余量，避免超大部件占满内存
                            int cap = Math.Min(maxPartChars, maxTotalChars - totalChars) * 2 + 4096;
                            char[] buf = new char[Math.Min(cap, 65536)];
                            var sb = new StringBuilder();
                            while (sb.Length < cap)
                            {
                                int n = reader.Read(buf, 0, Math.Min(buf.Length, cap - sb.Length));
                                if (n <= 0) break;
                                sb.Append(buf, 0, n);
                            }
                            xml = sb.ToString();
                            // 读取长度达到 cap 说明可能还有后续内容被截断（按实际 cap 判断，而非固定上限）
                            if (sb.Length >= cap)
                            {
                                result.Truncated = true;
                                result.Warnings.Add("部件内容过大已截断：" + entry.FullName);
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        result.Warnings.Add($"无法读取部件 {entry.FullName}：{ex.Message}");
                        continue;
                    }

                    string text;
                    try
                    {
                        text = ExtractTextFromXml(entry.FullName, xml);
                    }
                    catch (Exception ex)
                    {
                        // 截断后的 XML 可能不完整：尝试补齐常见闭合标签后再解析，尽量保留该部件已读到的文本
                        string repaired = TryRepairTruncatedXml(entry.FullName, xml);
                        if (repaired != null)
                        {
                            try
                            {
                                text = ExtractTextFromXml(entry.FullName, repaired);
                            }
                            catch (Exception)
                            {
                                result.Warnings.Add($"无法解析部件 {entry.FullName}：{ex.Message}");
                                continue;
                            }
                        }
                        else
                        {
                            result.Warnings.Add($"无法解析部件 {entry.FullName}：{ex.Message}");
                            continue;
                        }
                    }

                    if (string.IsNullOrWhiteSpace(text)) continue;

                    if (text.Length > maxPartChars)
                    {
                        text = text.Substring(0, maxPartChars);
                        result.Truncated = true;
                        result.Warnings.Add("部件文本超过上限已截断：" + entry.FullName);
                    }
                    int remaining = maxTotalChars - totalChars;
                    if (text.Length > remaining)
                    {
                        text = text.Substring(0, remaining);
                        result.Truncated = true;
                        result.Warnings.Add("文档文本总量超过上限已截断：" + entry.FullName);
                    }
                    totalChars += text.Length;
                    result.Parts.Add(new OoxmlTextPart { PartName = entry.FullName, Text = text });
                    if (result.Truncated && totalChars >= maxTotalChars) break;
                }
            }

            return result;
        }

        private static string TryRepairTruncatedXml(string partName, string xml)
        {
            if (string.IsNullOrEmpty(xml)) return null;
            string lower = partName.ToLowerInvariant();
            string closing = lower.StartsWith("word/") || lower.StartsWith("ppt/")
                ? "</w:document>"
                : (lower.StartsWith("xl/") ? "</sst>" : null);
            // 直接补齐根节点闭合；对 Word/PPT 仅需文档根闭合，XML 读取器可容错丢弃不完整末尾节点
            string candidate = xml.TrimEnd();
            // 去掉悬空的未完成标签片段，避免 XML 解析失败
            int lastLt = candidate.LastIndexOf('<');
            if (lastLt >= 0 && candidate.IndexOf('>', lastLt) < 0)
                candidate = candidate.Substring(0, lastLt);
            if (lower.StartsWith("word/") || lower.StartsWith("ppt/"))
            {
                // 关闭可能未闭合的 <w:p>/<w:r>/<w:t> 等，再从根节点闭合
                candidate += "</w:t></w:r></w:p></w:body></w:document>";
                return candidate;
            }
            if (closing != null)
            {
                candidate += closing;
                return candidate;
            }
            return null;
        }

        private static bool IsInterestingPart(string fullName)
        {
            if (string.IsNullOrEmpty(fullName)) return false;
            string name = fullName.Replace('\\', '/');
            if (!name.EndsWith(".xml", StringComparison.OrdinalIgnoreCase)) return false;
            if (name.EndsWith(".rels", StringComparison.OrdinalIgnoreCase)) return false;

            string lower = name.ToLowerInvariant();
            if (lower.StartsWith("word/"))
            {
                string file = lower.Substring("word/".Length);
                return file == "document.xml"
                       || file.StartsWith("header") || file.StartsWith("footer")
                       || file.StartsWith("footnotes") || file.StartsWith("endnotes")
                       || file.StartsWith("comments")
                       || file == "glossary/document.xml";
            }
            if (lower.StartsWith("xl/"))
            {
                string file = lower.Substring("xl/".Length);
                return file == "sharedstrings.xml"
                       || file == "workbook.xml"
                       || (file.StartsWith("worksheets/sheet") && file.EndsWith(".xml"))
                       || (file.StartsWith("comments") && file.EndsWith(".xml"));
            }
            if (lower.StartsWith("ppt/"))
            {
                string file = lower.Substring("ppt/".Length);
                return (file.StartsWith("slides/slide") && file.EndsWith(".xml"))
                       || (file.StartsWith("notesslides/") && file.EndsWith(".xml"))
                       || (file.StartsWith("comments/") && file.EndsWith(".xml"));
            }
            return lower.StartsWith("docprops/") && lower.EndsWith(".xml");
        }

        private static int PartSortKey(string name)
        {
            // document.xml / sharedStrings.xml 优先，其余按名字；只用于稳定排序
            string lower = name.ToLowerInvariant();
            if (lower == "word/document.xml") return 0;
            if (lower == "xl/sharedstrings.xml") return 1;
            if (lower == "xl/workbook.xml") return 2;
            return 10;
        }

        private static string ExtractTextFromXml(string partName, string xml)
        {
            var settings = new XmlReaderSettings
            {
                DtdProcessing = DtdProcessing.Prohibit,
                XmlResolver = null,
                IgnoreComments = true,
                IgnoreProcessingInstructions = true,
                MaxCharactersFromEntities = 0,
                MaxCharactersInDocument = 64L * 1024 * 1024
            };

            XDocument doc;
            using (var sr = new StringReader(xml))
            using (var xr = XmlReader.Create(sr, settings))
            {
                doc = XDocument.Load(xr, LoadOptions.None);
            }

            string lower = partName.ToLowerInvariant();
            string root = doc.Root == null ? string.Empty : doc.Root.Name.LocalName;

            if (root == "sst" || lower == "xl/sharedstrings.xml")
                return ExtractSharedStrings(doc);
            if (lower.StartsWith("xl/worksheets/sheet"))
                return ExtractWorksheet(doc);
            if (lower.StartsWith("xl/comments"))
                return ExtractBySimpleTag(doc, "comment", "t");
            if (lower.StartsWith("word/"))
                return ExtractWordLike(doc);
            if (lower.StartsWith("ppt/"))
                return ExtractWordLike(doc);
            if (lower == "xl/workbook.xml" || root == "workbook")
                return ExtractWorkbook(doc);
            if (lower.StartsWith("docprops/"))
                return ExtractSimpleText(doc);

            return ExtractSimpleText(doc);
        }

        /// <summary>Word/PPT：按段落边界换行，收集 w:t / a:t 文本节点（不重复统计嵌套段落）。</summary>
        private static string ExtractWordLike(XDocument doc)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var el in doc.Root.Descendants())
            {
                string local = el.Name.LocalName;
                switch (local)
                {
                    case "p":
                        if (sb.Length > 0 && sb[sb.Length - 1] != '\n') sb.Append('\n');
                        break;
                    case "t":
                        sb.Append(el.Value);
                        break;
                    case "tab":
                        sb.Append('\t');
                        break;
                    case "br":
                    case "cr":
                        sb.Append('\n');
                        break;
                    case "delText":
                        sb.Append(el.Value);
                        break;
                }
            }
            return sb.ToString().Trim();
        }

        private static string ExtractSharedStrings(XDocument doc)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var si in doc.Root.Elements().Where(e => e.Name.LocalName == "si" || e.Name.LocalName == "text"))
            {
                var text = new StringBuilder();
                foreach (var t in si.Descendants().Where(e => e.Name.LocalName == "t"))
                    text.Append(t.Value);
                if (text.Length > 0) sb.Append(text).Append('\n');
            }
            return sb.ToString().Trim();
        }

        private static string ExtractWorksheet(XDocument doc)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var row in doc.Root.Descendants().Where(e => e.Name.LocalName == "row"))
            {
                var cells = new List<string>();
                foreach (var c in row.Elements().Where(e => e.Name.LocalName == "c"))
                {
                    string cellText = string.Empty;
                    var isNode = c.Elements().FirstOrDefault(e => e.Name.LocalName == "is");
                    if (isNode != null)
                    {
                        cellText = string.Concat(isNode.Descendants().Where(e => e.Name.LocalName == "t").Select(e => e.Value));
                    }
                    else
                    {
                        var v = c.Elements().FirstOrDefault(e => e.Name.LocalName == "v");
                        if (v != null) cellText = v.Value;
                        var f = c.Elements().FirstOrDefault(e => e.Name.LocalName == "f");
                        if (f != null && !string.IsNullOrEmpty(f.Value))
                            cellText = string.IsNullOrEmpty(cellText) ? "=" + f.Value : cellText + " =" + f.Value;
                    }
                    cells.Add(cellText.Replace('\r', ' ').Replace('\n', ' '));
                }
                if (cells.Any(x => !string.IsNullOrEmpty(x)))
                    sb.Append(string.Join("\t", cells)).Append('\n');
            }
            return sb.ToString().Trim();
        }

        private static string ExtractBySimpleTag(XDocument doc, string itemTag, string textTag)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var item in doc.Root.Descendants().Where(e => e.Name.LocalName == itemTag))
            {
                string text = string.Concat(item.Descendants().Where(e => e.Name.LocalName == textTag).Select(e => e.Value));
                if (text.Length > 0) sb.Append(text).Append('\n');
            }
            return sb.ToString().Trim();
        }

        /// <summary>Excel workbook.xml：工作表名与定义名称位于属性里，需单独提取。</summary>
        private static string ExtractWorkbook(XDocument doc)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var el in doc.Root.Descendants())
            {
                string local = el.Name.LocalName;
                if (local == "sheet")
                {
                    var name = el.Attribute("name");
                    if (name != null && !string.IsNullOrWhiteSpace(name.Value))
                        sb.Append(name.Value).Append('\n');
                }
                else if (local == "definedName")
                {
                    if (!string.IsNullOrWhiteSpace(el.Value))
                        sb.Append(el.Value).Append('\n');
                }
            }
            return sb.ToString().Trim();
        }

        private static string ExtractSimpleText(XDocument doc)
        {
            var sb = new StringBuilder();
            if (doc.Root == null) return string.Empty;
            foreach (var el in doc.Root.Descendants().Where(e => !e.HasElements))
            {
                string v = el.Value;
                if (!string.IsNullOrWhiteSpace(v)) sb.Append(v.Trim()).Append('\n');
            }
            return sb.ToString().Trim();
        }
    }
}
