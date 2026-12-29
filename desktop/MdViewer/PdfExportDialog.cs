using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>PDF 导出选项弹窗：纸张大小、方向、页边距、页眉页脚与导出主题。</summary>
    public sealed class PdfExportDialog : Window
    {
        public PdfExportOptions Options { get; private set; } = new PdfExportOptions();

        private readonly ComboBox _paperBox;
        private readonly ComboBox _orientBox;
        private readonly ComboBox _marginBox;
        private readonly CheckBox _headerFooterBox;
        private readonly CheckBox _keepThemeBox;

        public PdfExportDialog(Window owner, bool wideMode)
        {
            Title = "导出 PDF";
            Width = 448;
            SizeToContent = SizeToContent.Height;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            SetResourceReference(BackgroundProperty, "ThemeCardBg");

            if (owner != null) { Owner = owner; WindowStartupLocation = WindowStartupLocation.CenterOwner; }
            else { WindowStartupLocation = WindowStartupLocation.CenterScreen; }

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
            PreviewKeyDown += (s, e) => { if (e.Key == Key.Escape) { DialogResult = false; e.Handled = true; } };

            var outer = new Border { BorderThickness = new Thickness(1) };
            outer.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "ThemeInputBorder");

            var layout = new Grid();
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var content = new StackPanel { Margin = new Thickness(24, 16, 20, 20) };
            var header = new DockPanel();
            var closeBtn = new Button
            {
                Width = 26, Height = 26, Padding = new Thickness(0), Focusable = false,
                ToolTip = "关闭 (Esc)", Style = FindStyle("FlatIconButton"),
                Content = new Path { Data = Geometry.Parse("M4.5,4.5 L11.5,11.5 M11.5,4.5 L4.5,11.5"), Style = FindStyle("StatusIconPath") }
            };
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            DockPanel.SetDock(closeBtn, Dock.Right);
            closeBtn.Click += (s, e) => DialogResult = false;
            header.Children.Add(closeBtn);
            var title = new TextBlock { Text = "导出 PDF", FontSize = 15, FontWeight = FontWeights.SemiBold, VerticalAlignment = VerticalAlignment.Center };
            title.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            header.Children.Add(title);
            content.Children.Add(header);

            _paperBox = AddRow(content, "纸张大小", new[] { "A4（210 × 297 mm）", "A3（297 × 420 mm）", "Letter（8.5 × 11 in）", "Legal（8.5 × 14 in）" }, 0);
            _orientBox = AddRow(content, "页面方向", new[] { wideMode ? "自动（当前宽屏→横向）" : "自动（当前→竖向）", "竖向（Portrait）", "横向（Landscape）" }, 0);
            _marginBox = AddRow(content, "页边距", new[] { "无边距（0 mm）", "紧凑（7 mm）", "标准（12 mm）", "宽松（20 mm）" }, 2);

            _headerFooterBox = new CheckBox { Content = "打印页眉与页脚（标题 / 页码 / 日期）", Margin = new Thickness(0, 12, 0, 8) };
            _keepThemeBox = new CheckBox { Content = "保留当前深浅主题配色（默认打印强制浅色）", Margin = new Thickness(0, 0, 0, 2) };
            content.Children.Add(_headerFooterBox);
            content.Children.Add(_keepThemeBox);

            Grid.SetRow(content, 0);
            layout.Children.Add(content);

            var footer = new Border { BorderThickness = new Thickness(0, 1, 0, 0), Padding = new Thickness(20, 12, 20, 12) };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var cancelBtn = new Button { Content = "取消", MinWidth = 72, Padding = new Thickness(16, 6, 16, 6), Margin = new Thickness(0, 0, 10, 0), IsCancel = true, Style = FindStyle("GhostButton") };
            cancelBtn.Click += (s, e) => DialogResult = false;
            var okBtn = new Button { Content = "导出 PDF", MinWidth = 88, Padding = new Thickness(16, 6, 16, 6), IsDefault = true, Style = FindStyle("PrimaryButton") };
            okBtn.Click += (s, e) =>
            {
                Options = new PdfExportOptions
                {
                    PaperSize = (PdfPaperSize)_paperBox.SelectedIndex,
                    Orientation = (PdfOrientationMode)_orientBox.SelectedIndex,
                    Margins = (PdfMarginPreset)_marginBox.SelectedIndex,
                    HeaderFooter = _headerFooterBox.IsChecked == true,
                    KeepTheme = _keepThemeBox.IsChecked == true
                };
                DialogResult = true;
            };
            buttons.Children.Add(cancelBtn);
            buttons.Children.Add(okBtn);
            footer.Child = buttons;
            Grid.SetRow(footer, 1);
            layout.Children.Add(footer);
            outer.Child = layout;
            Content = outer;
        }

        private ComboBox AddRow(StackPanel parent, string label, string[] items, int selected)
        {
            var lbl = new TextBlock { Text = label, FontSize = 12, Margin = new Thickness(0, 10, 0, 4) };
            lbl.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
            parent.Children.Add(lbl);
            var box = new ComboBox { ItemsSource = items, SelectedIndex = selected };
            parent.Children.Add(box);
            return box;
        }

        private Style FindStyle(string key) => Application.Current?.TryFindResource(key) as Style;
    }
}
