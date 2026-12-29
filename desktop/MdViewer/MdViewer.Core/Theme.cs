using System;
using System.Collections.Generic;
using System.Globalization;

namespace MdViewer.Core
{
    /// <summary>
    /// 主题配色（浅色 / 深色两套）。
    ///
    /// XAML 里统一用 <c>{DynamicResource ThemeXxx}</c> 引用，切主题时由
    /// <see cref="ApplyTo"/> 把值刷进 Application.Resources，界面各处自动跟着变。
    /// 取值见 docs/共享约定.md。
    /// </summary>
    public class Theme
    {
        public string Name { get; set; } = "light";

        /// <summary>窗口底色。</summary>
        public string WindowBg { get; set; } = "#F8FAFC";
        /// <summary>卡片底色（比窗口底色差一档）。</summary>
        public string CardBg { get; set; } = "#FFFFFF";
        public string CardBorder { get; set; } = "#E2E8F0";
        public string TextPrimary { get; set; } = "#1E293B";
        public string TextSecondary { get; set; } = "#475569";
        public string TextMuted { get; set; } = "#64748B";
        public string Accent { get; set; } = "#2563EB";
        public string AccentHover { get; set; } = "#1D4ED8";
        public string OnAccent { get; set; } = "#FFFFFF";
        public string Danger { get; set; } = "#DC2626";
        /// <summary>实心危险按钮底色（深色主题下也保证白字对比度）。</summary>
        public string DangerSolid { get; set; } = "#DC2626";
        public string DangerSolidHover { get; set; } = "#B91C1C";
        public string Success { get; set; } = "#16A34A";
        public string Warning { get; set; } = "#D97706";
        public string Divider { get; set; } = "#E2E8F0";

        public string InputBg { get; set; } = "#FFFFFF";
        public string InputBorder { get; set; } = "#7C8DA6";
        public string InputFg { get; set; } = "#1E293B";

        public string BtnBg { get; set; } = "#FFFFFF";
        public string BtnBorder { get; set; } = "#CBD5E1";
        public string BtnFg { get; set; } = "#475569";
        public string HoverBg { get; set; } = "#F1F5F9";
        public string PressedBg { get; set; } = "#E2E8F0";
        public string DisabledFg { get; set; } = "#CBD5E1";

        /// <summary>表格表头底色。</summary>
        public string GridHeaderBg { get; set; } = "#F1F5F9";
        /// <summary>表格斑马纹底色。</summary>
        public string GridAltBg { get; set; } = "#FBFCFE";
        public string GridLine { get; set; } = "#E2E8F0";
        public string SelectionBg { get; set; } = "#DBEAFE";
        public string SelectionFg { get; set; } = "#1E293B";

        /// <summary>差异单元格底色（diff 语义色，不是涨跌色）。</summary>
        public string DiffCellBg { get; set; } = "#FEF3C7";
        public string DiffCellFg { get; set; } = "#92400E";
        /// <summary>仅 A 有 / 仅 B 有的行标色。</summary>
        public string OnlyAFg { get; set; } = "#DC2626";
        public string OnlyBFg { get; set; } = "#16A34A";

        /// <summary>侧栏 / 导航底色。</summary>
        public string NavBg { get; set; } = "#F1F5F9";
        public string NavActiveBg { get; set; } = "#DBEAFE";
        public string NavActiveFg { get; set; } = "#1D4ED8";
        public string NavFg { get; set; } = "#475569";

        /// <summary>标签栏槽位底色与非活动标签悬停底色。</summary>
        public string TabStripBg { get; set; } = "#E6EBF2";
        public string TabHoverBg { get; set; } = "#F1F5F9";

        /// <summary>滚动条滑块。</summary>
        public string ScrollThumb { get; set; } = "#CBD5E1";
        public string TrackBg { get; set; } = "#F1F5F9";

        public static Theme Light() => new Theme();

