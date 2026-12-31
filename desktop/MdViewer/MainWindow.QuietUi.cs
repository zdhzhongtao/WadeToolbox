using System;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// P0-1 Quiet 风格 UI 安静化改造：
    ///   · 紧凑一体顶栏（汉堡菜单 + 标签并入标题栏单行）
    ///   · 右侧悬浮迷你大纲状态同步（sidebarState）
    ///   · 正文顶部柔和面包屑导航（点击父目录切到文件树定位）
    ///   · 状态栏非关键图标平时降噪、悬停恢复清晰
    /// </summary>
    public partial class MainWindow
    {
        private bool _statusBarHovered;
        private bool? _lastCompactTitleBar;

        private void ApplyCompactTitleBarLayout()
        {
            if (Toolbar == null || MainMenu == null || CompactMenuButton == null || CompactTabHost == null || TabScroller == null || TabBarInnerGrid == null)
                return;

            bool compact = App.Settings != null && App.Settings.CompactTitleBar;
            bool hasTabs = _tabs.Count > 0 || _session.IsUntitled;
            bool compactModeChanged = _lastCompactTitleBar.HasValue && _lastCompactTitleBar.Value != compact;
            _lastCompactTitleBar = compact;

            if (compact)
            {
                MainMenu.Visibility = Visibility.Collapsed;
                CompactMenuButton.Visibility = Visibility.Visible;

                if (hasTabs)
                {
                    Toolbar.SetResourceReference(Border.BackgroundProperty, "ThemeTabStripBg");
                    if (ToolbarBottomDivider != null) ToolbarBottomDivider.Visibility = Visibility.Visible;
                    if (TitleGroup != null) TitleGroup.Visibility = Visibility.Collapsed;
                    if (ToolbarLeftCol != null) ToolbarLeftCol.Width = new GridLength(1, GridUnitType.Star);
                    if (ToolbarCenterCol != null) ToolbarCenterCol.Width = new GridLength(0);
                    if (ToolbarRightCol != null) ToolbarRightCol.Width = GridLength.Auto;
                }
                else
                {
                    Toolbar.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
                    if (ToolbarBottomDivider != null) ToolbarBottomDivider.Visibility = Visibility.Visible;
                    if (ToolbarLeftCol != null) ToolbarLeftCol.Width = new GridLength(1, GridUnitType.Star);
                    if (ToolbarCenterCol != null) ToolbarCenterCol.Width = GridLength.Auto;
                    if (ToolbarRightCol != null) ToolbarRightCol.Width = new GridLength(1, GridUnitType.Star);
                }

                if (!ReferenceEquals(CompactTabHost.Child, TabScroller))
                {
                    if (TabBarInnerGrid.Children.Contains(TabScroller))
                        TabBarInnerGrid.Children.Remove(TabScroller);
                    CompactTabHost.Child = TabScroller;
                }

                CompactTabHost.Visibility = hasTabs ? Visibility.Visible : Visibility.Collapsed;
                if (TabBar != null) TabBar.Visibility = Visibility.Collapsed;
            }
            else
            {
                Toolbar.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
                // 退出紧凑模式重置底部分隔线，避免经典模式的 TabBar 与顶栏双底线重叠
                if (ToolbarBottomDivider != null) ToolbarBottomDivider.Visibility = Visibility.Collapsed;
                CompactMenuButton.Visibility = Visibility.Collapsed;
                CompactTabHost.Visibility = Visibility.Collapsed;
                MainMenu.Visibility = Visibility.Visible;

                if (ToolbarLeftCol != null) ToolbarLeftCol.Width = new GridLength(1, GridUnitType.Star);
                if (ToolbarCenterCol != null) ToolbarCenterCol.Width = GridLength.Auto;
                if (ToolbarRightCol != null) ToolbarRightCol.Width = new GridLength(1, GridUnitType.Star);

                if (ReferenceEquals(CompactTabHost.Child, TabScroller))
                {
                    CompactTabHost.Child = null;
                    if (!TabBarInnerGrid.Children.Contains(TabScroller))
                        TabBarInnerGrid.Children.Add(TabScroller);
                }

                if (TabBar != null)
                    TabBar.Visibility = (!IsZenMode && hasTabs) ? Visibility.Visible : Visibility.Collapsed;
            }

            if (compactModeChanged) RefreshTabBar();
            UpdateResponsiveChrome();
        }

        private void PostSidebarStateToPage()
        {
            if (!_webReady || _web == null) return;
            bool visible = TocPanel != null && TocPanel.Visibility == Visibility.Visible;
            bool miniToc = App.Settings == null || App.Settings.MiniTocEnabled;
            PostObjectToPage("sidebarState", new
            {
                visible = visible,
                miniTocEnabled = miniToc
            });
        }

        private void UpdateQuietStatusBar()
        {
            if (StatusIconsPanel == null) return;
            bool quiet = App.Settings != null && App.Settings.QuietStatusBar && !_statusBarHovered;
            // 不再整体降 Opacity（浅色主题对比度不足）：改把静默态图标前景色降到非激活色
            StatusIconsPanel.Opacity = 1.0;
            foreach (UIElement child in StatusIconsPanel.Children)
            {
                var control = child as Control;
                if (control == null) continue;
                if (quiet) control.SetResourceReference(Control.ForegroundProperty, "ThemeTextMuted");
                else control.ClearValue(Control.ForegroundProperty);
            }
        }

        private void StatusBar_MouseEnter(object sender, MouseEventArgs e)
        {
            _statusBarHovered = true;
            UpdateQuietStatusBar();
        }

        private void StatusBar_MouseLeave(object sender, MouseEventArgs e)
        {
            _statusBarHovered = false;
            UpdateQuietStatusBar();
        }

        private void UpdateBreadcrumb()
        {
            if (BreadcrumbBar == null || BreadcrumbItems == null) return;

            bool show = _session.HasDocument
                && !IsZenMode
                && !_slideshowActive
                && App.Settings != null
                && App.Settings.ShowBreadcrumb;

            if (!show)
            {
                BreadcrumbBar.Visibility = Visibility.Collapsed;
                return;
            }

            BreadcrumbItems.Children.Clear();

            if (_session.IsUntitled || string.IsNullOrEmpty(_currentPath))
            {
                var label = new TextBlock
                {
                    Text = "未命名草稿",
                    FontSize = 12,
                    VerticalAlignment = VerticalAlignment.Center
                };
                label.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                BreadcrumbItems.Children.Add(label);
                BreadcrumbBar.Visibility = Visibility.Visible;
                return;
            }

            string root = FolderRootForPath(_currentPath);
            bool inRoot = false;
            if (!string.IsNullOrEmpty(root))
            {
                string prefix = root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                inRoot = _currentPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
            }

            var segments = new List<Tuple<string, string>>(); // (display, dirPath or null for file)
            if (inRoot)
            {
                segments.Add(Tuple.Create(FolderRootName(root), root));
                string rel = Path.GetRelativePath(root, _currentPath);
                string[] parts = rel.Split(new[] { '\\', '/' }, StringSplitOptions.RemoveEmptyEntries);
                string acc = root;
                for (int i = 0; i < parts.Length; i++)
                {
                    acc = Path.Combine(acc, parts[i]);
                    bool isLast = i == parts.Length - 1;
                    segments.Add(Tuple.Create(parts[i], isLast ? (string)null : acc));
                }
            }
            else
            {
                string dir = Path.GetDirectoryName(_currentPath);
                string parentName = string.IsNullOrEmpty(dir) ? string.Empty : Path.GetFileName(dir.TrimEnd('\\', '/'));
                if (!string.IsNullOrEmpty(parentName))
                    segments.Add(Tuple.Create(parentName, dir));
                segments.Add(Tuple.Create(Path.GetFileName(_currentPath), (string)null));
            }

            for (int i = 0; i < segments.Count; i++)
            {
                if (i > 0)
                {
                    var sep = new TextBlock
                    {
                        Text = "/",
                        FontSize = 12,
                        Margin = new Thickness(6, 0, 6, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        Opacity = 0.55
                    };
                    sep.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                    BreadcrumbItems.Children.Add(sep);
                }

                string labelText = segments[i].Item1;
                string folderPath = segments[i].Item2;

                if (folderPath != null)
                {
                    string targetDir = folderPath;
                    var btn = new Button
                    {
                        Content = labelText,
                        Padding = new Thickness(4, 2, 4, 2),
                        FontSize = 12,
                        Style = TryFindResource("StatusLinkButton") as Style,
                        ToolTip = "在文件树中定位：" + targetDir
                    };
                    btn.Click += (s, e) => RevealDirectoryInFileTree(targetDir);
                    BreadcrumbItems.Children.Add(btn);
                }
                else
                {
                    var fileText = new TextBlock
                    {
                        Text = labelText,
                        FontSize = 12,
                        Margin = new Thickness(4, 0, 0, 0),
                        VerticalAlignment = VerticalAlignment.Center,
                        ToolTip = _currentPath
                    };
                    fileText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
                    BreadcrumbItems.Children.Add(fileText);
                }
            }

            BreadcrumbBar.Visibility = Visibility.Visible;
        }

        private void ToggleCompactTitleBar()
        {
            App.Settings.CompactTitleBar = !App.Settings.CompactTitleBar;
            App.SaveSettings();
            UpdateChrome();
            RefreshTabBar();
            StatusRight.Text = App.Settings.CompactTitleBar ? "已启用紧凑一体顶栏" : "已切回经典菜单与标签栏";
        }

        private void ToggleMiniToc()
        {
            App.Settings.MiniTocEnabled = !App.Settings.MiniTocEnabled;
            App.SaveSettings();
            UpdateChrome();
            PostSidebarStateToPage();
            StatusRight.Text = App.Settings.MiniTocEnabled ? "已开启右侧悬浮迷你大纲" : "已关闭右侧悬浮迷你大纲";
        }

        private void ToggleBreadcrumb()
        {
            App.Settings.ShowBreadcrumb = !App.Settings.ShowBreadcrumb;
            App.SaveSettings();
            UpdateChrome();
            StatusRight.Text = App.Settings.ShowBreadcrumb ? "已显示顶部路径面包屑" : "已隐藏顶部路径面包屑";
        }

        private void ToggleQuietStatusBar()
        {
            App.Settings.QuietStatusBar = !App.Settings.QuietStatusBar;
            App.SaveSettings();
            UpdateChrome();
            StatusRight.Text = App.Settings.QuietStatusBar ? "已开启状态栏图标静默降噪" : "已关闭状态栏图标降噪";
        }
    }
}
