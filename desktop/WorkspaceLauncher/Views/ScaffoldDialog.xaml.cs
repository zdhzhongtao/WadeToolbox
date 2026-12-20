using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Views
{
    public partial class ScaffoldDialog : Window
    {
        private readonly ProjectConfig _project;
        private readonly string _personalNoteVault;

        public CrScaffoldResult Result { get; private set; }

        public ScaffoldDialog(ProjectConfig project, string personalNoteVault)
        {
            InitializeComponent();
            _project = project ?? new ProjectConfig();
            _personalNoteVault = string.IsNullOrWhiteSpace(personalNoteVault)
                ? CrScaffoldService.DefaultPersonalNoteVault
                : personalNoteVault.Trim();

            DatePicker.SelectedDate = DateTime.Today;
            VaultText.Text = "库路径：" + _personalNoteVault + "（可在「设置 → 外部程序」修改）";
            UpdatePreview();
        }

        private CrScaffoldKind GetSelectedKind()
        {
            if (KindCombo.SelectedItem is ComboBoxItem item && item.Tag is string tag)
            {
                if (string.Equals(tag, "Issue", StringComparison.OrdinalIgnoreCase)) return CrScaffoldKind.Issue;
                if (string.Equals(tag, "ProdCheck", StringComparison.OrdinalIgnoreCase)) return CrScaffoldKind.ProdCheck;
            }
            return CrScaffoldKind.CR;
        }

        private DateTime GetSelectedDate() => DatePicker.SelectedDate?.Date ?? DateTime.Today;

        private void Input_Changed(object sender, RoutedEventArgs e) => UpdatePreview();

        private void Input_Changed(object sender, TextChangedEventArgs e) => UpdatePreview();

        private void Input_Changed(object sender, SelectionChangedEventArgs e) => UpdatePreview();

        private void UpdatePreview()
        {
            if (PreviewText == null) return;
            CrScaffoldConfig config = _project.CrScaffold;
            string root = config?.WorkRoot?.Trim() ?? string.Empty;
            string number = (NumberBox.Text ?? string.Empty).Trim();
            CrScaffoldKind kind = GetSelectedKind();
            DateTime date = GetSelectedDate();
            string dirName = CrScaffoldService.BuildDirectoryName(config, kind, number.Length == 0 ? "<编号>" : number, date);

            PreviewText.Text = string.IsNullOrEmpty(root)
                ? "未配置 crScaffold.workRoot，请先在项目编辑中填写。"
                : Path.Combine(root, dirName) + Path.DirectorySeparatorChar + CrScaffoldService.NoteFileName;

            List<string> subDirs = config?.SubDirs != null && config.SubDirs.Count > 0
                ? config.SubDirs.Where(s => !string.IsNullOrWhiteSpace(s)).Select(s => s.Trim()).Distinct(StringComparer.OrdinalIgnoreCase).ToList()
                : CrScaffoldService.DefaultSubDirs.ToList();
            SubDirsText.Text = "标准子目录：" + string.Join(" / ", subDirs);
        }

        private void CreateBtn_Click(object sender, RoutedEventArgs e)
        {
            CrScaffoldKind kind = GetSelectedKind();
            var request = new CrScaffoldRequest
            {
                Kind = kind,
                Number = (NumberBox.Text ?? string.Empty).Trim(),
                Date = GetSelectedDate(),
                RegisterToPersonalNote = RegisterCheck.IsChecked == true,
                PersonalNoteVaultPath = _personalNoteVault
            };

            CrScaffoldResult result = CrScaffoldService.Create(_project, request);
            if (!result.Success)
            {
                MessageBox.Show(this, result.Message, "无法创建脚手架", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            Result = result;
            DialogResult = true;
        }
    }
}
