using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using DuckLens.Core;
using DuckLens.Core.Templates;

namespace DuckLens.Views
{
    public partial class TemplateDialog : Window
    {
        private readonly List<AttachedTable> _tables;
        private bool _initializing = true;
        private bool _templateError;

        public string GeneratedSql => PreviewSqlBox.Text ?? string.Empty;
        public string TemplateTitle { get; private set; } = "模板查询";
        public bool ExecuteImmediately { get; private set; }

        public TemplateDialog(IReadOnlyList<AttachedTable> tables, string defaultTag = "dup")
        {
            InitializeComponent();
            _tables = tables == null ? new List<AttachedTable>() : tables.ToList();

            foreach (var t in _tables)
            {
                TableACombo.Items.Add(new ComboBoxItem { Tag = t, Content = $"{t.Alias} · {t.DisplayName} ({t.RowCount:N0} 行)" });
                TableBCombo.Items.Add(new ComboBoxItem { Tag = t, Content = $"{t.Alias} · {t.DisplayName} ({t.RowCount:N0} 行)" });
            }

            if (TableACombo.Items.Count > 0) TableACombo.SelectedIndex = 0;
            if (TableBCombo.Items.Count > 1) TableBCombo.SelectedIndex = 1;
            else if (TableBCombo.Items.Count > 0) TableBCombo.SelectedIndex = 0;

            bool matched = false;
            foreach (ComboBoxItem item in TemplateCombo.Items)
            {
                if (string.Equals(item.Tag as string, defaultTag, StringComparison.OrdinalIgnoreCase))
                {
                    TemplateCombo.SelectedItem = item;
                    matched = true;
                    break;
                }
            }
            if (!matched) TemplateCombo.SelectedIndex = 0;

            RefreshColumnsFromTableA();
            _initializing = false;
            RebuildPreview();
        }

        private AttachedTable SelectedTableA => (TableACombo.SelectedItem as ComboBoxItem)?.Tag as AttachedTable;
        private AttachedTable SelectedTableB => (TableBCombo.SelectedItem as ComboBoxItem)?.Tag as AttachedTable;
        private string SelectedTag => (TemplateCombo.SelectedItem as ComboBoxItem)?.Tag as string ?? "dup";

        private void RefreshColumnsFromTableA()
        {
            var a = SelectedTableA;
            KeyColCombo.Items.Clear();
            MeasureColCombo.Items.Clear();
            if (a == null) return;

            foreach (var col in a.Columns)
            {
                KeyColCombo.Items.Add(col.Name);
                MeasureColCombo.Items.Add(col.Name);
            }
            if (KeyColCombo.Items.Count > 0) KeyColCombo.SelectedIndex = 0;
            if (MeasureColCombo.Items.Count > 1) MeasureColCombo.SelectedIndex = 1;
            else if (MeasureColCombo.Items.Count > 0) MeasureColCombo.SelectedIndex = 0;
        }

        private void TableA_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (_initializing) return;
            _initializing = true;
            RefreshColumnsFromTableA();
            _initializing = false;
            RebuildPreview();
        }

        private void TableB_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (!_initializing) RebuildPreview();
        }

        private void Parameter_Changed(object sender, SelectionChangedEventArgs e)
        {
            if (!_initializing) RebuildPreview();
        }

        private void KeywordBox_TextChanged(object sender, TextChangedEventArgs e)
        {
            if (!_initializing) RebuildPreview();
        }

        private void RebuildPreview()
        {
            var a = SelectedTableA;
            var b = SelectedTableB ?? a;
            if (a == null)
            {
                _templateError = true;
                UpdateActionState();
                PreviewSqlBox.Text = "-- 请先拖入至少一个数据文件。";
                return;
            }

            string tag = SelectedTag;
            bool needsB = tag == "diff_both" || tag == "diff_onlyA" || tag == "diff_onlyB" || tag == "groupsum" || tag == "leftjoin";
            bool needsKey = tag == "dup" || tag == "diff_both" || tag == "diff_onlyA" || tag == "diff_onlyB" || tag == "groupsum";
            bool needsMeasure = tag == "groupsum";
            bool needsKeyword = tag == "d365meta";

            TableBLabel.IsEnabled = needsB;
            TableBCombo.IsEnabled = needsB;
            KeyLabel.IsEnabled = needsKey;
            KeyColCombo.IsEnabled = needsKey;
            MeasureLabel.IsEnabled = needsMeasure;
            MeasureColCombo.IsEnabled = needsMeasure;
            KeywordLabel.IsEnabled = needsKeyword;
            KeywordBox.IsEnabled = needsKeyword;

            string keyCol = KeyColCombo.SelectedItem as string;
            var keys = string.IsNullOrEmpty(keyCol) ? null : new[] { keyCol };
            string measureCol = MeasureColCombo.SelectedItem as string;

            _templateError = false;
            try
            {
            switch (tag)
            {
                case "dup":
                    TemplateTitle = "主键查重";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.DuplicateKeys(a, keys);
                    break;
                case "diff_both":
                    TemplateTitle = "双表差集";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.KeyDiff(a, b, keys, null, "both");
                    break;
                case "diff_onlyA":
                    TemplateTitle = "仅A有";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.KeyDiff(a, b, keys, null, "onlyA");
                    break;
                case "diff_onlyB":
                    TemplateTitle = "仅B有";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.KeyDiff(a, b, keys, null, "onlyB");
                    break;
                case "groupsum":
                    TemplateTitle = "汇总差异";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.GroupSumDiff(a, b, keys, measureCol);
                    break;
                case "d365meta":
                    TemplateTitle = "Metadata搜";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.D365MetadataSearch(a, KeywordBox.Text);
                    break;
                case "leftjoin":
                    TemplateTitle = "LEFT JOIN";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.LeftJoinSkeleton(a, b);
                    break;
                case "nullaudit":
                    TemplateTitle = "空值检查";
                    PreviewSqlBox.Text = ReconcileTemplateBuilder.NullRateAudit(a);
                    break;
            }
            }
            catch (InvalidOperationException ex)
            {
                // 两表连接键列不一致时不静默退到首列，明确提示用户
                _templateError = true;
                TemplateTitle = "模板无法生成";
                PreviewSqlBox.Text = "-- 无法生成模板：" + ex.Message;
            }
            UpdateActionState();
        }

        private void UpdateActionState()
        {
            bool ok = !_templateError && !string.IsNullOrWhiteSpace(PreviewSqlBox.Text);
            InsertButton.IsEnabled = ok;
            RunButton.IsEnabled = ok;
        }

        private void Insert_Click(object sender, RoutedEventArgs e)
        {
            if (_templateError || string.IsNullOrWhiteSpace(PreviewSqlBox.Text)) return;
            ExecuteImmediately = false;
            DialogResult = true;
        }

        private void RunNow_Click(object sender, RoutedEventArgs e)
        {
            if (_templateError || string.IsNullOrWhiteSpace(PreviewSqlBox.Text)) return;
            ExecuteImmediately = true;
            DialogResult = true;
        }
    }
}
