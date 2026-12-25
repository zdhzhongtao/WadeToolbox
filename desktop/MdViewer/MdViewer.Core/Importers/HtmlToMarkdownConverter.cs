using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace MdViewer.Core.Importers
{
    /// <summary>
    /// 轻量离线 HTML → Markdown 清洗转换器：
    /// 1) 用于 .html/.htm 文档拖入转换；
    /// 2) 复用于编辑态粘贴浏览器 / 飞书 / Word 的 CF_HTML 富文本转标准 Markdown。
    /// 彻底剥离 script / style / noscript / iframe / 注释，防止任何恶意标签残留。
    /// </summary>
    public static class HtmlToMarkdownConverter
    {
        private static readonly Regex StripDangerBlocks = new Regex(
            @"<!--[\s\S]*?-->|<script\b[^>]*>[\s\S]*?</script>|<style\b[^>]*>[\s\S]*?</style>|<noscript\b[^>]*>[\s\S]*?</noscript>|<iframe\b[^>]*>[\s\S]*?</iframe>|<object\b[^>]*>[\s\S]*?</object>|<embed\b[^>]*>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex PreCodeRegex = new Regex(
            @"<pre\b[^>]*>\s*(?:<code\b([^>]*)>)?([\s\S]*?)(?:</code>)?\s*</pre>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex TableRegex = new Regex(
            @"<table\b[^>]*>([\s\S]*?)</table>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex TrRegex = new Regex(
            @"<tr\b[^>]*>([\s\S]*?)</tr>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex CellRegex = new Regex(
            @"<(th|td)\b[^>]*>([\s\S]*?)</\1>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex HeadingRegex = new Regex(
            @"<h([1-6])\b[^>]*>([\s\S]*?)</h\1>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex BlockquoteRegex = new Regex(
            @"<blockquote\b[^>]*>([\s\S]*?)</blockquote>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex ImgRegex = new Regex(
            @"<img\b([^>]*)>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex AnchorRegex = new Regex(
            @"<a\b([^>]*)>([\s\S]*?)</a>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex InlineCodeRegex = new Regex(
            @"<code\b[^>]*>([\s\S]*?)</code>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex StrongRegex = new Regex(
            @"<(strong|b)\b[^>]*>([\s\S]*?)</\1>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex EmRegex = new Regex(
            @"<(em|i)\b[^>]*>([\s\S]*?)</\1>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex DelRegex = new Regex(
            @"<(del|s|strike)\b[^>]*>([\s\S]*?)</\1>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex HrRegex = new Regex(
            @"<hr\b[^>]*/?>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex BrRegex = new Regex(
            @"<br\b[^>]*/?>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex BlockCloseRegex = new Regex(
            @"</?(?:p|div|section|article|header|footer|main|nav|aside|figure|figcaption|tr)\b[^>]*>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex AnyTagRegex = new Regex(
            @"<[^>]+>",
            RegexOptions.Compiled);

        private static readonly Regex LangAttrRegex = new Regex(
            @"\b(?:language|lang)-([a-zA-Z0-9_+#.-]+)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex MultiBlankLines = new Regex(@"\n{3,}", RegexOptions.Compiled);
        private static readonly Regex SemanticTagCheck = new Regex(
            @"<(?:h[1-6]|strong|b|em|i|del|s|code|pre|blockquote|ul|ol|li|table|a\s+href|img\s+src|hr)\b",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        public static ImportResult ConvertFile(string path)
        {
            var result = new ImportResult
            {
                SourcePath = path,
                SuggestedFileName = ImportResult.SuggestMdName(path),
                EngineName = "内置 HTML 转换器"
            };

            try
            {
                string raw = TextLoader.ReadAllText(path);
                result.Markdown = ConvertHtml(raw);
                result.Success = true;
                return result;
            }
            catch (Exception ex)
            {
                return ImportResult.Fail(path, result.EngineName, "转换 HTML 失败：" + ex.Message);
            }
        }

        /// <summary>从 Windows CF_HTML 剪贴板负载中提取 StartFragment..EndFragment 片段。</summary>
        public static string ExtractCfHtmlFragment(string raw)
        {
            if (string.IsNullOrEmpty(raw)) return string.Empty;

            const string startMarker = "<!--StartFragment-->";
            const string endMarker = "<!--EndFragment-->";
            int sIdx = raw.IndexOf(startMarker, StringComparison.OrdinalIgnoreCase);
            if (sIdx >= 0)
            {
                int from = sIdx + startMarker.Length;
                int eIdx = raw.IndexOf(endMarker, from, StringComparison.OrdinalIgnoreCase);
                return eIdx >= from ? raw.Substring(from, eIdx - from) : raw.Substring(from);
            }

            // 剥离 CF_HTML 头部元数据行（Version: / StartHTML: / ...）
            int htmlStart = raw.IndexOf('<');
            return htmlStart >= 0 ? raw.Substring(htmlStart) : raw;
        }

        /// <summary>判断 HTML 片段是否包含值得转为 Markdown 的语义结构（排除纯 IDE 语法着色 span 包装）。</summary>
        public static bool HasRichSemanticMarkup(string html)
        {
            if (string.IsNullOrWhiteSpace(html)) return false;
            string fragment = ExtractCfHtmlFragment(html);
            return SemanticTagCheck.IsMatch(fragment);
        }

        public static string ConvertHtml(string html)
        {
            if (string.IsNullOrWhiteSpace(html)) return string.Empty;

            string work = ExtractCfHtmlFragment(html);
            // 若整页 HTML 有 <body>，优先只取 body 内容
            var bodyMatch = Regex.Match(work, @"<body\b[^>]*>([\s\S]*?)</body>", RegexOptions.IgnoreCase);
            if (bodyMatch.Success) work = bodyMatch.Groups[1].Value;

            work = StripDangerBlocks.Replace(work, string.Empty);

            // 保护代码块免受后续标签规则破坏
            var codePlaceholders = new List<string>();
            work = PreCodeRegex.Replace(work, m =>
            {
                string attrs = m.Groups[1].Value ?? string.Empty;
                string lang = string.Empty;
                var lm = LangAttrRegex.Match(attrs);
                if (lm.Success) lang = lm.Groups[1].Value;

                string codeRaw = BrRegex.Replace(m.Groups[2].Value, "\n");
                codeRaw = AnyTagRegex.Replace(codeRaw, string.Empty);
                codeRaw = WebUtility.HtmlDecode(codeRaw).Replace("\r\n", "\n").Trim('\n');

                string fence = codeRaw.Contains("```") ? "~~~~" : "```";
                string block = "\n\n" + fence + lang + "\n" + codeRaw + "\n" + fence + "\n\n";
                int id = codePlaceholders.Count;
                codePlaceholders.Add(block);
                return "\u0001CODEBLOCK_" + id + "\u0002";
            });

            // 表格
            work = TableRegex.Replace(work, m => "\n\n" + ConvertTable(m.Groups[1].Value) + "\n\n");

            // 嵌套列表（从内到外展开）
            work = ConvertLists(work);

            // 引用块（可能嵌套，迭代两轮）
            for (int i = 0; i < 3 && work.IndexOf("<blockquote", StringComparison.OrdinalIgnoreCase) >= 0; i++)
            {
                work = BlockquoteRegex.Replace(work, m =>
                {
                    string inner = ConvertInlineAndBlocks(m.Groups[1].Value).Trim();
                    if (inner.Length == 0) return string.Empty;
                    string quoted = "> " + inner.Replace("\n", "\n> ");
                    return "\n\n" + quoted + "\n\n";
                });
            }

            work = ConvertInlineAndBlocks(work);

            // 还原受保护的代码块
            for (int i = 0; i < codePlaceholders.Count; i++)
                work = work.Replace("\u0001CODEBLOCK_" + i + "\u0002", codePlaceholders[i]);

            work = work.Replace("\r\n", "\n").Replace('\r', '\n');
            work = MultiBlankLines.Replace(work, "\n\n");
            return work.Trim();
        }

        private static string ConvertInlineAndBlocks(string html)
        {
            string s = html;
            s = HeadingRegex.Replace(s, m =>
            {
                int level = int.Parse(m.Groups[1].Value);
                string text = CleanInlineText(ConvertInlines(m.Groups[2].Value));
                return text.Length == 0 ? string.Empty : "\n\n" + new string('#', level) + " " + text + "\n\n";
            });

            s = HrRegex.Replace(s, "\n\n---\n\n");
            s = ConvertInlines(s);
            s = BrRegex.Replace(s, "\n");
            s = BlockCloseRegex.Replace(s, "\n\n");
            s = AnyTagRegex.Replace(s, string.Empty);
            s = WebUtility.HtmlDecode(s);

            // 清理每行尾随空白（保留缩进）
            var lines = s.Replace("\r\n", "\n").Split('\n');
            var sb = new StringBuilder(s.Length);
            for (int i = 0; i < lines.Length; i++)
            {
                if (i > 0) sb.Append('\n');
                sb.Append(lines[i].TrimEnd());
            }
            return sb.ToString();
        }

        private static string ConvertInlines(string html)
        {
            string s = html;

            s = ImgRegex.Replace(s, m =>
            {
                string attrs = m.Groups[1].Value;
                string src = ExtractAttr(attrs, "src");
                if (string.IsNullOrWhiteSpace(src) || IsUnsafeScheme(src)) return string.Empty;
                string alt = WebUtility.HtmlDecode(ExtractAttr(attrs, "alt") ?? string.Empty).Replace("]", "\\]");
                return "![" + alt + "](" + src.Trim() + ")";
            });

            s = AnchorRegex.Replace(s, m =>
            {
                string attrs = m.Groups[1].Value;
                string href = ExtractAttr(attrs, "href");
                string text = CleanInlineText(ConvertInlines(m.Groups[2].Value));
                if (string.IsNullOrWhiteSpace(text)) return string.Empty;
                if (string.IsNullOrWhiteSpace(href) || IsUnsafeScheme(href)) return text;
                return "[" + text + "](" + href.Trim() + ")";
            });

            s = InlineCodeRegex.Replace(s, m =>
            {
                string code = WebUtility.HtmlDecode(AnyTagRegex.Replace(m.Groups[1].Value, string.Empty));
                if (string.IsNullOrEmpty(code)) return string.Empty;
                string fence = code.Contains("`") ? "``" : "`";
                return fence + code + fence;
            });

            s = StrongRegex.Replace(s, m =>
            {
                string inner = CleanInlineText(ConvertInlines(m.Groups[2].Value));
                return inner.Length == 0 ? string.Empty : "**" + inner + "**";
            });

            s = EmRegex.Replace(s, m =>
            {
                string inner = CleanInlineText(ConvertInlines(m.Groups[2].Value));
                return inner.Length == 0 ? string.Empty : "*" + inner + "*";
            });

            s = DelRegex.Replace(s, m =>
            {
                string inner = CleanInlineText(ConvertInlines(m.Groups[2].Value));
                return inner.Length == 0 ? string.Empty : "~~" + inner + "~~";
            });

            return s;
        }

        private static string ConvertTable(string innerHtml)
        {
            var rows = new List<List<string>>();
            int maxCols = 0;

            foreach (Match tr in TrRegex.Matches(innerHtml))
            {
                var cells = new List<string>();
                foreach (Match cell in CellRegex.Matches(tr.Groups[1].Value))
                {
                    string val = ConvertInlines(cell.Groups[2].Value);
                    val = BrRegex.Replace(val, "<br>");
                    val = AnyTagRegex.Replace(val, string.Empty);
                    val = WebUtility.HtmlDecode(val);
                    cells.Add(XlsxToMarkdownConverter.EscapePipeCell(val));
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

        /// <summary>栈式解析 ul/ol/li，正确保留多级嵌套缩进。</summary>
        private static string ConvertLists(string html)
        {
            if (html.IndexOf("<ul", StringComparison.OrdinalIgnoreCase) < 0
                && html.IndexOf("<ol", StringComparison.OrdinalIgnoreCase) < 0)
                return html;

            var tokenRegex = new Regex(@"<(/?)(ul|ol|li)\b[^>]*>", RegexOptions.IgnoreCase);
            var sb = new StringBuilder(html.Length);
            var stack = new Stack<ListState>();
            int cursor = 0;

            foreach (Match m in tokenRegex.Matches(html))
            {
                if (m.Index > cursor)
                {
                    string chunk = html.Substring(cursor, m.Index - cursor);
                    if (stack.Count > 0)
                    {
                        var top = stack.Peek();
                        if (top.InItem) top.ItemBuffer.Append(chunk);
                    }
                    else
                    {
                        sb.Append(chunk);
                    }
                }
                cursor = m.Index + m.Length;

                bool closing = m.Groups[1].Value == "/";
                string tag = m.Groups[2].Value.ToLowerInvariant();

                if (!closing && (tag == "ul" || tag == "ol"))
                {
                    if (stack.Count > 0) FlushCurrentListItem(stack.Peek(), sb, stack.Count - 1);
                    else sb.Append("\n\n");
                    stack.Push(new ListState { Ordered = tag == "ol" });
                }
                else if (closing && (tag == "ul" || tag == "ol"))
                {
                    if (stack.Count > 0)
                    {
                        FlushCurrentListItem(stack.Peek(), sb, stack.Count - 1);
                        stack.Pop();
                        if (stack.Count == 0) sb.Append("\n\n");
                    }
                }
                else if (!closing && tag == "li")
                {
                    if (stack.Count > 0)
                    {
                        var top = stack.Peek();
                        FlushCurrentListItem(top, sb, stack.Count - 1);
                        top.InItem = true;
                        top.ItemBuffer.Clear();
                    }
                }
                else if (closing && tag == "li")
                {
                    if (stack.Count > 0)
                        FlushCurrentListItem(stack.Peek(), sb, stack.Count - 1);
                }
            }

            if (cursor < html.Length)
                sb.Append(html.Substring(cursor));

            return sb.ToString();
        }

        private static void FlushCurrentListItem(ListState state, StringBuilder output, int depth)
        {
            if (!state.InItem) return;
            state.InItem = false;
            string raw = state.ItemBuffer.ToString();
            state.ItemBuffer.Clear();

            string text = CleanInlineText(ConvertInlineAndBlocks(raw));
            if (text.Length == 0) return;

            state.Counter++;
            string indent = new string(' ', Math.Max(0, depth) * 2);
            string marker = state.Ordered ? (state.Counter + ". ") : "- ";
            output.Append(indent).Append(marker).Append(text).Append('\n');
        }

        private sealed class ListState
        {
            public bool Ordered;
            public int Counter;
            public bool InItem;
            public StringBuilder ItemBuffer = new StringBuilder();
        }

        private static string ExtractAttr(string attrs, string name)
        {
            if (string.IsNullOrEmpty(attrs)) return null;
            var m = Regex.Match(attrs, @"\b" + name + @"\s*=\s*(?:""([^""]*)""|'([^']*)'|([^\s>]+))",
                RegexOptions.IgnoreCase);
            if (!m.Success) return null;
            if (m.Groups[1].Success) return m.Groups[1].Value;
            if (m.Groups[2].Success) return m.Groups[2].Value;
            return m.Groups[3].Value;
        }

        private static bool IsUnsafeScheme(string url)
        {
            string trimmed = (url ?? string.Empty).Trim();
            return trimmed.StartsWith("javascript:", StringComparison.OrdinalIgnoreCase)
                || trimmed.StartsWith("vbscript:", StringComparison.OrdinalIgnoreCase)
                || trimmed.StartsWith("data:text/html", StringComparison.OrdinalIgnoreCase);
        }

        private static string CleanInlineText(string text)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            string cleaned = AnyTagRegex.Replace(text, string.Empty);
            cleaned = WebUtility.HtmlDecode(cleaned);
            cleaned = Regex.Replace(cleaned, @"\s+", " ").Trim();
            return cleaned;
        }
    }
}
