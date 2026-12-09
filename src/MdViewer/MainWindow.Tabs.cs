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
        private readonly Stack<string> _closedTabs = new Stack<string>();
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
            bool hasUntitled = _session.IsUntitled;
            TabBar.Visibility = (_tabs.Count == 0 && !hasUntitled) ? Visibility.Collapsed : Visibility.Visible;

            bool prevActive = false;
            Border activeBorder = null;

            // 同名文件自动用父目录名消歧（例如 docs/README 与 app/README）
            var titleCounts = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            foreach (var t in _tabs)
            {
                string key = t.Title ?? string.Empty;
                titleCounts[key] = titleCounts.TryGetValue(key, out int c) ? c + 1 : 1;
            }

            for (int i = 0; i < _tabs.Count; i++)
            {
                TabEntry tab = _tabs[i];
                bool active = !hasUntitled && NoteStore.SamePath(tab.Path, _currentPath);
                bool showDirtyDot = active && _editDirty;

                string displayTitle = tab.Title;
                if (titleCounts.TryGetValue(tab.Title ?? string.Empty, out int dup) && dup > 1)
                {
                    string parent = Path.GetFileName(Path.GetDirectoryName(tab.Path) ?? string.Empty);
                    if (!string.IsNullOrWhiteSpace(parent)) displayTitle = parent + "/" + tab.Title;
                }

                if (i > 0 && !active && !prevActive)
                {
                    AddTabDivider();
                }
                prevActive = active;

                var border = CreateTabBorder(
                    title: displayTitle,
                    toolTip: tab.Path,
                    active: active,
                    isFirst: i == 0,
                    showDirtyDot: showDirtyDot,
                    isEpub: tab.IsEpub,
                    closeToolTip: "关闭这个标签 (Ctrl+W)",
                    onClose: () => CloseTab(tab.Path));

                border.Tag = tab.Path;
                border.MouseLeftButtonDown += Tab_Click;
                border.MouseDown += Tab_MouseDown;
                border.ContextMenu = BuildTabMenu(tab.Path);
                TabBarHost.Children.Add(border);

                if (active) activeBorder = border;
            }

            // 新建未命名草稿同样在标签栏里拥有独立页签与 × 关闭按钮，不再出现“无处放弃/关闭”的死角
            // 未命名页签始终为活动态，自带左/右边线，切勿再额外插入 AddTabDivider（否则会出现双竖线）
            if (hasUntitled)
            {
                var untitledBorder = CreateTabBorder(
                    title: "未命名文档",
                    toolTip: "未命名草稿（尚未保存）",
                    active: true,
                    isFirst: _tabs.Count == 0,
                    showDirtyDot: _editDirty,
                    isEpub: false,
                    closeToolTip: "关闭草稿 (Ctrl+W)",
                    onClose: () => _ = CloseCurrentTabAsync());

                untitledBorder.MouseDown += (s, e) =>
                {
                    if (e.ChangedButton == MouseButton.Middle)
                    {
                        e.Handled = true;
                        _ = CloseCurrentTabAsync();
                    }
                };
                untitledBorder.ContextMenu = BuildUntitledTabMenu();
                TabBarHost.Children.Add(untitledBorder);
                activeBorder = untitledBorder;
            }

            // 标签栏末尾放一个紧凑的「+」新建文档按钮
            if (_tabs.Count > 0 || hasUntitled)
            {
                var newTabBtn = new Button
                {
                    Width = 26,
                    Height = 26,
                    Margin = new Thickness(6, 0, 6, 0),
                    VerticalAlignment = VerticalAlignment.Center,
                    ToolTip = "新建文档 (Ctrl+N)",
                    Style = Application.Current?.TryFindResource("FlatIconButton") as Style,
                    Content = new System.Windows.Shapes.Path
                    {
                        Data = Geometry.Parse("M8,3.5 V12.5 M3.5,8 H12.5"),
                        Style = Application.Current?.TryFindResource("StatusIconPath") as Style
                    }
                };
                newTabBtn.Click += (s, e) => _ = NewDocumentAsync();
                TabBarHost.Children.Add(newTabBtn);
            }

            if (activeBorder != null)
            {
                activeBorder.Loaded += (s, e) =>
                {
                    try { activeBorder.BringIntoView(); } catch (Exception) { }
                };
            }
        }

        private void AddTabDivider()
        {
            var sep = new Border
            {
                Width = 1,
                Height = 14,
                VerticalAlignment = VerticalAlignment.Center
            };
            sep.SetResourceReference(Border.BackgroundProperty, "ThemeDivider");
            TabBarHost.Children.Add(sep);
        }

        private Border CreateTabBorder(
            string title,
            string toolTip,
            bool active,
            bool isFirst,
            bool showDirtyDot,
            bool isEpub,
            string closeToolTip,
            Action onClose)
        {
            var panel = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                VerticalAlignment = VerticalAlignment.Center
            };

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
            else if (isEpub)
            {
                var badge = new TextBlock
                {
                    Text = "EPUB",
                    FontSize = 9.5,
                    FontWeight = FontWeights.SemiBold,
                    Margin = new Thickness(0, 0, 5, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                badge.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                panel.Children.Add(badge);
            }

            var label = new TextBlock
            {
                Text = title,
                MaxWidth = 170,
                TextTrimming = TextTrimming.CharacterEllipsis,
                VerticalAlignment = VerticalAlignment.Center,
                FontSize = 12.5,
                FontWeight = active ? FontWeights.SemiBold : FontWeights.Normal
            };
            label.SetResourceReference(TextBlock.ForegroundProperty, active ? "ThemeTextPrimary" : "ThemeTextSecondary");
            panel.Children.Add(label);

            var closeIcon = new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 0,0 L 7,7 M 7,0 L 0,7"),
                StrokeThickness = 1.35,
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
                CornerRadius = new CornerRadius(4),
                Background = Brushes.Transparent,
                Cursor = Cursors.Hand,
                VerticalAlignment = VerticalAlignment.Center,
                ToolTip = closeToolTip,
                Child = closeIcon
            };

            close.MouseEnter += (s, e) =>
            {
                close.SetResourceReference(Border.BackgroundProperty, "ThemeHoverBg");
                closeIcon.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeTextPrimary");
            };
            close.MouseLeave += (s, e) =>
            {
                close.Background = Brushes.Transparent;
                closeIcon.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeTextMuted");
            };
            close.MouseLeftButtonDown += (s, e) =>
            {
                e.Handled = true;
                onClose?.Invoke();
            };
            panel.Children.Add(close);

            // VS Code 风格满高紧贴式标签：无外围空隙、无双竖线，活动标签纯色底覆盖底线与正文无缝相连
            var border = new Border
            {
                Height = 33,
                Padding = new Thickness(12, 0, 8, 0),
                Margin = new Thickness(0),
                CornerRadius = new CornerRadius(0),
                VerticalAlignment = VerticalAlignment.Stretch,
                Cursor = Cursors.Hand,
                BorderThickness = active ? new Thickness(isFirst ? 0 : 1, 0, 1, 0) : new Thickness(0),
                Child = panel,
                ToolTip = toolTip
            };
            if (active)
            {
                border.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
                border.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            }
            else
            {
                border.Background = Brushes.Transparent;
                border.MouseEnter += (s, e) => border.SetResourceReference(Border.BackgroundProperty, "ThemeHoverBg");
                border.MouseLeave += (s, e) => border.Background = Brushes.Transparent;
            }
            return border;
        }

        private ContextMenu BuildUntitledTabMenu()
        {
            var menu = new ContextMenu();

            var save = new MenuItem { Header = "保存", InputGestureText = "Ctrl+S" };
            save.Click += (s, e) => _ = SaveAsync(false);
            menu.Items.Add(save);

            var discard = new MenuItem { Header = "关闭并放弃草稿", InputGestureText = "Ctrl+W" };
            discard.Click += (s, e) => _ = DiscardCurrentChangesAsync();
            menu.Items.Add(discard);

            return menu;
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

            var copyPath = new MenuItem { Header = "复制完整路径" };
            copyPath.Click += (s, e) =>
            {
                try { Clipboard.SetText(path); StatusRight.Text = "已复制路径"; }
                catch (Exception) { }
            };
            menu.Items.Add(copyPath);

            if (_closedTabs.Count > 0)
            {
                menu.Items.Add(new Separator());
                var reopen = new MenuItem { Header = "重新打开刚关闭的标签", InputGestureText = "Ctrl+Shift+T" };
                reopen.Click += (s, e) => _ = ReopenLastClosedTabAsync();
                menu.Items.Add(reopen);
            }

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
                    AppDialog.Warn(this, "这个文件已经不在了：\n" + path, "打不开");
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
                await CloseUntitledToFallbackAsync();
                return;
            }
            if (string.IsNullOrEmpty(_currentPath)) return;
            await CloseTabAsync(_currentPath);
        }

        /// <summary>关闭未命名草稿后，如果还有其他打开的标签，自动切回最后一个标签而不是退回欢迎页。</summary>
        private async Task CloseUntitledToFallbackAsync()
        {
            ImageStore.CleanupDraft(_draftId);
            _draftId = null;
            _editDirty = false;
            _session.IsUntitled = false;
            _currentMode = ModeRead;

            if (_tabs.Count > 0)
            {
                await SwitchTabAsync(_tabs[_tabs.Count - 1].Path, force: true);
                return;
            }

            ShowWelcome();
            RefreshTabBar();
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
            if (!string.IsNullOrWhiteSpace(tab.Path) && File.Exists(tab.Path))
                _closedTabs.Push(tab.Path);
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

        private async Task ReopenLastClosedTabAsync()
        {
            while (_closedTabs.Count > 0)
            {
                string path = _closedTabs.Pop();
                if (string.IsNullOrWhiteSpace(path) || !File.Exists(path)) continue;
                await OpenFileAsync(path, true);
                return;
            }
            StatusRight.Text = "没有可恢复的已关闭标签";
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
