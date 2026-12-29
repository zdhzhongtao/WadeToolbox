using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using Microsoft.Win32;
using NetPeek.App.ViewModels;
using NetPeek.App.Views;
using NetPeek.Core.Models;

namespace NetPeek.App;

public partial class MainWindow : Window
{
    private readonly MainViewModel _vm;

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

    private async void OpenCompareDialog_Click(object sender, RoutedEventArgs e)
    {
        var dlg = new CompareDialog { Owner = this };
        if (dlg.ShowDialog() == true)
            await _vm.RunComparisonAsync(dlg.SourceAPath, dlg.SourceBPath, dlg.UseCache);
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

    private async void MemberDiffList_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (MemberDiffList.SelectedItem is DifferenceModel diff)
            await _vm.OpenDifferenceSideBySideAsync(diff);
    }

    private void TabHeader_MouseLeftButtonDown(object sender, MouseButtonEventArgs e)
    {
        if (sender is FrameworkElement fe && fe.DataContext is CodeTabViewModel tab)
            _vm.ActiveTab = tab;
    }

    private void FindInCode_Click(object sender, RoutedEventArgs e)
    {
        if (_vm.ActiveTab is null || _vm.ActiveTab.IsDiffTab) return;
        if (_vm.ActiveTab.IsCSharpOnly) PrimaryCSharpEditor.OpenFindBar();
        else if (_vm.ActiveTab.IsIlOnly) PrimaryIlEditor.OpenFindBar();
    }

    private void DiagTabDeps_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 0;
    private void DiagTabFail_Click(object sender, RoutedEventArgs e) => _vm.SelectedDiagnosticsTabIndex = 1;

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
        else if (Keyboard.Modifiers == (ModifierKeys.Control | ModifierKeys.Shift) && e.Key == Key.D)
        {
            OpenCompareDialog_Click(sender, e);
            e.Handled = true;
        }
        else if (Keyboard.Modifiers == ModifierKeys.Alt)
        {
            if (e.SystemKey == Key.Left && _vm.CanGoBack) { _vm.GoBack(); e.Handled = true; }
            else if (e.SystemKey == Key.Right && _vm.CanGoForward) { _vm.GoForward(); e.Handled = true; }
        }
    }
}
