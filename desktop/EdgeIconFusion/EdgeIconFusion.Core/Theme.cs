using System;
using System.Collections.Generic;

namespace EdgeIconFusion.Core
{
    /// <summary>
    /// 深浅色主题配色（与 WadeToolbox 共享视觉规范保持一致）。
    /// </summary>
    public class Theme
    {
        public string Name { get; set; } = "light";

        public string WindowBg { get; set; } = "#F8FAFC";
        public string CardBg { get; set; } = "#FFFFFF";
        public string CardBorder { get; set; } = "#E2E8F0";
        public string TextPrimary { get; set; } = "#1E293B";
        public string TextSecondary { get; set; } = "#475569";
        public string TextMuted { get; set; } = "#64748B";
        public string Accent { get; set; } = "#2563EB";
        public string AccentHover { get; set; } = "#1D4ED8";
        public string AccentPressed { get; set; } = "#1E40AF";
        public string AccentSoftBg { get; set; } = "#EFF6FF";
        public string AccentSoftBorder { get; set; } = "#BFDBFE";
        public string AccentSoftHover { get; set; } = "#DBEAFE";
        public string OnAccent { get; set; } = "#FFFFFF";
        public string Danger { get; set; } = "#DC2626";
        public string DangerHover { get; set; } = "#B91C1C";
        public string DangerBg { get; set; } = "#FEF2F2";
        public string DangerBorder { get; set; } = "#FECACA";
        public string DangerSoftHover { get; set; } = "#FEE2E2";
        public string Success { get; set; } = "#16A34A";
        public string SuccessBg { get; set; } = "#F0FDF4";
        public string SuccessBorder { get; set; } = "#BBF7D0";
        public string Warning { get; set; } = "#D97706";
        public string WarningBg { get; set; } = "#FFFBEB";
        public string WarningBorder { get; set; } = "#FDE68A";
        public string Divider { get; set; } = "#E2E8F0";

        public string InputBg { get; set; } = "#FFFFFF";
        public string InputBorder { get; set; } = "#CBD5E1";
        public string InputFg { get; set; } = "#1E293B";

        public string BtnBg { get; set; } = "#F8FAFC";
        public string BtnBorder { get; set; } = "#CBD5E1";
        public string BtnFg { get; set; } = "#1E293B";
        public string HoverBg { get; set; } = "#EEF2F7";
        public string PressedBg { get; set; } = "#E2E8F0";
        public string DisabledFg { get; set; } = "#94A3B8";

        public string GridHeaderBg { get; set; } = "#F1F5F9";
        public string GridAltBg { get; set; } = "#F8FAFC";
        public string GridLine { get; set; } = "#E2E8F0";
        public string SelectionBg { get; set; } = "#DBEAFE";
        public string SelectionFg { get; set; } = "#1E293B";
        public string HighlightBg { get; set; } = "#FEF3C7";
        public string HighlightBorder { get; set; } = "#F59E0B";

        public string NavBg { get; set; } = "#F1F5F9";
        public string NavActiveBg { get; set; } = "#DBEAFE";
        public string NavActiveFg { get; set; } = "#1D4ED8";
        public string NavFg { get; set; } = "#475569";

        public string ScrollThumb { get; set; } = "#CBD5E1";
        public string TrackBg { get; set; } = "#F1F5F9";

        public static Theme Light() => new Theme();

        public static Theme Dark() => new Theme
        {
            Name = "dark",
            WindowBg = "#0F172A",
            CardBg = "#1E293B",
            CardBorder = "#334155",
            TextPrimary = "#E2E8F0",
            TextSecondary = "#CBD5E1",
            TextMuted = "#94A3B8",
            Accent = "#3B82F6",
            AccentHover = "#2563EB",
            AccentPressed = "#1D4ED8",
            AccentSoftBg = "#172A46",
            AccentSoftBorder = "#2B4C7E",
            AccentSoftHover = "#1E3A63",
            OnAccent = "#FFFFFF",
            Danger = "#F87171",
            DangerHover = "#EF4444",
            DangerBg = "#35171A",
            DangerBorder = "#7F1D1D",
            DangerSoftHover = "#4A1E24",
            Success = "#4ADE80",
            SuccessBg = "#102A1B",
            SuccessBorder = "#14532D",
            Warning = "#FBBF24",
            WarningBg = "#33260F",
            WarningBorder = "#78350F",
            Divider = "#334155",

            InputBg = "#0F172A",
            InputBorder = "#475569",
            InputFg = "#E2E8F0",

            BtnBg = "#263449",
            BtnBorder = "#475569",
            BtnFg = "#E2E8F0",
            HoverBg = "#31425B",
            PressedBg = "#3B4F6B",
            DisabledFg = "#64748B",

            GridHeaderBg = "#16233A",
            GridAltBg = "#172133",
            GridLine = "#334155",
            SelectionBg = "#1D3A63",
            SelectionFg = "#E2E8F0",
            HighlightBg = "#423315",
            HighlightBorder = "#F59E0B",

            NavBg = "#16233A",
            NavActiveBg = "#1D3A63",
            NavActiveFg = "#93C5FD",
            NavFg = "#94A3B8",

            ScrollThumb = "#475569",
            TrackBg = "#1E293B"
        };

        public static Theme Get(string name) =>
            string.Equals(name, "dark", StringComparison.OrdinalIgnoreCase) ? Dark() : Light();

        public Dictionary<string, string> ToResourceMap()
        {
            return new Dictionary<string, string>(StringComparer.Ordinal)
            {
                { "ThemeWindowBg", WindowBg },
                { "ThemeCardBg", CardBg },
                { "ThemeCardBorder", CardBorder },
                { "ThemeTextPrimary", TextPrimary },
                { "ThemeTextSecondary", TextSecondary },
                { "ThemeTextMuted", TextMuted },
                { "ThemeAccent", Accent },
                { "ThemeAccentHover", AccentHover },
                { "ThemeAccentPressed", AccentPressed },
                { "ThemeAccentSoftBg", AccentSoftBg },
                { "ThemeAccentSoftBorder", AccentSoftBorder },
                { "ThemeAccentSoftHover", AccentSoftHover },
                { "ThemeOnAccent", OnAccent },
                { "ThemeDanger", Danger },
                { "ThemeDangerHover", DangerHover },
                { "ThemeDangerBg", DangerBg },
                { "ThemeDangerBorder", DangerBorder },
                { "ThemeDangerSoftHover", DangerSoftHover },
                { "ThemeSuccess", Success },
                { "ThemeSuccessBg", SuccessBg },
                { "ThemeSuccessBorder", SuccessBorder },
                { "ThemeWarning", Warning },
                { "ThemeWarningBg", WarningBg },
                { "ThemeWarningBorder", WarningBorder },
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
                { "ThemeHighlightBg", HighlightBg },
                { "ThemeHighlightBorder", HighlightBorder },
                { "ThemeNavBg", NavBg },
                { "ThemeNavActiveBg", NavActiveBg },
                { "ThemeNavActiveFg", NavActiveFg },
                { "ThemeNavFg", NavFg },
                { "ThemeScrollThumb", ScrollThumb },
                { "ThemeTrackBg", TrackBg }
            };
        }
    }
}
