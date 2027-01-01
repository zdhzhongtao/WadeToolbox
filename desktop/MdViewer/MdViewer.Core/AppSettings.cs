using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MdViewer.Core
{
    /// <summary>存 %APPDATA%\MdViewer\settings.json 的东西。Version 是配置格式版本。</summary>
    public sealed class AppSettings
    {
        /// <summary>使用痕迹（最近打开、阅读位置、会话标签），单独存 history.json。</summary>
        [JsonIgnore]
        public HistoryData History { get; set; } = new HistoryData();

        /// <summary>配置格式版本。1 = 最初版；2 = 加最近条目时间、阅读宽度、自动刷新、更新设置。</summary>
        public int Version { get; set; } = SettingsStore.CurrentVersion;

        /// <summary>system / light / dark。system 表示跟随 Windows 的「应用模式」。</summary>
        public string Theme { get; set; } = "system";

        /// <summary>浅色模式下用哪套正文主题（见 MarkdownThemes）。</summary>
        public string LightThemeId { get; set; } = MarkdownThemes.DefaultLightId;

        /// <summary>深色模式下用哪套正文主题。</summary>
        public string DarkThemeId { get; set; } = MarkdownThemes.DefaultDarkId;

        /// <summary>正文字号 12~32。</summary>
        public int FontSize { get; set; } = 16;

        /// <summary>正文字体名（系统字体）。空 = 用主题内置的默认字体栈。</summary>
        public string FontBody { get; set; } = string.Empty;

        /// <summary>代码字体名。空 = Consolas 那一套。</summary>
        public string FontCode { get; set; } = string.Empty;

        /// <summary>标题字体名。空 = 跟随正文（不受 <see cref="FontBody"/> 影响时也一样，因为 css 里是 inherit）。</summary>
        public string FontHeading { get; set; } = string.Empty;

        /// <summary>正文栏最大宽度（px）。640~1400，用来控制每行字数，太宽不好读。</summary>
        public double MaxContentWidth { get; set; } = 880;

        /// <summary>
        /// 宽屏模式：正文铺满整个窗口，不受 <see cref="MaxContentWidth"/> 限制。
        /// 给列数多的表格用 —— 窄栏里 30 列的表格每格只剩一个字宽。
        /// 不改 MaxContentWidth，关掉宽屏就回到原来那个值。
        /// </summary>
        public bool WideMode { get; set; }

        /// <summary>旧版字段：只有路径。仅迁移用。</summary>
        [JsonIgnore]
        public List<string> RecentFiles
        {
            get { return History.RecentFiles; }
            set { History.RecentFiles = value; }
        }

        /// <summary>最近打开（带时间），最新的在第 0 位。</summary>
        [JsonIgnore]
        public List<RecentEntry> RecentEntries
        {
            get { return History.RecentEntries; }
            set { History.RecentEntries = value; }
        }

        public double WindowWidth { get; set; } = 1200;
        public double WindowHeight { get; set; } = 820;

        /// <summary>窗口左上角。-1 表示没记录过，启动时用系统默认位置。</summary>
        public double WindowLeft { get; set; } = -1;
        public double WindowTop { get; set; } = -1;
        public bool WindowMaximized { get; set; }
        public double TocWidth { get; set; } = 240;
        public bool TocVisible { get; set; } = true;
        [JsonIgnore]
        public string LastDir
        {
            get { return History.LastDir; }
            set { History.LastDir = value; }
        }

        /// <summary>用户已经点过"关联 .md 文件"（仅用于界面提示，真实状态去读注册表）。</summary>
        public bool AssocHinted { get; set; }

        /// <summary>文档被别的程序改动后自动重新渲染。</summary>
        public bool AutoReload { get; set; } = true;

        /// <summary>重新打开同一篇文档时回到上次的阅读位置。</summary>
        public bool RememberScroll { get; set; } = true;

        /// <summary>每篇文档读到哪儿了（0~1 的比例），键是完整路径。</summary>
        [JsonIgnore]
        public Dictionary<string, double> ScrollPositions
        {
            get { return History.ScrollPositions; }
            set { History.ScrollPositions = value; }
        }

        /// <summary>GitHub 仓库（owner/repo），自动更新从这里取最新 Release。</summary>
        public string UpdateRepo { get; set; } = "zdhzhongtao/WadeToolbox";

        /// <summary>启动时静默检查更新。默认关：本程序的底线是不主动联网。</summary>
        public bool CheckUpdateOnStart { get; set; }

        /// <summary>用户点过「跳过这个版本」，不再提示。</summary>
        public string SkippedVersion { get; set; } = string.Empty;

        /// <summary>上次检查更新的时间（ISO 8601）。</summary>
        public string LastUpdateCheck { get; set; } = string.Empty;

        // ───────────────────────── 0.5.0 新增 ─────────────────────────

        /// <summary>
        /// 定时换肤：到了 <see cref="AutoDimFrom"/> 自动切深色，到 <see cref="AutoDimTo"/> 切回浅色。
        /// 比「跟随系统」更贴合实际 —— 很多人 Windows 的应用模式永远不切。
        /// </summary>
        public bool AutoDim { get; set; }

        /// <summary>切深色的时刻（HH:mm）。</summary>
        public string AutoDimFrom { get; set; } = "19:00";

        /// <summary>切回浅色的时刻（HH:mm）。</summary>
        public string AutoDimTo { get; set; } = "07:00";

        /// <summary>侧栏当前页签：toc（大纲）/ files（文件）/ notes（书签 + 标注）。</summary>
        public string SidebarTab { get; set; } = "toc";

        /// <summary>当前自定义皮肤（%APPDATA%\MdViewer\themes 下的 css 文件名，空 = 用内置主题）。</summary>
        public string SkinFile { get; set; } = string.Empty;

        /// <summary>兼容旧配置：首个书库文件夹（新代码读写 <see cref="FolderRoots"/>，这里始终同步为其中第一个）。</summary>
        public string FolderRoot { get; set; } = string.Empty;

        /// <summary>文件页签里添加的所有书库文件夹（有序、去重）。</summary>
        public List<string> FolderRoots { get; set; } = new List<string>();

        /// <summary>启动时打开上次看的那篇。</summary>
        public bool RestoreLastDocument { get; set; } = true;

        /// <summary>上次看的文档（会话恢复用）。</summary>
        [JsonIgnore]
        public string LastDocument
        {
            get { return History.LastDocument; }
            set { History.LastDocument = value; }
        }

        /// <summary>上次打开着的标签（会话恢复用，最新的在最后）。</summary>
        [JsonIgnore]
        public List<string> OpenTabs
        {
            get { return History.OpenTabs; }
            set { History.OpenTabs = value; }
        }

        /// <summary>被固定的标签路径（会话恢复后仍保持固定）。</summary>
        [JsonIgnore]
        public List<string> PinnedTabs
        {
            get { return History.PinnedTabs; }
            set { History.PinnedTabs = value; }
        }

        /// <summary>每个标签的阅读/编辑模式（仅存非默认的 split / ir）。</summary>
        [JsonIgnore]
        public Dictionary<string, string> TabModes
        {
            get { return History.TabModes; }
            set { History.TabModes = value; }
        }

        /// <summary>「用其他程序编辑」用的命令（空 = 自动找 VS Code → Typora → 记事本）。</summary>
        public string ExternalEditor { get; set; } = string.Empty;

        /// <summary>朗读语速 0.5~2.0，1 = 正常。</summary>
        public double ReadRate { get; set; } = 1.0;

        /// <summary>分屏编辑左侧源码栏占比 0.2~0.8，默认对半。</summary>
        public double SplitRatio { get; set; } = 0.5;

        // ───────────────────────── 0.7.0 新增 ─────────────────────────

        /// <summary>正文行高 1.3~2.2，默认 1.72。</summary>
        public double LineHeight { get; set; } = 1.72;

        /// <summary>段落间距（em）0.5~2.0，默认 1.0。</summary>
        public double ParagraphSpacing { get; set; } = 1.0;

        /// <summary>中英混排自动留白（盘古之白 / CSS text-autospace）。</summary>
        public bool CjkAutoSpace { get; set; }

        /// <summary>代码块显示行号。</summary>
        public bool CodeLineNumbers { get; set; }

        /// <summary>大纲提取的最大标题层级 2~6，默认 4（H1~H4）。</summary>
        public int TocMaxLevel { get; set; } = 4;

        // ───────────────────────── 0.9.9（v6）新增 ─────────────────────────

        /// <summary>紧凑一体顶栏（菜单折叠进左上角汉堡按钮 + 标签并入标题栏单行）。</summary>
        public bool CompactTitleBar { get; set; }

        /// <summary>侧栏隐藏时，在正文右侧边缘显示悬浮迷你大纲刻度线。</summary>
        public bool MiniTocEnabled { get; set; } = true;

        /// <summary>正文顶部显示柔和的相对书库面包屑路径（默认关闭，可在视图菜单或设置开启）。</summary>
        public bool ShowBreadcrumb { get; set; } = false;

        /// <summary>状态栏非关键图标平时降噪，悬停恢复清晰。</summary>
        public bool QuietStatusBar { get; set; } = true;

        /// <summary>编辑态粘贴 CF_HTML 富文本时自动转换为标准 Markdown。</summary>
        public bool SmartHtmlPaste { get; set; } = true;

        /// <summary>可选本机 markitdown CLI 路径（留空自动查 PATH）。</summary>
        public string MarkItDownPath { get; set; } = string.Empty;

        // ───────────────────────── 0.9.12 新增 ─────────────────────────

        /// <summary>是否启用系统全局唤起快捷键（默认关闭；走 Win32 RegisterHotKey）。</summary>
        public bool GlobalHotkeyEnabled { get; set; }

        /// <summary>系统全局唤起快捷键组合（默认 Ctrl+Shift+Alt+M）。</summary>
        public string GlobalHotkeyGesture { get; set; } = ShortcutRegistry.DefaultGlobalHotkey;

        /// <summary>编辑态下 Ctrl+K 是否优先用于插入 Markdown 链接（关闭则仍为工作区文档快切）。</summary>
        public bool EditCtrlKInsertsLink { get; set; } = true;

        /// <summary>编辑态打字机模式：自动将光标所在行滚动到视口中央。</summary>
        public bool TypewriterMode { get; set; }

        // ───────────────────────── 0.9.14 新增 ─────────────────────────

        /// <summary>删除图片链接并保存时，自动将不再被引用的受管附件移入回收站。</summary>
        public bool RecycleUnusedAssets { get; set; } = true;

        /// <summary>即时渲染编辑态下，在光标所在块下方原地实时预览图片 / 图表 / 公式。</summary>
        public bool EditInlinePreview { get; set; } = true;

        /// <summary>
        /// 从压缩包内直接打开过的文档：压缩包文件名（如 pack.zip）→ 原压缩包完整路径。
        /// 下次再双击同一压缩包里的 md 时直接定位，不用重新搜索磁盘。
        /// </summary>
        public Dictionary<string, string> ZipArchivePaths { get; set; } = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    }

    public static class SettingsStore
    {
        /// <summary>7 = 顶部路径面包屑默认改为关闭（可在视图菜单或设置中按需开启）。</summary>
        public const int CurrentVersion = 7;

        public static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.Never
        };

        private static readonly MdViewerJsonContext JsonCtx = new MdViewerJsonContext(new JsonSerializerOptions(JsonOptions));

        public static string PathIn(string dataDir)
        {
            return Path.Combine(dataDir, "settings.json");
        }

        public static AppSettings Load(string dataDir)
        {
            return LoadWithDiagnostics(dataDir, out _);
        }

        /// <summary>加载配置并返回损坏/回退诊断文案（warning 为 null 表示正常）。</summary>
        public static AppSettings LoadWithDiagnostics(string dataDir, out string warning)
        {
            warning = null;
            string path = PathIn(dataDir);
            string captureMsg = null;
            Action<string, Exception> prevHandler = AtomicFile.ErrorHandler;
            AtomicFile.ErrorHandler = (msg, ex) =>
            {
                if (msg != null && (msg.Contains("JSON 解析失败") || msg.Contains("已从备份恢复")))
                    captureMsg = msg;
                prevHandler?.Invoke(msg, ex);
            };

            try
            {
                bool existed = File.Exists(path);
                var settings = AtomicFile.ReadJsonTyped(path, JsonCtx.AppSettings);
                if (settings == null)
                {
                    if (existed || captureMsg != null)
                        warning = "检测到 settings.json 已损坏，已自动备份隔离并恢复默认设置。";
                    return new AppSettings();
                }
                if (captureMsg != null && captureMsg.Contains("已从备份恢复"))
                    warning = "检测到 settings.json 已损坏，已自动备份隔离并从 .bak 备份恢复。";

                Normalize(settings);
                return settings;
            }
            catch (Exception ex)
            {
                warning = "读取设置失败，已使用默认配置（未覆盖原文件）：" + ex.Message;
                return new AppSettings();
            }
            finally
            {
                AtomicFile.ErrorHandler = prevHandler;
            }
        }

        /// <summary>把读出来的配置修补到合法范围，并把旧格式迁过来。</summary>
        public static void Normalize(AppSettings settings)
        {
            if (settings == null) return;
            if (settings.History == null) settings.History = new HistoryData();

            int incomingVersion = settings.Version;

            if (settings.FontSize < 12 || settings.FontSize > 32) settings.FontSize = 16;

            if (double.IsNaN(settings.MaxContentWidth) || settings.MaxContentWidth < 640 || settings.MaxContentWidth > 1400)
                settings.MaxContentWidth = 880;

            // 窗口尺寸/位置也要收敛：手改或异常值（NaN/Infinity）会让 System.Text.Json
            // 直接拒绝序列化，之后每次保存都静默失败。
            if (!IsFinite(settings.WindowWidth) || settings.WindowWidth < 400 || settings.WindowWidth > 20000)
                settings.WindowWidth = 1200;
            if (!IsFinite(settings.WindowHeight) || settings.WindowHeight < 300 || settings.WindowHeight > 20000)
                settings.WindowHeight = 820;
            if (!IsFinite(settings.WindowLeft) || settings.WindowLeft < -30000 || settings.WindowLeft > 30000)
                settings.WindowLeft = -1;
            if (!IsFinite(settings.WindowTop) || settings.WindowTop < -30000 || settings.WindowTop > 30000)
                settings.WindowTop = -1;
            if (!IsFinite(settings.TocWidth) || settings.TocWidth < 100 || settings.TocWidth > 600)
                settings.TocWidth = 240;

            string theme = (settings.Theme ?? string.Empty).Trim().ToLowerInvariant();
            if (theme != "light" && theme != "dark" && theme != "system") theme = "system";
            settings.Theme = theme;

            // 主题 id 必须真的存在，而且明暗要对得上 —— 手改配置写反了不能把界面带进深色正文配浅色壳
            MarkdownTheme lightTheme = MarkdownThemes.Resolve(settings.LightThemeId);
            if (lightTheme == null || lightTheme.IsDark) settings.LightThemeId = MarkdownThemes.DefaultLightId;

            MarkdownTheme darkTheme = MarkdownThemes.Resolve(settings.DarkThemeId);
            if (darkTheme == null || !darkTheme.IsDark) settings.DarkThemeId = MarkdownThemes.DefaultDarkId;

            if (settings.RecentEntries == null) settings.RecentEntries = new List<RecentEntry>();
            if (settings.RecentFiles == null) settings.RecentFiles = new List<string>();

            // v1 → v2：老配置只有 RecentFiles，迁到 RecentEntries（时间未知就留空）。
            if (incomingVersion < 2 && settings.RecentEntries.Count == 0 && settings.RecentFiles.Count > 0)
                settings.RecentEntries = RecentFiles.FromLegacy(settings.RecentFiles);

            HistoryStore.Normalize(settings.History);

            if (string.IsNullOrWhiteSpace(settings.UpdateRepo)) settings.UpdateRepo = "zdhzhongtao/WadeToolbox";
            if (settings.SkippedVersion == null) settings.SkippedVersion = string.Empty;
            if (settings.LastUpdateCheck == null) settings.LastUpdateCheck = string.Empty;
            if (settings.LastDir == null) settings.LastDir = string.Empty;

            // 老配置里的更新仓库还是几个工具共用的旧仓库（WorkEncourager），
            // 在那里找不到 MdViewer 的 release；迁到本仓库。
            string repo = (settings.UpdateRepo ?? string.Empty).Trim().Trim('/');
            if (repo.Length == 0 || string.Equals(repo, "zdhzhongtao/WorkEncourager", StringComparison.OrdinalIgnoreCase))
                settings.UpdateRepo = "zdhzhongtao/WadeToolbox";
            else
                settings.UpdateRepo = repo;

            // ── 0.5.0 新增字段的收敛 ──
            settings.FontBody = CleanFontName(settings.FontBody);
            settings.FontCode = CleanFontName(settings.FontCode);
            settings.FontHeading = CleanFontName(settings.FontHeading);

            settings.AutoDimFrom = CleanClock(settings.AutoDimFrom, "19:00");
            settings.AutoDimTo = CleanClock(settings.AutoDimTo, "07:00");

            string tab = (settings.SidebarTab ?? string.Empty).Trim().ToLowerInvariant();
            if (tab == "marks") tab = "notes";   // 早期版本叫 marks，读老配置时改过来
            if (tab != "toc" && tab != "files" && tab != "notes") tab = "toc";
            settings.SidebarTab = tab;

            // 书库文件夹：清洗 + 去重；旧配置只有 FolderRoot 时迁移到 FolderRoots，FolderRoot 始终等于第一个。
            var normalizedRoots = new List<string>();
            var rootSeen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (settings.FolderRoots != null)
            {
                foreach (string rawRoot in settings.FolderRoots)
                {
                    string root = NormalizeFolderRoot(rawRoot);
                    if (root != null && rootSeen.Add(root)) normalizedRoots.Add(root);
                }
            }
            if (normalizedRoots.Count == 0)
            {
                string legacy = NormalizeFolderRoot(settings.FolderRoot);
                if (legacy != null && rootSeen.Add(legacy)) normalizedRoots.Add(legacy);
            }
            if (normalizedRoots.Count > 24) normalizedRoots.RemoveRange(24, normalizedRoots.Count - 24);
            settings.FolderRoots = normalizedRoots;
            settings.FolderRoot = normalizedRoots.Count > 0 ? normalizedRoots[0] : string.Empty;

            if (settings.LastDocument == null) settings.LastDocument = string.Empty;
            if (settings.ExternalEditor == null) settings.ExternalEditor = string.Empty;
            if (settings.SkinFile == null) settings.SkinFile = string.Empty;

            if (settings.ZipArchivePaths == null)
            {
                settings.ZipArchivePaths = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            }
            else
            {
                var zipPaths = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var pair in settings.ZipArchivePaths)
                {
                    if (string.IsNullOrWhiteSpace(pair.Key) || string.IsNullOrWhiteSpace(pair.Value)) continue;
                    if (pair.Key.Length > 260 || pair.Value.Length > 1024) continue;
                    zipPaths[pair.Key] = pair.Value;
                    if (zipPaths.Count >= 32) break;
                }
                settings.ZipArchivePaths = zipPaths;
            }

            if (settings.OpenTabs == null) settings.OpenTabs = new List<string>();
            else
            {
                // 去空、去重（同一个文件不该在标签栏里出现两次），最多留 20 个
                var kept = new List<string>();
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (var path in settings.OpenTabs)
                {
                    if (string.IsNullOrWhiteSpace(path)) continue;
                    string full = NormalizeTabPath(path);
                    if (!seen.Add(full)) continue;
                    kept.Add(full);
                }
                if (kept.Count > 20) kept.RemoveRange(0, kept.Count - 20);
                settings.OpenTabs = kept;
            }

            if (double.IsNaN(settings.ReadRate) || settings.ReadRate < 0.5 || settings.ReadRate > 2.0)
                settings.ReadRate = 1.0;

            // 老配置里没有这个字段，读出来是 0；收敛成默认的对半分屏
            if (!IsFinite(settings.SplitRatio) || settings.SplitRatio < 0.2 || settings.SplitRatio > 0.8)
                settings.SplitRatio = 0.5;

            // ── 0.7.0 新增字段的收敛（老配置反序列化为 0 时回落到舒适默认值） ──
            if (!IsFinite(settings.LineHeight) || settings.LineHeight < 1.3 || settings.LineHeight > 2.2)
                settings.LineHeight = 1.72;
            else
                settings.LineHeight = Math.Round(settings.LineHeight, 2);

            if (!IsFinite(settings.ParagraphSpacing) || settings.ParagraphSpacing < 0.5 || settings.ParagraphSpacing > 2.0)
                settings.ParagraphSpacing = 1.0;
            else
                settings.ParagraphSpacing = Math.Round(settings.ParagraphSpacing, 2);

            if (settings.TocMaxLevel < 2 || settings.TocMaxLevel > 6)
                settings.TocMaxLevel = 4;

            // ── v6 新增字段收敛 ──
            settings.MarkItDownPath = CleanExecutablePath(settings.MarkItDownPath);

            // ── 0.9.12 全局热键格式收敛 ──
            if (ShortcutRegistry.TryParseHotkey(settings.GlobalHotkeyGesture, out HotkeySpec parsedHotkey))
                settings.GlobalHotkeyGesture = parsedHotkey.Normalized;
            else
                settings.GlobalHotkeyGesture = ShortcutRegistry.DefaultGlobalHotkey;

            // ── v6 → v7：面包屑改为默认关闭；用户在 v7 之后手动开启则持久化保留 ──
            if (incomingVersion < 7)
                settings.ShowBreadcrumb = false;

            if (settings.Version < CurrentVersion) settings.Version = CurrentVersion;
        }

        private static string CleanExecutablePath(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return string.Empty;
            string value = raw.Trim().Trim('"', '\'');
            if (value.Length == 0) return string.Empty;
            var invalid = new HashSet<char>(Path.GetInvalidPathChars());
            var sb = new System.Text.StringBuilder(value.Length);
            for (int i = 0; i < value.Length; i++)
            {
                char ch = value[i];
                if (ch == '\r' || ch == '\n' || ch == '\t' || invalid.Contains(ch)) continue;
                sb.Append(ch);
            }
            string cleaned = sb.ToString().Trim();
            if (cleaned.Length > 400) cleaned = cleaned.Substring(0, 400);
            return cleaned;
        }

        private static string NormalizeFolderRoot(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string value = raw.Trim().Trim('"');
            if (value.Length == 0) return null;
            try { value = Path.GetFullPath(value); }
            catch (Exception) { }
            if (value.Length > 3) value = value.TrimEnd('\\', '/');
            return value.Length == 0 ? null : value;
        }

        private static bool IsFinite(double value)
        {
            return !double.IsNaN(value) && !double.IsInfinity(value);
        }

        /// <summary>标签路径统一成完整路径；失败就退回原字符串。</summary>
        private static string NormalizeTabPath(string path)
        {
            try
            {
                return System.IO.Path.GetFullPath(path.Trim());
            }
            catch (Exception)
            {
                return path.Trim();
            }
        }

        /// <summary>字体名只留第一个名字，去掉引号、逗号及 CSS 注入字符。</summary>
        private static string CleanFontName(string value)
        {
            string text = (value ?? string.Empty).Trim();
            if (text.Length == 0) return string.Empty;

            int comma = text.IndexOf(',');
            if (comma >= 0) text = text.Substring(0, comma).Trim();
            var sb = new System.Text.StringBuilder(text.Length);
            for (int i = 0; i < text.Length; i++)
            {
                char ch = text[i];
                if (ch == '"' || ch == '\'' || ch == ';' || ch == '{' || ch == '}' || ch == '<' || ch == '>' || ch == '\\')
                    continue;
                sb.Append(ch);
            }
            text = sb.ToString().Trim();
            if (text.Length > 120) text = text.Substring(0, 120);
            return text;
        }

        /// <summary>
        /// 把 "9:5"、"19:00"、"0700" 这类输入收敛成 "09:05" / "07:00"；认不出来就用默认值。
        /// 宽容一点是因为用户手改配置时经常省掉冒号。
        /// </summary>
        private static string CleanClock(string value, string fallback)
        {
            string text = (value ?? string.Empty).Trim().Replace('：', ':');
            if (text.Length == 0) return fallback;

            int hour, minute = 0;
            int colon = text.IndexOf(':');

            if (colon > 0)
            {
                if (!int.TryParse(text.Substring(0, colon), out hour)) return fallback;
                if (!int.TryParse(text.Substring(colon + 1), out minute)) return fallback;
            }
            else if (text.Length <= 2)
            {
                if (!int.TryParse(text, out hour)) return fallback;
            }
            else if (text.Length == 4
                     && int.TryParse(text.Substring(0, 2), out hour)
                     && int.TryParse(text.Substring(2, 2), out minute))
            {
                // "0700" 这种紧凑写法
            }
            else
            {
                return fallback;
            }

            if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return fallback;
            return hour.ToString("00") + ":" + minute.ToString("00");
        }

        /// <summary>
        /// 恢复默认设置。外观、阅读行为、更新配置全部回到出厂值。
        ///
        /// 但这些**保留**：最近打开、每篇的阅读位置、上次打开的目录、窗口大小与目录宽度、
        /// 关联提示 —— 它们是使用痕迹，不是「设置」；一并抹掉只会让人白丢东西。
        /// </summary>
        public static AppSettings Reset(AppSettings current)
        {
            var defaults = new AppSettings();
            if (current == null) return defaults;
            if (current.History == null) current.History = new HistoryData();

            defaults.RecentEntries = current.RecentEntries != null
                ? new List<RecentEntry>(current.RecentEntries)
                : new List<RecentEntry>();
            defaults.RecentFiles = current.RecentFiles != null
                ? new List<string>(current.RecentFiles)
                : new List<string>();
            defaults.ScrollPositions = current.ScrollPositions != null
                ? new Dictionary<string, double>(current.ScrollPositions, StringComparer.OrdinalIgnoreCase)
                : new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
            if (defaults.History == null) defaults.History = new HistoryData();
            defaults.History.ScrollRecency = current.History?.ScrollRecency != null
                ? new List<string>(current.History.ScrollRecency)
                : new List<string>();
            defaults.AssocHinted = current.AssocHinted;

            defaults.WindowWidth = current.WindowWidth;
            defaults.WindowHeight = current.WindowHeight;
            defaults.WindowLeft = current.WindowLeft;
            defaults.WindowTop = current.WindowTop;
            defaults.WindowMaximized = current.WindowMaximized;
            defaults.TocWidth = current.TocWidth;

            defaults.LastDir = current.LastDir ?? string.Empty;

            // 会话痕迹也保留：下次打开还是那几篇、那个目录
            defaults.OpenTabs = current.OpenTabs != null
                ? new List<string>(current.OpenTabs)
                : new List<string>();
            defaults.PinnedTabs = current.PinnedTabs != null
                ? new List<string>(current.PinnedTabs)
                : new List<string>();
            defaults.TabModes = current.TabModes != null
                ? new Dictionary<string, string>(current.TabModes, StringComparer.OrdinalIgnoreCase)
                : new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            defaults.LastDocument = current.LastDocument ?? string.Empty;
            defaults.FolderRoot = current.FolderRoot ?? string.Empty;
            defaults.FolderRoots = current.FolderRoots != null
                ? new List<string>(current.FolderRoots)
                : new List<string>();
            defaults.SidebarTab = current.SidebarTab ?? "toc";
            defaults.ZipArchivePaths = current.ZipArchivePaths != null
                ? new Dictionary<string, string>(current.ZipArchivePaths, StringComparer.OrdinalIgnoreCase)
                : new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

            Normalize(defaults);
            return defaults;
        }

        /// <summary>
        /// 把当前 settings.json 复制一份带时间戳的副本（重置、手工折腾之前的后悔药）。
        /// 返回副本路径；没有可备份的文件时返回 null。
        /// </summary>
        public static string Backup(string dataDir)
        {
            string source = PathIn(dataDir);
            if (!File.Exists(source)) return null;

            try
            {
                // 带上毫秒：连点两次重置也不会互相覆盖
                string dest = Path.Combine(dataDir,
                    "settings-" + DateTime.Now.ToString("yyyyMMdd-HHmmss-fff") + ".bak.json");
                File.Copy(source, dest, true);
                TrimBackups(dataDir, keep: 5);
                return dest;
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static void TrimBackups(string dataDir, int keep)
        {
            try
            {
                var files = new List<string>(Directory.GetFiles(dataDir, "settings-*.bak.json"));
                if (files.Count <= keep) return;

                // 文件名带 yyyyMMdd-HHmmss，按名字倒序就是按时间倒序
                files.Sort(StringComparer.Ordinal);
                for (int i = 0; i < files.Count - keep; i++)
                {
                    try { File.Delete(files[i]); }
                    catch (Exception) { }
                }
            }
            catch (Exception)
            {
                // 清理失败无所谓，别影响备份本身
            }
        }

        public static void Save(string dataDir, AppSettings settings)
        {
            if (settings == null) return;
            Directory.CreateDirectory(dataDir);

            // 先把设置收敛到合法状态，再把最近列表镜像回旧字段（万一回退到老版本也还能用）
            Normalize(settings);
            AtomicFile.WriteJsonTyped(PathIn(dataDir), settings, JsonCtx.AppSettings);
        }
    }
}
