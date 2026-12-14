using System.Net;
using Markdig;
using Markdig.Helpers;
using Markdig.Parsers;
using Markdig.Parsers.Inlines;
using Markdig.Renderers;
using Markdig.Renderers.Html;
using Markdig.Syntax;
using Markdig.Syntax.Inlines;

namespace MdViewer.Core
{
    /// <summary>Markdown 里的 [[目标]] / [[目标|别名]] 内联节点。</summary>
    public sealed class WikiLinkInline : LeafInline
    {
        public string Target { get; set; }
        public string Label { get; set; }
    }

    /// <summary>
    /// 解析 [[...]]。放在普通 LinkInlineParser 之前，避免双中括号被当成普通链接。
    /// 代码块 / 行内代码不会进入 inline parser，所以示例文本不会被误改。
    /// </summary>
    public sealed class WikiLinkParser : InlineParser
    {
        public WikiLinkParser()
        {
            OpeningCharacters = new[] { '[' };
        }

        public override bool Match(InlineProcessor processor, ref StringSlice slice)
        {
            if (slice.CurrentChar != '[' || slice.PeekChar(1) != '[') return false;

            int start = slice.Start;
            int end = -1;
            for (int i = start + 2; i + 1 <= slice.End; i++)
            {
                char ch = slice.Text[i];
                if (ch == '\r' || ch == '\n') return false;
                if (ch == ']' && slice.Text[i + 1] == ']')
                {
                    end = i;
                    break;
                }
            }
            if (end < 0) return false;

            string inner = slice.Text.Substring(start + 2, end - start - 2).Trim();
            if (inner.Length == 0) return false;

            string target = inner;
            string label = inner;
            int pipe = inner.IndexOf('|');
            if (pipe >= 0)
            {
                target = inner.Substring(0, pipe).Trim();
                label = inner.Substring(pipe + 1).Trim();
            }
            if (target.Length == 0) return false;
            // [[toc]] 留给正文目录占位符，别把它当 Wiki 文档链接。
            if (pipe < 0 && string.Equals(target, "toc", System.StringComparison.OrdinalIgnoreCase))
                return false;
            if (label.Length == 0) label = target;
            if (pipe < 0)
            {
                // [[目标#标题]] 默认显示成「目标 › 标题」，比原始 # 语法更好读。
                int hash = label.IndexOf('#');
                if (hash > 0 && hash < label.Length - 1)
                    label = label.Substring(0, hash).Trim() + " › " + label.Substring(hash + 1).Trim();
            }

            processor.Inline = new WikiLinkInline
            {
                Target = target,
                Label = label,
                Span = processor.GetSourcePositionFromLocalSpan(new SourceSpan(start, end + 1))
            };
            slice.Start = end + 2;
            return true;
        }
    }

    public sealed class WikiLinkRenderer : HtmlObjectRenderer<WikiLinkInline>
    {
        protected override void Write(HtmlRenderer renderer, WikiLinkInline link)
        {
            renderer.Write("<a class=\"wiki-link\" href=\"#\" data-wiki=\"");
            renderer.Write(WebUtility.HtmlEncode(link.Target ?? string.Empty));
            renderer.Write("\">");
            renderer.Write(WebUtility.HtmlEncode(link.Label ?? string.Empty));
            renderer.Write("</a>");
        }
    }

    public sealed class WikiLinkExtension : IMarkdownExtension
    {
        public void Setup(MarkdownPipelineBuilder pipeline)
        {
            if (!pipeline.InlineParsers.Contains<WikiLinkParser>())
                pipeline.InlineParsers.InsertBefore<LinkInlineParser>(new WikiLinkParser());
        }

        public void Setup(MarkdownPipeline pipeline, IMarkdownRenderer renderer)
        {
            if (renderer is HtmlRenderer html)
                html.ObjectRenderers.Add(new WikiLinkRenderer());
        }
    }
}
