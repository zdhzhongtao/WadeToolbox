using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Microsoft.Win32;
using NetPeek.App.Controls;
using NetPeek.App.ViewModels;
using NetPeek.App.Views;
using NetPeek.Core.Models;

namespace NetPeek.App;

public partial class MainWindow : Window
{
    private readonly MainViewModel _vm;
    private HelpWindow? _helpWindow;

    public MainWindow(MainViewModel viewModel)
    {
        InitializeComponent();
        _vm = viewModel;
        DataContext = _vm;
        Loaded += async (_, _) => await _vm.InitializeAsync();
    }

    private void Minimize_Click(object sender, RoutedEventArgs e) => WindowState = WindowState.Minimized;

    private void MaximizeRestore_Click(object sender, RoutedEventArgs e)
        => WindowState = WindowState == WindowState.Maximized ? WindowState.Normal : WindowState.Maximized;

    private void Close_Click(object sender, RoutedEventArgs e) => Close();

    private async void OpenFiles_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFileDialog
        {
            Title = "打开 .NET 程序集",
            Multiselect = true,
            Filter = ".NET 程序集 (*.dll;*.exe;*.netmodule)|*.dll;*.exe;*.netmodule|所有文件 (*.*)|*.*"
        };
        if (dlg.ShowDialog(this) == true)
            await _vm.LoadPathsAsync(dlg.FileNames);
    }

    private async void OpenFolder_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFolderDialog { Title = "批量加载文件夹中的程序集" };
        if (dlg.ShowDialog(this) == true)
            await _vm.LoadPathsAsync([dlg.FolderName]);
    }

    private void RecentButton_Click(object sender, RoutedEventArgs e)
    {
        _vm.RefreshRecentOpenItems();
        RecentPopup.IsOpen = !RecentPopup.IsOpen;
    }

    private async void OpenRecentItem_Click(object sender, RoutedEventArgs e)
    {
        RecentPopup.IsOpen = false;
        if (sender is FrameworkElement fe && fe.DataContext is RecentOpenItemViewModel item)
            await _vm.OpenRecentEntryAsync(item);
    }

    private void RemoveRecentItem_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement fe && fe.DataContext is RecentOpenItemViewModel item)
            _vm.RemoveRecentEntry(item);
    }

    private void ClearRecentItems_Click(object sender, RoutedEventArgs e)
    {
        _vm.ClearRecentEntries();
    }

    private async void CodeEditor_SymbolNavigateRequested(object sender, SymbolNavigateEventArgs e)
    {
        await _vm.NavigateToSymbolAsync(e.Span);
    }

    private async void OpenDataverse_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFileDialog
        {
            Title = "打开 Dataverse 解决方案 ZIP 或插件 DLL",
            Filter = "Dataverse 方案与插件 (*.zip;*.dll;*.nupkg)|*.zip;*.dll;*.nupkg|所有文件 (*.*)|*.*"
        };
        if (dlg.ShowDialog(this) == true)
            await _vm.InspectDataverseSolutionAsync(dlg.FileName);
    }

    private async void OpenCompareDialog_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new CompareDialog(isDarkTheme: _vm.IsDarkTheme) { Owner = this };
        if (dlg.ShowDialog() == true)
            await _vm.RunComparisonAsync(dlg.SourceAPath, dlg.SourceBPath, dlg.UseCache);
    }

    private async void ExportCode_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFolderDialog { Title = "选择反编译源码导出目录（将生成 .sln / .csproj / .cs）" };
        if (dlg.ShowDialog(this) == true)
            await _vm.ExportSelectedAssemblyCodeAsync(dlg.FolderName);
    }

    private async void ExportHtml_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new SaveFileDialog
        {
            Title = "导出 HTML 差异报告",
            Filter = "HTML 报告 (*.html)|*.html",
            FileName = $"NetPeek-Diff-{DateTime.Now:yyyyMMdd-HHmmss}.html"
        };
        if (dlg.ShowDialog(this) == true)
            await _vm.ExportReportAsync("html", dlg.FileName);
    }

    private async void ExportCsv_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new SaveFileDialog
        {
            Title = "导出 CSV 差异报告",
            Filter = "CSV 表格 (*.csv)|*.csv",
            FileName = $"NetPeek-Diff-{DateTime.Now:yyyyMMdd-HHmmss}.csv"
        };
        if (dlg.ShowDialog(this) == true)
            await _vm.ExportReportAsync("csv", dlg.FileName);
    }

    private async void AssemblyTree_SelectedItemChanged(object sender, RoutedPropertyChangedEventArgs<object> e)
    {
        if (_vm.IsAssembliesMode && e.NewValue is AssemblyTreeNodeViewModel node)
            await _vm.OpenTreeNodeAsync(node);
    }

    private async void SearchResultsList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        await OpenSelectedSearchHitAsync();
    }

    private async void SearchResultsList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        await OpenSelectedSearchHitAsync();
    }

    private async Task OpenSelectedSearchHitAsync()
    {
        if (SearchResultsList.SelectedItem is SearchHit hit && hit.MetadataToken != 0)
            await _vm.OpenSymbolByTokenAsync(hit.ModuleFilePath, hit.MetadataToken, hit.DisplayName, $"{hit.AssemblyName} › {hit.ContainerName} › {hit.DisplayName}", hit.IsType);
    }

    private async void MemberDiffList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (MemberDiffList.SelectedItem is DifferenceModel diff)
            await _vm.OpenDifferenceSideBySideAsync(diff);
    }

    private async void MemberDiffList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (MemberDiffList.SelectedItem is DifferenceModel diff)
            await _vm.OpenDifferenceSideBySideAsync(diff);
    }

    private async void DataversePluginList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (DataversePluginList.SelectedItem is DataversePluginTypeInfo plugin)
            await _vm.OpenDataversePluginTypeAsync(plugin);
    }

    private async void DataversePluginList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (DataversePluginList.SelectedItem is DataversePluginTypeInfo plugin)
            await _vm.OpenDataversePluginTypeAsync(plugin);
    }

    private async void DataverseStepsList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (DataverseStepsList.SelectedItem is DataversePluginStepInfo step)
            await _vm.OpenDataverseStepAsync(step);
    }

    private async void DataverseStepsList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (DataverseStepsList.SelectedItem is DataversePluginStepInfo step)
            await _vm.OpenDataverseStepAsync(step);
    }

    private async void ExtractDataverseArtifacts_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFolderDialog { Title = "选择 Dataverse 插件 DLL 与 XML 提取目录" };
        if (dlg.ShowDialog(this) == true)
            await _vm.ExtractDataverseArtifactsAsync(dlg.FolderName);
    }

    private async void CompareCurrentDataverse_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new CompareDialog(initialA: _vm.CurrentDataverseSolution?.SourcePath, isDarkTheme: _vm.IsDarkTheme) { Owner = this };
        if (dlg.ShowDialog() == true)
            await _vm.RunComparisonAsync(dlg.SourceAPath, dlg.SourceBPath, dlg.UseCache);
    }

    private async void OpenSettings_Click(object sender, RoutedEventArgs e)
    {
        CacheStats? stats = null;
        try { stats = await _vm.GetCacheStatsAsync(); } catch { }

        var dlg = new SettingsDialog(
            showNamespaces: _vm.ShowNamespaces,
            showCompilerGenerated: _vm.ShowCompilerGenerated,
            decompileAttributes: _vm.DecompileAttributes,
            decompileAsyncAwait: _vm.DecompileAsyncAwait,
            decompileLambdas: _vm.DecompileLambdas,
            decompilePropertiesAndEvents: _vm.DecompilePropertiesAndEvents,
            additionalSearchPaths: _vm.AdditionalSearchPaths,
            cacheMaxSizeMb: _vm.CacheMaxSizeMb,
            cacheStats: stats,
            clearCacheCallback: _vm.ClearCacheAndReturnStatsAsync,
            isDarkTheme: _vm.IsDarkTheme)
        {
            Owner = this
        };
        if (dlg.ShowDialog() == true)
        {
            await _vm.ApplyDecompilerAndSearchSettingsAsync(
                dlg.ShowNamespaces,
                dlg.ShowCompilerGenerated,
                dlg.DecompileAttributes,
                dlg.DecompileAsyncAwait,
                dlg.DecompileLambdas,
                dlg.DecompilePropertiesAndEvents,
                dlg.AdditionalSearchPaths,
                dlg.CacheMaxSizeMb);
        }
    }

    private void OpenHelp_Click(object sender, RoutedEventArgs e)
    {
        if (_helpWindow is { IsVisible: true })
        {
            _helpWindow.Activate();
            return;
        }
        _helpWindow = new HelpWindow(isDarkTheme: _vm.IsDarkTheme) { Owner = this };
        _helpWindow.Closed += (_, _) => _helpWindow = null;
        _helpWindow.Show();
    }

    private async void ReferencesGrid_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (ReferencesGrid.SelectedItem is SymbolReferenceHit hit && hit.SourceMemberToken != 0)
            await _vm.OpenSymbolByTokenAsync(hit.SourceModulePath, hit.SourceMemberToken, hit.SourceMemberName,
                $"{hit.SourceAssemblyName} › {hit.SourceTypeFullName} › {hit.SourceMemberName}", isType: false);
    }

    private async void HistoryGrid_MouseDoubleClick(object sender, MouseButtonEventArgs e)
    {
        if (HistoryGrid.SelectedItem is ComparisonSessionSummary session)
            await _vm.ReopenHistorySessionAsync(session);
    }

    private async void GlobalSearchBox_KeyDown(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Enter)
        {
            await _vm.ExecuteSearchAsync();
            e.Handled = true;
        }
    }

    private void TabHeader_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (sender is FrameworkElement fe && fe.DataContext is CodeTabViewModel tab)
            _vm.ActiveTab = tab;
    }

    private void FindInCode_Click(object sender, RoutedEventArgs e)
    {
        if (_vm.ActiveTab is null || !_vm.ActiveTab.IsCodeTab) return;
        if (_vm.ActiveTab.IsCSharpOnly) PrimaryCSharpEditor.OpenFindBar();
        else if (_vm.ActiveTab.IsIlOnly) PrimaryIlEditor.OpenFindBar();
        else if (_vm.ActiveTab.IsSplitMode)
        {
            if (SplitIlEditor.IsKeyboardFocusWithin) SplitIlEditor.OpenFindBar();
            else SplitCSharpEditor.OpenFindBar();
        }
    }

    private void DiagTabDeps_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 0;
    private void DiagTabRefs_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 1;
    private void DiagTabHistory_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 2;
    private void DiagTabFail_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 3;

    private void Window_DragOver(object sender, DragEventArgs e)
    {
        e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
        e.Handled = true;
    }

    private async void Window_Drop(object sender, DragEventArgs e)
    {
        if (e.Data.GetData(DataFormats.FileDrop) is string[] files && files.Length > 0)
            await _vm.LoadPathsAsync(files);
    }

    private void Window_KeyDown(object sender, KeyEventArgs e)
    {
        if (Keyboard.Modifiers == ModifierKeys.Control)
        {
            if (e.Key == Key.O) { OpenFiles_Click(sender, e); e.Handled = true; }
            else if (e.Key == Key.F) { FindInCode_Click(sender, e); e.Handled = true; }
            else if (e.Key == Key.T) { TreeFilterBox.Focus(); TreeFilterBox.SelectAll(); e.Handled = true; }
        }
        else if (Keyboard.Modifiers == (ModifierKeys.Control | ModifierKeys.Shift))
        {
            if (e.Key == Key.D) { OpenCompareDialog_Click(sender, e); e.Handled = true; }
            else if (e.Key == Key.F)
            {
                _vm.SwitchExplorerMode("Search");
                GlobalSearchBox.Focus();
                GlobalSearchBox.SelectAll();
                e.Handled = true;
            }
        }
        else if (e.Key == Key.F1)
        {
            OpenHelp_Click(sender, e);
            e.Handled = true;
        }
        else if (Keyboard.Modifiers == ModifierKeys.Alt)
        {
            if (e.SystemKey == Key.Left && _vm.CanGoBack) { _vm.GoBack(); e.Handled = true; }
            else if (e.SystemKey == Key.Right && _vm.CanGoForward) { _vm.GoForward(); e.Handled = true; }
        }
    }
}
