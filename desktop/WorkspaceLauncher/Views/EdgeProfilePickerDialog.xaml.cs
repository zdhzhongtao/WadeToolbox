using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Input;
using WorkspaceLauncher.Core;

namespace WorkspaceLauncher.Views
{
    public partial class EdgeProfilePickerDialog : Window
    {
        public string SelectedProfileDirectory { get; private set; } = string.Empty;

        public EdgeProfilePickerDialog(string userDataDir = null)
        {
            InitializeComponent();
            IReadOnlyList<EdgeProfileInfo> profiles = EdgeProfileCatalog.ReadProfiles(userDataDir, out string warning);
            ProfilesList.ItemsSource = profiles;
            if (profiles.Count > 0) ProfilesList.SelectedIndex = 0;
            WarningText.Text = string.IsNullOrWhiteSpace(warning) ? string.Empty : warning;
        }

        private void ProfilesList_MouseDoubleClick(object sender, MouseButtonEventArgs e) => AcceptSelection();

        private void OkBtn_Click(object sender, RoutedEventArgs e) => AcceptSelection();

        private void AcceptSelection()
        {
            if (ProfilesList.SelectedItem is EdgeProfileInfo info)
            {
                SelectedProfileDirectory = info.DirectoryName;
                DialogResult = true;
                return;
            }
            MessageBox.Show(this, "请先在列表中选择一个 Profile。", "提示",
                MessageBoxButton.OK, MessageBoxImage.Information);
        }
    }
}
