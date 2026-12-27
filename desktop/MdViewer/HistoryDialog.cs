using System;
using System.Collections.Generic;
using System.Globalization;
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
    /// 历史版本（时光机）列表弹窗：
    /// 与 DiffDialog / AppDialog 同一套无边框主题化外壳（ThemeCardBg + ThemeDivider + Ghost/Primary 按钮）。
    /// 选中一条快照后由宿主弹 DiffDialog 逐行对比并恢复；也支持清空当前文档的历史快照。
    /// </summary>
    public sealed class HistoryDialog : Window
    {
        public SnapshotEntry SelectedEntry { get; private set; }

        /// <summary>用户点击了「清空历史」并确认；宿主据此清空快照后关闭。</summary>
        public bool ClearRequested { get; private set; }

        private Border _selectedRow;
        private readonly Button _compareBtn;
        private readonly Button _clearBtn;
        private readonly List<Border> _rows = new List<Border>();

        public HistoryDialog(Window owner, string documentName, IList<SnapshotEntry> entries)
        {
            entries = entries ?? new List<SnapshotEntry>();

            Title = "历史版本（时光机）";
            Width = 680;
            Height = 520;
            MinWidth = 500;
            MinHeight = 340;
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
                    DialogResult = false;
                    e.Handled = true;
                }
            };

            var outer = new Border { BorderThickness = new Thickness(1) };
            outer.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "ThemeInputBorder");

            var grid = new Grid();
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            // ── 头部 ──
            var header = new Border
            {
                Padding = new Thickness(20, 12, 12, 12),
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
                Content = new Path
                {
                    Data = Geometry.Parse("M4.5,4.5 L11.5,11.5 M11.5,4.5 L4.5,11.5"),
                    Style = Application.Current?.TryFindResource("StatusIconPath") as Style
                }
            };
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            DockPanel.SetDock(closeBtn, Dock.Right);
            closeBtn.Click += (s, e) => { DialogResult = false; };
            headerDock.Children.Add(closeBtn);

            var titleStack = new StackPanel();
            var titleBlock = new TextBlock
            {
                Text = "历史版本（时光机）",
                FontSize = 14,
                FontWeight = FontWeights.SemiBold
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            titleStack.Children.Add(titleBlock);

            string subtitle = string.IsNullOrWhiteSpace(documentName) ? "当前文档" : documentName;
            subtitle += " · 共 " + entries.Count.ToString(CultureInfo.InvariantCulture) + " 份快照";
            if (entries.Count > 0)
                subtitle += " · 保存、外部冲突、采纳磁盘前自动留档";
            var subBlock = new TextBlock
            {
                Text = subtitle,
                FontSize = 12,
                Margin = new Thickness(0, 4, 0, 0),
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            subBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            titleStack.Children.Add(subBlock);
            headerDock.Children.Add(titleStack);
            header.Child = headerDock;
            Grid.SetRow(header, 0);
            grid.Children.Add(header);

            // ── 快照列表 ──
            var scroll = new ScrollViewer
            {
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Padding = new Thickness(16, 14, 16, 14)
            };
            var listPanel = new StackPanel();

            if (entries.Count == 0)
            {
                var empty = new StackPanel
                {
                    Margin = new Thickness(8, 48, 8, 8),
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                var emptyTitle = new TextBlock
                {
                    Text = "还没有历史快照",
                    FontSize = 14,
                    FontWeight = FontWeights.SemiBold,
                    HorizontalAlignment = HorizontalAlignment.Center
                };
                emptyTitle.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
                empty.Children.Add(emptyTitle);

                var emptyHint = new TextBlock
                {
                    Text = "保存前、检测到外部修改冲突、采纳磁盘版本前会自动留一份正文快照，\n之后就能在这里逐行对比并恢复。",
                    FontSize = 12.5,
                    LineHeight = 20,
                    Margin = new Thickness(0, 8, 0, 0),
                    TextAlignment = TextAlignment.Center,
                    TextWrapping = TextWrapping.Wrap
                };
                emptyHint.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                empty.Children.Add(emptyHint);
                listPanel.Children.Add(empty);
            }
            else
            {
                foreach (SnapshotEntry entry in entries)
                {
                    if (entry == null) continue;
                    Border row = BuildRow(entry);
                    _rows.Add(row);
                    listPanel.Children.Add(row);
                }
            }

            scroll.Content = listPanel;
            Grid.SetRow(scroll, 1);
            grid.Children.Add(scroll);

            // ── 底部按钮 ──
            var footer = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(20, 12, 20, 12)
            };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");

            var footerDock = new DockPanel { LastChildFill = false };

            _clearBtn = new Button
            {
                Content = "清空历史",
                MinWidth = 76,
                Padding = new Thickness(14, 6, 14, 6),
                IsEnabled = entries.Count > 0,
                Style = Application.Current?.TryFindResource("DangerGhostButton") as Style
            };
            _clearBtn.Click += (s, e) =>
            {
                bool ok = AppDialog.Confirm(this,
                    "确定清空「" + (string.IsNullOrWhiteSpace(documentName) ? "当前文档" : documentName)
                    + "」的全部历史快照吗？此操作不可撤销。",
                    "清空历史版本",
                    confirmText: "清空历史",
                    cancelText: "取消",
                    icon: AppDialogIcon.Warning,
                    isDanger: true);
                if (!ok) return;
                ClearRequested = true;
                DialogResult = true;
            };
            DockPanel.SetDock(_clearBtn, Dock.Left);
            footerDock.Children.Add(_clearBtn);

            var btnRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            DockPanel.SetDock(btnRow, Dock.Right);

            var cancelBtn = new Button
            {
                Content = "关闭",
                MinWidth = 72,
                Padding = new Thickness(16, 6, 16, 6),
                Margin = new Thickness(0, 0, 10, 0),
                IsCancel = true,
                Style = Application.Current?.TryFindResource("GhostButton") as Style
            };
            cancelBtn.Click += (s, e) => { DialogResult = false; };

            _compareBtn = new Button
            {
                Content = "对比并恢复…",
                MinWidth = 96,
                Padding = new Thickness(16, 6, 16, 6),
                IsDefault = true,
                IsEnabled = false,
                Style = Application.Current?.TryFindResource("PrimaryButton") as Style
            };
            _compareBtn.Click += (s, e) => ConfirmSelection();

            btnRow.Children.Add(cancelBtn);
            btnRow.Children.Add(_compareBtn);
            footerDock.Children.Add(btnRow);
            footer.Child = footerDock;
            Grid.SetRow(footer, 2);
            grid.Children.Add(footer);

            outer.Child = grid;
            Content = outer;

            // 默认选中最新一条，直接回车即可对比
            if (_rows.Count > 0) SelectRow(_rows[0], _rows[0].Tag as SnapshotEntry);
        }

        private Border BuildRow(SnapshotEntry entry)
        {
            var row = new Border
            {
                CornerRadius = new CornerRadius(8),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 9, 12, 9),
                Margin = new Thickness(0, 0, 0, 6),
                Cursor = Cursors.Hand,
                Focusable = true,
                Tag = entry
            };
            row.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            row.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");

            var dock = new DockPanel();

            // 右侧「对比 →」提示
            var hint = new TextBlock
            {
                Text = "对比 →",
                FontSize = 12,
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(12, 0, 2, 0)
            };
            hint.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            DockPanel.SetDock(hint, Dock.Right);
            dock.Children.Add(hint);

            var stack = new StackPanel();
            var topRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };

            var when = entry.When == DateTimeOffset.MinValue
                ? (entry.Timestamp ?? string.Empty)
                : entry.When.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
            var timeBlock = new TextBlock
            {
                Text = when,
                FontSize = 13,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            timeBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            topRow.Children.Add(timeBlock);

            string colorKey;
            switch ((entry.Reason ?? string.Empty).ToLowerInvariant())
            {
                case VersionSnapshotStore.ReasonConflict: colorKey = "ThemeWarning"; break;
                case VersionSnapshotStore.ReasonManual: colorKey = "ThemeSuccess"; break;
                case VersionSnapshotStore.ReasonRestoreBackup: colorKey = "ThemeTextMuted"; break;
                default: colorKey = "ThemeAccent"; break;
            }
            var badge = new Border
            {
                CornerRadius = new CornerRadius(4),
                Padding = new Thickness(6, 1, 6, 1),
                Margin = new Thickness(8, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Background = CreateTintBrush(colorKey, App.IsDarkTheme ? (byte)48 : (byte)28),
                Child = new TextBlock
                {
                    Text = VersionSnapshotStore.ReasonLabel(entry.Reason),
                    FontSize = 11,
                    Foreground = ResolveBrush(colorKey)
                }
            };
            topRow.Children.Add(badge);
            stack.Children.Add(topRow);

            var meta = new TextBlock
            {
                Text = FormatSize(entry.Bytes) + " · " + entry.Lines.ToString(CultureInfo.InvariantCulture) + " 行",
                FontSize = 12,
                Margin = new Thickness(0, 3, 0, 0)
            };
            meta.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            stack.Children.Add(meta);

            dock.Children.Add(stack);
            row.Child = dock;

            row.MouseEnter += (s, e) => { if (!ReferenceEquals(_selectedRow, row)) row.SetResourceReference(Border.BackgroundProperty, "ThemeHoverBg"); };
            row.MouseLeave += (s, e) => { if (!ReferenceEquals(_selectedRow, row)) row.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg"); };
            row.MouseLeftButtonUp += (s, e) => { SelectRow(row, entry); };
            row.KeyDown += (s, e) =>
            {
                if (e.Key == Key.Enter || e.Key == Key.Space)
                {
                    SelectRow(row, entry);
                    if (e.Key == Key.Enter) ConfirmSelection();
                    e.Handled = true;
                }
            };
            row.MouseLeftButtonDown += (s, e) =>
            {
                if (e.ClickCount != 2) return;
                SelectRow(row, entry);
                ConfirmSelection();
                e.Handled = true;
            };
            return row;
        }

        private void SelectRow(Border row, SnapshotEntry entry)
        {
            if (_selectedRow != null && !ReferenceEquals(_selectedRow, row))
            {
                _selectedRow.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
                _selectedRow.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            }
            _selectedRow = row;
            SelectedEntry = entry;
            row.SetResourceReference(Border.BackgroundProperty, "ThemeNavActiveBg");
            row.SetResourceReference(Border.BorderBrushProperty, "ThemeAccent");
            if (_compareBtn != null) _compareBtn.IsEnabled = entry != null;
            try { row.Focus(); } catch (Exception) { }
        }

        private void ConfirmSelection()
        {
            if (SelectedEntry == null) return;
            DialogResult = true;
        }

        private static string FormatSize(long bytes)
        {
            if (bytes < 1024) return bytes.ToString(CultureInfo.InvariantCulture) + " B";
            if (bytes < 1024 * 1024) return (bytes / 1024.0).ToString("0.0", CultureInfo.InvariantCulture) + " KB";
            return (bytes / (1024.0 * 1024.0)).ToString("0.0", CultureInfo.InvariantCulture) + " MB";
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