        public static Theme Dark() => new Theme
        {
            Name = "dark",
            WindowBg = "#1E293B",
            CardBg = "#0F172A",
            CardBorder = "#334155",
            TextPrimary = "#E2E8F0",
            TextSecondary = "#CBD5E1",
            TextMuted = "#94A3B8",
            Accent = "#3B82F6",
            AccentHover = "#60A5FA",
            OnAccent = "#FFFFFF",
            Danger = "#F87171",
            DangerSolid = "#B91C1C",
            DangerSolidHover = "#DC2626",
            Success = "#4ADE80",
            Warning = "#FBBF24",
            Divider = "#334155",

            InputBg = "#0F172A",
            InputBorder = "#64748B",
            InputFg = "#E2E8F0",

            BtnBg = "#1E293B",
            BtnBorder = "#475569",
            BtnFg = "#CBD5E1",
            HoverBg = "#27364D",
            PressedBg = "#334155",
            DisabledFg = "#64748B",

            GridHeaderBg = "#16233A",
            GridAltBg = "#16203A",
            GridLine = "#334155",
            SelectionBg = "#1D3A63",
            SelectionFg = "#E2E8F0",

            DiffCellBg = "#4A3A12",
            DiffCellFg = "#FDE68A",
            OnlyAFg = "#F87171",
            OnlyBFg = "#4ADE80",

            NavBg = "#16233A",
            NavActiveBg = "#1D3A63",
            NavActiveFg = "#93C5FD",
            NavFg = "#94A3B8",

            TabStripBg = "#263244",
            TabHoverBg = "#313F54",

            ScrollThumb = "#475569",
            TrackBg = "#1E293B"
        };

        public static Theme Get(string name) =>
            string.Equals(name, "dark", StringComparison.OrdinalIgnoreCase) ? Dark() : Light();

