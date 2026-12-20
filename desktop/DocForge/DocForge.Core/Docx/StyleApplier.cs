using System;
using System.Text;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Wordprocessing;

namespace DocForge.Core.Docx
{
    public static class StyleApplier
    {
        public static string NormalizeHex(string hex, string fallback = "1E3A5F")
        {
            if (string.IsNullOrWhiteSpace(hex)) return fallback;
            string clean = hex.Trim().TrimStart('#');
            if (clean.Length != 6) return fallback;
            for (int i = 0; i < 6; i++)
            {
                char ch = clean[i];
                bool isHex = (ch >= '0' && ch <= '9')
                    || (ch >= 'a' && ch <= 'f')
                    || (ch >= 'A' && ch <= 'F');
                if (!isHex) return fallback;
            }
            return clean.ToUpperInvariant();
        }

        /// <summary>移除 XML 1.0 非法控制字符，防止损坏 .docx 结构。</summary>
        public static string CleanXmlText(string input)
        {
            if (string.IsNullOrEmpty(input)) return string.Empty;
            StringBuilder sb = null;
            for (int i = 0; i < input.Length; i++)
            {
                char ch = input[i];
                // 保留合法 UTF-16 代理对（emoji、CJK 扩展 B 等），仅过滤孤立代理项
                if (char.IsHighSurrogate(ch))
                {
                    if (i + 1 < input.Length && char.IsLowSurrogate(input[i + 1]))
                    {
                        sb?.Append(ch);
                        sb?.Append(input[i + 1]);
                        i++;
                        continue;
                    }
                    if (sb == null) sb = new StringBuilder(input, 0, i, input.Length);
                    continue;
                }
                if (char.IsLowSurrogate(ch))
                {
                    if (sb == null) sb = new StringBuilder(input, 0, i, input.Length);
                    continue;
                }
                bool valid = ch == '\t' || ch == '\n' || ch == '\r'
                    || (ch >= 0x20 && ch <= 0xD7FF)
                    || (ch >= 0xE000 && ch <= 0xFFFD);
                if (!valid)
                {
                    if (sb == null) sb = new StringBuilder(input, 0, i, input.Length);
                    continue;
                }
                sb?.Append(ch);
            }
            return sb == null ? input : sb.ToString();
        }

        public static RunFonts CreateFonts(string asciiFont, string eastAsiaFont = null)
        {
            string ea = string.IsNullOrWhiteSpace(eastAsiaFont) ? asciiFont : eastAsiaFont;
            return new RunFonts
            {
                Ascii = asciiFont,
                HighAnsi = asciiFont,
                EastAsia = ea,
                ComplexScript = asciiFont
            };
        }

        public static Run CreateRun(
            string text,
            string font,
            string eastAsiaFont = null,
            int halfPointSize = 21,
            string colorHex = null,
            bool bold = false,
            bool italic = false,
            bool strike = false,
            string shadingHex = null)
        {
            var rPr = new RunProperties();
            rPr.Append(CreateFonts(font, eastAsiaFont));
            if (bold) rPr.Append(new Bold());
            if (italic) rPr.Append(new Italic());
            if (strike) rPr.Append(new Strike());
            if (!string.IsNullOrWhiteSpace(colorHex)) rPr.Append(new Color { Val = NormalizeHex(colorHex, "1E293B") });
            rPr.Append(new FontSize { Val = halfPointSize.ToString() });
            rPr.Append(new FontSizeComplexScript { Val = halfPointSize.ToString() });
            if (!string.IsNullOrWhiteSpace(shadingHex))
            {
                rPr.Append(new Shading
                {
                    Val = ShadingPatternValues.Clear,
                    Color = "auto",
                    Fill = NormalizeHex(shadingHex, "F1F5F9")
                });
            }

            var run = new Run(rPr);
            run.Append(new Text(CleanXmlText(text)) { Space = SpaceProcessingModeValues.Preserve });
            return run;
        }

        public static Paragraph CreateStyledParagraph(string text, string styleId, string font, int halfPointSize = 21, string colorHex = null, bool bold = false, string spaceBefore = null, string spaceAfter = null)
        {
            var pPr = new ParagraphProperties();
            if (!string.IsNullOrWhiteSpace(styleId))
                pPr.Append(new ParagraphStyleId { Val = styleId });
            if (spaceBefore != null || spaceAfter != null)
            {
                var sp = new SpacingBetweenLines();
                if (spaceBefore != null) sp.Before = spaceBefore;
                if (spaceAfter != null) sp.After = spaceAfter;
                pPr.Append(sp);
            }

            var p = new Paragraph(pPr);
            if (text != null)
                p.Append(CreateRun(text, font, font, halfPointSize, colorHex, bold));
            return p;
        }

        public static Paragraph CreateSimpleFieldParagraph(string fieldInstruction, string fallbackText, string font, int halfPointSize, string colorHex, JustificationValues alignment)
        {
            var p = new Paragraph(new ParagraphProperties(new Justification { Val = alignment }));
            p.Append(new SimpleField(CreateRun(fallbackText, font, font, halfPointSize, colorHex))
            {
                Instruction = fieldInstruction
            });
            return p;
        }

        public static string LightenHex(string hex, double mixWithWhite = 0.9)
        {
            string clean = NormalizeHex(hex, "1E3A5F");
            int r = Convert.ToInt32(clean.Substring(0, 2), 16);
            int g = Convert.ToInt32(clean.Substring(2, 2), 16);
            int b = Convert.ToInt32(clean.Substring(4, 2), 16);
            int lr = Math.Min(255, (int)Math.Round(r + (255 - r) * mixWithWhite));
            int lg = Math.Min(255, (int)Math.Round(g + (255 - g) * mixWithWhite));
            int lb = Math.Min(255, (int)Math.Round(b + (255 - b) * mixWithWhite));
            return $"{lr:X2}{lg:X2}{lb:X2}";
        }
    }
}
