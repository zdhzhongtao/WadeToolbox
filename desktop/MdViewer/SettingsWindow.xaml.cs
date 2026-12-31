using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>设置窗口。改动即时生效、即时落盘，没有「取消」这个概念。</summary>
    public partial class SettingsWindow : Window
    {
        public const string SectionUpdate = "update";
        public const string SectionShortcuts = "shortcuts";

        private bool _loading = true;
        private string _requestedSection;
        private UpdateResult _pendingUpdate;
        private CancellationTokenSource _updateCts;

        public SettingsWindow()
        {
            App.EnsureLazyStyles();
            InitializeComponent();
            SourceInitialized += (s, e) => DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
            Loaded += SettingsWindow_Loaded;
            Closing += SettingsWindow_Closing;
        }

        private void SettingsWindow_Closing(object sender, System.ComponentModel.CancelEventArgs e)
        {
            try
            {
                if (_updateCts != null)
                {
                    _updateCts.Cancel();
                    _updateCts.Dispose();
                    _updateCts = null;
                }
                if (_saveTimer != null)
                {
                    bool pending = _saveTimer.IsEnabled;
                    _saveTimer.Stop();
                    if (pending) App.SaveSettings();
                }
                if (!_loading)
                {
                    CommitFonts();
                    DimBox_LostFocus(this, new RoutedEventArgs());
                    EditorBox_LostFocus(this, new RoutedEventArgs());
                    MarkItDownPathBox_LostFocus(this, new RoutedEventArgs());
                    RepoBox_LostFocus(this, new RoutedEventArgs());
                }
            }
            catch (Exception ex) { Log.Error("关闭设置窗口时提交变更失败", ex); }
        }

        /// <summary>主窗口要求打开后直接滚到某一块（比如点「有新版本」徽章）。</summary>
        public void RequestSection(string section)
        {
            _requestedSection = section;
        }

        /// <summary>自检截图用：切到更新/重置页。</summary>
        public void ScrollToBottom()
        {
            if (NavUpdate != null) NavUpdate.IsChecked = true;
            SettingsScroll?.ScrollToEnd();
        }

        private void Nav_Checked(object sender, RoutedEventArgs e)
        {
            if (PageAppearance == null) return;
            PageAppearance.Visibility = NavAppearance.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            PageReading.Visibility = NavReading.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            if (PageShortcuts != null)
                PageShortcuts.Visibility = NavShortcuts != null && NavShortcuts.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            PageAssoc.Visibility = NavAssoc.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            PageUpdate.Visibility = NavUpdate.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            PageAbout.Visibility = NavAbout.IsChecked == true ? Visibility.Visible : Visibility.Collapsed;
            SettingsScroll?.ScrollToTop();
        }

        /// <summary>设置里没有需要整页重渲染的项，全部靠 CSS 变量即时生效。</summary>
        public bool NeedsRerender
        {
            get { return false; }
        }

        private void SettingsWindow_Loaded(object sender, RoutedEventArgs e)
        {
            LoadValues();
            _loading = false;

            if (string.Equals(_requestedSection, SectionUpdate, StringComparison.Ordinal))
            {
                if (NavUpdate != null) NavUpdate.IsChecked = true;
            }
            else if (string.Equals(_requestedSection, SectionShortcuts, StringComparison.Ordinal))
            {
                if (NavShortcuts != null) NavShortcuts.IsChecked = true;
            }
        }

        private void LoadValues()
        {
            string theme = (App.Settings.Theme ?? "system").ToLowerInvariant();
            if (theme == "dark") ThemeDark.IsChecked = true;
            else if (theme == "light") ThemeLight.IsChecked = true;
            else ThemeSystem.IsChecked = true;

            // 两个下拉各装一组主题：浅色槽位只列浅色，深色槽位只列深色，避免选出「深底配深字」
            LightThemeBox.ItemsSource = MarkdownThemes.OfMode(false);
            LightThemeBox.SelectedItem = MarkdownThemes.Resolve(App.Settings.LightThemeId) ?? MarkdownThemes.DefaultLight;

            DarkThemeBox.ItemsSource = MarkdownThemes.OfMode(true);
            DarkThemeBox.SelectedItem = MarkdownThemes.Resolve(App.Settings.DarkThemeId) ?? MarkdownThemes.DefaultDark;

            FontValue.Text = App.Settings.FontSize.ToString();
            LoadFontBoxes();
            LoadSkinBox();
            LineHeightSlider.Value = App.Settings.LineHeight;
            LineHeightValue.Text = App.Settings.LineHeight.ToString("0.00", System.Globalization.CultureInfo.InvariantCulture);
            ParaSpacingSlider.Value = App.Settings.ParagraphSpacing;
            ParaSpacingValue.Text = App.Settings.ParagraphSpacing.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) + " em";
            WidthSlider.Value = App.Settings.MaxContentWidth;
            WidthValue.Text = ((int)WidthSlider.Value) + " px";
            CjkAutoSpaceBox.IsChecked = App.Settings.CjkAutoSpace;
            CodeLineNumbersBox.IsChecked = App.Settings.CodeLineNumbers;
            CompactTitleBarBox.IsChecked = App.Settings.CompactTitleBar;
            MiniTocBox.IsChecked = App.Settings.MiniTocEnabled;
            ShowBreadcrumbBox.IsChecked = App.Settings.ShowBreadcrumb;
            QuietStatusBarBox.IsChecked = App.Settings.QuietStatusBar;

            AutoReloadBox.IsChecked = App.Settings.AutoReload;
            RememberScrollBox.IsChecked = App.Settings.RememberScroll;
            TocVisibleBox.IsChecked = App.Settings.TocVisible;
            RestoreLastDocumentBox.IsChecked = App.Settings.RestoreLastDocument;

            var tocLevels = new[] { "H1 ~ H2", "H1 ~ H3", "H1 ~ H4", "H1 ~ H5", "H1 ~ H6" };
            TocMaxLevelBox.ItemsSource = tocLevels;
            int levelIdx = Math.Max(0, Math.Min(4, App.Settings.TocMaxLevel - 2));
            TocMaxLevelBox.SelectedIndex = levelIdx;

            var rates = new[] { "0.8", "1.0", "1.2", "1.5", "2.0" };
            ReadRateBox.ItemsSource = rates;
            string currentRate = App.Settings.ReadRate.ToString("0.0",
                System.Globalization.CultureInfo.InvariantCulture);
            ReadRateBox.SelectedItem = Array.IndexOf(rates, currentRate) >= 0 ? currentRate : "1.0";

            AutoDimBox.IsChecked = App.Settings.AutoDim;
            DimFromBox.Text = string.IsNullOrWhiteSpace(App.Settings.AutoDimFrom) ? "19:00" : App.Settings.AutoDimFrom;
            DimToBox.Text = string.IsNullOrWhiteSpace(App.Settings.AutoDimTo) ? "07:00" : App.Settings.AutoDimTo;
            EditorBox.Text = App.Settings.ExternalEditor ?? string.Empty;
            SmartHtmlPasteBox.IsChecked = App.Settings.SmartHtmlPaste;
            if (RecycleUnusedAssetsBox != null) RecycleUnusedAssetsBox.IsChecked = App.Settings.RecycleUnusedAssets;
            if (EditInlinePreviewBox != null) EditInlinePreviewBox.IsChecked = App.Settings.EditInlinePreview;
            MarkItDownPathBox.Text = App.Settings.MarkItDownPath ?? string.Empty;

            if (EditCtrlKLinkBox != null) EditCtrlKLinkBox.IsChecked = App.Settings.EditCtrlKInsertsLink;
            if (GlobalHotkeyBox != null) GlobalHotkeyBox.IsChecked = App.Settings.GlobalHotkeyEnabled;
            if (GlobalHotkeyInput != null) GlobalHotkeyInput.Text = App.Settings.GlobalHotkeyGesture ?? ShortcutRegistry.DefaultGlobalHotkey;
            RefreshSettingsShortcuts();

            CheckOnStartBox.IsChecked = App.Settings.CheckUpdateOnStart;
            RepoBox.Text = App.Settings.UpdateRepo;

            VersionText.Text = App.VersionText;
            AboutText.Text = "Markdown 阅读器 " + App.VersionText + "\n"
                + ".md / .epub 本地阅读，纯离线，不发送任何数据。\n"
                + "数据目录：" + App.DataDir;

            RefreshAssoc();
            UpdateStatus.Text = string.IsNullOrWhiteSpace(App.Settings.LastUpdateCheck)
                ? "还没检查过。"
                : "上次检查：" + DescribeLastCheck(App.Settings.LastUpdateCheck);
        }

        private static string DescribeLastCheck(string iso)
        {
            DateTimeOffset time;
            if (!DateTimeOffset.TryParse(iso, out time)) return "未知时间";
            TimeSpan span = DateTimeOffset.Now - time;
            if (span.TotalMinutes < 2) return "刚刚";
            if (span.TotalHours < 1) return (int)span.TotalMinutes + " 分钟前";
            if (span.TotalDays < 1) return (int)span.TotalHours + " 小时前";
            return time.LocalDateTime.ToString("yyyy-MM-dd HH:mm");
        }

        private void RefreshAssoc()
        {
            bool associated = FileAssoc.IsAssociated(Environment.ProcessPath ?? string.Empty);
            AssocStatus.Text = associated
                ? "已经关联：双击 .md 会用本程序打开。"
                : "还没有关联：双击 .md 会交给 Windows 默认程序。";
            AssocButton.IsEnabled = !associated;
            UnassocButton.IsEnabled = associated;
        }

        // ───────────────────────── 外观 ─────────────────────────

        private void Theme_Changed(object sender, RoutedEventArgs e)
        {
            if (_loading) return;

            if (ThemeDark.IsChecked == true) App.Settings.Theme = "dark";
            else if (ThemeLight.IsChecked == true) App.Settings.Theme = "light";
            else App.Settings.Theme = "system";

            // 用户手动切换深浅模式时清除定时护眼的临时深色覆盖，立即按用户选择生效
            App.DarkOverride = null;
            App.ApplyTheme(Theme.ForMarkdownTheme(App.EffectiveMarkdownTheme));
            DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
            App.SaveSettings();
            NotifyOwner();
        }

        private void ThemeBox_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_loading) return;

            var light = LightThemeBox.SelectedItem as MarkdownTheme;
            var dark = DarkThemeBox.SelectedItem as MarkdownTheme;

            bool changed = false;
            if (light != null && !string.Equals(light.Id, App.Settings.LightThemeId, StringComparison.OrdinalIgnoreCase))
            {
                App.Settings.LightThemeId = light.Id;
                changed = true;
            }
            if (dark != null && !string.Equals(dark.Id, App.Settings.DarkThemeId, StringComparison.OrdinalIgnoreCase))
            {
                App.Settings.DarkThemeId = dark.Id;
                changed = true;
            }
            if (!changed) return;

            App.ApplyTheme(Theme.ForMarkdownTheme(App.EffectiveMarkdownTheme));
            DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
            App.SaveSettings();
            NotifyOwner();
        }

        private void FontSmaller_Click(object sender, RoutedEventArgs e)
        {
            SetFontSize(App.Settings.FontSize - 1);
        }

        private void FontBigger_Click(object sender, RoutedEventArgs e)
        {
            SetFontSize(App.Settings.FontSize + 1);
        }

        private void SetFontSize(int size)
        {
            if (size < 12) size = 12;
            if (size > 32) size = 32;
            if (size == App.Settings.FontSize) return;

            App.Settings.FontSize = size;
            FontValue.Text = size.ToString();
            App.SaveSettings();
            NotifyOwner();
        }

        private void LineHeightSlider_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (LineHeightValue == null) return;
            double val = Math.Round(e.NewValue, 2);
            LineHeightValue.Text = val.ToString("0.00", System.Globalization.CultureInfo.InvariantCulture);
            if (_loading) return;
            App.Settings.LineHeight = val;
            NotifyOwner();
            ScheduleSave();
        }

        private void ParaSpacingSlider_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (ParaSpacingValue == null) return;
            double val = Math.Round(e.NewValue, 2);
            ParaSpacingValue.Text = val.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture) + " em";
            if (_loading) return;
            App.Settings.ParagraphSpacing = val;
            NotifyOwner();
            ScheduleSave();
        }

        private void TypographyOption_Changed(object sender, RoutedEventArgs e)
        {
            if (_loading) return;
            App.Settings.CjkAutoSpace = CjkAutoSpaceBox.IsChecked == true;
            App.Settings.CodeLineNumbers = CodeLineNumbersBox.IsChecked == true;
            App.SaveSettings();
            NotifyOwner();
        }

        private void QuietOption_Changed(object sender, RoutedEventArgs e)
        {
            if (_loading) return;
            App.Settings.CompactTitleBar = CompactTitleBarBox.IsChecked == true;
            App.Settings.MiniTocEnabled = MiniTocBox.IsChecked == true;
            App.Settings.ShowBreadcrumb = ShowBreadcrumbBox.IsChecked == true;
            App.Settings.QuietStatusBar = QuietStatusBarBox.IsChecked == true;
            App.SaveSettings();
            NotifyOwner();
        }

        private void TocMaxLevel_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_loading) return;
            int level = TocMaxLevelBox.SelectedIndex + 2;
            if (level < 2 || level > 6 || level == App.Settings.TocMaxLevel) return;
            App.Settings.TocMaxLevel = level;
            App.SaveSettings();
            (Owner as MainWindow)?.ApplySkinOrTocChangedPreview();
        }

        private void LoadSkinBox()
        {
            var items = new System.Collections.Generic.List<string> { "（不使用自定义皮肤）" };
            try
            {
                if (Directory.Exists(App.ThemesDir))
                {
                    foreach (string file in Directory.GetFiles(App.ThemesDir, "*.css"))
                    {
                        string name = Path.GetFileName(file);
                        if (!string.IsNullOrWhiteSpace(name)) items.Add(name);
                    }
                }
            }
            catch (Exception) { }

            SkinFileBox.ItemsSource = items;
            string current = App.Settings.SkinFile ?? string.Empty;
            int idx = string.IsNullOrWhiteSpace(current)
                ? 0
                : items.FindIndex(x => string.Equals(x, current, StringComparison.OrdinalIgnoreCase));
            SkinFileBox.SelectedIndex = idx >= 0 ? idx : 0;
        }

        private void SkinFileBox_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_loading) return;
            string next = SkinFileBox.SelectedIndex <= 0 ? string.Empty : (SkinFileBox.SelectedItem as string ?? string.Empty);
            if (string.Equals(next, App.Settings.SkinFile ?? string.Empty, StringComparison.OrdinalIgnoreCase)) return;
            App.Settings.SkinFile = next;
            App.SaveSettings();
            (Owner as MainWindow)?.ApplySkinOrTocChangedPreview();
        }

        private void OpenSkinsDir_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                Directory.CreateDirectory(App.ThemesDir);
                string sample = Path.Combine(App.ThemesDir, "custom-example.css.txt");
                if (!File.Exists(sample))
                {
                    File.WriteAllText(sample,
                        "/* 将本文件改名为 .css 后，在「设置 → 外观与排版 → 自定义 CSS 皮肤」里选中即可生效 */\n"
                        + "body { letter-spacing: 0.01em; }\n"
                        + "h1 { border-bottom-width: 2px; }\n",
                        System.Text.Encoding.UTF8);
                }
                OpenPath(App.ThemesDir);
                LoadSkinBox();
            }
            catch (Exception ex)
            {
                Log.Error("打开皮肤目录失败", ex);
            }
        }

        private DispatcherTimer _saveTimer;

        private void WidthSlider_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            if (WidthValue == null) return;
            WidthValue.Text = ((int)e.NewValue) + " px";
            if (_loading) return;

            App.Settings.MaxContentWidth = (int)e.NewValue;
            // 正在拖这个滑杆说明用户想看宽度效果；宽屏开着的话先关掉，否则屏幕上一点变化都没有
            App.Settings.WideMode = false;
            NotifyOwner();

            // 拖动时 ValueChanged 会触发上百次；每次都整份序列化 + 写 tmp + 复制 .bak 太浪费
            ScheduleSave();
        }

        private void ScheduleSave()
        {
            if (_saveTimer == null)
            {
                _saveTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(400) };
                _saveTimer.Tick += (sender, args) =>
                {
                    _saveTimer.Stop();
                    App.SaveSettings();
                };
            }
            _saveTimer.Stop();
            _saveTimer.Start();
        }

        private void ReadRate_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_loading) return;

            string text = ReadRateBox.SelectedItem as string;
            double rate;
            if (!double.TryParse(text, System.Globalization.NumberStyles.Float,
                    System.Globalization.CultureInfo.InvariantCulture, out rate)) return;
            if (rate < 0.5) rate = 0.5;
            if (rate > 2.5) rate = 2.5;
            App.Settings.ReadRate = rate;
            App.SaveSettings();
        }

        private void Option_Changed(object sender, RoutedEventArgs e)
        {
            if (_loading) return;

            App.Settings.AutoReload = AutoReloadBox.IsChecked == true;
            App.Settings.RememberScroll = RememberScrollBox.IsChecked == true;
            App.Settings.RestoreLastDocument = RestoreLastDocumentBox.IsChecked == true;
            if (SmartHtmlPasteBox != null) App.Settings.SmartHtmlPaste = SmartHtmlPasteBox.IsChecked == true;
            if (RecycleUnusedAssetsBox != null) App.Settings.RecycleUnusedAssets = RecycleUnusedAssetsBox.IsChecked == true;
            if (EditInlinePreviewBox != null) App.Settings.EditInlinePreview = EditInlinePreviewBox.IsChecked == true;

            // 目录开关有两份状态：Settings.TocVisible 和主窗口的 TocToggle。
            // 不同步的话，设置里勾了「默认显示目录」也会被主窗口的旧值覆盖。
            bool tocChanged = App.Settings.TocVisible != (TocVisibleBox.IsChecked == true);
            App.Settings.TocVisible = TocVisibleBox.IsChecked == true;
            App.Settings.CheckUpdateOnStart = CheckOnStartBox.IsChecked == true;

            bool dimChanged = App.Settings.AutoDim != (AutoDimBox.IsChecked == true);
            App.Settings.AutoDim = AutoDimBox.IsChecked == true;

            App.SaveSettings();
            if (tocChanged)
            {
                var main = Owner as MainWindow;
                if (main != null) main.SyncTocVisibility(App.Settings.TocVisible);
            }
            NotifyOwner();

            // 定时换肤是主窗口的活儿：开关一变就让它重算一次，不用等下一个整分
            if (dimChanged)
            {
                var owner = Owner as MainWindow;
                if (owner != null) owner.RefreshAutoDim();
            }
        }

        // ───────────────────────── 字体 ─────────────────────────

        private void LoadFontBoxes()
        {
            var names = new System.Collections.Generic.List<string>();
            names.Add(string.Empty);   // 第一项留空 = 跟随主题
            try
            {
                foreach (var family in System.Windows.Media.Fonts.SystemFontFamilies)
                {
                    string name = family.Source;
                    if (!string.IsNullOrWhiteSpace(name)) names.Add(name);
                }
            }
            catch (Exception)
            {
                // 枚举字体失败就让用户自己敲
            }
            names.Sort(StringComparer.OrdinalIgnoreCase);

            FontBodyBox.ItemsSource = names;
            FontCodeBox.ItemsSource = names;
            FontHeadingBox.ItemsSource = names;

            FontBodyBox.Text = App.Settings.FontBody ?? string.Empty;
            FontCodeBox.Text = App.Settings.FontCode ?? string.Empty;
            FontHeadingBox.Text = App.Settings.FontHeading ?? string.Empty;
        }

        private void FontBox_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_loading) return;
            // WPF 可编辑 ComboBox 在 SelectionChanged 时 Text 尚未更新，直接同步 AddedItems[0]
            var box = sender as ComboBox;
            if (box != null && e.AddedItems != null && e.AddedItems.Count > 0)
            {
                box.Text = (e.AddedItems[0] as string) ?? string.Empty;
            }
            CommitFonts();
        }

        private void FontBox_LostFocus(object sender, RoutedEventArgs e)
        {
            if (_loading) return;
            CommitFonts();
        }

        private void FontReset_Click(object sender, RoutedEventArgs e)
        {
            FontBodyBox.Text = string.Empty;
            FontCodeBox.Text = string.Empty;
            FontHeadingBox.Text = string.Empty;
            CommitFonts();
        }

        /// <summary>三个框一起提交，避免每改一个就重建一遍整页。</summary>
        private void CommitFonts()
        {
            string body = (FontBodyBox.Text ?? string.Empty).Trim();
            string code = (FontCodeBox.Text ?? string.Empty).Trim();
            string heading = (FontHeadingBox.Text ?? string.Empty).Trim();

            if (body == (App.Settings.FontBody ?? string.Empty)
                && code == (App.Settings.FontCode ?? string.Empty)
                && heading == (App.Settings.FontHeading ?? string.Empty))
                return;

            App.Settings.FontBody = body;
            App.Settings.FontCode = code;
            App.Settings.FontHeading = heading;
            App.SaveSettings();
            NotifyOwner();
        }

        // ───────────────────────── 定时换肤 / 外部编辑器 ─────────────────────────

        private void DimBox_LostFocus(object sender, RoutedEventArgs e)
        {
            if (_loading) return;

            string from = NormalizeClock(DimFromBox.Text, "19:00");
            string to = NormalizeClock(DimToBox.Text, "07:00");

            DimFromBox.Text = from;
            DimToBox.Text = to;

            if (from == App.Settings.AutoDimFrom && to == App.Settings.AutoDimTo) return;

            App.Settings.AutoDimFrom = from;
            App.Settings.AutoDimTo = to;
            App.SaveSettings();

            var owner = Owner as MainWindow;
            if (owner != null) owner.RefreshAutoDim();
        }

        /// <summary>用户可能敲 "7"、"7:5"、"0700"，一律收敛成 HH:mm；实在认不出就回默认值。</summary>
        private static string NormalizeClock(string raw, string fallback)
        {
            if (string.IsNullOrWhiteSpace(raw)) return fallback;

            string text = raw.Trim().Replace('：', ':');

            int hour, minute = 0;
            string[] parts = text.Split(':');
            if (parts.Length >= 2)
            {
                if (!int.TryParse(parts[0], out hour)) return fallback;
                if (!int.TryParse(parts[1], out minute)) return fallback;
            }
            else if (text.Length <= 2)
            {
                if (!int.TryParse(text, out hour)) return fallback;
            }
            else if (text.Length == 4 && int.TryParse(text.Substring(0, 2), out hour)
                     && int.TryParse(text.Substring(2, 2), out minute))
            {
                // "0700" 这种
            }
            else
            {
                return fallback;
            }

            if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return fallback;
            return hour.ToString("00") + ":" + minute.ToString("00");
        }

        private void EditorBox_LostFocus(object sender, RoutedEventArgs e)
        {
            if (_loading) return;

            string path = (EditorBox.Text ?? string.Empty).Trim().Trim('"');
            if (path == (App.Settings.ExternalEditor ?? string.Empty)) return;

            App.Settings.ExternalEditor = path;
            App.SaveSettings();
        }

        private void BrowseEditor_Click(object sender, RoutedEventArgs e)
        {
            var dialog = new Microsoft.Win32.OpenFileDialog
            {
                Title = "选一个用来编辑 Markdown 的程序",
                Filter = "程序|*.exe|所有文件|*.*",
                CheckFileExists = true
            };

            string current = (EditorBox.Text ?? string.Empty).Trim().Trim('"');
            try
            {
                if (File.Exists(current)) dialog.InitialDirectory = Path.GetDirectoryName(current);
            }
            catch (Exception)
            {
                // 路径不合法就不预设目录
            }

            if (dialog.ShowDialog(this) != true) return;
            EditorBox.Text = dialog.FileName;
            EditorBox_LostFocus(EditorBox, new RoutedEventArgs());
        }

        private void MarkItDownPathBox_LostFocus(object sender, RoutedEventArgs e)
        {
            if (_loading || MarkItDownPathBox == null) return;
            string path = (MarkItDownPathBox.Text ?? string.Empty).Trim().Trim('"');
            if (path == (App.Settings.MarkItDownPath ?? string.Empty)) return;
            App.Settings.MarkItDownPath = path;
            MdViewer.Core.Importers.MarkItDownBridge.RefreshDetection();
            App.SaveSettings();
        }

        private void BrowseMarkItDown_Click(object sender, RoutedEventArgs e)
        {
            var dialog = new Microsoft.Win32.OpenFileDialog
            {
                Title = "选择本机 markitdown 可执行文件",
                Filter = "可执行文件|*.exe;*.cmd;*.bat|所有文件|*.*",
                CheckFileExists = true
            };
            if (dialog.ShowDialog(this) != true) return;
            MarkItDownPathBox.Text = dialog.FileName;
            MarkItDownPathBox_LostFocus(MarkItDownPathBox, new RoutedEventArgs());
        }

        private void NotifyOwner()
        {
            var owner = Owner as MainWindow;
            if (owner != null) owner.ApplySettingsPreview();
        }

        // ───────────────────────── 快捷键管理与筛选 ─────────────────────────

        private void RefreshSettingsShortcuts()
        {
            if (SettingsShortcutsList == null) return;
            ShortcutScope? scope = null;
            if (ScopeFilterApp != null && ScopeFilterApp.IsChecked == true) scope = ShortcutScope.App;
            else if (ScopeFilterEditor != null && ScopeFilterEditor.IsChecked == true) scope = ShortcutScope.Editor;
            else if (ScopeFilterGlobal != null && ScopeFilterGlobal.IsChecked == true) scope = ShortcutScope.Global;
            string q = ShortcutSearchBox != null ? ShortcutSearchBox.Text : string.Empty;
            SettingsShortcutsList.ItemsSource = ShortcutRegistry.Search(q, scope);
        }

        private void ShortcutSearch_Changed(object sender, TextChangedEventArgs e) => RefreshSettingsShortcuts();

        private void ShortcutFilter_Changed(object sender, RoutedEventArgs e) => RefreshSettingsShortcuts();

        private void ShortcutOption_Changed(object sender, RoutedEventArgs e)
        {
            if (_loading) return;
            if (EditCtrlKLinkBox != null) App.Settings.EditCtrlKInsertsLink = EditCtrlKLinkBox.IsChecked == true;
            if (GlobalHotkeyBox != null) App.Settings.GlobalHotkeyEnabled = GlobalHotkeyBox.IsChecked == true;
            App.SaveSettings();
            NotifyOwner();
            ApplyGlobalHotkeyFromUi();
        }

        private void ApplyGlobalHotkey_Click(object sender, RoutedEventArgs e)
        {
            if (GlobalHotkeyInput == null) return;
            string raw = (GlobalHotkeyInput.Text ?? string.Empty).Trim();
            if (!ShortcutRegistry.TryParseHotkey(raw, out HotkeySpec spec))
            {
                if (GlobalHotkeyStatus != null)
                    GlobalHotkeyStatus.Text = "格式无效：需至少包含 Ctrl 或 Alt，例如 Ctrl+Shift+Alt+M。";
                return;
            }
            GlobalHotkeyInput.Text = spec.Normalized;
            App.Settings.GlobalHotkeyGesture = spec.Normalized;
            if (GlobalHotkeyBox != null) App.Settings.GlobalHotkeyEnabled = GlobalHotkeyBox.IsChecked == true;
            App.SaveSettings();
            ApplyGlobalHotkeyFromUi();
        }

        private void ApplyGlobalHotkeyFromUi()
        {
            var main = Owner as MainWindow;
            if (main == null || GlobalHotkeyStatus == null) return;
            bool ok = main.ApplyGlobalHotkey(App.Settings.GlobalHotkeyEnabled, App.Settings.GlobalHotkeyGesture, out string error);
            if (!App.Settings.GlobalHotkeyEnabled)
                GlobalHotkeyStatus.Text = "系统全局热键已关闭（软件内与编辑态快捷键仍仅在窗口前台生效）。";
            else if (ok)
                GlobalHotkeyStatus.Text = "已生效：任意软件下按 " + App.Settings.GlobalHotkeyGesture + " 唤起 MdViewer。";
            else
                GlobalHotkeyStatus.Text = error ?? "注册全局热键失败。";
        }

        // ───────────────────────── 文件关联 ─────────────────────────

        private void Assoc_Click(object sender, RoutedEventArgs e)
        {
            string exe = Environment.ProcessPath;
            if (string.IsNullOrWhiteSpace(exe))
            {
                AppDialog.Error(this, "拿不到本程序路径，关联失败。", "关联 .md 文件");
                return;
            }

            try
            {
                var plan = FileAssoc.Register(exe);
                App.Settings.AssocHinted = true;
                App.SaveSettings();
                RefreshAssoc();

                string extra = plan.SkippedDefaults.Count > 0
                    ? "\n\n这些扩展名被别的程序占着，只登记成「可选用本程序打开」：\n· " + string.Join("\n· ", plan.SkippedDefaults)
                    : string.Empty;

                AppDialog.Info(this, "已注册到当前用户（HKCU），不需要管理员。\n\n"
                    + FileAssociation.UserHint + extra, "关联 .md 文件");
            }
            catch (Exception ex)
            {
                Log.Error("写注册表失败", ex);
                AppDialog.Error(this, "关联失败：" + ex.Message, "出错了");
            }
        }

        private void Unassoc_Click(object sender, RoutedEventArgs e)
        {
            if (!AppDialog.Confirm(this,
                "只删除本程序自己写的注册表键（MdViewer.md 与扩展名指向），不动其他程序的 ProgId。确定继续吗？",
                "取消关联", "取消关联", "保留", AppDialogIcon.Question))
                return;

            try
            {
                FileAssoc.Unregister();
                RefreshAssoc();
                AppDialog.Info(this, "已经取消关联。", "取消关联");
            }
            catch (Exception ex)
            {
                Log.Error("取消关联失败", ex);
                AppDialog.Error(this, "取消关联失败：" + ex.Message, "出错了");
            }
        }

        // ───────────────────────── 更新 ─────────────────────────

        private void RepoBox_LostFocus(object sender, RoutedEventArgs e)
        {
            string repo = (RepoBox.Text ?? string.Empty).Trim().Trim('/');
            if (string.IsNullOrWhiteSpace(repo)) return;
            if (repo.IndexOf('/') <= 0)
            {
                UpdateStatus.Text = "仓库格式应该是 owner/repo，比如 zhangsan/WadeToolbox。";
                return;
            }

            App.Settings.UpdateRepo = repo;
            App.SaveSettings();
        }

        private CancellationToken ResetUpdateToken()
        {
            if (_updateCts != null)
            {
                try { _updateCts.Cancel(); _updateCts.Dispose(); } catch (Exception) { }
            }
            _updateCts = new CancellationTokenSource();
            return _updateCts.Token;
        }

        private async void CheckUpdate_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                RepoBox_LostFocus(sender, new RoutedEventArgs());

                CheckButton.IsEnabled = false;
                InstallButton.Visibility = Visibility.Collapsed;
                SkipButton.Visibility = Visibility.Collapsed;
                UpdateNotes.Visibility = Visibility.Collapsed;
                DownloadBar.Visibility = Visibility.Collapsed;
                UpdateStatus.Text = "正在检查…";

                CancellationToken token = ResetUpdateToken();
                UpdateResult result = await UpdateChecker.CheckAsync(
                    App.Settings.UpdateRepo, App.VersionText, token);
                if (!IsLoaded || token.IsCancellationRequested) return;

                CheckButton.IsEnabled = true;
                App.Settings.LastUpdateCheck = DateTimeOffset.Now.ToString("o");
                App.SaveSettings();

                if (!string.IsNullOrEmpty(result.Error))
                {
                    UpdateStatus.Text = result.Error;
                    return;
                }

                if (!result.HasUpdate)
                {
                    UpdateStatus.Text = "已经是最新版本（" + App.VersionText + "）。";
                    (Owner as MainWindow)?.HideUpdateBadge();
                    return;
                }

                string date = result.PublishedAt.HasValue
                    ? "　发布于 " + result.PublishedAt.Value.LocalDateTime.ToString("yyyy-MM-dd")
                    : string.Empty;
                UpdateStatus.Text = "发现新版本 " + result.Latest + "（当前 " + App.VersionText + "）" + date;

                if (!string.IsNullOrWhiteSpace(result.Notes))
                {
                    string notes = result.Notes.Trim();
                    if (notes.Length > 800) notes = notes.Substring(0, 800) + "…";
                    UpdateNotes.Text = notes;
                    UpdateNotes.Visibility = Visibility.Visible;
                }

                if (!result.CanDownload)
                {
                    UpdateStatus.Text += "\n这个 Release 里没有 .exe 附件，只能去页面手动下载。";
                    if (!string.IsNullOrEmpty(result.PageUrl))
                        Process.Start(new ProcessStartInfo(result.PageUrl) { UseShellExecute = true });
                    return;
                }

                _pendingUpdate = result;
                InstallButton.Visibility = Visibility.Visible;
                SkipButton.Visibility = Visibility.Visible;
            }
            catch (Exception ex)
            {
                Log.Error("检查更新异常", ex);
                if (IsLoaded)
                {
                    CheckButton.IsEnabled = true;
                    UpdateStatus.Text = "检查更新失败：" + ex.Message;
                }
            }
        }

        private void SkipUpdate_Click(object sender, RoutedEventArgs e)
        {
            if (_pendingUpdate == null) return;
            App.Settings.SkippedVersion = _pendingUpdate.Latest;
            App.SaveSettings();
            (Owner as MainWindow)?.HideUpdateBadge();
            UpdateStatus.Text = "已跳过 " + _pendingUpdate.Latest + "，下次检查不会再提示这个版本。";
            InstallButton.Visibility = Visibility.Collapsed;
            SkipButton.Visibility = Visibility.Collapsed;
        }

        private async void InstallUpdate_Click(object sender, RoutedEventArgs e)
        {
            if (_pendingUpdate == null) return;

            try
            {
                bool isInno = IsInnoInstallation(Environment.ProcessPath);
                string downloadUrl = isInno && !string.IsNullOrEmpty(_pendingUpdate.InstallerAssetUrl)
                    ? _pendingUpdate.InstallerAssetUrl
                    : _pendingUpdate.AssetUrl;
                string assetName = isInno && !string.IsNullOrEmpty(_pendingUpdate.InstallerAssetName)
                    ? _pendingUpdate.InstallerAssetName
                    : _pendingUpdate.AssetName;
                string shaUrl = isInno && !string.IsNullOrEmpty(_pendingUpdate.InstallerSha256Url)
                    ? _pendingUpdate.InstallerSha256Url
                    : _pendingUpdate.Sha256Url;

                if (string.IsNullOrEmpty(downloadUrl) || string.IsNullOrEmpty(assetName))
                {
                    UpdateStatus.Text = "未找到匹配的更新包地址，请前往发布页手动下载。";
                    return;
                }

                string dir = Path.Combine(App.DataDir, "update");
                string staged;
                try
                {
                    Directory.CreateDirectory(dir);
                    staged = Path.Combine(dir, assetName);
                }
                catch (Exception ex)
                {
                    UpdateStatus.Text = "建不了下载目录：" + ex.Message;
                    return;
                }

                CheckButton.IsEnabled = false;
                InstallButton.IsEnabled = false;
                SkipButton.IsEnabled = false;
                DownloadBar.Value = 0;
                DownloadBar.Visibility = Visibility.Visible;
                UpdateStatus.Text = "正在获取校验信息（.sha256）…";

                CancellationToken token = ResetUpdateToken();
                var (expectedSha, shaErr) = await UpdateChecker.FetchSha256Async(shaUrl, assetName, token);
                if (!IsLoaded || token.IsCancellationRequested) return;

                if (string.IsNullOrEmpty(expectedSha))
                {
                    CheckButton.IsEnabled = true;
                    InstallButton.IsEnabled = true;
                    SkipButton.IsEnabled = true;
                    DownloadBar.Visibility = Visibility.Collapsed;
                    UpdateStatus.Text = (shaErr ?? "未提供 .sha256 校验文件") + "，为确保安全已暂停自动安装；可前往发布页手动下载。";
                    return;
                }

                UpdateStatus.Text = "正在下载 " + assetName + "…";

                var progress = new Progress<double>(value =>
                {
                    if (!IsLoaded) return;
                    DownloadBar.Value = value;
                    UpdateStatus.Text = "正在下载… " + (int)Math.Round(value * 100) + "%";
                });

                string error = await UpdateChecker.DownloadAsync(
                    downloadUrl, staged, progress, token, expectedSha);
                if (!IsLoaded || token.IsCancellationRequested) return;

                CheckButton.IsEnabled = true;
                InstallButton.IsEnabled = true;
                SkipButton.IsEnabled = true;
                DownloadBar.Visibility = Visibility.Collapsed;

                if (error != null)
                {
                    UpdateStatus.Text = error;
                    return;
                }

                if (isInno && assetName.IndexOf("-Setup-", StringComparison.OrdinalIgnoreCase) >= 0)
                    LaunchInnoUpdater(staged);
                else
                    ReplaceSelf(staged);
            }
            catch (Exception ex)
            {
                Log.Error("安装更新异常", ex);
                if (IsLoaded)
                {
                    CheckButton.IsEnabled = true;
                    InstallButton.IsEnabled = true;
                    SkipButton.IsEnabled = true;
                    DownloadBar.Visibility = Visibility.Collapsed;
                    UpdateStatus.Text = "下载更新失败：" + ex.Message;
                }
            }
        }

        private static bool IsInnoInstallation(string exePath)
        {
            if (string.IsNullOrWhiteSpace(exePath)) return false;
            try
            {
                string dir = Path.GetDirectoryName(exePath);
                if (string.IsNullOrEmpty(dir)) return false;
                return File.Exists(Path.Combine(dir, "unins000.exe"))
                    || File.Exists(Path.Combine(dir, "MdViewer.Core.dll"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        private void LaunchInnoUpdater(string setupExe)
        {
            if (!AppDialog.Confirm(this,
                "新版本安装包已通过 SHA-256 校验。\n\n将关闭本程序并运行安装程序完成升级（同步更新 CLI 与卸载信息）。确定继续吗？",
                "安装更新", "立即升级", "稍后", AppDialogIcon.Info))
                return;

            try
            {
                Process.Start(new ProcessStartInfo(setupExe)
                {
                    Arguments = "/VERYSILENT /SUPPRESSMSGBOXES /CLOSEAPPLICATIONS /NORESTART",
                    UseShellExecute = true
                });
                Application.Current.Shutdown();
            }
            catch (Exception ex)
            {
                Log.Error("启动安装程序升级失败", ex);
                UpdateStatus.Text = "启动安装包失败：" + ex.Message + "\n\n可手动运行：\n" + setupExe;
            }
        }

        /// <summary>
        /// 把下载好的新 exe 换上去。运行中的 exe 允许重命名（同卷），
        /// 所以顺序是：复制成 .new → 老的改名 .old → 新的就位 → 重启自己。
        /// </summary>
        private void ReplaceSelf(string staged)
        {
            string target = Environment.ProcessPath;
            if (string.IsNullOrEmpty(target))
            {
                UpdateStatus.Text = "拿不到本程序路径，请手动把下载的文件替换过去：\n" + staged;
                return;
            }

            if (!AppDialog.Confirm(this,
                "新版本已下载好。\n\n会关闭本程序、替换文件，然后自动重新打开。确定继续吗？",
                "安装更新", "立即安装", "稍后", AppDialogIcon.Info))
                return;

            string incoming = target + ".new";
            string backup = target + ".old";

            try
            {
                File.Copy(staged, incoming, true);

                if (File.Exists(backup))
                {
                    try { File.Delete(backup); }
                    catch (Exception) { backup = target + "." + DateTime.Now.Ticks + ".old"; }
                }

                File.Move(target, backup);

                try
                {
                    File.Move(incoming, target);
                }
                catch
                {
                    // 新文件没能就位：把旧文件改回去，别让安装目录里没有 exe
                    try { File.Move(backup, target); } catch (Exception) { }
                    throw;
                }

                // 等旧进程释放单实例 Mutex 后再启动新版本；立刻 Start 会被单实例逻辑直接退掉。
                Process.Start(new ProcessStartInfo("cmd.exe")
                {
                    Arguments = "/c timeout /t 2 /nobreak >nul & start \"\" \"" + target + "\"",
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WindowStyle = ProcessWindowStyle.Hidden
                });
                Application.Current.Shutdown();
            }
            catch (Exception ex)
            {
                Log.Error("替换程序文件失败", ex);
                UpdateStatus.Text = "替换失败：" + ex.Message +
                    "\n\n可以手动把下面这个文件复制过去覆盖（需要先关掉本程序）：\n" + staged;
                try { if (File.Exists(incoming)) File.Delete(incoming); } catch (Exception) { }
            }
        }

        // ───────────────────────── 重置 ─────────────────────────

        private void ClearHistory_Click(object sender, RoutedEventArgs e)
        {
            if (!AppDialog.Confirm(this,
                "会清空：最近打开、每篇文档的阅读位置、上次打开的标签。\n\n主题、字体、文件关联、书库目录都不受影响。确定清空吗？",
                "清除历史记录", "清空历史", "取消", AppDialogIcon.Warning, isDanger: true))
                return;

            App.ClearHistory();

            var owner = Owner as MainWindow;
            if (owner != null)
            {
                owner.ApplyHistoryCleared();
                owner.ShowToast("已清除历史记录", "最近打开、阅读位置、标签已清空", App.DataDir);
            }
        }
        private void ClearSnapshots_Click(object sender, RoutedEventArgs e)
        {
            if (!AppDialog.Confirm(this,
                "会删除本地时光机保存的全部文档历史版本快照（数据目录的 snapshots 子目录）。\n\n"
                + "文档正文、最近打开、主题与排版设置都不受影响。确定清空吗？",
                "清理历史版本快照", "清空快照", "取消", AppDialogIcon.Warning, isDanger: true))
                return;

            int removed = VersionSnapshotStore.ClearAll(App.DataDir);
            var owner = Owner as MainWindow;
            if (owner != null)
                owner.ShowToast("已清理历史版本快照", "共删除 " + removed + " 份快照", null);
        }

        /// <summary>
        /// 恢复默认设置。改的是本窗口背后那一个 App.Settings 实例（整体替换），
        /// 所以重置完必须重新 LoadValues，否则界面上还是旧值。
        /// </summary>
        private void ResetSettings_Click(object sender, RoutedEventArgs e)
        {
            if (!AppDialog.Confirm(this,
                "会把外观、阅读、更新相关的设置恢复成默认值。\n\n"
                + "保留：最近打开、每篇的阅读位置、窗口大小。\n"
                + "重置前会把当前设置备份到数据目录。",
                "恢复默认设置", "恢复默认", "取消", AppDialogIcon.Warning, isDanger: true))
                return;

            string backup = App.ResetSettings();

            _loading = true;
            LoadValues();
            _loading = false;
            NotifyOwner();

            // 更新结果、待装的那一版都是重置前那次检查的残留，一并清掉
            _pendingUpdate = null;
            InstallButton.Visibility = Visibility.Collapsed;
            SkipButton.Visibility = Visibility.Collapsed;
            UpdateNotes.Visibility = Visibility.Collapsed;

            var owner = Owner as MainWindow;
            if (owner != null)
                owner.ShowToast("已恢复默认设置",
                    backup == null ? "当前设置已重置" : "重置前的设置备份在 " + Path.GetFileName(backup),
                    App.DataDir);
        }

        // ───────────────────────── 关于 / 杂项 ─────────────────────────

        private void OpenDataDir_Click(object sender, RoutedEventArgs e)
        {
            OpenPath(App.DataDir);
        }

        private void OpenLog_Click(object sender, RoutedEventArgs e)
        {
            OpenPath(Log.FilePath);
        }

        private void OpenPath(string path)
        {
            try
            {
                if (File.Exists(path))
                    Process.Start(new ProcessStartInfo("explorer.exe", "/select,\"" + path + "\"") { UseShellExecute = true });
                else
                    Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                Log.Error("打开路径失败：" + path, ex);
            }
        }

        private void Close_Click(object sender, RoutedEventArgs e)
        {
            Close();
        }

        private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape)
            {
                // 如果当前有 ComboBox 下拉展开，让 Esc 先关下拉框，别直接关掉整个设置窗
                if (LightThemeBox.IsDropDownOpen || DarkThemeBox.IsDropDownOpen
                    || FontBodyBox.IsDropDownOpen || FontCodeBox.IsDropDownOpen
                    || FontHeadingBox.IsDropDownOpen || ReadRateBox.IsDropDownOpen
                    || SkinFileBox.IsDropDownOpen || TocMaxLevelBox.IsDropDownOpen)
                {
                    return;
                }
                Close();
                e.Handled = true;
            }
        }
    }
}
