using System;
using System.Windows;
using System.Windows.Controls;
using DuckLens.Core.Persistence;
using Microsoft.Win32;

namespace DuckLens.Views
{
    public partial class SettingsDialog : Window
    {
        private readonly AppSettings _settings;

        public SettingsDialog(AppSettings settings)
        {
            InitializeComponent();
            _settings = settings;

            SelectTag(ThemeCombo, _settings.Theme ?? "light");
            SelectTag(EncodingCombo, _settings.DefaultEncoding ?? "auto");
            SelectTag(PageSizeCombo, _settings.DefaultPageSize.ToString());
            AllTextCheck.IsChecked = _settings.DefaultAllText;
            TableDiffPathBox.Text = _settings.TableDiffPath ?? string.Empty;
        }

        private static void SelectTag(ComboBox combo, string tag)
        {
            foreach (ComboBoxItem item in combo.Items)
            {
                if (string.Equals(item.Tag as string, tag, StringComparison.OrdinalIgnoreCase))
                {
                    combo.SelectedItem = item;
                    return;
                }
            }
            if (combo.Items.Count > 0) combo.SelectedIndex = 0;
        }

        private void BrowseTableDiff_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 TableDiff 可执行文件",
                Filter = "可执行文件|*.exe|所有文件|*.*",
                CheckFileExists = true
            };
            if (dlg.ShowDialog(this) == true)
                TableDiffPathBox.Text = dlg.FileName;
        }

        private void Save_Click(object sender, RoutedEventArgs e)
        {
            _settings.Theme = (ThemeCombo.SelectedItem as ComboBoxItem)?.Tag as string ?? "light";
            _settings.DefaultEncoding = (EncodingCombo.SelectedItem as ComboBoxItem)?.Tag as string ?? "auto";
            string ps = (PageSizeCombo.SelectedItem as ComboBoxItem)?.Tag as string ?? "2000";
            _settings.DefaultPageSize = int.TryParse(ps, out int parsed) ? parsed : 2000;
            _settings.DefaultAllText = AllTextCheck.IsChecked == true;
            _settings.TableDiffPath = (TableDiffPathBox.Text ?? string.Empty).Trim();
            DialogResult = true;
        }
    }
}
