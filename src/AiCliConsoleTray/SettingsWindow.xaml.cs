using System;
using System.IO;
using System.Windows;
using AiCliConsoleTray.Core;
using Microsoft.Win32;

namespace AiCliConsoleTray
{
    public partial class SettingsWindow : Window
    {
        public SettingsWindow()
        {
            InitializeComponent();
            PathBox.Text = App.Settings.AicliCommandPath ?? "";
            WarningDaysBox.Text = App.Settings.WarningDays.ToString();
        }

        private void BrowseBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 aicli.cmd",
                Filter = "命令脚本 (*.cmd;*.bat)|*.cmd;*.bat|所有文件 (*.*)|*.*",
            };
            string current = (PathBox.Text ?? "").Trim();
            if (!string.IsNullOrWhiteSpace(current) && File.Exists(current))
            {
                try { dlg.InitialDirectory = Path.GetDirectoryName(current); } catch (Exception) { }
            }
            if (dlg.ShowDialog(this) == true)
                PathBox.Text = dlg.FileName;
        }

        private void SaveBtn_Click(object sender, RoutedEventArgs e)
        {
            string path = (PathBox.Text ?? "").Trim().Trim('"');
            if (path.Length > 0 && !File.Exists(path))
            {
                StatusText.Text = "路径不存在：" + path;
                return;
            }
            if (path.Length > 0 && !path.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase)
                && !path.EndsWith(".bat", StringComparison.OrdinalIgnoreCase))
            {
                StatusText.Text = "请选择 aicli.cmd（或 .bat 包装脚本）。";
                return;
            }
            if (!int.TryParse((WarningDaysBox.Text ?? "").Trim(), out int days) || days < 1 || days > 365)
            {
                StatusText.Text = "提醒天数必须是 1–365 的整数。";
                return;
            }

            App.Settings.AicliCommandPath = path;
            App.Settings.WarningDays = days;
            if (!App.SaveSettings())
            {
                StatusText.Text = "保存设置失败，请查看 app.log。";
                return;
            }
            DialogResult = true;
        }
    }
}
