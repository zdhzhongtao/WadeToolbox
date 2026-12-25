using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;

namespace MdViewer
{
    public enum AppDialogIcon
    {
        None,
        Info,
        Warning,
        Question,
        Error
    }

    public enum AppDialogResult
    {
        Primary,
        Secondary,
        Cancel
    }

    /// <summary>
    /// 统一风格的现代化弹窗，替代原生 Win32 MessageBox。
    ///
    /// 设计要点：
    ///   - 配色全部走 {DynamicResource ThemeXxx}，20 套浅色 / 深色主题自动适配；
    ///   - 原生 DWM 投影 + Win11 圆角 + 自适应外描边，与主窗口保持一致的视觉层级；
    ///   - 按钮全部采用明确的中文动词（如「保存 / 不保存 / 取消」），彻底消除系统弹窗中英文割裂。
    /// </summary>
    public sealed class AppDialog : Window
    {
        public AppDialogResult Outcome { get; private set; } = AppDialogResult.Cancel;

        private AppDialog(
            Window owner,
            string title,
            string message,
            AppDialogIcon icon,
            string primaryText,
            string secondaryText,
            string cancelText,
            bool primaryIsDanger,
            bool secondaryIsDanger)
        {
            Title = title ?? "提示";
            Width = 436;
            MinWidth = 360;
            MaxWidth = 480;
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
                    Outcome = AppDialogResult.Cancel;
                    DialogResult = false;
                    e.Handled = true;
                }
            };

