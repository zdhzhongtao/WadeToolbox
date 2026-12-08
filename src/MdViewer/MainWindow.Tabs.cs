using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>标签栏里的一页。只存路径和标题，内容始终只有一份（单 WebView）。</summary>
    public sealed class TabEntry
    {
        public string Path { get; set; }
        public string Title { get; set; }
        public bool IsEpub { get; set; }
    }

    /// <summary>
    /// 多标签。
    ///
    /// 刻意**不是**「每页一个 WebView2」：一个视图就是一组 Chromium 渲染进程（实测 7 进程 ~420MB），
    /// 开五个标签直接 2GB。这里只有一份视图，切标签 = 换文档内容，滚动位置按路径各存各的
    /// （复用 settings 里的 ScrollPositions），切回来还在原处。
    /// </summary>
    public partial class MainWindow
    {
        private readonly List<TabEntry> _tabs = new List<TabEntry>();
        private bool _switchingTab;

        private TabEntry FindTab(string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            foreach (var tab in _tabs)
            {
                if (NoteStore.SamePath(tab.Path, path)) return tab;
            }
            return null;
        }

        /// <summary>打开文档时登记一个标签（已存在就只更新标题）。</summary>
        private void TouchTab(string path, bool isEpub)
        {
            if (string.IsNullOrEmpty(path)) return;

            var tab = FindTab(path);
            if (tab == null)
            {
                tab = new TabEntry { Path = path, IsEpub = isEpub };
                _tabs.Add(tab);
                if (_tabs.Count > 20) _tabs.RemoveAt(0);
            }
            tab.Title = Path.GetFileNameWithoutExtension(path);
            tab.IsEpub = isEpub;

            PersistTabs();
            RefreshTabBar();
        }

        private void PersistTabs()
        {
            var paths = new List<string>();
            foreach (var tab in _tabs) paths.Add(tab.Path);
            App.Settings.OpenTabs = paths;
            App.SaveSettings();
        }

        /// <summary>启动时按上次的标签列表铺好标签栏，并把上次看的那篇激活。</summary>
        private void RestoreTabsOnStartup()
        {
            _tabs.Clear();
            foreach (string path in App.Settings.OpenTabs)
            {
                if (string.IsNullOrWhiteSpace(path)) continue;

                // 老配置里可能存着 "C:/a/b.md" 这种正斜杠写法，统一成完整路径再收进来，
                // 否则加进来的是另一条字符串，同一篇文档会出现两个标签
                string full;
                try { full = Path.GetFullPath(path); }
                catch (Exception) { continue; }

                if (!File.Exists(full)) continue;
                if (_tabs.Exists(t => NoteStore.SamePath(t.Path, full))) continue;

                _tabs.Add(new TabEntry
                {
                    Path = full,
                    Title = Path.GetFileNameWithoutExtension(full),
                    IsEpub = EpubReader.IsEpubFile(full)
                });
            }
            RefreshTabBar();
        }

        /// <summary>重建标签栏。数量一般不超过十个，直接整条重画比增量维护省心。</summary>
        private void RefreshTabBar()
        {
            if (TabBarHost == null) return;

            TabBarHost.Children.Clear();
            TabBar.Visibility = _tabs.Count == 0 ? Visibility.Collapsed : Visibility.Visible;

            bool prevActive = false;
            Border activeBorder = null;

            for (int i = 0; i < _tabs.Count; i++)
            {
                TabEntry tab = _tabs[i];
                bool active = NoteStore.SamePath(tab.Path, _currentPath);
                bool showDirtyDot = active && _editDirty;

                if (i > 0 && !active && !prevActive)
                {
                    var sep = new Border
                    {
                        Width = 1,
                        Height = 15,
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    sep.SetResourceReference(Border.BackgroundProperty, "ThemeDivider");
                    TabBarHost.Children.Add(sep);
                }
                prevActive = active;

                var panel = new StackPanel { Orientation = Orientation.Horizontal };

                if (showDirtyDot)
                {
                    var dot = new System.Windows.Shapes.Ellipse
                    {
                        Width = 6,
                        Height = 6,
                        Margin = new Thickness(0, 0, 6, 0),
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    dot.SetResourceReference(System.Windows.Shapes.Shape.FillProperty, "ThemeAccent");
                    panel.Children.Add(dot);
                }

                var label = new TextBlock
                {
                    Text = tab.Title,
                    MaxWidth = 170,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    VerticalAlignment = VerticalAlignment.Center,
                    FontSize = 12.5
                };
                label.SetResourceReference(TextBlock.ForegroundProperty, active ? "ThemeTextPrimary" : "ThemeTextSecondary");
                panel.Children.Add(label);

                var closeIcon = new System.Windows.Shapes.Path
                {
                    Data = Geometry.Parse("M 0,0 L 8,8 M 8,0 L 0,8"),
                    StrokeThickness = 1.3,
                    StrokeStartLineCap = PenLineCap.Round,
                    StrokeEndLineCap = PenLineCap.Round,
                    Stretch = Stretch.None,
                    HorizontalAlignment = HorizontalAlignment.Center,
                    VerticalAlignment = VerticalAlignment.Center
                };
                closeIcon.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeTextMuted");

                var close = new Border
                {
                    Width = 18,
                    Height = 18,
                    Margin = new Thickness(6, 0, 0, 0),
                    Background = Brushes.Transparent,
                    Cursor = Cursors.Hand,
                    VerticalAlignment = VerticalAlignment.Center,
                    ToolTip = "关闭这个标签 (Ctrl+W)",
                    Child = closeIcon
                };

                close.MouseEnter += (s, e) => closeIcon.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeTextPrimary");
                close.MouseLeave += (s, e) => closeIcon.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeTextMuted");
                close.MouseLeftButtonDown += (s, e) =>
                {
                    e.Handled = true;
                    CloseTab(tab.Path);
                };
                panel.Children.Add(close);

                var border = new Border
                {
                    Height = 34,
                    Padding = new Thickness(12, 0, 8, 0),
                    Margin = new Thickness(0),
                    CornerRadius = new CornerRadius(7, 7, 0, 0),
                    Cursor = Cursors.Hand,
                    BorderThickness = new Thickness(0),
                    Child = panel,
                    Tag = tab.Path,
                    ToolTip = tab.Path
                };
                if (active)
                {
                    border.SetResourceReference(Border.BackgroundProperty, "ThemeWindowBg");
                    activeBorder = border;
                }
                else
                {
                    border.Background = Brushes.Transparent;
                    border.MouseEnter += (s, e) => border.SetResourceReference(Border.BackgroundProperty, "ThemeHoverBg");
                    border.MouseLeave += (s, e) => border.Background = Brushes.Transparent;
                }

                border.MouseLeftButtonDown += Tab_Click;
                border.MouseDown += Tab_MouseDown;
                border.ContextMenu = BuildTabMenu(tab.Path);
                TabBarHost.Children.Add(border);
            }

            if (activeBorder != null)
            {
                activeBorder.Loaded += (s, e) =>
                {
                    try { activeBorder.BringIntoView(); } catch (Exception) { }
                };
            }
        }

        private ContextMenu BuildTabMenu(string path)
        {
            var menu = new ContextMenu();

            var close = new MenuItem { Header = "关闭" };
            close.Click += (s, e) => CloseTab(path);
            menu.Items.Add(close);

            var others = new MenuItem { Header = "关闭其他", IsEnabled = _tabs.Count > 1 };
            others.Click += (s, e) => CloseOtherTabs(path);
            menu.Items.Add(others);

            menu.Items.Add(new Separator());

            var reveal = new MenuItem { Header = "打开所在文件夹" };
            reveal.Click += (s, e) =>
            {
                try { RevealInExplorer(path); }
                catch (Exception ex) { Log.Error("打开资源管理器失败", ex); }
            };
            menu.Items.Add(reveal);

            return menu;
        }

        private void Tab_Click(object sender, MouseButtonEventArgs e)
        {
            var border = sender as Border;
            if (border == null) return;
            string path = border.Tag as string;
            if (string.IsNullOrEmpty(path)) return;
            if (NoteStore.SamePath(path, _currentPath)) return;

            e.Handled = true;
            _ = SwitchTabAsync(path);
        }

        /// <summary>中键关标签 —— 浏览器习惯，用户会下意识去点。</summary>
        private void Tab_MouseDown(object sender, MouseButtonEventArgs e)
        {
            if (e.ChangedButton != MouseButton.Middle) return;
            var border = sender as Border;
            if (border == null) return;
            string path = border.Tag as string;
            if (string.IsNullOrEmpty(path)) return;
            e.Handled = true;
            CloseTab(path);
        }

        /// <summary>点标签栏空白处：没别的意思，只是别把点击漏到下面的工具栏。</summary>
        private void TabBar_MouseDown(object sender, MouseButtonEventArgs e)
        {
            if (e.ChangedButton == MouseButton.Middle) e.Handled = true;
        }

        private void AutoScrollTabBar()
        {
            try { TabScroller.ScrollToRightEnd(); }
            catch (Exception) { }
        }

        /// <summary>切到某个已打开的标签。</summary>
        private async Task SwitchTabAsync(string path, bool force = false)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (_switchingTab && !force) return;
            if (_tabs.Count == 0) return;

            _switchingTab = true;
            try
            {
                if (!await ConfirmDiscardChangesAsync()) return;
                if (!File.Exists(path))
                {
                    MessageBox.Show("这个文件已经不在了：\n" + path, "打不开");
                    _switchingTab = false;
                    await CloseTabAsync(path);
                    return;
                }
                await LoadDocumentAsync(path, false);
            }
            finally
            {
                _switchingTab = false;
                RefreshTabBar();
            }
        }

        private async Task CloseCurrentTabAsync()
        {
            if (_session.IsUntitled)
            {
                if (!await ConfirmDiscardChangesAsync()) return;
                ShowWelcome();
                return;
            }
            if (string.IsNullOrEmpty(_currentPath)) return;
            await CloseTabAsync(_currentPath);
        }

        private async Task SwitchRelativeTabAsync(int delta)
        {
            if (_tabs.Count < 2) return;
            int idx = _tabs.FindIndex(t => NoteStore.SamePath(t.Path, _currentPath));
            if (idx < 0) idx = 0;
            int next = (idx + delta + _tabs.Count) % _tabs.Count;
            await SwitchTabAsync(_tabs[next].Path);
        }

        private async Task SwitchTabByIndexAsync(int index)
        {
            if (index < 0 || index >= _tabs.Count) return;
            if (NoteStore.SamePath(_tabs[index].Path, _currentPath)) return;
            await SwitchTabAsync(_tabs[index].Path);
        }

        /// <summary>关掉一个标签；关的是当前页就切到邻居，一个不剩就回欢迎页。</summary>
        private void CloseTab(string path)
        {
            _ = CloseTabAsync(path);
        }

        private async Task CloseTabAsync(string path)
        {
            bool affectsCurrent = NoteStore.SamePath(path, _currentPath) || FindTab(_currentPath) == null;
            if (affectsCurrent && !await ConfirmDiscardChangesAsync()) return;
            var tab = FindTab(path);
            if (tab == null) return;

            int index = _tabs.IndexOf(tab);
            _tabs.Remove(tab);
            PersistTabs();

            if (_tabs.Count == 0)
            {
                RefreshTabBar();
                ShowWelcome();
                return;
            }

            bool currentStillOpen = FindTab(_currentPath) != null;
            bool wasActive = NoteStore.SamePath(path, _currentPath) || !currentStillOpen;
            if (!wasActive)
            {
                RefreshTabBar();
                return;
            }

            int next = Math.Min(index, _tabs.Count - 1);
            await SwitchTabAsync(_tabs[next].Path, force: true);
        }

        private void CloseOtherTabs(string path)
        {
            _ = CloseOtherTabsAsync(path);
        }

        private async Task CloseOtherTabsAsync(string path)
        {
            // 保留的是当前激活标签时不需要提示放弃当前标签的未保存改动
            bool keepingActive = NoteStore.SamePath(path, _currentPath);
            if (!keepingActive && !await ConfirmDiscardChangesAsync()) return;
            var keep = FindTab(path);
            if (keep == null) return;

            _tabs.Clear();
            _tabs.Add(keep);
            PersistTabs();
            RefreshTabBar();

            if (!keepingActive) await SwitchTabAsync(path, force: true);
        }

        private static Brush Res(string key, Brush fallback)
        {
            object value = null;
            try { value = Application.Current?.TryFindResource(key); }
            catch (Exception) { }
            return value as Brush ?? fallback;
        }
    }
}