        /// <summary>
        /// 由正文主题派生整套界面配色。
        ///
        /// 0.5.0 起不再是「浅底 / 深底两套骨架 + 只换主色」：主题自带 Bg/Fg/Line/Card 四个壳色，
        /// 其余 30 多个字段全部由这四个色混出来（明度阶梯 0.02 / 0.04 / 0.07 / 0.12 ……）。
        /// 好处是「换一套主题 = 整机换肤」，而维护成本仍然只有主题里的四个色值；
        /// 代价是不能再给某套主题单独微调某一个字段 —— 需要微调就给它写更准的 Bg/Fg/Line/Card。
        /// </summary>
        public static Theme ForMarkdownTheme(MarkdownTheme markdown)
        {
            if (markdown == null) return Light();

            Theme theme = markdown.IsDark ? Dark() : Light();
            theme.Name = markdown.Id;

            // 老配置 / 手写主题可能没填壳色，退回骨架值，不至于变成一片黑
            string bg = Pick(markdown.Bg, markdown.SwatchBg, theme.CardBg);
            string fg = Pick(markdown.Fg, markdown.SwatchFg, theme.TextPrimary);
            string line = Pick(markdown.Line, theme.Divider);
            string card = Pick(markdown.Card, Mix(bg, fg, 0.04));

            theme.WindowBg = bg;
            theme.CardBg = card;
            theme.CardBorder = line;
            theme.Divider = line;
            theme.GridLine = line;

            theme.TextPrimary = fg;
            string navBg = Mix(bg, fg, markdown.IsDark ? 0.05 : 0.035);
            string hoverBg = Mix(bg, fg, 0.07);
            string tabStripBg = Mix(bg, fg, 0.085);
            string tabHoverBg = markdown.IsDark ? Mix(bg, fg, 0.135) : Mix(bg, fg, 0.042);
            string inputBg = Mix(bg, fg, 0.02);

            // 可读性优先：浅色/低对比主题下不让次级与弱化文字在窗口/卡片/侧栏/悬停/标签栏底上跌破 WCAG AA 4.5:1，
            // 也不让输入框边界跌破非文本对比度 3:1；高对比主题仍保留原来的层次感。
            string[] textBgs = { bg, card, navBg, hoverBg, tabStripBg, tabHoverBg };
            theme.TextSecondary = MixForMinContrast(fg, bg, 0.20, 0.20, 4.5, increaseAmount: false, textBgs);
            theme.TextMuted = MixForMinContrast(fg, bg, 0.42, 0.42, 4.5, increaseAmount: false, textBgs);
            theme.TabStripBg = tabStripBg;
            theme.TabHoverBg = tabHoverBg;

            theme.InputBg = inputBg;
            theme.InputBorder = MixForMinContrast(bg, fg, 0.28, 0.70, 3.0, increaseAmount: true, bg, card, inputBg);
            theme.InputFg = fg;

            theme.BtnBg = Mix(bg, fg, 0.04);
            theme.BtnBorder = Mix(bg, fg, 0.22);
            theme.BtnFg = Mix(fg, bg, 0.08);
            theme.HoverBg = Mix(bg, fg, 0.07);
            theme.PressedBg = Mix(bg, fg, 0.12);
            theme.DisabledFg = Mix(fg, bg, 0.55);

            theme.GridHeaderBg = Mix(bg, fg, 0.05);
            theme.GridAltBg = Mix(bg, fg, 0.025);
            theme.ScrollThumb = Mix(bg, fg, 0.28);
            theme.TrackBg = bg;

            string accent = string.IsNullOrWhiteSpace(markdown.Accent) ? theme.Accent : markdown.Accent.Trim();
            string hover = string.IsNullOrWhiteSpace(markdown.AccentHover) ? accent : markdown.AccentHover.Trim();

            theme.Accent = accent;
            theme.AccentHover = hover;
            theme.OnAccent = ContrastOn(accent, theme.OnAccent);
            // 选中底色优先压到「主色文字仍 ≥4.5:1」的最浓淡底，既保留主色高亮，又不牺牲可读性。
            double navMix = markdown.IsDark ? 0.24 : 0.12;
            string navActiveBg = Mix(bg, accent, navMix);
            while (ContrastRatio(accent, navActiveBg) < 4.5 && navMix > 0.04)
            {
                navMix -= 0.02;
                navActiveBg = Mix(bg, accent, navMix);
            }
            theme.NavActiveBg = navActiveBg;
            // 高饱和强调色（如亮黄/纯蓝）在某些明暗底色上对比度可能跌破 4.5:1，向正文色/黑白极值收敛兜底
            theme.NavActiveFg = EnsureTextContrast(accent, fg, 4.5, navActiveBg, navBg, theme.HoverBg);
            theme.SelectionBg = Mix(bg, accent, markdown.IsDark ? 0.32 : 0.18);
            theme.SelectionFg = theme.TextPrimary;

            theme.NavBg = navBg;
            theme.NavFg = theme.TextSecondary;

            // 语义色（对错 / 增删 / 差异）跟明暗走，不跟主题走：这是信号，不是风格
            return theme;
        }

        /// <summary>取第一个非空的颜色值。</summary>
        private static string Pick(params string[] candidates)
        {
            for (int i = 0; i < candidates.Length; i++)
            {
                if (!string.IsNullOrWhiteSpace(candidates[i])) return candidates[i].Trim();
            }
            return "#808080";
        }

        // ───────────── 颜色小工具（Core 不引用 WPF，所以自己算） ─────────────

        private struct Rgb
        {
            public int R;
            public int G;
            public int B;
        }

        private static bool TryParseColor(string hex, out Rgb value)
        {
            value = new Rgb();
            if (string.IsNullOrWhiteSpace(hex)) return false;

            string text = hex.Trim();
            if (text.Length > 0 && text[0] == '#') text = text.Substring(1);
            if (text.Length == 3)
                text = new string(new[] { text[0], text[0], text[1], text[1], text[2], text[2] });
            if (text.Length != 6) return false;

            int parsed;
            if (!int.TryParse(text, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out parsed)) return false;

            value = new Rgb
            {
                R = (parsed >> 16) & 0xFF,
                G = (parsed >> 8) & 0xFF,
                B = parsed & 0xFF
            };
            return true;
        }

