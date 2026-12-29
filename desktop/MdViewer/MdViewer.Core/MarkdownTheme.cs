using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.Json;

namespace MdViewer.Core
{
    /// <summary>
    /// 一套正文排版主题的元数据。
    ///
    /// 真正的正文配色写在 Assets/themes.json 里（单一数据源），CSS 由本类生成：
    /// <see cref="MarkdownThemes.Css"/> 会输出每套主题的 <c>html[data-theme="&lt;Id&gt;"]</c> 变量块，
    /// <see cref="MarkdownRenderer"/> 把这段 CSS 注入页面。这里保留「界面需要知道」的
    /// 明暗、主色、预览色，以及 <see cref="Bg"/>/<see cref="Fg"/>/<see cref="Line"/>/<see cref="Card"/>
    /// 四个界面底色 —— 界面壳由这四个色派生（见 Theme.ForMarkdownTheme）。
    ///
    /// 加一套主题只改 themes.json 一条；不再需要在 CSS 和 C# 各抄一遍。
    /// </summary>
    public sealed class MarkdownTheme
    {
        /// <summary>对应 css 里 data-theme 的值，也是写进 settings.json 的东西。</summary>
        public string Id { get; set; }

        public string Name { get; set; }

        /// <summary>深色主题：决定界面走深色配色、以及「跟随系统」时该挑哪一组。</summary>
        public bool IsDark { get; set; }

        /// <summary>主色（链接、强调、进度条、界面高亮）。必须与 css 里的 --accent 一致。</summary>
        public string Accent { get; set; }

        public string AccentHover { get; set; }

        /// <summary>工具栏主题面板里的预览底色 / 前景色。</summary>
        public string SwatchBg { get; set; }
        public string SwatchFg { get; set; }

        /// <summary>正文底色，界面窗口底色的基准。必须与 css 里的 --bg 一致。</summary>
        public string Bg { get; set; }

        /// <summary>正文前景色，界面文字色与所有派生色的基准。必须与 css 里的 --fg 一致。</summary>
        public string Fg { get; set; }

        /// <summary>分隔线底色，界面边框与分隔线的基准。必须与 css 里的 --line 一致。</summary>
        public string Line { get; set; }

        /// <summary>卡片底色（代码块 / 引用块背景）。留空则由 Bg 与 Fg 混出来。</summary>
        public string Card { get; set; }

        /// <summary>这套主题的全部 CSS 变量（--bg / --fg / --accent …），由 themes.json 提供。</summary>
        public Dictionary<string, string> Vars { get; set; } = new Dictionary<string, string>();

        /// <summary>
        /// 明暗配对：Ctrl+Shift+D 切换时跳到哪一套。
        /// 命名成对的（github-light/github-dark）可以靠后缀猜，Catppuccin 这种
        /// （latte / mocha）猜不出来，得显式写。
        /// </summary>
        public string PairId { get; set; }

        /// <summary>一句话风格说明，设置窗口里给个提示。</summary>
        public string Note { get; set; }

        public override string ToString()
        {
            return Name ?? Id ?? base.ToString();
        }
    }

    /// <summary>内置主题清单。顺序就是界面里的显示顺序（先浅色组，再深色组）。</summary>
    public static class MarkdownThemes
    {
        public const string DefaultLightId = "github-light";
        public const string DefaultDarkId = "github-dark";

        private static readonly MarkdownTheme[] Items = LoadItems();

        private static readonly Lazy<string> CssLazy = new Lazy<string>(() => BuildCss(Items));

        /// <summary>所有主题的 CSS 变量块 + 打印浅色覆盖，由 BuildPage 注入页面（按需生成，不阻塞冷启动）。</summary>
        public static string Css => CssLazy.Value;

        /// <summary>是否包含内置主题，用于外链模式判断是否输出 themes.css 而不触发 Css 字符串生成。</summary>
        public static bool HasThemes => Items != null && Items.Length > 0;

