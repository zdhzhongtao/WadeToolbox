using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.ComponentModel;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using MdViewer.Core;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    /// <summary>目录侧栏的一行（ListBox 数据源，支持父子折叠）。</summary>
    public sealed class TocRow
    {
        public string Text { get; set; }
        public string Id { get; set; }
        public int Level { get; set; }
        public double FontSize { get; set; }
        public Thickness Indent { get; set; }
        public bool HasChildren { get; set; }
        public bool IsCollapsed { get; set; }
        public string ExpandGlyph { get; set; } = "▾";
        public Visibility ExpandVisibility { get; set; } = Visibility.Hidden;
    }

    /// <summary>主题面板里的一行。</summary>
    public sealed class ThemeRow
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public string Note { get; set; }
        public Brush SwatchBg { get; set; }
        public Brush SwatchFg { get; set; }
        public Visibility CheckVisibility { get; set; }
    }

    public partial class MainWindow : Window
    {
        /// <summary>渲染出来的 html 放在这个虚拟域名下（映射到 %APPDATA%\MdViewer\cache）。</summary>
        private const string CacheHost = "mdviewer.tmp";

        /// <summary>阅读态单壳页复用的固定文档虚拟域名：热切文档只切换目录映射，不重新 Navigate。</summary>
        private const string DocHost = "md-doc.local";

        private const string KindMarkdown = "markdown";
        private const string KindEpub = "epub";

        private readonly string _initialPath;
        private readonly bool _isSnapshotMode;
        /// <summary>文档会话状态集中在 Core 的 DocumentSession；这里只保留 partial 之间共用的转发属性。</summary>
        private readonly DocumentSession _session = new DocumentSession();

        private string _currentPath { get { return _session.Path; } set { _session.Path = value; } }
        private string _currentText { get { return _session.Text; } set { _session.Text = value; } }
        private string _currentKind { get { return _session.Kind; } set { _session.Kind = value; } }

        private RenderedMarkdown _doc { get { return _session.Doc; } set { _session.Doc = value; } }
        private EpubDocument _epub { get { return _session.Epub; } set { _session.Epub = value; } }
        private string _epubHost { get { return _session.EpubHost; } set { _session.EpubHost = value; } }

        private int _docSeq { get { return _session.DocSeq; } set { _session.DocSeq = value; } }
        private string _docHost { get { return _session.DocHost; } set { _session.DocHost = value; } }

        /// <summary>
        /// 当前 _docHost 虚拟域名实际映射到的目录。
        /// WebView2 的虚拟域名映射换目录后，已经加载的壳页不会立刻按新目录取图（同域名旧映射仍生效），
        /// 所以目录变了就不能走壳页热替换，必须整页重建导航。
        /// </summary>
        private string _mappedDocDir { get; set; }

        private bool _webReady;
        private bool _webFailed;
        private bool _shellReady;
        private bool _webFirstPaintDone;
        private Storyboard _skeletonPulse;
        private System.Windows.Threading.DispatcherTimer _firstPaintFallbackTimer;
        private string _shellCustomCssKey;
        private Task _webInit;
        private readonly WebViewHost _web;

        /// <summary>预热环境只供首次初始化；浏览器进程退出后旧环境随进程失效，重建时必须重新创建。</summary>
        private bool _webPrewarmConsumed;
        /// <summary>同一时刻只跑一个 WebView2 恢复流程。</summary>
        private bool _webRecovering;
        /// <summary>渲染进程连续无响应的回报次数（WebView2 每几秒重报一次）。</summary>
        private int _webUnresponsiveReports;
        /// <summary>恢复流程进行中又收到进程失败事件时，排到当前流程收尾后继续处理。</summary>
        private WebViewRecoveryAction _webPendingRecovery = WebViewRecoveryAction.Ignore;
        private readonly WebViewRecoveryBudget _webRecoveryBudget = new WebViewRecoveryBudget();

        private bool _suppressToc;
        private bool _suppressFind;
        private bool _suppressRecentFilter;
        private List<TocRow> _tocRows = new List<TocRow>();

        /// <summary>目录里当前真正显示出来的那一段（过滤后）。高亮要按这个算下标。</summary>
        private List<TocRow> _tocView;

        /// <summary>打开文件的序号：连着点两个文件时，先发起的那次回来要作废。</summary>
        private int _openSeq { get { return _session.OpenSeq; } set { _session.OpenSeq = value; } }

        /// <summary>渲染新页面后要不要把阅读位置还原回去（刷新、切主题、重开都用）。</summary>
        private bool _restorePending { get { return _session.RestorePending; } set { _session.RestorePending = value; } }
        private double _restoreY { get { return _session.RestoreY; } set { _session.RestoreY = value; } }
        private double _restoreRatio { get { return _session.RestoreRatio; } set { _session.RestoreRatio = value; } }
        private int _restoreSourceLine { get { return _session.RestoreSourceLine; } set { _session.RestoreSourceLine = value; } }
        private double _restoreSourceLineOffset { get { return _session.RestoreSourceLineOffset; } set { _session.RestoreSourceLineOffset = value; } }
        private bool _reloadPreserveScroll;
        private bool _closingAfterSave;

        /// <summary>页面回报的「最后一次滚动比例」，关窗/切文档时同步落盘用。</summary>
        private double _liveRatio { get { return _session.LiveRatio; } set { _session.LiveRatio = value; } }

        /// <summary>当前页面的编号；用来丢弃上一页迟到的滚动消息。</summary>
        private string _currentDocId { get { return _session.DocId; } set { _session.DocId = value; } }

        /// <summary>进宽屏之前目录是不是开着的：退出宽屏时按这个还原，不动设置里的 TocVisible。</summary>
        private bool _tocBeforeWide;

        /// <summary>浏览历史：Alt+← / Alt+→。</summary>
        private readonly List<string> _history = new List<string>();
        private int _historyIndex = -1;

        private readonly System.Windows.Threading.DispatcherTimer _reloadTimer;
        private FileSystemWatcher _watcher;
        private readonly System.Windows.Threading.DispatcherTimer _reloadHintTimer;

        /// <summary>搜索防抖：中文输入法一个字一个字进来时不要每次都重排。</summary>
        private readonly System.Windows.Threading.DispatcherTimer _findTimer;

        public MainWindow(string initialPath, bool isSnapshot = false)
        {
            StartupPerf.Mark("CtorEnter");
            InitializeComponent();
            StartupPerf.Mark("XamlLoaded");
            _web = new WebViewHost(View);
            _initialPath = initialPath;
            _isSnapshotMode = isSnapshot;
            ApplyViewBackground();

            Width = Math.Max(780, App.Settings.WindowWidth);
            Height = Math.Max(460, App.Settings.WindowHeight);
            RestoreWindowPlacement();
            StartupPerf.Mark("PlacementRestored");
            SourceInitialized += (s, e) =>
            {
                StartupPerf.Mark("SourceInit");
                // 不再用 DWM cloaking 整窗隐身等 WebView2 首帧：窗口按 WPF 首帧直接显示
                // （有启动文档时展示主题一致的原生预览），WebView2 在后台停靠窗口渲染首帧后无缝替换。
                HookWindowMessages();
                StartupPerf.Mark("SourceInitHooked");
                if (HasStartupDocument())
                {
                    Dispatcher.BeginInvoke(new Action(() => _ = EnsureWebViewAsync()),
                        System.Windows.Threading.DispatcherPriority.Loaded);
                }
            };
            TocColumn.Width = new GridLength(Math.Max(140, Math.Min(420, App.Settings.TocWidth)));
            TocToggle.IsChecked = App.Settings.TocVisible;
            WideToggle.IsChecked = App.Settings.WideMode;

            // 上次退出时宽屏还开着：启动就保持「铺满 + 目录收起」这个一致的样子
            if (App.Settings.WideMode && TocToggle.IsChecked == true)
            {
                _tocBeforeWide = true;
                TocToggle.IsChecked = false;
            }

            // Ctrl + 滚轮 = 缩放正文字号（在首屏原生预览期也能响应，WebView2 接管后由页面内 forwardWheel 转发）
            ContentGrid.PreviewMouseWheel += View_PreviewMouseWheel;

            _reloadTimer = new System.Windows.Threading.DispatcherTimer
            {
                Interval = TimeSpan.FromMilliseconds(420)
            };
            _reloadTimer.Tick += async (s, e) =>
            {
                _reloadTimer.Stop();
                await ReloadCurrentAsync(true);
            };

            _reloadHintTimer = new System.Windows.Threading.DispatcherTimer
            {
                Interval = TimeSpan.FromSeconds(3)
            };
            _reloadHintTimer.Tick += (s, e) =>
            {
                _reloadHintTimer.Stop();
                ReloadHint.Visibility = Visibility.Collapsed;
            };

            _findTimer = new System.Windows.Threading.DispatcherTimer
            {
                Interval = TimeSpan.FromMilliseconds(160)
            };
            _findTimer.Tick += (s, e) =>
            {
                _findTimer.Stop();
                StartFind();
            };

            // 源码改动的 400ms 防抖：打字时只重渲染右边预览，不重建整页，光标不会丢
            _sourceTimer.Tick += async (s, e) =>
            {
                _sourceTimer.Stop();
                await RefreshPreviewAsync();
            };

            // 停靠窗口模式不需要主窗口 HWND：构造结束即提前启动 WebView2 控制器创建，与 Show/布局并行。
            if (HasStartupDocument() && !_isSnapshotMode)
            {
                _ = EnsureWebViewAsync();
                StartupPerf.Mark("WebViewPreStart");
            }
            StartupPerf.Mark("WinCtor");
        }

        private bool HasStartupDocument()
        {
            if (!string.IsNullOrWhiteSpace(_initialPath)) return true;
            return App.Settings != null
                && App.Settings.RestoreLastDocument
                && !string.IsNullOrWhiteSpace(App.Settings.LastDocument);
        }

        private void View_PreviewMouseWheel(object sender, MouseWheelEventArgs e)
        {
            if ((Keyboard.Modifiers & ModifierKeys.Control) != ModifierKeys.Control) return;
            ChangeFontSize(e.Delta > 0 ? 1 : -1);
            e.Handled = true;
        }

        private bool IsDark
        {
            get { return App.IsDarkTheme; }
        }

        private GlobalHotkeyManager _globalHotkey;
        private readonly System.Windows.Threading.DispatcherTimer _recoverySaveTimer =
            new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromSeconds(15) };
        private string _activeRecoveryKey;

        /// <summary>应用系统全局热键（默认关闭；走 Win32 RegisterHotKey）。</summary>
        public bool ApplyGlobalHotkey(bool enabled, string gesture, out string error)
        {
            if (_globalHotkey == null)
            {
                _globalHotkey = new GlobalHotkeyManager(this, () =>
                {
                    if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
                    Show();
                    Activate();
                    if (!Topmost)
                    {
                        Topmost = true;
                        Topmost = false;
                    }
                });
            }
            return _globalHotkey.Apply(enabled, gesture, out error);
        }

        private void ScheduleRecoverySnapshot()
        {
            if (!_editDirty || _currentKind != KindMarkdown) return;
            _recoverySaveTimer.Stop();
            _recoverySaveTimer.Start();
        }

        private async void RecoverySaveTimer_Tick(object sender, EventArgs e)
        {
            _recoverySaveTimer.Stop();
            if (!_editDirty || !_session.HasDocument || _currentKind != KindMarkdown) return;
            try
            {
                string text = _currentMode == ModeRead ? _currentText : await ReadSourceTextAsync();
                if (text == null) return;
                string key = DraftRecoveryStore.KeyFor(_currentPath, _draftId);
                _activeRecoveryKey = key;
                string title = _session.IsUntitled ? "未命名草稿" : Path.GetFileName(_currentPath);
                await Task.Run(() => DraftRecoveryStore.SaveDraft(App.DataDir, key, _currentPath, _session.IsUntitled, title, text));
            }
            catch (Exception ex) { Log.Error("写入崩溃恢复草稿失败", ex); }
        }

        private void ClearCurrentRecoveryDraft()
        {
            _recoverySaveTimer.Stop();
            string key = _activeRecoveryKey ?? DraftRecoveryStore.KeyFor(_currentPath, _draftId);
            _activeRecoveryKey = null;
            if (!string.IsNullOrEmpty(key)) DraftRecoveryStore.RemoveDraft(App.DataDir, key);
        }

        private void CheckPendingRecoveryDrafts()
        {
            try
            {
                DraftRecoveryStore.PruneExpired(App.DataDir, 14);
                var pending = DraftRecoveryStore.ListPending(App.DataDir);
                if (pending.Count == 0) return;
                var latest = pending[0];
                string prompt = "检测到上次异常退出前留下的未保存草稿：\n· " + latest.Title
                    + (!string.IsNullOrEmpty(latest.DocumentPath) ? "\n路径：" + latest.DocumentPath : string.Empty)
                    + "\n\n是否恢复该草稿进入分屏编辑？（选「丢弃」将清理全部未恢复草稿）";
                if (AppDialog.Confirm(this, prompt, "恢复未保存草稿", "恢复草稿", "丢弃", AppDialogIcon.Question))
                {
                    _ = RestoreRecoveryDraftAsync(latest);
                }
                else
                {
                    foreach (var item in pending) DraftRecoveryStore.RemoveDraft(App.DataDir, item.Key);
                }
            }
            catch (Exception ex) { Log.Error("检查崩溃恢复草稿失败", ex); }
        }

        private async Task RestoreRecoveryDraftAsync(DraftRecoveryEntry entry)
        {
            if (entry == null) return;
            await NewDocumentInternalAsync(entry.Content, dirty: true, template: null);
            if (!string.IsNullOrEmpty(entry.DocumentPath) && File.Exists(entry.DocumentPath))
            {
                _currentPath = entry.DocumentPath;
                _session.IsUntitled = false;
                UpdateWindowTitle();
                UpdateEditChrome();
            }
            _activeRecoveryKey = entry.Key;
            StatusRight.Text = "已恢复未保存草稿：" + entry.Title + "（请及时 Ctrl+S 保存）";
        }

        private void Window_Loaded(object sender, RoutedEventArgs e)
        {
            StartupPerf.Mark("WinLoaded");

            // 启动顺序：命令行给的路径 > 上次看的那篇（会话恢复可在设置里关掉）
            string initial = _initialPath;
            if (string.IsNullOrWhiteSpace(initial) && App.Settings.RestoreLastDocument)
            {
                string last = App.Settings.LastDocument;
                if (!string.IsNullOrWhiteSpace(last) && File.Exists(last)) initial = last;
            }
            bool hasInitial = !string.IsNullOrWhiteSpace(initial);

            InitToastLifecycle();
            StartupPerf.Mark("ToastInit");
            InitFolderPanel();
            StartupPerf.Mark("FolderInit");
            // 有首篇文档时先不在这里重绘标签栏，等 OpenFileAsync 里 TouchTab 一次性画完，避免双次重建
            RestoreTabsOnStartup(refreshUi: !hasInitial);
            StartupPerf.Mark("TabsRestored");
            SwitchSidebarTab(App.Settings.SidebarTab);
            ApplyViewBackground();
            UpdateChrome();
            UpdateEditChrome();
            RefreshMaxIcon();          // 启动时可能直接是最大化，图标要显示「还原」
            UpdateResponsiveChrome();
            StartupPerf.Mark("ChromeReady");

            // 有首篇文档时立即进入加载（复用预热的 WebView2 控制器与预解析/预构建 Markdown）；
            // 无文档时走欢迎页，避免白白拉起 Chromium 多进程。
            if (hasInitial)
            {
                OpenFile(initial, true);
                StartupPerf.Mark("OpenFileInvoked");
            }
            else
            {
                ShowWelcome();
                StartupPerf.FlushSummary("WelcomeReady");
                App.TriggerDeferredMaintenance();
            }

            // 非首屏必需的钩子与后台检查放到首帧之后的 Background 优先级，避免阻塞窗口与首屏预览渲染
            Dispatcher.BeginInvoke(new Action(() =>
            {
                StartupPerf.Mark("BgHooksStart");
                App.EnsureLazyStyles();
                StartupPerf.Mark("LazyStyles");
                EnsureMainMenuBuilt();
                WebViewKeyboardHook.Install(
                    this,
                    HandlePageShortcut,
                    isIrEditing: () => _currentMode == ModeIr,
                    isAnyEditing: () => _currentMode == ModeSplit || _currentMode == ModeIr,
                    editCtrlKInsertsLink: () => App.Settings == null || App.Settings.EditCtrlKInsertsLink);
                StartupPerf.Mark("KbHookInstalled");
                _recoverySaveTimer.Tick += RecoverySaveTimer_Tick;
                if (App.Settings != null && App.Settings.GlobalHotkeyEnabled)
                    ApplyGlobalHotkey(true, App.Settings.GlobalHotkeyGesture, out _);
                if (!string.IsNullOrEmpty(App.StartupSettingsWarning))
                    ShowToast("配置已自动保护", App.StartupSettingsWarning, App.DataDir);
                CheckPendingRecoveryDrafts();
                StartAutoDimTimer();
                ScheduleInitialFolderLoad();
                SchedulePruneMissingTabs();
                ApplyAutoDim();
                StartupPerf.Mark("BgHooksDone");
            }), System.Windows.Threading.DispatcherPriority.Background);
        }

        // ───────────────────────── WebView2 ─────────────────────────

        /// <summary>第一次需要渲染时才去创建 WebView2；已经建好就直接返回已完成的任务。</summary>
        private Task EnsureWebViewAsync()
        {
            if (_webReady) return Task.CompletedTask;
            if (_webFailed) return Task.CompletedTask;
            if (_webInit == null) _webInit = InitWebViewAsync();
            return _webInit;
        }

        private async Task InitWebViewAsync()
        {
            StartupPerf.Mark("InitWebViewStart");
            try
            {
                int initW;
                int initH;
                if (ContentGrid != null && ContentGrid.ActualWidth > 200 && ContentGrid.ActualHeight > 200)
                {
                    initW = (int)Math.Round(ContentGrid.ActualWidth);
                    initH = (int)Math.Round(ContentGrid.ActualHeight);
                }
                else
                {
                    // 构造结束就预建控制器时窗口尚未布局：按保存的窗口尺寸 + 侧栏宽度估算正文区尺寸，
                    // 避免停靠窗口宽度与挂载后宿主尺寸差太多导致首帧换页时重排。
                    AppSettings s = App.Settings;
                    double estW = s != null ? s.WindowWidth : Width;
                    double estH = s != null ? s.WindowHeight : Height;
                    if (WindowState == WindowState.Maximized || (s != null && s.WindowMaximized))
                    {
                        estW = SystemParameters.WorkArea.Width;
                        estH = SystemParameters.WorkArea.Height;
                    }
                    bool tocOn = TocToggle != null && TocToggle.IsChecked == true && (s == null || !s.WideMode);
                    double tocW = tocOn ? Math.Max(140, Math.Min(420, s != null ? s.TocWidth : 260)) : 0;
                    initW = (int)Math.Round(Math.Max(600, estW - tocW - 2));
                    initH = (int)Math.Round(Math.Max(400, estH - 36 - 30));
                }
                // 预热环境只给第一次初始化用；崩溃重建时旧环境已经随浏览器进程失效，必须重新创建。
                Task<CoreWebView2Environment> prewarmEnv = _webPrewarmConsumed ? null : App.PrewarmWebViewEnvTask;
                _webPrewarmConsumed = true;
                await _web.EnsureAsync(
                    App.WebViewDataDir,
                    WebViewHost.DefaultBrowserArgs,
                    prewarmEnv,
                    CurrentViewBackgroundColor(),
                    initW,
                    initH);
                StartupPerf.Mark("EnsureDone");
            }
            catch (Exception ex)
            {
                Log.Error("WebView2 初始化失败", ex);
                _webInit = null;

                string runtime = null;
                try { runtime = CoreWebView2Environment.GetAvailableBrowserVersionString(); }
                catch (Exception) { runtime = null; }

                if (string.IsNullOrWhiteSpace(runtime))
                {
                    ShowFallback("没有检测到 WebView2 运行时：" + ex.Message);
                    if (WebViewDownloadButton != null) WebViewDownloadButton.Visibility = Visibility.Visible;
                }
                else
                {
                    // 运行时在，但初始化还是失败：多半是用户数据目录被占用/权限问题，
                    // 别再引导用户去装运行时（装了也没用）。
                    ShowFallback("WebView2 初始化失败（已检测到运行时 " + runtime + "）：" + ex.Message
                        + "\n\n可以看日志：" + Log.FilePath);
                    if (WebViewDownloadButton != null) WebViewDownloadButton.Visibility = Visibility.Collapsed;
                }
                return;
            }

            var core = _web.Core;
            if (core == null) return;
            WireCoreWebView(core);
            StartupPerf.Mark("WebViewWired");

            _webReady = true;
            _webFailed = false;
            FallbackPanel.Visibility = Visibility.Collapsed;
            StartupPerf.Mark("WebViewReady");

            // 深色主题下，页面加载前 WebView2 的默认底色是白的，会闪一下
            ApplyViewBackground();
            // 不在这里触发 Render()：所有调用 EnsureWebViewAsync 的入口（LoadDocumentAsync / OpenEpubAsync /
            // NewDocumentInternalAsync）都会在 await 返回后立即渲染，避免首次打开被二次渲染、二次导航打断。
        }

        /// <summary>新控制器就绪后的统一接线：设置、消息、导航与进程失败恢复。首次初始化和崩溃重建共用。</summary>
        private void WireCoreWebView(CoreWebView2 core)
        {
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.IsStatusBarEnabled = false;
            core.Settings.IsZoomControlEnabled = false;
            core.Settings.AreBrowserAcceleratorKeysEnabled = false;
            core.Settings.AreDefaultContextMenusEnabled = true;

            core.WebMessageReceived += Core_WebMessageReceived;
            core.NavigationStarting += Core_NavigationStarting;
            core.NavigationCompleted += Core_NavigationCompleted;
            core.NewWindowRequested += Core_NewWindowRequested;
            core.ContextMenuRequested += Core_ContextMenuRequested;
            core.ProcessFailed += Core_ProcessFailed;
            _web.Map(CacheHost, App.CacheDir);
            core.Find.MatchCountChanged += (s, args) => UpdateFindLabel();
            core.Find.ActiveMatchIndexChanged += (s, args) => UpdateFindLabel();
        }

        private static WebViewFailureKind MapWebViewFailureKind(CoreWebView2ProcessFailedKind kind)
        {
            switch (kind)
            {
                case CoreWebView2ProcessFailedKind.BrowserProcessExited: return WebViewFailureKind.BrowserExited;
                case CoreWebView2ProcessFailedKind.RenderProcessExited: return WebViewFailureKind.RendererExited;
                case CoreWebView2ProcessFailedKind.RenderProcessUnresponsive: return WebViewFailureKind.RendererUnresponsive;
                case CoreWebView2ProcessFailedKind.FrameRenderProcessExited: return WebViewFailureKind.FrameRendererExited;
                case CoreWebView2ProcessFailedKind.UtilityProcessExited:
                case CoreWebView2ProcessFailedKind.SandboxHelperProcessExited:
                case CoreWebView2ProcessFailedKind.GpuProcessExited:
                    return WebViewFailureKind.HelperExited;
                default:
                    return WebViewFailureKind.UnknownExited;
            }
        }

        /// <summary>
        /// WebView2 子进程异常退出 / 渲染进程无响应（例如系统内存耗尽把浏览器进程 OOM 掉）。
        /// 事件在 UI 线程触发：这里只记日志、决定动作，重建放到异步流程里，不在回调里做跨进程调用。
        /// </summary>
        private void Core_ProcessFailed(object sender, CoreWebView2ProcessFailedEventArgs e)
        {
            if (_web.IsDisposed) return;

            WebViewFailureKind kind = MapWebViewFailureKind(e.ProcessFailedKind);
            string detail = e.ProcessFailedKind
                + "，exit=0x" + e.ExitCode.ToString("X")
                + "，reason=" + e.Reason
                + (string.IsNullOrEmpty(e.ProcessDescription) ? string.Empty : "，process=" + e.ProcessDescription);
            Log.Error("WebView2 子进程失败（" + detail + "）", null);

            if (kind == WebViewFailureKind.RendererUnresponsive) _webUnresponsiveReports++;
            else _webUnresponsiveReports = 0;

            WebViewRecoveryAction action = WebViewRecoveryPlan.Decide(kind, _webUnresponsiveReports);
            if (action == WebViewRecoveryAction.Ignore) return;

            if (_webRecovering)
            {
                // 恢复流程还没跑完又崩了（比如刚重建的浏览器进程马上又被 OOM 掉）：先记下来，收尾后再处理。
                _webPendingRecovery = action;
                return;
            }
            _ = RecoverWebViewAsync(action);
        }

        /// <summary>
        /// WebView2 进程失败后的自动恢复：
        ///   · 浏览器进程退出 → 丢掉已失效的控制器，用新环境重建 WebView，再重新渲染当前文档；
        ///   · 渲染进程退出 / 持续无响应 → 浏览器进程还在，直接重新渲染当前文档；
        /// 重建后补回虚拟域名映射、事件接线与阅读位置。短时间内反复失败则降级纯文本，避免无限重启浏览器进程。
        /// </summary>
        private async Task RecoverWebViewAsync(WebViewRecoveryAction action)
        {
            if (_webRecovering)
            {
                _webPendingRecovery = action;
                return;
            }
            if (_isSnapshotMode) return;
            if (_web.IsDisposed || _webFailed) return;

            _webRecovering = true;
            try
            {
                double nowSeconds = Environment.TickCount64 / 1000.0;
                if (!_webRecoveryBudget.TryConsume(nowSeconds))
                {
                    Log.Error("WebView2 短时间内反复异常退出，放弃自动恢复并降级纯文本", null);
                    // 清掉残留控制器：浏览器进程已死的只清引用，还活着的正常关闭，别再让后台挂着 msedgewebview2。
                    try
                    {
                        if (action == WebViewRecoveryAction.RebuildBrowser) _web.AbandonController();
                        else _web.Dispose();
                    }
                    catch (Exception) { }
                    ShowFallback("WebView2 进程短时间内反复异常退出（多半是系统内存吃紧或运行时故障），已切换为纯文本显示。\n"
                        + "请先关掉占用内存的程序，再重新打开本应用即可恢复排版。");
                    if (WebViewDownloadButton != null) WebViewDownloadButton.Visibility = Visibility.Collapsed;
                    return;
                }

                // 旧页面马上要没了，先记下当前阅读位置，重建 / 重渲染完按这个比例滚回去。
                if (_currentMode == ModeRead && !string.IsNullOrEmpty(_currentPath) && _liveRatio > 0.001)
                {
                    _restoreY = 0;
                    _restoreRatio = _liveRatio;
                    _restorePending = true;
                }

                if (action == WebViewRecoveryAction.RebuildBrowser)
                {
                    Log.Info("WebView2 浏览器进程已退出，开始重建并恢复当前文档");
                    _web.AbandonController();
                    _webReady = false;
                    _webInit = null;
                    _shellReady = false;
                    _webUnresponsiveReports = 0;

                    await EnsureWebViewAsync();
                    if (_web.IsDisposed) return;
                    if (_webPendingRecovery != WebViewRecoveryAction.Ignore)
                    {
                        // 新浏览器进程还没等渲染就又挂了：交给排队的下一轮恢复处理，别在死进程上继续渲染。
                        Log.Error("WebView2 重建后又发生进程失败，稍后重试", null);
                        return;
                    }
                    if (!_webReady)
                    {
                        // InitWebViewAsync 失败时已经 ShowFallback 并写了日志，这里不重复提示。
                        Log.Error("WebView2 重建失败，保持纯文本降级", null);
                        return;
                    }
                }
                else
                {
                    Log.Info("WebView2 渲染进程已退出或无响应，重新渲染当前文档");
                    _webUnresponsiveReports = 0;
                    // 旧页面已经落在错误页 / 崩溃页上，页面脚本不在了，不能走热切文档，必须整页重建。
                    _shellReady = false;
                }

                // 欢迎页（没有打开文档）：空壳建好就行，下次打开文件直接渲染。
                if (string.IsNullOrEmpty(_currentPath) && !_session.IsUntitled)
                {
                    Log.Info("WebView2 已恢复（当前在欢迎页，无需恢复文档）");
                    return;
                }

                // EPUB 的章节资源域名挂在旧控制器上，新控制器要重新挂；Markdown 的文档域名在 Render 里自己 Map。
                if (_currentKind == KindEpub && _epub != null && !string.IsNullOrEmpty(_epubHost))
                    _web.Map(_epubHost, _epub.RootDir);

                ShowDocumentView();
                bool prevAllowed = _editRenderAllowed;
                if (_currentMode != ModeRead) _editRenderAllowed = true;
                try { Render(); }
                finally { _editRenderAllowed = prevAllowed; }

                Log.Info("WebView2 自动恢复完成");
                ShowToast("已自动恢复显示", "WebView2 进程意外退出，已重新载入当前文档");
            }
            catch (Exception ex)
            {
                Log.Error("WebView2 自动恢复失败", ex);
            }
            finally
            {
                _webRecovering = false;
                if (_webPendingRecovery != WebViewRecoveryAction.Ignore)
                {
                    WebViewRecoveryAction next = _webPendingRecovery;
                    _webPendingRecovery = WebViewRecoveryAction.Ignore;
                    _ = RecoverWebViewAsync(next);
                }
            }
        }

        private System.Drawing.Color CurrentViewBackgroundColor()
        {
            try
            {
                string hex = App.EffectiveMarkdownTheme?.Bg;
                if (!string.IsNullOrWhiteSpace(hex) && ColorConverter.ConvertFromString(hex) is Color c)
                    return System.Drawing.Color.FromArgb(255, c.R, c.G, c.B);
            }
            catch (Exception) { }
            return IsDark
                ? System.Drawing.Color.FromArgb(255, 0x1E, 0x29, 0x3B)
                : System.Drawing.Color.FromArgb(255, 0xFF, 0xFF, 0xFF);
        }

        /// <summary>让浏览器控件的底色跟着当前主题实际 Bg 走，加载/刷新/缩放瞬间不再闪白。</summary>
        private void ApplyViewBackground()
        {
            _web.SetBackground(CurrentViewBackgroundColor());
        }

        private void UncloakWindow()
        {
            // 窗口已不再隐身，这里只保留停掉首帧兜底定时器的语义。
            if (_firstPaintFallbackTimer != null)
            {
                _firstPaintFallbackTimer.Stop();
            }
        }

        /// <summary>WebView2 首帧渲染完成前显示主题色骨架占位（不是假正文，避免两次文字重绘）。</summary>
        private void ShowLoadingSkeleton()
        {
            if (LoadingHost == null || _webFirstPaintDone || _webFailed || _isSnapshotMode) return;
            LoadingHost.Visibility = Visibility.Visible;
            View.Visibility = Visibility.Collapsed;
            WelcomePanel.Visibility = Visibility.Collapsed;
            FallbackPanel.Visibility = Visibility.Collapsed;
            try
            {
                if (_skeletonPulse == null)
                {
                    var anim = new DoubleAnimation(0.45, 1.0, TimeSpan.FromMilliseconds(900))
                    {
                        AutoReverse = true,
                        RepeatBehavior = RepeatBehavior.Forever
                    };
                    _skeletonPulse = new Storyboard();
                    Storyboard.SetTarget(_skeletonPulse, LoadingSkeleton);
                    Storyboard.SetTargetProperty(_skeletonPulse, new PropertyPath("Opacity"));
                    _skeletonPulse.Children.Add(anim);
                }
                _skeletonPulse.Begin(LoadingSkeleton, true);
            }
            catch (Exception) { }
            StartupPerf.Mark("LoadingShown");
        }

        private void HideLoadingSkeleton()
        {
            if (LoadingHost == null) return;
            try { if (_skeletonPulse != null) _skeletonPulse.Stop(LoadingSkeleton); }
            catch (Exception) { }
            try { if (LoadingSkeleton != null) LoadingSkeleton.Opacity = 1; }
            catch (Exception) { }
            if (LoadingHost.Visibility != Visibility.Collapsed)
                LoadingHost.Visibility = Visibility.Collapsed;
        }

        private bool IsLoadingSkeletonVisible
        {
            get { return LoadingHost != null && LoadingHost.Visibility == Visibility.Visible; }
        }

        private void CompleteFirstWebPaint()
        {
            if (!_webFirstPaintDone)
            {
                _webFirstPaintDone = true;
                StartupPerf.Mark("FirstPaint");
            }
            if (!_webFailed && !_busy && WelcomePanel.Visibility != Visibility.Visible)
            {
                if (View.Visibility != Visibility.Visible)
                    View.Visibility = Visibility.Visible;
            }
            HideLoadingSkeleton();
            if (_firstPaintFallbackTimer != null)
            {
                _firstPaintFallbackTimer.Stop();
            }
        }

        private void ArmFirstPaintFallback()
        {
            if (_webFirstPaintDone) return;
            if (_firstPaintFallbackTimer == null)
            {
                _firstPaintFallbackTimer = new System.Windows.Threading.DispatcherTimer
                {
                    Interval = TimeSpan.FromMilliseconds(3000)
                };
                _firstPaintFallbackTimer.Tick += (s, e) =>
                {
                    _firstPaintFallbackTimer.Stop();
                    CompleteFirstWebPaint();
                };
            }
            _firstPaintFallbackTimer.Stop();
            _firstPaintFallbackTimer.Start();
        }

        private void ShowFallback(string reason)
        {
            _webFailed = true;
            _webReady = false;
            _shellReady = false;
            HideLoadingSkeleton();
            UncloakWindow();
            View.Visibility = Visibility.Collapsed;
            EnsureFallbackPanel();
            FallbackPanel.Visibility = Visibility.Visible;
            if (FallbackReason != null) FallbackReason.Text = reason;
            WelcomePanel.Visibility = Visibility.Collapsed;
            if (PlainText != null && !string.IsNullOrEmpty(_currentText))
                PlainText.Text = MarkdownRenderer.ToPlainText(_currentText);
        }

        private void Core_WebMessageReceived(object sender, CoreWebView2WebMessageReceivedEventArgs e)
        {
            try
            {
                using (var json = JsonDocument.Parse(e.WebMessageAsJson))
                {
                    string kind = json.RootElement.TryGetProperty("kind", out var k) ? k.GetString() : null;
                    if (kind == "heading")
                    {
                        string id = json.RootElement.TryGetProperty("payload", out var p) ? p.GetString() : null;
                        HighlightToc(id);
                    }
                    else if (kind == "firstPaint")
                    {
                        CompleteFirstWebPaint();
                    }
                    else if (kind == "ready")
                    {
                        CompleteFirstWebPaint();
                        _webUnresponsiveReports = 0;
                        _shellReady = _currentMode == ModeRead && _currentKind == KindMarkdown;
                        StartupPerf.FlushSummary("PageReady");
                        App.TriggerDeferredMaintenance();

                        // 页面 DOM 好了才还原滚动位置，早了会算错。
                        // 标注也在这里统一推送：Mermaid/KaTeX 均已完成，偏移量坐标系准确，
                        // 同时跳过默认态与空标注的无操作 IPC，减少首屏消息往返与前端空扫描。
                        PostAnnotationsToPage(skipIfEmpty: !_pageHasAnnotations);
                        RestoreScrollIfPending();
                        if (_currentMode == ModeSplit)
                            PostToPage("splitRatio", App.Settings.SplitRatio.ToString("0.00", CultureInfo.InvariantCulture));
                        if (_focusReading)
                            PostToPage("focusReading", "1");
                        if (App.Settings != null && App.Settings.TypewriterMode)
                            PostToPage("typewriterMode", "1");
                        if (App.Settings != null && !App.Settings.EditCtrlKInsertsLink)
                            PostToPage("editCtrlKLink", "0");
                        if (App.Settings != null)
                            PostToPage("editInlinePreview", App.Settings.EditInlinePreview ? "1" : "0");
                        if (_pendingGotoLine > 0)
                        {
                            int targetLine = _pendingGotoLine;
                            _pendingGotoLine = 0;
                            int totalLines = string.IsNullOrEmpty(_currentText)
                                ? targetLine
                                : _currentText.Replace("\r\n", "\n").Split('\n').Length;
                            PostObjectToPage("gotoLine", new { totalLines = Math.Max(totalLines, targetLine), line = targetLine });
                        }
                        if (_autoScrollSpeed > 0)
                            PostToPage("autoScroll", _autoScrollSpeed.ToString(CultureInfo.InvariantCulture));
                        PostSidebarStateToPage();
                        PostPendingChangedLinesToPage();
                        if (!string.IsNullOrEmpty(_pendingWikiAnchor))
                        {
                            PostToPage("scrollTo", _pendingWikiAnchor);
                            _pendingWikiAnchor = null;
                        }
                        if (FindBar != null && FindBar.Visibility == Visibility.Visible
                            && !string.IsNullOrEmpty(FindBox.Text))
                            StartFind();
                        _ = RefreshBacklinksAsync();

                    }
                    else if (kind == "perf")
                    {
                        string stage = json.RootElement.TryGetProperty("payload", out var ps)
                            ? ps.GetString() : null;
                        if (stage == "script") StartupPerf.Mark("PgScript");
                        else if (stage == "dcl") StartupPerf.Mark("PgDcl");
                        else if (stage == "init") StartupPerf.Mark("PgInit");
                        else if (stage == "raf") StartupPerf.Mark("PgRaf");
                        else if (stage == "ready") StartupPerf.Mark("PgReady");
                        else if (stage == "diagramsReady") StartupPerf.Mark("PgDiagrams");
                    }
                    else if (kind == "pageWarn")
                    {
                        string warn = json.RootElement.TryGetProperty("payload", out var pw)
                            && pw.ValueKind == JsonValueKind.String ? pw.GetString() : null;
                        if (!string.IsNullOrWhiteSpace(warn)) Log.Info("页面告警：" + warn);
                    }
                    else if (kind == "perfReport")
                    {
                        if (StartupPerf.IsActive)
                        {
                            string report = json.RootElement.TryGetProperty("payload", out var pr)
                                && pr.ValueKind == JsonValueKind.String ? pr.GetString() : null;
                            if (!string.IsNullOrEmpty(report))
                                Log.Info("页面首帧细节(ms, 自导航起)：" + report);
                        }
                    }
                    else if (kind == "shortcut")
                    {
                        string action = json.RootElement.TryGetProperty("payload", out var sc)
                            ? sc.GetString()
                            : null;
                        HandlePageShortcut(action);
                    }
                    else if (kind == "scrollRatio")
                    {
                        string raw = json.RootElement.TryGetProperty("payload", out var rp)
                            ? rp.GetString()
                            : null;
                        double ratio;
                        string docId = raw;
                        int bar = raw == null ? -1 : raw.IndexOf('|');
                        if (bar >= 0) { docId = raw.Substring(0, bar); raw = raw.Substring(bar + 1); }

                        if (!string.IsNullOrEmpty(_currentPath) &&
                            (string.IsNullOrEmpty(_currentDocId) || string.Equals(docId, _currentDocId, StringComparison.Ordinal)) &&
                            double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out ratio) &&
                            ratio >= 0 && ratio <= 1)
                        {
                            _liveRatio = ratio;
                            UpdateProgressIndicator(ratio);
                        }
                    }
                    else if (kind == "pasteImage")
                    {
                        var image = json.RootElement.GetProperty("payload");
                        string base64 = image.TryGetProperty("base64", out var b64) ? b64.GetString() : null;
                        string ext = image.TryGetProperty("ext", out var ex) ? ex.GetString() : null;
                        HandlePasteImage(base64, ext);
                    }
                    else if (kind == "pasteRichHtml")
                    {
                        var richPayload = json.RootElement.GetProperty("payload");
                        string html = richPayload.TryGetProperty("html", out var hProp) ? hProp.GetString() : null;
                        string plain = richPayload.TryGetProperty("plain", out var pProp) ? pProp.GetString() : null;
                        HandlePasteRichHtml(html, plain);
                    }
                    else if (kind == "sourceChanged")
                    {
                        QueueSourceRefresh();
                    }
                    else if (kind == "autoScrollEnded")
                    {
                        ResetAutoScrollFromPage();
                    }
                    else if (kind == "slideshowClosed")
                    {
                        OnSlideshowClosed();
                    }
                    else if (kind == "openWiki")
                    {
                        string target = json.RootElement.TryGetProperty("payload", out var wiki)
                            ? wiki.GetString()
                            : null;
                        OpenWikiTarget(target);
                    }
                    else if (kind == "openBacklink")
                    {
                        string backlink = json.RootElement.TryGetProperty("payload", out var back)
                            ? back.GetString()
                            : null;
                        OpenBacklink(backlink);
                    }
                    else if (kind == "jumpToSourceLine")
                    {
                        int line = 1;
                        if (json.RootElement.TryGetProperty("payload", out var jp)
                            && jp.ValueKind == JsonValueKind.Object
                            && jp.TryGetProperty("line", out var lp)
                            && lp.TryGetInt32(out int parsedLine))
                        {
                            line = parsedLine;
                        }
                        _ = JumpToSourceLineFromDiagramAsync(line);
                    }
                    else if (kind == "exportDiagramPdf")
                    {
                        if (json.RootElement.TryGetProperty("payload", out var pdfP)
                            && pdfP.ValueKind == JsonValueKind.Object)
                        {
                            string svgXml = pdfP.TryGetProperty("svgXml", out var sx) ? sx.GetString() : null;
                            double wPx = pdfP.TryGetProperty("width", out var wp) && wp.TryGetDouble(out double wv) ? wv : 800;
                            double hPx = pdfP.TryGetProperty("height", out var hp) && hp.TryGetDouble(out double hv) ? hv : 600;
                            _ = ExportDiagramPdfAsync(svgXml, wPx, hPx);
                        }
                    }
                    else if (kind == "filterTag")
                    {
                        string tag = json.RootElement.TryGetProperty("payload", out var ft) ? ft.GetString() : null;
                        FilterByTagFromPage(tag);
                    }
                    else if (kind == "insertStaticToc")
                    {
                        InsertStaticToc();
                    }
                    else if (kind == "insertImageDialog")
                    {
                        InsertImage_Click(this, new RoutedEventArgs());
                    }
                    else if (kind == "splitRatio")
                    {
                        string rawRatio = json.RootElement.TryGetProperty("payload", out var sr)
                            ? sr.GetString()
                            : null;
                        double ratio;
                        if (double.TryParse((rawRatio ?? string.Empty).TrimEnd('%'), NumberStyles.Float,
                                CultureInfo.InvariantCulture, out ratio))
                        {
                            if (ratio > 1 && ratio <= 100) ratio /= 100.0;
                            if (ratio >= 0.2 && ratio <= 0.8)
                            {
                                App.Settings.SplitRatio = Math.Round(ratio, 4);
                                App.SaveSettings();
                            }
                        }
                    }
                    else if (kind == "exportSvg")
                    {
                        string svg = json.RootElement.TryGetProperty("payload", out var svgProp)
                            ? svgProp.GetString()
                            : null;
                        ExportSvg(svg);
                    }
                    else if (kind == "exportPng")
                    {
                        string png = json.RootElement.TryGetProperty("payload", out var pngProp)
                            ? pngProp.GetString()
                            : null;
                        ExportDiagramPng(png);
                    }
                    else if (kind == "notice")
                    {
                        string message = json.RootElement.TryGetProperty("payload", out var np)
                            ? np.GetString()
                            : null;
                        if (!string.IsNullOrWhiteSpace(message)) StatusRight.Text = message;
                    }
                    else if (kind == "toast")
                    {
                        string message = json.RootElement.TryGetProperty("payload", out var tp)
                            ? tp.GetString()
                            : null;
                        if (!string.IsNullOrWhiteSpace(message)) ShowToast(message);
                    }
                    else if (kind == "annotationsMoved")
                    {
                        string payloadJson = json.RootElement.TryGetProperty("payload", out var am)
                            ? am.GetRawText()
                            : null;
                        HandleAnnotationsMoved(payloadJson);
                    }
                    else if (kind == "annotate")
                    {
                        string payloadJson = json.RootElement.TryGetProperty("payload", out var ap)
                            ? ap.GetRawText()
                            : null;
                        HandleAnnotateRequest(payloadJson);
                    }
                    else if (kind == "editAnnot")
                    {
                        string payloadJson = json.RootElement.TryGetProperty("payload", out var ep)
                            ? ep.GetRawText()
                            : null;
                        HandleEditAnnotRequest(payloadJson);
                    }
                    else if (kind == "toggleTask")
                    {
                        if (json.RootElement.TryGetProperty("payload", out var tp)
                            && tp.TryGetProperty("index", out var idxProp)
                            && idxProp.TryGetInt32(out int taskIdx))
                        {
                            _ = ToggleTaskInSourceAsync(taskIdx);
                        }
                    }
                    else if (kind == "speakState")
                    {
                        string state = json.RootElement.TryGetProperty("payload", out var sp)
                            ? sp.GetString()
                            : null;

                        _speakState = state ?? "stopped";
                        UpdateSpeakButton();     // 图标、提示、状态栏那行一起刷

                        if (_speakState == "unsupported")
                        {
                            StatusRight.Text = "这台机器没有可用的朗读语音，装一个中文语音包就行";
                        }
                        else if (_speakState == "stopped")
                        {
                            if (_stopSilent) _stopSilent = false;
                            else StatusRight.Text = "朗读结束";
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Log.Error("处理页面消息失败", ex);
            }
        }

        /// <summary>页面里的链接被点击时走这里：目录内的 md 自己打开，http(s) 交给默认浏览器。</summary>
        private void Core_NavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (e.IsSuccess) StartupPerf.Mark("NavCompleted");
        }

        private void Core_NavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs e)
        {
            StartupPerf.Mark("NavStarting");
            string uri = e.Uri ?? string.Empty;

            if (uri.StartsWith("https://" + CacheHost + "/", StringComparison.OrdinalIgnoreCase)) return;
            if (uri.StartsWith("about:", StringComparison.OrdinalIgnoreCase)) return;

            // 当前文档目录映射出来的虚拟域名：可能是图片/文件，也可能是别的 md
            string prefix = string.IsNullOrEmpty(_docHost) ? null : "https://" + _docHost + "/";
            if (prefix != null && uri.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                string relative = uri.Substring(prefix.Length);
                int cut = relative.IndexOfAny(new[] { '?', '#' });
                if (cut >= 0) relative = relative.Substring(0, cut);
                e.Cancel = true;
                if (relative.Length == 0)
                {
                    return;   // 只有锚点，页面内已经跳完了
                }

                string dir = Path.GetDirectoryName(_currentPath) ?? App.DataDir;
                if (!SafeLocalPath.TryResolveUnderRoot(relative, dir, out string target))
                {
                    StatusRight.Text = "已拦截越界或不安全的链接：" + relative;
                    Log.Info("拦截越界链接导航：" + uri);
                    return;
                }

                if (File.Exists(target))
                {
                    if (IsReadableDocument(target)) OpenFile(target, true);
                    else OpenLinkedFile(target);
                }
                else
                {
                    StatusRight.Text = "链接指向的文件不存在：" + relative;
                }
                return;
            }

            // EPUB 里的图片/字体（跨虚拟域名）也走这里：放行给浏览器加载，不当成导航
            string epubPrefix = string.IsNullOrEmpty(_epubHost) ? null : "https://" + _epubHost + "/";
            if (epubPrefix != null && uri.StartsWith(epubPrefix, StringComparison.OrdinalIgnoreCase))
            {
                e.Cancel = true;
                return;
            }

            e.Cancel = true;
            HandleExternalNavigationUri(uri);
        }

        private void HandleExternalNavigationUri(string uri)
        {
            if (string.IsNullOrWhiteSpace(uri)) return;

            string prefix = string.IsNullOrEmpty(_docHost) ? null : "https://" + _docHost + "/";
            if (prefix != null && uri.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                string relative = uri.Substring(prefix.Length);
                int cut = relative.IndexOfAny(new[] { '?', '#' });
                if (cut >= 0) relative = relative.Substring(0, cut);
                if (string.IsNullOrEmpty(relative)) return;

                string dir = string.IsNullOrEmpty(_currentPath)
                    ? App.DataDir
                    : (Path.GetDirectoryName(_currentPath) ?? App.DataDir);
                if (!SafeLocalPath.TryResolveUnderRoot(relative, dir, out string target))
                {
                    StatusRight.Text = "已拦截越界或不安全的链接：" + relative;
                    Log.Info("拦截越界链接导航：" + uri);
                    return;
                }

                if (File.Exists(target))
                {
                    if (IsReadableDocument(target)) OpenFile(target, true);
                    else OpenLinkedFile(target);
                }
                else
                {
                    StatusRight.Text = "链接指向的文件不存在：" + relative;
                }
                return;
            }

            if (uri.StartsWith("http://", StringComparison.OrdinalIgnoreCase) ||
                uri.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            {
                OpenExternal(uri);
            }
        }

        /// <summary>可执行/脚本类后缀：从 md 里点开一律不直接运行。</summary>
        private static readonly HashSet<string> DangerousLinkExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
            ".msi", ".msp", ".scr", ".com", ".pif", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar",
            ".appx", ".msix", ".dll", ".sys"
        };

        /// <summary>点开链接指向的本地文件。危险后缀拒绝，未知类型先问一句。</summary>
        private void OpenLinkedFile(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;

            string ext = (Path.GetExtension(path) ?? string.Empty).ToLowerInvariant();
            if (DangerousLinkExtensions.Contains(ext))
            {
                AppDialog.Warn(this, "这个链接指向可执行文件/脚本，阅读器不会直接运行它：\n" + path, "已拦截");
                return;
            }

            if (string.IsNullOrEmpty(ext))
            {
                if (!AppDialog.Confirm(this, "这个链接没有扩展名，确定要打开吗？\n" + path,
                    "打开文件", "仍然打开", "取消", AppDialogIcon.Warning))
                    return;
            }

            OpenExternal(path);
        }

        private void Core_NewWindowRequested(object sender, CoreWebView2NewWindowRequestedEventArgs e)
        {
            e.Handled = true;
            // 和 NavigationStarting 共用同一套白名单校验，防止 target="_blank" 绕过协议和危险扩展名检查
            HandleExternalNavigationUri(e.Uri);
        }

        // ───────────────────────── 打开与渲染 ─────────────────────────

        private static bool IsMarkdown(string path)
        {
            string ext = (Path.GetExtension(path) ?? string.Empty).ToLowerInvariant();
            return ext == ".md" || ext == ".markdown" || ext == ".mdown" || ext == ".txt";
        }

        /// <summary>本程序能直接打开的文档类型。</summary>
        private static bool IsReadableDocument(string path)
        {
            return IsMarkdown(path) || EpubReader.IsEpubFile(path);
        }

        public void OpenFromOutside(string path)
        {
            Log.Info("外部打开请求：" + path + "；当前文档：" + _currentPath);
            BringToFront();

            if (string.IsNullOrWhiteSpace(path)) return;

            // 双击文件总是从磁盘重新读一遍：文件可能在外部被改过，双击就是要看最新内容。
            // 当前标签会直接重新加载；其它标签会先切过去，再刷新那一页。
            OpenFile(path, true, forceReload: true);
        }

        // 把窗口从最小化 / 别的窗口后面拉到最前面。
        // 单靠 Window.Activate() 在 Windows 上偶尔不生效，所以补一层 Win32 调用。
        private const int SW_RESTORE = 9;
        private const uint SWP_NOSIZE = 0x0001;
        private const uint SWP_NOMOVE = 0x0002;
        private const uint SWP_SHOWWINDOW = 0x0040;
        private static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
        private static readonly IntPtr HWND_NOTOPMOST = new IntPtr(-2);

        [DllImport("user32.dll")] private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
        [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int x, int y, int cx, int cy, uint uFlags);
        [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")] private static extern bool BringWindowToTop(IntPtr hWnd);

        private void BringToFront()
        {
            try
            {
                UncloakWindow();
                if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
                if (!IsVisible) Show();

                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                if (hwnd != IntPtr.Zero)
                {
                    ShowWindow(hwnd, SW_RESTORE);
                    // 先临时置顶再取消，确保窗口越过普通窗口浮到最上层；
                    // 取消后仍是普通窗口，不会一直压在别的程序上面。
                    SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
                    SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
                    BringWindowToTop(hwnd);
                    SetForegroundWindow(hwnd);
                }

                Activate();
                Focus();
            }
            catch (Exception ex) { Log.Error("激活窗口失败", ex); }
        }

        public void BringToForeground()
        {
            BringToFront();
        }

        public void NotifyUnexpectedError(string message)
        {
            string summary = string.IsNullOrWhiteSpace(message) ? "未知错误" : message;
            if (StatusRight != null) StatusRight.Text = "发生异常：" + summary;
            ShowToast("发生未预期的错误", summary + "\n已写入日志，可继续使用。");
        }

        private void UpdateWindowTitle()
        {
            string name;
            if (_session.IsUntitled)
                name = "未命名文档";
            else if (!string.IsNullOrEmpty(_currentPath))
                name = Path.GetFileName(_currentPath);
            else
            {
                Title = "Markdown 阅读器";
                return;
            }

            Title = (_editDirty ? "● " : string.Empty) + name;
        }

        private void UnmapCurrentHosts()
        {
            if (!string.IsNullOrEmpty(_docHost))
            {
                try { _web.Unmap(_docHost); } catch (Exception) { }
                _docHost = null;
                _mappedDocDir = null;
            }
            if (!string.IsNullOrEmpty(_epubHost))
            {
                try { _web.Unmap(_epubHost); } catch (Exception) { }
                _epubHost = null;
            }
        }

        private void OpenFile(string path, bool addToRecent, bool forceReload = false)
        {
            _ = OpenFileAsync(path, addToRecent, forceReload);
        }

        private async Task OpenFileAsync(string path, bool addToRecent, bool forceReload = false)
        {
            if (string.IsNullOrWhiteSpace(path)) return;

            string full;
            try { full = Path.GetFullPath(path.Trim().Trim('"')); }
            catch (Exception ex)
            {
                Log.Error("路径不合法：" + path, ex);
                UncloakWindow();
                AppDialog.Error(this, "这个路径看不懂：" + path, "打不开");
                return;
            }

            // 从压缩包内直接双击打开的 md 会被系统解压到 %TEMP% 的临时目录（只有这一个文件），
            // 这里找回原压缩包、整包解压到缓存并改用缓存副本路径，同目录图片与相对链接才能加载。
            full = await ResolveArchiveTempAsync(full);

            if (!File.Exists(full))
            {
                UncloakWindow();
                AppDialog.Warn(this, "文件不存在：\n" + full, "打不开");
                RemoveRecentSilently(full);
                return;
            }

            // 从一篇正在编辑的文档（含未命名草稿）跳走：先问一句，别把没保存的字直接丢掉
            bool isDifferent = _session.IsUntitled || (!string.IsNullOrEmpty(_currentPath) && !NoteStore.SamePath(_currentPath, full));
            if (isDifferent && !await ConfirmDiscardChangesAsync()) return;

            // 这个文件已经在别的标签里开着：普通打开直接切过去保留阅读位置；
            // 从外部双击进来（forceReload）直接走 LoadDocumentAsync，避免先 SwitchTab 再 LoadDocument 加载两遍。
            if (FindTab(full) != null && !NoteStore.SamePath(full, _currentPath) && !forceReload)
            {
                await SwitchTabAsync(full);
                return;
            }

            await LoadDocumentAsync(full, addToRecent, forceReload);
        }

        /// <summary>
        /// 真正把文档读进视图。打开文件、切标签、前进后退都走这里。
        /// 标签的登记不在这里做 —— 切标签时不该更新「最近打开」和标签顺序。
        /// </summary>
        private async Task LoadDocumentAsync(string full, bool addToRecent, bool forceReload = false)
        {
            Log.Info("加载文档：" + full);
            // 连着点两个文件时，先发起的那次可能在 await 之后才回来。发个号，回来对不上就作废。
            int seq = ++_openSeq;

            if (EpubReader.IsEpubFile(full))
            {
                if (!_session.IsUntitled && !string.IsNullOrEmpty(_currentPath) && !NoteStore.SamePath(_currentPath, full))
                    SetTabMode(_currentPath, _currentMode, deferSave: true);

                if (_currentMode != ModeRead && !_editRenderAllowed)
                {
                    _currentMode = ModeRead;
                    _draftId = null;
                    _editDirty = false;
                    _sourceTimer.Stop();
                    UpdateEditChrome();
                }
                await OpenEpubAsync(full, addToRecent, false, seq);
                if (seq == _openSeq)
                {
                    TouchTab(full, true);
                    RefreshNotesForDocument();
                }
                return;
            }

            bool keepEditMode = _currentMode != ModeRead && _editRenderAllowed;
            string targetMode = keepEditMode ? HistoryStore.NormalizeTabMode(_currentMode) : GetTabMode(full);
            bool needSourceLines = true;
            int tocLevel = App.Settings.TocMaxLevel;

            if (forceReload) DocumentCache.Invalidate(full);

            string text = null;
            RenderedMarkdown prepared = null;
            PreloadedMarkdown preloaded = null;
            try
            {
                // 1) 启动并行预解析/预构建缓存（仅首次冷启动消费一次）；
                // 2) 进程内 LRU 文档缓存（按文件 mtime + 字节数校验，未改动时切标签 0ms 读盘与解析）；
                // 3) 未命中时在单次后台任务里完成读盘 + Markdig 解析。
                Task<PreloadedMarkdown> preloadedTask = !forceReload
                    ? App.ConsumePreloadedDocTask(full)
                    : null;
                if (preloadedTask != null)
                {
                    preloaded = await preloadedTask;
                    StartupPerf.Mark("PreloadAwaited");
                    if (seq != _openSeq) return;
                    if (preloaded != null && preloaded.Rendered != null)
                    {
                        text = preloaded.Text;
                        prepared = preloaded.Rendered;
                        StartupPerf.Mark("PreloadUsed");
                    }
                }

                if (prepared == null && !forceReload &&
                    DocumentCache.TryGet(full, needSourceLines, tocLevel, out DocumentCache.CachedEntry cached))
                {
                    text = cached.Text;
                    prepared = cached.Rendered;
                    StartupPerf.Mark("DocCacheHit");
                }

                if (prepared == null)
                {
                    StartupPerf.Mark("DocParseStart");
                    var loaded = await Task.Run(() =>
                    {
                        string t = TextLoader.ReadAllText(full);
                        RenderedMarkdown doc = MarkdownRenderer.Render(t, needSourceLines, tocLevel);
                        return Tuple.Create(t, doc);
                    });
                    if (seq != _openSeq) return;
                    text = loaded.Item1;
                    prepared = loaded.Item2;
                    StartupPerf.Mark("DocParsed");
                }

                if (prepared != null && prepared.Error == null)
                    DocumentCache.Put(full, needSourceLines, tocLevel, text, prepared);

                StartupPerf.Mark("DocReady");
            }
            catch (Exception ex)
            {
                Log.Error("读文件失败：" + full, ex);
                UncloakWindow();
                AppDialog.Error(this, "读不了这个文件：\n" + full + "\n\n" + ex.Message, "打不开");
                return;
            }

            if (seq != _openSeq) return;

            // 切文档前先把原标签的当前模式记下来；目标文档按其各自记录的模式恢复（另存为保持当前编辑模式）。
            bool switchingDoc = _session.IsUntitled || !NoteStore.SamePath(_currentPath, full);
            if (!_session.IsUntitled && !string.IsNullOrEmpty(_currentPath) && !NoteStore.SamePath(_currentPath, full))
                SetTabMode(_currentPath, _currentMode, deferSave: true);

            if (!keepEditMode && (switchingDoc || _currentMode != targetMode))
            {
                if (!string.IsNullOrEmpty(_draftId))
                {
                    ImageStore.CleanupDraft(_draftId);
                    _draftId = null;
                }
                _editDirty = false;
                _sourceTimer.Stop();
                _currentMode = targetMode;
                if (targetMode == ModeSplit || targetMode == ModeIr)
                    _draftId = ImageStore.NewDraftId();
            }

            // 换文档前记录上一份读到的位置并走防抖延迟写盘，避免每次切标签在 UI 线程同步写两份 JSON。
            if (!string.IsNullOrEmpty(_currentPath) && !NoteStore.SamePath(_currentPath, full))
                SaveScrollPosition(_currentPath, _liveRatio, deferSave: true);

            if (!string.IsNullOrEmpty(_epubHost))
            {
                try { _web.Unmap(_epubHost); } catch (Exception) { }
                _epubHost = null;
            }

            _session.IsUntitled = false;
            _currentPath = full;
            _currentText = text;
            _lastKnownDiskText = text;
            HideImportBanner();
            HideExternalConflictBanner();
            HideZipArchiveBanner();
            ArchiveTempSource.Origin zipOrigin;
            if (_pendingArchiveOrigins.TryGetValue(full, out zipOrigin))
                ShowZipArchiveBanner(zipOrigin);
            _currentKind = KindMarkdown;
            _doc = prepared;
            _epub = null;
            App.Settings.LastDir = Path.GetDirectoryName(full) ?? string.Empty;
            App.Settings.LastDocument = full;

            if (addToRecent)
            {
                AddRecent(full, save: false);
                PushHistory(full);
            }

            _restorePending = App.Settings.RememberScroll && TryRecallScroll(full);
            _liveRatio = _restorePending ? _restoreRatio : 0;

            StartupPerf.Mark("MetaStart");
            // 文档解析完成后立即铺好标题、标签栏、大纲与状态栏；
            // 首屏原生预览先展示正文（与主题/排版一致），WebView2 在后台停靠窗口渲染首帧后无缝替换。
            UpdateWindowTitle();
            ApplyTocVisibility();
            StartupPerf.Mark("TocBuilt");
            FillToc();
            StartupPerf.Mark("TocFilled");
            UpdateStatus();
            TouchTab(full, false, deferSave: true);
            if (keepEditMode) SetTabMode(full, _currentMode, deferSave: true);
            StartupPerf.Mark("TabTouched");
            if (!_webFirstPaintDone && !_webFailed && _currentMode == ModeRead && !_isSnapshotMode)
            {
                // 首帧前展示主题色骨架占位；WebView2 在停靠窗口把整页渲染好后一次替换，不做原生假正文二次重绘。
                ShowLoadingSkeleton();
                UpdateEditChrome();
            }
            else
            {
                ShowDocumentView();
            }
            StartupPerf.Mark("MetaDone");

            StartupPerf.Mark("AssetsAwaitStart");
            await Task.WhenAll(EnsureWebViewAsync(), App.AssetsInitTask);
            StartupPerf.Mark("AssetsAwaited");
            if (seq != _openSeq) return;   // 这期间又打开了别的文件，这里的结果已经过期
            bool prevAllowed = _editRenderAllowed;
            if (_currentMode != ModeRead) _editRenderAllowed = true;
            try { Render(prepared, preloaded, skipUiMetaRefresh: true); }
            finally { _editRenderAllowed = prevAllowed; }
            StartupPerf.Mark("RenderReturned");
            StartWatching();
            if (_currentMode != ModeRead) _reloadTimer.Stop();
            RefreshNotesForDocument();
        }

        /// <summary>把当前文本重新渲染成页面（打开文件、切主题、改字号、刷新都走这里）。</summary>
        private void Render(RenderedMarkdown prepared = null, PreloadedMarkdown preloaded = null, bool skipUiMetaRefresh = false)
        {
            StartupPerf.Mark("RenderEnter");
            StopSlideshowForNavigation();
            if (string.IsNullOrEmpty(_currentPath) && !_session.IsUntitled) return;

            // 编辑态里任何自动重渲染都会把 textarea 连同光标一起换掉。
            // 只有模式切换 / 保存 / 用户确认过的重新读取才开这个闸。
            if (_currentMode != ModeRead && !_editRenderAllowed) return;

            // 页面马上要重载，旧文档的朗读队列不会跟着消失，得先掐掉
            StopSpeak(true);

            if (_currentKind == KindEpub)
            {
                RenderEpubPage();
                return;
            }

            _doc = prepared ?? MarkdownRenderer.Render(_currentText, true, App.Settings.TocMaxLevel);

            if (_doc.Error != null)
                Log.Error("Markdown 渲染降级：" + _doc.Error, null);

            if (!_web.IsReady)
            {
                if (_webFailed && PlainText != null && !string.IsNullOrEmpty(_currentText))
                    PlainText.Text = MarkdownRenderer.ToPlainText(_currentText);
                if (!skipUiMetaRefresh)
                {
                    FillToc();
                    UpdateStatus();
                }
                return;
            }

            bool isReadMarkdown = _currentMode == ModeRead && _currentKind == KindMarkdown;
            string customCss = CurrentSkinCss();
            string skinKey = customCss ?? string.Empty;

            string dir;
            string pageTitle;
            if (_session.IsUntitled || string.IsNullOrEmpty(_currentPath))
            {
                if (string.IsNullOrEmpty(_draftId)) _draftId = ImageStore.NewDraftId();
                dir = Path.Combine(ImageStore.DraftRoot, _draftId);
                try { Directory.CreateDirectory(dir); } catch (Exception) { dir = App.DataDir; }
                pageTitle = "未命名文档";
            }
            else
            {
                dir = Path.GetDirectoryName(_currentPath) ?? App.DataDir;
                pageTitle = Path.GetFileName(_currentPath);
            }

            // 首屏快通道：后台线程已提前完成 ImageRewriter + BuildPage + view-1.html 落盘，
            // WebViewReady 后 0ms 直接 Navigate，不再在 UI 线程做任何拼页或磁盘写入。
            bool canUsePrebuilt = isReadMarkdown
                && _docSeq == 0
                && preloaded != null
                && !string.IsNullOrEmpty(preloaded.PrebuiltFileName)
                && string.IsNullOrEmpty(skinKey)
                && string.Equals(preloaded.PrebuiltThemeId, App.EffectiveMarkdownTheme.Id, StringComparison.Ordinal)
                && File.Exists(Path.Combine(App.CacheDir, preloaded.PrebuiltFileName));

            if (canUsePrebuilt)
            {
                StartupPerf.Mark("PrebuiltUsed");
                _docSeq = 1;
                _docHost = DocHost;
                _currentDocId = string.IsNullOrEmpty(preloaded.PrebuiltDocId) ? "1" : preloaded.PrebuiltDocId;
                _shellReady = false;
                _pageHasAnnotations = false;
                _pageHasBacklinks = false;
                _shellCustomCssKey = string.Empty;
                if (preloaded.PrebuiltInitialScrollRatio > 0.001) _restorePending = false;

                try
                {
                    _web.Map(_docHost, dir);
                    _mappedDocDir = dir;
                    ArmFirstPaintFallback();
                    string stamp = DateTime.UtcNow.Ticks.ToString(CultureInfo.InvariantCulture);
                    StartupPerf.Mark("Navigate");
                    _web.Navigate("https://" + CacheHost + "/" + preloaded.PrebuiltFileName + "?v=" + stamp);
                }
                catch (Exception ex)
                {
                    Log.Error("导航预构建首屏页面失败", ex);
                    StatusRight.Text = "渲染失败：" + ex.Message;
                }

                if (!skipUiMetaRefresh)
                {
                    UpdateWindowTitle();
                    FillToc();
                    UpdateStatus();
                }
                if (_doc != null && _doc.Error != null)
                    StatusRight.Text = "文档结构过于复杂，已按纯文本显示";
                return;
            }

            string previousDocHost = _docHost;
            _docSeq++;
            _docHost = isReadMarkdown ? DocHost : ("md" + _docSeq + ".local");
            _currentDocId = _docSeq.ToString(CultureInfo.InvariantCulture);

            string body = isReadMarkdown
                ? ImageRewriter.Rewrite(_doc.BodyHtml, dir, _docHost, _currentDocId)
                : ImageRewriter.Rewrite(_doc.BodyHtml, dir, _docHost);
            body = ImageRewriter.RewriteLinks(body, dir, _docHost);

            bool sameMappedDir = !string.IsNullOrEmpty(_mappedDocDir) && SameDirectory(_mappedDocDir, dir);
            bool canHotSwap = isReadMarkdown
                && _shellReady
                && sameMappedDir
                && string.Equals(skinKey, _shellCustomCssKey, StringComparison.Ordinal);

            try
            {
                // 旧文档的虚拟域名与本次不同时立即撤掉，避免映射累积或暴露上一篇文档目录；
                // 单壳页复用时固定使用 DocHost，_web.Map 会原子覆盖目录映射。
                if (!string.IsNullOrEmpty(previousDocHost) &&
                    !string.Equals(previousDocHost, _docHost, StringComparison.OrdinalIgnoreCase))
                {
                    try { _web.Unmap(previousDocHost); }
                    catch (Exception) { }
                }

                _web.Map(_docHost, dir);
                _mappedDocDir = dir;

                if (canHotSwap)
                {
                    if (FindBar != null && FindBar.Visibility != Visibility.Visible) CancelFind();
                    bool preserve = _reloadPreserveScroll;
                    if (preserve) _restorePending = false;
                    PostSwapDocToPage(new SwapDocPayload
                    {
                        docId = _currentDocId,
                        title = pageTitle,
                        bodyHtml = body,
                        wide = App.Settings.WideMode,
                        needMath = App.VendorReady && _doc.HasMath,
                        needMermaid = App.VendorReady && _doc.HasMermaid,
                        needHighlight = App.VendorReady && _doc.HasHighlightedCodeBlock,
                        preserveScroll = preserve,
                        scrollY = preserve ? (int)Math.Round(_restoreY) : 0,
                        scrollRatio = preserve ? _restoreRatio : 0,
                        scrollSourceLine = preserve ? _restoreSourceLine : -1,
                        scrollSourceLineOffset = preserve ? _restoreSourceLineOffset : 0
                    });
                }
                else
                {
                    _shellReady = false;
                    _shellCustomCssKey = isReadMarkdown ? skinKey : null;

                    var pageOptions = BuildPageOptions(pageTitle, "https://" + _docHost);
                    pageOptions.DocId = _currentDocId;
                    pageOptions.Mode = _currentMode;
                    pageOptions.Editable = _currentMode == ModeSplit || _currentMode == ModeIr;
                    pageOptions.SourceText = pageOptions.Editable ? _currentText : null;
                    pageOptions.LazyVendorScripts = isReadMarkdown;
                    if (isReadMarkdown && _restorePending && _restoreRatio > 0.001)
                    {
                        pageOptions.InitialScrollRatio = _restoreRatio;
                        _restorePending = false;
                    }
                    StartupPerf.Mark("PageBuildStart");
                    var page = MarkdownRenderer.BuildPage(
                        new RenderedMarkdown { BodyHtml = body, Toc = _doc.Toc, Stats = _doc.Stats },
                        pageOptions);
                    StartupPerf.Mark("PageBuilt");
                    NavigateTo(page);
                }
            }
            catch (Exception ex)
            {
                Log.Error("渲染页面失败", ex);
                StatusRight.Text = "渲染失败：" + ex.Message;
            }

            if (!skipUiMetaRefresh)
            {
                UpdateWindowTitle();
                FillToc();
                UpdateStatus();
            }
            if (_doc != null && _doc.Error != null)
                StatusRight.Text = "文档结构过于复杂，已按纯文本显示";
        }

        /// <summary>
        /// 组一份整页 html 的选项。阅读器和导出共用 —— 差别只在 ContentOrigin / VendorBase：
        /// 导出给别人看的文件不能引用虚拟域里的第三方库（对方机器上没有），所以那两项要清掉。
        /// </summary>
        private PageOptions BuildPageOptions(string title, string contentOrigin, RenderedMarkdown doc = null)
        {
            RenderedMarkdown source = doc ?? _doc;
            bool vendor = App.VendorReady;
            string vendorBase = vendor ? "https://" + CacheHost + "/vendor/" : null;
            bool extAssets = App.AssetsReady;
            string assetsBase = extAssets ? "https://" + CacheHost + "/assets/" : null;

            return new PageOptions
            {
                Title = title,
                ThemeId = App.EffectiveMarkdownTheme.Id,
                FontSize = App.Settings.FontSize,
                FontBody = App.Settings.FontBody,
                FontCode = App.Settings.FontCode,
                FontHeading = App.Settings.FontHeading,
                ContentWidth = ContentWidthForHost,
                LineHeight = App.Settings.LineHeight,
                ParagraphSpacing = App.Settings.ParagraphSpacing,
                CjkAutoSpace = App.Settings.CjkAutoSpace,
                CodeLineNumbers = App.Settings.CodeLineNumbers,
                ContentOrigin = contentOrigin,
                BodyClass = App.Settings.WideMode ? "wide" : null,
                IncludeMath = vendor && source != null && source.HasMath,
                IncludeMermaid = vendor && source != null && source.HasMermaid,
                IncludeCodeHighlight = vendor && source != null && source.HasHighlightedCodeBlock,
                VendorBase = vendorBase,
                AssetsBase = assetsBase,
                AssetsVersion = extAssets ? Assets.AssetsVersion : null,
                CustomCss = CurrentSkinCss()
            };
        }

        /// <summary>EPUB 已经解析过就直接拼页面；没解析过说明是重渲染（切主题/改字号）。</summary>
        private void RenderEpubPage()
        {
            if (_epub == null || !_webReady) return;

            _shellReady = false;
            _shellCustomCssKey = null;
            _docSeq++;
            _currentDocId = _docSeq.ToString(CultureInfo.InvariantCulture);

            string hero = EpubReader.BuildHero(_epub);
            var epubDoc = new RenderedMarkdown { BodyHtml = hero + _epub.BodyHtml, Toc = _epub.Toc };
            var options = BuildPageOptions(
                string.IsNullOrWhiteSpace(_epub.Title)
                    ? Path.GetFileNameWithoutExtension(_currentPath)
                    : _epub.Title,
                "https://" + CacheHost,
                epubDoc);
            options.DocId = _currentDocId;

            options.ExtraOrigins = new List<string> { "https://" + _epubHost };
            options.BodyClass = App.Settings.WideMode ? "epub-body wide" : "epub-body";

            var page = MarkdownRenderer.BuildPage(epubDoc, options);

            try
            {
                NavigateTo(page);
            }
            catch (Exception ex)
            {
                Log.Error("渲染 EPUB 页面失败", ex);
                StatusRight.Text = "渲染失败：" + ex.Message;
            }

            _doc = new RenderedMarkdown { BodyHtml = hero + _epub.BodyHtml, Toc = _epub.Toc };
            FillToc();
            UpdateStatus();
        }

        private void NavigateTo(string page)
        {
            // 序号由 Render 统一往前推，host 与缓存文件名用同一个号，排错时好对。
            // 渲染缓存属于可重建临时文件，无需生成 .bak 副本；缓存清理改为后台周期执行，不阻塞首屏导航。
            string fileName = "view-" + _docSeq + ".html";
            StartupPerf.Mark("HtmlWriteStart");
            AtomicFile.WriteAllText(Path.Combine(App.CacheDir, fileName), page, keepBackup: false);
            StartupPerf.Mark("HtmlWritten");
            if (_docSeq % 10 == 0)
                _ = Task.Run(() => CacheStore.Trim(App.CacheDir, keep: 20));

            // 文件名的序号每次启动都从 1 开始，URL 会和上一次运行完全一样，
            // WebView2 有自己的磁盘缓存，可能直接把上次那篇的 html 拿回来，
            // 表现就是「打开 A 却显示上一次读的那篇」。带个唯一参数绕开缓存。
            // （本地文件，每次重新读的成本可以忽略；assets / vendor 静态资源 URL 固定，照旧走缓存与 V8 CodeCache）
            string stamp = DateTime.UtcNow.Ticks.ToString(CultureInfo.InvariantCulture);
            _pageHasAnnotations = false;
            _pageHasBacklinks = false;
            ArmFirstPaintFallback();
            StartupPerf.Mark("Navigate");
            _web.Navigate("https://" + CacheHost + "/" + fileName + "?v=" + stamp);
        }

        private void FillToc()
        {
            _collapsedTocIds.Clear();
            var rows = new List<TocRow>();
            if (_doc != null && _doc.Toc != null)
            {
                var items = _doc.Toc;
                for (int i = 0; i < items.Count; i++)
                {
                    var item = items[i];
                    bool hasChildren = i + 1 < items.Count && items[i + 1].Level > item.Level;
                    rows.Add(new TocRow
                    {
                        Text = item.Text,
                        Id = item.Id,
                        Level = item.Level,
                        FontSize = item.Level == 1 ? 13.5 : (item.Level == 2 ? 13 : 12.5),
                        Indent = new Thickness(Math.Min(4, Math.Max(0, item.Level - 1)) * 12, 0, 0, 0),
                        HasChildren = hasChildren,
                        IsCollapsed = false,
                        ExpandGlyph = "▾",
                        ExpandVisibility = hasChildren ? Visibility.Visible : Visibility.Hidden
                    });
                }
            }

            if (rows.Count == 0)
            {
                rows.Add(new TocRow
                {
                    Text = "本文没有标题",
                    Id = null,
                    Level = 1,
                    FontSize = 13,
                    Indent = new Thickness(0),
                    ExpandVisibility = Visibility.Collapsed
                });
            }

            _tocRows = rows;
            _tocView = rows;
            TocList.ItemsSource = null;
            TocList.IsHitTestVisible = _doc != null && _doc.Toc != null && _doc.Toc.Count > 0;

            // 换了一篇文档，上一轮的过滤条件不能留着 —— 否则目录看着像空的
            if (TocFilterBox != null && !string.IsNullOrEmpty(TocFilterBox.Text))
                TocFilterBox.Text = string.Empty;

            ApplyTocFilter();

            // EPUB 用「章节」、Markdown 用「大纲」，写在图标页签 Tooltip 上
            if (TabToc != null)
                TabToc.ToolTip = _currentKind == KindEpub ? "章节" : "大纲";

            // 刚打开文档时页面停在顶部，把第一项标成"当前章节"，
            // 否则目录里一片没有焦点，看不出读到哪了
            if (_tocRows.Count > 0)
            {
                _suppressToc = true;
                TocList.SelectedIndex = 0;
                _suppressToc = false;
            }
        }

        private void HighlightToc(string id)
        {
            if (string.IsNullOrEmpty(id)) return;

            var view = _tocView ?? _tocRows;
            for (int i = 0; i < view.Count; i++)
            {
                if (!string.Equals(view[i].Id, id, StringComparison.Ordinal)) continue;
                if (TocList.SelectedIndex == i) return;
                _suppressToc = true;
                TocList.SelectedIndex = i;
                TocList.ScrollIntoView(view[i]);
                _suppressToc = false;
                return;
            }
        }

        private void TocList_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_suppressToc) return;
            var row = TocList.SelectedItem as TocRow;
            if (row == null || string.IsNullOrEmpty(row.Id)) return;
            if (!_webReady) return;
            PostToPage("scrollTo", row.Id);
        }

        /// <summary>
        /// 单选 ListBox 里再点一次已选中项不会触发 SelectionChanged，
        /// 但用户就是想「回到当前章节」，这里补一次跳转。
        /// </summary>
        private void TocList_PreviewMouseLeftButtonUp(object sender, MouseButtonEventArgs e)
        {
            var row = TocList.SelectedItem as TocRow;
            if (row == null || string.IsNullOrEmpty(row.Id) || !_webReady) return;

            var container = ItemsControl.ContainerFromElement(TocList, e.OriginalSource as DependencyObject) as ListBoxItem;
            if (container == null) return;                             // 点在侧栏空白处
            if (!ReferenceEquals(container.DataContext, row)) return;   // 点到别的项，交给 SelectionChanged

            PostToPage("scrollTo", row.Id);
        }

        private void PostToPage(string kind, string payload)
        {
            if (_web == null || !_web.IsReady) return;
            try
            {
                string json = JsonSerializer.Serialize(
                    new PageMessage { kind = kind, payload = payload },
                    HostJsonContext.Default.PageMessage);
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("给页面发消息失败", ex);
            }
        }

        private void PostSwapDocToPage(SwapDocPayload payload)
        {
            if (_web == null || !_web.IsReady) return;
            try
            {
                string json = JsonSerializer.Serialize(
                    new SwapDocMessage { kind = "swapDoc", payload = payload },
                    HostJsonContext.Default.SwapDocMessage);
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("热切文档失败", ex);
            }
        }

        private void PostObjectToPage(string kind, object payload)
        {
            if (_web == null || !_web.IsReady) return;
            try
            {
                string json = JsonSerializer.Serialize(new ObjectMessage { kind = kind, payload = payload });
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("给页面发消息失败", ex);
            }
        }

        /// <summary>
        /// 交给页面的正文栏宽度：0 = 不限制（宽屏模式），其余就是设置里那个 640~1400 的值。
        /// 宽屏不改 MaxContentWidth —— 关掉宽屏还是回到用户原来调的宽度。
        /// </summary>
        private int ContentWidthForHost
        {
            get { return App.Settings.WideMode ? 0 : (int)App.Settings.MaxContentWidth; }
        }

        /// <summary>把正文栏宽度推给页面。宽屏 / 普通都走这里，页面只认一个数（0 = 铺满）。</summary>
        private void PostWidthToPage()
        {
            PostToPage("width", ContentWidthForHost.ToString(CultureInfo.InvariantCulture));
        }

        /// <summary>
        /// 把当前主题推给页面。只换 html 上的 data-theme，不重新渲染整页，
        /// 所以滚动位置不会跳回顶部，大文档切主题也是瞬间的事。
        /// </summary>
        private void PostThemeToPage()
        {
            if (!_webReady) return;
            try
            {
                MarkdownTheme theme = App.EffectiveMarkdownTheme;
                string json = JsonSerializer.Serialize(
                    new ThemeMessage
                    {
                        kind = "theme",
                        payload = new ThemePayload
                        {
                            id = theme.Id,
                            mode = theme.IsDark ? "dark" : "light"
                        }
                    },
                    HostJsonContext.Default.ThemeMessage);
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("推送主题失败", ex);
            }
        }

        private void PostRestoreToPage()
        {
            if (!_webReady) return;
            try
            {
                var payload = new ScrollPayload
                {
                    y = (int)Math.Round(_restoreY),
                    ratio = _restoreRatio,
                    sourceLine = _restoreSourceLine,
                    sourceLineOffset = _restoreSourceLineOffset
                };
                // payload 必须是对象：app.js 的 restore 分支直接读 data.y / data.ratio，
                // 走 PostToPage 那种「字符串 payload」会拿到 undefined，结果滚回顶部。
                string json = JsonSerializer.Serialize(
                    new RestoreMessage
                    {
                        kind = "restore",
                        payload = payload
                    },
                    HostJsonContext.Default.RestoreMessage);
                _web.PostJson(json);
            }
            catch (Exception ex)
            {
                Log.Error("还原阅读位置失败", ex);
            }
        }

        private sealed class ObjectMessage
        {
            public string kind { get; set; }
            public object payload { get; set; }
        }

        // ───────────────────────── 阅读位置 ─────────────────────────

        /// <summary>问页面现在滚到哪儿了。ExecuteScriptAsync 返回的是 JSON 字符串的 JSON。</summary>
        private async Task CaptureScrollAsync(bool markForRestore = true)
        {
            if (!_webReady) return;
            try
            {
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer ? window.__mdviewer.getScroll() : ''");
                if (string.IsNullOrEmpty(raw) || raw == "\"\"") return;

                string inner = JsonSerializer.Deserialize(raw, HostJsonContext.Default.String);
                if (string.IsNullOrWhiteSpace(inner)) return;

                using (var document = JsonDocument.Parse(inner))
                {
                    JsonElement element;
                    if (document.RootElement.TryGetProperty("y", out element)) _restoreY = element.GetDouble();
                    if (document.RootElement.TryGetProperty("ratio", out element)) _restoreRatio = element.GetDouble();
                    if (document.RootElement.TryGetProperty("sourceLine", out element) && element.TryGetInt32(out int sl))
                        _restoreSourceLine = sl;
                    else
                        _restoreSourceLine = -1;
                    if (document.RootElement.TryGetProperty("sourceLineOffset", out element) && element.TryGetDouble(out double slo))
                        _restoreSourceLineOffset = slo;
                    else
                        _restoreSourceLineOffset = 0;
                    if (markForRestore) _restorePending = true;
                }
            }
            catch (Exception ex)
            {
                Log.Error("读取滚动位置失败", ex);
            }
        }

        private void RestoreScrollIfPending()
        {
            if (!_restorePending) return;
            _restorePending = false;
            PostRestoreToPage();
            _liveRatio = _restoreRatio;
            UpdateProgressIndicator(_liveRatio);
            UpdateBreadcrumb();
        }

        /// <summary>把某个文档的阅读比例存进 settings（同步，不碰页面）。</summary>
        private void SaveScrollPosition(string path, double ratio, bool deferSave = false)
        {
            if (!App.Settings.RememberScroll || string.IsNullOrEmpty(path)) return;
            if (double.IsNaN(ratio) || double.IsInfinity(ratio) || ratio < 0) ratio = 0;
            if (ratio > 1) ratio = 1;

            if (App.Settings.History == null) App.Settings.History = new HistoryData();
            HistoryStore.RecordScroll(App.Settings.History, path, ratio);

            if (deferSave) App.SaveSettingsDeferred();
            else App.SaveSettings();
        }

        private bool TryRecallScroll(string path)
        {
            if (!App.Settings.RememberScroll || string.IsNullOrEmpty(path)) return false;
            double ratio;
            if (App.Settings.ScrollPositions == null) return false;
            if (!App.Settings.ScrollPositions.TryGetValue(path, out ratio)) return false;
            if (ratio <= 0.001) return false;
            // 回忆成功也算一次最近访问，刷新 LRU 顺序
            HistoryStore.TouchScroll(App.Settings.History, path);
            _restoreY = 0;
            _restoreRatio = ratio;
            _restoreSourceLine = -1;
            _restoreSourceLineOffset = 0;
            return true;
        }

        // ───────────────────────── 欢迎页 / 目录可见性 ─────────────────────────

        /// <summary>从欢迎页切回文档视图。WebView2 要在，才显示它；降级模式下留给纯文本面板。</summary>
        private void ShowDocumentView()
        {
            WelcomePanel.Visibility = Visibility.Collapsed;
            if (_webFailed)
            {
                // 降级模式：没有 WebView2，正文走纯文本面板
                HideLoadingSkeleton();
                UncloakWindow();
                FallbackPanel.Visibility = Visibility.Visible;
            }
            else if (!_busy && !IsLoadingSkeletonVisible)
            {
                View.Visibility = Visibility.Visible;
            }

            UpdateEditChrome();   // 新文档打开后，「保存 / 插入图片」等菜单项跟着刷新
        }

        private void ShowWelcome()
        {
            ++_openSeq;   // 作废还在 await 的加载，防止它回头又把旧文档渲染回来
            CancelBacklinks();
            Log.Info("回到欢迎页（标签已清空）");

            // WebView2 是原生窗口，WPF 的 WelcomePanel 盖不住它——只把面板设为 Visible，
            // 底下渲染过的旧文档会透出来。得真正把 View 隐藏，欢迎页才干净。
            HideLoadingSkeleton();
            UncloakWindow();
            View.Visibility = Visibility.Collapsed;
            FallbackPanel.Visibility = Visibility.Collapsed;
            EnsureWelcomePanel();
            WelcomePanel.Visibility = Visibility.Visible;
            TocList.ItemsSource = null;
            TocCount.Text = string.Empty;
            StatusPath.Text = "没有打开文件";
            StatusRight.Text = string.Empty;
            UpdateProgressIndicator(0);
            Title = "Markdown 阅读器";
            if (_shellReady && _web.IsReady) PostToPage("clearDoc", string.Empty);
            _pageHasAnnotations = false;
            _pageHasBacklinks = false;
            DocumentCache.Clear();
            UnmapCurrentHosts();
            ImageStore.CleanupDraft(_draftId);
            _session.ResetForWelcome();
            _sourceTimer.Stop();
            UpdateEditChrome();
            StopWatching();
            StopSpeak(true);        // 回到欢迎页就没正文可读了，别让声音继续
            UpdateWelcomeRecent();
            ApplyTocVisibility();
            HideImportBanner();
            HideExternalConflictBanner();
            HideZipArchiveBanner();
            UpdateBreadcrumb();
            UpdateNavButtons();
        }

        /// <summary>
        /// 目录栏该不该出现在界面上：用户勾了「目录」并且确实打开了文件（含新建草稿）。
        /// 欢迎页上空目录没有任何意义，只会把正文挤到右边。
        /// </summary>
        private void ApplyTocVisibility()
        {
            bool show = TocToggle.IsChecked == true && (!string.IsNullOrEmpty(_currentPath) || _session.IsUntitled);

            // MinWidth 也得跟着归零，否则列宽会被 140 的下限钳住，收起后还留一条灰边
            TocColumn.MinWidth = show ? 140 : 0;
            TocColumn.MaxWidth = show ? 420 : 0;

            TocPanel.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            if (TocSplitter != null) TocSplitter.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            TocColumn.Width = show ? new GridLength(Math.Min(420, Math.Max(140, App.Settings.TocWidth))) : new GridLength(0);
            PostSidebarStateToPage();
        }

        private void UpdateStatus()
        {
            if (string.IsNullOrEmpty(_currentPath) && !_session.IsUntitled) return;

            int headings = _doc != null && _doc.Toc != null ? _doc.Toc.Count : 0;
            StatusPath.Text = _session.IsUntitled ? "未命名文档（尚未保存）" : _currentPath;

            if (_currentKind == KindEpub)
            {
                string author = _epub != null && !string.IsNullOrWhiteSpace(_epub.Author) ? _epub.Author + " · " : string.Empty;
                var stats = ReadingStats.Analyze(_currentText);
                StatusRight.Text = string.Format("{0}{1} 章 · {2}",
                    author, _epub == null ? 0 : _epub.ChapterCount, stats.Summary);
            }
            else
            {
                // 标题数量已在大纲页签展示，状态栏只保留精简字数与阅读时长，减少冗余
                var stats = _doc != null && _doc.Stats != null ? _doc.Stats : ReadingStats.Analyze(_currentText);
                StatusRight.Text = stats.Summary;
            }
            UpdateProgressIndicator(_liveRatio);
            UpdateBreadcrumb();
        }

        private static int CountChinese(string text)
        {
            if (string.IsNullOrEmpty(text)) return 0;
            int count = 0;
            foreach (char ch in text)
            {
                if (ch >= 0x4E00 && ch <= 0x9FFF) count++;
            }
            return count;
        }

        /// <summary>
        /// 窗口变窄时先收起标题组，避免文件名、菜单、窗口按钮互相压字。
        /// 状态栏里的统计文字和图标全部保留 —— 宁可让路径截断，也不隐藏功能。
        /// </summary>
        private void StatusBar_SizeChanged(object sender, SizeChangedEventArgs e)
        {
            UpdateResponsiveChrome();
        }

        private void UpdateResponsiveChrome()
        {
            if (TitleGroup != null)
            {
                bool compact = App.Settings != null && App.Settings.CompactTitleBar;
                bool hasTabs = _tabs.Count > 0 || _session.IsUntitled;
                bool showTitle = !(compact && hasTabs) && ActualWidth >= (compact ? 640 : 1020);
                TitleGroup.Visibility = showTitle ? Visibility.Visible : Visibility.Collapsed;
                if (showTitle && TitleText != null)
                    TitleText.MaxWidth = Math.Max(140, Math.Min(420, ActualWidth - 640));
            }
        }

        // ───────────────────────── 外观同步 ─────────────────────────

        /// <summary>主题、字号、目录、关联状态这些界面元素，跟着设置刷新。</summary>
        private void UpdateChrome()
        {
            ApplyViewBackground();

            // 宽屏是个开关，勾上时提示里说清楚「再点一下回到多少 px」
            WideToggle.IsChecked = App.Settings.WideMode;
            WideToggle.ToolTip = App.Settings.WideMode
                ? "宽屏已开：正文铺满窗口、目录已收起。再点一下回到 "
                  + ((int)App.Settings.MaxContentWidth).ToString(CultureInfo.InvariantCulture) + " px (Ctrl+Shift+W)"
                : "宽屏：正文铺满窗口并收起目录，多列表格改成左右滚动 (Ctrl+Shift+W)";

            if (TocMenuItem != null) TocMenuItem.IsChecked = TocToggle.IsChecked == true;
            if (WideMenuItem != null) WideMenuItem.IsChecked = App.Settings.WideMode;
            if (CompactTitleBarMenuItem != null) CompactTitleBarMenuItem.IsChecked = App.Settings.CompactTitleBar;
            if (MiniTocMenuItem != null) MiniTocMenuItem.IsChecked = App.Settings.MiniTocEnabled;
            if (BreadcrumbMenuItem != null) BreadcrumbMenuItem.IsChecked = App.Settings.ShowBreadcrumb;
            if (QuietStatusBarMenuItem != null) QuietStatusBarMenuItem.IsChecked = App.Settings.QuietStatusBar;
            ApplyCompactTitleBarLayout();
            ApplyTocVisibility();
            UpdateBreadcrumb();
            UpdateQuietStatusBar();
            UpdateNavButtons();
            UpdateWatchHint();
            UpdateResponsiveChrome();

            // 「Aa 外观浮层」在打开时也会主动调用 RefreshThemeMenu()，
            // 启动阶段与未展开时不必提前创建主题色块列表。
            bool popupOpen = AppearancePopup != null && AppearancePopup.IsOpen;
            if (popupOpen) RefreshThemeMenu();
        }

        /// <summary>按需刷新「工具 → 关联 .md 文件」文案，避免启动阶段同步读注册表。</summary>
        private void RefreshAssocMenuItem()
        {
            if (AssocMenuItem == null) return;
            bool associated = FileAssoc.IsAssociated(Environment.ProcessPath ?? string.Empty);
            AssocMenuItem.Header = associated ? "取消关联 .md" : "关联 .md 文件";
        }

        /// <summary>重建主题面板与「Aa 阅读外观」面板：浅色一组、深色一组，当前那套打勾。</summary>
        private void RefreshThemeMenu()
        {
            string current = App.EffectiveMarkdownTheme.Id;
            var lights = BuildThemeRows(false, current);
            var darks = BuildThemeRows(true, current);

            if (ApThemeListLight != null) ApThemeListLight.ItemsSource = lights;
            if (ApThemeListDark != null) ApThemeListDark.ItemsSource = darks;
        }

        private static List<ThemeRow> BuildThemeRows(bool dark, string currentId)
        {
            var rows = new List<ThemeRow>();
            foreach (MarkdownTheme theme in MarkdownThemes.OfMode(dark))
            {
                rows.Add(new ThemeRow
                {
                    Id = theme.Id,
                    Name = theme.Name,
                    Note = theme.Note,
                    SwatchBg = Swatch(theme.SwatchBg),
                    SwatchFg = Swatch(theme.SwatchFg),
                    CheckVisibility = string.Equals(theme.Id, currentId, StringComparison.OrdinalIgnoreCase)
                        ? Visibility.Visible
                        : Visibility.Collapsed
                });
            }
            return rows;
        }

        private static Brush Swatch(string hex)
        {
            try
            {
                object parsed = ColorConverter.ConvertFromString(hex ?? string.Empty);
                if (parsed is Color color)
                {
                    var brush = new SolidColorBrush(color);
                    brush.Freeze();
                    return brush;
                }
            }
            catch (Exception)
            {
                // 颜色写坏了就画个空的，不能让主题面板把程序拖崩
            }
            return Brushes.Transparent;
        }

        /// <summary>
        /// Windows 切了浅色 / 深色（且用户选的是「跟随系统」）。只换配色，不重渲染。
        /// </summary>
        public void ApplySystemThemeChange()
        {
            RefreshThemeEverywhere();
        }

        private void UpdateNavButtons()
        {
            if (BackMenuItem != null) BackMenuItem.IsEnabled = _historyIndex > 0;
            if (ForwardMenuItem != null)
                ForwardMenuItem.IsEnabled = _historyIndex >= 0 && _historyIndex < _history.Count - 1;
        }

        /// <summary>
        /// 把窗口当前的样子存成 PNG。给 <c>--snapshot</c> 自检用。
        /// 注意：WebView2 是原生子窗口，不走 WPF 渲染管线，正文区域会截成空白；
        /// 正文用 <see cref="SnapshotPageAsync"/> 单独截。
        /// </summary>
        public void SnapshotTo(string path)
        {
            WindowSnapshot.Capture(this, path);
            Log.Info("界面截图已保存：" + path);
        }

        /// <summary>
        /// 自检用：按标题展开顶层菜单（如「视图」），让 --snapshot 能把下拉面板一起拍下来。
        /// 只给 MDVIEWER_MENU_DEMO 钩子调用，不影响正常使用。
        /// </summary>
        public void OpenMenuForSnapshot(string header)
        {
            if (MainMenu == null || string.IsNullOrWhiteSpace(header)) return;
            foreach (object item in MainMenu.Items)
            {
                var menuItem = item as System.Windows.Controls.MenuItem;
                if (menuItem == null) continue;
                if (!string.Equals(menuItem.Header as string, header, StringComparison.Ordinal)) continue;
                menuItem.IsSubmenuOpen = true;
                return;
            }
        }

        /// <summary>
        /// 自检用：切到指定编辑模式（read / split / ir），让 --snapshot 能拍到编辑态。
        /// 只给 MDVIEWER_MODE_DEMO 钩子调用，不影响正常使用。
        /// </summary>
        public Task SwitchModeForSnapshot(string mode)
        {
            if (string.IsNullOrWhiteSpace(mode)) return Task.CompletedTask;
            return SwitchModeAsync(mode);
        }

        /// <summary>用 WebView2 自己截正文区域（WPF 截不到原生子窗口）。</summary>
        public async Task<bool> SnapshotPageAsync(string path)
        {
            if (!_webReady || _web.Core == null) return false;
            try
            {
                string dir = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir)) Directory.CreateDirectory(dir);

                using (var stream = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    await _web.Core.CapturePreviewAsync(
                        CoreWebView2CapturePreviewImageFormat.Png, stream);
                }
                Log.Info("正文截图已保存：" + path);
                return true;
            }
            catch (Exception ex)
            {
                Log.Error("截取正文失败", ex);
                return false;
            }
        }

        private async Task SaveAndCloseAsync()
        {
            bool saved = await SaveAsync(false);
            if (!saved) return;
            _closingAfterSave = true;
            Close();
        }

        /// <summary>
        /// 关窗口。这里刻意是同步的：0.5.x 用 `async void` + await ExecuteScriptAsync，
        /// Closing 不会等续体，位置保存 / 停监听 / 停朗读都不保证执行。
        /// 现在改用页面定期回报的 _liveRatio，同步落盘即可。
        /// </summary>
        private void Window_Closing(object sender, CancelEventArgs e)
        {
            try
            {
                if (_editDirty && !_closingAfterSave)
                {
                    string docName = _session.IsUntitled
                        ? "未命名文档"
                        : (string.IsNullOrEmpty(_currentPath) ? "当前文档" : Path.GetFileName(_currentPath));
                    var answer = AppDialog.ConfirmSave(
                        this,
                        "关闭前保存更改？",
                        "「" + docName + "」还有未保存的改动。如果直接关闭，这些修改将会丢失。",
                        saveText: "保存并关闭",
                        discardText: "不保存",
                        cancelText: "取消");
                    if (answer == AppDialogResult.Cancel)
                    {
                        e.Cancel = true;
                        return;
                    }
                    if (answer == AppDialogResult.Primary)
                    {
                        e.Cancel = true;
                        _ = SaveAndCloseAsync();
                        return;
                    }
                }

                SaveWindowPlacement();

                // 专注模式下不要用临时收起的状态覆盖用户原本保存的目录偏好
                if (!IsZenMode)
                {
                    if (TocPanel.Visibility == Visibility.Visible && TocColumn.ActualWidth > 0)
                        App.Settings.TocWidth = Math.Min(420, Math.Max(140, TocColumn.ActualWidth));
                    App.Settings.TocVisible = TocToggle.IsChecked == true;
                }

                if (!string.IsNullOrEmpty(_currentPath))
                    SaveScrollPosition(_currentPath, _liveRatio);
                if (!_session.IsUntitled && !string.IsNullOrEmpty(_currentPath))
                    SetTabMode(_currentPath, _currentMode, deferSave: true);

                ImageStore.CleanupDraft(_draftId);   // 草稿别无限堆在临时目录里
                ImageStore.CleanupOldDrafts();

                CancelBacklinks();
                CancelFolderSearch();
                StopFolderWatcher();
                if (_workspaceIndexCts != null)
                {
                    try { _workspaceIndexCts.Cancel(); } catch (Exception) { }
                    try { _workspaceIndexCts.Dispose(); } catch (Exception) { }
                    _workspaceIndexCts = null;
                }
                _reloadTimer.Stop();
                if (_conflictCheckTimer != null) _conflictCheckTimer.Stop();
                _reloadHintTimer.Stop();
                _findTimer.Stop();
                _sourceTimer.Stop();
                _recoverySaveTimer.Stop();
                if (_autoDimTimer != null) _autoDimTimer.Stop();
                if (_toastTimer != null) _toastTimer.Stop();
                if (_appearanceSaveTimer != null) _appearanceSaveTimer.Stop();
                if (_firstPaintFallbackTimer != null) _firstPaintFallbackTimer.Stop();
                HideToast();

                WebViewKeyboardHook.Uninstall();
                try { _globalHotkey?.Dispose(); } catch (Exception) { }
                try { _workspaceIndex?.Dispose(); } catch (Exception) { }
                UnhookWindowMessages();
                UnmapCurrentHosts();
                StopWatching();
                StopSpeak(true);        // 关窗口就得断掉，不然进程退了语音引擎还在读
                try { _web.Dispose(); } catch (Exception ex) { Log.Error("释放 WebView2 失败", ex); }
                App.SaveSettings();
            }
            catch (Exception ex)
            {
                Log.Error("关窗时保存状态失败", ex);
            }
        }

        /// <summary>恢复上次的窗口位置与最大化状态；位置不在任何屏幕上、或已经超出屏幕时回落到居中。</summary>
        private void RestoreWindowPlacement()
        {
            try
            {
                AppSettings settings = App.Settings;
                double width = Math.Max(780, settings.WindowWidth);
                double height = Math.Max(460, settings.WindowHeight);

                double screenLeft = SystemParameters.VirtualScreenLeft;
                double screenTop = SystemParameters.VirtualScreenTop;
                double screenRight = screenLeft + SystemParameters.VirtualScreenWidth;
                double screenBottom = screenTop + SystemParameters.VirtualScreenHeight;

                Rect work = SystemParameters.WorkArea;
                // 支持主屏左侧 / 上方的副屏负坐标，同时排除未设置(-1,-1)与最小化(-32000)哨兵值
                bool hasSaved = !(settings.WindowLeft == -1 && settings.WindowTop == -1)
                    && settings.WindowLeft > -29000
                    && settings.WindowTop > -29000;

                // 只有整扇窗都在虚拟屏幕里才沿用旧位置。分辨率/显示器变了以后，
                // 旧坐标可能让窗口大半跑到屏幕外（标题栏都摸不到），这时直接居中。
                bool fits = hasSaved
                    && settings.WindowLeft >= screenLeft
                    && settings.WindowTop >= screenTop
                    && settings.WindowLeft + width <= screenRight
                    && settings.WindowTop + height <= screenBottom;

                if (fits)
                {
                    WindowStartupLocation = WindowStartupLocation.Manual;
                    Left = settings.WindowLeft;
                    Top = settings.WindowTop;
                    Width = width;
                    Height = height;
                }
                else if (hasSaved)
                {
                    // 尺寸也顺便收进工作区，任务栏和小屏幕都不会把窗口边缘吃掉
                    width = Math.Min(width, Math.Max(780, work.Width - 40));
                    height = Math.Min(height, Math.Max(460, work.Height - 40));
                    WindowStartupLocation = WindowStartupLocation.Manual;
                    Left = work.Left + Math.Max(0, (work.Width - width) / 2);
                    Top = work.Top + Math.Max(0, (work.Height - height) / 2);
                    Width = width;
                    Height = height;

                    // 把修正后的位置写回内存，本次退出时一起落盘
                    settings.WindowLeft = Left;
                    settings.WindowTop = Top;
                    settings.WindowWidth = Width;
                    settings.WindowHeight = Height;
                }
                else
                {
                    Width = Math.Min(width, Math.Max(780, work.Width - 40));
                    Height = Math.Min(height, Math.Max(460, work.Height - 40));
                }

                if (settings.WindowMaximized) WindowState = WindowState.Maximized;
            }
            catch (Exception ex)
            {
                Log.Error("恢复窗口位置失败", ex);
            }
        }

        /// <summary>把当前窗口尺寸/位置/最大化状态写进设置（不落盘，SaveSettings 由调用方决定）。</summary>
        private void SaveWindowPlacement()
        {
            if (WindowState == WindowState.Maximized || WindowState == WindowState.Minimized)
            {
                App.Settings.WindowMaximized = WindowState == WindowState.Maximized;
                Rect restore = RestoreBounds;
                if (!restore.IsEmpty && restore.Width > 0 && restore.Height > 0 && restore.Left > -29000 && restore.Top > -29000)
                {
                    App.Settings.WindowLeft = restore.Left;
                    App.Settings.WindowTop = restore.Top;
                    App.Settings.WindowWidth = restore.Width;
                    App.Settings.WindowHeight = restore.Height;
                }
                return;
            }

            App.Settings.WindowMaximized = false;
            App.Settings.WindowLeft = Left;
            App.Settings.WindowTop = Top;
            App.Settings.WindowWidth = Width;
            App.Settings.WindowHeight = Height;
        }

        /// <summary>设置里清了历史：标签栏、欢迎页最近列表一起清掉（当前打开的文档不关）。</summary>
        public void ApplyHistoryCleared()
        {
            _tabs.Clear();
            PersistTabs();
            RefreshTabBar();
            _liveRatio = 0;
            UpdateWelcomeRecent();
            StatusRight.Text = "已清除历史记录";
        }
        /// <summary>设置里改了「默认显示目录」时，把开关同步到工具栏。</summary>
        public void SyncTocVisibility(bool visible)
        {
            TocToggle.IsChecked = visible;
            UpdateChrome();
        }

        private void TocSplitter_DragCompleted(object sender, DragCompletedEventArgs e)
        {
            if (TocPanel.Visibility != Visibility.Visible || TocColumn.ActualWidth <= 0) return;
            App.Settings.TocWidth = Math.Min(420, Math.Max(140, TocColumn.ActualWidth));
            App.SaveSettings();
        }
    }
}