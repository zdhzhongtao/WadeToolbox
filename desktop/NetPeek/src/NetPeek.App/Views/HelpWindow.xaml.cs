using System.Windows;
using NetPeek.App.Themes;

namespace NetPeek.App.Views;

public partial class HelpWindow : Window
{
    public HelpWindow(bool isDarkTheme = false)
    {
        InitializeComponent();
        SourceInitialized += (_, _) => WindowThemeHelper.ApplyTitleBarTheme(this, isDarkTheme);
    }

    private void Close_Click(object sender, RoutedEventArgs e) => Close();
}
