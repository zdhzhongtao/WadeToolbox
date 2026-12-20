using System;
using System.IO;

namespace DocForge
{
    public static class Program
    {
        /// <summary>
        /// 图形界面入口（WinExe）。命令行子命令由独立控制台入口 DocForge.Cli.exe 提供
        /// （见 README），带无法识别的参数时给出明确提示而不是静默打开空窗口。
        /// </summary>
        [STAThread]
        public static int Main(string[] args)
        {
            string initialPath = (args != null && args.Length == 1 && (File.Exists(args[0]) || Directory.Exists(args[0])))
                ? args[0]
                : null;

            if (args != null && args.Length > 0 && initialPath == null)
            {
                try
                {
                    System.Windows.MessageBox.Show(
                        "DocForge.exe 是图形界面入口。\n命令行子命令（scan / sanitize / build / pack / pdf）请使用同目录的 DocForge.Cli.exe，例如：\n\n  DocForge.Cli.exe scan .\\report.md --json",
                        "DocForge",
                        System.Windows.MessageBoxButton.OK,
                        System.Windows.MessageBoxImage.Information);
                }
                catch { }
                return 0;
            }

            var app = new App(initialPath);
            app.InitializeComponent();
            return app.Run();
        }
    }
}
