using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;

namespace MdViewer
{
    /// <summary>
    /// 模式入口：一个下拉单选菜单，替代原来的循环按钮。
    /// 快捷键和页面转发都调 OpenModeMenu()，勾选状态每次打开时重建。
    /// </summary>
    public partial class MainWindow
    {
        /// <summary>能不能进编辑态。两条守卫和原来的循环按钮完全一致。</summary>
        private bool CanSwitchMode(out string reason)
        {
            if (!_session.IsUntitled && (string.IsNullOrEmpty(_currentPath) || !IsMarkdown(_currentPath)))
            {
                reason = "先打开一篇 Markdown 文档，再切换编辑模式";
                return false;
            }

            if (_currentKind == KindEpub)
            {
                reason = "EPUB 这一版只能阅读，不能切编辑模式";
                return false;
            }

            reason = null;
            return true;
        }

        /// <summary>三个互斥项：阅读 / 分屏 / 即时渲染，点哪项进哪态。</summary>
        private ContextMenu BuildModeMenu()
        {
            var menu = new ContextMenu();
            var items = new[]
            {
                CreateModeItem("阅读", ModeRead),
                CreateModeItem("分屏", ModeSplit),
                CreateModeItem("即时渲染", ModeIr)
            };

            foreach (MenuItem item in items)
            {
                item.Click += (sender, args) =>
                {
                    // WPF 的 IsCheckable 不会自动互斥，这里显式把另外两项取消勾选。
                    foreach (MenuItem other in items) other.IsChecked = ReferenceEquals(other, sender);
                    _ = SwitchModeAsync((string)((MenuItem)sender).Tag);
                };
                menu.Items.Add(item);
            }
            return menu;
        }

        private MenuItem CreateModeItem(string header, string mode)
        {
            bool current = _currentMode == mode;
            return new MenuItem
            {
                Header = header,
                Tag = mode,
                IsCheckable = true,
                IsChecked = current
            };
        }

        private void OpenModeMenu()
        {
            OpenModeMenuAt(ModeMenuItem, PlacementMode.Bottom);
        }

        private void ModeStatusButton_Click(object sender, RoutedEventArgs e)
        {
            OpenModeMenuAt(ModeStatusButton, PlacementMode.Top);
        }

        private void OpenModeMenuAt(UIElement target, PlacementMode placement)
        {
            if (!CanSwitchMode(out string reason))
            {
                StatusRight.Text = reason;
                return;
            }

            var menu = BuildModeMenu();
            menu.PlacementTarget = target ?? (UIElement)ModeMenuItem;
            menu.Placement = placement;
            menu.IsOpen = true;
        }
    }
}
