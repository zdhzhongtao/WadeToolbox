using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using EdgeIconFusion.Core;
using Microsoft.Win32;
using SkiaSharp;

namespace EdgeIconFusion
{
    public partial class MainWindow : Window
    {
        private static readonly int[] PreviewSizes = { 256, 64, 48, 40, 32, 24, 20, 16 };
        private static readonly SolidColorBrush LightBackdropBrush = CreateFrozenBrush(0xF8, 0xFA, 0xFC);
        private static readonly SolidColorBrush DarkBackdropBrush = CreateFrozenBrush(0x18, 0x18, 0x1B);

        private readonly ObservableCollection<EdgeProfile> _profiles = new ObservableCollection<EdgeProfile>();
        private readonly Dictionary<int, BitmapSource> _previewBitmaps = new Dictionary<int, BitmapSource>();
        private readonly DispatcherTimer _saveDebounceTimer;

        private LoadedIcon _icon;
        private string _iconPath = string.Empty;
        private string _iconDisplayName = string.Empty;
        private bool _suppressProfileEvents;
        private bool _suppressOptionEvents = true;
        private bool _busy;
        private int _lastRenderedScalePercent = -1;
        private string _profileWarning = string.Empty;
        private string _lastResultTargetPath = string.Empty;
        private string _loadedProfileIconPath = string.Empty;
        private long _loadedProfileIconTicks;
        private bool _profileDirExists;
        private bool _profileHasBackup;
        private bool _hasPendingSettingsSave;
        private readonly string _userDataDir;

        public MainWindow()
        {
            InitializeComponent();
            string customUserData = App.StartupOptions?.UserDataDir;
            _userDataDir = string.IsNullOrWhiteSpace(customUserData) ? null : customUserData.Trim();
            DataDirText.Text = "数据目录：" + IconFusionPaths.DataDir;

            _saveDebounceTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(350) };
            _saveDebounceTimer.Tick += SaveDebounceTimer_Tick;

            LoadSettingsToUi();

            SourceInitialized += MainWindow_SourceInitialized;
            Loaded += MainWindow_Loaded;
            Closed += MainWindow_Closed;
        }

        private static SolidColorBrush CreateFrozenBrush(byte r, byte g, byte b)
        {
            var brush = new SolidColorBrush(Color.FromRgb(r, g, b));
            brush.Freeze();
            return brush;
        }

