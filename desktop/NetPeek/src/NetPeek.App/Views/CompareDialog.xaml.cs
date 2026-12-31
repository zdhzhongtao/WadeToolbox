using System.IO;
using System.Windows;
using Microsoft.Win32;
using NetPeek.App.Themes;

namespace NetPeek.App.Views;

public partial class CompareDialog : Window
{
    public string SourceAPath => SourceABox.Text.Trim();
    public string SourceBPath => SourceBBox.Text.Trim();
    public bool UseCache => UseCacheCheck.IsChecked == true;

    public CompareDialog(string? initialA = null, string? initialB = null, bool isDarkTheme = false)
    {
        InitializeComponent();
        SourceInitialized += (_, _) => WindowThemeHelper.ApplyTitleBarTheme(this, isDarkTheme);
        if (!string.IsNullOrWhiteSpace(initialA)) SourceABox.Text = initialA;
        if (!string.IsNullOrWhiteSpace(initialB)) SourceBBox.Text = initialB;
    }

    private void BrowseFileA_Click(object sender, RoutedEventArgs e)
    {
        if (PickFile() is { } f) SourceABox.Text = f;
    }

    private void BrowseDirA_Click(object sender, RoutedEventArgs e)
    {
        if (PickFolder() is { } d) SourceABox.Text = d;
    }

    private void BrowseFileB_Click(object sender, RoutedEventArgs e)
    {
        if (PickFile() is { } f) SourceBBox.Text = f;
    }

    private void BrowseDirB_Click(object sender, RoutedEventArgs e)
    {
        if (PickFolder() is { } d) SourceBBox.Text = d;
    }

    private static string? PickFile()
    {
        var dlg = new OpenFileDialog
        {
            Title = "选择程序集或压缩包",
            Filter = "程序集与压缩包 (*.dll;*.exe;*.netmodule;*.zip;*.nupkg)|*.dll;*.exe;*.netmodule;*.zip;*.nupkg|所有文件 (*.*)|*.*"
        };
        return dlg.ShowDialog() == true ? dlg.FileName : null;
    }

    private static string? PickFolder()
    {
        var dlg = new OpenFolderDialog { Title = "选择程序集目录" };
        return dlg.ShowDialog() == true ? dlg.FolderName : null;
    }

    private void PathBox_PreviewDragOver(object sender, DragEventArgs e)
    {
        e.Effects = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
        e.Handled = true;
    }

    private void SourceABox_Drop(object sender, DragEventArgs e)
    {
        if (e.Data.GetData(DataFormats.FileDrop) is string[] files && files.Length > 0)
            SourceABox.Text = files[0];
    }

    private void SourceBBox_Drop(object sender, DragEventArgs e)
    {
        if (e.Data.GetData(DataFormats.FileDrop) is string[] files && files.Length > 0)
            SourceBBox.Text = files[0];
    }

    private void Confirm_Click(object sender, RoutedEventArgs e)
    {
        if (string.IsNullOrWhiteSpace(SourceAPath) || string.IsNullOrWhiteSpace(SourceBPath))
        {
            MessageBox.Show(this, "请先选择 Source A 与 Source B。", "NetPeek", MessageBoxButton.OK, MessageBoxImage.Information);
            return;
        }
        if (!File.Exists(SourceAPath) && !Directory.Exists(SourceAPath))
        {
            MessageBox.Show(this, $"Source A 路径不存在：\n{SourceAPath}", "NetPeek", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        if (!File.Exists(SourceBPath) && !Directory.Exists(SourceBPath))
        {
            MessageBox.Show(this, $"Source B 路径不存在：\n{SourceBPath}", "NetPeek", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        DialogResult = true;
    }
}