        private static MarkdownTheme[] LoadItems()
        {
            var assembly = typeof(MarkdownThemes).GetTypeInfo().Assembly;
            using (var stream = assembly.GetManifestResourceStream("themes.json"))
            {
                if (stream == null)
                    throw new InvalidOperationException("内嵌资源 themes.json 缺失");

                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    var files = JsonSerializer.Deserialize(
                        reader.ReadToEnd(),
                        MdViewerJsonContext.Default.ListMarkdownThemeFile);
                    if (files == null) throw new InvalidOperationException("themes.json 解析失败");

                    var list = new List<MarkdownTheme>(files.Count);
                    foreach (MarkdownThemeFile file in files)
                    {
                        if (file == null || string.IsNullOrWhiteSpace(file.Id)) continue;
                        var vars = file.Vars ?? new Dictionary<string, string>();
                        string bg, fg, line, card;
                        vars.TryGetValue("--bg", out bg);
                        vars.TryGetValue("--fg", out fg);
                        vars.TryGetValue("--line", out line);
                        vars.TryGetValue("--card", out card);
                        list.Add(new MarkdownTheme
                        {
                            Id = file.Id,
                            Name = file.Name,
                            Note = file.Note,
                            IsDark = file.IsDark,
                            PairId = file.PairId,
                            Accent = file.Accent ?? Get(vars, "--accent"),
                            AccentHover = file.AccentHover ?? Get(vars, "--accent-hover"),
                            SwatchBg = file.SwatchBg ?? bg,
                            SwatchFg = file.SwatchFg ?? fg,
                            Bg = bg,
                            Fg = fg,
                            Line = line,
                            Card = card,
                            Vars = vars
                        });
                    }
                    return list.ToArray();
                }
            }
        }

        private static string Get(Dictionary<string, string> vars, string name)
        {
            string value;
            return vars != null && vars.TryGetValue(name, out value) ? value : string.Empty;
        }

        private static string BuildCss(MarkdownTheme[] themes)
        {
            if (themes == null || themes.Length == 0) return string.Empty;

            var sb = new StringBuilder(themes.Length * 1600);
            for (int i = 0; i < themes.Length; i++)
            {
                MarkdownTheme theme = themes[i];
                // 默认主题同时挂到 :root，页面没带 data-theme 的老缓存也走同一套。
                sb.Append(theme.Id == DefaultLightId ? ":root, " : string.Empty)
                  .Append("html[data-theme=\"").Append(theme.Id).Append("\"] {\n");
                foreach (var pair in theme.Vars)
                {
                    sb.Append("    ").Append(pair.Key).Append(": ").Append(pair.Value).Append(";\n");
                }
                AppendComputedVars(sb, theme, "    ");
                sb.Append("}\n\n");
            }

            // 打印一律回到默认浅色；排版规则在 style.css 里，这里只覆盖颜色变量。
            MarkdownTheme light = null;
            for (int i = 0; i < themes.Length; i++)
            {
                if (string.Equals(themes[i].Id, DefaultLightId, StringComparison.OrdinalIgnoreCase))
                {
                    light = themes[i];
                    break;
                }
            }
            if (light == null) light = themes[0];

            sb.Append("@media print {\n    :root:not([data-pdf-keep-theme=\"1\"]),\n    html[data-theme]:not([data-pdf-keep-theme=\"1\"]) {\n        color-scheme: light;\n");
            foreach (var pair in light.Vars)
            {
                if (pair.Key == "--line-height" || pair.Key == "--radius") continue;
                sb.Append("        ").Append(pair.Key).Append(": ").Append(pair.Value).Append(";\n");
            }
            AppendComputedVars(sb, light, "        ");
            sb.Append("    }\n}\n");
            return sb.ToString();
        }

