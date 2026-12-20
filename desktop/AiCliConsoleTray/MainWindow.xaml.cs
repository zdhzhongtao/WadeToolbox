using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Drawing;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Forms;
using System.Windows.Threading;
using AiCliConsoleTray.Core;
using Application = System.Windows.Application;
using Button = System.Windows.Controls.Button;
using ContextMenuStrip = System.Windows.Forms.ContextMenuStrip;
using Icon = System.Drawing.Icon;
using MessageBox = System.Windows.MessageBox;
using MouseButtons = System.Windows.Forms.MouseButtons;
using NotifyIcon = System.Windows.Forms.NotifyIcon;
using ToolStripSeparator = System.Windows.Forms.ToolStripSeparator;

namespace AiCliConsoleTray
{
    public sealed class ToolSection : INotifyPropertyChanged
    {
        private string _currentModel = "";
        private string _statusHint = "";
        private string _warningText = "";
        private PresetInfo _selectedPreset;
        private bool _isBusy;

        public string Tool { get; set; } = "";

        public string CurrentModel
        {
            get => _currentModel;
            set { if (_currentModel != value) { _currentModel = value; OnPropertyChanged(nameof(CurrentModel)); } }
        }

        public string StatusHint
        {
            get => _statusHint;
            set { if (_statusHint != value) { _statusHint = value; OnPropertyChanged(nameof(StatusHint)); } }
        }

        public string WarningText
        {
            get => _warningText;
            set { if (_warningText != value) { _warningText = value; OnPropertyChanged(nameof(WarningText)); } }
        }

        public bool IsBusy
        {
            get => _isBusy;
            set { if (_isBusy != value) { _isBusy = value; OnPropertyChanged(nameof(IsBusy)); } }
        }

        public ObservableCollection<PresetInfo> Presets { get; } = new ObservableCollection<PresetInfo>();

        public PresetInfo SelectedPreset
        {
            get => _selectedPreset;
            set { if (!Equals(_selectedPreset, value)) { _selectedPreset = value; OnPropertyChanged(nameof(SelectedPreset)); } }
        }

