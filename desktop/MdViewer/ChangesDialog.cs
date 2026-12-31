using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 全库变更与快照面板（Changes）：
    /// 选择快照会话 → 筛选变更文件（M / A / D）→ 逐块查看行级 Diff → 支持按块 / 按文件 / 按会话恢复。
    /// </summary>
    public sealed class ChangesDialog : Window
    {
        private readonly string _dataDir;
        private readonly string _defaultRoot;
        private readonly Action<string> _onWorkspaceChanged;

        private readonly ComboBox _sessionBox;
        private readonly TextBox _filterBox;
        private readonly ListBox _fileList;
        private readonly TextBlock _fileHeader;
        private readonly TextBlock _summaryText;
        private readonly Button _restoreFileBtn;
        private readonly Button _restoreSessionBtn;
        private readonly StackPanel _diffPanel;

        private List<WorkspaceSnapshotSession> _sessions = new List<WorkspaceSnapshotSession>();
        private WorkspaceSnapshotSession _activeSession;
        private List<WorkspaceFileChange> _allChanges = new List<WorkspaceFileChange>();
        private WorkspaceFileChange _activeChange;
        private bool _suppressSessionChange;

        public ChangesDialog(
            Window owner,
            string dataDir,
            string defaultRoot,
            Action<string> onWorkspaceChanged = null)
        {
            _dataDir = dataDir;
            _defaultRoot = defaultRoot;
            _onWorkspaceChanged = onWorkspaceChanged;

            Title = "工作区变更与快照 (Changes)";
            Width = 960;
            Height = 640;
            MinWidth = 700;
            MinHeight = 440;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.CanResize;
            ShowInTaskbar = false;
            SetResourceReference(BackgroundProperty, "ThemeCardBg");

            if (owner != null && owner.IsLoaded && owner.IsVisible)
            {
                Owner = owner;
                WindowStartupLocation = WindowStartupLocation.CenterOwner;
            }
            else
            {
                WindowStartupLocation = WindowStartupLocation.CenterScreen;
            }

            WindowChrome.SetWindowChrome(this, new WindowChrome
            {
                CaptionHeight = 42,
                ResizeBorderThickness = new Thickness(6),
                GlassFrameThickness = new Thickness(0, 0, 0, 1),
                CornerRadius = new CornerRadius(0),
                UseAeroCaptionButtons = false
            });

            SourceInitialized += (s, e) =>
            {
                DwmHelper.ApplyWindowShadow(this);
                DwmHelper.ApplyWin11RoundedCorners(this);
                DwmHelper.ApplyDarkTitleBar(this, App.IsDarkTheme);
                DwmHelper.SyncThemeBorder(this, true);
            };

            PreviewKeyDown += (s, e) =>
            {
                if (e.Key == Key.Escape)
                {
                    Close();
                    e.Handled = true;
                }
            };

            var outer = new Border { BorderThickness = new Thickness(1) };
            outer.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "ThemeInputBorder");

            var rootGrid = new Grid();
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // header
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // toolbar
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // body
            rootGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // footer

            // ── 标题栏 ──
            var header = new Border
            {
                Padding = new Thickness(18, 11, 12, 11),
                BorderThickness = new Thickness(0, 0, 0, 1)
            };
            header.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            var headerDock = new DockPanel();
            var closeBtn = new Button
            {
                Width = 26,
                Height = 26,
                Padding = new Thickness(0),
                Focusable = false,
                ToolTip = "关闭 (Esc)",
                Style = Application.Current?.TryFindResource("FlatIconButton") as Style,
                Content = new System.Windows.Shapes.Path
                {
                    Data = Geometry.Parse("M4.5,4.5 L11.5,11.5 M11.5,4.5 L4.5,11.5"),
                    Style = Application.Current?.TryFindResource("StatusIconPath") as Style
                }
            };
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            DockPanel.SetDock(closeBtn, Dock.Right);
            closeBtn.Click += (s, e) => Close();
            headerDock.Children.Add(closeBtn);

            var titleBlock = new TextBlock
            {
                Text = "工作区变更与快照 (Changes)",
                FontSize = 14,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            headerDock.Children.Add(titleBlock);
            header.Child = headerDock;
            Grid.SetRow(header, 0);
            rootGrid.Children.Add(header);

            // ── 快照会话工具条 ──
            var toolbar = new Border
            {
                Padding = new Thickness(16, 10, 16, 10),
                BorderThickness = new Thickness(0, 0, 0, 1)
            };
            toolbar.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            toolbar.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");

            var tbDock = new DockPanel();
            var rightActions = new StackPanel { Orientation = Orientation.Horizontal };
            DockPanel.SetDock(rightActions, Dock.Right);

            var captureBtn = new Button
            {
                Content = "拍摄新快照",
                Padding = new Thickness(12, 5, 12, 5),
                Margin = new Thickness(8, 0, 0, 0),
                Style = Application.Current?.TryFindResource("PrimaryButton") as Style
            };
            captureBtn.Click += CaptureSnapshot_Click;

            _restoreSessionBtn = new Button
            {
                Content = "恢复整个会话",
                Padding = new Thickness(12, 5, 12, 5),
                Margin = new Thickness(8, 0, 0, 0),
                IsEnabled = false,
                Style = Application.Current?.TryFindResource("DangerGhostButton") as Style
            };
            _restoreSessionBtn.Click += RestoreSession_Click;

            var refreshBtn = new Button
            {
                Content = "刷新",
                Padding = new Thickness(10, 5, 10, 5),
                Margin = new Thickness(8, 0, 0, 0),
                Style = Application.Current?.TryFindResource("GhostButton") as Style
            };
            refreshBtn.Click += (s, e) => RefreshDiff();

            rightActions.Children.Add(captureBtn);
            rightActions.Children.Add(_restoreSessionBtn);
            rightActions.Children.Add(refreshBtn);
            tbDock.Children.Add(rightActions);

            var sessionLabel = new TextBlock
            {
                Text = "快照会话：",
                FontSize = 12.5,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(0, 0, 6, 0)
            };
            sessionLabel.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
            DockPanel.SetDock(sessionLabel, Dock.Left);
            tbDock.Children.Add(sessionLabel);

            _sessionBox = new ComboBox
            {
                MinWidth = 260,
                VerticalAlignment = VerticalAlignment.Center
            };
            _sessionBox.SelectionChanged += SessionBox_SelectionChanged;
            tbDock.Children.Add(_sessionBox);

            toolbar.Child = tbDock;
            Grid.SetRow(toolbar, 1);
            rootGrid.Children.Add(toolbar);

            // ── 主体：左文件列表 / 右行级 Diff ──
            var body = new Grid();
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(280), MinWidth = 180, MaxWidth = 420 });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1) });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // 左栏
            var leftDock = new DockPanel { Margin = new Thickness(10, 10, 10, 10) };
            _filterBox = new TextBox
            {
                Height = 30,
                Margin = new Thickness(0, 0, 0, 8),
                Tag = "过滤变更文件…",
                Style = Application.Current?.TryFindResource("SearchTextBox") as Style
            };
            _filterBox.TextChanged += (s, e) => ApplyFileFilter();
            DockPanel.SetDock(_filterBox, Dock.Top);
            leftDock.Children.Add(_filterBox);

            _fileList = new ListBox
            {
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0)
            };
            ScrollViewer.SetHorizontalScrollBarVisibility(_fileList, ScrollBarVisibility.Disabled);
            _fileList.SelectionChanged += FileList_SelectionChanged;
            leftDock.Children.Add(_fileList);
            Grid.SetColumn(leftDock, 0);
            body.Children.Add(leftDock);

            var sep = new Border();
            sep.SetResourceReference(Border.BackgroundProperty, "ThemeDivider");
            Grid.SetColumn(sep, 1);
            body.Children.Add(sep);

            // 右栏
            var rightGrid = new Grid();
            rightGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            rightGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            var fileBar = new Border
            {
                Padding = new Thickness(14, 8, 14, 8),
                BorderThickness = new Thickness(0, 0, 0, 1)
            };
            fileBar.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            var fbDock = new DockPanel();
            _restoreFileBtn = new Button
            {
                Content = "恢复此文件",
                Padding = new Thickness(12, 4, 12, 4),
                IsEnabled = false,
                Style = Application.Current?.TryFindResource("GhostButton") as Style
            };
            _restoreFileBtn.Click += RestoreFile_Click;
            DockPanel.SetDock(_restoreFileBtn, Dock.Right);
            fbDock.Children.Add(_restoreFileBtn);

            _fileHeader = new TextBlock
            {
                Text = "选择一个变更文件查看行级差异",
                FontSize = 12.5,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            _fileHeader.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            fbDock.Children.Add(_fileHeader);
            fileBar.Child = fbDock;
            Grid.SetRow(fileBar, 0);
            rightGrid.Children.Add(fileBar);

            var diffScroll = new ScrollViewer
            {
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                Padding = new Thickness(12, 10, 12, 12)
            };
            _diffPanel = new StackPanel();
            diffScroll.Content = _diffPanel;
            Grid.SetRow(diffScroll, 1);
            rightGrid.Children.Add(diffScroll);

            Grid.SetColumn(rightGrid, 2);
            body.Children.Add(rightGrid);

            Grid.SetRow(body, 2);
            rootGrid.Children.Add(body);

            // ── 底部状态栏 ──
            var footer = new Border
            {
                Padding = new Thickness(16, 8, 16, 8),
                BorderThickness = new Thickness(0, 1, 0, 0)
            };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            var fDock = new DockPanel();
            var doneBtn = new Button
            {
                Content = "关闭",
                Padding = new Thickness(16, 5, 16, 5),
                Style = Application.Current?.TryFindResource("GhostButton") as Style
            };
            doneBtn.Click += (s, e) => Close();
            DockPanel.SetDock(doneBtn, Dock.Right);
            fDock.Children.Add(doneBtn);

            _summaryText = new TextBlock
            {
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            _summaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            fDock.Children.Add(_summaryText);
            footer.Child = fDock;
            Grid.SetRow(footer, 3);
            rootGrid.Children.Add(footer);

            outer.Child = rootGrid;
            Content = outer;

            LoadSessions();
        }

        private void LoadSessions(string selectId = null)
        {
            _suppressSessionChange = true;
            try
            {
                _sessions = WorkspaceSnapshotStore.ListSessions(_dataDir);
                _sessionBox.Items.Clear();

                int pickIdx = 0;
                for (int i = 0; i < _sessions.Count; i++)
                {
                    var s = _sessions[i];
                    string when = s.When == DateTimeOffset.MinValue
                        ? s.Timestamp
                        : s.When.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
                    string label = string.IsNullOrWhiteSpace(s.Label) ? string.Empty : (" · " + s.Label);
                    string dirName = System.IO.Path.GetFileName((s.RootPath ?? string.Empty).TrimEnd('\\', '/'));
                    string text = string.Format("{0} [{1}] {2} ({3} 文件){4}",
                        when, WorkspaceSnapshotStore.ReasonLabel(s.Reason), dirName, s.FileCount, label);
                    _sessionBox.Items.Add(new ComboBoxItem { Content = text, Tag = s });
                    if (!string.IsNullOrEmpty(selectId) && string.Equals(s.Id, selectId, StringComparison.Ordinal))
                        pickIdx = i;
                }

                if (_sessions.Count > 0)
                {
                    _sessionBox.SelectedIndex = pickIdx;
                    _activeSession = _sessions[pickIdx];
                }
                else
                {
                    _activeSession = null;
                }
            }
            finally
            {
                _suppressSessionChange = false;
            }

            RefreshDiff();
        }

        private void SessionBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_suppressSessionChange) return;
            var item = _sessionBox.SelectedItem as ComboBoxItem;
            _activeSession = item?.Tag as WorkspaceSnapshotSession;
            RefreshDiff();
        }

        private void RefreshDiff(string preferRelPath = null)
        {
            _allChanges.Clear();
            _activeChange = null;
            _restoreSessionBtn.IsEnabled = false;
            _restoreFileBtn.IsEnabled = false;

            if (_activeSession == null)
            {
                _fileList.ItemsSource = null;
                _diffPanel.Children.Clear();
                _fileHeader.Text = "暂无快照会话，点击上方「拍摄新快照」开始记录";
                _summaryText.Text = "支持按块、按文件或按会话恢复工作区文本文件";
                return;
            }

            try
            {
                _allChanges = WorkspaceSnapshotStore.ComputeDiff(_dataDir, _activeSession);
            }
            catch (Exception ex)
            {
                Log.Error("计算工作区变更失败", ex);
                _allChanges = new List<WorkspaceFileChange>();
            }

            _restoreSessionBtn.IsEnabled = _allChanges.Count > 0;
            ApplyFileFilter(preferRelPath);

            int mod = _allChanges.Count(c => c.Kind == "modified");
            int add = _allChanges.Count(c => c.Kind == "added");
            int del = _allChanges.Count(c => c.Kind == "deleted");
            _summaryText.Text = _allChanges.Count == 0
                ? "当前工作区与该快照完全一致"
                : string.Format("共 {0} 个变更文件（修改 {1} / 新增 {2} / 删除 {3}）· {4}",
                    _allChanges.Count, mod, add, del, _activeSession.RootPath);
        }

        private void ApplyFileFilter(string preferRelPath = null)
        {
            string q = (_filterBox?.Text ?? string.Empty).Trim();
            var filtered = q.Length == 0
                ? _allChanges
                : _allChanges.Where(c => c.RelativePath.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0).ToList();

            var items = new List<ListBoxItem>(filtered.Count);
            int pickIdx = 0;
            for (int i = 0; i < filtered.Count; i++)
            {
                var ch = filtered[i];
                string badge = ch.Kind == "added" ? "A" : (ch.Kind == "deleted" ? "D" : "M");
                string badgeKey = ch.Kind == "added" ? "ThemeSuccess" : (ch.Kind == "deleted" ? "ThemeDanger" : "ThemeWarning");

                var dock = new DockPanel { Margin = new Thickness(2, 2, 2, 2) };
                var tag = new Border
                {
                    Width = 18,
                    Height = 18,
                    CornerRadius = new CornerRadius(3),
                    Margin = new Thickness(0, 0, 7, 0),
                    VerticalAlignment = VerticalAlignment.Center,
                    Background = CreateTintBrush(badgeKey, App.IsDarkTheme ? (byte)54 : (byte)32),
                    Child = new TextBlock
                    {
                        Text = badge,
                        FontSize = 10.5,
                        FontWeight = FontWeights.SemiBold,
                        HorizontalAlignment = HorizontalAlignment.Center,
                        VerticalAlignment = VerticalAlignment.Center,
                        Foreground = ResolveBrush(badgeKey)
                    }
                };
                DockPanel.SetDock(tag, Dock.Left);
                dock.Children.Add(tag);

                var stat = new TextBlock
                {
                    Text = string.Format("+{0}/-{1}", ch.AddedLines, ch.RemovedLines),
                    FontSize = 11,
                    VerticalAlignment = VerticalAlignment.Center,
                    Margin = new Thickness(6, 0, 0, 0)
                };
                stat.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                DockPanel.SetDock(stat, Dock.Right);
                dock.Children.Add(stat);

                var name = new TextBlock
                {
                    Text = ch.RelativePath,
                    FontSize = 12,
                    VerticalAlignment = VerticalAlignment.Center,
                    TextTrimming = TextTrimming.CharacterEllipsis
                };
                name.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
                dock.Children.Add(name);

                var lbi = new ListBoxItem { Content = dock, Tag = ch, ToolTip = ch.FullPath };
                items.Add(lbi);
                if (!string.IsNullOrEmpty(preferRelPath) && string.Equals(ch.RelativePath, preferRelPath, StringComparison.OrdinalIgnoreCase))
                    pickIdx = i;
            }

            _fileList.ItemsSource = items;
            if (items.Count > 0)
            {
                _fileList.SelectedIndex = pickIdx;
            }
            else
            {
                _activeChange = null;
                _restoreFileBtn.IsEnabled = false;
                _fileHeader.Text = _allChanges.Count == 0 ? "没有检测到变更" : "没有符合筛选条件的文件";
                _diffPanel.Children.Clear();
            }
        }

        private void FileList_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            var lbi = _fileList.SelectedItem as ListBoxItem;
            _activeChange = lbi?.Tag as WorkspaceFileChange;
            RenderActiveChange();
        }

        private void RenderActiveChange()
        {
            _diffPanel.Children.Clear();
            if (_activeChange == null)
            {
                _restoreFileBtn.IsEnabled = false;
                _fileHeader.Text = "选择一个变更文件查看行级差异";
                return;
            }

            _restoreFileBtn.IsEnabled = true;
            _restoreFileBtn.Content = _activeChange.Kind == "added" ? "移入回收站" : "恢复此文件";
            _fileHeader.Text = string.Format("{0}  (+{1} / -{2} 行)",
                _activeChange.RelativePath, _activeChange.AddedLines, _activeChange.RemovedLines);

            // 按 hunkIndex（contextLines = 0）精准对应 TextDiff.RevertHunk 下标
            var zeroContextHunks = TextDiff.ComputeUnifiedHunks(_activeChange.OldText, _activeChange.NewText, contextLines: 0);
            if (zeroContextHunks.Count == 0)
            {
                var empty = new TextBlock { Text = "未检测到文本差异。", Margin = new Thickness(8) };
                empty.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                _diffPanel.Children.Add(empty);
                return;
            }

            Brush addBg = CreateTintBrush("ThemeSuccess", App.IsDarkTheme ? (byte)46 : (byte)36);
            Brush delBg = CreateTintBrush("ThemeDanger", App.IsDarkTheme ? (byte)46 : (byte)32);

            for (int h = 0; h < zeroContextHunks.Count; h++)
            {
                var hunk = zeroContextHunks[h];
                int capturedIndex = h;

                var hunkHeader = new Border
                {
                    Padding = new Thickness(8, 4, 8, 4),
                    Margin = new Thickness(0, h == 0 ? 0 : 10, 0, 2),
                    CornerRadius = new CornerRadius(4)
                };
                hunkHeader.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");

                var hDock = new DockPanel();
                var revertBtn = new Button
                {
                    Content = "恢复此块",
                    Padding = new Thickness(9, 2, 9, 2),
                    FontSize = 11,
                    Style = Application.Current?.TryFindResource("GhostButton") as Style
                };
                revertBtn.Click += (s, e) => RestoreHunk(capturedIndex);
                DockPanel.SetDock(revertBtn, Dock.Right);
                hDock.Children.Add(revertBtn);

                var hText = new TextBlock
                {
                    Text = string.Format("块 #{0} · @@ -{1},{2} +{3},{4} @@",
                        h + 1, hunk.OldStart, hunk.OldCount, hunk.NewStart, hunk.NewCount),
                    FontFamily = new FontFamily("Consolas"),
                    FontSize = 12,
                    VerticalAlignment = VerticalAlignment.Center
                };
                hText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                hDock.Children.Add(hText);

                hunkHeader.Child = hDock;
                _diffPanel.Children.Add(hunkHeader);

                foreach (var line in hunk.Lines)
                {
                    string oldNum = line.OldLineNumber.HasValue ? line.OldLineNumber.Value.ToString().PadLeft(4) : "    ";
                    string newNum = line.NewLineNumber.HasValue ? line.NewLineNumber.Value.ToString().PadLeft(4) : "    ";
                    var row = new Border
                    {
                        Padding = new Thickness(8, 2, 8, 2),
                        Background = line.Kind == '+' ? addBg : (line.Kind == '-' ? delBg : Brushes.Transparent)
                    };
                    var tb = new TextBlock
                    {
                        Text = oldNum + " " + newNum + " " + line.Kind + " " + (line.Text ?? string.Empty),
                        FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                        FontSize = 12.5,
                        TextWrapping = TextWrapping.NoWrap
                    };
                    if (line.Kind == '+') tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeOnlyBFg");
                    else if (line.Kind == '-') tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeOnlyAFg");
                    else tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
                    row.Child = tb;
                    _diffPanel.Children.Add(row);
                }
            }
        }

        private void CaptureSnapshot_Click(object sender, RoutedEventArgs e)
        {
            string root = _defaultRoot;
            if (string.IsNullOrWhiteSpace(root) || !Directory.Exists(root))
            {
                var dlg = new Microsoft.Win32.OpenFolderDialog { Title = "选择要拍摄快照的文件夹" };
                if (dlg.ShowDialog(this) != true) return;
                root = dlg.FolderName;
            }

            string label = AppDialog.Prompt(this, "拍摄全库快照", "可选：为本次快照输入备注标签：",
                initialValue: string.Empty, selectStemOnly: false, confirmText: "拍摄快照");
            if (label == null) return;

            var session = WorkspaceSnapshotStore.Capture(_dataDir, root, WorkspaceSnapshotStore.ReasonManual, label);
            if (session == null)
            {
                AppDialog.Error(this, "快照拍摄失败，请检查目录访问权限。", "工作区快照");
                return;
            }

            LoadSessions(session.Id);
            _summaryText.Text = string.Format("已拍摄快照：{0}（{1} 个文件）", session.Id, session.FileCount);
        }

        private void RestoreHunk(int hunkIndex)
        {
            if (_activeSession == null || _activeChange == null) return;
            string rel = _activeChange.RelativePath;
            string full = _activeChange.FullPath;

            if (!WorkspaceSnapshotStore.RestoreHunk(_dataDir, _activeSession, rel, hunkIndex, out string err))
            {
                AppDialog.Error(this, err ?? "按块恢复失败。", "恢复此块");
                return;
            }

            _onWorkspaceChanged?.Invoke(full);
            RefreshDiff(rel);
            _summaryText.Text = string.Format("已恢复 {0} 的块 #{1}", rel, hunkIndex + 1);
        }

        private void RestoreFile_Click(object sender, RoutedEventArgs e)
        {
            if (_activeSession == null || _activeChange == null) return;
            string rel = _activeChange.RelativePath;
            string full = _activeChange.FullPath;
            string prompt = _activeChange.Kind == "added"
                ? string.Format("「{0}」是快照后新增的文件，确定移入 Windows 回收站吗？", rel)
                : string.Format("确定将「{0}」恢复为快照版本吗？", rel);
            if (!AppDialog.Confirm(this, prompt, "恢复文件", "确定", "取消", AppDialogIcon.Warning))
                return;

            if (!WorkspaceSnapshotStore.RestoreFile(_dataDir, _activeSession, rel, out string err))
            {
                AppDialog.Error(this, err ?? "恢复文件失败。", "恢复文件");
                return;
            }

            _onWorkspaceChanged?.Invoke(full);
            RefreshDiff();
            _summaryText.Text = "已恢复文件：" + rel;
        }

        private void RestoreSession_Click(object sender, RoutedEventArgs e)
        {
            if (_activeSession == null) return;
            if (!AppDialog.Confirm(this,
                string.Format("确定将整个工作区回滚到该快照状态吗？\n\n· 恢复/还原受修改或删除的文档\n· 快照后新增的文档会安全移入 Windows 回收站\n· 回滚前会自动创建一份保护性备份快照"),
                "恢复整个会话", "回滚", "取消", AppDialogIcon.Warning, isDanger: true))
                return;

            var res = WorkspaceSnapshotStore.RestoreSession(_dataDir, _activeSession);
            _onWorkspaceChanged?.Invoke(_activeSession.RootPath);
            LoadSessions(_activeSession.Id);

            if (res.Errors.Count > 0)
            {
                AppDialog.Warn(this,
                    string.Format("已恢复 {0} 个、回收 {1} 个，但有 {2} 个错误：\n{3}",
                        res.RestoredFiles, res.RecycledFiles, res.Errors.Count, string.Join("\n", res.Errors.Take(8))),
                    "回滚完成（部分警告）");
            }
            else
            {
                _summaryText.Text = string.Format("已回滚整个会话：恢复 {0} 个、回收 {1} 个（备份：{2}）",
                    res.RestoredFiles, res.RecycledFiles, res.BackupSessionId ?? "无");
            }
        }

        private static Brush ResolveBrush(string resourceKey)
        {
            return Application.Current?.TryFindResource(resourceKey) as Brush ?? Brushes.Transparent;
        }

        private static Brush CreateTintBrush(string resourceKey, byte alpha)
        {
            if (Application.Current?.TryFindResource(resourceKey) is SolidColorBrush scb)
            {
                var brush = new SolidColorBrush(Color.FromArgb(alpha, scb.Color.R, scb.Color.G, scb.Color.B));
                brush.Freeze();
                return brush;
            }
            return Brushes.Transparent;
        }
    }
}
