using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using DocForge.Core.Config;
using DocForge.Core.Markdown;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Wordprocessing;
using Markdig.Extensions.Tables;
using Markdig.Extensions.TaskLists;
using Markdig.Syntax;
using Markdig.Syntax.Inlines;
using A = DocumentFormat.OpenXml.Drawing;
using DW = DocumentFormat.OpenXml.Drawing.Wordprocessing;
using MdTable = Markdig.Extensions.Tables.Table;
using MdTableCell = Markdig.Extensions.Tables.TableCell;
using MdTableRow = Markdig.Extensions.Tables.TableRow;
using PIC = DocumentFormat.OpenXml.Drawing.Pictures;
using WpTable = DocumentFormat.OpenXml.Wordprocessing.Table;
using WpTableCell = DocumentFormat.OpenXml.Wordprocessing.TableCell;
using WpTableRow = DocumentFormat.OpenXml.Wordprocessing.TableRow;

namespace DocForge.Core.Docx
{
    public sealed class ComposeOptions
    {
        public string SourceDirectory { get; set; } = string.Empty;
        public string FallbackTitle { get; set; } = "技术交付文档";
        public string TargetCustomerName { get; set; } = string.Empty;
        public bool IncludeCover { get; set; } = true;
        public bool IncludeToc { get; set; } = true;
        public bool RenderMermaid { get; set; } = true;
        public IMermaidRenderer MermaidRenderer { get; set; }
    }

    public sealed class ComposeResult
    {
        public byte[] DocxBytes { get; set; } = Array.Empty<byte>();
        public FrontMatter FrontMatter { get; set; } = new FrontMatter();
        public Dictionary<string, MermaidRenderResult> MermaidCache { get; set; } = new Dictionary<string, MermaidRenderResult>(StringComparer.Ordinal);
        public int EmbeddedImageCount { get; set; }
        public int MermaidTotalCount { get; set; }
        public int MermaidRenderedCount { get; set; }
        public int MermaidFallbackCount { get; set; }
        public List<string> Warnings { get; set; } = new List<string>();
    }

    /// <summary>
    /// Markdig AST → 原生 OpenXML WordprocessingML (.docx) 合成器。
    /// 支持 .dotx 母版克隆、Front Matter 封面填充、带预览缓存的 Word 目录域、
    /// 标题书签、GFM 自适应列宽斑马纹表格、代码块容器、Callout 警示框、多级列表、本地图片与离线 Mermaid 图嵌入。
    /// </summary>
    public sealed class OoxmlComposer
    {
        private const long EmusPerTwip = 635L;
        private const long EmusPerPixel96Dpi = 9525L;
        private const long MaxImageWidthEmus = (long)DefaultTemplateBuilder.PrintableWidthTwips * EmusPerTwip;
        private const long MaxImageHeightEmus = 7132320L; // ~7.8 inches

        private static readonly Regex CalloutRegex = new Regex(
            @"^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:\s+(.*))?$",
            RegexOptions.Compiled | RegexOptions.IgnoreCase);

        public async Task<ComposeResult> ComposeAsync(
            string markdown,
            TemplateEntry template,
            ComposeOptions options = null,
            CancellationToken ct = default)
        {
            var opts = options ?? new ComposeOptions();
            var tplEntry = template ?? TemplateStore.CreateBuiltInDefault();
            var manifest = tplEntry.Manifest ?? new TemplateManifest();

            var ast = MdAstBuilder.Parse(markdown ?? string.Empty, out var fm);
            var headings = MdAstBuilder.ExtractHeadings(ast, maxLevel: 3);
            var mermaidBlocks = MdAstBuilder.ExtractMermaidBlocks(ast);

            var result = new ComposeResult
            {
                FrontMatter = fm,
                MermaidTotalCount = mermaidBlocks.Count
            };

            // 预渲染 Mermaid 图（失败时清晰记录原因并降级保留源码块）
            if (mermaidBlocks.Count > 0)
            {
                if (opts.RenderMermaid && opts.MermaidRenderer != null)
                {
                    foreach (var mb in mermaidBlocks)
                    {
                        ct.ThrowIfCancellationRequested();
                        MermaidRenderResult rendered;
                        try
                        {
                            rendered = await opts.MermaidRenderer.RenderAsync(mb.Source, new MermaidRenderOptions(), ct);
                        }
                        catch (Exception ex)
                        {
                            rendered = MermaidRenderResult.Fail(ex.Message);
                        }

                        result.MermaidCache[mb.Key] = rendered;
                        if (rendered.Success && rendered.PngBytes != null && rendered.PngBytes.Length > 0)
                        {
                            result.MermaidRenderedCount++;
                        }
                        else
                        {
                            result.MermaidFallbackCount++;
                            result.Warnings.Add("Mermaid 图表离屏渲染失败，已降级保留代码块：" + rendered.ErrorMessage);
                        }
                    }
                }
                else
                {
                    foreach (var mb in mermaidBlocks)
                    {
                        result.MermaidCache[mb.Key] = MermaidRenderResult.Fail("未启用离线 Mermaid 渲染");
                        result.MermaidFallbackCount++;
                    }
                    result.Warnings.Add($"文档含 {mermaidBlocks.Count} 个 Mermaid 图表，当前未启用离线渲染，已保留源码块。");
                }
            }

            string docTitle = FirstNonEmpty(fm.Title, fm.Get("_inferredTitle"), opts.FallbackTitle, "技术交付文档");
            string subtitle = fm.Subtitle;
            string project = FirstNonEmpty(fm.Project, "技术交付项目");
            string customer = FirstNonEmpty(fm.Customer, opts.TargetCustomerName, "—");
            string author = FirstNonEmpty(fm.Author, "—");
            string version = FirstNonEmpty(fm.Version, "1.0");
            string date = FirstNonEmpty(fm.Date, DateTime.Now.ToString("yyyy-MM-dd"));
            string category = FirstNonEmpty(fm.Category, "技术方案");
            string confidential = FirstNonEmpty(fm.Confidential, manifest.ConfidentialLabel, "交付评审稿");

            var tokens = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
            {
                { "title", docTitle },
                { "subtitle", subtitle },
                { "project", project },
                { "customer", customer },
                { "author", author },
                { "version", version },
                { "date", date },
                { "category", category },
                { "confidential", confidential }
            };

            byte[] dotxBytes = TemplateStore.ReadDotxBytes(tplEntry);
            using (var ms = DotxTemplateLoader.CloneToDocxStream(dotxBytes, tokens))
            {
                using (var doc = WordprocessingDocument.Open(ms, true))
                {
                    var mainPart = doc.MainDocumentPart;
                    EnsureBaseStylesAndSettings(mainPart, manifest);
                    var numCtx = EnsureNumberingDefinitions(mainPart, manifest);

                    var body = mainPart.Document.Body;
                    var sectPr = body.Elements<SectionProperties>().LastOrDefault();
                    bool hasExistingBodyContent = body.ChildElements.Any(el => !(el is SectionProperties));

                    var ctx = new RenderContext
                    {
                        MainPart = mainPart,
                        Manifest = manifest,
                        Accent = StyleApplier.NormalizeHex(manifest.AccentHex, "1E3A5F"),
                        Secondary = StyleApplier.NormalizeHex(manifest.SecondaryHex, "2563EB"),
                        HeadingFont = string.IsNullOrWhiteSpace(manifest.HeadingFont) ? "Microsoft YaHei" : manifest.HeadingFont,
                        BodyFont = string.IsNullOrWhiteSpace(manifest.BodyFont) ? "Microsoft YaHei" : manifest.BodyFont,
                        CodeFont = string.IsNullOrWhiteSpace(manifest.CodeFont) ? "Consolas" : manifest.CodeFont,
                        SourceDirectory = opts.SourceDirectory ?? string.Empty,
                        Headings = headings,
                        MermaidCache = result.MermaidCache,
                        Numbering = numCtx,
                        Warnings = result.Warnings,
                        Result = result
                    };

                    var elements = new List<OpenXmlElement>();

                    if (hasExistingBodyContent)
                    {
                        elements.Add(CreatePageBreakParagraph());
                    }
                    else if (opts.IncludeCover && manifest.IncludeCover)
                    {
                        elements.AddRange(BuildCoverPage(ctx, manifest.CoverEyebrow, docTitle, subtitle, project, customer, author, version, date, category, confidential, fm.Tags));
                        elements.Add(CreatePageBreakParagraph());
                    }

                    if (opts.IncludeToc && manifest.IncludeToc && headings.Count > 0)
                    {
                        elements.AddRange(BuildTocSection(ctx, headings));
                        elements.Add(CreatePageBreakParagraph());
                    }

                    foreach (var block in ast)
                    {
                        RenderBlock(block, ctx, elements);
                    }

                    // 保证至少存在一个正文段落
                    if (elements.Count == 0 && !hasExistingBodyContent)
                    {
                        elements.Add(new Paragraph());
                    }

                    if (sectPr != null)
                    {
                        foreach (var el in elements)
                            body.InsertBefore(el, sectPr);
                    }
                    else
                    {
                        foreach (var el in elements)
                            body.Append(el);
                    }

                    doc.PackageProperties.Title = docTitle;
                    doc.PackageProperties.Creator = author == "—" ? "DocForge" : author;
                    doc.PackageProperties.Subject = project;
                    if (fm.Tags.Count > 0)
                        doc.PackageProperties.Keywords = string.Join(", ", fm.Tags);
                    doc.PackageProperties.Modified = DateTime.UtcNow;

                    mainPart.Document.Save();
                }

                result.DocxBytes = ms.ToArray();
            }

            return result;
        }

