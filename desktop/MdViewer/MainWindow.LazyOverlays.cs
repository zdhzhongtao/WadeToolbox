using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;

namespace MdViewer
{
    /// <summary>
    /// 按需实例化非首屏浮层（7 个带阴影 Popup 与欢迎页）：
    /// 启动双击 .md 文档时，WPF 不必在 InitializeComponent 阶段构造数百个隐藏控件与 DropShadowEffect，
    /// 显著压缩 WinCtor 耗时；首次打开对应浮层或回到欢迎页时再从 DataTemplate 实例化并绑定控件引用。
    /// </summary>
    public partial class MainWindow
    {
        // ── ToastPopup 子控件 ──
        private Border Toast;
        private Button ToastClose;
        private TextBlock ToastTitle;
        private TextBlock ToastDetail;
        private StackPanel ToastActions;
        private Button ToastOpen;
        private Button ToastReveal;

        // ── RecentPopup 子控件 ──
        private TextBox RecentFilter;
        private TextBlock RecentEmpty;
        private ListBox RecentList;

        // ── PalettePopup 子控件 ──
        private TextBox PaletteInput;
        private TextBlock PaletteHint;
        private TextBlock PaletteEmpty;
        private ListBox PaletteList;
        private RadioButton PaletteScopeAll;
        private RadioButton PaletteScopeNotebook;
        private ToggleButton PaletteContentToggle;
        private ToggleButton PaletteCaseToggle;
        private ToggleButton PaletteRegexToggle;
        private ToggleButton PaletteFuzzyToggle;

        // ── AppearancePopup 子控件 ──
        private TextBlock ApFontValue;
        private TextBlock ApLineHeightValue;
        private Slider ApLineHeightSlider;
        private TextBlock ApParaValue;
        private Slider ApParaSlider;
        private TextBlock ApWidthValue;
        private Slider ApWidthSlider;
        private CheckBox ApWideToggle;
        private CheckBox ApCjkToggle;
        private CheckBox ApLineNumToggle;
        private ItemsControl ApThemeListLight;
        private ItemsControl ApThemeListDark;

        // ── StatsPopup 子控件 ──
        private TextBlock StatWordsVal;
        private TextBlock StatCjkVal;
        private TextBlock StatLatinVal;
        private TextBlock StatCharsVal;
        private TextBlock StatLinesVal;
        private TextBlock StatHeadingsVal;
        private TextBlock StatTimeVal;
        private TextBlock StatFileVal;

        // ── WelcomePanel 子控件 ──
        private Border WelcomeRecentBox;
        private TextBlock WelcomeRecentHint;
        private ListBox WelcomeRecentList;

        // ── 搜索条（首次查找时从 FindBarTemplate 实例化） ──
        private Border FindBar;
        private TextBox FindBox;
        private ToggleButton FindCaseToggle;
        private TextBlock FindLabel;
        private DockPanel FindReplaceRow;
        private TextBox ReplaceBox;

        // ── 文件树面板 / 笔记面板（首次切到对应页签时实例化） ──
        private DockPanel FolderPanel;
        private Grid FolderToolbar;
        private StackPanel FolderModeBar;
        private RadioButton FolderModeTree;
        private RadioButton FolderModeTags;
        private RadioButton FolderModeTasks;
        private Grid FolderTagsView;
        private ListBox TagSummaryList;
        private ListBox TagDocsList;
        private DockPanel FolderTasksView;
        private TextBlock FolderTasksSummary;
        private ListBox FolderTasksList;
        private TextBox FolderSearchBox;
        private ListBox FolderSearchList;
        private TreeView FileTree;
        private StackPanel FolderEmptyHint;
        private Button PickFolderButton;

        private Grid NotesPanel;
        private ListBox BookmarkList;
        private ListBox AnnotationList;
        private TextBlock BookmarkEmpty;
        private TextBlock AnnotationEmpty;
        private RadioButton NoteScopeCurrent;
        private RadioButton NoteScopeAll;

        // ── 降级面板 / 忙等提示（首次需要时实例化） ──
        private TextBlock FallbackReason;
        private Button WebViewDownloadButton;
        private TextBox PlainText;
        private TextBlock BusyText;

        private T LoadTemplate<T>(string key) where T : FrameworkElement
        {
            var template = TryFindResource(key) as DataTemplate;
            return template == null ? null : template.LoadContent() as T;
        }

        private static T FindChild<T>(DependencyObject root, string name) where T : DependencyObject
        {
            if (root == null || string.IsNullOrEmpty(name)) return null;
            return LogicalTreeHelper.FindLogicalNode(root, name) as T;
        }

        private bool EnsureToastPopup()
        {
            if (ToastPopup == null) return false;
            if (Toast != null) return true;

            var content = LoadTemplate<FrameworkElement>("ToastPopupTemplate");
            if (content == null) return false;
            ToastPopup.Child = content;

            Toast = FindChild<Border>(content, "Toast");
            ToastClose = FindChild<Button>(content, "ToastClose");
            ToastTitle = FindChild<TextBlock>(content, "ToastTitle");
            ToastDetail = FindChild<TextBlock>(content, "ToastDetail");
            ToastActions = FindChild<StackPanel>(content, "ToastActions");
            ToastOpen = FindChild<Button>(content, "ToastOpen");
            ToastReveal = FindChild<Button>(content, "ToastReveal");
            return Toast != null;
        }

