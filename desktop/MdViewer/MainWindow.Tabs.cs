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

        /// <summary>固定标签：显示图钉，关闭其他标签时保留。</summary>
        public bool IsPinned { get; set; }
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
        private static readonly Geometry TabNewPlusGeometry = CreateFrozenGeometry("M8,3.5 V12.5 M3.5,8 H12.5");
        private static readonly Geometry TabPinGeometry = CreateFrozenGeometry("M9.8,2.2 L13.8,6.2 L11.6,6.9 L9.2,9.3 L6.7,6.8 L9.1,4.4 Z M6.3,9.8 L3,13");
        private static readonly Geometry TabCloseGeometry = CreateFrozenGeometry("M 0,0 L 7,7 M 7,0 L 0,7");

        private static Geometry CreateFrozenGeometry(string data)
        {
            var g = Geometry.Parse(data);
            g.Freeze();
            return g;
        }

        private readonly List<TabEntry> _tabs = new List<TabEntry>();
        private readonly Stack<string> _closedTabs = new Stack<string>();
        private bool _switchingTab;
        private string _tabDragPath;
        private Point _tabDragStart;
        private bool _suppressTabClick;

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
        private void TouchTab(string path, bool isEpub, bool deferSave = false)
        {
            if (string.IsNullOrEmpty(path)) return;

            var tab = FindTab(path);
            if (tab == null)
            {
                tab = new TabEntry { Path = path, IsEpub = isEpub };
                _tabs.Add(tab);
                while (_tabs.Count > 20)
                {
                    // 不淘汰固定标签、当前活动标签或刚打开的标签；全是固定/当前时宁可暂时超过 20 也不让当前标签消失
                    int drop = _tabs.FindIndex(t => !t.IsPinned
                        && !NoteStore.SamePath(t.Path, _currentPath)
                        && !NoteStore.SamePath(t.Path, path));
                    if (drop < 0) break;
                    _tabs.RemoveAt(drop);
                }
                SortPinnedFirst();
            }
            tab.Title = Path.GetFileNameWithoutExtension(path);
            tab.IsEpub = isEpub;

            PersistTabs(deferSave);
            RefreshTabBar();
        }

        private void PersistTabs(bool deferSave = false)
        {
            var paths = new List<string>();
            var pinned = new List<string>();
            foreach (var tab in _tabs)
            {
                paths.Add(tab.Path);
                if (tab.IsPinned) pinned.Add(tab.Path);
            }
            App.Settings.OpenTabs = paths;
            App.Settings.PinnedTabs = pinned;
            if (deferSave) App.SaveSettingsDeferred();
            else App.SaveSettings();
        }

        /// <summary>启动时按上次的标签列表铺好标签栏（不在 UI 线程逐个 File.Exists，改由后台异步清理失效标签）。</summary>
        private void RestoreTabsOnStartup(bool refreshUi = true)
        {
            _tabs.Clear();
            var pinned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (App.Settings.PinnedTabs != null)
            {
                foreach (string p in App.Settings.PinnedTabs)
                {
                    if (string.IsNullOrWhiteSpace(p)) continue;
                    try { pinned.Add(Path.GetFullPath(p)); }
                    catch (Exception) { pinned.Add(p); }
                }
            }

            foreach (string path in App.Settings.OpenTabs)
            {
                if (string.IsNullOrWhiteSpace(path)) continue;

                // 老配置里可能存着 "C:/a/b.md" 这种正斜杠写法，统一成完整路径再收进来，
                // 否则加进来的是另一条字符串，同一篇文档会出现两个标签
                string full;
                try { full = Path.GetFullPath(path); }
                catch (Exception) { continue; }

                if (_tabs.Exists(t => NoteStore.SamePath(t.Path, full))) continue;

                _tabs.Add(new TabEntry
                {
                    Path = full,
                    Title = Path.GetFileNameWithoutExtension(full),
                    IsEpub = EpubReader.IsEpubFile(full),
                    IsPinned = pinned.Contains(full)
                });
            }
            SortPinnedFirst();
            if (refreshUi) RefreshTabBar();
        }

        /// <summary>首屏就绪后在后台清理已从磁盘删除的旧标签，避免启动阶段在 UI 线程做最多 20 次同步 stat。</summary>
        private void SchedulePruneMissingTabs()
        {
            if (_tabs.Count == 0) return;
            var snapshot = new List<string>(_tabs.Count);
            foreach (var t in _tabs) snapshot.Add(t.Path);

            _ = Task.Run(() =>
            {
                var missing = new List<string>();
                foreach (string p in snapshot)
                {
                    try
                    {
                        if (!File.Exists(p)) missing.Add(p);
                    }
                    catch (Exception) { }
                }
                if (missing.Count == 0) return;

                Dispatcher.BeginInvoke(new Action(() =>
                {
                    bool removed = false;
                    foreach (string p in missing)
                    {
                        if (NoteStore.SamePath(p, _currentPath)) continue;
                        if (_tabs.RemoveAll(t => NoteStore.SamePath(t.Path, p)) > 0) removed = true;
                    }
                    if (removed)
                    {
                        PersistTabs(deferSave: true);
                        RefreshTabBar();
                    }
                }), System.Windows.Threading.DispatcherPriority.Background);
            });
        }

        /// <summary>固定标签排在最左边；同组内保持原有相对顺序。</summary>
        private void SortPinnedFirst()
        {
            if (_tabs.Count < 2) return;
            var pinned = new List<TabEntry>();
            var rest = new List<TabEntry>();
            foreach (var tab in _tabs)
            {
                if (tab.IsPinned) pinned.Add(tab);
                else rest.Add(tab);
            }
            if (pinned.Count == 0 || rest.Count == 0) return;

            _tabs.Clear();
            _tabs.AddRange(pinned);
            _tabs.AddRange(rest);
        }

        /// <summary>重建标签栏。数量一般不超过十个，直接整条重画比增量维护省心。</summary>
        private void RefreshTabBar()
        {
            if (TabBarHost == null) return;

            TabBarHost.Children.Clear();
            bool hasUntitled = _session.IsUntitled;
            bool compact = App.Settings != null && App.Settings.CompactTitleBar;
            bool hasAnyTab = _tabs.Count > 0 || hasUntitled;
            if (compact)
            {
                TabBar.Visibility = Visibility.Collapsed;
                if (CompactTabHost != null) CompactTabHost.Visibility = hasAnyTab ? Visibility.Visible : Visibility.Collapsed;
                if (Toolbar != null)
                    Toolbar.SetResourceReference(Border.BackgroundProperty, hasAnyTab ? "ThemeNavBg" : "ThemeCardBg");
                if (ToolbarCenterCol != null)
                    ToolbarCenterCol.Width = hasAnyTab ? new GridLength(0) : GridLength.Auto;
                if (ToolbarRightCol != null)
                    ToolbarRightCol.Width = hasAnyTab ? GridLength.Auto : new GridLength(1, GridUnitType.Star);
                UpdateResponsiveChrome();
            }
            else
            {
                TabBar.Visibility = (!IsZenMode && hasAnyTab) ? Visibility.Visible : Visibility.Collapsed;
            }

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
                    isPinned: tab.IsPinned,
                    closeToolTip: "关闭这个标签 (Ctrl+W)",
                    onClose: () => CloseTab(tab.Path));

                border.Tag = tab.Path;
                border.MouseLeftButtonUp += Tab_Click;
                border.MouseMove += Tab_MouseMove;
                border.MouseDown += Tab_MouseDown;
                // 懒建右键菜单：仅用户右键点该标签时才构造 7 个 MenuItem，省去启动与切标签时的批量分配
                string tabPath = tab.Path;
                border.ContextMenu = new ContextMenu();
                border.ContextMenuOpening += (s, args) =>
                {
                    border.ContextMenu = BuildTabMenu(tabPath);
                };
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
                    isPinned: false,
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
                        Data = TabNewPlusGeometry,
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
            bool isPinned,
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
                    FontSize = 10.5,
                    FontWeight = FontWeights.SemiBold,
                    Margin = new Thickness(0, 0, 5, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                badge.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                panel.Children.Add(badge);
            }

            if (isPinned)
            {
                var pin = new System.Windows.Shapes.Path
                {
                    Data = TabPinGeometry,
                    Width = 11,
                    Height = 11,
                    Stretch = Stretch.Uniform,
                    StrokeThickness = 1.35,
                    Margin = new Thickness(0, 0, 5, 0),
                    VerticalAlignment = VerticalAlignment.Center,
                    ToolTip = "已固定标签"
                };
                pin.SetResourceReference(System.Windows.Shapes.Shape.StrokeProperty, "ThemeAccent");
                panel.Children.Add(pin);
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
                Data = TabCloseGeometry,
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
                _suppressTabClick = true;
                onClose?.Invoke();
            };
            panel.Children.Add(close);

            // VS Code 风格满高紧贴式标签：无外围空隙、无双竖线，活动标签纯色底覆盖底线与正文无缝相连
            bool compact = App.Settings != null && App.Settings.CompactTitleBar;
            var border = new Border
            {
                Height = compact ? 35 : 33,
                Padding = new Thickness(12, 0, 8, 0),
                Margin = new Thickness(0),
                CornerRadius = new CornerRadius(0),
                VerticalAlignment = VerticalAlignment.Bottom,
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

            var tab = FindTab(path);
            var pin = new MenuItem
            {
                Header = tab != null && tab.IsPinned ? "取消固定标签" : "固定标签",
                IsCheckable = true,
                IsChecked = tab != null && tab.IsPinned
            };
            pin.Click += (s, e) => TogglePinTab(path);
            menu.Items.Add(pin);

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
            if (e.ChangedButton != MouseButton.Left) return;
            if (_suppressTabClick)
            {
                _suppressTabClick = false;
                return;
            }

            var border = sender as Border;
            if (border == null) return;
            string path = border.Tag as string;
            if (string.IsNullOrEmpty(path)) return;
            if (NoteStore.SamePath(path, _currentPath)) return;

            e.Handled = true;
            _ = SwitchTabAsync(path);
        }

        /// <summary>中键关标签 —— 浏览器习惯；左键按下开始记录拖拽候选。</summary>
        private void Tab_MouseDown(object sender, MouseButtonEventArgs e)
        {
            var border = sender as Border;
            if (border == null) return;

            if (e.ChangedButton == MouseButton.Middle)
            {
                string middlePath = border.Tag as string;
                if (string.IsNullOrEmpty(middlePath)) return;
                e.Handled = true;
                CloseTab(middlePath);
                return;
            }

            if (e.ChangedButton == MouseButton.Left)
            {
                _tabDragPath = border.Tag as string;
                _tabDragStart = e.GetPosition(TabBarHost);
                _suppressTabClick = false;
            }
        }

        private void Tab_MouseMove(object sender, MouseEventArgs e)
        {
            if (e.LeftButton != MouseButtonState.Pressed || string.IsNullOrEmpty(_tabDragPath)) return;
            var border = sender as Border;
            if (border == null) return;

            Point pos = e.GetPosition(TabBarHost);
            if (Math.Abs(pos.X - _tabDragStart.X) < 6 && Math.Abs(pos.Y - _tabDragStart.Y) < 6) return;

            string path = _tabDragPath;
            _tabDragPath = null;
            _suppressTabClick = true;
            try { DragDrop.DoDragDrop(border, path, DragDropEffects.Move); }
            catch (Exception ex) { Log.Error("拖动标签失败", ex); }
        }

        private void TabBarHost_DragOver(object sender, DragEventArgs e)
        {
            e.Effects = e.Data.GetDataPresent(typeof(string)) ? DragDropEffects.Move : DragDropEffects.None;
            e.Handled = true;
        }

        private void TabBarHost_Drop(object sender, DragEventArgs e)
        {
            if (!e.Data.GetDataPresent(typeof(string))) return;
            string source = e.Data.GetData(typeof(string)) as string;
            var tab = FindTab(source);
            if (tab == null) return;

            int from = _tabs.IndexOf(tab);
            if (from < 0) return;

            int insert = TabInsertIndexAt(e.GetPosition(TabBarHost));
            if (insert > from) insert--;
            if (insert < 0) insert = 0;
            if (insert > _tabs.Count - 1) insert = _tabs.Count - 1;
            if (insert == from)
            {
                e.Handled = true;
                return;
            }

            _tabs.RemoveAt(from);
            if (insert > _tabs.Count) insert = _tabs.Count;
            _tabs.Insert(insert, tab);
            SortPinnedFirst();
            PersistTabs();
            RefreshTabBar();
            StatusRight.Text = "已调整标签顺序";
            e.Handled = true;
        }

        private int TabInsertIndexAt(Point point)
        {
            for (int i = 0; i < TabBarHost.Children.Count; i++)
            {
                var border = TabBarHost.Children[i] as Border;
                if (border == null || !(border.Tag is string)) continue;

                Point origin;
                try { origin = border.TranslatePoint(new Point(0, 0), TabBarHost); }
                catch (Exception) { continue; }

                if (point.X < origin.X + border.ActualWidth / 2)
                {
                    string path = (string)border.Tag;
                    int index = _tabs.FindIndex(t => NoteStore.SamePath(t.Path, path));
                    if (index >= 0) return index;
                }
            }
            return _tabs.Count;
        }

        private void TogglePinTab(string path)
        {
            var tab = FindTab(path);
            if (tab == null) return;
            tab.IsPinned = !tab.IsPinned;
            SortPinnedFirst();
            PersistTabs();
            RefreshTabBar();
            StatusRight.Text = tab.IsPinned ? "已固定标签：" + tab.Title : "已取消固定：" + tab.Title;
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
            bool loaded = false;
            try
            {
                if (!await ConfirmDiscardChangesAsync()) return;
                if (!File.Exists(path))
                {
                    AppDialog.Warn(this, "这个文件已经不在了：\n" + path, "打不开");
                    _switchingTab = false;
                    await CloseTabAsync(path);
                    loaded = true;
                    return;
                }
                await LoadDocumentAsync(path, false);
                loaded = true;
            }
            finally
            {
                _switchingTab = false;
                if (!loaded) RefreshTabBar();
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
            if (affectsCurrent && !await ConfirmDiscardChangesAsync())
            {
                // 取消关闭时复位抑制标记，否则下一次单击任意标签会被当成「关闭按钮后的误触」吞掉
                _suppressTabClick = false;
                return;
            }
            var tab = FindTab(path);
            if (tab == null)
            {
                _suppressTabClick = false;
                return;
            }
            _suppressTabClick = false;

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
            _suppressTabClick = false;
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

            var kept = new List<TabEntry>();
            foreach (var tab in _tabs)
            {
                if (tab.IsPinned || ReferenceEquals(tab, keep)) kept.Add(tab);
            }

            _tabs.Clear();
            _tabs.AddRange(kept);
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
