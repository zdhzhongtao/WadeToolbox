using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using Xunit;

namespace MdViewer.UiTests
{
    public class ResourceDictionaryTests
    {
        [Fact]
        public void 主窗口与Styles资源能在STA线程加载()
        {
            Exception failure = null;
            bool loaded = false;
            bool findReplaceWorks = false;
            bool pinnedSortWorks = false;
            bool hasPrimary = false;
            bool hasStatusIcon = false;
            bool hasThemedControls = false;
            bool multilineContentFills = false;
            bool singlelineContentCentered = false;
            bool noteDialogTopAligned = false;
            bool dataDirIsolated = false;
            bool noUserDataWrites = false;
            bool fieldBoolTouchTabKeepsCurrent = false;
            bool fieldBoolNarrowFindFits = false;
            bool tabModesPersistAndRender = false;

            // 隔离数据目录：UI 测试会创建真实的 App / MainWindow，关窗时会走 Window_Closing → SaveSettings。
            // 不隔离的话默认数据目录指向 %APPDATA%\MdViewer，一次测试就能把用户的设置和历史清空。
            string dataDir = Path.Combine(Path.GetTempPath(), "mdviewer-uitest-" + Guid.NewGuid().ToString("N"));
            string previousDataDir = Environment.GetEnvironmentVariable("MDVIEWER_DATA_DIR");
            Environment.SetEnvironmentVariable("MDVIEWER_DATA_DIR", dataDir);

            var thread = new Thread(() =>
            {
                try
                {
                    // 只创建一个 App：WPF 一个进程只能有一个 Application。
                    var app = new MdViewer.App();
                    app.InitializeComponent();
                    MdViewer.App.EnsureLazyStyles();

                    dataDirIsolated = string.Equals(
                        Path.GetFullPath(MdViewer.App.DataDir),
                        Path.GetFullPath(dataDir),
                        StringComparison.OrdinalIgnoreCase);

                    hasPrimary = app.TryFindResource("PrimaryButton") != null
                        && app.TryFindResource("DangerButton") != null
                        && app.TryFindResource("DangerGhostButton") != null;
                    hasStatusIcon = app.TryFindResource("StatusIconToggle") != null
                        && app.TryFindResource("FlatIconButton") != null
                        && app.TryFindResource("SearchTextBox") != null
                        && app.TryFindResource("StatusLinkButton") != null;
                    hasThemedControls = app.TryFindResource(typeof(System.Windows.Controls.ComboBox)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.ComboBoxItem)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.CheckBox)) != null
                        && app.TryFindResource(typeof(System.Windows.Controls.RadioButton)) != null;

                    var window = new MdViewer.MainWindow(null);

                    Func<string, object> ensure = (name) => typeof(MdViewer.MainWindow)
                        .GetMethod(name, BindingFlags.NonPublic | BindingFlags.Instance).Invoke(window, null);
                    Func<string, object> field = (name) => typeof(MdViewer.MainWindow)
                        .GetField(name, BindingFlags.NonPublic | BindingFlags.Instance).GetValue(window);
                    ensure("EnsureMainMenuBuilt");
                    ensure("EnsureFindBar");
                    ensure("EnsureFolderPanel");
                    ensure("EnsureNotesPanel");
                    ensure("EnsureFallbackPanel");
                    ensure("EnsurePalettePopup");

                    // 冷启动骨架屏必须横向自适应铺满，不设 MaxWidth 限制
                    var skeleton = window.FindName("LoadingSkeleton") as System.Windows.Controls.Grid;
                    bool skeletonFullWidth = skeleton != null
                        && double.IsPositiveInfinity(skeleton.MaxWidth)
                        && skeleton.HorizontalAlignment == System.Windows.HorizontalAlignment.Stretch;

                    // 多行输入框（批注弹窗、纯文本降级页）的内容区必须撑满整个框，不能沿用单行输入框的垂直居中
                    var multiBox = field("PlainText") as System.Windows.Controls.TextBox;
                    if (multiBox != null) multiBox.ApplyTemplate();
                    var multiHost = multiBox?.Template?.FindName("PART_ContentHost", multiBox)
                        as System.Windows.Controls.ScrollViewer;
                    multilineContentFills = multiHost != null
                        && multiHost.VerticalAlignment == System.Windows.VerticalAlignment.Stretch;

                    var singleBox = new System.Windows.Controls.TextBox();
                    var probe = new System.Windows.Window { Content = singleBox };
                    singleBox.ApplyTemplate();
                    var singleHost = singleBox.Template?.FindName("PART_ContentHost", singleBox)
                        as System.Windows.Controls.ScrollViewer;
                    singlelineContentCentered = singleHost != null
                        && singleHost.VerticalAlignment == System.Windows.VerticalAlignment.Center;

                    // 批注弹窗：光看模板里 ScrollViewer 的 VerticalAlignment 不够 —— TextBoxView 还会按
                    // VerticalContentAlignment 在内容区里上下居中排文字，这里直接验光标在第 0 个字符处的实际位置
                    var noteDialog = new MdViewer.NoteDialog("测试引用")
                    {
                        WindowStartupLocation = System.Windows.WindowStartupLocation.Manual,
                        Left = -2000,
                        Top = -2000,
                        ShowActivated = false
                    };
                    noteDialog.Show();
                    noteDialog.UpdateLayout();
                    var noteBox = (System.Windows.Controls.TextBox)typeof(MdViewer.NoteDialog)
                        .GetField("_box", BindingFlags.NonPublic | BindingFlags.Instance)
                        .GetValue(noteDialog);
                    noteBox.ApplyTemplate();
                    noteBox.UpdateLayout();
                    var caret = noteBox.GetRectFromCharacterIndex(0);
                    noteDialogTopAligned = noteBox.ActualHeight > 80
                        && noteBox.VerticalContentAlignment == System.Windows.VerticalAlignment.Top
                        && caret.Top < 24;
                    noteDialog.Close();

                    loaded = window.FindName("StatusPath") != null
                        && window.FindName("TocToggle") != null
                        && window.FindName("SaveButton") != null
                        && window.FindName("DiscardButton") != null
                        && window.FindName("ModeStatusButton") != null
                        && field("FolderSearchBox") != null
                        && field("FolderSearchList") != null
                        && field("FolderModeBar") != null
                        && field("FolderModeTree") != null
                        && field("FolderModeTags") != null
                        && field("FolderModeTasks") != null
                        && field("FolderTagsView") != null
                        && field("FolderTasksView") != null
                        && skeletonFullWidth
                        && field("PaletteScopeAll") != null
                        && field("PaletteScopeNotebook") != null
                        && field("PaletteContentToggle") != null
                        && field("PaletteCaseToggle") != null
                        && field("PaletteRegexToggle") != null
                        && field("PaletteFuzzyToggle") != null
                        && window.FindName("WindowOuterBorder") != null
                        && field("InsertTocMenuItem") != null
                        && field("FocusReadingMenuItem") != null
                        && window.FindName("ThemeQuickButton") != null
                        && window.FindName("SpeakStatusButton") != null
                        && field("FindReplaceRow") != null
                        && field("ReplaceBox") != null
                        && field("AutoScrollOffMenuItem") != null
                        && field("AutoScroll1MenuItem") != null
                        && field("AutoScroll2MenuItem") != null
                        && field("AutoScroll3MenuItem") != null
                        && field("CompactTitleBarMenuItem") != null
                        && field("MiniTocMenuItem") != null
                        && field("BreadcrumbMenuItem") != null
                        && field("QuietStatusBarMenuItem") != null
                        && window.FindName("CompactMenuButton") != null
                        && window.FindName("CompactTabHost") != null
                        && window.FindName("ToolbarBottomDivider") != null
                        && window.FindName("BreadcrumbBar") != null
                        && window.FindName("ImportBanner") != null
                        && window.FindName("ExternalConflictBanner") != null
                        && window.FindName("StatusIconsPanel") != null
                        && field("TemplateMenu") is System.Windows.Controls.MenuItem templateMenu
                        && templateMenu.Items.Count >= 5;

                    var settingsWin = new MdViewer.SettingsWindow();
                    loaded = loaded
                        && settingsWin.FindName("CompactTitleBarBox") != null
                        && settingsWin.FindName("MiniTocBox") != null
                        && settingsWin.FindName("ShowBreadcrumbBox") != null
                        && settingsWin.FindName("QuietStatusBarBox") != null
                        && settingsWin.FindName("SmartHtmlPasteBox") != null
                        && settingsWin.FindName("RecycleUnusedAssetsBox") != null
                        && settingsWin.FindName("EditInlinePreviewBox") != null
                        && settingsWin.FindName("MarkItDownPathBox") != null
                        && settingsWin.FindName("ClearSnapshotsButton") != null
                        && settingsWin.FindName("NavShortcuts") != null
                        && settingsWin.FindName("PageShortcuts") != null;
                    settingsWin.Close();

                    // 本地时光机列表弹窗 / 导出长图版式弹窗 / 工作区变更与快照弹窗：构造阶段就要能解析主题资源且不抛异常
                    var historyDlg = new MdViewer.HistoryDialog(null, "a.md",
                        new System.Collections.Generic.List<MdViewer.Core.SnapshotEntry>());
                    var pngDlg = new MdViewer.PngExportDialog(null);
                    var changesDlg = new MdViewer.ChangesDialog(null, dataDir, null);
                    loaded = loaded && historyDlg != null && pngDlg != null && changesDlg != null;

                    MethodInfo showFind = typeof(MdViewer.MainWindow).GetMethod(
                        "ShowFindBar", BindingFlags.NonPublic | BindingFlags.Instance);
                    var replaceRow = field("FindReplaceRow") as System.Windows.FrameworkElement;
                    showFind.Invoke(window, new object[] { true });
                    findReplaceWorks = replaceRow != null
                        && replaceRow.Visibility == System.Windows.Visibility.Visible;
                    showFind.Invoke(window, new object[] { false });
                    findReplaceWorks = findReplaceWorks
                        && replaceRow.Visibility == System.Windows.Visibility.Collapsed;

                    var tabsField = typeof(MdViewer.MainWindow).GetField(
                        "_tabs", BindingFlags.NonPublic | BindingFlags.Instance);
                    var tabs = (System.Collections.Generic.List<MdViewer.TabEntry>)tabsField.GetValue(window);
                    tabs.Clear();
                    tabs.Add(new MdViewer.TabEntry { Path = @"C:\t\a.md", Title = "a", IsPinned = false });
                    tabs.Add(new MdViewer.TabEntry { Path = @"C:\t\b.md", Title = "b", IsPinned = true });
                    var sort = typeof(MdViewer.MainWindow).GetMethod(
                        "SortPinnedFirst", BindingFlags.NonPublic | BindingFlags.Instance);
                    sort.Invoke(window, null);
                    pinnedSortWorks = tabs.Count == 2 && tabs[0].IsPinned && !tabs[1].IsPinned;
                    tabs.Clear();

                    // N3：连续开 25 篇文档时当前活动标签不被淘汰
                    typeof(MdViewer.MainWindow).GetProperty("_currentPath", BindingFlags.NonPublic | BindingFlags.Instance)
                        .SetValue(window, @"C:\t\current.md");
                    var touchTab = typeof(MdViewer.MainWindow).GetMethod("TouchTab", BindingFlags.NonPublic | BindingFlags.Instance);
                    touchTab.Invoke(window, new object[] { @"C:\t\current.md", false, false });
                    for (int i = 0; i < 25; i++)
                        touchTab.Invoke(window, new object[] { @"C:\t\other" + i + ".md", false, false });
                    bool touchTabKeepsCurrent = tabs.Count >= 20 && tabs.Any(t => t.Path == @"C:\t\current.md");
                    tabs.Clear();
                    fieldBoolTouchTabKeepsCurrent = touchTabKeepsCurrent;

                    // 每标签模式持久化、TouchTab 保留既有模式、经典/紧凑两种标题栏下重建曲线标签栏
                    var setTabMode = typeof(MdViewer.MainWindow).GetMethod("SetTabMode", BindingFlags.NonPublic | BindingFlags.Instance);
                    var getTabMode = typeof(MdViewer.MainWindow).GetMethod("GetTabMode", BindingFlags.NonPublic | BindingFlags.Instance);
                    var persistTabs = typeof(MdViewer.MainWindow).GetMethod("PersistTabs", BindingFlags.NonPublic | BindingFlags.Instance);
                    var restoreTabs = typeof(MdViewer.MainWindow).GetMethod("RestoreTabsOnStartup", BindingFlags.NonPublic | BindingFlags.Instance);
                    var refreshTabBar = typeof(MdViewer.MainWindow).GetMethod("RefreshTabBar", BindingFlags.NonPublic | BindingFlags.Instance);

                    string tabA = @"C:\t\alpha.md";
                    string tabB = @"C:\t\beta.md";
                    string tabC = @"C:\t\gamma.md";
                    typeof(MdViewer.MainWindow).GetProperty("_currentPath", BindingFlags.NonPublic | BindingFlags.Instance)
                        .SetValue(window, tabA);
                    touchTab.Invoke(window, new object[] { tabA, false, true });
                    touchTab.Invoke(window, new object[] { tabB, false, true });
                    touchTab.Invoke(window, new object[] { tabC, false, true });
                    setTabMode.Invoke(window, new object[] { tabA, "split", true });
                    setTabMode.Invoke(window, new object[] { tabB, "read", true });
                    setTabMode.Invoke(window, new object[] { tabC, "ir", true });

                    // TouchTab 再次命中已打开标签时不得把既有模式冲掉
                    touchTab.Invoke(window, new object[] { tabA, false, true });
                    string modeAfterTouch = (string)getTabMode.Invoke(window, new object[] { tabA });

                    bool prevCompact = MdViewer.App.Settings.CompactTitleBar;
                    MdViewer.App.Settings.CompactTitleBar = false;
                    refreshTabBar.Invoke(window, null);
                    MdViewer.App.Settings.CompactTitleBar = true;
                    refreshTabBar.Invoke(window, null);
                    MdViewer.App.Settings.CompactTitleBar = prevCompact;

                    persistTabs.Invoke(window, new object[] { true });
                    tabs.Clear();
                    restoreTabs.Invoke(window, new object[] { true });

                    tabModesPersistAndRender = modeAfterTouch == "split"
                        && (string)getTabMode.Invoke(window, new object[] { tabA }) == "split"
                        && (string)getTabMode.Invoke(window, new object[] { tabB }) == "read"
                        && (string)getTabMode.Invoke(window, new object[] { tabC }) == "ir";
                    tabs.Clear();
                    MdViewer.App.Settings.OpenTabs.Clear();
                    MdViewer.App.Settings.TabModes.Clear();

                    // N8：窄宽度下替换行自适应，「替换」「全部替换」按钮完整落在容器内
                    showFind.Invoke(window, new object[] { true });
                    var replaceRowPanel = field("FindReplaceRow") as System.Windows.Controls.DockPanel;
                    if (replaceRowPanel != null)
                    {
                        var btnAll = replaceRowPanel.Children.OfType<System.Windows.Controls.Button>()
                            .FirstOrDefault(b => (b.Content as string) == "全部替换");
                        var repBox = field("ReplaceBox") as System.Windows.Controls.TextBox;
                        replaceRowPanel.Measure(new System.Windows.Size(340, 400));
                        replaceRowPanel.Arrange(new System.Windows.Rect(0, 0, 340, replaceRowPanel.DesiredSize.Height));
                        fieldBoolNarrowFindFits = btnAll != null && repBox != null
                            && btnAll.ActualWidth > 0
                            && btnAll.TransformToVisual(replaceRowPanel)
                                .TransformBounds(new System.Windows.Rect(0, 0, btnAll.ActualWidth, btnAll.ActualHeight)).Right <= 340.5
                            && repBox.ActualWidth < 280 && repBox.ActualWidth > 0;
                    }
                    showFind.Invoke(window, new object[] { false });

                    window.Close();
                    app.Shutdown();

                    // 测试进程不是主实例：关窗不应把默认设置 / 空历史写盘
                    noUserDataWrites = !File.Exists(Path.Combine(dataDir, "settings.json"))
                        && !File.Exists(Path.Combine(dataDir, "history.json"));
                }
                catch (Exception ex)
                {
                    failure = ex;
                }
            });

