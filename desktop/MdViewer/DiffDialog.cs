using System;
using System.Collections.Generic;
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
    /// DiffDialog 的可定制文案：外部冲突对比与历史版本（时光机）恢复共用同一个弹窗。
    /// </summary>
    public sealed class DiffDialogOptions
    {
        public string Title { get; set; }
        public string HeaderText { get; set; }
        public string LeftLabel { get; set; } = "本地未保存版本（-）";
        public string RightLabel { get; set; } = "磁盘新版本（+）";
        public string PrimaryText { get; set; } = "采纳磁盘版本";
        public string SecondaryText { get; set; } = "保留当前编辑";
        public TextDiffSummary Diff { get; set; }
    }

    /// <summary>
    /// 轻量主题化只读 Diff 对比对话框：
    /// 编辑态发生外部文件修改冲突时，直观展示本地编辑版本 vs 磁盘新版本的增删行，支持一键采纳磁盘版本；
    /// 也可复用为历史版本快照与当前内容的逐行对比。
    /// </summary>
    public sealed class DiffDialog : Window
    {
        public bool AdoptDiskVersion { get; private set; }

        public DiffDialog(Window owner, string fileName, TextDiffSummary diff)
            : this(owner, new DiffDialogOptions
            {
                Title = "对比外部修改差异 — " + (fileName ?? string.Empty),
                HeaderText = "外部修改差异对比：" + (fileName ?? string.Empty),
                Diff = diff
            })
        {
        }

        public DiffDialog(Window owner, DiffDialogOptions options)
        {
            options = options ?? new DiffDialogOptions();
            TextDiffSummary diff = options.Diff;
            string headerText = string.IsNullOrWhiteSpace(options.HeaderText)
                ? (options.Title ?? "版本对比")
                : options.HeaderText;
            string leftLabel = string.IsNullOrWhiteSpace(options.LeftLabel) ? "旧版本（-）" : options.LeftLabel;
            string rightLabel = string.IsNullOrWhiteSpace(options.RightLabel) ? "新版本（+）" : options.RightLabel;

            Title = string.IsNullOrWhiteSpace(options.Title) ? headerText : options.Title;
            Width = 760;
            Height = 540;
            MinWidth = 540;
            MinHeight = 360;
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

            // 头部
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
                Text = headerText,
                FontSize = 14,
                FontWeight = FontWeights.SemiBold
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            titleStack.Children.Add(titleBlock);

            var subBlock = new TextBlock
            {
                Text = string.Format("{0} 对比 {1} · 共 +{2} / -{3} 行",
                    leftLabel, rightLabel, diff?.AddedLines ?? 0, diff?.RemovedLines ?? 0),
                FontSize = 12,
                Margin = new Thickness(0, 4, 0, 0)
            };
            subBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            titleStack.Children.Add(subBlock);
            headerDock.Children.Add(titleStack);
            header.Child = headerDock;
            Grid.SetRow(header, 0);
            grid.Children.Add(header);

            // 中间 Diff 行视图
            var scroll = new ScrollViewer
            {
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                Padding = new Thickness(12, 12, 12, 12)
            };
            var linesPanel = new StackPanel();
            PopulateDiffLines(linesPanel, diff);
            scroll.Content = linesPanel;
            Grid.SetRow(scroll, 1);
            grid.Children.Add(scroll);

            // 底部按钮
            var footer = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(20, 12, 20, 12)
            };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");

            var btnRow = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            var keepBtn = new Button
            {
                Content = string.IsNullOrWhiteSpace(options.SecondaryText) ? "取消" : options.SecondaryText,
                Padding = new Thickness(16, 6, 16, 6),
                Margin = new Thickness(0, 0, 10, 0),
                IsCancel = true,
                Style = Application.Current?.TryFindResource("GhostButton") as Style
            };
            keepBtn.Click += (s, e) => { AdoptDiskVersion = false; DialogResult = false; };

            var adoptBtn = new Button
            {
                Content = string.IsNullOrWhiteSpace(options.PrimaryText) ? "确定" : options.PrimaryText,
                Padding = new Thickness(16, 6, 16, 6),
                IsDefault = true,
                Style = Application.Current?.TryFindResource("PrimaryButton") as Style
            };
            adoptBtn.Click += (s, e) => { AdoptDiskVersion = true; DialogResult = true; };

            btnRow.Children.Add(keepBtn);
            btnRow.Children.Add(adoptBtn);
            footer.Child = btnRow;
            Grid.SetRow(footer, 2);
            grid.Children.Add(footer);

            outer.Child = grid;
            Content = outer;
        }

        private static void PopulateDiffLines(StackPanel host, TextDiffSummary diff)
        {
            if (diff == null || diff.Hunks == null || diff.Hunks.Count == 0)
            {
                var empty = new TextBlock { Text = "未检测到文本差异。", Margin = new Thickness(8) };
                empty.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                host.Children.Add(empty);
                return;
            }

            // 增删底色从主题语义色派生，避免在代码里硬编码 RGB。
            Brush addBg = CreateTintBrush("ThemeSuccess", App.IsDarkTheme ? (byte)46 : (byte)36);
            Brush delBg = CreateTintBrush("ThemeDanger", App.IsDarkTheme ? (byte)46 : (byte)32);

            int shown = 0;
            const int maxDisplayLines = 1500;

            foreach (var hunk in diff.Hunks)
            {
                var hunkHeader = new Border
                {
                    Padding = new Thickness(8, 4, 8, 4),
                    Margin = new Thickness(0, shown == 0 ? 0 : 8, 0, 2),
                    CornerRadius = new CornerRadius(4)
                };
                hunkHeader.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
                var hunkText = new TextBlock
                {
                    Text = string.Format("@@ -{0},{1} +{2},{3} @@", hunk.OldStart, hunk.OldCount, hunk.NewStart, hunk.NewCount),
                    FontFamily = new FontFamily("Consolas"),
                    FontSize = 12
                };
                hunkText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                hunkHeader.Child = hunkText;
                host.Children.Add(hunkHeader);

                foreach (var line in hunk.Lines)
                {
                    if (++shown > maxDisplayLines)
                    {
                        var trunc = new TextBlock
                        {
                            Text = "… 差异行数较多，已截断显示前 " + maxDisplayLines + " 行。",
                            Margin = new Thickness(8, 8, 8, 4),
                            FontSize = 12
                        };
                        trunc.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                        host.Children.Add(trunc);
                        return;
                    }

                    string oldNum = line.OldLineNumber.HasValue ? line.OldLineNumber.Value.ToString().PadLeft(4) : "    ";
                    string newNum = line.NewLineNumber.HasValue ? line.NewLineNumber.Value.ToString().PadLeft(4) : "    ";
                    string prefix = oldNum + " " + newNum + " " + line.Kind + " ";

                    var row = new Border
                    {
                        Padding = new Thickness(8, 2, 8, 2),
                        Background = line.Kind == '+' ? addBg : (line.Kind == '-' ? delBg : Brushes.Transparent)
                    };
                    var tb = new TextBlock
                    {
                        Text = prefix + (line.Text ?? string.Empty),
                        FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                        FontSize = 12.5,
                        TextWrapping = TextWrapping.NoWrap
                    };
                    if (line.Kind == '+') tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeOnlyBFg");
                    else if (line.Kind == '-') tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeOnlyAFg");
                    else tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");

                    row.Child = tb;
                    host.Children.Add(row);
                }
            }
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
