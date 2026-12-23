using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Windows;
using Microsoft.Win32;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Views
{
    public partial class SettingsWindow : Window
    {
        private readonly Func<WorkspaceConfig> _getCurrentConfig;
        private readonly Action<WorkspaceConfig, string> _onConfigReplaced;
        private readonly Action _onSettingsChanged;

        public SettingsWindow(
            Func<WorkspaceConfig> getCurrentConfig,
            Action<WorkspaceConfig, string> onConfigReplaced,
            Action onSettingsChanged,
            int initialTabIndex = 0)
        {
            InitializeComponent();
            _getCurrentConfig = getCurrentConfig;
            _onConfigReplaced = onConfigReplaced;
            _onSettingsChanged = onSettingsChanged;

            SortByRecentCheck.IsChecked = App.Settings.SortByRecent;
            EdgePathBox.Text = App.Settings.EdgeExecutablePath ?? string.Empty;
            MdViewerPathBox.Text = App.Settings.MdViewerExecutablePath ?? string.Empty;
            EnableTrayHotkeyCheck.IsChecked = App.Settings.EnableTrayHotkey;
            WorkIndexPathBox.Text = App.Settings.WorkIndexCommandPath ?? string.Empty;
            EdgeIconFusionPathBox.Text = App.Settings.EdgeIconFusionPath ?? string.Empty;
            PersonalNoteVaultBox.Text = App.Settings.PersonalNoteVaultPath ?? string.Empty;
            ProductionHostsBox.Text = App.Settings.ProductionHosts != null
                ? string.Join(Environment.NewLine, App.Settings.ProductionHosts)
                : string.Empty;
            DataDirText.Text = "数据目录：" + App.DataDir;

            MainTabs.SelectedIndex = Math.Max(0, Math.Min(2, initialTabIndex));
            LoadBackups();
            LoadLogs();
        }

        private void LoadBackups()
        {
            var items = new List<BackupRow>();
            foreach (string path in App.ConfigStore.ListBackups())
            {
                try
                {
                    var fi = new FileInfo(path);
                    items.Add(new BackupRow
                    {
                        FullPath = path,
                        FileName = fi.Name,
                        TimeText = fi.LastWriteTime.ToString("yyyy-MM-dd HH:mm:ss"),
                        SizeText = fi.Length < 1024 ? $"{fi.Length} B" : $"{fi.Length / 1024.0:0.0} KB"
                    });
                }
                catch { }
            }
            BackupsGrid.ItemsSource = items;
        }

        private void LoadLogs()
        {
            IReadOnlyList<LaunchLogEntry> logs = App.UsageStore.ReadRecentLogs();
            LogsGrid.ItemsSource = logs.Select(l => new LogRow
            {
                TimeText = l.Timestamp == DateTimeOffset.MinValue ? "-" : l.Timestamp.ToString("MM-dd HH:mm:ss"),
                ResultText = l.Success ? "成功" : "失败",
                ProjectName = l.ProjectName,
                ActionType = l.ActionType,
                ActionLabel = l.ActionLabel,
                Summary = l.Summary
            }).ToList();
        }

        private void BrowseEdge_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 Microsoft Edge 可执行文件",
                Filter = "msedge.exe|msedge.exe|可执行程序 (*.exe)|*.exe"
            };
            if (dlg.ShowDialog(this) == true) EdgePathBox.Text = dlg.FileName;
        }

        private void BrowseMdViewer_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 MdViewer 可执行文件",
                Filter = "可执行程序 (*.exe)|*.exe"
            };
            if (dlg.ShowDialog(this) == true) MdViewerPathBox.Text = dlg.FileName;
        }

        private void BrowseWorkIndex_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 WorkIndex 的 wi.cmd",
                Filter = "命令脚本 (*.cmd;*.bat)|*.cmd;*.bat|可执行程序 (*.exe)|*.exe|所有文件 (*.*)|*.*"
            };
            if (dlg.ShowDialog(this) == true) WorkIndexPathBox.Text = dlg.FileName;
        }

        private void BrowseEdgeIconFusion_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择 EdgeIconFusion.exe（Edge 图标融合）",
                Filter = "可执行程序 (*.exe)|*.exe|所有文件 (*.*)|*.*"
            };
            if (dlg.ShowDialog(this) == true) EdgeIconFusionPathBox.Text = dlg.FileName;
        }

        private void BrowsePersonalNoteVault_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFolderDialog { Title = "选择 PersonalNote 笔记库目录" };
            if (dlg.ShowDialog(this) == true) PersonalNoteVaultBox.Text = dlg.FolderName;
        }

        private void ReadEdgeProfiles_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new EdgeProfilePickerDialog { Owner = this };
            if (dlg.ShowDialog() == true && !string.IsNullOrWhiteSpace(dlg.SelectedProfileDirectory))
            {
                MessageBox.Show(this,
                    $"候选 Profile 目录名：{dlg.SelectedProfileDirectory}\n\n请在「编辑项目 → 基本信息 → Edge Profile 目录名」中填写（或使用项目编辑里的「从 Edge 读取…」按钮）。",
                    "Edge Profile 候选", MessageBoxButton.OK, MessageBoxImage.Information);
            }
        }

        private void ExportBtn_Click(object sender, RoutedEventArgs e)
        {
            MessageBoxResult warn = MessageBox.Show(
                this,
                "导出的配置文件可能包含内部环境地址与本机路径，分享给他人前请先检查并脱敏。\n是否继续导出？",
                "导出配置提醒",
                MessageBoxButton.OKCancel,
                MessageBoxImage.Information);
            if (warn != MessageBoxResult.OK) return;

            var dlg = new SaveFileDialog
            {
                Title = "导出项目配置",
                Filter = "JSON 配置 (*.json)|*.json",
                FileName = $"projects-export-{DateTime.Now:yyyyMMdd}.json"
            };
            if (dlg.ShowDialog(this) != true) return;

            try
            {
                App.ConfigStore.ExportTo(dlg.FileName, _getCurrentConfig());
                MessageBox.Show(this, "已导出到：\n" + dlg.FileName, "导出完成",
                    MessageBoxButton.OK, MessageBoxImage.Information);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导出失败：" + ex.Message, "导出失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void ImportBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "导入项目配置 JSON",
                Filter = "JSON 配置 (*.json)|*.json|所有文件 (*.*)|*.*"
            };
            if (dlg.ShowDialog(this) != true) return;

            ConfigImportResult imported = App.ConfigStore.ImportFromFile(dlg.FileName);
            if (!imported.Success)
            {
                MessageBox.Show(this, imported.Message, "导入校验失败",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            string extra = imported.Validation.HasWarnings
                ? $"\n另有 {imported.Validation.Warnings.Count()} 条提示（例如部分路径当前不存在，可导入后逐项核对）。"
                : string.Empty;

            MessageBoxResult confirm = MessageBox.Show(
                this,
                $"即将导入 {imported.Config.Projects.Count} 个项目并替换当前配置（旧版本会自动备份至 backups\\）。{extra}\n是否继续？",
                "确认导入配置",
                MessageBoxButton.OKCancel,
                MessageBoxImage.Question);
            if (confirm != MessageBoxResult.OK) return;

            try
            {
                _onConfigReplaced(imported.Config, $"已从 {Path.GetFileName(dlg.FileName)} 导入 {imported.Config.Projects.Count} 个项目。");
                LoadBackups();
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导入保存失败：" + ex.Message, "导入失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void ImportExampleBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                string json = ExampleConfigLoader.LoadExampleJson();
                ConfigImportResult imported = App.ConfigStore.ImportFromJson(json, "projects.example.json");
                if (!imported.Success)
                {
                    MessageBox.Show(this, imported.Message, "导入示例失败",
                        MessageBoxButton.OK, MessageBoxImage.Warning);
                    return;
                }

                MessageBoxResult confirm = MessageBox.Show(
                    this,
                    $"即将导入 {imported.Config.Projects.Count} 个脱敏示例项目并替换当前配置（旧版本会自动备份至 backups\\）。\n是否继续？",
                    "确认导入示例配置",
                    MessageBoxButton.OKCancel,
                    MessageBoxImage.Question);
                if (confirm != MessageBoxResult.OK) return;

                _onConfigReplaced(imported.Config, $"已导入示例配置（{imported.Config.Projects.Count} 个脱敏项目）。");
                LoadBackups();
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导入示例失败：" + ex.Message, "错误",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void OpenDataDirBtn_Click(object sender, RoutedEventArgs e) => OpenFolder(App.DataDir);

        private void OpenBackupsDirBtn_Click(object sender, RoutedEventArgs e)
        {
            Directory.CreateDirectory(App.ConfigStore.BackupsDir);
            OpenFolder(App.ConfigStore.BackupsDir);
        }

        private void RefreshBackupsBtn_Click(object sender, RoutedEventArgs e) => LoadBackups();

        private void RestoreBackupBtn_Click(object sender, RoutedEventArgs e)
        {
            if (!(BackupsGrid.SelectedItem is BackupRow row))
            {
                MessageBox.Show(this, "请先在列表中选择一份备份文件。", "提示",
                    MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            ConfigImportResult check = App.ConfigStore.ImportFromFile(row.FullPath);
            if (!check.Success)
            {
                MessageBox.Show(this, "该备份无法恢复：\n" + check.Message, "备份校验失败",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            MessageBoxResult confirm = MessageBox.Show(
                this,
                $"确定从 {row.FileName}（{check.Config.Projects.Count} 个项目）恢复配置？当前配置会先备份。",
                "确认恢复备份",
                MessageBoxButton.OKCancel,
                MessageBoxImage.Question);
            if (confirm != MessageBoxResult.OK) return;

            try
            {
                _onConfigReplaced(check.Config, $"已从备份 {row.FileName} 恢复 {check.Config.Projects.Count} 个项目。");
                LoadBackups();
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "恢复失败：" + ex.Message, "恢复失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void RefreshLogsBtn_Click(object sender, RoutedEventArgs e) => LoadLogs();

        private void ClearLogsBtn_Click(object sender, RoutedEventArgs e)
        {
            App.UsageStore.ClearLogs();
            LoadLogs();
        }

        private void OpenLogFileBtn_Click(object sender, RoutedEventArgs e)
        {
            if (!File.Exists(App.UsageStore.LogPath))
            {
                MessageBox.Show(this, "暂无 launch.log 文件。", "提示",
                    MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            try
            {
                Process.Start(new ProcessStartInfo { FileName = App.UsageStore.LogPath, UseShellExecute = true });
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "无法打开日志文件：" + ex.Message, "错误",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void SaveSettingsBtn_Click(object sender, RoutedEventArgs e)
        {
            App.Settings.SortByRecent = SortByRecentCheck.IsChecked == true;
            App.Settings.EdgeExecutablePath = (EdgePathBox.Text ?? string.Empty).Trim();
            App.Settings.MdViewerExecutablePath = (MdViewerPathBox.Text ?? string.Empty).Trim();
            App.Settings.EnableTrayHotkey = EnableTrayHotkeyCheck.IsChecked == true;
            App.Settings.WorkIndexCommandPath = (WorkIndexPathBox.Text ?? string.Empty).Trim();
            App.Settings.EdgeIconFusionPath = (EdgeIconFusionPathBox.Text ?? string.Empty).Trim();
            App.Settings.PersonalNoteVaultPath = (PersonalNoteVaultBox.Text ?? string.Empty).Trim();
            App.Settings.ProductionHosts = ConfigValidator.NormalizeProductionHosts(
                (ProductionHostsBox.Text ?? string.Empty).Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)).ToList();
            // 生产主机清单变更后立即校验现有 testUrls，避免新加入的黑名单主机静默留在测试链接中
            ValidationResult hostValidation = ConfigValidator.Validate(
                _getCurrentConfig?.Invoke(), productionHosts: App.Settings.ProductionHosts);
            if (hostValidation != null && hostValidation.HasErrors)
            {
                MessageBoxResult overrideResult = MessageBox.Show(
                    this,
                    "保存后以下现有配置将触发校验错误（testUrls 命中新的生产主机清单）：\n"
                    + string.Join("\n", hostValidation.Errors.Take(5).Select(e => e.ToString()))
                    + "\n\n仍要保存设置吗？（保存后主界面会提示配置校验错误）",
                    "生产主机清单冲突",
                    MessageBoxButton.OKCancel,
                    MessageBoxImage.Warning);
                if (overrideResult != MessageBoxResult.OK)
                    return;
            }
            if (!App.SaveSettings())
            {
                MessageBox.Show(this, "设置保存失败（详见 app.log），请检查数据目录写入权限。", "保存失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                return;
            }
            _onSettingsChanged?.Invoke();
            DialogResult = true;
        }

        private static void OpenFolder(string path)
        {
            try
            {
                Directory.CreateDirectory(path);
                string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
                var psi = new ProcessStartInfo { FileName = explorer, UseShellExecute = false };
                psi.ArgumentList.Add(path);
                Process.Start(psi);
            }
            catch (Exception ex)
            {
                MessageBox.Show("无法打开目录：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private sealed class BackupRow
        {
            public string FullPath { get; set; }
            public string FileName { get; set; }
            public string TimeText { get; set; }
            public string SizeText { get; set; }
        }

        private sealed class LogRow
        {
            public string TimeText { get; set; }
            public string ResultText { get; set; }
            public string ProjectName { get; set; }
            public string ActionType { get; set; }
            public string ActionLabel { get; set; }
            public string Summary { get; set; }
        }
    }
}