        private bool EnsureRecentPopup()
        {
            if (RecentPopup == null) return false;
            if (RecentFilter != null) return true;

            var content = LoadTemplate<FrameworkElement>("RecentPopupTemplate");
            if (content == null) return false;
            RecentPopup.Child = content;

            RecentFilter = FindChild<TextBox>(content, "RecentFilter");
            RecentEmpty = FindChild<TextBlock>(content, "RecentEmpty");
            RecentList = FindChild<ListBox>(content, "RecentList");
            return RecentFilter != null && RecentList != null;
        }

        private bool EnsurePalettePopup()
        {
            if (PalettePopup == null) return false;
            if (PaletteInput != null) return true;

            var content = LoadTemplate<FrameworkElement>("PalettePopupTemplate");
            if (content == null) return false;
            PalettePopup.Child = content;

            PaletteInput = FindChild<TextBox>(content, "PaletteInput");
            PaletteHint = FindChild<TextBlock>(content, "PaletteHint");
            PaletteEmpty = FindChild<TextBlock>(content, "PaletteEmpty");
            PaletteList = FindChild<ListBox>(content, "PaletteList");
            PaletteScopeAll = FindChild<RadioButton>(content, "PaletteScopeAll");
            PaletteScopeNotebook = FindChild<RadioButton>(content, "PaletteScopeNotebook");
            PaletteContentToggle = FindChild<ToggleButton>(content, "PaletteContentToggle");
            PaletteCaseToggle = FindChild<ToggleButton>(content, "PaletteCaseToggle");
            PaletteRegexToggle = FindChild<ToggleButton>(content, "PaletteRegexToggle");
            PaletteFuzzyToggle = FindChild<ToggleButton>(content, "PaletteFuzzyToggle");
            return PaletteInput != null && PaletteList != null;
        }

        private bool EnsureAppearancePopup()
        {
            if (AppearancePopup == null) return false;
            if (ApLineHeightSlider != null) return true;

            var content = LoadTemplate<FrameworkElement>("AppearancePopupTemplate");
            if (content == null) return false;
            AppearancePopup.Child = content;

            ApFontValue = FindChild<TextBlock>(content, "ApFontValue");
            ApLineHeightValue = FindChild<TextBlock>(content, "ApLineHeightValue");
            ApLineHeightSlider = FindChild<Slider>(content, "ApLineHeightSlider");
            ApParaValue = FindChild<TextBlock>(content, "ApParaValue");
            ApParaSlider = FindChild<Slider>(content, "ApParaSlider");
            ApWidthValue = FindChild<TextBlock>(content, "ApWidthValue");
            ApWidthSlider = FindChild<Slider>(content, "ApWidthSlider");
            ApWideToggle = FindChild<CheckBox>(content, "ApWideToggle");
            ApCjkToggle = FindChild<CheckBox>(content, "ApCjkToggle");
            ApLineNumToggle = FindChild<CheckBox>(content, "ApLineNumToggle");
            ApThemeListLight = FindChild<ItemsControl>(content, "ApThemeListLight");
            ApThemeListDark = FindChild<ItemsControl>(content, "ApThemeListDark");
            return ApLineHeightSlider != null;
        }

        private bool EnsureStatsPopup()
        {
            if (StatsPopup == null) return false;
            if (StatWordsVal != null) return true;

            var content = LoadTemplate<FrameworkElement>("StatsPopupTemplate");
            if (content == null) return false;
            StatsPopup.Child = content;

            StatWordsVal = FindChild<TextBlock>(content, "StatWordsVal");
            StatCjkVal = FindChild<TextBlock>(content, "StatCjkVal");
            StatLatinVal = FindChild<TextBlock>(content, "StatLatinVal");
            StatCharsVal = FindChild<TextBlock>(content, "StatCharsVal");
            StatLinesVal = FindChild<TextBlock>(content, "StatLinesVal");
            StatHeadingsVal = FindChild<TextBlock>(content, "StatHeadingsVal");
            StatTimeVal = FindChild<TextBlock>(content, "StatTimeVal");
            StatFileVal = FindChild<TextBlock>(content, "StatFileVal");
            return StatWordsVal != null;
        }

        private TextBox ShortcutsFilterBox;
        private ItemsControl ShortcutsPopupList;

        private bool EnsureShortcutsPopup()
        {
            if (ShortcutsPopup == null) return false;
            if (ShortcutsPopup.Child != null) return true;

            var content = LoadTemplate<FrameworkElement>("ShortcutsPopupTemplate");
            if (content == null) return false;
            ShortcutsPopup.Child = content;
            ShortcutsFilterBox = FindChild<TextBox>(content, "ShortcutsFilterBox");
            ShortcutsPopupList = FindChild<ItemsControl>(content, "ShortcutsPopupList");
            return true;
        }

