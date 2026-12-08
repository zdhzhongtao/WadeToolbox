using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace MdViewer
{
    /// <summary>
    /// 轻量附加属性：让 SearchTextBox 模板内的清空按钮无需每个页面重复写 Click 处理器。
    /// </summary>
    public static class SearchBoxHelper
    {
        public static readonly DependencyProperty ClearTargetOnClickProperty =
            DependencyProperty.RegisterAttached(
                "ClearTargetOnClick",
                typeof(bool),
                typeof(SearchBoxHelper),
                new PropertyMetadata(false, OnClearTargetOnClickChanged));

        public static bool GetClearTargetOnClick(DependencyObject obj)
        {
            return (bool)obj.GetValue(ClearTargetOnClickProperty);
        }

        public static void SetClearTargetOnClick(DependencyObject obj, bool value)
        {
            obj.SetValue(ClearTargetOnClickProperty, value);
        }

        private static void OnClearTargetOnClickChanged(DependencyObject d, DependencyPropertyChangedEventArgs e)
        {
            if (d is Button btn)
            {
                btn.Click -= OnClearButtonClick;
                if ((bool)e.NewValue) btn.Click += OnClearButtonClick;
            }
        }

        private static void OnClearButtonClick(object sender, RoutedEventArgs e)
        {
            var current = sender as DependencyObject;
            while (current != null)
            {
                if (current is TextBox tb)
                {
                    tb.Clear();
                    tb.Focus();
                    e.Handled = true;
                    return;
                }
                current = VisualTreeHelper.GetParent(current);
            }
        }
    }
}
