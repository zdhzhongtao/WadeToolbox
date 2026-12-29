using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;

namespace MdViewer
{
    /// <summary>
    /// 导出长图版式选择弹窗：桌面版式（当前宽度）/ 手机版式（420px · 2x 高清）。
    /// 视觉与 AppDialog / DiffDialog 一致：无边框 + DWM 阴影圆角 + 主题化按钮与卡片。
    /// </summary>
    public sealed class PngExportDialog : Window
    {
        public bool Mobile { get; private set; }

        private readonly RadioButton _desktopRadio;
        private readonly RadioButton _mobileRadio;
        private readonly Border _desktopCard;
        private readonly Border _mobileCard;

        public PngExportDialog(Window owner)
        {
            Title = "导出长图（PNG）";
            Width = 448;
            SizeToContent = SizeToContent.Height;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            SetResourceReference(BackgroundProperty, "ThemeCardBg");

            Window resolvedOwner = ResolveOwner(owner);
            if (resolvedOwner != null)
            {
                Owner = resolvedOwner;
                WindowStartupLocation = WindowStartupLocation.CenterOwner;
            }
            else
            {
                WindowStartupLocation = WindowStartupLocation.CenterScreen;
            }

            WindowChrome.SetWindowChrome(this, new WindowChrome
            {
                CaptionHeight = 42,
                ResizeBorderThickness = new Thickness(0),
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

            var layout = new Grid();
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var content = new StackPanel { Margin = new Thickness(24, 16, 20, 20) };

            // 头部：标题 + 关闭按钮
            var header = new DockPanel();
            var closeBtn = new Button
            {
                Width = 26,
                Height = 26,
                Padding = new Thickness(0),
                Focusable = false,
                ToolTip = "关闭 (Esc)",
                Style = FindStyle("FlatIconButton"),
                Content = new Path
                {
                    Data = Geometry.Parse("M4.5,4.5 L11.5,11.5 M11.5,4.5 L4.5,11.5"),
                    Style = FindStyle("StatusIconPath")
                }
            };
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            DockPanel.SetDock(closeBtn, Dock.Right);
            closeBtn.Click += (s, e) => { DialogResult = false; };
            header.Children.Add(closeBtn);

            var titleBlock = new TextBlock
            {
                Text = "导出长图（PNG）",
                FontSize = 15,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            header.Children.Add(titleBlock);
            content.Children.Add(header);

            var subtitle = new TextBlock
            {
                Text = "选择导出版式；超长文档会自动分片截取并拼接成一张完整长图。",
                FontSize = 12,
                LineHeight = 19,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 10, 0, 10)
            };
            subtitle.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            content.Children.Add(subtitle);

            _desktopRadio = BuildOption("桌面版式（当前宽度）", "按当前窗口宽度导出，适合电脑查看、归档与打印。", out _desktopCard);
            _mobileRadio = BuildOption("手机版式（420px · 2x 高清）", "窄栏排版与换行，2 倍像素密度，适合公众号 / 手机长图。", out _mobileCard);

            _desktopRadio.GroupName = "pngLayout";
            _mobileRadio.GroupName = "pngLayout";
            _desktopRadio.IsChecked = true;
            _desktopRadio.Checked += (s, e) => UpdateCardStates();
            _mobileRadio.Checked += (s, e) => UpdateCardStates();

            content.Children.Add(_desktopCard);
            content.Children.Add(_mobileCard);

            Grid.SetRow(content, 0);
            layout.Children.Add(content);

            // 底部按钮
            var footer = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(20, 12, 20, 12)
            };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");

            var buttons = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            var cancelBtn = new Button
            {
                Content = "取消",
                MinWidth = 72,
                Padding = new Thickness(16, 6, 16, 6),
                Margin = new Thickness(0, 0, 10, 0),
                IsCancel = true,
                Style = FindStyle("GhostButton")
            };
            cancelBtn.Click += (s, e) => { DialogResult = false; };

            var exportBtn = new Button
            {
                Content = "导出长图",
                MinWidth = 88,
                Padding = new Thickness(16, 6, 16, 6),
                IsDefault = true,
                Style = FindStyle("PrimaryButton")
            };
            exportBtn.Click += (s, e) =>
            {
                Mobile = _mobileRadio.IsChecked == true;
                DialogResult = true;
            };

            buttons.Children.Add(cancelBtn);
            buttons.Children.Add(exportBtn);
            footer.Child = buttons;

            Grid.SetRow(footer, 1);
            layout.Children.Add(footer);

            outer.Child = layout;
            Content = outer;

            UpdateCardStates();
        }

        private RadioButton BuildOption(string title, string description, out Border card)
        {
            var radio = new RadioButton
            {
                VerticalAlignment = VerticalAlignment.Center,
                VerticalContentAlignment = VerticalAlignment.Center
            };
            var textStack = new StackPanel { Margin = new Thickness(0, 1, 0, 1) };
            var titleBlock = new TextBlock
            {
                Text = title,
                FontSize = 13,
                FontWeight = FontWeights.SemiBold
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            textStack.Children.Add(titleBlock);

            var descBlock = new TextBlock
            {
                Text = description,
                FontSize = 12,
                LineHeight = 18,
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 2, 0, 0)
            };
            descBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            textStack.Children.Add(descBlock);
            radio.Content = textStack;

            card = new Border
            {
                CornerRadius = new CornerRadius(8),
                BorderThickness = new Thickness(1),
                Padding = new Thickness(12, 10, 12, 10),
                Margin = new Thickness(0, 0, 0, 8),
                Cursor = Cursors.Hand,
                Child = radio
            };
            card.MouseLeftButtonUp += (s, e) =>
            {
                if (radio.IsChecked != true) radio.IsChecked = true;
            };
            return radio;
        }

        private void UpdateCardStates()
        {
            ApplyCardState(_desktopCard, _desktopRadio.IsChecked == true);
            ApplyCardState(_mobileCard, _mobileRadio.IsChecked == true);
        }

        private static void ApplyCardState(Border card, bool selected)
        {
            if (selected)
            {
                card.SetResourceReference(Border.BorderBrushProperty, "ThemeAccent");
                card.SetResourceReference(Border.BackgroundProperty, "ThemeSelectionBg");
            }
            else
            {
                card.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
                card.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            }
        }

        private static Window ResolveOwner(Window owner)
        {
            if (owner != null && owner.IsLoaded && owner.IsVisible) return owner;
            var main = Application.Current?.MainWindow;
            if (main != null && main.IsLoaded && main.IsVisible) return main;
            return null;
        }

        private static Style FindStyle(string key)
        {
            return Application.Current?.TryFindResource(key) as Style;
        }
    }
}
