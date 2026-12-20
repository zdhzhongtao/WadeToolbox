using System;
using System.IO;
using DocForge.Core.Config;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Wordprocessing;

namespace DocForge.Core.Docx
{
    /// <summary>
    /// 生成内置通用简约脱敏 `.dotx` 模板（不含任何真实公司或客户 Logo / 品牌信息）。
    /// </summary>
    public static class DefaultTemplateBuilder
    {
        public const uint PageWidthTwips = 11906;   // A4 210mm
        public const uint PageHeightTwips = 16838;  // A4 297mm
        public const int MarginHorizontalTwips = 1260; // ~2.22cm
        public const int MarginVerticalTwips = 1360;   // ~2.40cm
        public const int PrintableWidthTwips = 11906 - 1260 - 1260; // 9386 twips

        public static byte[] BuildDefaultDotx(TemplateManifest manifest = null)
        {
            var m = manifest ?? new TemplateManifest();
            string accent = StyleApplier.NormalizeHex(m.AccentHex, "1E3A5F");
            string secondary = StyleApplier.NormalizeHex(m.SecondaryHex, "2563EB");
            string headingFont = string.IsNullOrWhiteSpace(m.HeadingFont) ? "Microsoft YaHei" : m.HeadingFont;
            string bodyFont = string.IsNullOrWhiteSpace(m.BodyFont) ? "Microsoft YaHei" : m.BodyFont;
            string codeFont = string.IsNullOrWhiteSpace(m.CodeFont) ? "Consolas" : m.CodeFont;

            using (var ms = new MemoryStream())
            {
                using (var doc = WordprocessingDocument.Create(ms, WordprocessingDocumentType.Template, autoSave: true))
                {
                    var mainPart = doc.AddMainDocumentPart();
                    mainPart.Document = new Document(new Body());

                    // 样式表
                    var stylesPart = mainPart.AddNewPart<StyleDefinitionsPart>();
                    stylesPart.Styles = BuildStyles(accent, secondary, headingFont, bodyFont, codeFont);
                    stylesPart.Styles.Save();

                    // 设置（打开时自动提示更新域，例如目录页码）
                    var settingsPart = mainPart.AddNewPart<DocumentSettingsPart>();
                    settingsPart.Settings = new Settings(new UpdateFieldsOnOpen { Val = true });
                    settingsPart.Settings.Save();

                    // 默认页眉（首页封面不显示）
                    var headerPart = mainPart.AddNewPart<HeaderPart>();
                    headerPart.Header = BuildHeader(
                        string.IsNullOrWhiteSpace(m.HeaderText) ? "{{title}}" : m.HeaderText,
                        string.IsNullOrWhiteSpace(m.ConfidentialLabel) ? "{{confidential}}" : m.ConfidentialLabel,
                        bodyFont,
                        accent);
                    headerPart.Header.Save();
                    string headerRelId = mainPart.GetIdOfPart(headerPart);

                    // 默认页脚（首页封面不显示）
                    var footerPart = mainPart.AddNewPart<FooterPart>();
                    footerPart.Footer = BuildFooter(
                        string.IsNullOrWhiteSpace(m.FooterText) ? "{{project}} · 技术交付文档" : m.FooterText,
                        bodyFont);
                    footerPart.Footer.Save();
                    string footerRelId = mainPart.GetIdOfPart(footerPart);

                    // 首页空白页眉页脚
                    var firstHeaderPart = mainPart.AddNewPart<HeaderPart>();
                    firstHeaderPart.Header = new Header(new Paragraph());
                    firstHeaderPart.Header.Save();
                    string firstHeaderRelId = mainPart.GetIdOfPart(firstHeaderPart);

                    var firstFooterPart = mainPart.AddNewPart<FooterPart>();
                    firstFooterPart.Footer = new Footer(new Paragraph());
                    firstFooterPart.Footer.Save();
                    string firstFooterRelId = mainPart.GetIdOfPart(firstFooterPart);

                    var sectPr = new SectionProperties(
                        new HeaderReference { Type = HeaderFooterValues.Default, Id = headerRelId },
                        new FooterReference { Type = HeaderFooterValues.Default, Id = footerRelId },
                        new HeaderReference { Type = HeaderFooterValues.First, Id = firstHeaderRelId },
                        new FooterReference { Type = HeaderFooterValues.First, Id = firstFooterRelId },
                        new PageSize { Width = PageWidthTwips, Height = PageHeightTwips },
                        new PageMargin
                        {
                            Top = MarginVerticalTwips,
                            Bottom = MarginVerticalTwips,
                            Left = (uint)MarginHorizontalTwips,
                            Right = (uint)MarginHorizontalTwips,
                            Header = 680,
                            Footer = 680,
                            Gutter = 0
                        },
                        new TitlePage());

                    mainPart.Document.Body.Append(sectPr);
                    mainPart.Document.Save();

                    doc.PackageProperties.Title = "DocForge 通用简约技术报告模板";
                    doc.PackageProperties.Creator = "DocForge";
                    doc.PackageProperties.Description = "品牌中立的脱敏通用交付文档母版";
                }

                return ms.ToArray();
            }
        }

