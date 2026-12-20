using System;
using System.Collections.Generic;

namespace DuckLens.Core
{
    /// <summary>
    /// 主题配色（浅色 / 深色两套），与 WadeToolbox 其余工具保持视觉一致。
    /// </summary>
    public sealed class Theme
    {
        public string Name { get; set; } = "light";

        public string WindowBg { get; set; } = "#F8FAFC";
        public string CardBg { get; set; } = "#FFFFFF";
        public string CardBorder { get; set; } = "#E2E8F0";
        public string TextPrimary { get; set; } = "#1E293B";
        public string TextSecondary { get; set; } = "#475569";
        public string TextMuted { get; set; } = "#94A3B8";
        public string Accent { get; set; } = "#0284C7";
        public string AccentHover { get; set; } = "#0369A1";
        public string AccentSoftBg { get; set; } = "#E0F2FE";
        public string OnAccent { get; set; } = "#FFFFFF";
        public string Danger { get; set; } = "#DC2626";
        public string DangerHover { get; set; } = "#B91C1C";
        public string Success { get; set; } = "#16A34A";
        public string Warning { get; set; } = "#D97706";
        public string Divider { get; set; } = "#E2E8F0";

        public string InputBg { get; set; } = "#FFFFFF";
        public string InputBorder { get; set; } = "#CBD5E1";
        public string InputFg { get; set; } = "#1E293B";

        public string BtnBg { get; set; } = "#FFFFFF";
        public string BtnBorder { get; set; } = "#CBD5E1";
        public string BtnFg { get; set; } = "#334155";
        public string HoverBg { get; set; } = "#F1F5F9";
        public string PressedBg { get; set; } = "#E2E8F0";
        public string DisabledFg { get; set; } = "#CBD5E1";

        public string GridHeaderBg { get; set; } = "#F1F5F9";
        public string GridAltBg { get; set; } = "#F8FAFC";
        public string GridLine { get; set; } = "#E2E8F0";
        public string SelectionBg { get; set; } = "#DBEAFE";
        public string SelectionFg { get; set; } = "#0F172A";
        public string NullFg { get; set; } = "#94A3B8";

        public string SidebarBg { get; set; } = "#FFFFFF";
        public string ToolbarBg { get; set; } = "#FFFFFF";
        public string StatusBarBg { get; set; } = "#F1F5F9";
        public string DropOverlayBg { get; set; } = "#E0F2FE";
        public string DropOverlayBorder { get; set; } = "#0284C7";

        public string EditorBg { get; set; } = "#FFFFFF";
        public string EditorFg { get; set; } = "#0F172A";
        public string EditorLineNumFg { get; set; } = "#94A3B8";
        public string EditorCurrentLineBg { get; set; } = "#F1F5F9";
        public string EditorSelectionBg { get; set; } = "#BFDBFE";

        public string ScrollThumb { get; set; } = "#CBD5E1";
        public string TrackBg { get; set; } = "#F1F5F9";

        public static Theme Light() => new Theme();

        public static Theme Dark() => new Theme
        {
            Name = "dark",
            WindowBg = "#0F172A",
            CardBg = "#111827",
            CardBorder = "#334155",
            TextPrimary = "#E2E8F0",
            TextSecondary = "#CBD5E1",
            TextMuted = "#94A3B8",
            Accent = "#38BDF8",
            AccentHover = "#0EA5E9",
            AccentSoftBg = "#0C4A6E",
            OnAccent = "#0F172A",
            Danger = "#F87171",
            DangerHover = "#EF4444",
            Success = "#4ADE80",
            Warning = "#FBBF24",
            Divider = "#334155",

            InputBg = "#0F172A",
            InputBorder = "#475569",
            InputFg = "#E2E8F0",

            BtnBg = "#1E293B",
            BtnBorder = "#475569",
            BtnFg = "#E2E8F0",
            HoverBg = "#27364D",
            PressedBg = "#334155",
            DisabledFg = "#64748B",

            GridHeaderBg = "#1E293B",
            GridAltBg = "#162033",
            GridLine = "#334155",
            SelectionBg = "#1D3A63",
            SelectionFg = "#F8FAFC",
            NullFg = "#64748B",

            SidebarBg = "#111827",
            ToolbarBg = "#1E293B",
            StatusBarBg = "#1E293B",
            DropOverlayBg = "#0C4A6E",
            DropOverlayBorder = "#38BDF8",

            EditorBg = "#0B1120",
            EditorFg = "#E2E8F0",
            EditorLineNumFg = "#64748B",
            EditorCurrentLineBg = "#172033",
            EditorSelectionBg = "#1E3A5F",

            ScrollThumb = "#475569",
            TrackBg = "#0F172A"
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
                { "ThemeAccentSoftBg", AccentSoftBg },
                { "ThemeOnAccent", OnAccent },
                { "ThemeDanger", Danger },
                { "ThemeDangerHover", DangerHover },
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
                { "ThemeNullFg", NullFg },
                { "ThemeSidebarBg", SidebarBg },
                { "ThemeToolbarBg", ToolbarBg },
                { "ThemeStatusBarBg", StatusBarBg },
                { "ThemeDropOverlayBg", DropOverlayBg },
                { "ThemeDropOverlayBorder", DropOverlayBorder },
                { "ThemeEditorBg", EditorBg },
                { "ThemeEditorFg", EditorFg },
                { "ThemeEditorLineNumFg", EditorLineNumFg },
                { "ThemeEditorCurrentLineBg", EditorCurrentLineBg },
                { "ThemeEditorSelectionBg", EditorSelectionBg },
                { "ThemeScrollThumb", ScrollThumb },
                { "ThemeTrackBg", TrackBg }
            };
        }
    }
}
