using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace DuckLens.Views
{
    public sealed class TablePickerItem
    {
        public string Alias { get; }
        public string DisplayName { get; }
        public string DataType { get; }

        public TablePickerItem(string alias, string displayName, string dataType)
        {
            Alias = alias;
            DisplayName = displayName;
            DataType = dataType;
        }

        public string Label => $"{Alias} · {DisplayName}（{DataType}）";
    }

    /// <summary>结果列画像来源不唯一时，让用户明确选择要画像的挂接表。</summary>
    public sealed class TablePickerDialog : Window
    {
        private readonly ListBox _list;

        public TablePickerItem Selected { get; private set; }

        public TablePickerDialog(string columnName, IList<TablePickerItem> items)
        {
            Title = "选择列画像来源表";
            Width = 460;
            Height = 320;
            MinWidth = 360;
            MinHeight = 240;
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            ResizeMode = ResizeMode.CanResizeWithGrip;
            FontFamily = new System.Windows.Media.FontFamily("Microsoft YaHei UI");
            FontSize = 13;
            // 跟随应用深浅色主题，避免深色模式下白底浅字看不清
            SetResourceReference(BackgroundProperty, "ThemeWindowBg");

            var root = new DockPanel { Margin = new Thickness(14) };

            var header = new TextBlock
            {
                Text = $"列「{columnName}」同时出现在多张已挂接表中：\n请选择要对哪张表执行数据画像：",
                TextWrapping = TextWrapping.Wrap,
                Margin = new Thickness(0, 0, 0, 8)
            };
            header.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            DockPanel.SetDock(header, Dock.Top);
            root.Children.Add(header);

            var buttons = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right,
                Margin = new Thickness(0, 10, 0, 0)
            };
            DockPanel.SetDock(buttons, Dock.Bottom);

            var okBtn = new Button
            {
                Content = "查看画像",
                Width = 88,
                Margin = new Thickness(0, 0, 8, 0),
                IsDefault = true,
                Style = TryFindStyle("PrimaryButton")
            };
            var cancelBtn = new Button
            {
                Content = "取消",
                Width = 76,
                IsCancel = true,
                Style = TryFindStyle("GhostButton")
            };
            okBtn.Click += (_, __) => Accept();
            buttons.Children.Add(okBtn);
            buttons.Children.Add(cancelBtn);
            root.Children.Add(buttons);

            _list = new ListBox
            {
                ItemsSource = items,
                DisplayMemberPath = "Label",
                Margin = new Thickness(0, 0, 0, 0)
            };
            _list.SetResourceReference(ForegroundProperty, "ThemeTextPrimary");
            _list.SetResourceReference(BackgroundProperty, "ThemeCardBg");
            if (items != null && items.Count > 0) _list.SelectedIndex = 0;
            _list.MouseDoubleClick += (_, e) =>
            {
                if (_list.SelectedItem is TablePickerItem)
                {
                    Accept();
                    e.Handled = true;
                }
            };
            root.Children.Add(_list);

            Content = root;
            Loaded += (_, __) => _list.Focus();
        }

        private Style TryFindStyle(string key) =>
            Application.Current?.TryFindResource(key) as Style;

        private void Accept()
        {
            if (_list.SelectedItem is TablePickerItem item)
            {
                Selected = item;
                DialogResult = true;
            }
        }
    }
}