        private static Styles BuildStyles(string accent, string secondary, string headingFont, string bodyFont, string codeFont)
        {
            var styles = new Styles();

            styles.Append(new DocDefaults(
                new RunPropertiesDefault(
                    new RunPropertiesBaseStyle(
                        StyleApplier.CreateFonts(bodyFont, bodyFont),
                        new Color { Val = "1E293B" },
                        new FontSize { Val = "21" },
                        new FontSizeComplexScript { Val = "21" })),
                new ParagraphPropertiesDefault(
                    new ParagraphPropertiesBaseStyle(
                        new SpacingBetweenLines { After = "120", Line = "295", LineRule = LineSpacingRuleValues.Auto }))));

            // Normal
            styles.Append(new Style(
                new StyleName { Val = "Normal" },
                new PrimaryStyle(),
                new StyleParagraphProperties(
                    new SpacingBetweenLines { After = "110", Line = "300", LineRule = LineSpacingRuleValues.Auto }),
                new StyleRunProperties(
                    StyleApplier.CreateFonts(bodyFont, bodyFont),
                    new Color { Val = "1E293B" },
                    new FontSize { Val = "20" },
                    new FontSizeComplexScript { Val = "20" }))
            {
                Type = StyleValues.Paragraph,
                StyleId = "Normal",
                Default = true
            });

            // Heading 1..6
            (int Level, int SizeHalfPt, string Color, string Before, string After, bool BottomRule)[] headings =
            {
                (1, 32, accent, "300", "140", true),
                (2, 27, accent, "240", "100", false),
                (3, 23, secondary, "180", "80", false),
                (4, 21, "334155", "140", "60", false),
                (5, 20, "475569", "120", "40", false),
                (6, 19, "64748B", "100", "40", false)
            };

            foreach (var h in headings)
            {
                var pPr = new StyleParagraphProperties(
                    new KeepNext(),
                    new KeepLines(),
                    new SpacingBetweenLines { Before = h.Before, After = h.After },
                    new OutlineLevel { Val = h.Level - 1 });
                if (h.BottomRule)
                {
                    pPr.InsertAt(new ParagraphBorders(
                        new BottomBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 6, Space = 4 }), 2);
                }

                styles.Append(new Style(
                    new StyleName { Val = $"heading {h.Level}" },
                    new BasedOn { Val = "Normal" },
                    new NextParagraphStyle { Val = "Normal" },
                    new PrimaryStyle(),
                    pPr,
                    new StyleRunProperties(
                        StyleApplier.CreateFonts(headingFont, headingFont),
                        new Bold(),
                        new BoldComplexScript(),
                        new Color { Val = h.Color },
                        new FontSize { Val = h.SizeHalfPt.ToString() },
                        new FontSizeComplexScript { Val = h.SizeHalfPt.ToString() }))
                {
                    Type = StyleValues.Paragraph,
                    StyleId = $"Heading{h.Level}"
                });
            }

            // Quote
            styles.Append(new Style(
                new StyleName { Val = "Quote" },
                new BasedOn { Val = "Normal" },
                new StyleParagraphProperties(
                    new ParagraphBorders(
                        new LeftBorder { Val = BorderValues.Single, Color = secondary, Size = 18, Space = 10 }),
                    new Shading { Val = ShadingPatternValues.Clear, Color = "auto", Fill = "F8FAFC" },
                    new SpacingBetweenLines { Before = "80", After = "80", Line = "280", LineRule = LineSpacingRuleValues.Auto },
                    new Indentation { Left = "240", Right = "180" }),
                new StyleRunProperties(
                    new Color { Val = "334155" },
                    new FontSize { Val = "19" },
                    new FontSizeComplexScript { Val = "19" }))
            {
                Type = StyleValues.Paragraph,
                StyleId = "Quote"
            });

            // CodeBlock
            styles.Append(new Style(
                new StyleName { Val = "CodeBlock" },
                new BasedOn { Val = "Normal" },
                new StyleParagraphProperties(
                    new SpacingBetweenLines { Before = "0", After = "0", Line = "250", LineRule = LineSpacingRuleValues.Auto }),
                new StyleRunProperties(
                    StyleApplier.CreateFonts(codeFont, bodyFont),
                    new Color { Val = "0F172A" },
                    new FontSize { Val = "17" },
                    new FontSizeComplexScript { Val = "17" }))
            {
                Type = StyleValues.Paragraph,
                StyleId = "CodeBlock"
            });

