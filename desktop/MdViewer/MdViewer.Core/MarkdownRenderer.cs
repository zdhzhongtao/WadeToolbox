using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Markdig;
using Markdig.Renderers;
using Markdig.Renderers.Html;
using Markdig.Syntax;

namespace MdViewer.Core
{
    /// <summary>渲染结果：可以插进页面的 html 片段 + 目录。</summary>
    public sealed class RenderedMarkdown
    {
        private string _bodyHtml;
        private bool? _hasMath;
        private bool? _hasMermaid;
        private bool? _hasPlantUml;
        private bool? _hasVegaLite;
        private bool? _hasCodeBlock;
        private bool? _hasHighlightedCodeBlock;

        public string BodyHtml
        {
            get { return _bodyHtml; }
            set
            {
                if (!ReferenceEquals(_bodyHtml, value))
                {
                    _bodyHtml = value;
                    _hasMath = null;
                    _hasMermaid = null;
                    _hasPlantUml = null;
                    _hasVegaLite = null;
                    _hasCodeBlock = null;
                    _hasHighlightedCodeBlock = null;
                }
            }
        }

        public List<TocItem> Toc { get; set; }

        /// <summary>非空表示渲染降级了（例如嵌套过深被 Markdig 拒绝），宿主可以提示用户。</summary>
        public string Error { get; set; }

        /// <summary>文档头的 YAML front matter（没有就是 Found=false）。</summary>
        public FrontMatter FrontMatter { get; set; }

        /// <summary>字数与预计阅读时长统计。</summary>
        public ReadingStats Stats { get; set; }

        /// <summary>正文里有数学公式 —— 决定要不要把 KaTeX 加载进来。</summary>
        public bool HasMath
        {
            get
            {
                if (_hasMath.HasValue) return _hasMath.Value;
                bool result = !string.IsNullOrEmpty(_bodyHtml) && _bodyHtml.IndexOf("class=\"math\"", StringComparison.Ordinal) >= 0;
                _hasMath = result;
                return result;
            }
        }

        /// <summary>正文里有 mermaid 图表代码块。</summary>
        public bool HasMermaid
        {
            get
            {
                if (_hasMermaid.HasValue) return _hasMermaid.Value;
                bool result = !string.IsNullOrEmpty(_bodyHtml)
                    && (_bodyHtml.IndexOf("language-mermaid", StringComparison.Ordinal) >= 0
                        || _bodyHtml.IndexOf("class=\"mermaid\"", StringComparison.Ordinal) >= 0);
                _hasMermaid = result;
                return result;
            }
        }

        /// <summary>正文里有 PlantUML 图表代码块（按需加载可选本地扩展）。</summary>
        public bool HasPlantUml
        {
            get
            {
                if (_hasPlantUml.HasValue) return _hasPlantUml.Value;
                bool result = !string.IsNullOrEmpty(_bodyHtml)
                    && (_bodyHtml.IndexOf("language-plantuml", StringComparison.OrdinalIgnoreCase) >= 0
                        || _bodyHtml.IndexOf("language-puml", StringComparison.OrdinalIgnoreCase) >= 0);
                _hasPlantUml = result;
                return result;
            }
        }

        /// <summary>正文里有 Vega-Lite 图表代码块（按需加载可选本地扩展）。</summary>
        public bool HasVegaLite
        {
            get
            {
                if (_hasVegaLite.HasValue) return _hasVegaLite.Value;
                bool result = !string.IsNullOrEmpty(_bodyHtml)
                    && (_bodyHtml.IndexOf("language-vega-lite", StringComparison.OrdinalIgnoreCase) >= 0
                        || _bodyHtml.IndexOf("language-vega", StringComparison.OrdinalIgnoreCase) >= 0);
                _hasVegaLite = result;
                return result;
            }
        }

        private static readonly Regex HighlightLangRegex = new Regex(
            @"<code\b[^>]*class\s*=\s*""[^""]*\b(?:language|lang)-([a-zA-Z0-9_+#.-]+)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        /// <summary>正文里有代码块（含普通无语言代码块与 mermaid）。</summary>
        public bool HasCodeBlock
        {
            get
            {
                if (_hasCodeBlock.HasValue) return _hasCodeBlock.Value;
                bool result = !string.IsNullOrEmpty(_bodyHtml) && _bodyHtml.IndexOf("<pre", StringComparison.Ordinal) >= 0;
                _hasCodeBlock = result;
                return result;
            }
        }

        /// <summary>
        /// 正文里是否有需要 highlight.js 语法着色的带语言代码块。
        /// 排除无语言纯文本块、mermaid（由 mermaid.js 处理）以及 text/txt/plain/plaintext，
        /// 避免为了普通命令行/目录树白白加载 1MB 的 highlight.min.js。
        /// </summary>
        public bool HasHighlightedCodeBlock
        {
            get
            {
                if (_hasHighlightedCodeBlock.HasValue) return _hasHighlightedCodeBlock.Value;
                bool result = false;
                if (HasCodeBlock)
                {
                    foreach (Match m in HighlightLangRegex.Matches(_bodyHtml))
                    {
                        string lang = m.Groups[1].Value;
                        if (string.Equals(lang, "mermaid", StringComparison.OrdinalIgnoreCase)
                            || string.Equals(lang, "text", StringComparison.OrdinalIgnoreCase)
                            || string.Equals(lang, "txt", StringComparison.OrdinalIgnoreCase)
                            || string.Equals(lang, "plain", StringComparison.OrdinalIgnoreCase)
                            || string.Equals(lang, "plaintext", StringComparison.OrdinalIgnoreCase))
                            continue;
                        result = true;
                        break;
                    }
                }
                _hasHighlightedCodeBlock = result;
                return result;
            }
        }
    }

    /// <summary>整页 html 的选项。</summary>
    public sealed class PageOptions
    {
        public string Title { get; set; }

