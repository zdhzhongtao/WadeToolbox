using System.Windows;
using System.Windows.Input;

namespace WorkspaceLauncher.Views
{
    public partial class ProdConfirmDialog : Window
    {
        public ProdConfirmDialog(string projectName, string entryLabel, string fullUrl, string profileDirectory)
        {
            InitializeComponent();

            ProjectNameText.Text = projectName ?? string.Empty;
            EntryLabelText.Text = entryLabel ?? string.Empty;
            FullUrlBox.Text = fullUrl ?? string.Empty;

            BrowserInfoText.Text = string.IsNullOrWhiteSpace(profileDirectory)
                ? "系统默认浏览器（未配置 Edge Profile）"
                : $"Microsoft Edge（--profile-directory={profileDirectory}）";
        }

        private void Window_Loaded(object sender, RoutedEventArgs e)
        {
            CancelButton.Focus();
            Keyboard.Focus(CancelButton);
        }

        private void CancelButton_Click(object sender, RoutedEventArgs e)
        {
            DialogResult = false;
        }

        private void ConfirmButton_Click(object sender, RoutedEventArgs e)
        {
            DialogResult = true;
        }
    }
}
