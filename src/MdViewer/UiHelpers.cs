using System;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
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

    /// <summary>
    /// 文件树节点文字的最大可用宽度：按 TextBlock 自身在 TreeView 里的实际左边距计算，
    /// 让长文件名正确省略（TextTrimming 需要有限宽度才会生效），避免树横向溢出。
    /// </summary>
    public sealed class TreeItemTextWidthConverter : IMultiValueConverter
    {
        public object Convert(object[] values, Type targetType, object parameter, CultureInfo culture)
        {
            if (values == null || values.Length < 3) return DependencyProperty.UnsetValue;
            FrameworkElement block = values[1] as FrameworkElement;
            FrameworkElement tree = values[2] as FrameworkElement;
            if (block == null || tree == null) return DependencyProperty.UnsetValue;

            double treeWidth;
            try { treeWidth = System.Convert.ToDouble(values[0], culture); }
            catch (Exception) { return DependencyProperty.UnsetValue; }
            if (treeWidth <= 0) return DependencyProperty.UnsetValue;

            try
            {
                double left = block.TranslatePoint(new Point(0, 0), tree).X;
                double available = treeWidth - left - 10; // 留出右侧滚动条/边距
                return available > 48 ? available : 48;
            }
            catch (Exception)
            {
                return DependencyProperty.UnsetValue;
            }
        }

        public object[] ConvertBack(object value, Type[] targetTypes, object parameter, CultureInfo culture)
        {
            throw new NotSupportedException();
        }
    }
}