        /// <summary>把 accent 按 amount 比例混进背景色，得到「压低饱和度的高亮底色」。</summary>
        private static string Mix(string background, string accent, double amount)
        {
            Rgb back, front;
            if (!TryParseColor(background, out back) || !TryParseColor(accent, out front))
                return string.IsNullOrWhiteSpace(accent) ? background : accent;

            double ratio = Math.Max(0, Math.Min(1, amount));
            return "#"
                + Blend(back.R, front.R, ratio)
                + Blend(back.G, front.G, ratio)
                + Blend(back.B, front.B, ratio);
        }

        /// <summary>
        /// 在保证与 <paramref name="against"/> 的对比度不低于 <paramref name="minRatio"/> 的前提下取最接近
        /// <paramref name="startAmount"/> 的混合色。文本色用 <c>increaseAmount:false</c>（对比不够就向原前景色回收），
        /// 边框色用 <c>increaseAmount:true</c>（对比不够就继续向文本色靠拢）。
        /// </summary>
        private static string MixForMinContrast(string from, string to, double startAmount, double maxAmount, double minRatio, bool increaseAmount, params string[] backgrounds)
        {
            string start = Mix(from, to, startAmount);
            if (MeetsContrast(start, minRatio, backgrounds)) return start;

            string endpoint = Mix(from, to, increaseAmount ? maxAmount : 0.0);
            if (!MeetsContrast(endpoint, minRatio, backgrounds)) return endpoint;

            double lo = increaseAmount ? startAmount : 0.0;
            double hi = increaseAmount ? maxAmount : startAmount;
            string best = endpoint;
            for (int i = 0; i < 18; i++)
            {
                double mid = (lo + hi) * 0.5;
                string candidate = Mix(from, to, mid);
                if (MeetsContrast(candidate, minRatio, backgrounds))
                {
                    best = candidate;
                    if (increaseAmount) hi = mid;
                    else lo = mid;
                }
                else
                {
                    if (increaseAmount) lo = mid;
                    else hi = mid;
                }
            }
            return best;
        }

        /// <summary>
        /// 正文页 CSS 用的可读文字色：优先保留 preferred；若在任一背景上不足 <paramref name="minRatio"/>，
        /// 就把 preferred 向 fg 混合到刚好达标（不改主题原始调色板）。
        /// </summary>
        internal static string EnsureTextContrast(string preferred, string fg, double minRatio, params string[] backgrounds)
        {
            if (string.IsNullOrWhiteSpace(preferred)) return fg;
            if (MeetsContrast(preferred, minRatio, backgrounds)) return preferred;
            Rgb f;
            if (!TryParseColor(fg, out f)) return preferred;

            string target = fg;
            if (!MeetsContrast(target, minRatio, backgrounds))
            {
                const string lightExtreme = "#FFFFFF";
                const string darkExtreme = "#0B1220";
                if (MeetsContrast(lightExtreme, minRatio, backgrounds))
                    target = lightExtreme;
                else if (MeetsContrast(darkExtreme, minRatio, backgrounds))
                    target = darkExtreme;
                else
                    return fg;
            }

            double lo = 0.0, hi = 1.0;
            string best = target;
            for (int i = 0; i < 20; i++)
            {
                double mid = (lo + hi) * 0.5;
                string candidate = Mix(preferred, target, mid);
                if (MeetsContrast(candidate, minRatio, backgrounds))
                {
                    best = candidate;
                    hi = mid;
                }
                else
                {
                    lo = mid;
                }
            }
            return best;
        }

        /// <summary>在主色填充上选对比度更高的前景色（白或深墨蓝），若仍不足 4.5:1 则微调主色。</summary>
        internal static string EnsureSolidAccent(string accent, out string onAccent, double minRatio = 4.5)
        {
            onAccent = PickOnColor(accent);
            if (string.IsNullOrWhiteSpace(accent) || ContrastRatio(onAccent, accent) >= minRatio)
                return accent;

            string shiftTarget = string.Equals(onAccent, "#FFFFFF", StringComparison.OrdinalIgnoreCase)
                ? "#0B1220"
                : "#FFFFFF";
            if (ContrastRatio(onAccent, shiftTarget) < minRatio)
                return accent;

            double lo = 0.0, hi = 1.0;
            string best = shiftTarget;
            for (int i = 0; i < 20; i++)
            {
                double mid = (lo + hi) * 0.5;
                string candidate = Mix(accent, shiftTarget, mid);
                if (ContrastRatio(onAccent, candidate) >= minRatio)
                {
                    best = candidate;
                    hi = mid;
                }
                else
                {
                    lo = mid;
                }
            }
            return best;
        }