        public event PropertyChangedEventHandler PropertyChanged;
        private void OnPropertyChanged(string name) => PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(name));
    }

    public partial class MainWindow : Window
    {
        private ICliRunner _runner;
        private readonly ObservableCollection<ToolSection> _sections = new ObservableCollection<ToolSection>();
        private NotifyIcon _tray;
        private ContextMenuStrip _trayMenu;
        private Icon _trayIconOwned;
        private DispatcherTimer _refreshTimer;
        private bool _allowExit;
        private bool _refreshing;
        private bool _refreshPending;
        private bool _switching;
        private string _lastBalloonSignature = "";
        private string _lastBalloonDate = "";

        public MainWindow()
        {
            InitializeComponent();
            _runner = new ProcessCliRunner(App.Settings.AicliCommandPath);
            ToolsList.ItemsSource = _sections;
            InitTray();
            Loaded += async (sender, args) => await RefreshAsync(true);
            _refreshTimer = new DispatcherTimer { Interval = TimeSpan.FromMinutes(30) };
            _refreshTimer.Tick += async (sender, args) => await RefreshAsync(true);
            _refreshTimer.Start();
        }

        private void InitTray()
        {
            _tray = new NotifyIcon();
            try
            {
                string exe = Environment.ProcessPath;
                Icon extracted = !string.IsNullOrWhiteSpace(exe) && System.IO.File.Exists(exe)
                    ? System.Drawing.Icon.ExtractAssociatedIcon(exe)
                    : null;
                _trayIconOwned = extracted ?? SystemIcons.Application;
                _tray.Icon = _trayIconOwned;
            }
            catch (Exception)
            {
                _tray.Icon = SystemIcons.Application;
            }
            _tray.Text = "AI CLI 快切面板";
            _trayMenu = new ContextMenuStrip();
            _trayMenu.Items.Add("显示/隐藏面板", null, (sender, args) => ToggleWindow());
            _trayMenu.Items.Add("立即刷新", null, async (sender, args) => await RefreshAsync(true));
            _trayMenu.Items.Add(new ToolStripSeparator());
            _trayMenu.Items.Add("退出", null, (sender, args) => ExitApp());
            _tray.ContextMenuStrip = _trayMenu;
            _tray.MouseClick += (sender, args) =>
            {
                if (args.Button == MouseButtons.Left)
                {
                    ToggleWindow();
                }
            };
            _tray.Visible = true;
        }

        private void ToggleWindow()
        {
            if (IsVisible && WindowState != WindowState.Minimized)
            {
                Hide();
                return;
            }
            Show();
            WindowState = WindowState.Normal;
            Activate();
        }

        private void ExitApp()
        {
            _refreshTimer?.Stop();
            CleanupTray();
            _allowExit = true;
            Dispatcher.Invoke(() =>
            {
                Close();
                Application.Current.Shutdown();
            });
        }

        private void CleanupTray()
        {
            try
            {
                if (_tray != null)
                {
                    _tray.Visible = false;
                    _tray.Dispose();
                    _tray = null;
                }
            }
            catch (Exception) { }
            try
            {
                _trayMenu?.Dispose();
                _trayMenu = null;
            }
            catch (Exception) { }
            try
            {
                if (_trayIconOwned != null && !ReferenceEquals(_trayIconOwned, SystemIcons.Application))
                    _trayIconOwned.Dispose();
            }
            catch (Exception) { }
            _trayIconOwned = null;
        }

        private async Task RefreshAsync(bool showBalloon)
        {
            if (_refreshing)
            {
                // 正在刷新时记录待刷新标记：当前刷新结束后补一次，保证切换后数据一定最新
                _refreshPending = true;
                return;
            }
            _refreshing = true;
            _refreshPending = false;
            StatusText.Text = "正在读取 aicli 状态…";
            try
            {
                // 三个 CLI 调用并行执行，缩短刷新耗时
                Task<CliResult> statusTask = Task.Run(() => _runner.Run(TrayCommandPlanner.StatusArguments()));
                Task<CliResult> presetsTask = Task.Run(() => _runner.Run(TrayCommandPlanner.ProvidersArguments()));
                Task<CliResult> credsTask = Task.Run(() => _runner.Run(TrayCommandPlanner.CredentialsArguments(App.Settings.WarningDays)));
                await Task.WhenAll(statusTask, presetsTask, credsTask);
                CliResult status = statusTask.Result;
                CliResult presets = presetsTask.Result;
                CliResult creds = credsTask.Result;

                // CLI 在存在护栏告警/校验告警时仍会输出完整 JSON（退出码非 0）：优先尝试解析 stdout
                List<ToolStatusInfo> statuses = ParseOrEmpty(() => CliDataParser.ParseStatuses(status.StandardOutput), status, "status");
                List<PresetInfo> catalog = ParseOrEmpty(() => CliDataParser.ParsePresets(presets.StandardOutput), presets, "providers");
                List<CredAlertInfo> alerts = creds.Ok
                    ? ParseOrEmpty(() => CliDataParser.ParseCredAlerts(creds.StandardOutput), creds, "creds-health")
                    : new List<CredAlertInfo>();

                UpdateSections(statuses, catalog);
                CredsList.ItemsSource = alerts;
                CredsBanner.Visibility = alerts.Count > 0 ? Visibility.Visible : Visibility.Collapsed;

                var issues = new List<string>();
                if (statuses.Count == 0 && !status.Ok)
                    issues.Add("status: " + DescribeFailure(status, "status"));
                if (catalog.Count == 0 && !presets.Ok)
                    issues.Add("providers: " + DescribeFailure(presets, "providers"));
                if (!creds.Ok)
                    issues.Add("creds-health: " + DescribeFailure(creds, "creds-health"));
                StatusText.Text = issues.Count == 0
                    ? "最近刷新: " + DateTime.Now.ToString("HH:mm:ss") + "（凭据提醒 " + alerts.Count + " 项）"
                    : "部分读取失败: " + string.Join("；", issues);
                if (issues.Count > 0)
                {
                    TrayLog.Write("ERROR", string.Join("；", issues));
                }
                if (showBalloon && alerts.Count > 0 && _tray != null && ShouldShowBalloon(alerts))
                {
                    _tray.ShowBalloonTip(8000, "AI CLI 凭据到期提醒", TrayCommandPlanner.BuildBalloonText(alerts), ToolTipIcon.Warning);
                }
            }
            catch (Exception ex)
            {
                StatusText.Text = "刷新失败: " + ex.Message;
                TrayLog.Write("ERROR", "刷新失败: " + ex);
            }
            finally
            {
                _refreshing = false;
                if (_refreshPending)
                {
                    _refreshPending = false;
                    _ = Dispatcher.BeginInvoke(new Action(async () => await RefreshAsync(false)));
                }
            }
        }

        private bool ShouldShowBalloon(List<CredAlertInfo> alerts)
        {
            string today = DateTime.Today.ToString("yyyy-MM-dd");
            string signature = string.Join("|", alerts.Select(a => a.Id + ":" + a.Status + ":" + a.ExpiresOn));
            if (today == _lastBalloonDate && signature == _lastBalloonSignature)
                return false;
            _lastBalloonDate = today;
            _lastBalloonSignature = signature;
            return true;
        }

        private static string DescribeFailure(CliResult result, string command)
        {
            string jsonError = CliDataParser.TryExtractErrorMessage(result.StandardOutput);
            if (!string.IsNullOrEmpty(jsonError)) return jsonError;
            string firstErr = FirstLine(result.StandardError);
            if (!string.IsNullOrEmpty(firstErr) && firstErr != "无输出") return firstErr;
            string firstOut = FirstLine(result.StandardOutput);
            if (!string.IsNullOrEmpty(firstOut) && firstOut != "无输出") return firstOut;
            return result.ExitCode == 0 ? "无数据" : "退出码 " + result.ExitCode;
        }

        private static List<T> ParseOrEmpty<T>(Func<List<T>> parse, CliResult result, string command)
        {
            try
            {
                List<T> parsed = parse();
                return parsed ?? new List<T>();
            }
            catch (CliDataException ex)
            {
                TrayLog.Write("ERROR", ex.Message);
                return new List<T>();
            }
        }

        private static string FirstLine(string text)
        {
            if (string.IsNullOrWhiteSpace(text))
            {
                return "无输出";
            }
            string line = text.Split('\n')[0].Trim();
            return line.Length > 120 ? line.Substring(0, 120) : line;
        }

        private void UpdateSections(List<ToolStatusInfo> statuses, List<PresetInfo> catalog)
        {
            foreach (string tool in TrayCommandPlanner.Tools)
            {
                ToolSection section = _sections.FirstOrDefault(s => s.Tool == tool);
                if (section == null)
                {
                    section = new ToolSection { Tool = tool };
                    _sections.Add(section);
                }
                ToolStatusInfo current = statuses.FirstOrDefault(s => s.Tool == tool);
                section.CurrentModel = current == null ? "未配置" : current.DisplayModel;
                section.StatusHint = current == null ? "" : current.StatusHint;
                section.WarningText = current != null && current.HasGuardrailWarning
                    ? "⚠ 护栏告警：" + string.Join("；", current.GuardrailErrors)
                    : "";

                List<PresetInfo> toolPresets = catalog.Where(p => p.Tool == tool).ToList();
                string previous = section.SelectedPreset?.Name;
                // 原地更新预设集合，避免 Clear 导致 ComboBox 选中项被清空
                section.Presets.Clear();
                foreach (PresetInfo preset in toolPresets)
                {
                    section.Presets.Add(preset);
                }
                section.SelectedPreset = toolPresets.FirstOrDefault(p => p.Name == previous)
                    ?? toolPresets.FirstOrDefault();
            }
        }

        private async void SwitchBtn_Click(object sender, RoutedEventArgs e)
        {
            var section = (sender as Button)?.Tag as ToolSection;
            if (section?.SelectedPreset == null)
            {
                StatusText.Text = "请先选择预设。";
                return;
            }
            if (_switching)
            {
                StatusText.Text = "已有切换操作正在执行，请稍候…";
                return;
            }
            IReadOnlyList<string> args;
            try
            {
                args = TrayCommandPlanner.BuildSwitchArguments(section.Tool, section.SelectedPreset.Name);
            }
            catch (ArgumentException ex)
            {
                StatusText.Text = ex.Message;
                return;
            }

            _switching = true;
            section.IsBusy = true;
            StatusText.Text = "正在切换 " + section.Tool + " → " + section.SelectedPreset.Name + "…";
            try
            {
                CliResult result = await Task.Run(() => _runner.Run(args));
                bool ok;
                string message;
                try
                {
                    ok = CliDataParser.ParseSwitchSuccess(result.StandardOutput, out message);
                }
                catch (CliDataException ex)
                {
                    ok = false;
                    message = CliDataParser.TryExtractErrorMessage(result.StandardOutput);
                    if (string.IsNullOrEmpty(message))
                    {
                        string stderr = FirstLine(result.StandardError);
                        message = !string.IsNullOrEmpty(stderr) && stderr != "无输出" ? stderr : ex.Message;
                    }
                }
                if (!ok && string.IsNullOrEmpty(message))
                    message = DescribeFailure(result, "use");
                StatusText.Text = ok
                    ? "已切换 " + section.Tool + " → " + section.SelectedPreset.Name + "。"
                    : "切换失败: " + (string.IsNullOrEmpty(message) ? "未知原因" : message);
                TrayLog.Write(ok ? "INFO" : "ERROR", StatusText.Text);
                if (ok)
                {
                    await RefreshAsync(false);
                }
            }
            catch (Exception ex)
            {
                StatusText.Text = "切换失败: " + ex.Message;
                TrayLog.Write("ERROR", "切换失败: " + ex);
            }
            finally
            {
                _switching = false;
                section.IsBusy = false;
            }
        }

        private void RefreshBtn_Click(object sender, RoutedEventArgs e)
        {
            _ = RefreshAsync(true);
        }

        private void ThemeBtn_Click(object sender, RoutedEventArgs e)
        {
            App.Settings.DarkTheme = !App.Settings.DarkTheme;
            App.ApplyTheme(App.Settings.DarkTheme);
            App.SaveSettings();
        }

        private void SettingsBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new SettingsWindow { Owner = this };
            if (dlg.ShowDialog() == true)
            {
                // 设置变更后重建 runner 并立即刷新
                _ = ReloadSettingsAsync();
            }
        }

        private async Task ReloadSettingsAsync()
        {
            _runner = new ProcessCliRunner(App.Settings.AicliCommandPath);
            await RefreshAsync(false);
        }

        private void HideBtn_Click(object sender, RoutedEventArgs e)
        {
            Hide();
        }

        protected override void OnClosing(CancelEventArgs e)
        {
            if (!_allowExit)
            {
                e.Cancel = true;
                Hide();
                return;
            }
            base.OnClosing(e);
        }

        protected override void OnClosed(EventArgs e)
        {
            _refreshTimer?.Stop();
            CleanupTray();
            base.OnClosed(e);
        }
    }
}