            var outer = new Border
            {
                BorderThickness = new Thickness(1)
            };
            outer.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "ThemeInputBorder");

            var layout = new Grid();
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            // ── 顶部内容区：图标徽章 + 标题 + 关闭按钮 + 正文 ──
            var contentArea = new StackPanel
            {
                Margin = new Thickness(22, 18, 16, 20)
            };

            var headerGrid = new Grid();
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            headerGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            if (icon != AppDialogIcon.None)
            {
                UIElement badge = BuildIconBadge(icon);
                Grid.SetColumn(badge, 0);
                headerGrid.Children.Add(badge);
            }

            var titleBlock = new TextBlock
            {
                Text = title ?? "提示",
                FontSize = 15,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Margin = icon == AppDialogIcon.None ? new Thickness(0) : new Thickness(12, 0, 8, 0)
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            Grid.SetColumn(titleBlock, 1);
            headerGrid.Children.Add(titleBlock);

            var closeBtn = new Button
            {
                Width = 26,
                Height = 26,
                Padding = new Thickness(0),
                Focusable = false,
                ToolTip = "关闭 (Esc)",
                VerticalAlignment = VerticalAlignment.Center,
                Style = FindStyle("FlatIconButton"),
                Content = new Path
                {
                    Data = Geometry.Parse("M4.5,4.5 L11.5,11.5 M11.5,4.5 L4.5,11.5"),
                    Style = FindStyle("StatusIconPath")
                }
            };
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            closeBtn.Click += (s, e) =>
            {
                Outcome = AppDialogResult.Cancel;
                DialogResult = false;
            };
            Grid.SetColumn(closeBtn, 2);
            headerGrid.Children.Add(closeBtn);

            contentArea.Children.Add(headerGrid);

            var bodyScroll = new ScrollViewer
            {
                MaxHeight = 260,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Margin = new Thickness(icon == AppDialogIcon.None ? 0 : 44, 10, 6, 0)
            };
            var bodyText = new TextBlock
            {
                Text = message ?? string.Empty,
                FontSize = 13,
                LineHeight = 21,
                TextWrapping = TextWrapping.Wrap
            };
            bodyText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
            bodyScroll.Content = bodyText;
            contentArea.Children.Add(bodyScroll);

            Grid.SetRow(contentArea, 0);
            layout.Children.Add(contentArea);

            // ── 底部操作栏：破坏性次操作靠左隔离，主/取消按钮靠右 ──
            var footer = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(18, 12, 18, 12)
            };
            footer.SetResourceReference(Border.BackgroundProperty, "ThemeNavBg");
            footer.SetResourceReference(Border.BorderBrushProperty, "ThemeDivider");

            var footerDock = new DockPanel { LastChildFill = false };

            if (!string.IsNullOrEmpty(secondaryText))
            {
                var secondaryBtn = new Button
                {
                    Content = secondaryText,
                    MinWidth = 76,
                    Padding = new Thickness(14, 6, 14, 6),
                    Style = FindStyle(secondaryIsDanger ? "DangerGhostButton" : "GhostButton")
                };
                secondaryBtn.Click += (s, e) =>
                {
                    Outcome = AppDialogResult.Secondary;
                    DialogResult = true;
                };
                DockPanel.SetDock(secondaryBtn, Dock.Left);
                footerDock.Children.Add(secondaryBtn);
            }

            var rightButtons = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right
            };
            DockPanel.SetDock(rightButtons, Dock.Right);

            if (!string.IsNullOrEmpty(cancelText))
            {
                var cancelBtn = new Button
                {
                    Content = cancelText,
                    MinWidth = 72,
                    Padding = new Thickness(14, 6, 14, 6),
                    Margin = new Thickness(0, 0, 8, 0),
                    IsCancel = true,
                    Style = FindStyle("GhostButton")
                };
                cancelBtn.Click += (s, e) =>
                {
                    Outcome = AppDialogResult.Cancel;
                    DialogResult = false;
                };
                rightButtons.Children.Add(cancelBtn);
            }

            var primaryBtn = new Button
            {
                Content = string.IsNullOrEmpty(primaryText) ? "确定" : primaryText,
                MinWidth = 76,
                Padding = new Thickness(16, 6, 16, 6),
                IsDefault = true,
                Style = FindStyle(primaryIsDanger ? "DangerButton" : "PrimaryButton")
            };
            primaryBtn.Click += (s, e) =>
            {
                Outcome = AppDialogResult.Primary;
                DialogResult = true;
            };
            rightButtons.Children.Add(primaryBtn);

            footerDock.Children.Add(rightButtons);
            footer.Child = footerDock;

            Grid.SetRow(footer, 1);
            layout.Children.Add(footer);

            outer.Child = layout;
            Content = outer;
        }

        private static UIElement BuildIconBadge(AppDialogIcon icon)
        {
            string colorKey;
            string pathData;

            switch (icon)
            {
                case AppDialogIcon.Warning:
                    colorKey = "ThemeWarning";
                    pathData = "M8,3.2 L13.8,13 H2.2 Z M8,6.7 V9.6 M8,11.3 V11.5";
                    break;
                case AppDialogIcon.Error:
                    colorKey = "ThemeDanger";
                    pathData = "M8,2 A6,6 0 1 0 8,14 A6,6 0 1 0 8,2 Z M5.8,5.8 L10.2,10.2 M10.2,5.8 L5.8,10.2";
                    break;
                case AppDialogIcon.Question:
                    colorKey = "ThemeAccent";
                    pathData = "M6.1,5.9 A2.1,2.1 0 1 1 9.5,7.5 C8.5,8.2 8,8.8 8,9.8 M8,11.8 V12";
                    break;
                default:
                    colorKey = "ThemeAccent";
                    pathData = "M8,2 A6,6 0 1 0 8,14 A6,6 0 1 0 8,2 Z M8,7.2 V11.2 M8,5 V5.2";
                    break;
            }

            Brush fgBrush = Application.Current?.TryFindResource(colorKey) as Brush ?? Brushes.DodgerBlue;
            Brush bgBrush;
            if (fgBrush is SolidColorBrush scb)
            {
                var c = scb.Color;
                bgBrush = new SolidColorBrush(Color.FromArgb(32, c.R, c.G, c.B));
                bgBrush.Freeze();
            }
            else
            {
                bgBrush = Brushes.Transparent;
            }

            var path = new Path
            {
                Width = 16,
                Height = 16,
                Stretch = Stretch.None,
                Stroke = fgBrush,
                StrokeThickness = 1.6,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round,
                StrokeLineJoin = PenLineJoin.Round,
                Data = Geometry.Parse(pathData),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };

            return new Border
            {
                Width = 32,
                Height = 32,
                CornerRadius = new CornerRadius(16),
                Background = bgBrush,
                VerticalAlignment = VerticalAlignment.Center,
                Child = path
            };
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

        private static bool CanUseCustomDialog()
        {
            return Application.Current != null
                && Application.Current.TryFindResource("ThemeCardBg") != null
                && Application.Current.TryFindResource("PrimaryButton") != null;
        }

        // ───────────────────────── 静态便捷入口 ─────────────────────────

        public static void Info(Window owner, string message, string title = "提示", string okText = "知道了")
        {
            ShowAlert(owner, message, title, AppDialogIcon.Info, okText);
        }

        public static void Warn(Window owner, string message, string title = "提示", string okText = "知道了")
        {
            ShowAlert(owner, message, title, AppDialogIcon.Warning, okText);
        }

        public static void Error(Window owner, string message, string title = "出错了", string okText = "知道了")
        {
            ShowAlert(owner, message, title, AppDialogIcon.Error, okText);
        }

        private static void ShowAlert(Window owner, string message, string title, AppDialogIcon icon, string okText)
        {
            if (!CanUseCustomDialog())
            {
                MessageBox.Show(message, title, MessageBoxButton.OK,
                    icon == AppDialogIcon.Error ? MessageBoxImage.Error
                    : icon == AppDialogIcon.Warning ? MessageBoxImage.Warning
                    : MessageBoxImage.Information);
                return;
            }

            var dlg = new AppDialog(owner, title, message, icon, okText, null, null, false, false);
            dlg.ShowDialog();
        }

        public static bool Confirm(
            Window owner,
            string message,
            string title,
            string confirmText = "确定",
            string cancelText = "取消",
            AppDialogIcon icon = AppDialogIcon.Question,
            bool isDanger = false)
        {
            if (!CanUseCustomDialog())
            {
                return MessageBox.Show(message, title, MessageBoxButton.YesNo, MessageBoxImage.Question)
                    == MessageBoxResult.Yes;
            }

            var dlg = new AppDialog(owner, title, message, icon, confirmText, null, cancelText, isDanger, false);
            dlg.ShowDialog();
            return dlg.Outcome == AppDialogResult.Primary;
        }

        public static AppDialogResult ConfirmSave(
            Window owner,
            string title,
            string message,
            string saveText = "保存",
            string discardText = "不保存",
            string cancelText = "取消")
        {
            if (!CanUseCustomDialog())
            {
                var r = MessageBox.Show(message, title, MessageBoxButton.YesNoCancel, MessageBoxImage.Warning);
                if (r == MessageBoxResult.Yes) return AppDialogResult.Primary;
                if (r == MessageBoxResult.No) return AppDialogResult.Secondary;
                return AppDialogResult.Cancel;
            }

            var dlg = new AppDialog(
                owner, title, message, AppDialogIcon.Warning,
                primaryText: saveText,
                secondaryText: discardText,
                cancelText: cancelText,
                primaryIsDanger: false,
                secondaryIsDanger: true);
            dlg.ShowDialog();
            return dlg.Outcome;
        }

        /// <summary>
        /// 轻量主题化单行输入弹窗（新建文档/文件夹、重命名用）。
        /// 支持 Enter 确认、Esc 取消；selectStemOnly=true 时默认只选中不含扩展名的文件名主体。
        /// 取消时返回 null。
        /// </summary>
        public static string Prompt(
            Window owner,
            string title,
            string prompt,
            string initialValue = "",
            bool selectStemOnly = false,
            string confirmText = "确定",
            string cancelText = "取消")
        {
            var win = new Window
            {
                Title = title ?? "输入",
                Width = 430,
                MinWidth = 360,
                MaxWidth = 480,
                SizeToContent = SizeToContent.Height,
                WindowStyle = WindowStyle.None,
                ResizeMode = ResizeMode.NoResize,
                ShowInTaskbar = false
            };
            win.SetResourceReference(BackgroundProperty, "ThemeCardBg");

            Window resolvedOwner = ResolveOwner(owner);
            if (resolvedOwner != null)
            {
                win.Owner = resolvedOwner;
                win.WindowStartupLocation = WindowStartupLocation.CenterOwner;
            }
            else
            {
                win.WindowStartupLocation = WindowStartupLocation.CenterScreen;
            }

            WindowChrome.SetWindowChrome(win, new WindowChrome
            {
                CaptionHeight = 40,
                ResizeBorderThickness = new Thickness(0),
                GlassFrameThickness = new Thickness(0, 0, 0, 1),
                CornerRadius = new CornerRadius(0),
                UseAeroCaptionButtons = false
            });

            win.SourceInitialized += (s, e) =>
            {
                DwmHelper.ApplyWindowShadow(win);
                DwmHelper.ApplyWin11RoundedCorners(win);
                DwmHelper.ApplyDarkTitleBar(win, App.IsDarkTheme);
                DwmHelper.SyncThemeBorder(win, true);
            };

            string accepted = null;

            var outer = new Border { BorderThickness = new Thickness(1) };
            outer.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            outer.SetResourceReference(Border.BorderBrushProperty, "ThemeInputBorder");

            var layout = new Grid();
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            layout.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            var content = new StackPanel { Margin = new Thickness(20, 16, 16, 18) };

            var header = new DockPanel { Margin = new Thickness(0, 0, 0, 10) };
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
            closeBtn.Click += (s, e) => { win.DialogResult = false; };
            header.Children.Add(closeBtn);

            var titleBlock = new TextBlock
            {
                Text = title ?? "输入",
                FontSize = 15,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center
            };
            titleBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            header.Children.Add(titleBlock);
            content.Children.Add(header);

            if (!string.IsNullOrWhiteSpace(prompt))
            {
                var promptBlock = new TextBlock
                {
                    Text = prompt,
                    FontSize = 12.5,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 0, 4, 8)
                };
                promptBlock.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
                content.Children.Add(promptBlock);
            }

            var inputBox = new TextBox
            {
                Text = initialValue ?? string.Empty,
                FontSize = 13,
                Padding = new Thickness(8, 6, 8, 6),
                Margin = new Thickness(0, 0, 4, 0)
            };
            content.Children.Add(inputBox);

            Grid.SetRow(content, 0);
            layout.Children.Add(content);

            var footer = new Border
            {
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(18, 12, 18, 12)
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
                Content = string.IsNullOrEmpty(cancelText) ? "取消" : cancelText,
                MinWidth = 72,
                Padding = new Thickness(14, 6, 14, 6),
                Margin = new Thickness(0, 0, 8, 0),
                IsCancel = true,
                Style = FindStyle("GhostButton")
            };
            cancelBtn.Click += (s, e) => { win.DialogResult = false; };

            var okBtn = new Button
            {
                Content = string.IsNullOrEmpty(confirmText) ? "确定" : confirmText,
                MinWidth = 76,
                Padding = new Thickness(16, 6, 16, 6),
                IsDefault = true,
                Style = FindStyle("PrimaryButton")
            };
            okBtn.Click += (s, e) =>
            {
                accepted = inputBox.Text ?? string.Empty;
                win.DialogResult = true;
            };
            buttons.Children.Add(cancelBtn);
            buttons.Children.Add(okBtn);
            footer.Child = buttons;

            Grid.SetRow(footer, 1);
            layout.Children.Add(footer);

            outer.Child = layout;
            win.Content = outer;

            win.PreviewKeyDown += (s, e) =>
            {
                if (e.Key == Key.Escape)
                {
                    win.DialogResult = false;
                    e.Handled = true;
                }
            };

            win.Loaded += (s, e) =>
            {
                inputBox.Focus();
                string val = inputBox.Text ?? string.Empty;
                if (selectStemOnly && val.Length > 0)
                {
                    int dot = val.LastIndexOf('.');
                    if (dot > 0) inputBox.Select(0, dot);
                    else inputBox.SelectAll();
                }
                else
                {
                    inputBox.SelectAll();
                }
            };

            return win.ShowDialog() == true ? accepted : null;
        }
    }
}
