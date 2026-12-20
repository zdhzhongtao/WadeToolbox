using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Windows;
using DuckLens.Core;

namespace DuckLens.Views
{
    public partial class SheetPickerDialog : Window
    {
        public sealed class SheetChoice : INotifyPropertyChanged
        {
            private bool _isSelected = true;

            public string Name { get; set; }
            public string Hint { get; set; }

            public bool IsSelected
            {
                get => _isSelected;
                set
                {
                    if (_isSelected == value) return;
                    _isSelected = value;
                    PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(nameof(IsSelected)));
                }
            }

            public event PropertyChangedEventHandler PropertyChanged;
        }

        private readonly ObservableCollection<SheetChoice> _items = new ObservableCollection<SheetChoice>();

        public SheetPickerDialog(string filePath, IList<SheetInfo> sheets, bool defaultAllText)
        {
            InitializeComponent();
            FileInfoText.Text = Path.GetFileName(filePath) + " · 共 " + sheets.Count + " 个工作表";
            AllTextCheck.IsChecked = defaultAllText;

            foreach (var s in sheets)
            {
                _items.Add(new SheetChoice
                {
                    Name = s.Name,
                    Hint = s.EstimatedRows > 0 ? $"约 {s.EstimatedRows:N0} 行" : string.Empty,
                    IsSelected = true
                });
            }

            SheetListBox.ItemsSource = _items;
            UpdateCount();
        }

        public List<string> SelectedSheets => _items.Where(x => x.IsSelected).Select(x => x.Name).ToList();
        public bool AllText => AllTextCheck.IsChecked == true;

        private void SelectAll_Click(object sender, RoutedEventArgs e)
        {
            foreach (var item in _items) item.IsSelected = true;
            UpdateCount();
        }

        private void SelectNone_Click(object sender, RoutedEventArgs e)
        {
            foreach (var item in _items) item.IsSelected = false;
            UpdateCount();
        }

        private void SheetCheck_Click(object sender, RoutedEventArgs e) => UpdateCount();

        private void UpdateCount()
        {
            int count = _items.Count(x => x.IsSelected);
            SelectedCountText.Text = $"已选 {count} / {_items.Count}";
        }

        private void Ok_Click(object sender, RoutedEventArgs e)
        {
            if (SelectedSheets.Count == 0)
            {
                MessageBox.Show(this, "请至少勾选一个工作表。", "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }
            DialogResult = true;
        }
    }
}