        /// <summary>
        /// 附加三个不写入 themes.json 的计算变量：可读弱化文字、可读强调文字、主色上的前景色。
        /// 主题原始变量保持不变，只在页面层提供满足 WCAG AA 的替身。
        /// </summary>
        private static void AppendComputedVars(StringBuilder sb, MarkdownTheme theme, string indent)
        {
            string bg = Get(theme.Vars, "--bg");
            string fg = Get(theme.Vars, "--fg");
            string card = Get(theme.Vars, "--card");
            string quoteBg = Get(theme.Vars, "--quote-bg");
            string selection = Get(theme.Vars, "--selection");
            string muted = Get(theme.Vars, "--fg-muted");
            string accent = theme.Accent;

            string mutedAa = Theme.EnsureTextContrast(muted, fg, 4.5, bg, card, quoteBg);
            string accentText = Theme.EnsureTextContrast(accent, fg, 4.5, bg, card, quoteBg, selection);
            string onAccent;
            string accentSolid = Theme.EnsureSolidAccent(accent, out onAccent, 4.5);

            sb.Append(indent).Append("--fg-muted-aa: ").Append(mutedAa).Append(";\n");
            sb.Append(indent).Append("--accent-text: ").Append(accentText).Append(";\n");
            sb.Append(indent).Append("--accent-solid: ").Append(accentSolid).Append(";\n");
            sb.Append(indent).Append("--on-accent: ").Append(onAccent).Append(";\n");
        }

        public static IReadOnlyList<MarkdownTheme> All
        {
            get { return Items; }
        }

        public static MarkdownTheme DefaultLight
        {
            get { return Resolve(DefaultLightId); }
        }

        public static MarkdownTheme DefaultDark
        {
            get { return Resolve(DefaultDarkId); }
        }

        /// <summary>按 id 取；认不出来返回 null（调用方自己回落，别静默给个错的明暗）。</summary>
        public static MarkdownTheme Resolve(string id)
        {
            if (string.IsNullOrWhiteSpace(id)) return null;
            string key = id.Trim();
            for (int i = 0; i < Items.Length; i++)
            {
                if (string.Equals(Items[i].Id, key, StringComparison.OrdinalIgnoreCase)) return Items[i];
            }
            return null;
        }

        /// <summary>按 id 取，认不出来就回落到该明暗的默认主题。</summary>
        public static MarkdownTheme ResolveOrFallback(string id, bool dark)
        {
            MarkdownTheme theme = Resolve(id);
            if (theme != null && theme.IsDark == dark) return theme;
            return ForMode(dark);
        }

        public static MarkdownTheme ForMode(bool dark)
        {
            return dark ? DefaultDark : DefaultLight;
        }

        /// <summary>指定明暗这一组（设置窗口的两个下拉各自用）。</summary>
        public static List<MarkdownTheme> OfMode(bool dark)
        {
            var list = new List<MarkdownTheme>();
            for (int i = 0; i < Items.Length; i++)
            {
                if (Items[i].IsDark == dark) list.Add(Items[i]);
            }
            return list;
        }

        public static bool IsKnown(string id)
        {
            return Resolve(id) != null;
        }

        /// <summary>
        /// 明暗切换时挑同组的对应主题：优先显式配对（Catppuccin latte ↔ mocha），
        /// 其次按 -light / -dark 后缀猜（github-light ↔ github-dark），最后落到该组第一套。
        /// </summary>
        public static string FamilyFallback(string currentId, bool wantDark)
        {
            MarkdownTheme current = Resolve(currentId);
            if (current == null) return ForMode(wantDark).Id;
            if (current.IsDark == wantDark) return current.Id;

            MarkdownTheme paired = Resolve(current.PairId);
            if (paired != null && paired.IsDark == wantDark) return paired.Id;

            string family = current.Id.Replace("-light", string.Empty).Replace("-dark", string.Empty);
            MarkdownTheme bySuffix = Resolve(family + (wantDark ? "-dark" : "-light"));
            if (bySuffix != null && bySuffix.IsDark == wantDark) return bySuffix.Id;
            return ForMode(wantDark).Id;
        }
    }

    internal sealed class MarkdownThemeFile
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public string Note { get; set; }
        public bool IsDark { get; set; }
        public string PairId { get; set; }
        public string Accent { get; set; }
        public string AccentHover { get; set; }
        public string SwatchBg { get; set; }
        public string SwatchFg { get; set; }
        public Dictionary<string, string> Vars { get; set; }
    }
}