        /// <summary>在主色填充上选对比度更高的前景色（白或深墨蓝）。</summary>
        internal static string PickOnColor(string accent)
        {
            const string white = "#FFFFFF";
            const string dark = "#0B1220";
            double cw = ContrastRatio(white, accent);
            double cd = ContrastRatio(dark, accent);
            return cw >= cd ? white : dark;
        }

        private static bool MeetsContrast(string color, double minRatio, string[] backgrounds)
        {
            if (backgrounds == null) return true;
            for (int i = 0; i < backgrounds.Length; i++)
            {
                if (string.IsNullOrWhiteSpace(backgrounds[i])) continue;
                if (ContrastRatio(color, backgrounds[i]) < minRatio) return false;
            }
            return true;
        }

        /// <summary>WCAG 2.x 相对亮度对比度，用于主题派生色兜底。</summary>
        private static double ContrastRatio(string a, string b)
        {
            Rgb ca, cb;
            if (!TryParseColor(a, out ca) || !TryParseColor(b, out cb)) return 1.0;
            double la = RelativeLuminance(ca);
            double lb = RelativeLuminance(cb);
            double hi = Math.Max(la, lb);
            double lo = Math.Min(la, lb);
            return (hi + 0.05) / (lo + 0.05);
        }

        private static double RelativeLuminance(Rgb c)
        {
            return 0.2126 * LinearChannel(c.R) + 0.7152 * LinearChannel(c.G) + 0.0722 * LinearChannel(c.B);
        }

        private static double LinearChannel(int value)
        {
            double s = value / 255.0;
            return s <= 0.03928 ? s / 12.92 : Math.Pow((s + 0.055) / 1.055, 2.4);
        }

        private static string Blend(int from, int to, double amount)
        {
            int value = (int)Math.Round(from + (to - from) * amount);
            if (value < 0) value = 0;
            if (value > 255) value = 255;
            return value.ToString("X2", CultureInfo.InvariantCulture);
        }

        /// <summary>主色偏亮（Nord 的冰蓝、Dracula 的浅紫）时白字看不清，得换成深色字。</summary>
        private static string ContrastOn(string accent, string fallback)
        {
            Rgb color;
            if (!TryParseColor(accent, out color)) return fallback;

            double luminance = (0.299 * color.R + 0.587 * color.G + 0.114 * color.B) / 255.0;
            return luminance > 0.62 ? "#0B1220" : "#FFFFFF";
        }

        /// <summary>
        /// 主按钮专用色：正文链接用的 Accent 饱和度太高，大面积铺在按钮上很刺眼。
        /// 这里把 Accent 往自身灰度混一部分（降饱和），再整体压暗一点，得到沉稳的钢蓝色。
        /// 色相保留，明暗主题都按同一套公式走。
        /// </summary>
        private static string MuteForButton(string hex)
        {
            Rgb c;
            if (!TryParseColor(hex, out c)) return hex;

            double gray = 0.299 * c.R + 0.587 * c.G + 0.114 * c.B;
            const double mute = 0.55;   // 往灰度混的比例：越大越柔和
            const double dim = 0.90;    // 整体压暗，保住白字对比度

            int r = (int)Math.Round((c.R + (gray - c.R) * mute) * dim);
            int g = (int)Math.Round((c.G + (gray - c.G) * mute) * dim);
            int b = (int)Math.Round((c.B + (gray - c.B) * mute) * dim);
            return "#" + ByteHex(r) + ByteHex(g) + ByteHex(b);
        }

        private static string ByteHex(int v)
        {
            if (v < 0) v = 0;
            if (v > 255) v = 255;
            return v.ToString("X2", CultureInfo.InvariantCulture);
        }

