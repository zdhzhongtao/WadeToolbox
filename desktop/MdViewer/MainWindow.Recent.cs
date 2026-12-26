using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>最近列表 / 起始页里的一行。</summary>
    public sealed class RecentRow
    {
        public string Path { get; set; }
        public string Name { get; set; }
        public string Dir { get; set; }
        public string When { get; set; }
        public bool Missing { get; set; }
        public Brush NameFg { get; set; }
    }

    public partial class MainWindow
    {
        private const int WelcomeRecentCount = 6;


        // ───────────────────────── 数据 ─────────────────────────

        private List<RecentRow> BuildRecentRows(int limit)
        {
            var rows = new List<RecentRow>();
            var entries = RecentFiles.Normalize(App.Settings.RecentEntries);
            App.Settings.RecentEntries = entries;

            Brush normal = Resolve("ThemeTextPrimary", Brushes.Transparent);
            Brush missing = Resolve("ThemeTextMuted", Brushes.Transparent);
            int count = 0;

            foreach (var entry in entries)
            {
                if (limit > 0 && count >= limit) break;
                bool exists = RecentFiles.Exists(entry.Path);
                string name = System.IO.Path.GetFileName(entry.Path);
                string dir = System.IO.Path.GetDirectoryName(entry.Path) ?? string.Empty;

                rows.Add(new RecentRow
                {
                    Path = entry.Path,
                    Name = exists ? name : name + "（已删除）",
                    Dir = dir,
                    When = RecentFiles.Describe(entry, DateTimeOffset.Now),
                    Missing = !exists,
                    NameFg = exists ? normal : missing
                });
                count++;
            }
            return rows;
        }

        private static Brush Resolve(string key, Brush fallback)
        {
            object value = Application.Current != null ? Application.Current.TryFindResource(key) : null;
            return value as Brush ?? fallback;
        }

        private void AddRecent(string path, bool save = true)
        {
            App.Settings.RecentEntries = RecentFiles.Add(App.Settings.RecentEntries, path, DateTimeOffset.Now);
            if (save) App.SaveSettings();
            if (WelcomePanel != null && WelcomePanel.Visibility == Visibility.Visible) UpdateWelcomeRecent();
            if (RecentPopup != null && RecentPopup.IsOpen) RefreshRecentList();
        }

        /// <summary>文件打不开时顺手把它从最近列表里摘掉，不打扰用户。</summary>
        private void RemoveRecentSilently(string path)
        {
            int before = App.Settings.RecentEntries == null ? 0 : App.Settings.RecentEntries.Count;
            App.Settings.RecentEntries = RecentFiles.Remove(App.Settings.RecentEntries, path);
            if (App.Settings.RecentEntries.Count != before)
            {
                App.SaveSettings();
                UpdateWelcomeRecent();
            }
        }

        private void UpdateWelcomeRecent()
        {
            if (WelcomeRecentList == null || WelcomeRecentBox == null) return;
            var rows = BuildRecentRows(WelcomeRecentCount);
            WelcomeRecentBox.Visibility = rows.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
            WelcomeRecentList.ItemsSource = rows;
            if (WelcomeRecentHint != null)
                WelcomeRecentHint.Text = rows.Count >= WelcomeRecentCount ? "最近 " + WelcomeRecentCount + " 份" : string.Empty;
        }

        private void RefreshWelcomeRecent()
        {
            UpdateWelcomeRecent();
            if (RecentPopup != null && RecentPopup.IsOpen) RefreshRecentList();
        }

        // ───────────────────────── 下拉面板 ─────────────────────────

        private void Recent_Click(object sender, RoutedEventArgs e)
        {
            if (RecentPopup.IsOpen)
            {
                RecentPopup.IsOpen = false;
                return;
            }
            if (!EnsureRecentPopup()) return;

            _suppressRecentFilter = true;
            RecentFilter.Text = string.Empty;
            _suppressRecentFilter = false;

            // 最近面板锚在标题栏下方；菜单关闭可能连带关掉 StaysOpen=false 的 Popup，延迟一拍再打开。
            RecentPopup.PlacementTarget = Toolbar;
            RecentPopup.Placement = System.Windows.Controls.Primitives.PlacementMode.Bottom;
            RefreshRecentList();
            Dispatcher.BeginInvoke(new Action(() =>
            {
                RecentPopup.IsOpen = true;
                RecentFilter.Focus();
            }), System.Windows.Threading.DispatcherPriority.ContextIdle);
        }

        private void RefreshRecentList()
        {
            string filter = (RecentFilter.Text ?? string.Empty).Trim();
            var rows = BuildRecentRows(0);

            if (filter.Length > 0)
            {
                var filtered = new List<RecentRow>();
                foreach (var row in rows)
                {
                    if (row.Path.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0 ||
                        row.Name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0)
                        filtered.Add(row);
                }
                rows = filtered;
            }

            RecentList.ItemsSource = rows;
            RecentEmpty.Visibility = rows.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            RecentEmpty.Text = filter.Length > 0 ? "没有匹配的文件" : "还没有打开过文件";

            if (rows.Count > 0)
            {
                RecentList.SelectedIndex = 0;
                RecentList.ScrollIntoView(rows[0]);
            }
        }

        private void RecentFilter_TextChanged(object sender, TextChangedEventArgs e)
        {
            if (_suppressRecentFilter) return;
            RefreshRecentList();
        }

        private void RecentFilter_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Down && RecentList.Items.Count > 0)
            {
                RecentList.Focus();
                if (RecentList.SelectedIndex < 0) RecentList.SelectedIndex = 0;
                e.Handled = true;
            }
            else if (e.Key == Key.Enter)
            {
                OpenSelectedRecent(RecentList);
                e.Handled = true;
            }
            else if (e.Key == Key.Escape)
            {
                RecentPopup.IsOpen = false;
                e.Handled = true;
            }
        }

        private void RecentList_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            // 只做视觉选中，不自动打开
        }

        private void RecentList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            OpenSelectedRecent(RecentList);
        }

        private void RecentList_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter)
            {
                OpenSelectedRecent(RecentList);
                e.Handled = true;
            }
            else if (e.Key == Key.Delete)
            {
                RemoveSelectedRecent();
                e.Handled = true;
            }
            else if (e.Key == Key.Escape)
            {
                RecentPopup.IsOpen = false;
                e.Handled = true;
            }
        }

        private void RemoveSelectedRecent()
        {
            var row = RecentList.SelectedItem as RecentRow;
            if (row == null) return;

            int index = RecentList.SelectedIndex;
            App.Settings.RecentEntries = RecentFiles.Remove(App.Settings.RecentEntries, row.Path);
            App.SaveSettings();
            RefreshRecentList();
            UpdateWelcomeRecent();

            if (RecentList.Items.Count > 0)
                RecentList.SelectedIndex = Math.Min(index, RecentList.Items.Count - 1);
            StatusRight.Text = "已从最近列表移除：" + System.IO.Path.GetFileName(row.Path);
        }

        private void RecentClear_Click(object sender, RoutedEventArgs e)
        {
            App.Settings.RecentEntries = new List<RecentEntry>();
            App.SaveSettings();
            RefreshRecentList();
            UpdateWelcomeRecent();
            StatusRight.Text = "最近列表已清空";
        }

        private void OpenSelectedRecent(ListBox list)
        {
            var row = list == null ? null : list.SelectedItem as RecentRow;
            if (row == null) return;

            RecentPopup.IsOpen = false;
            if (row.Missing)
            {
                if (AppDialog.Confirm(this,
                    "这个文件已经不在原来的位置了：\n" + row.Path + "\n\n要把它从最近列表里移除吗？",
                    "文件找不到", "移除", "保留", AppDialogIcon.Question))
                {
                    App.Settings.RecentEntries = RecentFiles.Remove(App.Settings.RecentEntries, row.Path);
                    App.SaveSettings();
                    UpdateWelcomeRecent();
                }
                return;
            }

            OpenFile(row.Path, true);
        }

        // ───────────────────────── 起始页的最近列表 ─────────────────────────

        private void WelcomeRecentList_DoubleClick(object sender, MouseButtonEventArgs e)
        {
            OpenSelectedRecent(WelcomeRecentList);
        }

        private void WelcomeRecentList_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter)
            {
                OpenSelectedRecent(WelcomeRecentList);
                e.Handled = true;
            }
            else if (e.Key == Key.Delete)
            {
                var row = WelcomeRecentList.SelectedItem as RecentRow;
                if (row == null) return;
                App.Settings.RecentEntries = RecentFiles.Remove(App.Settings.RecentEntries, row.Path);
                App.SaveSettings();
                UpdateWelcomeRecent();
                e.Handled = true;
            }
        }

        // ───────────────────────── 前进 / 后退 ─────────────────────────

        private void PushHistory(string path)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (_historyIndex >= 0 && _historyIndex < _history.Count &&
                string.Equals(_history[_historyIndex], path, StringComparison.OrdinalIgnoreCase))
                return;

            // 从中间开了新文档，后面的前进记录作废
            if (_historyIndex < _history.Count - 1)
                _history.RemoveRange(_historyIndex + 1, _history.Count - _historyIndex - 1);

            _history.Add(path);
            _historyIndex = _history.Count - 1;
            UpdateNavButtons();
        }

        private async void Back_Click(object sender, RoutedEventArgs e)
        {
            if (_historyIndex <= 0) return;
            string target = _history[_historyIndex - 1];
            if (!File.Exists(target))
            {
                _history.RemoveAt(_historyIndex - 1);
                _historyIndex--;
                UpdateNavButtons();
                StatusRight.Text = "历史记录里的文件已不存在";
                return;
            }
            if (!await ConfirmDiscardChangesAsync()) return;
            _historyIndex--;
            UpdateNavButtons();
            await OpenFileAsync(target, false);
        }

        private async void Forward_Click(object sender, RoutedEventArgs e)
        {
            if (_historyIndex < 0 || _historyIndex >= _history.Count - 1) return;
            string target = _history[_historyIndex + 1];
            if (!File.Exists(target))
            {
                _history.RemoveAt(_historyIndex + 1);
                UpdateNavButtons();
                StatusRight.Text = "历史记录里的文件已不存在";
                return;
            }
            if (!await ConfirmDiscardChangesAsync()) return;
            _historyIndex++;
            UpdateNavButtons();
            await OpenFileAsync(target, false);
        }

    }
}
