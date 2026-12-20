using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Input;
using DuckLens.Core;
using DuckLens.Core.Engine;
using DuckLens.Core.Export;

namespace DuckLens.Views
{
    public partial class ProfileWindow : Window
    {
        public sealed class TopRowView
        {
            public string RawValue { get; set; }
            public bool IsNull { get; set; }
            public string DisplayValue { get; set; }
            public string CountText { get; set; }
            public string PercentText { get; set; }
            public double BarWidth { get; set; }
        }

        private readonly ColumnProfile _profile;
        private readonly Action<string> _insertSqlCallback;

        public ProfileWindow(ColumnProfile profile, Action<string> insertSqlCallback)
        {
            InitializeComponent();
            _profile = profile;
            _insertSqlCallback = insertSqlCallback;

            Title = $"列数据画像 · {profile.TableAlias}.{profile.ColumnName}";
            TitleTextBlock.Text = $"{profile.TableAlias}.{profile.ColumnName}";
            SubtitleTextBlock.Text = $"类型：{profile.DataType} · 耗时：{profile.Elapsed.TotalMilliseconds:N0} ms";

            TotalRowsText.Text = profile.TotalRows.ToString("N0");
            NullCountText.Text = profile.NullCount.ToString("N0");
            NullPctText.Text = $"占比 {profile.NullPercent:F1}%";
            DistinctCountText.Text = profile.DistinctCount.ToString("N0");
            DistinctPctText.Text = $"基数 {profile.DistinctPercent:F1}%";
            EmptyStrText.Text = profile.EmptyStringCount.ToString("N0");
            LengthText.Text = (profile.MinLength.HasValue && profile.MaxLength.HasValue)
                ? $"长度 {profile.MinLength} ~ {profile.MaxLength}"
                : "长度 -";

            MinValText.Text = (profile.NumericExtremes ? profile.MinValue : profile.MinValue) ?? "(NULL)";
            MinValText.ToolTip = (profile.NumericExtremes ? "数值最小：" : "最小：") + MinValText.Text;
            MaxValText.Text = (profile.NumericExtremes ? profile.MaxValue : profile.MaxValue) ?? "(NULL)";
            MaxValText.ToolTip = (profile.NumericExtremes ? "数值最大：" : "最大：") + MaxValText.Text;
            LengthText.ToolTip = "最短值：" + (profile.ShortestValue ?? "-") + "\n最长值：" + (profile.LongestValue ?? "-");

            double maxPct = profile.TopValues.Count > 0 ? Math.Max(0.01, profile.TopValues.Max(v => v.Percent)) : 1;
            var rows = profile.TopValues.Select(v => new TopRowView
            {
                RawValue = v.Value,
                IsNull = v.IsNull,
                DisplayValue = v.IsNull ? "(NULL)" : (v.Value.Length == 0 ? "(空字符串)" : v.Value),
                CountText = v.Count.ToString("N0"),
                PercentText = $"{v.Percent:F1}%",
                BarWidth = Math.Max(3, 114.0 * v.Percent / maxPct)
            }).ToList();

            TopGrid.ItemsSource = rows;
        }

        private TopRowView SelectedRow => TopGrid.SelectedItem as TopRowView;

        private void TopGrid_PreviewMouseRightButtonDown(object sender, MouseButtonEventArgs e)
        {
            // 右键先选中所点行，避免菜单作用于上一次选中的行
            DependencyObject src = e.OriginalSource as DependencyObject;
            while (src != null && !(src is System.Windows.Controls.DataGridRow)) src = System.Windows.Media.VisualTreeHelper.GetParent(src);
            if (src is System.Windows.Controls.DataGridRow row) row.IsSelected = true;
        }

        private void CopyValue_Click(object sender, RoutedEventArgs e)
        {
            var row = SelectedRow;
            if (row == null) return;
            string text = row.IsNull ? "(NULL)" : (row.RawValue ?? string.Empty);
            try { Clipboard.SetText(text); }
            catch (Exception) { try { Clipboard.SetDataObject(text, true); } catch { } }
        }

        private void FilterSql_Click(object sender, RoutedEventArgs e)
        {
            EmitFilterSql(SelectedRow);
        }

        private void TopGrid_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            EmitFilterSql(SelectedRow);
        }

        private void EmitFilterSql(TopRowView row)
        {
            if (row == null || _insertSqlCallback == null) return;
            string alias = SqlIdentifier.QuoteIfNeeded(_profile.TableAlias);
            string col = SqlIdentifier.QuoteIfNeeded(_profile.ColumnName);
            string cond = row.IsNull
                ? $"{col} IS NULL"
                : $"CAST({col} AS VARCHAR) = {SqlIdentifier.QuoteLiteral(row.RawValue)}";
            string sql = $"-- 按画像值筛选：{_profile.TableAlias}.{_profile.ColumnName}\r\nSELECT *\r\nFROM {alias}\r\nWHERE {cond}\r\nLIMIT 500;";
            _insertSqlCallback(sql);
            Close();
        }

        private void CopyMarkdown_Click(object sender, RoutedEventArgs e)
        {
            var headers = new[] { "值", "频次", "占比" };
            var rows = _profile.TopValues.Select(v => new[]
            {
                v.IsNull ? "(NULL)" : (v.Value.Length == 0 ? "(空字符串)" : v.Value),
                v.Count.ToString("N0"),
                $"{v.Percent:F1}%"
            }).ToList();
            try { Clipboard.SetText(MarkdownTableFormatter.Format(headers, rows)); }
            catch (Exception) { }
        }
    }
}