        /// <summary>主题 id（见 <see cref="MarkdownThemes"/>）。留空则按 <see cref="DarkTheme"/> 取默认主题。</summary>
        public string ThemeId { get; set; }

        /// <summary>老字段：只表达明暗。ThemeId 有效时以 ThemeId 为准。</summary>
        public bool DarkTheme { get; set; }

        public int FontSize { get; set; }

        /// <summary>正文字体名（空 = 用 css 里的默认字体栈）。</summary>
        public string FontBody { get; set; }

        /// <summary>代码字体名。</summary>
        public string FontCode { get; set; }

        /// <summary>标题字体名（空 = 跟随正文）。</summary>
        public string FontHeading { get; set; }

        /// <summary>正文栏最大宽度（px），控制每行字数。0 表示不限制。</summary>
        public int ContentWidth { get; set; } = 880;

        /// <summary>正文行高（1.3~2.2；&lt;=0 表示沿用主题默认）。</summary>
        public double LineHeight { get; set; }

        /// <summary>段落间距 em（0.5~2.0；&lt;=0 表示沿用默认 1.0）。</summary>
        public double ParagraphSpacing { get; set; }

        /// <summary>中英混排自动留白（CSS text-autospace）。</summary>
        public bool CjkAutoSpace { get; set; }

        /// <summary>代码块显示行号。</summary>
        public bool CodeLineNumbers { get; set; }

        /// <summary>
        /// 页面允许加载内容的来源（形如 https://md1.local）。给了就写 CSP：除此来源与 data: 之外一律不加载。
        /// 刻意不使用 &lt;base&gt;：用了以后 md 里的 #锚点 会被拼成跨文档跳转，页面内跳转就废了。
        /// </summary>
        public string ContentOrigin { get; set; }

        /// <summary>
        /// 额外允许的图片来源。EPUB 的正文和图片来自两个不同的虚拟域名（一个放渲染缓存、
        /// 一个映射解压目录），只给一个源会把图片全拦下来。
        /// </summary>
        public List<string> ExtraOrigins { get; set; }

        /// <summary>加到 body 上的额外 class（EPUB 用来挂特殊排版）。</summary>
        public string BodyClass { get; set; }

        /// <summary>当前页面模式：read（默认）/ split / ir。两种编辑态都会带源码编辑区。</summary>
        public string Mode { get; set; }

        /// <summary>是否允许编辑。阅读态恒为 false；分屏 / IR 由宿主置 true。</summary>
        public bool Editable { get; set; }

        /// <summary>编辑态预填到 #source 的 Markdown 源码（分屏可见，IR 隐藏）。</summary>
        public string SourceText { get; set; }

        public bool ForExport { get; set; }

        /// <summary>是否加载 KaTeX（正文里真有公式才加载，省一次解析）。</summary>
        public bool IncludeMath { get; set; }

        /// <summary>是否加载 Mermaid（正文里真有图表才加载 —— 它有 2.5MB）。</summary>
        public bool IncludeMermaid { get; set; }

        /// <summary>是否加载 highlight.js 做代码高亮（有代码块才加载）。</summary>
        public bool IncludeCodeHighlight { get; set; }

        /// <summary>
        /// 第三方脚本 / 样式所在的虚拟域名目录，形如 <c>https://mdviewer.tmp/vendor/</c>。
        /// 留空则不注入任何外部资源（导出用）。
        /// </summary>
        public string VendorBase { get; set; }

        /// <summary>
        /// 页面核心静态资源（style.css / themes.css / app.js）所在的虚拟域名目录，形如 <c>https://mdviewer.tmp/assets/</c>。
        /// 留空或 ForExport=true 时全部内联（保持导出 HTML 完全独立以及单测兼容）。
        /// </summary>
        public string AssetsBase { get; set; }

        /// <summary>外链静态资源的内容哈希版本号，用作查询参数 ?v=... 保证版本更新时自动刷新缓存。</summary>
        public string AssetsVersion { get; set; }

        /// <summary>用户自定义皮肤 css（空 = 不用）。排在 style.css 之后，好让它覆盖变量。</summary>
        public string CustomCss { get; set; }

        /// <summary>这一页的编号。页面回报滚动位置时带上它，宿主用来丢弃上一页的迟到消息。</summary>
        public string DocId { get; set; }

        /// <summary>
        /// 阅读态首屏优化：为 true 时不把 1MB~2.5MB 的 highlight.js / mermaid / katex 放进阻塞
        /// DOMContentLoaded 的 defer 链，而是写入 body data-need-* 标记，由 app.js 首帧渲染后按需异步加载。
        /// </summary>
        public bool LazyVendorScripts { get; set; }

        /// <summary>初始滚动比例（0~1）。大于 0.001 时写入 body，app.js 在首帧前直接滚到位避免闪烁跳动。</summary>
        public double InitialScrollRatio { get; set; }

        public PageOptions()
        {
            Title = "Markdown";
            FontSize = 16;
            ExtraOrigins = new List<string>();
        }

        /// <summary>把设置里的字体名拼成 css 的 font-family 值，剔除可逃逸属性或注入声明的字符。</summary>
        public static string FontStack(string name, string fallback)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            var sb = new StringBuilder(name.Length);
            string trimmed = name.Trim();
            for (int i = 0; i < trimmed.Length; i++)
            {
                char ch = trimmed[i];
                if (ch == '\'' || ch == '"' || ch == ';' || ch == '{' || ch == '}' || ch == '<' || ch == '>' || ch == '\\')
                    continue;
                sb.Append(ch);
            }
            string clean = sb.ToString().Trim();
            if (clean.Length == 0) return null;
            string value = "'" + clean + "'";
            return string.IsNullOrWhiteSpace(fallback) ? value : value + ", " + fallback;
        }
    }


