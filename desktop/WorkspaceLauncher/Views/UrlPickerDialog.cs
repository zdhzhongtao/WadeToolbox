using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;

namespace WorkspaceLauncher.Views
{
    /// <summary>剪贴板中包含多个链接时，让用户明确选择要反查的那一个（不自动猜测）。</summary>
    public sealed class UrlPickerDialog : Window
    {
        private readonly ListBox _list;

        public string SelectedUrl { get; private set; }

        private UrlPickerDialog(IReadOnlyList<string> urls)
        {
            Title = "选择要反查的链接";
            Width = 620;
            Height = 320;
            MinWidth = 460;
            MinHeight = 220;
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            FontFamily = new System.Windows.Media.FontFamily("Microsoft YaHei UI");
            FontSize = 13;
            ResizeMode = ResizeMode.CanResize;
            SetResourceReference(BackgroundProperty, "ThemeWindowBg");

            var root = new DockPanel { Margin = new Thickness(16) };

            var hint = new TextBlock
            {
                Text = $"剪贴板中检测到 {urls.Count} 个链接，请选择要反查的项目入口：",
                Margin = new Thickness(0, 0, 0, 10),
                TextWrapping = TextWrapping.Wrap
            };
            DockPanel.SetDock(hint, Dock.Top);
            root.Children.Add(hint);

            var buttons = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 12, 0, 0)
            };
            var ok = new Button { Content = "确定", MinWidth = 80, Margin = new Thickness(0, 0, 8, 0), IsDefault = true };
            var cancel = new Button { Content = "取消", MinWidth = 80, IsCancel = true };
            ok.Click += (s, e) =>
            {
                if (!(_list.SelectedItem is string picked))
                {
                    MessageBox.Show(this, "请先在列表中选择一个链接。", "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                    return;
                }
                SelectedUrl = picked;
                DialogResult = true;
            };
            buttons.Children.Add(ok);
            buttons.Children.Add(cancel);
            DockPanel.SetDock(buttons, Dock.Bottom);
            root.Children.Add(buttons);

            _list = new ListBox { ItemsSource = urls, SelectionMode = SelectionMode.Single };
            _list.MouseDoubleClick += (s, e) =>
            {
                if (_list.SelectedItem is string picked)
                {
                    SelectedUrl = picked;
                    DialogResult = true;
                }
            };
            root.Children.Add(_list);

            if (urls.Count > 0) _list.SelectedIndex = 0;
            Content = root;
        }

        public static string Pick(Window owner, IReadOnlyList<string> urls)
        {
            var dlg = new UrlPickerDialog(urls) { Owner = owner };
            return dlg.ShowDialog() == true ? dlg.SelectedUrl : null;
        }
    }
}