        private bool EnsureWelcomePanel()
        {
            if (WelcomePanel == null) return false;
            if (WelcomeRecentList != null) return true;

            var content = LoadTemplate<FrameworkElement>("WelcomePanelTemplate");
            if (content == null) return false;
            WelcomePanel.Child = content;

            WelcomeRecentBox = FindChild<Border>(content, "WelcomeRecentBox");
            WelcomeRecentHint = FindChild<TextBlock>(content, "WelcomeRecentHint");
            WelcomeRecentList = FindChild<ListBox>(content, "WelcomeRecentList");
            return WelcomeRecentList != null;
        }

        private bool EnsureFindBar()
        {
            if (FindBar != null) return true;
            if (FindBarHost == null) return false;

            var content = LoadTemplate<StackPanel>("FindBarTemplate");
            if (content == null) return false;
            FindBarHost.Child = content;

            FindBar = FindBarHost;
            FindBox = FindChild<TextBox>(content, "FindBox");
            FindCaseToggle = FindChild<ToggleButton>(content, "FindCaseToggle");
            FindLabel = FindChild<TextBlock>(content, "FindLabel");
            FindReplaceRow = FindChild<DockPanel>(content, "FindReplaceRow");
            ReplaceBox = FindChild<TextBox>(content, "ReplaceBox");
            return FindBox != null;
        }

        private bool EnsureFolderPanel()
        {
            if (FolderPanel != null) return true;
            if (FolderPanelHost == null) return false;

            var content = LoadTemplate<DockPanel>("FolderPanelTemplate");
            if (content == null) return false;
            FolderPanelHost.Child = content;
            FolderPanel = content;

            FolderToolbar = FindChild<Grid>(content, "FolderToolbar");
            FolderModeBar = FindChild<StackPanel>(content, "FolderModeBar");
            FolderModeTree = FindChild<RadioButton>(content, "FolderModeTree");
            FolderModeTags = FindChild<RadioButton>(content, "FolderModeTags");
            FolderModeTasks = FindChild<RadioButton>(content, "FolderModeTasks");
            FolderTagsView = FindChild<Grid>(content, "FolderTagsView");
            TagSummaryList = FindChild<ListBox>(content, "TagSummaryList");
            TagDocsList = FindChild<ListBox>(content, "TagDocsList");
            FolderTasksView = FindChild<DockPanel>(content, "FolderTasksView");
            FolderTasksSummary = FindChild<TextBlock>(content, "FolderTasksSummary");
            FolderTasksList = FindChild<ListBox>(content, "FolderTasksList");
            FolderSearchBox = FindChild<TextBox>(content, "FolderSearchBox");
            FolderSearchList = FindChild<ListBox>(content, "FolderSearchList");
            FileTree = FindChild<TreeView>(content, "FileTree");
            FolderEmptyHint = FindChild<StackPanel>(content, "FolderEmptyHint");
            PickFolderButton = FindChild<Button>(content, "PickFolderButton");

            if (FileTree != null)
            {
                FileTree.ItemsSource = _folderRoots;
                FileTree.AddHandler(TreeViewItem.ExpandedEvent, new RoutedEventHandler(FileTree_Expanded));
            }
            UpdateFolderHint();
            return FolderPanel != null;
        }

        private bool EnsureNotesPanel()
        {
            if (NotesPanel != null) return true;
            if (NotesPanelHost == null) return false;

            var content = LoadTemplate<Grid>("NotesPanelTemplate");
            if (content == null) return false;
            NotesPanelHost.Child = content;
            NotesPanel = content;

            BookmarkList = FindChild<ListBox>(content, "BookmarkList");
            AnnotationList = FindChild<ListBox>(content, "AnnotationList");
            BookmarkEmpty = FindChild<TextBlock>(content, "BookmarkEmpty");
            AnnotationEmpty = FindChild<TextBlock>(content, "AnnotationEmpty");
            NoteScopeCurrent = FindChild<RadioButton>(content, "NoteScopeCurrent");
            NoteScopeAll = FindChild<RadioButton>(content, "NoteScopeAll");
            return NotesPanel != null;
        }

        private bool EnsureFallbackPanel()
        {
            if (FallbackPanel == null) return false;
            if (FallbackPanel.Child != null) return true;

            var content = LoadTemplate<DockPanel>("FallbackPanelTemplate");
            if (content == null) return false;
            FallbackPanel.Child = content;

            FallbackReason = FindChild<TextBlock>(content, "FallbackReason");
            WebViewDownloadButton = FindChild<Button>(content, "WebViewDownloadButton");
            PlainText = FindChild<TextBox>(content, "PlainText");
            return true;
        }

        private bool EnsureBusyPanel()
        {
            if (BusyPanel == null) return false;
            if (BusyPanel.Child != null) return true;

            var content = LoadTemplate<StackPanel>("BusyPanelTemplate");
            if (content == null) return false;
            BusyPanel.Child = content;
            BusyText = FindChild<TextBlock>(content, "BusyText");
            return true;
        }
    }
}
