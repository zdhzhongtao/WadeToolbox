using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using DocForge.Core.Config;
using DocForge.Core.Docx;
using DocForge.Core.Markdown;
using Markdig.Extensions.Tables;
using Markdig.Extensions.TaskLists;
using Markdig.Syntax;
using Markdig.Syntax.Inlines;

namespace DocForge.Core.Html
{
    /// <summary>
    /// 零脚本、完全自包含离线 HTML 导出器。
    /// 严禁输出任何 &lt;script&gt; 标签、事件处理器或外部 CDN 引用，并内置严格 CSP 响应头。
    /// </summary>
    public static class HtmlExporter
    {
        private static readonly Regex CalloutRegex = new Regex(
            @"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:\s+(.*))?$",
            RegexOptions.Compiled | RegexOptions.IgnoreCase);

        public static string Export(
            string markdown,
            TemplateManifest manifest,
            Dictionary<string, MermaidRenderResult> mermaidCache = null,
            string sourceDirectory = "",
            string fallbackTitle = "技术交付文档",
            string targetCustomerName = "",
            bool includeCover = true,
            bool includeToc = true)
        {
            var m = manifest ?? new TemplateManifest();
            string accent = "#" + StyleApplier.NormalizeHex(m.AccentHex, "1E3A5F");
            string secondary = "#" + StyleApplier.NormalizeHex(m.SecondaryHex, "2563EB");

            var ast = MdAstBuilder.Parse(markdown ?? string.Empty, out var fm);
            var headings = MdAstBuilder.ExtractHeadings(ast, maxLevel: 3);

            string title = FirstNonEmpty(fm.Title, fm.Get("_inferredTitle"), fallbackTitle, "技术交付文档");
            string subtitle = fm.Subtitle;
            string project = FirstNonEmpty(fm.Project, "技术交付项目");
            string customer = FirstNonEmpty(fm.Customer, targetCustomerName, "—");
            string author = FirstNonEmpty(fm.Author, "—");
            string version = FirstNonEmpty(fm.Version, "1.0");
            string date = FirstNonEmpty(fm.Date, DateTime.Now.ToString("yyyy-MM-dd"));
            string category = FirstNonEmpty(fm.Category, "技术方案");
            string confidential = FirstNonEmpty(fm.Confidential, m.ConfidentialLabel, "交付评审稿");

            var sb = new StringBuilder(16384);
            sb.AppendLine("<!DOCTYPE html>");
            sb.AppendLine("<html lang=\"zh-CN\">");
            sb.AppendLine("<head>");
            sb.AppendLine("<meta charset=\"utf-8\">");
            sb.AppendLine("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none';\">");
            sb.AppendLine("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">");
            sb.Append("<title>").Append(Enc(title)).AppendLine("</title>");
            sb.AppendLine(BuildCss(accent, secondary));
            sb.AppendLine("</head>");
            sb.AppendLine("<body>");
            sb.AppendLine("<main class=\"page\">");

            if (includeCover && m.IncludeCover)
            {
                sb.AppendLine("<section class=\"cover\">");
                sb.Append("<div class=\"eyebrow\">").Append(Enc(string.IsNullOrWhiteSpace(m.CoverEyebrow) ? "TECHNICAL DELIVERY DOCUMENT" : m.CoverEyebrow)).AppendLine("</div>");
                sb.Append("<h1 class=\"cover-title\">").Append(Enc(title)).AppendLine("</h1>");
                if (!string.IsNullOrWhiteSpace(subtitle))
                    sb.Append("<p class=\"cover-sub\">").Append(Enc(subtitle)).AppendLine("</p>");
                sb.Append("<div class=\"badge\">").Append(Enc(category)).Append(" · ").Append(Enc(confidential)).AppendLine("</div>");
                sb.AppendLine("<table class=\"meta\">");
                AppendMetaRow(sb, "项目 / 系统", project);
                AppendMetaRow(sb, "交付客户", customer);
                AppendMetaRow(sb, "文档作者", author);
                AppendMetaRow(sb, "文档版本", version);
                AppendMetaRow(sb, "交付日期", date);
                if (fm.Tags.Count > 0) AppendMetaRow(sb, "标签", string.Join(" / ", fm.Tags));
                sb.AppendLine("</table>");
                sb.AppendLine("</section>");
            }

            if (includeToc && m.IncludeToc && headings.Count > 0)
            {
                sb.AppendLine("<nav class=\"toc\">");
                sb.AppendLine("<h2>目录</h2><ul>");
                foreach (var h in headings)
                {
                    sb.Append("<li class=\"toc-l").Append(h.Level).Append("\"><a href=\"#").Append(Enc(h.BookmarkName)).Append("\">").Append(Enc(h.Text)).AppendLine("</a></li>");
                }
                sb.AppendLine("</ul></nav>");
            }

            var usedBookmarks = new HashSet<string>(StringComparer.Ordinal);
            foreach (var block in ast)
                RenderBlock(block, sb, headings, usedBookmarks, mermaidCache, sourceDirectory ?? string.Empty);

            sb.Append("<footer class=\"doc-footer\">").Append(Enc(project)).Append(" · 离线无脚本交付副本 · DocForge</footer>");
            sb.AppendLine("</main>");
            sb.AppendLine("</body>");
            sb.AppendLine("</html>");
            return sb.ToString();
        }

        private static void RenderBlock(
            Block block,
            StringBuilder sb,
            List<HeadingEntry> headings,
            HashSet<string> usedBookmarks,
            Dictionary<string, MermaidRenderResult> mermaidCache,
            string sourceDir)
        {
            switch (block)
            {
                case HeadingBlock heading:
                {
                    int lvl = Math.Max(1, Math.Min(6, heading.Level));
                    string text = MdAstBuilder.ExtractPlainText(heading.Inline).Trim();
                    var match = headings.FirstOrDefault(h => h.Level == lvl && h.Text == text && !usedBookmarks.Contains(h.BookmarkName));
                    string idAttr = string.Empty;
                    if (match != null)
                    {
                        usedBookmarks.Add(match.BookmarkName);
                        idAttr = $" id=\"{Enc(match.BookmarkName)}\"";
                    }
                    sb.Append($"<h{lvl}{idAttr}>");
                    RenderInlines(heading.Inline, sb, sourceDir);
                    sb.AppendLine($"</h{lvl}>");
                    break;
                }
                case ParagraphBlock pb:
                    sb.Append("<p>");
                    RenderInlines(pb.Inline, sb, sourceDir);
                    sb.AppendLine("</p>");
                    break;
                case FencedCodeBlock fenced:
                    if (MdAstBuilder.IsMermaidBlock(fenced))
                    {
                        string code = MdAstBuilder.ReadCodeBlockText(fenced);
                        string key = MdAstBuilder.ComputeMermaidKey(code);
                        if (mermaidCache != null && mermaidCache.TryGetValue(key, out var rendered) && rendered.Success && rendered.PngBytes != null && rendered.PngBytes.Length > 0)
                        {
                            string b64 = Convert.ToBase64String(rendered.PngBytes);
                            sb.Append("<figure><img src=\"data:image/png;base64,").Append(b64).AppendLine("\" alt=\"Mermaid 架构图\"><figcaption>Mermaid 架构图</figcaption></figure>");
                            break;
                        }
                        sb.AppendLine("<div class=\"callout warning\"><div class=\"callout-title\">警告</div><p>Mermaid 图表未离线渲染，已保留源码块。</p></div>");
                    }
                    RenderCodeBlock(fenced, sb);
                    break;
                case CodeBlock code:
                    RenderCodeBlock(code, sb);
                    break;
                case QuoteBlock quote:
                    RenderQuote(quote, sb, headings, usedBookmarks, mermaidCache, sourceDir);
                    break;
                case ListBlock list:
                {
                    string tag = list.IsOrdered ? "ol" : "ul";
                    sb.AppendLine($"<{tag}>");
                    foreach (var itemObj in list)
                    {
                        if (!(itemObj is ListItemBlock item)) continue;
                        sb.Append("<li>");
                        foreach (var child in item)
                            RenderBlock(child, sb, headings, usedBookmarks, mermaidCache, sourceDir);
                        sb.AppendLine("</li>");
                    }
                    sb.AppendLine($"</{tag}>");
                    break;
                }
                case Table table:
                    sb.AppendLine("<div class=\"table-wrap\"><table>");
                    foreach (var rowObj in table)
                    {
                        if (!(rowObj is TableRow row)) continue;
                        string cellTag = row.IsHeader ? "th" : "td";
                        sb.Append("<tr>");
                        foreach (var cellObj in row)
                        {
                            if (!(cellObj is TableCell cell)) continue;
                            sb.Append($"<{cellTag}>");
                            foreach (var child in cell)
                            {
                                if (child is ParagraphBlock cpb) RenderInlines(cpb.Inline, sb, sourceDir);
                                else RenderBlock(child, sb, headings, usedBookmarks, mermaidCache, sourceDir);
                            }
                            sb.Append($"</{cellTag}>");
                        }
                        sb.AppendLine("</tr>");
                    }
                    sb.AppendLine("</table></div>");
                    break;
                case ThematicBreakBlock:
                    sb.AppendLine("<hr>");
                    break;
                case HtmlBlock html:
                    // 安全降级：永不原样输出未信任 HTML
                    sb.Append("<pre class=\"html-fallback\"><code>").Append(Enc(MdAstBuilder.ReadLeafBlockText(html))).AppendLine("</code></pre>");
                    break;
                case ContainerBlock container:
                    foreach (var child in container)
                        RenderBlock(child, sb, headings, usedBookmarks, mermaidCache, sourceDir);
                    break;
            }
        }

        private static void RenderCodeBlock(CodeBlock block, StringBuilder sb)
        {
            string lang = string.Empty;
            if (block is FencedCodeBlock fenced && !string.IsNullOrWhiteSpace(fenced.Info))
            {
                string trimmed = fenced.Info.Trim();
                int sp = trimmed.IndexOf(' ');
                lang = sp > 0 ? trimmed.Substring(0, sp) : trimmed;
            }

            sb.Append("<div class=\"code-wrap\">");
            if (!string.IsNullOrWhiteSpace(lang))
                sb.Append("<div class=\"code-lang\">").Append(Enc(lang.ToUpperInvariant())).Append("</div>");
            sb.Append("<pre><code>").Append(Enc(MdAstBuilder.ReadCodeBlockText(block))).AppendLine("</code></pre></div>");
        }

        private static void RenderQuote(
            QuoteBlock quote,
            StringBuilder sb,
            List<HeadingEntry> headings,
            HashSet<string> usedBookmarks,
            Dictionary<string, MermaidRenderResult> mermaidCache,
            string sourceDir)
        {
            var blocks = quote.ToList();
            if (blocks.Count > 0 && blocks[0] is ParagraphBlock first)
            {
                string head = MdAstBuilder.ExtractPlainText(first.Inline).Trim();
                int nl = head.IndexOf('\n');
                string firstLine = nl >= 0 ? head.Substring(0, nl).Trim() : head;
                var m = CalloutRegex.Match(firstLine);
                if (m.Success)
                {
                    string kind = m.Groups[1].Value.ToLowerInvariant();
                    string label = kind switch
                    {
                        "tip" => "提示",
                        "important" => "重要",
                        "warning" => "警告",
                        "caution" => "注意",
                        _ => "说明"
                    };
                    if (m.Groups[2].Success && !string.IsNullOrWhiteSpace(m.Groups[2].Value))
                        label += " · " + m.Groups[2].Value.Trim();

                    blocks.RemoveAt(0);
                    sb.Append("<div class=\"callout ").Append(kind).AppendLine("\">");
                    sb.Append("<div class=\"callout-title\">").Append(Enc(label)).AppendLine("</div>");
                    foreach (var child in blocks)
                        RenderBlock(child, sb, headings, usedBookmarks, mermaidCache, sourceDir);
                    sb.AppendLine("</div>");
                    return;
                }
            }

            sb.AppendLine("<blockquote>");
            foreach (var child in blocks)
                RenderBlock(child, sb, headings, usedBookmarks, mermaidCache, sourceDir);
            sb.AppendLine("</blockquote>");
        }

        private static void RenderInlines(ContainerInline container, StringBuilder sb, string sourceDir)
        {
            if (container == null) return;
            foreach (var inline in container)
            {
                switch (inline)
                {
                    case LiteralInline lit:
                        sb.Append(Enc(lit.Content.ToString()));
                        break;
                    case CodeInline code:
                        sb.Append("<code>").Append(Enc(code.Content)).Append("</code>");
                        break;
                    case EmphasisInline emph:
                    {
                        string tag = emph.DelimiterChar == '~' ? "del" : (emph.DelimiterCount >= 2 ? "strong" : "em");
                        sb.Append($"<{tag}>");
                        RenderInlines(emph, sb, sourceDir);
                        sb.Append($"</{tag}>");
                        break;
                    }
                    case TaskList task:
                        sb.Append(task.Checked ? "☑ " : "☐ ");
                        break;
                    case LinkInline link:
                        if (link.IsImage)
                            RenderImageInline(link, sb, sourceDir);
                        else
                            RenderSafeAnchor(link.Url, link, sb, sourceDir);
                        break;
                    case AutolinkInline autoLink:
                        RenderSafeAnchor(autoLink.Url, null, sb, sourceDir, autoLink.Url);
                        break;
                    case LineBreakInline lb:
                        sb.Append(lb.IsHard ? "<br>" : " ");
                        break;
                    case HtmlEntityInline entity:
                        sb.Append(Enc(entity.Transcoded.ToString()));
                        break;
                    case HtmlInline htmlInline:
                        sb.Append(Enc(htmlInline.Tag));
                        break;
                    case ContainerInline nested:
                        RenderInlines(nested, sb, sourceDir);
                        break;
                }
            }
        }

        private static void RenderImageInline(LinkInline link, StringBuilder sb, string sourceDir)
        {
            string url = (link.Url ?? string.Empty).Trim();
            string alt = MdAstBuilder.ExtractPlainText(link).Trim();

            if (!url.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                && !url.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            {
                string decoded = Uri.UnescapeDataString(url);
                string fullPath = Path.IsPathRooted(decoded)
                    ? decoded
                    : Path.Combine(sourceDir, decoded.Replace('/', Path.DirectorySeparatorChar));
                // 安全边界：只内嵌源目录内的本地图片，避免越界读取任意本地文件
                bool insideSourceDir = !string.IsNullOrWhiteSpace(sourceDir)
                    && DocForgePaths.IsSameOrSubPath(Path.GetFullPath(fullPath), Path.GetFullPath(sourceDir));
                if (insideSourceDir && File.Exists(fullPath))
                {
                    byte[] bytes = File.ReadAllBytes(fullPath);
                    var info = ImageMetadataReader.Read(bytes);
                    if (info.IsValid)
                    {
                        sb.Append("<figure><img src=\"data:").Append(info.ContentType).Append(";base64,")
                          .Append(Convert.ToBase64String(bytes)).Append("\" alt=\"").Append(Enc(alt)).Append("\">");
                        if (!string.IsNullOrWhiteSpace(alt))
                            sb.Append("<figcaption>").Append(Enc(alt)).Append("</figcaption>");
                        sb.Append("</figure>");
                        return;
                    }
                }
            }

            sb.Append("<span class=\"img-placeholder\">[图片: ").Append(Enc(alt)).Append("]</span>");
        }

        private static void RenderSafeAnchor(string url, ContainerInline inner, StringBuilder sb, string sourceDir, string fallback = null)
        {
            if (!string.IsNullOrWhiteSpace(url)
                && Uri.TryCreate(url, UriKind.Absolute, out var uri)
                && (uri.Scheme == "http" || uri.Scheme == "https" || uri.Scheme == "mailto"))
            {
                sb.Append("<a href=\"").Append(Enc(url)).Append("\" rel=\"noopener noreferrer\">");
                if (inner != null) RenderInlines(inner, sb, sourceDir);
                else sb.Append(Enc(fallback ?? url));
                sb.Append("</a>");
            }
            else
            {
                if (inner != null) RenderInlines(inner, sb, sourceDir);
                else sb.Append(Enc(fallback ?? url ?? string.Empty));
            }
        }

        private static void AppendMetaRow(StringBuilder sb, string label, string value)
        {
            sb.Append("<tr><th>").Append(Enc(label)).Append("</th><td>").Append(Enc(value)).AppendLine("</td></tr>");
        }

        private static string Enc(string text) => WebUtility.HtmlEncode(text ?? string.Empty);

        private static string FirstNonEmpty(params string[] values)
        {
            for (int i = 0; i < values.Length; i++)
                if (!string.IsNullOrWhiteSpace(values[i])) return values[i].Trim();
            return string.Empty;
        }

        private static string BuildCss(string accent, string secondary)
        {
            return $@"<style>
:root {{ --accent: {accent}; --secondary: {secondary}; --bg: #f8fafc; --card: #ffffff; --text: #1e293b; --muted: #64748b; --line: #e2e8f0; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--text); font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', system-ui, sans-serif; line-height: 1.7; }}
.page {{ max-width: 920px; margin: 28px auto; background: var(--card); padding: 48px 56px; border: 1px solid var(--line); border-radius: 10px; }}
.cover {{ border-bottom: 2px solid var(--line); padding-bottom: 32px; margin-bottom: 28px; }}
.eyebrow {{ color: var(--secondary); font-size: 12px; font-weight: 700; letter-spacing: .12em; border-bottom: 3px solid var(--secondary); padding-bottom: 8px; margin-bottom: 28px; }}
.cover-title {{ margin: 0 0 12px; color: var(--accent); font-size: 32px; line-height: 1.25; }}
.cover-sub {{ margin: 0 0 20px; color: #475569; font-size: 16px; }}
.badge {{ display: inline-block; padding: 6px 14px; border-left: 4px solid var(--secondary); background: #eff6ff; color: var(--accent); font-weight: 600; font-size: 13px; margin-bottom: 24px; }}
.meta {{ width: 100%; border-collapse: collapse; border-top: 2px solid var(--accent); }}
.meta th {{ width: 160px; text-align: left; padding: 8px 12px; background: #f8fafc; color: #475569; border-bottom: 1px solid var(--line); font-size: 13px; }}
.meta td {{ padding: 8px 12px; border-bottom: 1px solid var(--line); font-size: 13px; }}
.toc {{ background: #f8fafc; border: 1px solid var(--line); border-radius: 8px; padding: 16px 22px; margin-bottom: 28px; }}
.toc h2 {{ margin: 0 0 10px; font-size: 16px; border: none; color: var(--accent); }}
.toc ul {{ list-style: none; margin: 0; padding: 0; }}
.toc li {{ margin: 3px 0; }}
.toc a {{ color: #334155; text-decoration: none; }}
.toc a:hover {{ color: var(--secondary); text-decoration: underline; }}
.toc-l2 {{ padding-left: 18px; font-size: 13.5px; }}
.toc-l3 {{ padding-left: 36px; font-size: 13px; color: var(--muted); }}
h1, h2, h3, h4 {{ color: var(--accent); margin-top: 1.5em; margin-bottom: .5em; }}
h1 {{ border-bottom: 1px solid #cbd5e1; padding-bottom: 6px; font-size: 24px; }}
h2 {{ font-size: 20px; }}
h3 {{ color: var(--secondary); font-size: 16.5px; }}
code {{ font-family: Consolas, 'Microsoft YaHei', monospace; background: #f1f5f9; padding: 1px 5px; border-radius: 4px; font-size: .92em; }}
.code-wrap {{ margin: 14px 0; border: 1px solid var(--line); border-left: 4px solid var(--secondary); border-radius: 6px; background: #f8fafc; overflow: hidden; }}
.code-lang {{ font-size: 11px; font-weight: 700; color: var(--secondary); padding: 5px 12px; border-bottom: 1px solid var(--line); }}
pre {{ margin: 0; padding: 12px 14px; overflow-x: auto; font-size: 13px; line-height: 1.55; }}
pre code {{ background: transparent; padding: 0; }}
.table-wrap {{ overflow-x: auto; margin: 14px 0; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
th {{ background: var(--accent); color: #fff; text-align: left; padding: 8px 10px; border: 1px solid var(--line); }}
td {{ padding: 7px 10px; border: 1px solid var(--line); }}
tr:nth-child(even) td {{ background: #f8fafc; }}
blockquote {{ margin: 14px 0; padding: 8px 16px; border-left: 4px solid var(--secondary); background: #f8fafc; color: #334155; }}
.callout {{ margin: 14px 0; padding: 10px 16px; border-left: 4px solid #2563eb; background: #eff6ff; border-radius: 4px; }}
.callout.tip {{ border-left-color: #16a34a; background: #f0fdf4; }}
.callout.important {{ border-left-color: #7c3aed; background: #f5f3ff; }}
.callout.warning {{ border-left-color: #d97706; background: #fffbeb; }}
.callout.caution {{ border-left-color: #dc2626; background: #fef2f2; }}
.callout-title {{ font-weight: 700; margin-bottom: 4px; font-size: 13.5px; }}
figure {{ margin: 18px 0; text-align: center; }}
figure img {{ max-width: 100%; height: auto; border: 1px solid var(--line); border-radius: 6px; }}
figcaption {{ font-size: 12.5px; color: var(--muted); margin-top: 6px; }}
.img-placeholder {{ color: #b45309; background: #fffbeb; padding: 2px 6px; border-radius: 4px; font-size: 13px; }}
.doc-footer {{ margin-top: 40px; padding-top: 14px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; text-align: center; }}
@media print {{ body {{ background: #fff; }} .page {{ margin: 0; border: none; border-radius: 0; padding: 0; max-width: none; }} }}
</style>";
        }
    }
}