            // Caption
            styles.Append(new Style(
                new StyleName { Val = "Caption" },
                new BasedOn { Val = "Normal" },
                new StyleParagraphProperties(
                    new SpacingBetweenLines { Before = "60", After = "140" },
                    new Justification { Val = JustificationValues.Center }),
                new StyleRunProperties(
                    new Italic(),
                    new Color { Val = "64748B" },
                    new FontSize { Val = "17" },
                    new FontSizeComplexScript { Val = "17" }))
            {
                Type = StyleValues.Paragraph,
                StyleId = "Caption"
            });

            return styles;
        }

        private static Header BuildHeader(string leftText, string rightText, string font, string accent)
        {
            var table = new Table(
                new TableProperties(
                    new TableWidth { Width = PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.None },
                        new LeftBorder { Val = BorderValues.None },
                        new BottomBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 6, Space = 0 },
                        new RightBorder { Val = BorderValues.None },
                        new InsideHorizontalBorder { Val = BorderValues.None },
                        new InsideVerticalBorder { Val = BorderValues.None }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                new TableGrid(
                    new GridColumn { Width = "6586" },
                    new GridColumn { Width = "2800" }),
                new TableRow(
                    new TableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = "6586", Type = TableWidthUnitValues.Dxa },
                            new TableCellMargin(new BottomMargin { Width = "80", Type = TableWidthUnitValues.Dxa })),
                        new Paragraph(
                            new ParagraphProperties(new SpacingBetweenLines { After = "0" }),
                            StyleApplier.CreateRun(leftText, font, font, 16, accent, bold: true))),
                    new TableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = "2800", Type = TableWidthUnitValues.Dxa },
                            new TableCellMargin(new BottomMargin { Width = "80", Type = TableWidthUnitValues.Dxa })),
                        new Paragraph(
                            new ParagraphProperties(
                                new SpacingBetweenLines { After = "0" },
                                new Justification { Val = JustificationValues.Right }),
                            StyleApplier.CreateRun(rightText, font, font, 16, "64748B")))));

            return new Header(table);
        }

        private static Footer BuildFooter(string leftText, string font)
        {
            var rightPara = new Paragraph(
                new ParagraphProperties(
                    new SpacingBetweenLines { After = "0" },
                    new Justification { Val = JustificationValues.Right }),
                StyleApplier.CreateRun("第 ", font, font, 16, "64748B"),
                new SimpleField(StyleApplier.CreateRun("1", font, font, 16, "64748B")) { Instruction = "PAGE" },
                StyleApplier.CreateRun(" 页 / 共 ", font, font, 16, "64748B"),
                new SimpleField(StyleApplier.CreateRun("1", font, font, 16, "64748B")) { Instruction = "NUMPAGES" },
                StyleApplier.CreateRun(" 页", font, font, 16, "64748B"));

            var table = new Table(
                new TableProperties(
                    new TableWidth { Width = PrintableWidthTwips.ToString(), Type = TableWidthUnitValues.Dxa },
                    new TableBorders(
                        new TopBorder { Val = BorderValues.Single, Color = "CBD5E1", Size = 6, Space = 0 },
                        new LeftBorder { Val = BorderValues.None },
                        new BottomBorder { Val = BorderValues.None },
                        new RightBorder { Val = BorderValues.None },
                        new InsideHorizontalBorder { Val = BorderValues.None },
                        new InsideVerticalBorder { Val = BorderValues.None }),
                    new TableLayout { Type = TableLayoutValues.Fixed }),
                new TableGrid(
                    new GridColumn { Width = "6586" },
                    new GridColumn { Width = "2800" }),
                new TableRow(
                    new TableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = "6586", Type = TableWidthUnitValues.Dxa },
                            new TableCellMargin(new TopMargin { Width = "80", Type = TableWidthUnitValues.Dxa })),
                        new Paragraph(
                            new ParagraphProperties(new SpacingBetweenLines { After = "0" }),
                            StyleApplier.CreateRun(leftText, font, font, 16, "64748B"))),
                    new TableCell(
                        new TableCellProperties(
                            new TableCellWidth { Width = "2800", Type = TableWidthUnitValues.Dxa },
                            new TableCellMargin(new TopMargin { Width = "80", Type = TableWidthUnitValues.Dxa })),
                        rightPara)));

            return new Footer(table);
        }
    }
}