            thread.SetApartmentState(ApartmentState.STA);
            thread.Start();
            bool finished = thread.Join(TimeSpan.FromSeconds(30));
            Environment.SetEnvironmentVariable("MDVIEWER_DATA_DIR", previousDataDir);
            try
            {
                if (Directory.Exists(dataDir)) Directory.Delete(dataDir, true);
            }
            catch (Exception) { }

            Assert.True(finished, "MainWindow XAML 实例化超时");
            if (failure != null) throw new Xunit.Sdk.XunitException("MainWindow XAML 加载失败：" + failure);
            Assert.True(dataDirIsolated, "UI 测试数据目录必须隔离到临时目录，不能指向真实 %APPDATA%");
            Assert.True(noUserDataWrites, "测试关闭窗口时不应把设置 / 历史写盘");
            Assert.True(hasPrimary, "缺少 PrimaryButton 样式");
            Assert.True(hasStatusIcon, "缺少 StatusIconToggle 样式");
            Assert.True(hasThemedControls, "缺少深色/浅色 ComboBox/CheckBox/RadioButton 样式");
            Assert.True(multilineContentFills, "多行输入框内容区没有撑满（仍会垂直居中）");
            Assert.True(singlelineContentCentered, "单行输入框内容区应保持垂直居中");
            Assert.True(noteDialogTopAligned, "批注弹窗输入框的光标没有从第一行顶部开始");
            Assert.True(loaded, "MainWindow 缺少状态栏 / 目录 / 保存 / 全文检索控件");
            Assert.True(findReplaceWorks, "查找替换行没有随 ShowFindBar 正确显示/隐藏");
            Assert.True(pinnedSortWorks, "固定标签没有被排到最左边");
            Assert.True(fieldBoolTouchTabKeepsCurrent, "连续打开 25 篇后当前活动标签被淘汰了");
            Assert.True(tabModesPersistAndRender, "每标签模式未正确保留/恢复，或标签栏重建失败");
            Assert.True(fieldBoolNarrowFindFits, "窄宽度（340px）下「全部替换」按钮超出容器或 ReplaceBox 未收缩");
        }

        [Fact]
        public void 主题资源键覆盖界面用到的壳色()
        {
            var theme = MdViewer.Core.MarkdownThemes.DefaultLight;
            var map = MdViewer.Core.Theme.ForMarkdownTheme(theme).ToResourceMap();

            Assert.Contains("ThemeWindowBg", map.Keys);
            Assert.Contains("ThemeTextPrimary", map.Keys);
            Assert.Contains("ThemeButtonAccent", map.Keys);
            Assert.Contains("ThemeButtonOn", map.Keys);
            Assert.Contains("ThemeTabStripBg", map.Keys);
            Assert.Contains("ThemeTabHoverBg", map.Keys);
            Assert.Equal("#FFFFFF", map["ThemeButtonOn"]);
        }

        [Fact]
        public void 工具箱gzip资源能释放成完整HTML()
        {
            MethodInfo method = typeof(MdViewer.MainWindow).GetMethod(
                "EnsureToolboxFile", BindingFlags.NonPublic | BindingFlags.Static);
            Assert.NotNull(method);

            string path = (string)method.Invoke(null, null);
            Assert.False(string.IsNullOrEmpty(path));
            Assert.True(File.Exists(path), "工具箱没有释放到磁盘");
            string html = File.ReadAllText(path).TrimStart();
            Assert.True(html.StartsWith("<!doctype html", StringComparison.OrdinalIgnoreCase),
                "释放出来的工具箱不是完整 HTML");
        }
    }
}
