using System.Collections.ObjectModel;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Win32;
using NetPeek.App.Themes;
using NetPeek.Core.Models;
using NetPeek.Storage;

namespace NetPeek.App.Views;

public partial class SettingsDialog : Window
{
    private readonly ObservableCollection<string> _paths;
    private readonly Func<Task<CacheStats>>? _clearCacheCallback;
    private CacheStats? _currentCacheStats;
    private bool _syncingCacheQuota;
    private int _cacheMaxSizeMb;

    public bool ShowNamespaces => ShowNamespacesCheck.IsChecked == true;
    public bool ShowCompilerGenerated => ShowCompilerGeneratedCheck.IsChecked == true;
    public bool DecompileAttributes => DecompileAttributesCheck.IsChecked == true;
    public bool DecompileAsyncAwait => DecompileAsyncAwaitCheck.IsChecked == true;
    public bool DecompileLambdas => DecompileLambdasCheck.IsChecked == true;
    public bool DecompilePropertiesAndEvents => DecompilePropertiesAndEventsCheck.IsChecked == true;
    public IReadOnlyList<string> AdditionalSearchPaths => _paths.ToList();
    public int CacheMaxSizeMb => _cacheMaxSizeMb;

    public SettingsDialog(
        bool showNamespaces,
        bool showCompilerGenerated,
        bool decompileAttributes,
        bool decompileAsyncAwait,
        bool decompileLambdas,
        bool decompilePropertiesAndEvents,
        IEnumerable<string> additionalSearchPaths,
        int cacheMaxSizeMb = UserPreferencesStore.DefaultCacheMaxSizeMb,
        CacheStats? cacheStats = null,
        Func<Task<CacheStats>>? clearCacheCallback = null,
        bool isDarkTheme = false)
    {
        InitializeComponent();
        SourceInitialized += (_, _) => WindowThemeHelper.ApplyTitleBarTheme(this, isDarkTheme);

        ShowNamespacesCheck.IsChecked = showNamespaces;
        ShowCompilerGeneratedCheck.IsChecked = showCompilerGenerated;
        DecompileAttributesCheck.IsChecked = decompileAttributes;
        DecompileAsyncAwaitCheck.IsChecked = decompileAsyncAwait;
        DecompileLambdasCheck.IsChecked = decompileLambdas;
        DecompilePropertiesAndEventsCheck.IsChecked = decompilePropertiesAndEvents;

        _paths = new ObservableCollection<string>(additionalSearchPaths);
        SearchPathsList.ItemsSource = _paths;

        _clearCacheCallback = clearCacheCallback;
        _currentCacheStats = cacheStats;
        _cacheMaxSizeMb = Math.Clamp(cacheMaxSizeMb, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);

        SetQuotaControls(_cacheMaxSizeMb);
        UpdateCacheStatsDisplay();
    }

    private void SetQuotaControls(int valueMb)
    {
        _syncingCacheQuota = true;
        try
        {
            _cacheMaxSizeMb = Math.Clamp(valueMb, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);
            CacheMaxSizeSlider.Value = _cacheMaxSizeMb;
            CacheMaxSizeBox.Text = _cacheMaxSizeMb.ToString();
        }
        finally
        {
            _syncingCacheQuota = false;
        }
        UpdateCacheStatsDisplay();
    }

    private void UpdateCacheStatsDisplay()
    {
        if (_currentCacheStats is null)
        {
            CachePathText.Text = "路径: 不可用";
            CachePathText.ToolTip = null;
            CacheUsageText.Text = $"当前占用: 未知 · 配额上限: {_cacheMaxSizeMb} MB";
            return;
        }

        CachePathText.Text = $"路径: {_currentCacheStats.DatabasePath}";
        CachePathText.ToolTip = _currentCacheStats.DatabasePath;
        double usedMb = _currentCacheStats.DatabaseSizeBytes / (1024.0 * 1024.0);
        CacheUsageText.Text = $"当前占用: {usedMb:F2} MB · {_currentCacheStats.FileHashEntryCount} 哈希 / {_currentCacheStats.AssemblyCacheCount} 程序集 / {_currentCacheStats.ComparisonSessionCount} 会话 · 上限: {_cacheMaxSizeMb} MB";
    }

    private void CacheMaxSizeSlider_ValueChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        if (_syncingCacheQuota) return;
        SetQuotaControls((int)Math.Round(e.NewValue));
    }

    private void CacheMaxSizeBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        if (_syncingCacheQuota) return;
        if (!int.TryParse(CacheMaxSizeBox.Text.Trim(), out var parsed)) return;
        if (parsed is < UserPreferencesStore.MinCacheMaxSizeMb or > UserPreferencesStore.MaxCacheMaxSizeMb) return;

        _syncingCacheQuota = true;
        try
        {
            _cacheMaxSizeMb = parsed;
            CacheMaxSizeSlider.Value = parsed;
        }
        finally
        {
            _syncingCacheQuota = false;
        }
        UpdateCacheStatsDisplay();
    }

    private void CacheMaxSizeBox_LostFocus(object sender, RoutedEventArgs e)
    {
        if (int.TryParse(CacheMaxSizeBox.Text.Trim(), out var parsed))
            SetQuotaControls(parsed);
        else
            SetQuotaControls(_cacheMaxSizeMb);
    }

    private async void ClearCacheNow_Click(object sender, RoutedEventArgs e)
    {
        if (_clearCacheCallback is null) return;
        ClearCacheNowButton.IsEnabled = false;
        try
        {
            _currentCacheStats = await _clearCacheCallback();
            UpdateCacheStatsDisplay();
        }
        catch (Exception ex)
        {
            CacheUsageText.Text = $"清理缓存失败: {ex.Message}";
        }
        finally
        {
            ClearCacheNowButton.IsEnabled = true;
        }
    }

    private void AddPath_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFolderDialog { Title = "选择额外的程序集依赖解析目录" };
        if (dlg.ShowDialog(this) != true) return;

        var dir = dlg.FolderName.Trim();
        if (string.IsNullOrEmpty(dir)) return;
        if (!_paths.Any(p => string.Equals(p, dir, StringComparison.OrdinalIgnoreCase)))
            _paths.Add(dir);
    }

    private void RemovePath_Click(object sender, RoutedEventArgs e)
    {
        if (SearchPathsList.SelectedItem is string selected)
            _paths.Remove(selected);
    }

    private void ClearPaths_Click(object sender, RoutedEventArgs e)
    {
        _paths.Clear();
    }

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        if (int.TryParse(CacheMaxSizeBox.Text.Trim(), out var parsed))
            _cacheMaxSizeMb = Math.Clamp(parsed, UserPreferencesStore.MinCacheMaxSizeMb, UserPreferencesStore.MaxCacheMaxSizeMb);
        DialogResult = true;
    }
}