        private static List<OpenXmlElement> BuildCoverPage(
            RenderContext ctx,
            string eyebrow,
            string title,
            string subtitle,
            string project,
            string customer,
            string author,
            string version,
            string date,
            string category,
            string confidential,
            List<string> tags)
        {
            var list = new List<OpenXmlElement>();

            // 顶部留白 + 色带
            list.Add(new Paragraph(
                new ParagraphProperties(
                    new ParagraphBorders(
                        new BottomBorder { Val = BorderValues.Single, Color = ctx.Secondary, Size = 36, Space = 1 }),
                    new SpacingBetweenLines { Before = "480", After = "900" }),
                StyleApplier.CreateRun(
                    string.IsNullOrWhiteSpace(eyebrow) ? "TECHNICAL DELIVERY DOCUMENT" : eyebrow,
                    ctx.HeadingFont, ctx.HeadingFont, 18, ctx.Secondary, bold: true)));

            // 标题
            list.Add(new Paragraph(
                new ParagraphProperties(
                    new SpacingBetweenLines { Before = "160", After = "220", Line = "340", LineRule = LineSpacingRuleValues.Auto }),
                StyleApplier.CreateRun(title, ctx.HeadingFont, ctx.HeadingFont, 52, ctx.Accent, bold: true)));

            // 副标题
            if (!string.IsNullOrWhiteSpace(subtitle))
            {
                list.Add(new Paragraph(
                    new ParagraphProperties(
                        new SpacingBetweenLines { Before = "0", After = "480", Line = "320", LineRule = LineSpacingRuleValues.Auto }),
                    StyleApplier.CreateRun(subtitle, ctx.BodyFont, ctx.BodyFont, 26, "475569")));
            }
            else
            {
                list.Add(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { After = "420" })));
            }