        private void MainWindow_SourceInitialized(object sender, EventArgs e)
        {
            bool dark = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);
            App.ApplyWindowDarkTitleBar(this, dark);
        }

        private void MainWindow_Loaded(object sender, RoutedEventArgs e)
        {
            RefreshEdgeRunningState();
            RefreshProfiles();

            CommandLineOptions opts = App.StartupOptions;
            if (opts != null && !string.IsNullOrWhiteSpace(opts.ProfileDirectory))
            {
                SelectProfileDirectory(opts.ProfileDirectory);
            }
            if (opts != null && !string.IsNullOrWhiteSpace(opts.ProjectName))
            {
                Title = "Edge 图标融合 — " + opts.ProjectName.Trim();
            }

            if (opts != null && !string.IsNullOrWhiteSpace(opts.InputPath) && File.Exists(opts.InputPath))
            {
                LoadIcon(opts.InputPath);
            }
            else if (!string.IsNullOrWhiteSpace(App.Settings.LastSourcePath) && File.Exists(App.Settings.LastSourcePath))
            {
                LoadIcon(App.Settings.LastSourcePath);
            }

            UpdateActionState();
        }

        private void MainWindow_Closed(object sender, EventArgs e)
        {
            _saveDebounceTimer.Stop();
            SaveSettingsFromUi();
            DisposeIcon();
            ClearPreviews();
        }

        private void LoadSettingsToUi()
        {
            IconFusionSettings s = App.Settings;
            _suppressOptionEvents = true;
            try
            {
                PlateCheck.IsChecked = s.UsePlate;
                TrimCheck.IsChecked = s.TrimTransparent;
                PictureCheck.IsChecked = s.OverwriteProfilePicturePng;
                double pct = Math.Round(IconFusionSettingsStore.NormalizeScale(s.BadgeScale) * 100.0);
                ScaleSlider.Value = Math.Max(ScaleSlider.Minimum, Math.Min(ScaleSlider.Maximum, pct));
                int intPct = (int)Math.Round(ScaleSlider.Value);
                _lastRenderedScalePercent = intPct;
                ScaleValueText.Text = intPct + "%";
                UpdateScalePresetChips(intPct);
            }
            finally
            {
                _suppressOptionEvents = false;
            }
            UpdateThemeButtonLabel();
            ApplyPreviewBackdrop(s.PreviewBackdrop);
        }

        private void SaveDebounceTimer_Tick(object sender, EventArgs e)
        {
            _saveDebounceTimer.Stop();
            if (_hasPendingSettingsSave)
            {
                _hasPendingSettingsSave = false;
                SaveSettingsFromUi();
            }
        }

        private void ScheduleSaveSettings()
        {
            _hasPendingSettingsSave = true;
            _saveDebounceTimer.Stop();
            _saveDebounceTimer.Start();
        }

        private void SaveSettingsFromUi()
        {
            _hasPendingSettingsSave = false;
            IconFusionSettings s = App.Settings;
            s.UsePlate = PlateCheck.IsChecked == true;
            s.TrimTransparent = TrimCheck.IsChecked == true;
            s.OverwriteProfilePicturePng = PictureCheck.IsChecked == true;
            s.BadgeScale = IconFusionSettingsStore.NormalizeScale(ScaleSlider.Value / 100.0);
            s.LastSourcePath = _iconPath ?? string.Empty;
            EdgeProfile selected = ProfileCombo.SelectedItem as EdgeProfile;
            string profileDir = (ProfileDirBox.Text ?? string.Empty).Trim();
            s.LastProfileDirectory = profileDir.Length > 0 ? profileDir : (selected?.DirectoryName ?? string.Empty);
            App.SaveSettings();
        }

        private void UpdateThemeButtonLabel()
        {
            bool dark = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);
            ThemeButtonText.Text = dark ? "浅色模式" : "深色模式";
            string iconKey = dark ? "IconSun" : "IconMoon";
            if (Application.Current?.TryFindResource(iconKey) is Geometry geo)
            {
                ThemeIconPath.Data = geo;
            }
        }

        private void ThemeButton_Click(object sender, RoutedEventArgs e)
        {
            bool dark = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);
            App.Settings.Theme = dark ? "light" : "dark";
            App.ApplyTheme(Theme.Get(App.Settings.Theme));
            UpdateThemeButtonLabel();
            ApplyPreviewBackdrop(App.Settings.PreviewBackdrop);
            ScheduleSaveSettings();
        }

        private IconRenderOptions CurrentOptions()
        {
            return new IconRenderOptions
            {
                UsePlate = PlateCheck.IsChecked == true,
                TrimTransparent = TrimCheck.IsChecked == true,
                BadgeScale = Math.Round(ScaleSlider.Value) / 100.0
            };
        }

        // ───────────────────────── 预览背景 & 预设 ─────────────────────────

        private void BackdropBtn_Click(object sender, RoutedEventArgs e)
        {
            if (sender is Button btn && btn.CommandParameter is string mode)
            {
                App.Settings.PreviewBackdrop = IconFusionSettingsStore.NormalizeBackdrop(mode);
                ApplyPreviewBackdrop(App.Settings.PreviewBackdrop);
                ScheduleSaveSettings();
            }
        }

        private void ApplyPreviewBackdrop(string mode)
        {
            string normalized = IconFusionSettingsStore.NormalizeBackdrop(mode);
            BackdropCheckerBtn.Tag = normalized == "checker" ? "Active" : null;
            BackdropLightBtn.Tag = normalized == "light" ? "Active" : null;
            BackdropDarkBtn.Tag = normalized == "dark" ? "Active" : null;

            Border[] targets =
            {
                HeroPreviewBox, BeforeCompareBox, AfterCompareBox,
                Box64, Box48, Box40, Box32, Box24, Box20, Box16
            };

            foreach (Border box in targets)
            {
                if (box == null) continue;
                if (normalized == "light")
                    box.Background = LightBackdropBrush;
                else if (normalized == "dark")
                    box.Background = DarkBackdropBrush;
                else
                    box.SetResourceReference(Border.BackgroundProperty, "ThemeCheckerBrush");
            }
        }

        private void UpdateScalePresetChips(int percent)
        {
            if (ScalePreset35 != null) ScalePreset35.Tag = percent == 35 ? "Active" : null;
            if (ScalePreset50 != null) ScalePreset50.Tag = percent == 50 ? "Active" : null;
            if (ScalePreset65 != null) ScalePreset65.Tag = percent == 65 ? "Active" : null;
        }

        private void ScalePreset_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            if (sender is Button btn && int.TryParse(btn.CommandParameter as string, out int pct))
            {
                ScaleSlider.Value = pct;
            }
        }

        private void ResetOptionsBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            _suppressOptionEvents = true;
            try
            {
                PlateCheck.IsChecked = true;
                TrimCheck.IsChecked = true;
                ScaleSlider.Value = 50;
                _lastRenderedScalePercent = 50;
                ScaleValueText.Text = "50%";
                UpdateScalePresetChips(50);
            }
            finally
            {
                _suppressOptionEvents = false;
            }
            RenderPreviews();
            ScheduleSaveSettings();
            SetStatus("已重置为默认合成选项（白色底板开、自动裁剪开、角标 50%）。");
        }

        // ───────────────────────── Edge 进程状态 ─────────────────────────

        private bool RefreshEdgeRunningState()
        {
            bool running = false;
            try
            {
                Process[] procs = Process.GetProcessesByName("msedge");
                running = procs.Length > 0;
                foreach (Process p in procs) p.Dispose();
            }
            catch { }

            if (running)
            {
                EdgeStateBadge.SetResourceReference(Border.BackgroundProperty, "ThemeWarningBg");
                EdgeStateBadge.SetResourceReference(Border.BorderBrushProperty, "ThemeWarningBorder");
                EdgeStateDot.SetResourceReference(System.Windows.Shapes.Shape.FillProperty, "ThemeWarning");
                EdgeStateText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                EdgeStateText.Text = "Edge 运行中";
            }
            else
            {
                EdgeStateBadge.SetResourceReference(Border.BackgroundProperty, "ThemeSuccessBg");
                EdgeStateBadge.SetResourceReference(Border.BorderBrushProperty, "ThemeSuccessBorder");
                EdgeStateDot.SetResourceReference(System.Windows.Shapes.Shape.FillProperty, "ThemeSuccess");
                EdgeStateText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeSuccess");
                EdgeStateText.Text = "Edge 未运行";
            }
            return running;
        }

        private void EdgeStateBadge_MouseLeftButtonUp(object sender, MouseButtonEventArgs e)
        {
            if (_busy) return;
            bool running = RefreshEdgeRunningState();
            RefreshProfiles();
            SetStatus(running
                ? $"已刷新：检测到 Edge 正在运行（共 {_profiles.Count} 个 Profile），替换后需完全重启 Edge。"
                : $"已刷新：Edge 未运行（共 {_profiles.Count} 个 Profile），可直接替换图标。");
        }

        // ───────────────────────── Profile 列表 ─────────────────────────

        private void RefreshProfiles()
        {
            string previousDir = (ProfileDirBox.Text ?? string.Empty).Trim();
            EdgeProfile previous = ProfileCombo.SelectedItem as EdgeProfile;
            if (previousDir.Length == 0 && previous != null) previousDir = previous.DirectoryName;

            IReadOnlyList<EdgeProfile> profiles = EdgeProfileService.ReadProfiles(out string warning, _userDataDir);
            _profileWarning = warning ?? string.Empty;

            _suppressProfileEvents = true;
            try
            {
                _profiles.Clear();
                foreach (EdgeProfile p in profiles) _profiles.Add(p);
                ProfileCombo.ItemsSource = _profiles;

                string want = previousDir.Length > 0 ? previousDir : App.Settings.LastProfileDirectory;
                EdgeProfile match = _profiles.FirstOrDefault(p => string.Equals(p.DirectoryName, want, StringComparison.OrdinalIgnoreCase));
                if (match == null && _profiles.Count > 0) match = _profiles[0];
                if (match != null)
                {
                    ProfileCombo.SelectedItem = match;
                    ProfileDirBox.Text = match.DirectoryName;
                }
                else if (want.Length > 0)
                {
                    ProfileDirBox.Text = want;
                }
                else
                {
                    ProfileDirBox.Text = string.Empty;
                }
            }
            finally
            {
                _suppressProfileEvents = false;
            }

            UpdateProfileTarget();
            UpdateActionState();
        }

        private void RefreshProfilesBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            RefreshEdgeRunningState();
            RefreshProfiles();
            SetStatus(string.IsNullOrWhiteSpace(GetCurrentProfileDirectory())
                ? "未找到 Edge Profile" + (string.IsNullOrWhiteSpace(_profileWarning) ? "。" : "：" + _profileWarning)
                : $"已刷新 Edge Profile（{_profiles.Count} 个）。");
        }

        private void ProfileCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_suppressProfileEvents) return;
            if (ProfileCombo.SelectedItem is EdgeProfile p)
            {
                _suppressProfileEvents = true;
                try { ProfileDirBox.Text = p.DirectoryName; }
                finally { _suppressProfileEvents = false; }
            }
            UpdateProfileTarget();
            UpdateActionState();
            ScheduleSaveSettings();
        }

        private void ProfileDirBox_TextChanged(object sender, TextChangedEventArgs e)
        {
            if (_suppressProfileEvents) return;
            string text = (ProfileDirBox.Text ?? string.Empty).Trim();
            _suppressProfileEvents = true;
            try
            {
                EdgeProfile match = _profiles.FirstOrDefault(p => string.Equals(p.DirectoryName, text, StringComparison.OrdinalIgnoreCase));
                ProfileCombo.SelectedItem = match;
            }
            finally
            {
                _suppressProfileEvents = false;
            }
            UpdateProfileTarget();
            UpdateActionState();
            ScheduleSaveSettings();
        }

        private string GetCurrentProfileDirectory()
        {
            return (ProfileDirBox.Text ?? string.Empty).Trim();
        }

        private void SelectProfileDirectory(string directory)
        {
            string dir = (directory ?? string.Empty).Trim();
            if (dir.Length == 0) return;
            EdgeProfile match = _profiles.FirstOrDefault(p => string.Equals(p.DirectoryName, dir, StringComparison.OrdinalIgnoreCase));
            _suppressProfileEvents = true;
            try
            {
                if (match != null) ProfileCombo.SelectedItem = match;
                ProfileDirBox.Text = match != null ? match.DirectoryName : dir;
            }
            finally
            {
                _suppressProfileEvents = false;
            }
            UpdateProfileTarget();
            UpdateActionState();
        }

        private void UpdateProfileTarget()
        {
            _profileDirExists = false;
            _profileHasBackup = false;

            string dir = GetCurrentProfileDirectory();
            if (dir.Length == 0)
            {
                ProfileTargetText.Text = string.IsNullOrWhiteSpace(_profileWarning)
                    ? "尚未选择 Edge Profile。"
                    : _profileWarning;
                ProfileTargetText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                LoadCurrentProfileIconPreview(null, "当前 Profile");
                return;
            }

            if (!EdgeProfileService.IsSafeProfileDirectoryName(dir))
            {
                ProfileTargetText.Text = "Profile 目录名非法：" + dir;
                ProfileTargetText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                LoadCurrentProfileIconPreview(null, "目录非法");
                return;
            }

            string iconPath;
            try { iconPath = EdgeProfileService.IconPathFor(_userDataDir, dir); }
            catch (Exception ex)
            {
                ProfileTargetText.Text = ex.Message;
                ProfileTargetText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                LoadCurrentProfileIconPreview(null, "路径无效");
                return;
            }

            string profileDir = Path.GetDirectoryName(iconPath) ?? string.Empty;
            _profileDirExists = Directory.Exists(profileDir);
            _profileHasBackup = EdgeProfileService.HasOriginalBackup(dir);
            bool iconExists = _profileDirExists && File.Exists(iconPath);
            string state = _profileDirExists
                ? (iconExists ? "已存在，将被替换" : "目录存在，尚无 Edge Profile.ico，将新建")
                : "⚠ 目录不存在，请检查 Profile 目录名";
            ProfileTargetText.Text = iconPath + Environment.NewLine + state + (_profileHasBackup ? "　·　可恢复原图标" : string.Empty);
            ProfileTargetText.SetResourceReference(TextBlock.ForegroundProperty, _profileDirExists ? "ThemeTextSecondary" : "ThemeDanger");

            EdgeProfile match = _profiles.FirstOrDefault(p => string.Equals(p.DirectoryName, dir, StringComparison.OrdinalIgnoreCase));
            string label = match != null && !string.IsNullOrWhiteSpace(match.DisplayName)
                ? match.DisplayName
                : dir;
            LoadCurrentProfileIconPreview(iconExists ? iconPath : null, label);
        }

        private void LoadCurrentProfileIconPreview(string icoPath, string label)
        {
            BeforeLabelText.Text = string.IsNullOrWhiteSpace(label) ? "当前 Profile" : label;
            if (string.IsNullOrWhiteSpace(icoPath) || !File.Exists(icoPath))
            {
                _loadedProfileIconPath = string.Empty;
                _loadedProfileIconTicks = 0;
                CurrentProfilePreview.Source = null;
                BeforePlaceholder.Text = "无原图";
                BeforePlaceholder.Visibility = Visibility.Visible;
                return;
            }

            try
            {
                long ticks = File.GetLastWriteTimeUtc(icoPath).Ticks;
                if (string.Equals(_loadedProfileIconPath, icoPath, StringComparison.OrdinalIgnoreCase)
                    && _loadedProfileIconTicks == ticks
                    && CurrentProfilePreview.Source != null)
                {
                    return;
                }

                byte[] bytes;
                using (var fs = new FileStream(icoPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                {
                    if (fs.Length == 0 || fs.Length > 16 * 1024 * 1024)
                    {
                        _loadedProfileIconPath = string.Empty;
                        _loadedProfileIconTicks = 0;
                        CurrentProfilePreview.Source = null;
                        BeforePlaceholder.Text = "无原图";
                        BeforePlaceholder.Visibility = Visibility.Visible;
                        return;
                    }
                    bytes = new byte[fs.Length];
                    int read = 0;
                    while (read < bytes.Length)
                    {
                        int n = fs.Read(bytes, read, bytes.Length - read);
                        if (n <= 0) break;
                        read += n;
                    }
                }

                using (LoadedIcon existing = IconImageLoader.LoadBytes(bytes, icoPath))
                {
                    CurrentProfilePreview.Source = ToBitmapSource(existing.Bitmap);
                    BeforePlaceholder.Visibility = Visibility.Collapsed;
                    _loadedProfileIconPath = icoPath;
                    _loadedProfileIconTicks = ticks;
                }
            }
            catch
            {
                _loadedProfileIconPath = string.Empty;
                _loadedProfileIconTicks = 0;
                CurrentProfilePreview.Source = null;
                BeforePlaceholder.Text = "无法预览";
                BeforePlaceholder.Visibility = Visibility.Visible;
            }
        }

        // ───────────────────────── 图标加载、拖拽、剪贴板粘贴与预览 ─────────────────────────

        private void BrowseIconBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            var dlg = new OpenFileDialog
            {
                Title = "选择源图标（SVG / ICO / PNG / JPG / BMP / GIF / WebP）",
                Filter = IconImageLoader.FileDialogFilter,
                CheckFileExists = true
            };
            if (!string.IsNullOrWhiteSpace(_iconPath) && File.Exists(_iconPath))
            {
                try { dlg.InitialDirectory = Path.GetDirectoryName(_iconPath); } catch { }
            }
            if (dlg.ShowDialog(this) == true && !string.IsNullOrWhiteSpace(dlg.FileName))
            {
                LoadIcon(dlg.FileName);
            }
        }

        private void PasteIconBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            TryLoadFromClipboard();
        }

        private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (_busy) return;
            if (e.Key == Key.V && (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control)
            {
                // 如果焦点在可编辑文本框内，保留默认文本粘贴
                if (Keyboard.FocusedElement is TextBox tb && !tb.IsReadOnly)
                    return;

                if (TryLoadFromClipboard())
                    e.Handled = true;
            }
        }

        private bool TryLoadFromClipboard()
        {
            try
            {
                if (Clipboard.ContainsFileDropList())
                {
                    var files = Clipboard.GetFileDropList();
                    foreach (string f in files)
                    {
                        if (!string.IsNullOrWhiteSpace(f) && File.Exists(f))
                        {
                            LoadIcon(f);
                            return true;
                        }
                    }
                }

                if (Clipboard.ContainsImage())
                {
                    BitmapSource img = Clipboard.GetImage();
                    if (img != null)
                    {
                        LoadFromBitmapSource(img);
                        return true;
                    }
                }

                SetStatus("剪贴板中没有可用的图片或图标文件。");
                return false;
            }
            catch (Exception ex)
            {
                ShowResult(false, "粘贴剪贴板失败", ex.Message);
                IconFusionLog.Error("粘贴剪贴板异常", ex);
                SetStatus("粘贴失败：" + ex.Message);
                return false;
            }
        }

        private void LoadFromBitmapSource(BitmapSource source)
        {
            try
            {
                var converted = new FormatConvertedBitmap(source, PixelFormats.Pbgra32, null, 0);
                int w = converted.PixelWidth;
                int h = converted.PixelHeight;
                int stride = w * 4;
                using (var skBitmap = new SKBitmap(new SKImageInfo(w, h, SKColorType.Bgra8888, SKAlphaType.Premul)))
                {
                    converted.CopyPixels(new Int32Rect(0, 0, w, h), skBitmap.GetPixels(), skBitmap.ByteCount, stride);
                    LoadedIcon loaded = IconImageLoader.LoadFromBitmap(skBitmap, "剪贴板");
                    ApplyLoadedIcon(loaded, string.Empty, "剪贴板图片");
                }
            }
            catch (IconFusionException ex)
            {
                ReportLoadFailure(ex.Message, ex, "剪贴板");
            }
            catch (Exception ex)
            {
                ReportLoadFailure(ex.Message, ex, "剪贴板");
            }
            finally
            {
                UpdateActionState();
            }
        }

        private void Window_DragEnter(object sender, DragEventArgs e)
        {
            if (!_busy && e.Data.GetDataPresent(DataFormats.FileDrop))
            {
                DragOverlay.Visibility = Visibility.Visible;
            }
        }

        private void Window_DragOver(object sender, DragEventArgs e)
        {
            bool canDrop = !_busy && e.Data.GetDataPresent(DataFormats.FileDrop);
            e.Effects = canDrop ? DragDropEffects.Copy : DragDropEffects.None;
            DragOverlay.Visibility = canDrop ? Visibility.Visible : Visibility.Collapsed;
            e.Handled = true;
        }

        private void Window_DragLeave(object sender, DragEventArgs e)
        {
            DragOverlay.Visibility = Visibility.Collapsed;
        }

        private void Window_Drop(object sender, DragEventArgs e)
        {
            DragOverlay.Visibility = Visibility.Collapsed;
            if (_busy) return;
            if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
            string[] files = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (files == null || files.Length == 0) return;
            string first = files.FirstOrDefault(File.Exists);
            if (string.IsNullOrEmpty(first)) return;
            LoadIcon(first);
        }

        private void LoadIcon(string path)
        {
            try
            {
                LoadedIcon loaded = IconImageLoader.Load(path);
                string fullPath = Path.GetFullPath(path);
                ApplyLoadedIcon(loaded, fullPath, Path.GetFileName(fullPath));
            }
            catch (IconFusionException ex)
            {
                ReportLoadFailure(ex.Message, ex, path);
            }
            catch (Exception ex)
            {
                ReportLoadFailure(ex.Message, ex, path);
            }
            finally
            {
                UpdateActionState();
            }
        }

        private void ApplyLoadedIcon(LoadedIcon loaded, string fullPath, string displayName)
        {
            DisposeIcon();
            ClearPreviews();

            _icon = loaded;
            _iconPath = fullPath ?? string.Empty;
            _iconDisplayName = string.IsNullOrWhiteSpace(displayName) ? "未命名图标" : displayName;

            string info = $"{_iconDisplayName} · {loaded.FormatLabel} · 原始 {loaded.OriginalWidth}×{loaded.OriginalHeight} · 内容 {loaded.ContentBounds.Width}×{loaded.ContentBounds.Height}";
            IconPathBox.Text = _iconPath.Length > 0 ? _iconPath : "（来自剪贴板）";
            IconPathBox.ToolTip = _iconPath.Length > 0 ? _iconPath : "当前源图标来自剪贴板";
            IconInfoText.Text = info;
            IconInfoText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");

            SourceThumb.Source = ToBitmapSource(loaded.Bitmap);
            SourceThumbPlaceholder.Visibility = Visibility.Collapsed;
            SourceNameText.Text = _iconDisplayName;
            SourceMetaText.Text = $"{loaded.FormatLabel} · 原始 {loaded.OriginalWidth}×{loaded.OriginalHeight} → 规范化 {loaded.Width}×{loaded.Height} · 内容 {loaded.ContentBounds.Width}×{loaded.ContentBounds.Height}";

            ResultBanner.Visibility = Visibility.Collapsed;
            PreviewPlaceholder.Visibility = Visibility.Collapsed;
            AfterPlaceholder.Visibility = Visibility.Collapsed;

            RenderPreviews();
            SetStatus("图标已加载，预览已更新。");
            ScheduleSaveSettings();
        }

        private void ReportLoadFailure(string message, Exception ex, string source)
        {
            IconInfoText.Text = "加载失败：" + message;
            IconInfoText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
            ShowResult(false, "无法加载图标", message);
            IconFusionLog.Error("加载图标失败：" + source, ex);
            SetStatus("加载图标失败：" + message);
        }

        private void DisposeIcon()
        {
            if (_icon != null)
            {
                _icon.Dispose();
                _icon = null;
            }
        }

        private void ClearPreviews()
        {
            _previewBitmaps.Clear();
            Preview256.Source = null;
            CompareNewPreview.Source = null;
            TaskbarLightIcon.Source = null;
            TaskbarDarkIcon.Source = null;
            Preview64.Source = null;
            Preview48.Source = null;
            Preview40.Source = null;
            Preview32.Source = null;
            Preview24.Source = null;
            Preview20.Source = null;
            Preview16.Source = null;
            SourceThumb.Source = null;
            SourceThumbPlaceholder.Visibility = Visibility.Visible;
            PreviewPlaceholder.Visibility = Visibility.Visible;
            AfterPlaceholder.Visibility = Visibility.Visible;
        }

        private void RenderPreviews()
        {
            if (_icon == null) return;
            IconRenderOptions options = CurrentOptions();
            try
            {
                _previewBitmaps.Clear();
                foreach (int size in PreviewSizes)
                {
                    using (SKBitmap bitmap = EdgeIconComposer.Compose(_icon, size, options))
                    {
                        _previewBitmaps[size] = ToBitmapSource(bitmap);
                    }
                }

                BitmapSource p256 = _previewBitmaps.TryGetValue(256, out BitmapSource b256) ? b256 : null;
                BitmapSource p64 = _previewBitmaps.TryGetValue(64, out BitmapSource b64) ? b64 : null;
                BitmapSource p32 = _previewBitmaps.TryGetValue(32, out BitmapSource b32) ? b32 : null;

                Preview256.Source = p256;
                CompareNewPreview.Source = p64 ?? p256;
                TaskbarLightIcon.Source = p32 ?? p64;
                TaskbarDarkIcon.Source = p32 ?? p64;
                Preview64.Source = p64;
                Preview48.Source = _previewBitmaps.TryGetValue(48, out BitmapSource b48) ? b48 : null;
                Preview40.Source = _previewBitmaps.TryGetValue(40, out BitmapSource b40) ? b40 : null;
                Preview32.Source = p32;
                Preview24.Source = _previewBitmaps.TryGetValue(24, out BitmapSource b24) ? b24 : null;
                Preview20.Source = _previewBitmaps.TryGetValue(20, out BitmapSource b20) ? b20 : null;
                Preview16.Source = _previewBitmaps.TryGetValue(16, out BitmapSource b16) ? b16 : null;

                int scalePct = (int)Math.Round(options.EffectiveScale * 100);
                PreviewInfoText.Text = $"将生成 16 / 20 / 24 / 32 / 40 / 48 / 64 / 256 共 8 个尺寸的多分辨率 ICO（白色底板：{(options.UsePlate ? "开" : "关")}，透明裁剪：{(options.TrimTransparent ? "开" : "关")}，角标比例：{scalePct}%）。";
            }
            catch (Exception ex)
            {
                ShowResult(false, "预览失败", ex.Message);
                IconFusionLog.Error("渲染预览失败", ex);
            }
        }

        /// <summary>直接从 SKBitmap(Bgra8888/Premul) 内存构造冻结的 WPF BitmapSource，省去 PNG 编解码开销。</summary>
        private static BitmapSource ToBitmapSource(SKBitmap bitmap)
        {
            if (bitmap == null) return null;
            int w = bitmap.Width;
            int h = bitmap.Height;
            BitmapSource source = BitmapSource.Create(
                w, h, 96, 96,
                PixelFormats.Pbgra32, null,
                bitmap.GetPixels(), bitmap.ByteCount, bitmap.RowBytes);
            source.Freeze();
            return source;
        }

        private void Option_Changed(object sender, RoutedEventArgs e)
        {
            if (_suppressOptionEvents) return;
            RenderPreviews();
            ScheduleSaveSettings();
        }

        private void PictureCheck_Changed(object sender, RoutedEventArgs e)
        {
            if (_suppressOptionEvents) return;
            ScheduleSaveSettings();
        }

        private void ScaleSlider_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
        {
            int pct = (int)Math.Round(ScaleSlider.Value);
            if (ScaleValueText != null)
                ScaleValueText.Text = pct + "%";
            if (ScalePreset35 != null)
                UpdateScalePresetChips(pct);

            if (_suppressOptionEvents) return;
            if (pct == _lastRenderedScalePercent) return;
            _lastRenderedScalePercent = pct;

            RenderPreviews();
            ScheduleSaveSettings();
        }

        // ───────────────────────── 生成、替换、导出、恢复 ─────────────────────────

        private void UpdateActionState()
        {
            bool hasIcon = _icon != null;
            string profileDir = GetCurrentProfileDirectory();
            bool profileLooksUsable = profileDir.Length > 0
                && EdgeProfileService.IsSafeProfileDirectoryName(profileDir)
                && _profileDirExists;

            bool idle = !_busy;
            ApplyBtn.IsEnabled = idle && hasIcon && profileLooksUsable;
            ExportBtn.IsEnabled = idle && hasIcon;
            RestoreBtn.IsEnabled = idle && profileLooksUsable && _profileHasBackup;
            RefreshProfilesBtn.IsEnabled = idle;
            BrowseIconBtn.IsEnabled = idle;
            PasteIconBtn.IsEnabled = idle;
            ProfileCombo.IsEnabled = idle;
            ProfileDirBox.IsEnabled = idle;
            PlateCheck.IsEnabled = idle;
            TrimCheck.IsEnabled = idle;
            ScaleSlider.IsEnabled = idle;
            PictureCheck.IsEnabled = idle;
            ResetOptionsBtn.IsEnabled = idle;
            ScalePreset35.IsEnabled = idle;
            ScalePreset50.IsEnabled = idle;
            ScalePreset65.IsEnabled = idle;

            ApplyHintText.Text = hasIcon
                ? "替换前会自动备份到 " + EdgeProfileService.DefaultBackupRoot + "（首次备份可随时一键恢复）。"
                : "请先在步骤 1 选择、拖拽或粘贴源图标。";
        }

        private string SafeIconPath(string profileDirectory)
        {
            try { return EdgeProfileService.IconPathFor(_userDataDir, profileDirectory); }
            catch { return string.Empty; }
        }

        private async void ApplyBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy || _icon == null) return;
            string profileDir = GetCurrentProfileDirectory();
            if (!EdgeProfileService.IsSafeProfileDirectoryName(profileDir))
            {
                ShowResult(false, "Profile 目录名非法", "只需填写目录名（如 Default、Profile 1），不要包含路径分隔符或保留名称。");
                return;
            }
            string targetPath = SafeIconPath(profileDir);
            string targetDir = Path.GetDirectoryName(targetPath) ?? string.Empty;
            if (!Directory.Exists(targetDir))
            {
                ShowResult(false, "找不到 Edge Profile 目录", targetDir);
                return;
            }

            string profileDisplay = profileDir;
            EdgeProfile match = _profiles.FirstOrDefault(p => string.Equals(p.DirectoryName, profileDir, StringComparison.OrdinalIgnoreCase));
            if (match != null && !string.IsNullOrWhiteSpace(match.DisplayName)) profileDisplay = profileDir + " · " + match.DisplayName;

            bool edgeRunning = RefreshEdgeRunningState();
            bool overwritePicture = PictureCheck.IsChecked == true;
            bool pictureExists = File.Exists(EdgeProfileService.PicturePathFor(_userDataDir, profileDir));
            string edgeHint = edgeRunning
                ? "检测到 Microsoft Edge 正在运行，建议先完全退出 Edge，或替换后彻底重启 Edge 生效。"
                : "当前未检测到 Edge 进程，可直接替换。";
            string confirmText = $"即将把合成好的 Edge 图标写入：\n{targetPath}\n"
                + (overwritePicture && pictureExists ? $"并同步替换头像 PNG：{EdgeProfileService.PictureFileName}（首次覆盖也会备份原图）\n" : string.Empty)
                + $"\nProfile：{profileDisplay}\n原图标会自动备份，可随时点「恢复原图标」。\n{edgeHint}\n\n确认继续吗？";
            MessageBoxResult confirm = MessageBox.Show(this, confirmText, "确认替换 Edge Profile 图标",
                MessageBoxButton.OKCancel, MessageBoxImage.Question);
            if (confirm != MessageBoxResult.OK) return;

            LoadedIcon iconSnapshot = _icon;
            IconRenderOptions options = CurrentOptions();
            string userDataDir = _userDataDir;

            SetBusy(true, "正在生成并写入 Edge Profile 图标…");
            try
            {
                ApplyIconResult result = await Task.Run(() =>
                {
                    byte[] ico = EdgeIconComposer.BuildIco(iconSnapshot, options);
                    byte[] png = overwritePicture && pictureExists
                        ? EdgeIconComposer.RenderPng(iconSnapshot, 640, options)
                        : null;
                    return EdgeProfileService.ApplyToProfile(ico, userDataDir, profileDir, png);
                });

                string detail = result.TargetPath;
                if (!string.IsNullOrEmpty(result.BackupPath)) detail += "\n备份：" + result.BackupPath;
                if (result.PictureRewritten) detail += "\n头像 PNG 已同步替换（原图已备份）。";
                if (!string.IsNullOrEmpty(result.Message) && result.Message.IndexOf("失败", StringComparison.Ordinal) >= 0) detail += "\n" + result.Message;
                ShowResult(true, "已替换 Edge Profile 图标", detail, result.TargetPath);
                IconFusionLog.Info("已替换 Profile=" + profileDir + " 目标=" + result.TargetPath);
                SetStatus("已写入 " + result.TargetPath + "，完全重启 Edge 后生效。");
            }
            catch (IconFusionException ex)
            {
                ShowResult(false, "替换失败", ex.Message);
                IconFusionLog.Error("替换 Edge 图标失败", ex);
                SetStatus("替换失败：" + ex.Message);
            }
            catch (Exception ex)
            {
                ShowResult(false, "替换失败", ex.Message);
                IconFusionLog.Error("替换 Edge 图标异常", ex);
                SetStatus("替换失败：" + ex.Message);
            }
            finally
            {
                SetBusy(false, null);
                UpdateProfileTarget();
                UpdateActionState();
            }
        }

        private async void ExportBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy || _icon == null) return;
            string baseName = string.IsNullOrWhiteSpace(_iconPath) ? "Edge Profile" : Path.GetFileNameWithoutExtension(_iconPath);
            if (string.IsNullOrWhiteSpace(baseName)) baseName = "Edge Profile";
            string initialDir = App.Settings.LastExportDirectory;
            if (string.IsNullOrWhiteSpace(initialDir) || !Directory.Exists(initialDir))
                initialDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);

            var dlg = new SaveFileDialog
            {
                Title = "导出多尺寸 ICO 文件",
                Filter = "Windows 图标 (*.ico)|*.ico",
                DefaultExt = ".ico",
                FileName = baseName + ".ico",
                InitialDirectory = initialDir
            };
            if (dlg.ShowDialog(this) != true || string.IsNullOrWhiteSpace(dlg.FileName)) return;

            LoadedIcon iconSnapshot = _icon;
            IconRenderOptions options = CurrentOptions();
            string outPath = Path.GetFullPath(dlg.FileName);
            if (!outPath.EndsWith(".ico", StringComparison.OrdinalIgnoreCase)) outPath += ".ico";

            SetBusy(true, "正在生成 ICO 文件…");
            try
            {
                await Task.Run(() =>
                {
                    byte[] ico = EdgeIconComposer.BuildIco(iconSnapshot, options);
                    string dir = Path.GetDirectoryName(outPath);
                    if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                    string tmp = outPath + ".tmp-" + Guid.NewGuid().ToString("N");
                    try
                    {
                        File.WriteAllBytes(tmp, ico);
                        File.Move(tmp, outPath, true);
                    }
                    catch
                    {
                        try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                        throw;
                    }
                });

                string outDir = Path.GetDirectoryName(outPath);
                if (!string.IsNullOrEmpty(outDir))
                    App.Settings.LastExportDirectory = outDir;
                SaveSettingsFromUi();
                ShowResult(true, "已导出 ICO 文件", outPath, outPath);
                SetStatus("已导出：" + outPath);
            }
            catch (Exception ex)
            {
                ShowResult(false, "导出失败", ex.Message);
                IconFusionLog.Error("导出 ICO 失败", ex);
                SetStatus("导出失败：" + ex.Message);
            }
            finally
            {
                SetBusy(false, null);
            }
        }

        private async void RestoreBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_busy) return;
            string profileDir = GetCurrentProfileDirectory();
            if (!EdgeProfileService.IsSafeProfileDirectoryName(profileDir)) return;
            if (!EdgeProfileService.HasOriginalBackup(profileDir))
            {
                ShowResult(false, "没有可恢复的备份", "该 Profile 还没有由本工具生成的原图标备份。");
                return;
            }

            MessageBoxResult confirm = MessageBox.Show(this,
                $"即将把 {profileDir} 的图标恢复为首次替换前的原图标（若曾备份原头像 PNG 也会同步恢复）。\n请先完全退出 Edge。\n\n是否继续？",
                "确认恢复原图标", MessageBoxButton.OKCancel, MessageBoxImage.Question);
            if (confirm != MessageBoxResult.OK) return;

            string userDataDir = _userDataDir;
            SetBusy(true, "正在恢复原始图标…");
            try
            {
                ApplyIconResult res = await Task.Run(() => EdgeProfileService.RestoreOriginal(userDataDir, profileDir));
                if (res.Success)
                {
                    string detail = res.TargetPath + (res.PictureRewritten ? "\n头像 PNG 也已恢复为原始版本。" : string.Empty);
                    ShowResult(true, "已恢复原图标", detail, res.TargetPath);
                    SetStatus(res.Message);
                    IconFusionLog.Info("已恢复 Profile=" + profileDir);
                }
                else
                {
                    ShowResult(false, "恢复失败", res.Message);
                }
            }
            catch (Exception ex)
            {
                ShowResult(false, "恢复失败", ex.Message);
                IconFusionLog.Error("恢复原图标失败", ex);
                SetStatus("恢复失败：" + ex.Message);
            }
            finally
            {
                SetBusy(false, null);
                UpdateProfileTarget();
                UpdateActionState();
            }
        }

        private void OpenBackupBtn_Click(object sender, RoutedEventArgs e)
        {
            OpenFolderInExplorer(EdgeProfileService.DefaultBackupRoot, "备份目录");
        }

        private void DataDirBtn_Click(object sender, RoutedEventArgs e)
        {
            OpenFolderInExplorer(IconFusionPaths.DataDir, "数据目录");
        }

        private void OpenResultFolderBtn_Click(object sender, RoutedEventArgs e)
        {
            if (string.IsNullOrWhiteSpace(_lastResultTargetPath)) return;
            try
            {
                string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
                var psi = new ProcessStartInfo { FileName = explorer, UseShellExecute = false };
                if (File.Exists(_lastResultTargetPath))
                {
                    psi.ArgumentList.Add("/select," + _lastResultTargetPath);
                }
                else
                {
                    string dir = Path.GetDirectoryName(_lastResultTargetPath);
                    if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return;
                    psi.ArgumentList.Add(dir);
                }
                Process.Start(psi)?.Dispose();
            }
            catch (Exception ex)
            {
                SetStatus("无法打开文件位置：" + ex.Message);
            }
        }

        private void OpenFolderInExplorer(string dir, string label)
        {
            try
            {
                Directory.CreateDirectory(dir);
                string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
                var psi = new ProcessStartInfo { FileName = explorer, UseShellExecute = false };
                psi.ArgumentList.Add(dir);
                Process.Start(psi)?.Dispose();
                SetStatus("已打开" + label + "：" + dir);
            }
            catch (Exception ex)
            {
                ShowResult(false, "无法打开" + label, ex.Message);
            }
        }

        private void SetBusy(bool busy, string status)
        {
            _busy = busy;
            Cursor = busy ? Cursors.Wait : null;
            UpdateActionState();
            if (!string.IsNullOrEmpty(status)) SetStatus(status);
        }

        private void ShowResult(bool success, string title, string detail, string targetPath = null)
        {
            _lastResultTargetPath = success ? (targetPath ?? string.Empty) : string.Empty;
            ResultBanner.Visibility = Visibility.Visible;
            ResultBanner.SetResourceReference(Border.BackgroundProperty, success ? "ThemeSuccessBg" : "ThemeDangerBg");
            ResultBanner.SetResourceReference(Border.BorderBrushProperty, success ? "ThemeSuccessBorder" : "ThemeDangerBorder");
            ResultTitle.Text = (success ? "✓ " : "✕ ") + (title ?? string.Empty);
            ResultTitle.SetResourceReference(TextBlock.ForegroundProperty, success ? "ThemeSuccess" : "ThemeDanger");
            ResultDetail.Text = detail ?? string.Empty;
            OpenResultFolderBtn.Visibility = success && !string.IsNullOrWhiteSpace(_lastResultTargetPath)
                ? Visibility.Visible
                : Visibility.Collapsed;
        }

        private void SetStatus(string text)
        {
            StatusText.Text = text ?? string.Empty;
        }
    }
}
