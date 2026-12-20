using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using AiCliConsoleTray.Core;

namespace AiCliConsoleTray
{
    public partial class App : Application
    {
        public static TraySettings Settings { get; private set; } = new TraySettings();

        private const string InstanceMutexName = @"Local\WadeToolbox-AiCliConsoleTray";
        private Mutex _instanceMutex;

        [DllImport("user32.dll")]
        private static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        private static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

        protected override void OnStartup(StartupEventArgs e)
        {
            // 单实例保护：避免多个托盘图标、重复气泡与并发写 CLI 配置
            bool createdNew;
            _instanceMutex = new Mutex(true, InstanceMutexName, out createdNew);
            if (!createdNew)
            {
                _instanceMutex.Dispose();
                _instanceMutex = null;
                ActivateExistingInstance();
                Shutdown(0);
                return;
            }

            Settings = SettingsStore.Load();
            ApplyTheme(Settings.DarkTheme);
            ShutdownMode = ShutdownMode.OnExplicitShutdown;
            DispatcherUnhandledException += (sender, args) =>
            {
                TrayLog.Write("ERROR", "未捕获的界面异常: " + args.Exception);
                args.Handled = true;
            };
            base.OnStartup(e);
            try
            {
                Directory.CreateDirectory(SettingsStore.DataDir);
            }
            catch (Exception ex)
            {
                TrayLog.Write("ERROR", "无法创建数据目录: " + ex.Message);
            }

            try
            {
                var window = new MainWindow();
                MainWindow = window;
                window.Show();
            }
            catch (Exception ex)
            {
                // 启动失败（例如 XAML 资源缺失）必须记录并退出，不能留下无窗口无托盘的僵尸进程
                TrayLog.Write("ERROR", "启动主窗口失败: " + ex);
                MessageBox.Show("AI CLI 快切面板启动失败：\n" + ex.Message, "启动失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                Shutdown(1);
            }
        }

        public static void ApplyTheme(bool dark)
        {
            if (Current == null || Current.Resources.MergedDictionaries.Count == 0)
            {
                return;
            }
            try
            {
                var dict = new ResourceDictionary
                {
                    Source = new Uri(
                        dark
                            ? "pack://application:,,,/AiCliConsoleTray;component/Styles.Dark.xaml"
                            : "pack://application:,,,/AiCliConsoleTray;component/Styles.Light.xaml",
                        UriKind.Absolute),
                };
                Current.Resources.MergedDictionaries[0] = dict;
            }
            catch (Exception ex)
            {
                TrayLog.Write("ERROR", "切换主题失败: " + ex.Message);
            }
        }

        public static bool SaveSettings()
        {
            try
            {
                SettingsStore.Save(Settings);
                return true;
            }
            catch (Exception ex)
            {
                TrayLog.Write("ERROR", "保存设置失败: " + ex.Message);
                return false;
            }
        }

        private static void ActivateExistingInstance()
        {
            try
            {
                string name = Process.GetCurrentProcess().ProcessName;
                foreach (Process p in Process.GetProcessesByName(name))
                {
                    if (p.Id == Process.GetCurrentProcess().Id) continue;
                    if (p.MainWindowHandle != IntPtr.Zero)
                    {
                        ShowWindow(p.MainWindowHandle, 9);
                        SetForegroundWindow(p.MainWindowHandle);
                        break;
                    }
                }
            }
            catch { }
        }

        protected override void OnExit(ExitEventArgs e)
        {
            if (_instanceMutex != null)
            {
                try { _instanceMutex.ReleaseMutex(); } catch { }
                _instanceMutex.Dispose();
                _instanceMutex = null;
            }
            base.OnExit(e);
        }
    }
}
