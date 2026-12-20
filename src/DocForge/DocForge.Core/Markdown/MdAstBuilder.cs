using System;
using System.Collections.Generic;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Markdig;
using Markdig.Extensions.Yaml;
using Markdig.Syntax;
using Markdig.Syntax.Inlines;

namespace DocForge.Core.Markdown
{
    public sealed class HeadingEntry
    {
        public int Level { get; set; }
        public string Text { get; set; } = string.Empty;
        public string BookmarkName { get; set; } = string.Empty;
    }

    public sealed class MermaidBlockInfo
    {
        public string Key { get; set; } = string.Empty;
        public string Source { get; set; } = string.Empty;
    }

    public static class MdAstBuilder
    {
        private static readonly MarkdownPipeline Pipeline = new MarkdownPipelineBuilder()
            .UseAdvancedExtensions()
            .UseYamlFrontMatter()
            .Build();

        public static MarkdownDocument Parse(string markdown, out FrontMatter frontMatter)
        {
            string body = FrontMatterParser.Split(markdown ?? string.Empty, out frontMatter);
            var doc = Markdig.Markdown.Parse(body, Pipeline);

            // 若未指定 Front Matter 标题，回退提取第一个 H1 作为文档标题建议（不移除正文 H1）
            if (string.IsNullOrWhiteSpace(frontMatter.Title))
            {
                var firstH1 = doc.Descendants<HeadingBlock>().FirstOrDefault(h => h.Level == 1);
                if (firstH1 != null)
                {
                    string h1Text = ExtractPlainText(firstH1.Inline);
                    if (!string.IsNullOrWhiteSpace(h1Text))
                        frontMatter.Values["_inferredTitle"] = h1Text.Trim();
                }
            }

            return doc;
        }

        public static List<HeadingEntry> ExtractHeadings(MarkdownDocument doc, int maxLevel = 3)
        {
            var list = new List<HeadingEntry>();
            int seq = 1;
            foreach (var heading in doc.Descendants<HeadingBlock>())
            {
                if (heading.Level < 1 || heading.Level > maxLevel) continue;
                string text = ExtractPlainText(heading.Inline).Trim();
                if (text.Length == 0) continue;
                list.Add(new HeadingEntry
                {
                    Level = heading.Level,
                    Text = text,
                    BookmarkName = $"_DocForge_Toc_{seq++}"
                });
            }
            return list;
        }

        public static List<MermaidBlockInfo> ExtractMermaidBlocks(MarkdownDocument doc)
        {
            var list = new List<MermaidBlockInfo>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var block in doc.Descendants<FencedCodeBlock>())
            {
                if (!IsMermaidBlock(block)) continue;
                string code = ReadCodeBlockText(block);
                if (string.IsNullOrWhiteSpace(code)) continue;
                string key = ComputeMermaidKey(code);
                if (seen.Add(key))
                {
                    list.Add(new MermaidBlockInfo { Key = key, Source = code });
                }
            }
            return list;
        }

        public static bool IsMermaidBlock(FencedCodeBlock block)
        {
            string info = (block?.Info ?? string.Empty).Trim();
            if (info.Length == 0) return false;
            int space = info.IndexOf(' ');
            string lang = space > 0 ? info.Substring(0, space) : info;
            return string.Equals(lang, "mermaid", StringComparison.OrdinalIgnoreCase);
        }

        public static string ReadCodeBlockText(CodeBlock block) => ReadLeafBlockText(block);

        public static string ReadLeafBlockText(LeafBlock block)
        {
            if (block == null) return string.Empty;
            var lines = block.Lines;
            var sb = new StringBuilder();
            for (int i = 0; i < lines.Count; i++)
            {
                if (i > 0) sb.Append('\n');
                sb.Append(lines.Lines[i].Slice.ToString());
            }
            return sb.ToString();
        }

        public static string ComputeMermaidKey(string code)
        {
            byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes((code ?? string.Empty).Trim()));
            return Convert.ToHexString(hash).Substring(0, 16);
        }

        public static string ExtractPlainText(ContainerInline inline)
        {
            if (inline == null) return string.Empty;
            var sb = new StringBuilder();
            foreach (var child in inline)
            {
                switch (child)
                {
                    case LiteralInline lit:
                        sb.Append(lit.Content.ToString());
                        break;
                    case CodeInline code:
                        sb.Append(code.Content);
                        break;
                    case LineBreakInline:
                        sb.Append(' ');
                        break;
                    case ContainerInline nested:
                        sb.Append(ExtractPlainText(nested));
                        break;
                    case HtmlEntityInline entity:
                        sb.Append(entity.Transcoded.ToString());
                        break;
                }
            }
            return sb.ToString();
        }
    }
}