    /// <summary>
    /// md → html。流程固定为：Markdig 渲染 → 清洗内联 HTML → 任务列表换字形 → 补标题 id。
    /// 顺序不能换：清洗必须在补 id 之前，否则 md 里写死的 on* 会跟着标题一起进页面。
    /// </summary>
    public static class MarkdownRenderer
    {
        private static readonly Regex Checkbox = new Regex(
            @"<input\b[^>]*type\s*=\s*""checkbox""[^>]*>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex AlertOpenRegex = new Regex(
            @"<blockquote([^>]*)>\s*<p([^>]*)>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION|INFO|ABSTRACT|SUMMARY|TLDR|TODO|SUCCESS|CHECK|DONE|QUESTION|HELP|FAQ|FAILURE|FAIL|MISSING|DANGER|ERROR|BUG|EXAMPLE|QUOTE|CITE)\]([+-])?(?:[ \t]+([^\r\n<]+?))?(?:\s*<br\s*/?>\s*|\r?\n|</p>)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex MultiBlankLines = new Regex(
            @"\n{3,}", RegexOptions.Compiled);

        private static readonly Regex CloseStyleTag = new Regex(
            @"</style", RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly MarkdownPipeline Pipeline = new MarkdownPipelineBuilder()
            .UseEmphasisExtras()
            .UsePipeTables()
            .UseTaskLists()
            .UseFootnotes()
            .UseAutoLinks()
            .Use<WikiLinkExtension>()
            // 数学要排在 EmphasisExtras 之前处理（Markdig 内部按扩展优先级走），
            // 否则 $a^2$ 里的 ^ 会被当成上标语法吃掉。
            .UseMathematics()
            .Build();

        public static RenderedMarkdown Render(string markdown)
        {
            return Render(markdown, false);
        }

        public static RenderedMarkdown Render(string markdown, bool includeSourceLines)
        {
            return Render(markdown, includeSourceLines, 3);
        }

        /// <summary>
        /// 渲染 Markdown；<paramref name="includeSourceLines"/> 为 true 时给顶层块级元素注上
        /// <c>data-source-line</c>（0-based 源码行号），供分屏模式做精准行级双向滚动同步。
        /// <paramref name="tocMaxLevel"/> 控制大纲提取的最大标题层级（默认 3，宿主可传 2~6）。
        /// </summary>
        public static RenderedMarkdown Render(string markdown, bool includeSourceLines, int tocMaxLevel)
        {
            string input = markdown ?? string.Empty;
            FrontMatter frontMatter;
            string body = FrontMatter.Split(input, out frontMatter);
            int lineOffset = 0;
            if (includeSourceLines && frontMatter.Found)
            {
                string normalized = input.Replace("\r\n", "\n").Replace('\r', '\n');
                int bodyIdx = normalized.Length - body.Length;
                for (int i = 0; i < bodyIdx && i < normalized.Length; i++)
                    if (normalized[i] == '\n') lineOffset++;
            }

            string raw;
            try
            {
                if (includeSourceLines)
                {
                    MarkdownDocument mdDoc = Markdown.Parse(body, Pipeline);
                    foreach (Block block in mdDoc)
                    {
                        block.GetAttributes().AddPropertyIfNotExist(
                            "data-source-line",
                            (block.Line + lineOffset).ToString(CultureInfo.InvariantCulture));
                    }
                    using (var writer = new StringWriter())
                    {
                        var renderer = new HtmlRenderer(writer);
                        Pipeline.Setup(renderer);
                        renderer.Render(mdDoc);
                        writer.Flush();
                        raw = writer.ToString();
                    }
                }
                else
                {
                    raw = Markdown.ToHtml(body, Pipeline);
                }
            }
            catch (Exception ex)
            {
                // Markdig 对 >200 层嵌套会抛 ArgumentException（203 字节就能触发）。
                // 不能让它冒到全局 handler —— 那样文档打不开、也没有任何提示。
                return PlainFallback(body, frontMatter, ex);
            }

            // 任务列表要先生成字形再清洗：清洗器会丢弃 input（表单控件），
            // checkbox 必须在这之前换成 span。
            string clean = NormalizeTaskLists(raw);
            clean = HtmlSanitizer.Clean(clean);
            clean = TransformAlerts(clean);
            // 图注在消毒之后生成：插入的 figure/figcaption 都是静态标签，alt 已做 HTML 编码。
            clean = FigureCaptions.Wrap(clean);
            HeadingScan scan = HeadingAnchors.Process(clean, tocMaxLevel);
            // [TOC] / [[toc]] 需要标题 id，必须等 HeadingAnchors 处理完再回填。
            scan.Html = TocPlaceholder.Render(scan.Html, scan.Toc);

            // 信息卡放在正文最前面。它不属于 Markdown 语法，但读文档的人需要它。
            string card = frontMatter.ToHtml();
            string html = card.Length > 0 ? card + scan.Html : scan.Html;

            return new RenderedMarkdown
            {
                BodyHtml = html,
                Toc = scan.Toc,
                FrontMatter = frontMatter,
                Stats = ReadingStats.Analyze(body)
            };
        }

        /// <summary>
        /// 将 GitHub / Obsidian 风格提示块（含 13 类语义、自定义标题与 +/- 可折叠块）渲染为带图标的语义 Callout。
        /// </summary>
        public static string TransformAlerts(string html)
        {
            if (string.IsNullOrEmpty(html) || html.IndexOf("[!", StringComparison.Ordinal) < 0) return html;

            var sb = new StringBuilder(html.Length + 256);
            int cursor = 0;

            while (cursor < html.Length)
            {
                Match match = AlertOpenRegex.Match(html, cursor);
                if (!match.Success)
                {
                    sb.Append(html, cursor, html.Length - cursor);
                    break;
                }

                sb.Append(html, cursor, match.Index - cursor);

                string bqAttrs = match.Groups[1].Value;
                string pAttrs = match.Groups[2].Value;
                string rawKind = match.Groups[3].Value.ToLowerInvariant();
                string fold = match.Groups[4].Success ? match.Groups[4].Value : string.Empty;
                string customTitle = match.Groups[5].Success ? match.Groups[5].Value.Trim() : string.Empty;
                bool closedP = match.Value.EndsWith("</p>", StringComparison.OrdinalIgnoreCase);

                ResolveAlertMeta(rawKind, out string cssKind, out string defaultLabel, out string iconSvg);
                string titleText = customTitle.Length > 0 ? customTitle : defaultLabel;

                if (fold == "-" || fold == "+")
                {
                    int closeStart, closeEnd;
                    if (FindMatchingBlockquoteClose(html, match.Index + match.Length, out closeStart, out closeEnd))
                    {
                        string innerRest = html.Substring(match.Index + match.Length, closeStart - (match.Index + match.Length));
                        string bodyHtml = closedP ? innerRest : "<p" + pAttrs + ">" + innerRest;
                        string openAttr = fold == "+" ? " open" : string.Empty;

                        sb.Append("<details").Append(bqAttrs)
                          .Append(" class=\"md-alert md-alert-").Append(cssKind).Append(" md-alert-collapsible\"")
                          .Append(openAttr).Append('>')
                          .Append("<summary class=\"md-alert-title\"><span class=\"md-alert-icon\" aria-hidden=\"true\">")
                          .Append(iconSvg).Append("</span>").Append(titleText).Append("</summary>")
                          .Append("<div class=\"md-alert-body\">").Append(bodyHtml).Append("</div></details>");

                        cursor = closeEnd;
                        continue;
                    }
                }

                string titleHtml = "<p class=\"md-alert-title\"><span class=\"md-alert-icon\" aria-hidden=\"true\">"
                    + iconSvg + "</span>" + titleText + "</p>";
                string openBq = "<blockquote" + bqAttrs + " class=\"md-alert md-alert-" + cssKind + "\">" + titleHtml;
                sb.Append(closedP ? openBq : openBq + "<p" + pAttrs + ">");
                cursor = match.Index + match.Length;
            }

            return sb.ToString();
        }

        private static bool FindMatchingBlockquoteClose(string html, int startIndex, out int closeStart, out int closeEnd)
        {
            closeStart = -1;
            closeEnd = -1;
            int depth = 1;
            int pos = startIndex;
            while (pos < html.Length)
            {
                int lt = html.IndexOf('<', pos);
                if (lt < 0) return false;
                if (lt + 11 <= html.Length && string.Compare(html, lt, "<blockquote", 0, 11, StringComparison.OrdinalIgnoreCase) == 0)
                {
                    char next = lt + 11 < html.Length ? html[lt + 11] : '>';
                    if (next == '>' || char.IsWhiteSpace(next)) depth++;
                    pos = lt + 11;
                    continue;
                }
                if (lt + 12 <= html.Length && string.Compare(html, lt, "</blockquote", 0, 12, StringComparison.OrdinalIgnoreCase) == 0)
                {
                    int gt = html.IndexOf('>', lt + 12);
                    if (gt < 0) return false;
                    depth--;
                    if (depth == 0)
                    {
                        closeStart = lt;
                        closeEnd = gt + 1;
                        return true;
                    }
                    pos = gt + 1;
                    continue;
                }
                pos = lt + 1;
            }
            return false;
        }

        private static void ResolveAlertMeta(string rawKind, out string cssKind, out string label, out string iconSvg)
        {
            switch (rawKind)
            {
                case "tip":
                    cssKind = "tip";
                    label = "提示";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 1.5a4.5 4.5 0 0 0-2.6 8.17c.38.28.6.72.6 1.19V12h4v-1.14c0-.47.22-.91.6-1.19A4.5 4.5 0 0 0 8 1.5zM6 13.5a1 1 0 0 0 1 1h2a1 1 0 0 0 1-1V13H6v.5z\"/></svg>";
                    break;
                case "important":
                    cssKind = "important";
                    label = "重要";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M0 1.75C0 .784.784 0 1.75 0h12.5C15.216 0 16 .784 16 1.75v9.5A1.75 1.75 0 0 1 14.25 13H8.06l-2.573 2.573A1.458 1.458 0 0 1 3 14.543V13H1.75A1.75 1.75 0 0 1 0 11.25zM7.25 3.5v4h1.5v-4zm0 5.5v1.5h1.5V9z\"/></svg>";
                    break;
                case "warning":
                    cssKind = "warning";
                    label = "注意";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M6.457 1.047c.659-1.234 2.427-1.234 3.086 0l6.082 11.378A1.75 1.75 0 0 1 14.082 15H1.918a1.75 1.75 0 0 1-1.543-2.575zM7.25 5v4h1.5V5zm0 5.5V12h1.5v-1.5z\"/></svg>";
                    break;
                case "caution":
                case "danger":
                case "error":
                    cssKind = "caution";
                    label = rawKind == "danger" ? "危险" : rawKind == "error" ? "错误" : "警告";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M4.47.22A.75.75 0 0 1 5 0h6c.2 0 .39.08.53.22l4.25 4.25c.14.14.22.33.22.53v6a.75.75 0 0 1-.22.53l-4.25 4.25a.75.75 0 0 1-.53.22H5a.75.75 0 0 1-.53-.22L.22 11.53A.75.75 0 0 1 0 11V5c0-.2.08-.39.22-.53zM7.25 4v4.5h1.5V4zm0 6v1.5h1.5V10z\"/></svg>";
                    break;
                case "success":
                case "check":
                case "done":
                    cssKind = "tip";
                    label = "完成";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0zm3.78 5.22a.75.75 0 0 0-1.06 0L7 8.94 5.28 7.22a.75.75 0 0 0-1.06 1.06l2.25 2.25a.75.75 0 0 0 1.06 0l4.25-4.25a.75.75 0 0 0 0-1.06z\"/></svg>";
                    break;
                case "question":
                case "help":
                case "faq":
                    cssKind = "warning";
                    label = "疑问";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0zm0 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2zm.25-7.5C6.5 3.5 5.5 4.5 5.5 6h1.5c0-.6.45-1.1 1.2-1.1.7 0 1.15.4 1.15.95 0 .45-.25.75-.8 1.1-.8.5-1.3 1.05-1.3 2.05v.5h1.5v-.4c0-.6.3-.95.95-1.35.75-.45 1.3-1.05 1.3-2 0-1.35-1.1-2.25-2.75-2.25z\"/></svg>";
                    break;
                case "failure":
                case "fail":
                case "missing":
                case "bug":
                    cssKind = "caution";
                    label = rawKind == "bug" ? "缺陷" : "失败";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0zm2.78 5.22a.75.75 0 0 0-1.06 0L8 6.94 6.28 5.22a.75.75 0 0 0-1.06 1.06L6.94 8 5.22 9.72a.75.75 0 1 0 1.06 1.06L8 9.06l1.72 1.72a.75.75 0 1 0 1.06-1.06L9.06 8l1.72-1.72a.75.75 0 0 0 0-1.06z\"/></svg>";
                    break;
                case "abstract":
                case "summary":
                case "tldr":
                case "todo":
                case "info":
                    cssKind = "note";
                    label = rawKind == "todo" ? "待办" : rawKind == "info" ? "信息" : "摘要";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0zm-.75 4.5v1.5h1.5V4.5zm0 3V12h1.5V7.5z\"/></svg>";
                    break;
                case "example":
                    cssKind = "important";
                    label = "示例";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M2 2.5A1.5 1.5 0 0 1 3.5 1h9A1.5 1.5 0 0 1 14 2.5v11a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 2 13.5v-11zm2.5 2v1.5h7V4.5h-7zm0 3v1.5h7V7.5h-7zm0 3V12h5v-1.5h-5z\"/></svg>";
                    break;
                case "quote":
                case "cite":
                    cssKind = "quote";
                    label = "引用";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M3.5 3A2.5 2.5 0 0 0 1 5.5v3A2.5 2.5 0 0 0 3.5 11H5v.5A1.5 1.5 0 0 1 3.5 13H2.75a.75.75 0 0 0 0 1.5h.75a3 3 0 0 0 3-3V5.5A2.5 2.5 0 0 0 4 3h-.5zm8 0A2.5 2.5 0 0 0 9 5.5v3A2.5 2.5 0 0 0 11.5 11H13v.5a1.5 1.5 0 0 1-1.5 1.5h-.75a.75.75 0 0 0 0 1.5h.75a3 3 0 0 0 3-3V5.5A2.5 2.5 0 0 0 12 3h-.5z\"/></svg>";
                    break;
                default:
                    cssKind = "note";
                    label = "备注";
                    iconSvg = "<svg viewBox=\"0 0 16 16\" width=\"15\" height=\"15\" fill=\"currentColor\"><path d=\"M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0zm-.75 4.5v1.5h1.5V4.5zm0 3V12h1.5V7.5z\"/></svg>";
                    break;
            }
        }

        /// <summary>渲染失败时退回纯文本，至少还能读内容。</summary>
        private static RenderedMarkdown PlainFallback(string body, FrontMatter frontMatter, Exception error)
        {
            string escaped = WebUtility.HtmlEncode(body ?? string.Empty);
            return new RenderedMarkdown
            {
                BodyHtml = "<p class=\"render-error\">这篇文档的结构过于复杂（可能是深层嵌套），已按纯文本显示。</p>"
                           + "<pre class=\"plain-fallback\">" + escaped + "</pre>",
                Toc = new List<TocItem>(),
                FrontMatter = frontMatter,
                Error = error == null ? "渲染失败" : error.Message
            };
        }

        /// <summary>只出 html 片段，不包整页。</summary>
        public static string RenderBody(string markdown)
        {
            return Render(markdown).BodyHtml;
        }

        /// <summary>把 GFM 的 input checkbox 换成 ☐ / ☑，附带顺序索引供阅读态交互勾选。</summary>
        public static string NormalizeTaskLists(string html)
        {
            if (string.IsNullOrEmpty(html)) return string.Empty;
            if (html.IndexOf("checkbox", StringComparison.OrdinalIgnoreCase) < 0) return html;
            int idx = 0;
            return Checkbox.Replace(html, match =>
            {
                bool done = match.Value.IndexOf("checked", StringComparison.OrdinalIgnoreCase) >= 0;
                int current = idx++;
                return done
                    ? "<span class=\"task-box done\" data-task-index=\"" + current + "\" role=\"checkbox\" aria-checked=\"true\">\u2611</span>"
                    : "<span class=\"task-box todo\" data-task-index=\"" + current + "\" role=\"checkbox\" aria-checked=\"false\">\u2610</span>";
            });
        }

        /// <summary>整页 html（样式与脚本全部内联，零远程引用）。</summary>
        public static string BuildPage(RenderedMarkdown doc, PageOptions options)
        {
            if (options == null) options = new PageOptions();
            if (doc == null) doc = new RenderedMarkdown { BodyHtml = string.Empty, Toc = new List<TocItem>() };

            int fontSize = options.FontSize <= 0 ? 16 : options.FontSize;
            string title = string.IsNullOrWhiteSpace(options.Title) ? "Markdown" : options.Title;

            // 主题变量定义在 <html data-theme=...> 上，body 继承。
            // 这样正文两侧的画布（由 <html> 绘制）和 body 一定同色 —— 只给 body 上色会露出白边。
            MarkdownTheme theme = MarkdownThemes.Resolve(options.ThemeId) ?? MarkdownThemes.ForMode(options.DarkTheme);
            string mode = theme.IsDark ? "dark" : "light";

            // 页面模式跟明暗那套 data-mode 是两回事，别混用。
            string pageMode = options.Mode == "split" || options.Mode == "ir" ? options.Mode : "read";

            // 内联脚本用 nonce 放行。HtmlSanitizer 是正则黑名单，天然有绕过空间；
            // 把 script-src 从 'unsafe-inline' 收紧成 nonce，等于给清洗再加一道硬保险。
            string nonce = Convert.ToBase64String(RandomNumberGenerator.GetBytes(18));

            string bodyClass = options.ForExport ? "for-export" : string.Empty;
            if (!string.IsNullOrWhiteSpace(options.BodyClass))
                bodyClass = bodyClass.Length == 0 ? options.BodyClass.Trim() : bodyClass + " " + options.BodyClass.Trim();

            // 阅读态一个字都不动：模式 class 只在编辑态加，老页面能逐字节对上。
            if (pageMode == "split")
                bodyClass = bodyClass.Length == 0 ? "mode-split" : bodyClass + " mode-split";
            else if (pageMode == "ir")
                bodyClass = bodyClass.Length == 0 ? "mode-ir" : bodyClass + " mode-ir";

            if (options.CjkAutoSpace)
                bodyClass = bodyClass.Length == 0 ? "cjk-autospace" : bodyClass + " cjk-autospace";
            if (options.CodeLineNumbers)
                bodyClass = bodyClass.Length == 0 ? "code-line-numbers" : bodyClass + " code-line-numbers";

            // 第三方库（KaTeX / Mermaid / highlight.js）从虚拟域按需加载：
            // 内联进每一页会把每篇文档都拖上 3MB，而绝大多数文档根本用不到它们。
            string vendorBase = null;
            string vendorOrigin = null;
            if (!string.IsNullOrWhiteSpace(options.VendorBase))
            {
                vendorBase = options.VendorBase.TrimEnd('/') + "/";
                try { vendorOrigin = new Uri(vendorBase).GetLeftPart(UriPartial.Authority); }
                catch (UriFormatException) { vendorBase = null; vendorOrigin = null; }
            }

            // 阅读器页面可选外链核心静态资源（style.css / themes.css / app.js），大幅缩小每次落盘 HTML
            // 体积（~210KB → ~几 KB）并让 Chromium 复用磁盘缓存与 V8 CodeCache。导出页始终保持内联。
            string assetsBase = null;
            string assetsOrigin = null;
            if (!options.ForExport && !string.IsNullOrWhiteSpace(options.AssetsBase))
            {
                assetsBase = options.AssetsBase.TrimEnd('/') + "/";
                try { assetsOrigin = new Uri(assetsBase).GetLeftPart(UriPartial.Authority); }
                catch (UriFormatException) { assetsBase = null; assetsOrigin = null; }
            }
            string assetsQuery = string.IsNullOrWhiteSpace(options.AssetsVersion)
                ? string.Empty
                : "?v=" + Uri.EscapeDataString(options.AssetsVersion.Trim());

            int estimatedCap = (assetsBase != null ? 8 * 1024 : 144 * 1024)
                + (doc.BodyHtml != null ? doc.BodyHtml.Length : 0)
                + (options.SourceText != null ? options.SourceText.Length : 0);
            var sb = new StringBuilder(estimatedCap);
            sb.Append("<!DOCTYPE html>\r\n<html lang=\"zh-CN\" data-theme=\"").Append(WebUtility.HtmlEncode(theme.Id))
              .Append("\" data-mode=\"").Append(mode).Append("\">\r\n<head>\r\n");
            sb.Append("<meta charset=\"utf-8\">\r\n");
            sb.Append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\r\n");
            sb.Append("<title>").Append(WebUtility.HtmlEncode(title)).Append("</title>\r\n");

            var origins = new List<string>();
            if (!string.IsNullOrEmpty(options.ContentOrigin))
            {
                origins.Add(options.ContentOrigin.TrimEnd('/'));
                if (options.ExtraOrigins != null)
                {
                    foreach (var extra in options.ExtraOrigins)
                    {
                        if (string.IsNullOrWhiteSpace(extra)) continue;
                        string trimmed = extra.TrimEnd('/');
                        if (!origins.Contains(trimmed)) origins.Add(trimmed);
                    }
                }
            }

            // 合并允许加载样式与脚本的静态源（去重，避免同为 https://mdviewer.tmp 时写两遍）
            var staticOrigins = new List<string>(2);
            if (vendorOrigin != null) staticOrigins.Add(vendorOrigin);
            if (assetsOrigin != null && !staticOrigins.Contains(assetsOrigin)) staticOrigins.Add(assetsOrigin);
            string staticOriginList = staticOrigins.Count > 0 ? " " + string.Join(" ", staticOrigins.ToArray()) : string.Empty;

            // 有 ContentOrigin = 阅读器里的页面，最严格；没有 = 导出给别人看的页面，
            // 只锁脚本，图片/字体照常放行（导出的 md 经常挂着在线图片）。
            sb.Append("<meta http-equiv=\"Content-Security-Policy\" content=\"");
            if (origins.Count > 0)
            {
                sb.Append("default-src 'none'; base-uri 'none'; img-src ");
                sb.Append(WebUtility.HtmlEncode(string.Join(" ", origins.ToArray())));
                sb.Append(" data:; style-src 'unsafe-inline'").Append(staticOriginList);
                sb.Append("; font-src data:");
                if (vendorOrigin != null) sb.Append(' ').Append(vendorOrigin);
                sb.Append("; ");
            }
            else
            {
                sb.Append("base-uri 'none'; ");
            }
            sb.Append("script-src 'nonce-").Append(nonce).Append('\'').Append(staticOriginList);
            sb.Append(";\">\r\n");

            // IR 模式由 Vditor 接管正文：它的样式表先加载，MdViewer 的 style.css 后加载，
            // 这样主题适配规则（文件末尾的 vditor 段）能盖住 Vditor 自带的硬编码颜色。
            bool irEditor = pageMode == "ir" && vendorBase != null;
            if (irEditor)
                sb.Append("<link rel=\"stylesheet\" href=\"").Append(WebUtility.HtmlEncode(vendorBase))
                  .Append("vditor/dist/index.css\">\r\n");

            if (assetsBase != null)
            {
                string encodedAssets = WebUtility.HtmlEncode(assetsBase);
                sb.Append("<link rel=\"stylesheet\" href=\"").Append(encodedAssets)
                  .Append("style.css").Append(assetsQuery).Append("\">\r\n");
                if (MarkdownThemes.HasThemes)
                    sb.Append("<link rel=\"stylesheet\" href=\"").Append(encodedAssets)
                      .Append("themes.css").Append(assetsQuery).Append("\">\r\n");
            }
            else
            {
                sb.Append("<style>\r\n").Append(Assets.StyleCss).Append("\r\n</style>\r\n");

                // 主题变量由 themes.json 单一数据源生成，放在排版骨架之后（打印浅色覆盖也在里面）。
                if (!string.IsNullOrEmpty(MarkdownThemes.Css))
                    sb.Append("<style>\r\n").Append(MarkdownThemes.Css).Append("\r\n</style>\r\n");
            }

            // 数学公式的样式表必须在 style.css 之后（KaTeX 自带一套排版规则）
            if (options.IncludeMath && vendorBase != null)
                sb.Append("<link rel=\"stylesheet\" href=\"").Append(WebUtility.HtmlEncode(vendorBase))
                  .Append("vditor/dist/js/katex/katex.min.css\">\r\n");

            // 用户皮肤排在最后：它要能盖掉主题变量，同时防止 </style> 逃出样式块
            if (!string.IsNullOrWhiteSpace(options.CustomCss))
            {
                string safeCss = CloseStyleTag.Replace(options.CustomCss, "<\\/style");
                sb.Append("<style>\r\n").Append(safeCss).Append("\r\n</style>\r\n");
            }

            sb.Append("</head>\r\n");

            // 字号与栏宽走 body 的内联变量：宿主改这两个值只要 postMessage，不用重新渲染整页
            string widthValue = options.ContentWidth > 0
                ? options.ContentWidth.ToString(CultureInfo.InvariantCulture) + "px"
                : "none";

            sb.Append("<body");
            if (bodyClass.Length > 0) sb.Append(" class=\"").Append(WebUtility.HtmlEncode(bodyClass)).Append('"');
            if (!string.IsNullOrWhiteSpace(options.DocId))
                sb.Append(" data-doc-id=\"").Append(WebUtility.HtmlEncode(options.DocId)).Append('"');
            sb.Append(" style=\"--md-font-size:").Append(fontSize.ToString(CultureInfo.InvariantCulture)).Append("px;");
            sb.Append("--content-width:").Append(widthValue).Append(';');
            if (options.LineHeight >= 1.3 && options.LineHeight <= 2.2)
                sb.Append("--line-height:").Append(options.LineHeight.ToString("0.00", CultureInfo.InvariantCulture)).Append(';');
            if (options.ParagraphSpacing >= 0.5 && options.ParagraphSpacing <= 2.0)
                sb.Append("--para-spacing:").Append(options.ParagraphSpacing.ToString("0.00", CultureInfo.InvariantCulture)).Append("em;");

            // 字体只在用户真的选过时才写：留空就让 css 的默认栈和「标题跟随正文」的继承规则生效。
            // style 属性用双引号包着，所以字体名一律用单引号，避免把属性截断。
            string bodyFont = PageOptions.FontStack(options.FontBody,
                "'Microsoft YaHei UI', 'Microsoft YaHei', -apple-system, 'Segoe UI', sans-serif");
            if (bodyFont != null) sb.Append("--font-body:").Append(bodyFont).Append(';');

            string codeFont = PageOptions.FontStack(options.FontCode,
                "Consolas, 'Cascadia Mono', 'Cascadia Code', monospace");
            if (codeFont != null) sb.Append("--font-code:").Append(codeFont).Append(';');

            string headingFont = PageOptions.FontStack(options.FontHeading, null);
            if (headingFont != null) sb.Append("--font-heading:").Append(headingFont).Append(';');

            // 先把 style 属性闭合，再加 data-editable / data-vendor-base / data-doc-origin / 懒加载标记
            sb.Append('"');
            if (pageMode == "split" || pageMode == "ir") sb.Append(" data-editable=\"1\"");
            if (vendorBase != null && !options.ForExport)
                sb.Append(" data-vendor-base=\"").Append(WebUtility.HtmlEncode(vendorBase)).Append('"');
            if (assetsBase != null && !options.ForExport)
            {
                sb.Append(" data-assets-base=\"").Append(WebUtility.HtmlEncode(assetsBase)).Append('"');
                if (!string.IsNullOrWhiteSpace(options.AssetsVersion))
                    sb.Append(" data-assets-version=\"").Append(WebUtility.HtmlEncode(options.AssetsVersion.Trim())).Append('"');
            }
            if (!string.IsNullOrWhiteSpace(options.ContentOrigin) && (pageMode == "ir" || pageMode == "split"))
                sb.Append(" data-doc-origin=\"").Append(WebUtility.HtmlEncode(options.ContentOrigin.TrimEnd('/') + "/")).Append('"');
            bool lazyVendors = options.LazyVendorScripts && pageMode == "read" && !options.ForExport && vendorBase != null;
            if (lazyVendors)
            {
                if (options.IncludeMath) sb.Append(" data-need-math=\"1\"");
                if (options.IncludeMermaid) sb.Append(" data-need-mermaid=\"1\"");
                if (options.IncludeCodeHighlight) sb.Append(" data-need-hljs=\"1\"");
            }
            if (options.InitialScrollRatio > 0.001 && options.InitialScrollRatio <= 1.0 && !options.ForExport)
            {
                sb.Append(" data-initial-scroll=\"")
                  .Append(options.InitialScrollRatio.ToString("0.####", CultureInfo.InvariantCulture))
                  .Append('"');
            }
            sb.Append(">\r\n");

            if (pageMode == "split")
            {
                // 左侧源码就是 textarea，不引 Monaco / CodeMirror。
                // 开头多塞一个换行：HTML 解析器会吞掉 textarea 的第一个换行，
                // 这样文档本身以换行开头时也不会被吃掉。
                sb.Append("<div class=\"editor-split\">\r\n");
                sb.Append("<div class=\"source-pane\">\r\n");
                sb.Append("<textarea id=\"source\" spellcheck=\"false\" wrap=\"soft\" aria-label=\"Markdown 源码\">\r\n")
                  .Append(WebUtility.HtmlEncode(options.SourceText ?? string.Empty)).Append("</textarea>\r\n");
                sb.Append("<div id=\"split-grip\" title=\"拖动调整左右比例\"></div>\r\n");
                sb.Append("</div>\r\n");
                sb.Append("<div class=\"markdown-body\">\r\n").Append(doc.BodyHtml).Append("\r\n</div>\r\n");
                sb.Append("</div>\r\n");
            }
            else if (pageMode == "ir")
            {
                // 单屏即时渲染：正文就是编辑面，由 Vditor 直接在渲染后的文字上编辑，
                // 不再把段落换成 textarea 源码框。隐藏的 #source 仍是宿主读写源码的唯一通道，
                // 保存 / 图片链路跟分屏完全一致。vendor 没就绪时退回 Markdig 只读正文。
                sb.Append("<div class=\"editor-ir\">\r\n");
                sb.Append("<div class=\"ir-tip\">直接编辑 · 输入 Markdown 标记即时渲染 · Ctrl+S 保存 · 粘贴图片自动存附件</div>\r\n");
                if (irEditor)
                {
                    sb.Append("<div id=\"vditor\" class=\"markdown-body ir-body\"></div>\r\n");
                }
                else
                {
                    sb.Append("<div class=\"markdown-body ir-body\">\r\n").Append(doc.BodyHtml).Append("\r\n</div>\r\n");
                }
                sb.Append("<textarea id=\"source\" class=\"ir-source\" spellcheck=\"false\" wrap=\"off\" aria-label=\"Markdown 源码\">\r\n")
                  .Append(WebUtility.HtmlEncode(options.SourceText ?? string.Empty)).Append("</textarea>\r\n");
                sb.Append("</div>\r\n");
            }
            else
            {
                sb.Append("<div class=\"markdown-body\">\r\n").Append(doc.BodyHtml).Append("\r\n</div>\r\n");
                if (!options.ForExport)
                    sb.Append("<aside id=\"mini-toc\" aria-label=\"迷你大纲\" class=\"mini-toc-hidden\"></aside>\r\n");
            }

            // 外部库使用 defer 非阻塞并行解析，并在 DOMContentLoaded 前按声明顺序执行；
            // 阅读态启用 LazyVendorScripts 时，大体积库（highlight 1MB / mermaid 2.5MB / katex 270KB）
            // 延后到首帧之后动态加载，避免把首屏 DOMContentLoaded 拖慢 200~400ms。
            if (irEditor)
                sb.Append("<script defer src=\"").Append(WebUtility.HtmlEncode(vendorBase))
                  .Append("vditor/dist/index.min.js\"></script>\r\n");
            if (!lazyVendors)
            {
                if (options.IncludeMath && vendorBase != null)
                    sb.Append("<script defer src=\"").Append(WebUtility.HtmlEncode(vendorBase))
                      .Append("vditor/dist/js/katex/katex.min.js\"></script>\r\n");
                if (options.IncludeMermaid && vendorBase != null)
                    sb.Append("<script defer src=\"").Append(WebUtility.HtmlEncode(vendorBase))
                      .Append("mermaid/mermaid.min.js\"></script>\r\n");
                if (options.IncludeCodeHighlight && vendorBase != null)
                    sb.Append("<script defer src=\"").Append(WebUtility.HtmlEncode(vendorBase))
                      .Append("vditor/dist/js/highlight.js/highlight.min.js\"></script>\r\n");
            }

            if (assetsBase != null)
            {
                string encAssets = WebUtility.HtmlEncode(assetsBase);
                sb.Append("<script defer src=\"").Append(encAssets)
                  .Append("app.js").Append(assetsQuery).Append("\"></script>\r\n");
                if (pageMode == "split" || pageMode == "ir")
                {
                    sb.Append("<script defer src=\"").Append(encAssets)
                      .Append("app-editor.js").Append(assetsQuery).Append("\"></script>\r\n");
                    sb.Append("<script defer src=\"").Append(encAssets)
                      .Append("app-extras.js").Append(assetsQuery).Append("\"></script>\r\n");
                }
            }
            else
            {
                sb.Append("<script nonce=\"").Append(nonce).Append("\">\r\n").Append(Assets.AppJs).Append("\r\n</script>\r\n");
                if (pageMode == "split" || pageMode == "ir")
                    sb.Append("<script nonce=\"").Append(nonce).Append("\">\r\n").Append(Assets.AppEditorJs).Append("\r\n</script>\r\n");
                if (!options.ForExport)
                    sb.Append("<script nonce=\"").Append(nonce).Append("\">\r\n").Append(Assets.AppExtrasJs).Append("\r\n</script>\r\n");
            }
            sb.Append("</body>\r\n</html>\r\n");
            return sb.ToString();
        }

        /// <summary>md 的纯文本版本（WebView2 缺失时降级显示用）。</summary>
        public static string ToPlainText(string markdown)
        {
            string html;
            try
            {
                html = Markdown.ToHtml(markdown ?? string.Empty, Pipeline);
            }
            catch (Exception)
            {
                return (markdown ?? string.Empty).Trim();
            }
            string text = HtmlSanitizer.ToPlainText(html);
            text = text.Replace("\r\n", "\n").Replace('\r', '\n');
            text = MultiBlankLines.Replace(text, "\n\n");
            return text.Trim();
        }
    }
}