            // 分类与密级标签
            string badgeText = $"{category}  ·  {confidential}";
            list.Add(new Paragraph(
                new ParagraphProperties(
                    new ParagraphBorders(
                        new LeftBorder { Val = BorderValues.Single, Color = ctx.Secondary, Size = 24, Space = 10 }),
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = StyleApplier.LightenHex(ctx.Secondary, 0.90) },
                    new SpacingBetweenLines { Before = "120", After = "1400" },
                    new Indentation { Left = "120" }),
                StyleApplier.CreateRun(badgeText, ctx.BodyFont, ctx.BodyFont, 20, ctx.Accent, bold: true)));

            // 元数据信息表
            var rows = new List<(string Label, string Value)>
            {
                ("项目 / 系统", project),
                ("交付客户", customer),
                ("文档作者", author),
                ("文档版本", version),
                ("交付日期", date)
            };
            if (tags != null && tags.Count > 0)
                rows.Add(("标签", string.Join(" / ", tags)));

            var metaTable = new WpTable(
                new TableProperties(
                    new TableWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.Single, Color = ctx.Accent, Size = 12 },
                        new LeftBorder { Val = BorderValues.None },
                        new BottomBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 8 },
                        new RightBorder { Val = BorderValues.None },
                        new InsideHorizontalBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 4 },
                        new InsideVerticalBorder { Val = BorderValues.None }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                new TableGrid(
                    new GridColumn { Width = "2400" },
                    new GridColumn { Width = (DefaultTemplateBuilder.PrintableWidthTwips - 2400).ToString() }));

            foreach (var r in rows)
            {
                metaTable.Append(new WpTableRow(
                    new TableRowProperties(new CantSplit()),
                    new WpTableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = "2400", Type = TableWidthUnitValues.Dxa },
                            new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = "F8FAFC" },
                            new TableCellMargin(
                                new TopMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                                new LeftMargin { Width = "160", Type = TableWidthUnitValues.Dxa },
                                new BottomMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                                new RightMargin { Width = "160", Type = TableWidthUnitValues.Dxa })),
                        new Paragraph(
                            new ParagraphProperties(new SpacingBetweenLines { After = "0" }),
                            StyleApplier.CreateRun(r.Label, ctx.BodyFont, ctx.BodyFont, 19, "475569", bold: true))),
                    new WpTableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = (DefaultTemplateBuilder.PrintableWidthTwips - 2400).ToString(), Type = TableWidthUnitValues.Dxa },
                            new TableCellMargin(
                                new TopMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                                new LeftMargin { Width = "180", Type = TableWidthUnitValues.Dxa },
                                new BottomMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                                new RightMargin { Width = "160", Type = TableWidthUnitValues.Dxa })),
                        new Paragraph(
                            new ParagraphProperties(new SpacingBetweenLines { After = "0" }),
                            StyleApplier.CreateRun(r.Value, ctx.BodyFont, ctx.BodyFont, 19, "1E293B")))));
            }

            list.Add(metaTable);
            list.Add(new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { Before = "480", After = "0" }),
                StyleApplier.CreateRun("本交付文档在本地离线生成，已通过 DocForge 外发前敏感信息扫描网关校验。", ctx.BodyFont, ctx.BodyFont, 16, "94A3B8", italic: true)));

            return list;
        }

        private static List<OpenXmlElement> BuildTocSection(RenderContext ctx, List<HeadingEntry> headings)
        {
            var list = new List<OpenXmlElement>
            {
                new Paragraph(
                    new ParagraphProperties(
                        new KeepNext(),
                        new ParagraphBorders(
                            new BottomBorder { Val = BorderValues.Single, Color = ctx.Secondary, Size = 12, Space = 4 }),
                        new SpacingBetweenLines { Before = "120", After = "200" }),
                    StyleApplier.CreateRun("目 录", ctx.HeadingFont, ctx.HeadingFont, 32, ctx.Accent, bold: true))
            };

            // 插入 Word TOC 域（带 Begin / InstrText / Separate / 静态大纲预览项 / End，打开 Word 按 F9 或自动更新页码）
            var startP = new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { After = "60" }),
                new Run(new FieldChar { FieldCharType = FieldCharValues.Begin, Dirty = true }),
                new Run(new FieldCode(" TOC \\o \"1-3\" \\h \\z \\u ") { Space = SpaceProcessingModeValues.Preserve }),
                new Run(new FieldChar { FieldCharType = FieldCharValues.Separate }));
            list.Add(startP);

            foreach (var h in headings)
            {
                int indentTwips = Math.Max(0, h.Level - 1) * 320;
                bool bold = h.Level == 1;
                string color = h.Level == 1 ? ctx.Accent : (h.Level == 2 ? "334155" : "64748B");
                int fontSize = h.Level == 1 ? 20 : 18;

                var p = new Paragraph(
                    new ParagraphProperties(
                        new SpacingBetweenLines { Before = h.Level == 1 ? "70" : "20", After = "30" },
                        new Indentation { Left = indentTwips.ToString() }));

                var link = new Hyperlink(
                    StyleApplier.CreateRun(h.Text, ctx.BodyFont, ctx.BodyFont, fontSize, color, bold: bold))
                {
                    Anchor = h.BookmarkName
                };
                p.Append(link);
                list.Add(p);
            }

            list.Add(new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { After = "120" }),
                new Run(new FieldChar { FieldCharType = FieldCharValues.End })));

            list.Add(new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { Before = "60", After = "0" }),
                StyleApplier.CreateRun("注：首次在 Word 中打开时如提示更新域，请选择“是”或在目录上按 F9 刷新页码。", ctx.BodyFont, ctx.BodyFont, 16, "94A3B8", italic: true)));

            return list;
        }

        private static void RenderBlock(Block block, RenderContext ctx, List<OpenXmlElement> output)
        {
            switch (block)
            {
                case HeadingBlock heading:
                    RenderHeading(heading, ctx, output);
                    break;
                case ParagraphBlock paragraph:
                    RenderParagraph(paragraph, ctx, output, styleId: "Normal", listProps: null);
                    break;
                case FencedCodeBlock fenced:
                    if (MdAstBuilder.IsMermaidBlock(fenced))
                        RenderMermaidBlock(fenced, ctx, output);
                    else
                        RenderCodeBlock(fenced, ctx, output);
                    break;
                case CodeBlock code:
                    RenderCodeBlock(code, ctx, output);
                    break;
                case QuoteBlock quote:
                    RenderQuoteOrCallout(quote, ctx, output);
                    break;
                case ListBlock list:
                    RenderList(list, ctx, output, depth: 0);
                    break;
                case MdTable table:
                    RenderTable(table, ctx, output);
                    break;
                case ThematicBreakBlock:
                    output.Add(new Paragraph(
                        new ParagraphProperties(
                            new ParagraphBorders(
                                new BottomBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 6, Space = 1 }),
                            new SpacingBetweenLines { Before = "140", After = "140" })));
                    break;
                case HtmlBlock html:
                    RenderHtmlFallback(html, ctx, output);
                    break;
                case ContainerBlock container:
                    foreach (var child in container)
                        RenderBlock(child, ctx, output);
                    break;
            }
        }

        private static void RenderHeading(HeadingBlock heading, RenderContext ctx, List<OpenXmlElement> output)
        {
            int level = Math.Max(1, Math.Min(6, heading.Level));
            string styleId = $"Heading{level}";
            var p = new Paragraph(new ParagraphProperties(new ParagraphStyleId { Val = styleId }));

            string text = MdAstBuilder.ExtractPlainText(heading.Inline).Trim();
            HeadingEntry match = ctx.Headings.FirstOrDefault(h =>
                h.Level == level && string.Equals(h.Text, text, StringComparison.Ordinal) && !ctx.UsedBookmarks.Contains(h.BookmarkName));

            string bmId = null;
            if (match != null)
            {
                ctx.UsedBookmarks.Add(match.BookmarkName);
                bmId = ctx.NextBookmarkId().ToString();
                p.Append(new BookmarkStart { Name = match.BookmarkName, Id = bmId });
            }

            AppendInlines(heading.Inline, p, ctx, new InlineStyle
            {
                Font = ctx.HeadingFont,
                HalfPt = HeadingHalfPt(level),
                ColorHex = HeadingColor(level, ctx),
                Bold = true
            });

            if (bmId != null)
                p.Append(new BookmarkEnd { Id = bmId });

            output.Add(p);
        }

        private static void RenderParagraph(
            ParagraphBlock block,
            RenderContext ctx,
            List<OpenXmlElement> output,
            string styleId,
            NumberingProperties listProps,
            int halfPt = 20,
            string colorHex = "1E293B",
            string spaceAfter = "100")
        {
            // 若段落仅包含单个图片 LinkInline，走独立居中图片 + 图注渲染
            if (listProps == null && TryExtractStandaloneImage(block, out var imgInline))
            {
                RenderImageBlock(imgInline, ctx, output);
                return;
            }

            var pPr = new ParagraphProperties();
            if (!string.IsNullOrWhiteSpace(styleId))
                pPr.Append(new ParagraphStyleId { Val = styleId });
            if (listProps != null)
                pPr.Append(listProps);
            if (spaceAfter != null)
                pPr.Append(new SpacingBetweenLines { After = spaceAfter, Line = "290", LineRule = LineSpacingRuleValues.Auto });

            var p = new Paragraph(pPr);
            AppendInlines(block.Inline, p, ctx, new InlineStyle
            {
                Font = ctx.BodyFont,
                HalfPt = halfPt,
                ColorHex = colorHex
            });
            output.Add(p);
        }

        private static bool TryExtractStandaloneImage(ParagraphBlock block, out LinkInline image)
        {
            image = null;
            if (block?.Inline == null) return false;
            var meaningful = block.Inline.Where(i => !(i is LineBreakInline)).ToList();
            if (meaningful.Count == 1 && meaningful[0] is LinkInline li && li.IsImage)
            {
                image = li;
                return true;
            }
            return false;
        }

        private static void RenderImageBlock(LinkInline imgInline, RenderContext ctx, List<OpenXmlElement> output)
        {
            string rawUrl = (imgInline.Url ?? string.Empty).Trim();
            string altText = MdAstBuilder.ExtractPlainText(imgInline).Trim();

            if (rawUrl.StartsWith("http://", StringComparison.OrdinalIgnoreCase)
                || rawUrl.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            {
                ctx.Warnings.Add($"已跳过远程图片（离线策略禁止联网）：{rawUrl}");
                output.Add(CreateInlineNote($"[已跳过远程图片：{altText} ({rawUrl})]", ctx));
                return;
            }

            string decoded = Uri.UnescapeDataString(rawUrl);
            string fullPath = Path.IsPathRooted(decoded)
                ? decoded
                : Path.Combine(ctx.SourceDirectory, decoded.Replace('/', Path.DirectorySeparatorChar));

            if (string.IsNullOrWhiteSpace(fullPath) || !File.Exists(fullPath))
            {
                ctx.Warnings.Add($"找不到本地图片文件：{rawUrl}");
                output.Add(CreateInlineNote($"[图片未找到：{altText} ({rawUrl})]", ctx));
                return;
            }

            // 安全边界：只允许嵌入 Markdown 所在源目录内的图片，拒绝读取目录外的任意本地文件
            if (string.IsNullOrWhiteSpace(ctx.SourceDirectory)
                || !DocForgePaths.IsSameOrSubPath(Path.GetFullPath(fullPath), Path.GetFullPath(ctx.SourceDirectory)))
            {
                ctx.Warnings.Add($"已跳过源目录之外的本地图片（安全策略禁止越界读取）：{rawUrl}");
                output.Add(CreateInlineNote($"[已跳过源目录之外的图片：{altText} ({rawUrl})]", ctx));
                return;
            }

            byte[] bytes;
            try
            {
                bytes = File.ReadAllBytes(fullPath);
            }
            catch (Exception ex)
            {
                ctx.Warnings.Add($"读取图片失败：{rawUrl}（{ex.Message}）");
                output.Add(CreateInlineNote($"[图片读取失败：{altText}]", ctx));
                return;
            }

            var info = ImageMetadataReader.Read(bytes);
            if (!info.IsValid)
            {
                ctx.Warnings.Add($"不支持或无法解析的图片格式（建议转为 PNG/JPEG）：{rawUrl}");
                output.Add(CreateInlineNote($"[图片格式暂不支持嵌入 Word：{altText} ({rawUrl})]", ctx));
                return;
            }

            AppendEmbeddedImage(bytes, info, altText, ctx, output);
            ctx.Result.EmbeddedImageCount++;
        }

        private static void RenderMermaidBlock(FencedCodeBlock block, RenderContext ctx, List<OpenXmlElement> output)
        {
            string code = MdAstBuilder.ReadCodeBlockText(block);
            string key = MdAstBuilder.ComputeMermaidKey(code);

            if (ctx.MermaidCache.TryGetValue(key, out var rendered) && rendered.Success && rendered.PngBytes != null && rendered.PngBytes.Length > 0)
            {
                var info = ImageMetadataReader.Read(rendered.PngBytes);
                if (!info.IsValid)
                    info = new ImageInfo(Math.Max(100, rendered.WidthPx), Math.Max(60, rendered.HeightPx), "image/png");

                // 2x 渲染图按逻辑 1x 宽度估算最大显示尺寸，避免小图被强行放大发糊
                AppendEmbeddedImage(rendered.PngBytes, info, "Mermaid 架构图", ctx, output, displayScaleDivisor: 2.0);
                return;
            }

            string reason = rendered?.ErrorMessage ?? "未渲染";
            output.Add(BuildCalloutBox(
                $"Mermaid 图表已降级为源码块（{reason}）。",
                "WARNING",
                ctx));
            RenderCodeBlock(block, ctx, output);
        }

        private static void AppendEmbeddedImage(
            byte[] bytes,
            ImageInfo info,
            string caption,
            RenderContext ctx,
            List<OpenXmlElement> output,
            double displayScaleDivisor = 1.0)
        {
            string contentType = info.ContentType;
            PartTypeInfo partType = ImagePartType.Png;
            if (contentType == "image/jpeg") partType = ImagePartType.Jpeg;
            else if (contentType == "image/gif") partType = ImagePartType.Gif;
            else if (contentType == "image/bmp") partType = ImagePartType.Bmp;

            var imagePart = ctx.MainPart.AddImagePart(partType);
            using (var stream = new MemoryStream(bytes))
            {
                imagePart.FeedData(stream);
            }
            string relId = ctx.MainPart.GetIdOfPart(imagePart);

            double logicalWidthPx = info.WidthPx / Math.Max(1.0, displayScaleDivisor);
            double logicalHeightPx = info.HeightPx / Math.Max(1.0, displayScaleDivisor);

            long widthEmus = (long)Math.Round(logicalWidthPx * EmusPerPixel96Dpi);
            long heightEmus = (long)Math.Round(logicalHeightPx * EmusPerPixel96Dpi);

            if (widthEmus > MaxImageWidthEmus)
            {
                double ratio = (double)MaxImageWidthEmus / widthEmus;
                widthEmus = MaxImageWidthEmus;
                heightEmus = (long)Math.Round(heightEmus * ratio);
            }
            if (heightEmus > MaxImageHeightEmus)
            {
                double ratio = (double)MaxImageHeightEmus / heightEmus;
                heightEmus = MaxImageHeightEmus;
                widthEmus = (long)Math.Round(widthEmus * ratio);
            }

            uint docPrId = ctx.NextDrawingId();
            string name = string.IsNullOrWhiteSpace(caption) ? $"Figure{docPrId}" : StyleApplier.CleanXmlText(caption);

            var drawing = new Drawing(
                new DW.Inline(
                    new DW.Extent { Cx = widthEmus, Cy = heightEmus },
                    new DW.EffectExtent { LeftEdge = 0L, TopEdge = 0L, RightEdge = 0L, BottomEdge = 0L },
                    new DW.DocProperties { Id = docPrId, Name = name },
                    new DW.NonVisualGraphicFrameDrawingProperties(new A.GraphicFrameLocks { NoChangeAspect = true }),
                    new A.Graphic(
                        new A.GraphicData(
                            new PIC.Picture(
                                new PIC.NonVisualPictureProperties(
                                    new PIC.NonVisualDrawingProperties { Id = docPrId, Name = name },
                                    new PIC.NonVisualPictureDrawingProperties()),
                                new PIC.BlipFill(
                                    new A.Blip { Embed = relId },
                                    new A.Stretch(new A.FillRectangle())),
                                new PIC.ShapeProperties(
                                    new A.Transform2D(
                                        new A.Offset { X = 0L, Y = 0L },
                                        new A.Extents { Cx = widthEmus, Cy = heightEmus }),
                                    new A.PresetGeometry(new A.AdjustValueList()) { Preset = A.ShapeTypeValues.Rectangle })))
                        { Uri = "http://schemas.openxmlformats.org/drawingml/2006/picture" }))
                {
                    DistanceFromTop = 0U,
                    DistanceFromBottom = 0U,
                    DistanceFromLeft = 0U,
                    DistanceFromRight = 0U
                });

            output.Add(new Paragraph(
                new ParagraphProperties(
                    new KeepNext(),
                    new SpacingBetweenLines { Before = "120", After = string.IsNullOrWhiteSpace(caption) ? "120" : "40" },
                    new Justification { Val = JustificationValues.Center }),
                new Run(drawing)));

            if (!string.IsNullOrWhiteSpace(caption))
            {
                output.Add(StyleApplier.CreateStyledParagraph(
                    caption,
                    "Caption",
                    ctx.BodyFont,
                    halfPointSize: 17,
                    colorHex: "64748B",
                    spaceBefore: "20",
                    spaceAfter: "140"));
            }
        }

        private static void RenderCodeBlock(CodeBlock block, RenderContext ctx, List<OpenXmlElement> output)
        {
            string code = MdAstBuilder.ReadCodeBlockText(block);
            string lang = string.Empty;
            if (block is FencedCodeBlock fenced && !string.IsNullOrWhiteSpace(fenced.Info))
            {
                string trimmed = fenced.Info.Trim();
                int sp = trimmed.IndexOf(' ');
                lang = sp > 0 ? trimmed.Substring(0, sp) : trimmed;
            }

            string[] lines = code.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
            int maxLineLen = lines.Length > 0 ? lines.Max(l => EstimateDisplayWidth(l)) : 0;
            int fontHalfPt = maxLineLen > 115 ? 13 : (maxLineLen > 90 ? 15 : 17);

            var cell = new WpTableCell(
                new TableCellProperties(
                    new TableCellWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = "F8FAFC" },
                    new TableCellMargin(
                        new TopMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                        new LeftMargin { Width = "160", Type = TableWidthUnitValues.Dxa },
                        new BottomMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                        new RightMargin { Width = "140", Type = TableWidthUnitValues.Dxa })));

            if (!string.IsNullOrWhiteSpace(lang))
            {
                cell.Append(new Paragraph(
                    new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "60" }),
                    StyleApplier.CreateRun(lang.ToUpperInvariant(), ctx.CodeFont, ctx.BodyFont, 15, ctx.Secondary, bold: true)));
            }

            foreach (var line in lines)
            {
                string text = line.Length == 0 ? " " : line.Replace("\t", "    ");
                cell.Append(new Paragraph(
                    new ParagraphProperties(
                        new ParagraphStyleId { Val = "CodeBlock" },
                        new SpacingBetweenLines { Before = "0", After = "0", Line = "240", LineRule = LineSpacingRuleValues.Auto }),
                    StyleApplier.CreateRun(text, ctx.CodeFont, ctx.BodyFont, fontHalfPt, "0F172A")));
            }

            var table = new WpTable(
                new TableProperties(
                    new TableWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 6 },
                        new LeftBorder { Val = BorderValues.Single, Color = ctx.Secondary, Size = 18 },
                        new BottomBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 6 },
                        new RightBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 6 },
                        new InsideHorizontalBorder { Val = BorderValues.None },
                        new InsideVerticalBorder { Val = BorderValues.None }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                new TableGrid(new GridColumn { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString() }),
                new WpTableRow(cell));

            output.Add(table);
            output.Add(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "90" })));
        }

        private static void RenderQuoteOrCallout(QuoteBlock quote, RenderContext ctx, List<OpenXmlElement> output)
        {
            string calloutType = null;
            string calloutTitle = null;
            List<Block> blocks = quote.ToList();

            if (blocks.Count > 0 && blocks[0] is ParagraphBlock firstPara)
            {
                string firstText = MdAstBuilder.ExtractPlainText(firstPara.Inline).Trim();
                // 仅看第一行
                int nl = firstText.IndexOf('\n');
                string headLine = nl >= 0 ? firstText.Substring(0, nl).Trim() : firstText;
                var m = CalloutRegex.Match(headLine);
                if (m.Success)
                {
                    calloutType = m.Groups[1].Value.ToUpperInvariant();
                    calloutTitle = m.Groups[2].Success && !string.IsNullOrWhiteSpace(m.Groups[2].Value)
                        ? m.Groups[2].Value.Trim()
                        : null;
                    blocks.RemoveAt(0);
                }
            }

            if (calloutType != null)
            {
                var (borderHex, bgHex, label) = GetCalloutPalette(calloutType);
                string header = string.IsNullOrWhiteSpace(calloutTitle) ? label : $"{label} · {calloutTitle}";
                var bodyItems = new List<OpenXmlElement>();
                foreach (var child in blocks)
                    RenderBlock(child, ctx, bodyItems);

                output.Add(BuildCalloutTable(header, borderHex, bgHex, bodyItems, ctx));
                output.Add(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "80" })));
                return;
            }

            // 普通引用块
            var quoteItems = new List<OpenXmlElement>();
            foreach (var child in blocks)
            {
                if (child is ParagraphBlock pb)
                {
                    RenderParagraph(pb, ctx, quoteItems, styleId: "Quote", listProps: null, halfPt: 19, colorHex: "334155", spaceAfter: "40");
                }
                else
                {
                    RenderBlock(child, ctx, quoteItems);
                }
            }
            output.AddRange(quoteItems);
        }

        private static WpTable BuildCalloutBox(string text, string type, RenderContext ctx)
        {
            var (borderHex, bgHex, label) = GetCalloutPalette(type);
            var body = new List<OpenXmlElement>
            {
                new Paragraph(
                    new ParagraphProperties(new SpacingBetweenLines { After = "0" }),
                    StyleApplier.CreateRun(text, ctx.BodyFont, ctx.BodyFont, 18, "334155"))
            };
            return BuildCalloutTable(label, borderHex, bgHex, body, ctx);
        }

        private static WpTable BuildCalloutTable(string header, string borderHex, string bgHex, List<OpenXmlElement> bodyItems, RenderContext ctx)
        {
            var cell = new WpTableCell(
                new TableCellProperties(
                    new TableCellWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = bgHex },
                    new TableCellMargin(
                        new TopMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                        new LeftMargin { Width = "180", Type = TableWidthUnitValues.Dxa },
                        new BottomMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                        new RightMargin { Width = "160", Type = TableWidthUnitValues.Dxa })));

            cell.Append(new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "60" }),
                StyleApplier.CreateRun(header, ctx.HeadingFont, ctx.HeadingFont, 19, borderHex, bold: true)));

            if (bodyItems.Count == 0)
            {
                cell.Append(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { After = "0" })));
            }
            else
            {
                foreach (var el in bodyItems)
                    cell.Append(el);
            }

            return new WpTable(
                new TableProperties(
                    new TableWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.None },
                        new LeftBorder { Val = BorderValues.Single, Color = borderHex, Size = 24 },
                        new BottomBorder { Val = BorderValues.None },
                        new RightBorder { Val = BorderValues.None },
                        new InsideHorizontalBorder { Val = BorderValues.None },
                        new InsideVerticalBorder { Val = BorderValues.None }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                new TableGrid(new GridColumn { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString() }),
                new WpTableRow(new TableRowProperties(new CantSplit()), cell));
        }

        private static (string BorderHex, string BgHex, string Label) GetCalloutPalette(string calloutType)
        {
            switch (calloutType)
            {
                case "TIP": return ("16A34A", "F0FDF4", "提示");
                case "IMPORTANT": return ("7C3AED", "F5F3FF", "重要");
                case "WARNING": return ("D97706", "FFFBEB", "警告");
                case "CAUTION": return ("DC2626", "FEF2F2", "注意");
                default: return ("2563EB", "EFF6FF", "说明");
            }
        }

        private static void RenderList(ListBlock list, RenderContext ctx, List<OpenXmlElement> output, int depth)
        {
            int clampedDepth = Math.Min(depth, 4);
            int numId = list.IsOrdered
                ? ctx.Numbering.AllocateOrderedListId()
                : ctx.Numbering.BulletNumId;

            foreach (var itemObj in list)
            {
                if (!(itemObj is ListItemBlock item)) continue;
                bool firstBlock = true;

                foreach (var child in item)
                {
                    if (child is ParagraphBlock pb)
                    {
                        var numProps = firstBlock
                            ? new NumberingProperties(
                                new NumberingLevelReference { Val = clampedDepth },
                                new NumberingId { Val = numId })
                            : null;

                        RenderParagraph(
                            pb,
                            ctx,
                            output,
                            styleId: "Normal",
                            listProps: numProps,
                            halfPt: 20,
                            colorHex: "1E293B",
                            spaceAfter: "55");
                        firstBlock = false;
                    }
                    else if (child is ListBlock nestedList)
                    {
                        RenderList(nestedList, ctx, output, depth + 1);
                    }
                    else
                    {
                        RenderBlock(child, ctx, output);
                        firstBlock = false;
                    }
                }
            }
        }

        private static void RenderTable(MdTable mdTable, RenderContext ctx, List<OpenXmlElement> output)
        {
            var rows = mdTable.OfType<MdTableRow>().ToList();
            if (rows.Count == 0) return;

            int colCount = rows.Max(r => r.OfType<MdTableCell>().Count());
            if (colCount <= 0) return;

            int[] colWidths = CalculateColumnWidths(rows, colCount, DefaultTemplateBuilder.PrintableWidthTwips);
            int fontHalfPt = colCount >= 9 ? 13 : (colCount >= 6 ? 15 : 18);

            var grid = new TableGrid();
            for (int c = 0; c < colCount; c++)
                grid.Append(new GridColumn { Width = colWidths[c].ToString() });

            var wpTable = new WpTable(
                new TableProperties(
                    new TableWidth { Width = DefaultTemplateBuilder.PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.Single, Color = ctx.Accent, Size = 10 },
                        new LeftBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 4 },
                        new BottomBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 8 },
                        new RightBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 4 },
                        new InsideHorizontalBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 4 },
                        new InsideVerticalBorder { Val = BorderValues.Single, Color = "E2E8F0", Size = 4 }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                grid);

            int dataRowIndex = 0;
            foreach (var mdRow in rows)
            {
                bool isHeader = mdRow.IsHeader;
                string bgHex = isHeader ? ctx.Accent : (dataRowIndex % 2 == 1 ? "F8FAFC" : "FFFFFF");
                string textHex = isHeader ? "FFFFFF" : "1E293B";
                if (!isHeader) dataRowIndex++;

                var trPr = new TableRowProperties(new CantSplit());
                if (isHeader) trPr.Append(new TableHeader());

                var wpRow = new WpTableRow(trPr);
                var cells = mdRow.OfType<MdTableCell>().ToList();

                for (int c = 0; c < colCount; c++)
                {
                    var cellProps = new TableCellProperties(
                        new TableCellWidth { Width = colWidths[c].ToString(), Type = TableWidthUnitValues.Dxa },
                        new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = bgHex },
                        new TableCellMargin(
                            new TopMargin { Width = "80", Type = TableWidthUnitValues.Dxa },
                            new LeftMargin { Width = "110", Type = TableWidthUnitValues.Dxa },
                            new BottomMargin { Width = "80", Type = TableWidthUnitValues.Dxa },
                            new RightMargin { Width = "110", Type = TableWidthUnitValues.Dxa }),
                        new TableCellVerticalAlignment { Val = TableVerticalAlignmentValues.Center });

                    var wpCell = new WpTableCell(cellProps);
                    if (c < cells.Count)
                    {
                        bool added = false;
                        foreach (var block in cells[c])
                        {
                            if (block is ParagraphBlock pb)
                            {
                                var p = new Paragraph(new ParagraphProperties(new SpacingBetweenLines { After = "0", Line = "260", LineRule = LineSpacingRuleValues.Auto }));
                                AppendInlines(pb.Inline, p, ctx, new InlineStyle
                                {
                                    Font = ctx.BodyFont,
                                    HalfPt = fontHalfPt,
                                    ColorHex = textHex,
                                    Bold = isHeader
                                });
                                wpCell.Append(p);
                                added = true;
                            }
                        }
                        if (!added) wpCell.Append(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { After = "0" })));
                    }
                    else
                    {
                        wpCell.Append(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { After = "0" })));
                    }
                    wpRow.Append(wpCell);
                }

                wpTable.Append(wpRow);
            }

            output.Add(wpTable);
            output.Add(new Paragraph(new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "110" })));
        }

        private static int[] CalculateColumnWidths(List<MdTableRow> rows, int colCount, int totalWidth)
        {
            double[] weights = new double[colCount];
            for (int c = 0; c < colCount; c++) weights[c] = 6.0;

            foreach (var row in rows)
            {
                var cells = row.OfType<MdTableCell>().ToList();
                for (int c = 0; c < Math.Min(colCount, cells.Count); c++)
                {
                    int w = 0;
                    foreach (var pb in cells[c].OfType<ParagraphBlock>())
                        w += EstimateDisplayWidth(MdAstBuilder.ExtractPlainText(pb.Inline));
                    // 限制极端长单元格独占整张表宽度
                    weights[c] = Math.Max(weights[c], Math.Min(w, 42.0));
                }
            }

            double sum = weights.Sum();
            int[] widths = new int[colCount];
            int minColWidth = Math.Min(900, totalWidth / Math.Max(1, colCount));
            int assigned = 0;

            for (int c = 0; c < colCount; c++)
            {
                int w = Math.Max(minColWidth, (int)Math.Round(totalWidth * (weights[c] / sum)));
                widths[c] = w;
                assigned += w;
            }

            // 修正四舍五入与最小宽度导致的偏差，确保总宽精确等于版心宽度
            int diff = totalWidth - assigned;
            if (diff != 0)
            {
                int widestIdx = 0;
                for (int c = 1; c < colCount; c++)
                    if (widths[c] > widths[widestIdx]) widestIdx = c;
                widths[widestIdx] = Math.Max(400, widths[widestIdx] + diff);
            }

            return widths;
        }

        private static int EstimateDisplayWidth(string text)
        {
            if (string.IsNullOrEmpty(text)) return 0;
            int w = 0;
            for (int i = 0; i < text.Length; i++)
                w += text[i] > 127 ? 2 : 1;
            return w;
        }

        private static void RenderHtmlFallback(HtmlBlock html, RenderContext ctx, List<OpenXmlElement> output)
        {
            string raw = MdAstBuilder.ReadLeafBlockText(html).Trim();
            if (raw.Length == 0) return;

            ctx.Warnings.Add("检测到原生 HTML 块，已按安全降级策略转为纯文本展示。");
            output.Add(new Paragraph(
                new ParagraphProperties(
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = "F8FAFC" },
                    new SpacingBetweenLines { Before = "40", After = "80" }),
                StyleApplier.CreateRun(raw, ctx.CodeFont, ctx.BodyFont, 16, "64748B")));
        }

        private static void AppendInlines(ContainerInline container, Paragraph p, RenderContext ctx, InlineStyle style)
        {
            if (container == null) return;
            foreach (var inline in container)
            {
                switch (inline)
                {
                    case LiteralInline lit:
                        p.Append(StyleApplier.CreateRun(lit.Content.ToString(), style.Font, ctx.BodyFont, style.HalfPt, style.ColorHex, style.Bold, style.Italic, style.Strike));
                        break;
                    case CodeInline code:
                        p.Append(StyleApplier.CreateRun(
                            " " + code.Content + " ",
                            ctx.CodeFont,
                            ctx.BodyFont,
                            Math.Max(14, style.HalfPt - 2),
                            "0F172A",
                            bold: style.Bold,
                            shadingHex: "F1F5F9"));
                        break;
                    case EmphasisInline emph:
                    {
                        var next = style.Clone();
                        if (emph.DelimiterChar == '~') next.Strike = true;
                        else if (emph.DelimiterCount >= 2) next.Bold = true;
                        else next.Italic = true;
                        AppendInlines(emph, p, ctx, next);
                        break;
                    }
                    case TaskList task:
                        p.Append(StyleApplier.CreateRun(
                            task.Checked ? "☑ " : "☐ ",
                            ctx.BodyFont,
                            ctx.BodyFont,
                            style.HalfPt,
                            task.Checked ? "16A34A" : "64748B"));
                        break;
                    case LinkInline link:
                        if (link.IsImage)
                        {
                            string alt = MdAstBuilder.ExtractPlainText(link);
                            p.Append(StyleApplier.CreateRun($"[图片: {alt}]", ctx.BodyFont, ctx.BodyFont, style.HalfPt, "64748B", italic: true));
                        }
                        else
                        {
                            AppendHyperlink(link.Url, link, p, ctx, style);
                        }
                        break;
                    case AutolinkInline autoLink:
                        AppendHyperlink(autoLink.Url, null, p, ctx, style, autoLink.Url);
                        break;
                    case LineBreakInline lb:
                        if (lb.IsHard)
                            p.Append(new Run(new Break()));
                        else
                            p.Append(StyleApplier.CreateRun(" ", style.Font, ctx.BodyFont, style.HalfPt, style.ColorHex));
                        break;
                    case HtmlEntityInline entity:
                        p.Append(StyleApplier.CreateRun(entity.Transcoded.ToString(), style.Font, ctx.BodyFont, style.HalfPt, style.ColorHex, style.Bold, style.Italic, style.Strike));
                        break;
                    case HtmlInline htmlInline:
                        p.Append(StyleApplier.CreateRun(htmlInline.Tag, ctx.CodeFont, ctx.BodyFont, Math.Max(14, style.HalfPt - 2), "64748B"));
                        break;
                    case ContainerInline nested:
                        AppendInlines(nested, p, ctx, style);
                        break;
                }
            }
        }

        private static void AppendHyperlink(string url, ContainerInline inner, Paragraph p, RenderContext ctx, InlineStyle style, string fallbackText = null)
        {
            string label = fallbackText ?? MdAstBuilder.ExtractPlainText(inner);
            if (string.IsNullOrEmpty(label)) label = url ?? string.Empty;

            if (!string.IsNullOrWhiteSpace(url)
                && Uri.TryCreate(url, UriKind.Absolute, out var uri)
                && (uri.Scheme == "http" || uri.Scheme == "https" || uri.Scheme == "mailto"))
            {
                var rel = ctx.MainPart.AddHyperlinkRelationship(uri, isExternal: true);
                var hl = new Hyperlink(
                    StyleApplier.CreateRun(label, style.Font, ctx.BodyFont, style.HalfPt, ctx.Secondary, style.Bold, style.Italic))
                {
                    Id = rel.Id
                };
                p.Append(hl);
            }
            else
            {
                p.Append(StyleApplier.CreateRun(label, style.Font, ctx.BodyFont, style.HalfPt, style.ColorHex, style.Bold, style.Italic));
            }
        }

        private static Paragraph CreateInlineNote(string text, RenderContext ctx)
        {
            return new Paragraph(
                new ParagraphProperties(
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = "FFFBEB" },
                    new SpacingBetweenLines { Before = "60", After = "80" }),
                StyleApplier.CreateRun(text, ctx.BodyFont, ctx.BodyFont, 18, "B45309", italic: true));
        }

        private static Paragraph CreatePageBreakParagraph()
        {
            return new Paragraph(
                new ParagraphProperties(new SpacingBetweenLines { Before = "0", After = "0" }),
                new Run(new Break { Type = BreakValues.Page }));
        }

        private static void EnsureBaseStylesAndSettings(MainDocumentPart mainPart, TemplateManifest manifest)
        {
            if (mainPart.StyleDefinitionsPart == null)
            {
                var stylesPart = mainPart.AddNewPart<StyleDefinitionsPart>();
                stylesPart.Styles = new Styles(
                    new Style(new StyleName { Val = "Normal" }, new PrimaryStyle())
                    {
                        Type = StyleValues.Paragraph,
                        StyleId = "Normal",
                        Default = true
                    });
                stylesPart.Styles.Save();
            }

            if (mainPart.DocumentSettingsPart == null)
            {
                var settingsPart = mainPart.AddNewPart<DocumentSettingsPart>();
                settingsPart.Settings = new Settings(new UpdateFieldsOnOpen { Val = true });
                settingsPart.Settings.Save();
            }
            else if (mainPart.DocumentSettingsPart.Settings != null
                && !mainPart.DocumentSettingsPart.Settings.Elements<UpdateFieldsOnOpen>().Any())
            {
                mainPart.DocumentSettingsPart.Settings.Append(new UpdateFieldsOnOpen { Val = true });
                mainPart.DocumentSettingsPart.Settings.Save();
            }
        }

        private static NumberingContext EnsureNumberingDefinitions(MainDocumentPart mainPart, TemplateManifest manifest)
        {
            var part = mainPart.NumberingDefinitionsPart ?? mainPart.AddNewPart<NumberingDefinitionsPart>();
            if (part.Numbering == null) part.Numbering = new Numbering();

            var numbering = part.Numbering;
            int nextAbsId = numbering.Elements<AbstractNum>().Select(a => (int)(a.AbstractNumberId?.Value ?? 0)).DefaultIfEmpty(0).Max() + 1;
            int bulletAbsId = nextAbsId++;
            int orderedAbsId = nextAbsId++;

            // 子弹列表定义（0-4 级）
            var bulletAbs = new AbstractNum { AbstractNumberId = bulletAbsId };
            string[] bullets = { "•", "◦", "▪", "•", "◦" };
            for (int lvl = 0; lvl < 5; lvl++)
            {
                bulletAbs.Append(new Level(
                    new StartNumberingValue { Val = 1 },
                    new NumberingFormat { Val = NumberFormatValues.Bullet },
                    new LevelText { Val = bullets[lvl] },
                    new LevelJustification { Val = LevelJustificationValues.Left },
                    new PreviousParagraphProperties(
                        new Indentation { Left = (420 + lvl * 360).ToString(), Hanging = "240" }),
                    new NumberingSymbolRunProperties(
                        StyleApplier.CreateFonts(string.IsNullOrWhiteSpace(manifest.BodyFont) ? "Microsoft YaHei" : manifest.BodyFont)))
                { LevelIndex = lvl });
            }

            // 有序列表定义（0-4 级）
            var orderedAbs = new AbstractNum { AbstractNumberId = orderedAbsId };
            for (int lvl = 0; lvl < 5; lvl++)
            {
                orderedAbs.Append(new Level(
                    new StartNumberingValue { Val = 1 },
                    new NumberingFormat { Val = NumberFormatValues.Decimal },
                    new LevelText { Val = $"%{lvl + 1}." },
                    new LevelJustification { Val = LevelJustificationValues.Left },
                    new PreviousParagraphProperties(
                        new Indentation { Left = (420 + lvl * 360).ToString(), Hanging = "260" }))
                { LevelIndex = lvl });
            }

            // 遵循 OOXML 顺序：所有 AbstractNum 必须在 NumberingInstance 之前
            var firstInstance = numbering.Elements<NumberingInstance>().FirstOrDefault();
            if (firstInstance != null)
            {
                numbering.InsertBefore(bulletAbs, firstInstance);
                numbering.InsertBefore(orderedAbs, firstInstance);
            }
            else
            {
                numbering.Append(bulletAbs);
                numbering.Append(orderedAbs);
            }

            int maxNumId = numbering.Elements<NumberingInstance>().Select(n => (int)(n.NumberID?.Value ?? 0)).DefaultIfEmpty(0).Max();
            int bulletNumId = ++maxNumId;
            numbering.Append(new NumberingInstance(new AbstractNumId { Val = bulletAbsId }) { NumberID = bulletNumId });
            part.Numbering.Save();

            return new NumberingContext(part, bulletNumId, orderedAbsId, maxNumId);
        }

        private static int HeadingHalfPt(int level)
        {
            switch (level)
            {
                case 1: return 32;
                case 2: return 27;
                case 3: return 23;
                case 4: return 21;
                case 5: return 20;
                default: return 19;
            }
        }

        private static string HeadingColor(int level, RenderContext ctx)
        {
            switch (level)
            {
                case 1: return ctx.Accent;
                case 2: return ctx.Accent;
                case 3: return ctx.Secondary;
                case 4: return "334155";
                default: return "475569";
            }
        }

        private static string FirstNonEmpty(params string[] values)
        {
            for (int i = 0; i < values.Length; i++)
            {
                if (!string.IsNullOrWhiteSpace(values[i])) return values[i].Trim();
            }
            return string.Empty;
        }

        private sealed class InlineStyle
        {
            public string Font { get; set; } = "Microsoft YaHei";
            public int HalfPt { get; set; } = 20;
            public string ColorHex { get; set; } = "1E293B";
            public bool Bold { get; set; }
            public bool Italic { get; set; }
            public bool Strike { get; set; }

            public InlineStyle Clone() => new InlineStyle
            {
                Font = Font,
                HalfPt = HalfPt,
                ColorHex = ColorHex,
                Bold = Bold,
                Italic = Italic,
                Strike = Strike
            };
        }

        private sealed class NumberingContext
        {
            private readonly NumberingDefinitionsPart _part;
            private readonly int _orderedAbsId;
            private int _nextNumId;

            public int BulletNumId { get; }

            public NumberingContext(NumberingDefinitionsPart part, int bulletNumId, int orderedAbsId, int currentMaxNumId)
            {
                _part = part;
                BulletNumId = bulletNumId;
                _orderedAbsId = orderedAbsId;
                _nextNumId = currentMaxNumId + 1;
            }

            public int AllocateOrderedListId()
            {
                int id = _nextNumId++;
                _part.Numbering.Append(new NumberingInstance(
                    new AbstractNumId { Val = _orderedAbsId },
                    new LevelOverride(new StartOverrideNumberingValue { Val = 1 }) { LevelIndex = 0 })
                { NumberID = id });
                _part.Numbering.Save();
                return id;
            }
        }

        private sealed class RenderContext
        {
            private int _bookmarkSeq = 1;
            private uint _drawingSeq = 1;

            public MainDocumentPart MainPart { get; set; }
            public TemplateManifest Manifest { get; set; }
            public string Accent { get; set; }
            public string Secondary { get; set; }
            public string HeadingFont { get; set; }
            public string BodyFont { get; set; }
            public string CodeFont { get; set; }
            public string SourceDirectory { get; set; }
            public List<HeadingEntry> Headings { get; set; }
            public HashSet<string> UsedBookmarks { get; } = new HashSet<string>(StringComparer.Ordinal);
            public Dictionary<string, MermaidRenderResult> MermaidCache { get; set; }
            public NumberingContext Numbering { get; set; }
            public List<string> Warnings { get; set; }
            public ComposeResult Result { get; set; }

            public int NextBookmarkId() => _bookmarkSeq++;
            public uint NextDrawingId() => _drawingSeq++;
        }
    }
}
