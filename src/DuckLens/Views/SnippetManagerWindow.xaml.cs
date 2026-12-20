using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using DuckLens.Core;
using Log = DuckLens.Log;
using DuckLens.Core.Persistence;

namespace DuckLens.Views
{
    public partial class SnippetManagerWindow : Window
    {
        public sealed class HistoryRowView
        {
            public SqlHistoryEntry Entry { get; set; }
            public string TimeText => Entry.ExecutedAt.ToString("yyyy-MM-dd HH:mm:ss");
            public string StatusText => Entry.Succeeded ? "成功" : "失败";
            public string RowsText => Entry.Succeeded ? Entry.RowCount.ToString("N0") : "-";
            public string DurationText => Entry.DurationMs + " ms";
            public string PreviewSql
            {
                get
                {
                    string s = (Entry.Sql ?? string.Empty).Replace("\r\n", " ").Replace('\n', ' ').Replace('\r', ' ');
                    // 单次正则折叠空白，避免超长 SQL 上 O(n²) 的循环替换
                    s = System.Text.RegularExpressions.Regex.Replace(s, @"\s+", " ");
                    return s.Length > 160 ? s.Substring(0, 160) + "…" : s;
                }
            }
        }

        private readonly SnippetStore _snippetStore;
        private readonly HistoryStore _historyStore;
        private readonly Action<string, string> _insertSqlCallback;
        private SqlSnippet _editingSnippet;

        public SnippetManagerWindow(
            SnippetStore snippetStore,
            HistoryStore historyStore,
            Action<string, string> insertSqlCallback,
            int initialTabIndex = 0,
            string prefillSql = null)
        {
            InitializeComponent();
            _snippetStore = snippetStore;
            _historyStore = historyStore;
            _insertSqlCallback = insertSqlCallback;

            MainTabs.SelectedIndex = initialTabIndex == 1 ? 1 : 0;
            RefreshSnippets();
            RefreshHistory();

            if (!string.IsNullOrWhiteSpace(prefillSql))
            {
                _editingSnippet = null;
                SnippetNameBox.Text = string.Empty;
                SnippetCategoryBox.Text = "常用";
                SnippetSqlBox.Text = prefillSql;
                MainTabs.SelectedIndex = 0;
                SnippetNameBox.Focus();
            }
        }

        private void RefreshSnippets()
        {
            string kw = (SnippetSearchBox.Text ?? string.Empty).Trim();
            IEnumerable<SqlSnippet> query = _snippetStore.Items;
            if (kw.Length > 0)
            {
                query = query.Where(s =>
                    s.Name.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0 ||
                    s.Category.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0 ||
                    s.Sql.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0);
            }
            SnippetListBox.ItemsSource = query.ToList();
        }

        private void RefreshHistory()
        {
            string kw = (HistorySearchBox.Text ?? string.Empty).Trim();
            IEnumerable<SqlHistoryEntry> query = _historyStore.Entries;
            if (kw.Length > 0)
                query = query.Where(h => h.Sql.IndexOf(kw, StringComparison.OrdinalIgnoreCase) >= 0);
            HistoryGrid.ItemsSource = query.Select(e => new HistoryRowView { Entry = e }).ToList();
        }

        private void SnippetSearchBox_TextChanged(object sender, TextChangedEventArgs e) => RefreshSnippets();
        private void HistorySearchBox_TextChanged(object sender, TextChangedEventArgs e) => RefreshHistory();

        private void SnippetListBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            var s = SnippetListBox.SelectedItem as SqlSnippet;
            if (s == null) return;
            _editingSnippet = s;
            SnippetNameBox.Text = s.Name;
            SnippetCategoryBox.Text = s.Category;
            SnippetSqlBox.Text = s.Sql;
        }

        private void NewSnippet_Click(object sender, RoutedEventArgs e)
        {
            _editingSnippet = null;
            SnippetListBox.SelectedItem = null;
            SnippetNameBox.Text = string.Empty;
            SnippetCategoryBox.Text = "常用";
            SnippetSqlBox.Text = string.Empty;
            SnippetNameBox.Focus();
        }

        private void SaveSnippet_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                if (_editingSnippet == null)
                {
                    var added = _snippetStore.Add(SnippetNameBox.Text, SnippetSqlBox.Text, SnippetCategoryBox.Text);
                    _editingSnippet = added;
                }
                else
                {
                    _snippetStore.Update(_editingSnippet.Id, SnippetNameBox.Text, SnippetSqlBox.Text, SnippetCategoryBox.Text);
                }
                RefreshSnippets();
                SnippetListBox.SelectedItem = _editingSnippet;
            }
            catch (FriendlyException ex)
            {
                MessageBox.Show(this, ex.Message, "保存失败", MessageBoxButton.OK, MessageBoxImage.Information);
            }
            catch (Exception ex)
            {
                Log.Error("保存收藏片段失败", ex);
                MessageBox.Show(this, "保存收藏片段失败：" + ex.Message, "保存失败", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }

        private void DeleteSnippet_Click(object sender, RoutedEventArgs e)
        {
            var s = SnippetListBox.SelectedItem as SqlSnippet;
            if (s == null) return;
            if (MessageBox.Show(this, $"确认删除收藏片段「{s.Name}」？", "确认", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
                return;
            _snippetStore.Remove(s.Id);
            _editingSnippet = null;
            SnippetNameBox.Text = string.Empty;
            SnippetSqlBox.Text = string.Empty;
            RefreshSnippets();
        }

        private void UseSnippet_Click(object sender, RoutedEventArgs e)
        {
            string sql = SnippetSqlBox.Text;
            if (string.IsNullOrWhiteSpace(sql)) return;
            _insertSqlCallback?.Invoke(sql, string.IsNullOrWhiteSpace(SnippetNameBox.Text) ? "收藏片段" : SnippetNameBox.Text.Trim());
            Close();
        }

        private void SnippetListBox_MouseDoubleClick(object sender, MouseButtonEventArgs e) => UseSnippet_Click(sender, e);

        private void HistoryGrid_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            var row = HistoryGrid.SelectedItem as HistoryRowView;
            HistoryPreviewBox.Text = row == null ? string.Empty : row.Entry.Sql;
        }

        private void HistoryGrid_MouseDoubleClick(object sender, MouseButtonEventArgs e) => UseHistory_Click(sender, e);

        private void UseHistory_Click(object sender, RoutedEventArgs e)
        {
            var row = HistoryGrid.SelectedItem as HistoryRowView;
            if (row == null) return;
            _insertSqlCallback?.Invoke(row.Entry.Sql, "历史查询");
            Close();
        }

        private void BookmarkHistory_Click(object sender, RoutedEventArgs e)
        {
            var row = HistoryGrid.SelectedItem as HistoryRowView;
            if (row == null) return;
            _editingSnippet = null;
            SnippetListBox.SelectedItem = null;
            SnippetNameBox.Text = "常用查询 " + DateTime.Now.ToString("MMdd_HHmm");
            SnippetCategoryBox.Text = "对账";
            SnippetSqlBox.Text = row.Entry.Sql;
            MainTabs.SelectedIndex = 0;
            SnippetNameBox.Focus();
            SnippetNameBox.SelectAll();
        }

        private void ClearHistory_Click(object sender, RoutedEventArgs e)
        {
            if (MessageBox.Show(this, "确认清空全部历史记录？", "确认", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
                return;
            _historyStore.Clear();
            RefreshHistory();
            HistoryPreviewBox.Text = string.Empty;
        }
    }
}
