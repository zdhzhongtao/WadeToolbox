using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using MdViewer.Core;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>启动并行预读/预解析/预构建的 Markdown 缓存，仅消费一次。</summary>
    public sealed class PreloadedMarkdown
    {
        public string FullPath { get; set; }
        public string Text { get; set; }
        public RenderedMarkdown Rendered { get; set; }

        /// <summary>后台已预生成并落盘的首屏 HTML 文件名（位于 App.CacheDir 下，例如 view-1.html）。</summary>
        public string PrebuiltFileName { get; set; }
        public string PrebuiltDocId { get; set; }
        public string PrebuiltThemeId { get; set; }
        public double PrebuiltInitialScrollRatio { get; set; }
    }
    public partial class App : Application
    {
        /// <summary>
        /// 数据目录：默认 %APPDATA%\MdViewer。配置 / 日志 / WebView2 缓存 / 样例都写这里。
        /// 设置环境变量 MDVIEWER_DATA_DIR 可重定向（UI 测试必须指到临时目录，绝不能碰用户真实数据）。
        /// </summary>
        public static readonly string DataDir = ResolveDataDir();

        private static string ResolveDataDir()
        {
            string overrideDir = Environment.GetEnvironmentVariable("MDVIEWER_DATA_DIR");
            if (!string.IsNullOrWhiteSpace(overrideDir))
            {
                try { return Path.GetFullPath(overrideDir.Trim()); }
                catch (Exception) { }
            }
            return Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "MdViewer");
        }

        /// <summary>WebView2 用户数据目录（规范 8.1 指定）。</summary>
        public static string WebViewDataDir
        {
            get { return Path.Combine(DataDir, "WebView2"); }
        }

        /// <summary>渲染出来的整页 html 临时落盘的地方（避免 NavigateToString 的 2MB 上限）。</summary>
        public static string CacheDir
        {
            get { return Path.Combine(DataDir, "cache"); }
        }

        /// <summary>EPUB 解压出来的资源放这里，每本书一个子目录。</summary>
        public static string EpubCacheDir
        {
            get { return Path.Combine(DataDir, "epub"); }
        }

        /// <summary>从压缩包内直接双击打开的文档：整包解压到这里，图片与相对链接从解压副本加载。</summary>
        public static string ZipCacheDir
        {
            get { return Path.Combine(DataDir, "zip"); }
        }

        /// <summary>用户自定义皮肤（*.css）放这里，设置窗口里可以导入。</summary>
        public static string ThemesDir
        {
            get { return Path.Combine(DataDir, "themes"); }
        }

        /// <summary>
        /// 第三方库（KaTeX / Mermaid / highlight.js）释放出来的目录，页面通过虚拟域从这里按需加载。
        /// null = 释放失败，数学公式与图表会降级成源码显示（不影响看文档）。
        /// </summary>
        public static string VendorDir { get; private set; }

        /// <summary>外部静态资源（style.css / themes.css / app.js）目录；null 时页面回退内联模式。</summary>
        public static string AssetsDir { get; private set; }

        private static volatile bool _vendorReady;
        private static volatile bool _assetsReady;

        /// <summary>第三方库能不能用（启动时初始化并缓存结果，避免每次渲染重复 8 次磁盘 stat）。</summary>
        public static bool VendorReady
        {
            get { return _vendorReady; }
        }

        /// <summary>外链静态资源（style.css / themes.css / app.js）是否就绪。</summary>
        public static bool AssetsReady
        {
            get { return _assetsReady; }
        }

        /// <summary>启动时若配置文件损坏或回退备份，在此暂存提醒文案，主窗就绪后弹窗/Toast 提示。</summary>
        public static string StartupSettingsWarning { get; private set; }

        /// <summary>后台释放/校验 vendor 与静态资源的任务；Render 前 await 确保就绪。</summary>
        public static Task AssetsInitTask { get; private set; } = Task.CompletedTask;

        /// <summary>后台预读标注与书签的独立任务（与静态资源解耦，不阻塞首屏 HTML 预构建与导航）。</summary>
        public static Task NotesInitTask { get; private set; } = Task.CompletedTask;

        /// <summary>启动后台预读的标注与书签，避免首屏打开文档时在 UI 线程同步读 notes.json。</summary>
        public static NoteBook PreloadedNotes { get; private set; }

        /// <summary>启动时并行预热的 WebView2 环境任务。</summary>
        public static Task<CoreWebView2Environment> PrewarmWebViewEnvTask { get; private set; }

        private static bool? _cachedSystemDark;

        private static readonly object PreloadGate = new object();
        private static string _preloadedPath;
        private static Task<PreloadedMarkdown> _preloadedDocTask;

        /// <summary>消费与指定路径匹配的并行预解析任务（仅生效一次，防止后续 F5 刷新误用旧内容）。</summary>
        public static Task<PreloadedMarkdown> ConsumePreloadedDocTask(string fullPath)
        {
            if (string.IsNullOrWhiteSpace(fullPath)) return null;
            lock (PreloadGate)
            {
                if (_preloadedDocTask == null || string.IsNullOrEmpty(_preloadedPath)) return null;
                if (!NoteStore.SamePath(_preloadedPath, fullPath)) return null;
                var task = _preloadedDocTask;
                _preloadedDocTask = null;
                _preloadedPath = null;
                return task;
            }
        }

        /// <summary>
        /// 定时换肤算出来的明暗覆盖。null = 不覆盖（按设置里的 light / dark / system 走）。
        ///
        /// 单独一个字段而不是直接改 Settings.Theme：改 Theme 会把「跟随系统」变成固定值，
        /// 用户第二天早上就永远停在浅色了 —— 覆盖只影响「此刻用哪套」，不动用户的选择。
        /// </summary>
        public static bool? DarkOverride { get; set; }

        /// <summary>当前实际生效的正文主题（把「跟随系统」换算成具体一套）。</summary>
        public static MarkdownTheme EffectiveMarkdownTheme
        {
            get
            {
                if (Settings == null) return MarkdownThemes.DefaultLight;

                string mode = (Settings.Theme ?? "system").Trim().ToLowerInvariant();
                bool dark;
                if (DarkOverride.HasValue) dark = DarkOverride.Value;
                else if (string.Equals(mode, "dark", StringComparison.OrdinalIgnoreCase)) dark = true;
                else if (string.Equals(mode, "light", StringComparison.OrdinalIgnoreCase)) dark = false;
                else dark = SystemPrefersDark();

                string id = dark ? Settings.DarkThemeId : Settings.LightThemeId;
                return MarkdownThemes.ResolveOrFallback(id, dark);
            }
        }

        /// <summary>实际生效的明暗（"light" / "dark"）。</summary>
        public static string EffectiveThemeName
        {
            get { return EffectiveMarkdownTheme.IsDark ? "dark" : "light"; }
        }

        public static bool IsDarkTheme
        {
            get { return EffectiveMarkdownTheme.IsDark; }
        }

        /// <summary>Windows「应用模式」是不是深色。启动后缓存结果，系统主题变化时刷新，避免重复读注册表。</summary>
        public static bool SystemPrefersDark(bool forceRefresh = false)
        {
            if (!forceRefresh && _cachedSystemDark.HasValue) return _cachedSystemDark.Value;
            try
            {
                using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"))
                {
                    object value = key == null ? null : key.GetValue("AppsUseLightTheme");
                    if (value is int light)
                    {
                        bool dark = light == 0;
                        _cachedSystemDark = dark;
                        return dark;
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("读取系统主题失败", ex);
            }
            _cachedSystemDark = false;
            return false;
        }

        /// <summary>显示用的版本号，形如 0.3.0。</summary>
        public static string VersionText
        {
            get
            {
                Version version = typeof(App).Assembly.GetName().Version ?? new Version(0, 0, 0);
                return string.Format("{0}.{1}.{2}", version.Major, version.Minor, Math.Max(0, version.Build));
            }
        }

        public static AppSettings Settings { get; private set; } = new AppSettings();

        private static MutexHolder _instance;

        /// <summary>本进程是否拥有主窗口。第二个实例只做转发，退出时绝对不能回写 settings.json。</summary>
        private static bool _isOwner;

        public App()
        {
            StartupPerf.Begin();
            StartupPerf.Mark("AppCtor");
            // 界面线程上任何没接住的异常：写日志，别让程序默默消失
            DispatcherUnhandledException += OnDispatcherUnhandledException;
            AppDomain.CurrentDomain.UnhandledException += OnDomainUnhandledException;
        }

        private void OnDispatcherUnhandledException(object sender,
            System.Windows.Threading.DispatcherUnhandledExceptionEventArgs e)
        {
            Log.Error("未处理异常", e.Exception);
            WriteCliReport("程序出错：" + e.Exception);
            try
            {
                var mw = MainWindow as MainWindow;
                if (mw != null) mw.NotifyUnexpectedError(e.Exception == null ? "未知错误" : e.Exception.Message);
            }
            catch (Exception) { }
            e.Handled = true;
        }

        private void OnDomainUnhandledException(object sender, UnhandledExceptionEventArgs e)
        {
            Log.Error("后台线程未处理异常", e.ExceptionObject as Exception);
        }

        private static readonly object DeferredSaveGate = new object();
        private static Timer _deferredSaveTimer;
        private static bool _deferredSavePending;
        private static int _maintenanceTriggered;

        protected override void OnStartup(StartupEventArgs e)
        {
            StartupPerf.Mark("OnStartup");
            base.OnStartup(e);
            StartupPerf.Mark("OnStartupEntry");

            try
            {
                Directory.CreateDirectory(DataDir);
                Directory.CreateDirectory(CacheDir);
                Directory.CreateDirectory(WebViewDataDir);
            }
            catch (Exception ex)
            {
                AppDialog.Error(null, "无法创建数据目录：" + DataDir + "\n" + ex.Message, "启动失败");
                Shutdown(1);
                return;
            }

            Log.Init(DataDir);
            AtomicFile.ErrorHandler = (where, error) => Log.Error(where, error);

            CommandLineOptions options = CommandLine.Parse(e.Args);
            StartupPerf.Mark("CliParsed");

            if (options.Help)
            {
                // 命令行模式下不弹窗，否则在脚本里调用会一直等人点确定
                WriteCliReport(
                    "用法：\n  MdViewer.exe \"C:\\路径\\文档.md\"\n  MdViewer.exe --demo      生成样例文档并打开\n" +
                    "  MdViewer.exe --help      显示这段说明\n" +
                    "  MdViewer.exe --snapshot <图片路径> [文件]  把界面存成 PNG（自检用）\n\n" +
                    "也支持把一个或多个 .md 文件拖到 exe 或窗口上。");
                Shutdown(0);
                return;
            }

            // 安装脚本用：给自己建快捷方式（PowerShell 那边调 COM 在 UTF-8 代码页机器上不可靠）
            if (options.IsMakeShortcut)
            {
                RunMakeShortcut(options);
                return;
            }

            string initialPath = options.FilePath;

            if (options.Demo)
            {
                try
                {
                    initialPath = DemoDoc.Ensure(DataDir);
                    Log.Info("已生成样例：" + initialPath);
                }
                catch (Exception ex)
                {
                    Log.Error("生成样例失败", ex);
                    AppDialog.Error(null, "生成样例失败：" + ex.Message, "出错了");
                    Shutdown(1);
                    return;
                }
            }

            // 单实例尽早短路：第二个实例不必读配置、应用主题、校验资源，直接转发路径后秒退。
            // --snapshot 自检模式不走单实例，免得被转发到已在运行的窗口里。
            if (!options.IsSnapshot)
            {
                _instance = new MutexHolder();
                if (!_instance.IsFirst)
                {
                    // 单实例转发前再兜底一次绝对路径，防止相对路径落到主实例的工作目录解析
                    if (!string.IsNullOrWhiteSpace(initialPath))
                    {
                        try { initialPath = Path.GetFullPath(initialPath); }
                        catch (Exception) { }
                    }
                    bool sent = SingleInstance.TrySend(initialPath);
                    // 冷启动时第一个实例可能还没把管道服务器起好，多等几次
                    for (int i = 0; i < 6 && !sent; i++)
                    {
                        Thread.Sleep(250);
                        sent = SingleInstance.TrySend(initialPath);
                    }

                    if (!sent)
                    {
                        Log.Info("已有实例在运行，转发失败，直接退出。");
                        if (!string.IsNullOrWhiteSpace(initialPath))
                        {
                            AppDialog.Info(null,
                                "本程序已经在运行，但暂时没能把文件交给它。\n请稍等一秒再双击一次，或从任务栏切到已打开的窗口。",
                                "Markdown 阅读器");
                        }
                    }
                    Shutdown(0);
                    return;
                }
            }

            StartupPerf.Mark("InstanceOk");

            // 命令行已明确带文档路径时，立刻启动 WebView2 环境预热，与配置/历史/主题加载完全并行，压缩首屏等待。
            if (!string.IsNullOrWhiteSpace(initialPath))
            {
                PrewarmWebViewEnvTask = WebViewHost.PrewarmEnvironmentAsync(
                    WebViewDataDir, WebViewHost.DefaultBrowserArgs);
            }

            // 后台并行校验/释放 vendor 与外链静态资源（热启动仅读两个 version.txt，<2ms）。
            AssetsInitTask = Task.Run(InitVendorAndAssets);
            // 标注预读独立并行，不阻塞 AssetsInitTask 与首屏 HTML 预构建。
            NotesInitTask = Task.Run(InitNotesInBackground);

            Settings = SettingsStore.LoadWithDiagnostics(DataDir, out string settingsWarning);
            StartupSettingsWarning = settingsWarning;
            if (!string.IsNullOrEmpty(settingsWarning))
                Log.Info(settingsWarning);
            // 历史单独存 history.json；HistoryStore.Load 内部已执行 HistoryStore.Normalize，无需重复 Normalize。
            Settings.History = HistoryStore.Load(DataDir);
            StartupPerf.Mark("SettingsLoaded");
            ApplyTheme(Theme.ForMarkdownTheme(EffectiveMarkdownTheme));
            StartupPerf.Mark("SettingsTheme");

            // 预测本次启动要打开的首篇文档，在配置主题就绪后并行预热（如尚未预热）+ 读取解析预构建 Markdown。
            string effectiveInitial = initialPath;
            if (string.IsNullOrWhiteSpace(effectiveInitial) && !options.IsSnapshot && Settings.RestoreLastDocument)
            {
                string last = Settings.LastDocument;
                if (!string.IsNullOrWhiteSpace(last)) effectiveInitial = last;
            }

            if (!string.IsNullOrWhiteSpace(effectiveInitial))
            {
                if (PrewarmWebViewEnvTask == null)
                {
                    PrewarmWebViewEnvTask = WebViewHost.PrewarmEnvironmentAsync(
                        WebViewDataDir, WebViewHost.DefaultBrowserArgs);
                }
                StartPreloadMarkdownIfApplicable(effectiveInitial);
            }

            // 自检模式：渲染窗口 → 存图 → 退出。
            if (options.IsSnapshot)
            {
                RunSnapshot(options);
                return;
            }

            SingleInstance.StartServer(path =>
            {
                Dispatcher.BeginInvoke(new Action(() =>
                {
                    var window = MainWindow as MainWindow;
                    if (window == null) return;
                    if (string.Equals(path, SingleInstance.ActivateToken, StringComparison.Ordinal))
                        window.BringToForeground();
                    else
                        window.OpenFromOutside(path);
                }));
            });

            StartupPerf.Mark("BeforeWinCtor");
            var main = new MainWindow(initialPath);
            StartupPerf.Mark("WinConstructed");
            MainWindow = main;
            _isOwner = true;
            main.Show();
            StartupPerf.Mark("WinShown");

            // 监听 Windows 系统主题变更（SystemEvents 会拉起后台隐藏广播线程），推迟到窗口显示后再挂钩。
            Dispatcher.BeginInvoke(new Action(HookSystemThemeChange),
                System.Windows.Threading.DispatcherPriority.Background);

            // 低优先级启动维护（清旧缓存 / 清理 .new / 历史迁移 / 清理旧草稿）：
            // 首屏就绪后由 MainWindow 主动唤醒，外加 2.5 秒兜底触发，不抢占首屏 CPU/磁盘 IO。
            _ = ScheduleFallbackMaintenanceAsync();

            // 启动时静默看一眼有没有新版本（默认关闭，设置里可以打开）
            if (Settings.CheckUpdateOnStart)
                _ = CheckUpdateInBackgroundAsync(main);
        }

        private static void InitVendorAndAssets()
        {
            bool vendorCacheHit = false;
            try
            {
                string vendorMarker = Path.Combine(CacheDir, "vendor", "version.txt");
                vendorCacheHit = File.Exists(vendorMarker)
                    && string.Equals(File.ReadAllText(vendorMarker).Trim(), VendorAssets.Version, StringComparison.Ordinal)
                    && VendorAssets.IsUsable(Path.Combine(CacheDir, "vendor"));
            }
            catch (Exception) { }

            try
            {
                // VendorAssets.Ensure 内部已完成 IsUsable 校验，非空即可用，无需二次 8 次 File.Exists。
                VendorDir = VendorAssets.Ensure(CacheDir);
                _vendorReady = !string.IsNullOrEmpty(VendorDir);
                if (!_vendorReady)
                    Log.Error("第三方渲染库释放不完整，数学公式与图表将降级显示", null);
            }
            catch (Exception ex)
            {
                VendorDir = null;
                _vendorReady = false;
                Log.Error("释放第三方渲染库失败", ex);
            }
            StartupPerf.Mark("VendorChecked");

            bool assetsCacheHit = false;
            try
            {
                string assetsDir = Path.Combine(CacheDir, "assets");
                string assetsMarker = Path.Combine(assetsDir, "version.txt");
                assetsCacheHit = File.Exists(assetsMarker)
                    && string.Equals(File.ReadAllText(assetsMarker).Trim(), Assets.AssetsVersion, StringComparison.Ordinal)
                    && Assets.IsExternalUsable(assetsDir);
            }
            catch (Exception) { }

            try
            {
                // Assets.EnsureExternal 内部已完成 IsExternalUsable 校验，非空即可用，无需二次磁盘探针。
                AssetsDir = Assets.EnsureExternal(CacheDir);
                _assetsReady = !string.IsNullOrEmpty(AssetsDir);
            }
            catch (Exception ex)
            {
                AssetsDir = null;
                _assetsReady = false;
                Log.Error("释放页面静态资源失败，将回退内联模式", ex);
            }
            StartupPerf.Mark("ExtAssetsChecked");
            Log.Info("启动静态资源检查：vendorCacheHit=" + vendorCacheHit
                + ", assetsCacheHit=" + assetsCacheHit + ", assetsVersion=" + Assets.AssetsVersion
                + ", vendorReady=" + _vendorReady + ", assetsReady=" + _assetsReady);

            StartupPerf.Mark("AssetsReady");
        }

        private static void InitNotesInBackground()
        {
            try
            {
                PreloadedNotes = NoteStore.Load(DataDir);
            }
            catch (Exception ex)
            {
                Log.Error("后台预读标注失败", ex);
            }
            StartupPerf.Mark("NotesReady");
        }

        private static void StartPreloadMarkdownIfApplicable(string rawPath)
        {
            string full;
            try { full = Path.GetFullPath(rawPath.Trim().Trim('"')); }
            catch (Exception) { return; }

            if (EpubReader.IsEpubFile(full)) return;
            // 压缩包临时目录里的文档打开时会被重定向到解压缓存，预读路径对不上，白做；
            if (ArchiveTempSource.Detect(full) != null) return;

            AppSettings settings = Settings;
            int tocMaxLevel = settings != null ? settings.TocMaxLevel : 4;
            MarkdownTheme theme = EffectiveMarkdownTheme;
            bool canPrebuild = settings != null && string.IsNullOrWhiteSpace(settings.SkinFile);
            double savedScroll = 0;
            if (settings != null && settings.RememberScroll && settings.ScrollPositions != null &&
                settings.ScrollPositions.TryGetValue(full, out double ratio) && ratio > 0.001 && ratio <= 1.0)
            {
                savedScroll = ratio;
            }

            lock (PreloadGate)
            {
                _preloadedPath = full;
                _preloadedDocTask = Task.Run(async () =>
                {
                    try
                    {
                        StartupPerf.Mark("PreloadReadStart");
                        if (!File.Exists(full)) return null;
                        string text = TextLoader.ReadAllText(full);
                        RenderedMarkdown rendered = MarkdownRenderer.Render(text, true, tocMaxLevel);
                        StartupPerf.Mark("DocPreloaded");

                        var result = new PreloadedMarkdown
                        {
                            FullPath = full,
                            Text = text,
                            Rendered = rendered
                        };

                        // 趁 WebView2 还在初始化的窗口期，在后台线程把首屏 HTML 一并拼好并落盘，
                        // 让 WebViewReady → Navigate 零写盘阻塞（0ms 切入导航）。
                        if (canPrebuild && rendered != null)
                        {
                            try
                            {
                                await AssetsInitTask.ConfigureAwait(false);
                                StartupPerf.Mark("HtmlBuildStart");
                                string dir = Path.GetDirectoryName(full) ?? DataDir;
                                const string docHost = "md-doc.local";
                                const string docId = "1";
                                string body = ImageRewriter.Rewrite(rendered.BodyHtml, dir, docHost, docId);
                                body = ImageRewriter.RewriteLinks(body, dir, docHost);

                                bool vendor = VendorReady;
                                bool extAssets = AssetsReady;
                                var pageOptions = new PageOptions
                                {
                                    Title = Path.GetFileName(full),
                                    ThemeId = theme.Id,
                                    FontSize = settings.FontSize,
                                    FontBody = settings.FontBody,
                                    FontCode = settings.FontCode,
                                    FontHeading = settings.FontHeading,
                                    ContentWidth = settings.WideMode ? 0 : (int)settings.MaxContentWidth,
                                    LineHeight = settings.LineHeight,
                                    ParagraphSpacing = settings.ParagraphSpacing,
                                    CjkAutoSpace = settings.CjkAutoSpace,
                                    CodeLineNumbers = settings.CodeLineNumbers,
                                    ContentOrigin = "https://" + docHost,
                                    BodyClass = settings.WideMode ? "wide" : null,
                                    IncludeMath = vendor && rendered.HasMath,
                                    IncludeMermaid = vendor && rendered.HasMermaid,
                                    IncludeCodeHighlight = vendor && rendered.HasHighlightedCodeBlock,
                                    VendorBase = vendor ? "https://mdviewer.tmp/vendor/" : null,
                                    AssetsBase = extAssets ? "https://mdviewer.tmp/assets/" : null,
                                    AssetsVersion = extAssets ? Assets.AssetsVersion : null,
                                    DocId = docId,
                                    Mode = "read",
                                    LazyVendorScripts = true,
                                    InitialScrollRatio = savedScroll
                                };

                                string page = MarkdownRenderer.BuildPage(
                                    new RenderedMarkdown { BodyHtml = body, Toc = rendered.Toc, Stats = rendered.Stats },
                                    pageOptions);
                                const string fileName = "view-1.html";
                                File.WriteAllText(Path.Combine(CacheDir, fileName), page, new System.Text.UTF8Encoding(false));
                                result.PrebuiltFileName = fileName;
                                result.PrebuiltDocId = docId;
                                result.PrebuiltThemeId = theme.Id;
                                result.PrebuiltInitialScrollRatio = savedScroll;
                                StartupPerf.Mark("HtmlPrebuilt");
                            }
                            catch (Exception)
                            {
                                // 预构建失败不影响主流程，回退到 Render 正常构建
                            }
                        }

                        return result;
                    }
                    catch (Exception)
                    {
                        // 预读失败时静默返回 null，交由主流程 OpenFileAsync 走完整的错误提示分支
                        return null;
                    }
                });
            }
        }

        /// <summary>首屏就绪后触发低优先级后台维护（幂等，只跑一次）。</summary>
        public static void TriggerDeferredMaintenance()
        {
            if (Interlocked.Exchange(ref _maintenanceTriggered, 1) != 0) return;
            _ = Task.Run(RunDeferredMaintenance);
        }

        private static async Task ScheduleFallbackMaintenanceAsync()
        {
            try
            {
                await Task.Delay(2500).ConfigureAwait(false);
                TriggerDeferredMaintenance();
            }
            catch (Exception) { }
        }

        private static void RunDeferredMaintenance()
        {
            try { Directory.CreateDirectory(EpubCacheDir); } catch (Exception) { }
            try { Directory.CreateDirectory(ThemesDir); } catch (Exception) { }
            CleanupOldExecutables();
            CleanCache();
            ImageStore.CleanupOldDrafts();
            if (_isOwner)
            {
                EnsureHistoryFiles();
                try
                {
                    if (!File.Exists(SettingsStore.PathIn(DataDir))) SettingsStore.Save(DataDir, Settings);
                }
                catch (Exception ex) { Log.Error("写入默认设置失败", ex); }
            }
        }

        /// <summary>
        /// 后台检查更新。失败不打扰用户（只写日志），有新版才在工具栏亮个徽章。
        /// </summary>
        private static async Task CheckUpdateInBackgroundAsync(MainWindow window)
        {
            try
            {
                await Task.Delay(2000).ConfigureAwait(true);
                UpdateResult result = await UpdateChecker.CheckAsync(
                    Settings.UpdateRepo, VersionText, CancellationToken.None).ConfigureAwait(true);

                Settings.LastUpdateCheck = DateTimeOffset.Now.ToString("o");
                SaveSettings();

                if (!result.HasUpdate || !result.CanDownload) return;
                if (string.Equals(result.Latest, Settings.SkippedVersion, StringComparison.OrdinalIgnoreCase)) return;

                if (window != null) window.ShowUpdateBadge(result);
            }
            catch (Exception ex)
            {
                Log.Error("启动时检查更新失败", ex);
            }
        }

        /// <summary>
        /// <c>--snapshot</c>：把窗口渲染成 PNG 然后退出。给没法用截图工具的环境做界面自检。
        /// 带文件时要等 WebView2 起来并渲染完，只显示欢迎页则很快。
        /// </summary>
        private void RunSnapshot(CommandLineOptions options)
        {
            var window = new MainWindow(options.FilePath, isSnapshot: true);
            MainWindow = window;
            // --snapshot 自检模式不要覆盖用户的真实 settings.json / history.json
            _isOwner = false;
            window.Show();

            // 自检用：设了 MDVIEWER_TOAST_DEMO 就在截图前弹一条通知，
            // 好让没法手点导出（也就看不到通知）的环境也能拍下来检查排版。
            string toastDemo = Environment.GetEnvironmentVariable("MDVIEWER_TOAST_DEMO");
            if (!string.IsNullOrWhiteSpace(toastDemo))
                window.ShowToast("已导出 PDF（A4 横向）",
                    Path.GetFileName(toastDemo), toastDemo);

            // 自检用：MDVIEWER_SETTINGS_DEMO=<png 路径> 会把设置窗口一起打开并拍一张。
            // 设置窗口是 ShowDialog 模态，主窗口的 RenderTargetBitmap 拍不到它，只能单独拍。
            string settingsShot = Environment.GetEnvironmentVariable("MDVIEWER_SETTINGS_DEMO");
            SettingsWindow settingsWindow = null;
            if (!string.IsNullOrWhiteSpace(settingsShot))
            {
                settingsWindow = new SettingsWindow { Owner = window };
                settingsWindow.Show();
                settingsWindow.ScrollToBottom();
            }

            // 自检用：MDVIEWER_MENU_DEMO=视图 会在截图前把该菜单展开，
            // 用来核对下拉面板与主菜单项的衔接、复选框小圆点等细节。
            // 必须等窗口真正呈现后再展开，早了 Popup 会被 WPF 关掉。
            string menuDemo = Environment.GetEnvironmentVariable("MDVIEWER_MENU_DEMO");

            // 自检用：MDVIEWER_MODE_DEMO=ir 会在截图前切到编辑态，用来验收 Vditor 的
            // 直接编辑界面。Vditor 要异步加载 Lute 解析引擎，所以切换后还要多等一会儿。
            string modeDemo = Environment.GetEnvironmentVariable("MDVIEWER_MODE_DEMO");

            // 菜单演示要多留点时间给外部抓屏工具拍 Popup（独立窗口，RenderTargetBitmap 拍不到）
            int delayMs = !string.IsNullOrWhiteSpace(menuDemo) ? 7000 : (options.HasFile ? 9000 : 2500);

            var timer = new System.Windows.Threading.DispatcherTimer();
            timer.Interval = TimeSpan.FromMilliseconds(delayMs);
            timer.Tick += async (sender, args) =>
            {
                timer.Stop();
                try
                {
                    if (!string.IsNullOrWhiteSpace(menuDemo)) window.OpenMenuForSnapshot(menuDemo);
                    if (!string.IsNullOrWhiteSpace(modeDemo) && options.HasFile)
                    {
                        await window.SwitchModeForSnapshot(modeDemo);
                        await Task.Delay(2200); // 等 Vditor 加载 Lute 并完成首次渲染
                    }
                    window.SnapshotTo(options.SnapshotPath);
                    string message = "界面截图已保存：" + options.SnapshotPath;

                    if (settingsWindow != null)
                    {
                        WindowSnapshot.Capture(settingsWindow, settingsShot);
                        message += "\n设置窗口截图：" + settingsShot;
                    }

                    // WPF 截不到 WebView2 那个原生子窗口，正文单独让浏览器截一张
                    if (options.HasFile && !string.IsNullOrWhiteSpace(options.SnapshotPath))
                    {
                        string dir = Path.GetDirectoryName(options.SnapshotPath) ?? ".";
                        string page = Path.Combine(dir,
                            Path.GetFileNameWithoutExtension(options.SnapshotPath) + ".page.png");
                        if (await window.SnapshotPageAsync(page))
                            message += "\n正文截图：" + page;
                    }

                    WriteCliReport(message);
                }
                catch (Exception ex)
                {
                    Log.Error("界面截图失败", ex);
                    WriteCliReport("界面截图失败：" + ex.Message);
                }
                Shutdown(0);
            };
            timer.Start();
        }

        /// <summary>
        /// <c>--make-shortcut &lt;lnk&gt;</c>：在指定位置建一个指向本程序的快捷方式。
        /// 安装脚本用它，省得在 PowerShell 里碰 COM（UTF-8 代码页机器上会写坏中文名）。
        /// </summary>
        private void RunMakeShortcut(CommandLineOptions options)
        {
            try
            {
                string exe = Environment.ProcessPath ?? string.Empty;
                string workDir = Path.GetDirectoryName(exe) ?? string.Empty;
                Shortcuts.Create(options.ShortcutPath, exe, workDir, "Markdown 阅读器 - 双击 .md 直接看");
                WriteCliReport("快捷方式已创建：" + options.ShortcutPath);
                Shutdown(0);
            }
            catch (Exception ex)
            {
                Log.Error("创建快捷方式失败", ex);
                WriteCliReport("创建快捷方式失败：" + ex.Message);
                Shutdown(1);
            }
        }

        protected override void OnExit(ExitEventArgs e)
        {
            // 第二个实例与 --snapshot 自检不回写 settings.json
            if (_isOwner) SaveSettings();
            UnhookSystemThemeChange();
            if (_instance != null)
            {
                _instance.Dispose();
                _instance = null;
            }
            else
            {
                SingleInstance.Stop();
            }
            Log.Flush();
            base.OnExit(e);
        }

        /// <summary>把主题色刷进 Application.Resources，XAML 里的 DynamicResource 跟着变。</summary>
        public static void ApplyTheme(Theme theme)
        {
            if (theme == null || Current == null) return;
            foreach (var pair in theme.ToResourceMap())
            {
                var brush = new SolidColorBrush(ParseColor(pair.Value));
                brush.Freeze();
                Current.Resources[pair.Key] = brush;
            }
        }

        private static bool _lazyStylesLoaded;

        /// <summary>
        /// 合并首屏不使用的控件样式（ComboBox / CheckBox / Slider / MenuItem 子项 / DataGrid 等），
        /// 把 Styles.xaml 的 BAML 解析从启动关键路径挪到首帧之后。幂等，可安全重复调用。
        /// </summary>
        public static void EnsureLazyStyles()
        {
            if (_lazyStylesLoaded) return;
            _lazyStylesLoaded = true;
            try
            {
                var app = Current ?? Application.Current;
                if (app == null) { _lazyStylesLoaded = false; return; }
                var dict = new ResourceDictionary
                {
                    Source = new Uri("pack://application:,,,/MdViewer;component/StylesLazy.xaml", UriKind.Absolute)
                };
                app.Resources.MergedDictionaries.Add(dict);
            }
            catch (Exception ex)
            {
                _lazyStylesLoaded = false;
                Log.Error("加载延迟样式失败", ex);
            }
        }

        // ───────────── 「跟随系统」要真的跟得上 ─────────────

        private static bool _systemThemeHooked;

        private static void HookSystemThemeChange()
        {
            if (_systemThemeHooked) return;
            try
            {
                Microsoft.Win32.SystemEvents.UserPreferenceChanged += OnUserPreferenceChanged;
                _systemThemeHooked = true;
            }
            catch (Exception ex)
            {
                // 拿不到系统事件不影响主流程：主题固定用启动时读到的那个
                Log.Error("监听系统主题变化失败", ex);
            }
        }

        private static void UnhookSystemThemeChange()
        {
            if (!_systemThemeHooked) return;
            try { Microsoft.Win32.SystemEvents.UserPreferenceChanged -= OnUserPreferenceChanged; }
            catch (Exception) { }
            _systemThemeHooked = false;
        }

        /// <summary>
        /// 事件是后台线程发的，要切回界面线程。General 这个分类覆盖「个性化 → 颜色 → 选择默认应用模式」。
        /// </summary>
        private static void OnUserPreferenceChanged(object sender, Microsoft.Win32.UserPreferenceChangedEventArgs e)
        {
            if (e.Category != Microsoft.Win32.UserPreferenceCategory.General) return;

            Application app = Current;
            if (app == null) return;

            app.Dispatcher.BeginInvoke(new Action(() =>
            {
                if (Settings == null) return;
                // 刷新系统深浅色缓存
                SystemPrefersDark(forceRefresh: true);
                // 用户已经固定了浅色 / 深色，就别再跟着系统跳
                if (!string.Equals(Settings.Theme ?? "system", "system", StringComparison.OrdinalIgnoreCase)) return;

                var window = app.MainWindow as MainWindow;
                if (window != null) window.ApplySystemThemeChange();
            }));
        }

        private static Color ParseColor(string text)
        {
            try
            {
                object parsed = ColorConverter.ConvertFromString(text);
                if (parsed is Color color) return color;
            }
            catch (Exception)
            {
                // 颜色写错就用透明兜底，不抛
            }
            return Colors.Transparent;
        }

        public static void SaveSettings()
        {
            // 只有真正的主实例才能落盘：--snapshot 自检、单实例转发进程、UI 测试都不该覆盖用户的设置和历史。
            // （Window_Closing 也会调这里，光靠 OnExit 里的判断拦不住。）
            if (!_isOwner) return;

            CancelDeferredSave();

            try { SettingsStore.Save(DataDir, Settings); }
            catch (Exception ex) { Log.Error("保存设置失败", ex); }

            try { HistoryStore.Save(DataDir, Settings.History); }
            catch (Exception ex) { Log.Error("保存历史失败", ex); }
        }

        /// <summary>
        /// 防抖合并保存设置与历史：打开文档时 AddRecent + TouchTab 会连续触发保存，
        /// 合并成一次后台写盘避免卡住首屏渲染；退出前 SaveSettings 会立刻落盘并取消防抖定时器。
        /// </summary>
        public static void SaveSettingsDeferred(int delayMs = 450)
        {
            if (!_isOwner) return;
            lock (DeferredSaveGate)
            {
                _deferredSavePending = true;
                if (_deferredSaveTimer == null)
                {
                    _deferredSaveTimer = new Timer(_ => FlushDeferredSave(), null, delayMs, Timeout.Infinite);
                }
                else
                {
                    _deferredSaveTimer.Change(delayMs, Timeout.Infinite);
                }
            }
        }

        private static void CancelDeferredSave()
        {
            lock (DeferredSaveGate)
            {
                _deferredSavePending = false;
                if (_deferredSaveTimer != null)
                {
                    _deferredSaveTimer.Change(Timeout.Infinite, Timeout.Infinite);
                }
            }
        }

        private static void FlushDeferredSave()
        {
            lock (DeferredSaveGate)
            {
                if (!_deferredSavePending) return;
                _deferredSavePending = false;
            }
            if (!_isOwner) return;

            try { SettingsStore.Save(DataDir, Settings); }
            catch (Exception ex) { Log.Error("延迟保存设置失败", ex); }

            try { HistoryStore.Save(DataDir, Settings.History); }
            catch (Exception ex) { Log.Error("延迟保存历史失败", ex); }
        }

        /// <summary>清空最近打开、阅读位置、会话标签（设置本身不动）。</summary>
        public static void ClearHistory()
        {
            Settings.History = new HistoryData();
            SaveSettings();
        }

        /// <summary>
        /// 把设置恢复默认值。先备份旧的 settings.json，再把主题刷到界面上。
        /// 返回备份文件路径（没备份成功时为 null），界面拿它给用户一句交代。
        /// </summary>
        public static string ResetSettings()
        {
            string backup = null;
            try { backup = SettingsStore.Backup(DataDir); }
            catch (Exception ex) { Log.Error("备份设置失败", ex); }

            Settings = SettingsStore.Reset(Settings);
            SaveSettings();

            ApplyTheme(Theme.ForMarkdownTheme(EffectiveMarkdownTheme));
            Log.Info("设置已恢复默认值，备份：" + (backup ?? "(无)"));
            return backup;
        }

        /// <summary>
        /// 清掉自动更新留下的半成品 .new。.old 是回滚副本，不能在第一次启动时就删 ——
        /// devrun / 自动更新都承诺“新版起不来可以改回 .old”，留着它才有意义。
        /// </summary>
        private static void CleanupOldExecutables()
        {
            try
            {
                string exe = Environment.ProcessPath;
                if (string.IsNullOrEmpty(exe)) return;

                string dir = Path.GetDirectoryName(exe);
                string name = Path.GetFileName(exe);
                if (string.IsNullOrEmpty(dir) || string.IsNullOrEmpty(name) || !Directory.Exists(dir)) return;

                foreach (string file in Directory.GetFiles(dir, name + "*.new"))
                {
                    try { File.Delete(file); }
                    catch (Exception) { /* 正被占用就下次再说 */ }
                }
            }
            catch (Exception ex)
            {
                Log.Error("清理安装目录失败", ex);
            }
        }

        /// <summary>
        /// 第一次跑 0.5.6：history.json 还没建就把内存里的历史落盘；
        /// 老 settings.json 里还残留历史字段的话顺手重写一份干净的（只剩配置）。
        /// </summary>
        private static void EnsureHistoryFiles()
        {
            try
            {
                bool historyExists = File.Exists(HistoryStore.PathIn(DataDir));
                if (!historyExists) HistoryStore.Save(DataDir, Settings.History);

                // 已有 history.json 且配置已是最新版本时，无需每次启动再把 settings.json 全文读一遍
                if (historyExists && Settings != null && Settings.Version >= SettingsStore.CurrentVersion)
                    return;

                string settingsPath = SettingsStore.PathIn(DataDir);
                bool legacy = false;
                if (File.Exists(settingsPath))
                {
                    string json = File.ReadAllText(settingsPath);
                    legacy = json.IndexOf("\"RecentEntries\"", StringComparison.Ordinal) >= 0
                             || json.IndexOf("\"ScrollPositions\"", StringComparison.Ordinal) >= 0
                             || json.IndexOf("\"OpenTabs\"", StringComparison.Ordinal) >= 0;
                }

                if (legacy) SettingsStore.Save(DataDir, Settings);
            }
            catch (Exception ex)
            {
                Log.Error("迁移历史文件失败", ex);
            }
        }
        /// <summary>清掉上次渲染留下的 html，别让 cache 目录越堆越大。</summary>
        private static void CleanCache()
        {
            // 只留最近 20 个、超过 7 天的清掉（最新 3 个无论如何留着）
            CacheStore.Trim(CacheDir, keep: 20, maxAgeDays: 7);
            TrimEpubCache();
            TrimUpdateCache();
            try { ArchiveTempSource.TrimCache(ZipCacheDir); }
            catch (Exception ex) { Log.Error("清理压缩包解压缓存失败", ex); }
        }

        /// <summary>下载缓存目录（%APPDATA%\MdViewer\update）只保留最新 2 个安装包，避免历史版本越堆越大。</summary>
        private static void TrimUpdateCache()
        {
            try
            {
                string dir = Path.Combine(DataDir, "update");
                if (!Directory.Exists(dir)) return;
                FileInfo[] all = new DirectoryInfo(dir).GetFiles();
                var nowUtc = DateTime.UtcNow;
                var files = new System.Collections.Generic.List<FileInfo>(all.Length);
                for (int i = 0; i < all.Length; i++)
                {
                    if (all[i].Name.EndsWith(".tmp", StringComparison.OrdinalIgnoreCase))
                    {
                        // 下载中断遗留的临时文件：超过 1 天直接清掉，不让残留越堆越大
                        try
                        {
                            if ((nowUtc - all[i].LastWriteTimeUtc).TotalDays >= 1) all[i].Delete();
                        }
                        catch (Exception) { /* 正在下载占用中就留到下次 */ }
                        continue;
                    }
                    files.Add(all[i]);
                }
                if (files.Count <= 2) return;
                files.Sort((a, b) => b.LastWriteTimeUtc.CompareTo(a.LastWriteTimeUtc));
                for (int i = 2; i < files.Count; i++)
                {
                    try { files[i].Delete(); }
                    catch (Exception) { /* 正在使用的文件删不掉就留到下次 */ }
                }
            }
            catch (Exception ex)
            {
                Log.Error("清理更新缓存失败", ex);
            }
        }

        /// <summary>EPUB 解压出来的图片很占地方，只留最近 3 本。</summary>
        private static void TrimEpubCache()
        {
            try
            {
                if (!Directory.Exists(EpubCacheDir)) return;

                var dirs = new DirectoryInfo(EpubCacheDir).GetDirectories();
                if (dirs.Length <= 3) return;

                Array.Sort(dirs, (a, b) => b.LastWriteTimeUtc.CompareTo(a.LastWriteTimeUtc));
                for (int i = 3; i < dirs.Length; i++)
                {
                    try { dirs[i].Delete(true); }
                    catch (Exception) { /* 正在用的那本删不掉就留着 */ }
                }
            }
            catch (Exception ex)
            {
                Log.Error("清理 EPUB 缓存失败", ex);
            }
        }

        /// <summary>命令行模式的结果写文件，不弹模态框（否则脚本里调用会卡住）。</summary>
        private static void WriteCliReport(string text)
        {
            try
            {
                string path = Path.Combine(DataDir, "cli-result.txt");
                File.WriteAllText(path, (text ?? string.Empty).Replace("\r\n", "\n"), new System.Text.UTF8Encoding(true));
                Log.Info("命令行说明已写入 " + path);
            }
            catch (Exception ex) { Log.Error("写命令行结果失败", ex); }
        }

        private sealed class MutexHolder : IDisposable
        {
            public bool IsFirst { get; }

            public MutexHolder()
            {
                IsFirst = SingleInstance.TryAcquire();
            }

            public void Dispose()
            {
                if (IsFirst) SingleInstance.Stop();
            }
        }
    }
}