        /// <summary>
        /// 亮色主色（Gruvbox 的亮黄、Catppuccin 的浅紫等）柔化后底色仍然偏浅，
        /// 代码会把按钮文字自动切成黑色 —— 浅底黑字很难看。
        /// 这里改成把底色压暗，保证所有主题都用白字，且对比度够读。
        /// </summary>
        private static string DarkenForWhiteText(string hex)
        {
            Rgb c;
            if (!TryParseColor(hex, out c)) return hex;

            double luminance = (0.299 * c.R + 0.587 * c.G + 0.114 * c.B) / 255.0;
            // 0.45 以下白字对比度约 5:1；只压暗过亮的，不动本来就已经沉稳的颜色
            const double target = 0.45;
            if (luminance <= target) return hex;

            double ratio = target / luminance;
            return "#" + ByteHex((int)Math.Round(c.R * ratio))
                       + ByteHex((int)Math.Round(c.G * ratio))
                       + ByteHex((int)Math.Round(c.B * ratio));
        }

        /// <summary>主题字段名 → WPF 资源键（XAML 里写 {DynamicResource ThemeXxx}）。</summary>
        public Dictionary<string, string> ToResourceMap()
        {
            // 主按钮的三个专用资源：只影响 PrimaryButton，正文链接 / 目录高亮仍用原 Accent。
            // 底色先降饱和、再按亮度压暗到白字可读，所有主题统一白字，不再出现浅底黑字。
            string buttonAccent = DarkenForWhiteText(MuteForButton(Accent));
            string buttonHover = DarkenForWhiteText(MuteForButton(AccentHover));
            const string buttonOn = "#FFFFFF";

            return new Dictionary<string, string>(StringComparer.Ordinal)
            {
                { "ThemeButtonAccent", buttonAccent },
                { "ThemeButtonAccentHover", buttonHover },
                { "ThemeButtonOn", buttonOn },
                { "ThemeWindowBg", WindowBg },
                { "ThemeCardBg", CardBg },
                { "ThemeCardBorder", CardBorder },
                { "ThemeTextPrimary", TextPrimary },
                { "ThemeTextSecondary", TextSecondary },
                { "ThemeTextMuted", TextMuted },
                { "ThemeAccent", Accent },
                { "ThemeAccentHover", AccentHover },
                { "ThemeOnAccent", OnAccent },
                { "ThemeDanger", Danger },
                { "ThemeDangerSolid", DangerSolid },
                { "ThemeDangerSolidHover", DangerSolidHover },
                { "ThemeSuccess", Success },
                { "ThemeWarning", Warning },
                { "ThemeDivider", Divider },
                { "ThemeInputBg", InputBg },
                { "ThemeInputBorder", InputBorder },
                { "ThemeInputFg", InputFg },
                { "ThemeBtnBg", BtnBg },
                { "ThemeBtnBorder", BtnBorder },
                { "ThemeBtnFg", BtnFg },
                { "ThemeHoverBg", HoverBg },
                { "ThemePressedBg", PressedBg },
                { "ThemeDisabledFg", DisabledFg },
                { "ThemeGridHeaderBg", GridHeaderBg },
                { "ThemeGridAltBg", GridAltBg },
                { "ThemeGridLine", GridLine },
                { "ThemeSelectionBg", SelectionBg },
                { "ThemeSelectionFg", SelectionFg },
                { "ThemeDiffCellBg", DiffCellBg },
                { "ThemeDiffCellFg", DiffCellFg },
                { "ThemeOnlyAFg", OnlyAFg },
                { "ThemeOnlyBFg", OnlyBFg },
                { "ThemeNavBg", NavBg },
                { "ThemeNavActiveBg", NavActiveBg },
                { "ThemeNavActiveFg", NavActiveFg },
                { "ThemeNavFg", NavFg },
                { "ThemeTabStripBg", TabStripBg },
                { "ThemeTabHoverBg", TabHoverBg },
                { "ThemeScrollThumb", ScrollThumb },
                { "ThemeTrackBg", TrackBg }
            };
        }
    }
}
