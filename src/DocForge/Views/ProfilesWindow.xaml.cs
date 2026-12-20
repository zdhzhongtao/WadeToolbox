using System;
using System.Diagnostics;
using System.Text.Json;
using System.Windows;
using DocForge.Core.Config;

namespace DocForge.Views
{
    public partial class ProfilesWindow : Window
    {
        public ProfilesWindow(CustomRulesConfig current)
        {
            InitializeComponent();
            FilePathText.Text = ProfileStore.PathIn(DocForgePaths.AppDataDir);
            JsonEditor.Text = JsonSerializer.Serialize(
                current ?? new CustomRulesConfig(),
                DocForgeJsonContext.Default.CustomRulesConfig);
        }

        public CustomRulesConfig SavedConfig { get; private set; }

        private void SaveBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                var parsed = JsonSerializer.Deserialize(
                    JsonEditor.Text,
                    DocForgeJsonContext.Default.CustomRulesConfig);
                if (parsed == null)
                    throw new InvalidOperationException("JSON 内容不能为空。");

                ProfileStore.Save(DocForgePaths.AppDataDir, parsed);
                SavedConfig = ProfileStore.Load(DocForgePaths.AppDataDir);
                DialogResult = true;
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "保存失败，请检查 JSON 格式：\n" + ex.Message, "格式错误",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void OpenFolderBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                Process.Start(new ProcessStartInfo("explorer.exe", DocForgePaths.AppDataDir) { UseShellExecute = true });
            }
            catch { }
        }
    }
}
