using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 极轻冷启动首屏原生预览构建器（零 FlowDocument 依赖）：
    /// 仅用基础 ScrollViewer + StackPanel + TextBlock / Border 在 &lt;3ms 内渲染首屏约 1.5 屏正文，
    /// 完全匹配当前正文主题配色、字号、行高与居中栏宽，既不拖慢 MainWindow XAML 初始化，
    /// 又彻底消除 WebView2 启动期间的白屏等待。待 WebView2 首帧绘制完成（firstPaint）后立即释放。
    /// </summary>
    internal static class FastMarkdownPreview
    {
        private const int MaxPreviewBlocks = 42;
        private const int MaxPreviewChars = 5500;

        public static ScrollViewer Build(
            string markdown,
            MarkdownTheme theme,
            AppSettings settings,
            double viewportWidth,
            double initialScrollRatio = 0)
        {
            theme = theme ?? MarkdownThemes.DefaultLight;
            settings = settings ?? new AppSettings();

            Brush bgBrush = ParseFrozenBrush(theme.Bg, theme.IsDark ? Colors.Black : Colors.White);
            Brush fgBrush = ParseFrozenBrush(theme.Fg, theme.IsDark ? Colors.WhiteSmoke : Colors.Black);
            Brush cardBrush = ParseFrozenBrush(
                !string.IsNullOrWhiteSpace(theme.Card) ? theme.Card : (theme.IsDark ? "#253349" : "#F6F8FA"),
                theme.IsDark ? Color.FromRgb(0x25, 0x33, 0x49) : Color.FromRgb(0xF6, 0xF8, 0xFA));
            Brush lineBrush = ParseFrozenBrush(theme.Line, theme.IsDark ? Color.FromRgb(0x33, 0x41, 0x55) : Color.FromRgb(0xD8, 0xDE, 0xE4));
            Brush accentBrush = ParseFrozenBrush(theme.Accent, Color.FromRgb(0x09, 0x69, 0xDA));
            Brush mutedBrush = CreateMutedBrush(fgBrush, 0.72);

            double fontSize = Math.Max(12, Math.Min(32, settings.FontSize > 0 ? settings.FontSize : 16));
            double lineHeightRatio = settings.LineHeight >= 1.3 && settings.LineHeight <= 2.2 ? settings.LineHeight : 1.72;
            double paraSpacing = settings.ParagraphSpacing >= 0.5 && settings.ParagraphSpacing <= 2.0 ? settings.ParagraphSpacing : 1.0;
            double bodyLineHeight = Math.Round(fontSize * lineHeightRatio, 1);

            FontFamily bodyFont = ResolveFont(settings.FontBody, "Microsoft YaHei UI, Segoe UI, sans-serif");
            FontFamily codeFont = ResolveFont(settings.FontCode, "Consolas, Cascadia Mono, Courier New");
            FontFamily headingFont = string.IsNullOrWhiteSpace(settings.FontHeading)
                ? bodyFont
                : ResolveFont(settings.FontHeading, "Microsoft YaHei UI, Segoe UI, sans-serif");

            double contentWidth = settings.WideMode ? 0 : Math.Max(640, Math.Min(1400, settings.MaxContentWidth));

            var stack = new StackPanel
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                MaxWidth = contentWidth > 0 ? contentWidth : double.PositiveInfinity,
                Margin = new Thickness(36, 28, 36, 40)
            };

            string body = FrontMatter.Split(markdown ?? string.Empty, out _);
            string[] lines = body.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');

            int startLine = 0;
            if (initialScrollRatio > 0.03 && lines.Length > 40)
            {
                int target = Math.Min(lines.Length - 1, (int)Math.Floor(lines.Length * Math.Min(0.95, initialScrollRatio)));
                int probe = target;
                int limit = Math.Max(0, target - 18);
                bool insideFence = false;
                for (int k = 0; k < target; k++)
                {
                    if (IsFenceLine(lines[k])) insideFence = !insideFence;
                }
                if (insideFence)
                {
                    while (probe > 0 && !IsFenceLine(lines[probe])) probe--;
                }
                else
                {
                    while (probe > limit && !string.IsNullOrWhiteSpace(lines[probe]) && !lines[probe].TrimStart().StartsWith("#", StringComparison.Ordinal))
                        probe--;
                }
                startLine = Math.Max(0, probe);
            }

            int blocks = 0;
            int chars = 0;
            double pBottom = Math.Round(fontSize * paraSpacing * 0.72, 1);

            int i = startLine;
            while (i < lines.Length && blocks < MaxPreviewBlocks && chars < MaxPreviewChars)
            {
                string line = lines[i];
                string trimmed = line.Trim();

                if (trimmed.Length == 0)
                {
                    i++;
                    continue;
                }

                // 围栏代码块
                if (IsFenceLine(trimmed))
                {
                    char fenceChar = trimmed[0];
                    int fenceLen = CountLeading(trimmed, fenceChar);
                    var codeLines = new List<string>();
                    i++;
                    while (i < lines.Length && codeLines.Count < 28)
                    {
                        string cl = lines[i];
                        string ct = cl.Trim();
                        if (ct.Length >= fenceLen && CountLeading(ct, fenceChar) >= fenceLen && ct.Trim(fenceChar).Length == 0)
                        {
                            i++;
                            break;
                        }
                        codeLines.Add(cl);
                        chars += cl.Length + 1;
                        i++;
                    }
                    if (codeLines.Count >= 28)
                    {
                        while (i < lines.Length)
                        {
                            string ct = lines[i].Trim();
                            i++;
                            if (ct.Length >= fenceLen && CountLeading(ct, fenceChar) >= fenceLen && ct.Trim(fenceChar).Length == 0)
                                break;
                        }
                    }

                    double codeSize = Math.Max(11.5, fontSize * 0.875);
                    stack.Children.Add(new Border
                    {
                        Background = cardBrush,
                        BorderBrush = lineBrush,
                        BorderThickness = new Thickness(1),
                        CornerRadius = new CornerRadius(6),
                        Padding = new Thickness(14, 10, 14, 10),
                        Margin = new Thickness(0, 4, 0, pBottom + 4),
                        Child = new TextBlock
                        {
                            Text = string.Join("\n", codeLines),
                            FontFamily = codeFont,
                            FontSize = codeSize,
                            LineHeight = Math.Round(codeSize * 1.55, 1),
                            Foreground = fgBrush,
                            TextWrapping = TextWrapping.Wrap
                        }
                    });
                    blocks++;
                    continue;
                }

                // 分隔线
                if (IsHorizontalRule(trimmed))
                {
                    stack.Children.Add(new Border
                    {
                        Height = 1,
                        Background = lineBrush,
                        Margin = new Thickness(0, 12, 0, 14)
                    });
                    blocks++;
                    i++;
                    continue;
                }

                // ATX 标题 (# ~ ######)
                int headingLevel = MatchHeading(trimmed, out string headingText);
                if (headingLevel > 0)
                {
                    double scale = headingLevel == 1 ? 1.85
                        : headingLevel == 2 ? 1.45
                        : headingLevel == 3 ? 1.22
                        : headingLevel == 4 ? 1.06
                        : 1.0;
                    double hSize = Math.Round(fontSize * scale, 1);
                    var htb = new TextBlock
                    {
                        FontFamily = headingFont,
                        FontSize = hSize,
                        FontWeight = FontWeights.SemiBold,
                        Foreground = fgBrush,
                        LineHeight = Math.Round(hSize * 1.35, 1),
                        TextWrapping = TextWrapping.Wrap
                    };
                    AddInlines(htb.Inlines, headingText, codeFont, cardBrush, accentBrush, mutedBrush);

                    if (headingLevel <= 2)
                    {
                        stack.Children.Add(new Border
                        {
                            BorderBrush = lineBrush,
                            BorderThickness = new Thickness(0, 0, 0, 1),
                            Padding = new Thickness(0, 0, 0, 6),
                            Margin = new Thickness(0, blocks == 0 ? 0 : 18, 0, 10),
                            Child = htb
                        });
                    }
                    else
                    {
                        htb.Margin = new Thickness(0, blocks == 0 ? 0 : 13, 0, 7);
                        stack.Children.Add(htb);
                    }
                    chars += headingText.Length;
                    blocks++;
                    i++;
                    continue;
                }

                // 引用块
                if (trimmed.StartsWith(">", StringComparison.Ordinal))
                {
                    var quoteLines = new List<string>();
                    while (i < lines.Length && lines[i].TrimStart().StartsWith(">", StringComparison.Ordinal))
                    {
                        string q = lines[i].TrimStart();
                        q = q.Length > 1 && q[1] == ' ' ? q.Substring(2) : q.Substring(1);
                        quoteLines.Add(q);
                        i++;
                    }
                    string quoteText = string.Join(" ", quoteLines).Trim();
                    var qtb = new TextBlock
                    {
                        FontFamily = bodyFont,
                        FontSize = fontSize,
                        LineHeight = bodyLineHeight,
                        Foreground = mutedBrush,
                        TextWrapping = TextWrapping.Wrap
                    };
                    AddInlines(qtb.Inlines, quoteText, codeFont, cardBrush, accentBrush, mutedBrush);
                    stack.Children.Add(new Border
                    {
                        Background = cardBrush,
                        BorderBrush = accentBrush,
                        BorderThickness = new Thickness(3.5, 0, 0, 0),
                        CornerRadius = new CornerRadius(0, 4, 4, 0),
                        Padding = new Thickness(12, 8, 12, 8),
                        Margin = new Thickness(0, 2, 0, pBottom + 2),
                        Child = qtb
                    });
                    chars += quoteText.Length;
                    blocks++;
                    continue;
                }

                // 列表项（含任务列表）
                if (MatchListItem(line, out string marker, out string itemText))
                {
                    var ltb = new TextBlock
                    {
                        FontFamily = bodyFont,
                        FontSize = fontSize,
                        LineHeight = bodyLineHeight,
                        Foreground = fgBrush,
                        TextWrapping = TextWrapping.Wrap,
                        Margin = new Thickness(14, 0, 0, Math.Max(4, pBottom * 0.45))
                    };
                    ltb.Inlines.Add(new Run(marker + " ") { Foreground = accentBrush, FontWeight = FontWeights.SemiBold });
                    AddInlines(ltb.Inlines, itemText, codeFont, cardBrush, accentBrush, mutedBrush);
                    stack.Children.Add(ltb);
                    chars += itemText.Length;
                    blocks++;
                    i++;
                    continue;
                }

                // 管道表格
                if (trimmed.Contains("|") && i + 1 < lines.Length && IsTableSeparator(lines[i + 1].Trim()))
                {
                    var tableLines = new List<string> { FormatTableLine(trimmed) };
                    i += 2;
                    while (i < lines.Length && tableLines.Count < 14)
                    {
                        string row = lines[i].Trim();
                        if (row.Length == 0 || !row.Contains("|")) break;
                        tableLines.Add(FormatTableLine(row));
                        i++;
                    }
                    double tSize = Math.Max(11.5, fontSize * 0.85);
                    string tableText = string.Join("\n", tableLines);
                    stack.Children.Add(new Border
                    {
                        Background = cardBrush,
                        BorderBrush = lineBrush,
                        BorderThickness = new Thickness(1),
                        CornerRadius = new CornerRadius(6),
                        Padding = new Thickness(12, 8, 12, 8),
                        Margin = new Thickness(0, 4, 0, pBottom + 4),
                        Child = new TextBlock
                        {
                            Text = tableText,
                            FontFamily = codeFont,
                            FontSize = tSize,
                            LineHeight = Math.Round(tSize * 1.6, 1),
                            Foreground = fgBrush,
                            TextWrapping = TextWrapping.Wrap
                        }
                    });
                    chars += tableText.Length;
                    blocks++;
                    continue;
                }

                // 普通段落
                var paraLines = new List<string> { trimmed };
                i++;
                while (i < lines.Length)
                {
                    string next = lines[i];
                    string nt = next.Trim();
                    if (nt.Length == 0
                        || IsFenceLine(nt)
                        || IsHorizontalRule(nt)
                        || nt.StartsWith("#", StringComparison.Ordinal)
                        || nt.StartsWith(">", StringComparison.Ordinal)
                        || MatchListItem(next, out _, out _))
                        break;
                    paraLines.Add(nt);
                    i++;
                }

                string paraText = string.Join(" ", paraLines);
                var ptb = new TextBlock
                {
                    FontFamily = bodyFont,
                    FontSize = fontSize,
                    LineHeight = bodyLineHeight,
                    Foreground = fgBrush,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 0, 0, pBottom)
                };
                AddInlines(ptb.Inlines, paraText, codeFont, cardBrush, accentBrush, mutedBrush);
                stack.Children.Add(ptb);
                chars += paraText.Length;
                blocks++;
            }

            return new ScrollViewer
            {
                Background = bgBrush,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Content = stack
            };
        }

        private static bool IsFenceLine(string trimmed)
        {
            if (trimmed.Length < 3) return false;
            return (trimmed[0] == '`' && CountLeading(trimmed, '`') >= 3)
                || (trimmed[0] == '~' && CountLeading(trimmed, '~') >= 3);
        }

        private static int CountLeading(string text, char ch)
        {
            int n = 0;
            while (n < text.Length && text[n] == ch) n++;
            return n;
        }

        private static bool IsHorizontalRule(string trimmed)
        {
            if (trimmed.Length < 3) return false;
            char c = trimmed[0];
            if (c != '-' && c != '*' && c != '_') return false;
            int count = 0;
            for (int i = 0; i < trimmed.Length; i++)
            {
                if (trimmed[i] == c) count++;
                else if (trimmed[i] != ' ' && trimmed[i] != '\t') return false;
            }
            return count >= 3;
        }

        private static int MatchHeading(string trimmed, out string text)
        {
            text = null;
            if (trimmed.Length < 2 || trimmed[0] != '#') return 0;
            int level = CountLeading(trimmed, '#');
            if (level < 1 || level > 6) return 0;
            if (level >= trimmed.Length || (trimmed[level] != ' ' && trimmed[level] != '\t')) return 0;
            text = trimmed.Substring(level).Trim().TrimEnd('#').Trim();
            return level;
        }

        private static bool MatchListItem(string line, out string marker, out string itemText)
        {
            marker = null;
            itemText = null;
            string t = line.TrimStart();
            if (t.Length < 2) return false;

            if ((t[0] == '-' || t[0] == '*' || t[0] == '+') && t[1] == ' ')
            {
                string rest = t.Substring(2).TrimStart();
                if (rest.StartsWith("[ ] ", StringComparison.Ordinal))
                {
                    marker = "\u2610";
                    itemText = rest.Substring(4);
                    return true;
                }
                if (rest.StartsWith("[x] ", StringComparison.OrdinalIgnoreCase))
                {
                    marker = "\u2611";
                    itemText = rest.Substring(4);
                    return true;
                }
                marker = "•";
                itemText = rest;
                return true;
            }

            int digits = 0;
            while (digits < t.Length && digits < 4 && char.IsDigit(t[digits])) digits++;
            if (digits > 0 && digits + 1 < t.Length && (t[digits] == '.' || t[digits] == ')') && t[digits + 1] == ' ')
            {
                marker = t.Substring(0, digits + 1);
                itemText = t.Substring(digits + 2).TrimStart();
                return true;
            }
            return false;
        }

        private static bool IsTableSeparator(string line)
        {
            if (line.Length < 3 || !line.Contains("-")) return false;
            for (int i = 0; i < line.Length; i++)
            {
                char c = line[i];
                if (c != '|' && c != '-' && c != ':' && c != ' ' && c != '\t') return false;
            }
            return true;
        }

        private static string FormatTableLine(string line)
        {
            string trimmed = line.Trim().Trim('|');
            string[] cells = trimmed.Split('|');
            for (int i = 0; i < cells.Length; i++) cells[i] = cells[i].Trim();
            return string.Join("  |  ", cells);
        }

        private static void AddInlines(
            InlineCollection target,
            string text,
            FontFamily codeFont,
            Brush cardBrush,
            Brush accentBrush,
            Brush mutedBrush)
        {
            if (string.IsNullOrEmpty(text)) return;

            int i = 0;
            int plainStart = 0;

            void FlushPlain(int end)
            {
                if (end > plainStart)
                    target.Add(new Run(text.Substring(plainStart, end - plainStart)));
            }

            while (i < text.Length)
            {
                char c = text[i];

                if (c == '`')
                {
                    int close = text.IndexOf('`', i + 1);
                    if (close > i + 1)
                    {
                        FlushPlain(i);
                        target.Add(new Run(" " + text.Substring(i + 1, close - i - 1) + " ")
                        {
                            FontFamily = codeFont,
                            Background = cardBrush
                        });
                        i = close + 1;
                        plainStart = i;
                        continue;
                    }
                }

                if (c == '*' && i + 1 < text.Length && text[i + 1] == '*')
                {
                    int close = text.IndexOf("**", i + 2, StringComparison.Ordinal);
                    if (close > i + 2)
                    {
                        FlushPlain(i);
                        target.Add(new Run(text.Substring(i + 2, close - i - 2))
                        {
                            FontWeight = FontWeights.SemiBold
                        });
                        i = close + 2;
                        plainStart = i;
                        continue;
                    }
                }

                if (c == '!' && i + 1 < text.Length && text[i + 1] == '[')
                {
                    int rb = text.IndexOf(']', i + 2);
                    if (rb > i + 1 && rb + 1 < text.Length && text[rb + 1] == '(')
                    {
                        int rp = text.IndexOf(')', rb + 2);
                        if (rp > rb + 1)
                        {
                            FlushPlain(i);
                            string alt = text.Substring(i + 2, rb - i - 2).Trim();
                            target.Add(new Run(string.IsNullOrEmpty(alt) ? "[图片]" : "[图片: " + alt + "]")
                            {
                                Foreground = mutedBrush,
                                FontStyle = FontStyles.Italic
                            });
                            i = rp + 1;
                            plainStart = i;
                            continue;
                        }
                    }
                }

                if (c == '[')
                {
                    int rb = text.IndexOf(']', i + 1);
                    if (rb > i + 1 && rb + 1 < text.Length && text[rb + 1] == '(')
                    {
                        int rp = text.IndexOf(')', rb + 2);
                        if (rp > rb + 1)
                        {
                            FlushPlain(i);
                            target.Add(new Run(text.Substring(i + 1, rb - i - 1))
                            {
                                Foreground = accentBrush
                            });
                            i = rp + 1;
                            plainStart = i;
                            continue;
                        }
                    }
                }

                i++;
            }

            FlushPlain(text.Length);
        }

        private static FontFamily ResolveFont(string preferred, string fallback)
        {
            try
            {
                string spec = string.IsNullOrWhiteSpace(preferred) ? fallback : preferred + ", " + fallback;
                return new FontFamily(spec);
            }
            catch (Exception)
            {
                return new FontFamily("Microsoft YaHei UI");
            }
        }

        private static Brush ParseFrozenBrush(string hex, Color fallback)
        {
            try
            {
                if (!string.IsNullOrWhiteSpace(hex) && ColorConverter.ConvertFromString(hex) is Color c)
                {
                    var b = new SolidColorBrush(c);
                    b.Freeze();
                    return b;
                }
            }
            catch (Exception) { }
            var fb = new SolidColorBrush(fallback);
            fb.Freeze();
            return fb;
        }

        private static Brush CreateMutedBrush(Brush fgBrush, double opacity)
        {
            if (fgBrush is SolidColorBrush scb)
            {
                Color c = scb.Color;
                var b = new SolidColorBrush(Color.FromArgb((byte)(c.A * opacity), c.R, c.G, c.B));
                b.Freeze();
                return b;
            }
            return fgBrush;
        }
    }
}
