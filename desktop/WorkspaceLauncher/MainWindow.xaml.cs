using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using Microsoft.Win32;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;
using WorkspaceLauncher.Views;

namespace WorkspaceLauncher
{
    public partial class MainWindow : Window
    {
        private const int WmHotkey = 0x0312;
        private const int HotkeyIdShowWindow = 0x5A41;
        private const uint ModAlt = 0x0001;
        private const uint ModNoRepeat = 0x4000;
        private const uint VkSpace = 0x20;

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        private WorkspaceConfig _config = new WorkspaceConfig();
        private UsageData _usage = new UsageData();
        private ProjectConfig _selectedProject;
        private bool _isLaunching;
        private bool _suppressSelectionChange;
        private string _highlightedProjectId;
        private string _highlightedEntryKey;

        private readonly Dictionary<string, ActionRowWidgets> _actionRowMap =
            new Dictionary<string, ActionRowWidgets>(StringComparer.OrdinalIgnoreCase);

        private System.Windows.Forms.NotifyIcon _trayIcon;
        private HwndSource _hwndSource;
        private bool _hotkeyRegistered;
        private bool _allowExit;
        private bool _trayHintShown;
        private bool _probing;
        private readonly List<Button> _sceneButtons = new List<Button>();

        public MainWindow()
        {
            InitializeComponent();
            UpdateThemeButtonLabel();
            DataDirLinkBtn.Content = "数据目录：" + App.DataDir;

            SourceInitialized += MainWindow_SourceInitialized;
            Loaded += (s, e) => ApplyTrayAndHotkey();
            Closing += MainWindow_Closing;
            Closed += MainWindow_Closed;

            LoadAllFromDisk();
        }

        private void LoadAllFromDisk(string preferredProjectId = null)
        {
            _usage = App.UsageStore.LoadUsage();
            ConfigLoadResult loaded = App.ConfigStore.Load();

            if (loaded.Status == ConfigLoadStatus.Loaded)
            {
                _config = loaded.Config ?? new WorkspaceConfig();
                ConfigAlertBanner.Visibility = Visibility.Collapsed;
                if (loaded.Validation.HasErrors)
                {
                    ConfigAlertBanner.Visibility = Visibility.Visible;
                    ConfigAlertText.Text = "配置存在校验错误（请编辑修复或从备份恢复）：\n"
                        + string.Join("；", loaded.Validation.Errors.Take(3).Select(e => e.ToString()));
                }
                else
                {
                    SetStatus($"已加载 {_config.Projects.Count} 个项目。");
                }
            }
            else if (loaded.Status == ConfigLoadStatus.NotFound)
            {
                _config = new WorkspaceConfig();
                ConfigAlertBanner.Visibility = Visibility.Collapsed;
                SetStatus("首次启动：尚未创建 projects.json，请新建项目或导入示例配置。");
            }
            else
            {
                _config = new WorkspaceConfig();
                ConfigAlertBanner.Visibility = Visibility.Visible;
                ConfigAlertText.Text = loaded.Message;
                SetStatus("配置文件异常，已保留原文件未改动。");
            }

            string selectId = preferredProjectId
                ?? _selectedProject?.Id
                ?? App.Settings.LastSelectedProjectId;

            RefreshProjectList(selectId);
        }

        private void RefreshProjectList(string selectProjectId = null)
        {
            string keyword = (SearchBox.Text ?? string.Empty).Trim();
            SearchPlaceholder.Visibility = keyword.Length == 0 ? Visibility.Visible : Visibility.Collapsed;

            IReadOnlyList<ProjectConfig> sorted = App.UsageStore.SortProjects(
                (_config.Projects ?? new List<ProjectConfig>()).Where(p => p != null).ToList(),
                _usage,
                App.Settings.SortByRecent);

            List<ProjectConfig> filtered = sorted
                .Where(p => MatchesSearch(p, keyword))
                .ToList();

            var rows = filtered.Select(p =>
            {
                ProjectUsageRecord rec = App.UsageStore.GetRecord(_usage, p.Id);
                string recentText = rec?.LastLaunchedAt != null
                    ? $"{rec.LastLaunchedAt.Value.ToLocalTime():MM-dd HH:mm} · {rec.LaunchCount}次"
                    : "未启动";
                int testCount = p.TestUrls?.Count ?? 0;
                int prodCount = p.ProdUrls?.Count ?? 0;
                return new ProjectListItemVm
                {
                    Project = p,
                    Name = p.Name,
                    Group = p.Group ?? string.Empty,
                    GroupVisibility = string.IsNullOrWhiteSpace(p.Group) ? Visibility.Collapsed : Visibility.Visible,
                    PinGlyph = p.Pinned ? "★" : string.Empty,
                    DisabledText = p.Disabled ? "已停用" : string.Empty,
                    TextOpacity = p.Disabled ? 0.55 : 1.0,
                    SubText = $"测{testCount} / 产{prodCount} · {recentText}"
                };
            }).ToList();

            _suppressSelectionChange = true;
            ProjectsList.ItemsSource = rows;

            bool hasAnyProjects = (_config.Projects?.Count ?? 0) > 0;
            NoSearchMatchText.Visibility = hasAnyProjects && rows.Count == 0 ? Visibility.Visible : Visibility.Collapsed;

            ProjectListItemVm target = null;
            if (!string.IsNullOrWhiteSpace(selectProjectId))
                target = rows.FirstOrDefault(r => string.Equals(r.Project.Id, selectProjectId, StringComparison.OrdinalIgnoreCase));
            if (target == null && rows.Count > 0)
                target = rows[0];

            ProjectsList.SelectedItem = target;
            _suppressSelectionChange = false;

            if (!hasAnyProjects)
            {
                _selectedProject = null;
                EmptyStatePanel.Visibility = Visibility.Visible;
                ProjectDetailPanel.Visibility = Visibility.Collapsed;
            }
            else if (target != null)
            {
                EmptyStatePanel.Visibility = Visibility.Collapsed;
                SelectProject(target.Project);
            }
            else
            {
                _selectedProject = null;
                EmptyStatePanel.Visibility = Visibility.Collapsed;
                ProjectDetailPanel.Visibility = Visibility.Collapsed;
            }
        }

        private static bool MatchesSearch(ProjectConfig p, string keyword)
        {
            if (p == null) return false;
            if (string.IsNullOrEmpty(keyword)) return true;
            if (ContainsIgnoreCase(p.Name, keyword)) return true;
            if (ContainsIgnoreCase(p.Id, keyword)) return true;
            if (ContainsIgnoreCase(p.Group, keyword)) return true;
            if (ContainsIgnoreCase(p.VpnHint, keyword)) return true;
            if (ContainsIgnoreCase(p.WorkIndexProject, keyword)) return true;
            if (p.Aliases != null && p.Aliases.Any(a => ContainsIgnoreCase(a, keyword))) return true;
            return false;
        }

        private static bool ContainsIgnoreCase(string source, string term) =>
            !string.IsNullOrEmpty(source) && source.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0;

        private void SelectProject(ProjectConfig project)
        {
            _selectedProject = project;
            if (project == null)
            {
                ProjectDetailPanel.Visibility = Visibility.Collapsed;
                return;
            }

            if (!string.Equals(App.Settings.LastSelectedProjectId, project.Id, StringComparison.OrdinalIgnoreCase))
            {
                App.Settings.LastSelectedProjectId = project.Id;
                App.SaveSettings();
            }

            ProjectDetailPanel.Visibility = Visibility.Visible;
            BatchSummaryBanner.Visibility = Visibility.Collapsed;
            ConnectivityBanner.Visibility = Visibility.Collapsed;
            _actionRowMap.Clear();

            DetailNameText.Text = project.Name;
            if (string.IsNullOrWhiteSpace(project.Group))
            {
                DetailGroupBadge.Visibility = Visibility.Collapsed;
            }
            else
            {
                DetailGroupBadge.Visibility = Visibility.Visible;
                DetailGroupText.Text = project.Group;
            }

            DetailDisabledBadge.Visibility = project.Disabled ? Visibility.Visible : Visibility.Collapsed;
            PinToggleBtn.Content = project.Pinned ? "取消置顶" : "置顶";
            DisableToggleBtn.Content = project.Disabled ? "启用" : "停用";

            string profile = project.Browser?.ProfileDirectory?.Trim() ?? string.Empty;
            if (string.IsNullOrEmpty(profile))
            {
                DetailProfileText.Text = "未配置 Profile · 系统默认浏览器";
                DetailProfileText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
            }
            else
            {
                DetailProfileText.Text = $"Edge Profile: {profile}";
                DetailProfileText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
            }

            ProjectUsageRecord rec = App.UsageStore.GetRecord(_usage, project.Id);
            DetailUsageText.Text = rec?.LastLaunchedAt != null
                ? $"最近启动：{rec.LastLaunchedAt.Value.ToLocalTime():yyyy-MM-dd HH:mm}（累计 {rec.LaunchCount} 次）"
                : "尚未启动过";

            var metaParts = new List<string> { $"ID：{project.Id}" };
            if (project.Aliases != null && project.Aliases.Count > 0)
                metaParts.Add("别名：" + string.Join(" / ", project.Aliases));
            DetailMetaText.Text = string.Join("　·　", metaParts);

            if (!string.IsNullOrWhiteSpace(project.VpnHint))
            {
                DetailVpnBadge.Visibility = Visibility.Visible;
                DetailVpnText.Text = "VPN：" + project.VpnHint;
            }
            else
            {
                DetailVpnBadge.Visibility = Visibility.Collapsed;
            }

            IReadOnlyList<LauncherAction> workActions = ActionPlanner.PlanWorkStart(project);
            string sceneCountText = project.Scenes != null && project.Scenes.Count > 0 ? $" · 场景 {project.Scenes.Count}" : string.Empty;
            WorkStartBtn.Content = $"一键开工（测试环境 · {workActions.Count} 项{sceneCountText}）";
            WorkStartBtn.IsEnabled = !project.Disabled && workActions.Count > 0 && !_isLaunching;

            bool hasCrRoot = !string.IsNullOrWhiteSpace(project.CrScaffold?.WorkRoot?.Trim());
            ScaffoldBtn.IsEnabled = !project.Disabled && hasCrRoot;
            ScaffoldBtn.ToolTip = hasCrRoot
                ? $"在 {project.CrScaffold.WorkRoot.Trim()} 下创建 CR / Issue / ProdCheck 目录与排查记录模板（不覆盖已有目录）"
                : "尚未配置 CR 脚手架根目录：请先编辑项目 → 扩展与场景，填写 crScaffold.workRoot";

            int probeTargets = ConnectivityProbe.ExtractTargets(project).Count;
            ProbeBtn.IsEnabled = !project.Disabled && probeTargets > 0 && !_probing;
            ProbeBtn.ToolTip = probeTargets > 0
                ? $"对 {probeTargets} 个测试主机做只读 DNS 解析 + TCP 建连探测"
                : "尚未配置有效的测试链接，无可探测主机";

            bool hasNoteDirTarget = ActionPlanner.HasConfiguredNote(project.Note)
                || (project.Folders != null && project.Folders.Count > 0);
            OpenNoteDirBtn.IsEnabled = hasNoteDirTarget;
            WorkIndexBtn.IsEnabled = !string.IsNullOrWhiteSpace(ToolboxIntegration.ResolveWorkIndexProjectName(project));
            EdgeIconFusionBtn.IsEnabled = !project.Disabled;

            RenderScenes(project);
            RenderActionSections(project);
        }

        private void RenderScenes(ProjectConfig project)
        {
            ScenesListPanel.Children.Clear();
            _sceneButtons.Clear();
            var scenes = project?.Scenes?.Where(s => s != null && !string.IsNullOrWhiteSpace(s.Name)).ToList()
                ?? new List<SceneConfig>();
            if (scenes.Count == 0)
            {
                ScenesCard.Visibility = Visibility.Collapsed;
                return;
            }

            ScenesCard.Visibility = Visibility.Visible;
            foreach (SceneConfig scene in scenes)
            {
                SceneConfig captured = scene;
                IReadOnlyList<LauncherAction> actions = ActionPlanner.PlanScene(project, scene);
                var btn = new Button
                {
                    Content = $"{scene.Name}（{actions.Count} 项）",
                    Style = (Style)FindResource("SmallButton"),
                    Margin = new Thickness(0, 0, 6, 6),
                    IsEnabled = !project.Disabled && actions.Count > 0 && !_isLaunching,
                    ToolTip = actions.Count > 0
                        ? "场景动作：" + string.Join(" → ", actions.Select(a => a.Label))
                        : "该场景没有可执行的非生产动作。"
                };
                btn.Click += async (s, e) => await ExecuteSceneAsync(captured);
                ScenesListPanel.Children.Add(btn);
                _sceneButtons.Add(btn);
            }
        }

        private async Task ExecuteSceneAsync(SceneConfig scene)
        {
            if (_selectedProject == null || scene == null || _isLaunching) return;
            IReadOnlyList<LauncherAction> actions = ActionPlanner.PlanScene(_selectedProject, scene);
            if (actions.Count == 0)
            {
                SetStatus($"场景「{scene.Name}」没有可执行的非生产动作。");
                return;
            }
            await ExecuteActionBatchAsync(_selectedProject, actions, $"场景「{scene.Name}」");
        }

        private void RenderActionSections(ProjectConfig project)
        {
            // 1. 测试链接
            TestUrlsListPanel.Children.Clear();
            var testUrls = project.TestUrls ?? new List<UrlEntry>();
            TestUrlsHeader.Text = $"测试环境链接（{testUrls.Count}）";
            if (testUrls.Count == 0)
            {
                TestUrlsListPanel.Children.Add(MakeEmptyRowText("暂无测试链接。"));
            }
            else
            {
                for (int i = 0; i < testUrls.Count; i++)
                {
                    UrlEntry entry = testUrls[i];
                    if (entry == null) continue;
                    LauncherAction action = ActionPlanner.PlanSingleUrl(project, entry, isProduction: false, fallbackId: $"test-{i + 1}");
                    bool isHighlight = IsHighlighted(project.Id, MakeHighlightKey(false, entry));
                    Border row = BuildActionRow(
                        action,
                        subtitle: entry.Url,
                        missingTag: null,
                        isMissing: false,
                        isProduction: false,
                        isHighlighted: isHighlight,
                        copyText: entry.Url);
                    TestUrlsListPanel.Children.Add(row);
                    if (isHighlight) ScrollToElement(row);
                }
            }

            // 2. 目录
            FoldersListPanel.Children.Clear();
            var folders = project.Folders ?? new List<FolderEntry>();
            FoldersHeader.Text = $"常用目录（{folders.Count}）";
            if (folders.Count == 0)
            {
                FoldersListPanel.Children.Add(MakeEmptyRowText("暂无目录。"));
            }
            else
            {
                for (int i = 0; i < folders.Count; i++)
                {
                    FolderEntry entry = folders[i];
                    if (entry == null) continue;
                    LauncherAction action = ActionPlanner.PlanSingleFolder(project, entry, fallbackId: $"folder-{i + 1}");
                    bool exists = Directory.Exists(entry.Path);
                    FoldersListPanel.Children.Add(BuildActionRow(
                        action,
                        subtitle: entry.Path,
                        missingTag: exists ? null : "目录不存在",
                        isMissing: !exists,
                        isProduction: false,
                        isHighlighted: false,
                        copyText: entry.Path));
                }
            }

            // 3. 笔记
            NoteListPanel.Children.Clear();
            if (!ActionPlanner.HasConfiguredNote(project.Note))
            {
                NoteListPanel.Children.Add(MakeEmptyRowText("未配置项目笔记。"));
            }
            else
            {
                LauncherAction action = ActionPlanner.PlanSingleNote(project, project.Note);
                bool isObsidian = action.Type == ActionType.ObsidianNote;
                bool exists = isObsidian || File.Exists(action.Target);
                string sub = isObsidian
                    ? $"Obsidian · 库：{project.Note.Vault} · {project.Note.Path}"
                    : project.Note.Path;
                NoteListPanel.Children.Add(BuildActionRow(
                    action,
                    subtitle: sub,
                    missingTag: exists ? null : "文件不存在",
                    isMissing: !exists,
                    isProduction: false,
                    isHighlighted: false,
                    copyText: isObsidian ? action.Target : project.Note.Path));
            }

            // 4. 工具
            ToolsListPanel.Children.Clear();
            var tools = project.Tools ?? new List<ToolEntry>();
            ToolsHeader.Text = $"本地工具（{tools.Count}）";
            if (tools.Count == 0)
            {
                ToolsListPanel.Children.Add(MakeEmptyRowText("暂无本地工具。"));
            }
            else
            {
                for (int i = 0; i < tools.Count; i++)
                {
                    ToolEntry entry = tools[i];
                    if (entry == null) continue;
                    LauncherAction action = ActionPlanner.PlanSingleTool(project, entry, fallbackId: $"tool-{i + 1}");
                    bool exists = File.Exists(entry.Exe);
                    string argPreview = entry.Args != null && entry.Args.Count > 0
                        ? "　参数：[" + string.Join(", ", entry.Args) + "]"
                        : string.Empty;
                    ToolsListPanel.Children.Add(BuildActionRow(
                        action,
                        subtitle: entry.Exe + argPreview,
                        missingTag: exists ? null : "程序不存在",
                        isMissing: !exists,
                        isProduction: false,
                        isHighlighted: false,
                        copyText: entry.Exe));
                }
            }

            // 5. 生产链接（独立红色隔离区）
            ProdUrlsListPanel.Children.Clear();
            var prodUrls = project.ProdUrls ?? new List<UrlEntry>();
            ProdUrlsHeader.Text = $"⚠ 生产环境链接（{prodUrls.Count}）";
            if (prodUrls.Count == 0)
            {
                ProdUrlsListPanel.Children.Add(MakeEmptyRowText("暂无生产链接。"));
            }
            else
            {
                for (int i = 0; i < prodUrls.Count; i++)
                {
                    UrlEntry entry = prodUrls[i];
                    if (entry == null) continue;
                    LauncherAction action = ActionPlanner.PlanSingleUrl(project, entry, isProduction: true, fallbackId: $"prod-{i + 1}");
                    bool isHighlight = IsHighlighted(project.Id, MakeHighlightKey(true, entry));
                    Border row = BuildActionRow(
                        action,
                        subtitle: entry.Url,
                        missingTag: null,
                        isMissing: false,
                        isProduction: true,
                        isHighlighted: isHighlight,
                        copyText: entry.Url);
                    ProdUrlsListPanel.Children.Add(row);
                    if (isHighlight) ScrollToElement(row);
                }
            }
        }

        private Border BuildActionRow(
            LauncherAction action,
            string subtitle,
            string missingTag,
            bool isMissing,
            bool isProduction,
            bool isHighlighted,
            string copyText)
        {
            var border = new Border
            {
                CornerRadius = new CornerRadius(7),
                BorderThickness = isHighlighted ? new Thickness(2) : new Thickness(1),
                Padding = new Thickness(10, 8, 10, 8),
                Margin = new Thickness(0, 0, 0, 6)
            };

            if (isHighlighted)
            {
                border.SetResourceReference(Border.BackgroundProperty, "ThemeHighlightBg");
                border.SetResourceReference(Border.BorderBrushProperty, "ThemeHighlightBorder");
            }
            else if (isProduction)
            {
                border.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
                border.SetResourceReference(Border.BorderBrushProperty, "ThemeDangerBorder");
            }
            else
            {
                border.SetResourceReference(Border.BackgroundProperty, "ThemeWindowBg");
                border.SetResourceReference(Border.BorderBrushProperty, "ThemeCardBorder");
            }

            var grid = new Grid();
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            var info = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 12, 0) };
            var titleLine = new WrapPanel { VerticalAlignment = VerticalAlignment.Center };

            var labelText = new TextBlock
            {
                Text = action.Label,
                FontWeight = FontWeightValue(),
                Opacity = isMissing ? 0.55 : 1.0,
                VerticalAlignment = VerticalAlignment.Center
            };
            if (isProduction)
                labelText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
            titleLine.Children.Add(labelText);

            if (isHighlighted)
            {
                var hitBadge = new Border
                {
                    CornerRadius = new CornerRadius(4),
                    Padding = new Thickness(5, 1, 5, 1),
                    Margin = new Thickness(7, 0, 0, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                hitBadge.SetResourceReference(Border.BackgroundProperty, "ThemeHighlightBorder");
                hitBadge.Child = new TextBlock { Text = "反查命中", FontSize = 11, Foreground = Brushes.White, FontWeight = FontWeights.SemiBold };
                titleLine.Children.Add(hitBadge);
            }

            if (!string.IsNullOrEmpty(missingTag))
            {
                var missBadge = new Border
                {
                    CornerRadius = new CornerRadius(4),
                    Padding = new Thickness(5, 1, 5, 1),
                    Margin = new Thickness(7, 0, 0, 0),
                    BorderThickness = new Thickness(1),
                    VerticalAlignment = VerticalAlignment.Center
                };
                missBadge.SetResourceReference(Border.BackgroundProperty, "ThemeDangerBg");
                missBadge.SetResourceReference(Border.BorderBrushProperty, "ThemeDangerBorder");
                var missText = new TextBlock { Text = missingTag, FontSize = 11 };
                missText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                missBadge.Child = missText;
                titleLine.Children.Add(missBadge);
            }

            info.Children.Add(titleLine);

            var subText = new TextBlock
            {
                Text = subtitle ?? string.Empty,
                FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                FontSize = 11.5,
                TextTrimming = TextTrimming.CharacterEllipsis,
                ToolTip = subtitle,
                Opacity = isMissing ? 0.5 : 0.85,
                Margin = new Thickness(0, 2, 0, 0)
            };
            subText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
            info.Children.Add(subText);

            var statusText = new TextBlock
            {
                FontSize = 11.5,
                Margin = new Thickness(0, 3, 0, 0),
                TextWrapping = TextWrapping.Wrap,
                Visibility = Visibility.Collapsed
            };
            info.Children.Add(statusText);

            Grid.SetColumn(info, 0);
            grid.Children.Add(info);

            var btnPanel = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            if (!string.IsNullOrWhiteSpace(copyText))
            {
                var copyBtn = new Button
                {
                    Content = "复制",
                    Style = (Style)FindResource("SmallButton"),
                    Margin = new Thickness(0, 0, 6, 0),
                    ToolTip = "复制到剪贴板"
                };
                copyBtn.Click += (s, e) =>
                {
                    try
                    {
                        Clipboard.SetText(copyText);
                        SetStatus("已复制：" + copyText);
                    }
                    catch (Exception ex)
                    {
                        SetStatus("复制失败：" + ex.Message);
                    }
                };
                btnPanel.Children.Add(copyBtn);
            }

            var openBtn = new Button
            {
                Content = isProduction ? "打开生产…" : "打开",
                Style = (Style)FindResource(isProduction ? "DangerOutlineButton" : "SmallButton"),
                MinWidth = isProduction ? 86 : 62
            };
            openBtn.Click += async (s, e) => await ExecuteSingleActionAsync(action);
            btnPanel.Children.Add(openBtn);

            Grid.SetColumn(btnPanel, 1);
            grid.Children.Add(btnPanel);

            border.Child = grid;

            string mapKey = ActionMapKey(action);
            _actionRowMap[mapKey] = new ActionRowWidgets
            {
                RowBorder = border,
                StatusText = statusText,
                OpenButton = openBtn,
                IsProduction = isProduction
            };

            return border;
        }

        private static FontWeight FontWeightValue() => FontWeights.SemiBold;

        private TextBlock MakeEmptyRowText(string text)
        {
            return new TextBlock
            {
                Text = text,
                Style = (Style)FindResource("MutedText"),
                Margin = new Thickness(2, 2, 0, 2)
            };
        }

        private static string ActionMapKey(LauncherAction action) =>
            $"{action.ProjectId}|{action.Type}:{action.EntryId}:{action.Target}";

        private static string MakeHighlightKey(bool isProd, UrlEntry entry) =>
            (isProd ? "prod:" : "test:") + (entry?.Url ?? string.Empty);

        private bool IsHighlighted(string projectId, string entryKey) =>
            !string.IsNullOrEmpty(_highlightedProjectId)
            && string.Equals(_highlightedProjectId, projectId, StringComparison.OrdinalIgnoreCase)
            && string.Equals(_highlightedEntryKey, entryKey, StringComparison.OrdinalIgnoreCase);

        private void ScrollToElement(FrameworkElement element)
        {
            Dispatcher.BeginInvoke(new Action(() =>
            {
                try { element.BringIntoView(); } catch { }
            }), System.Windows.Threading.DispatcherPriority.Loaded);
        }

        private ProcessLauncher CreateLauncher()
        {
            var edgeLocator = new WindowsEdgeLocator(overrideEdgePath: App.Settings.EdgeExecutablePath);
            return new ProcessLauncher(edgeLocator: edgeLocator, mdViewerPath: App.Settings.MdViewerExecutablePath);
        }

        private void SetRowStatus(LauncherAction action, ActionExecutionStatus status, string text, string detail = null)
        {
            if (action == null) return;
            if (!_actionRowMap.TryGetValue(ActionMapKey(action), out ActionRowWidgets w)) return;

            w.StatusText.Visibility = status == ActionExecutionStatus.Pending ? Visibility.Collapsed : Visibility.Visible;
            w.StatusText.Text = text ?? string.Empty;
            w.StatusText.ToolTip = string.IsNullOrWhiteSpace(detail) ? text : detail;

            switch (status)
            {
                case ActionExecutionStatus.Running:
                    w.StatusText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                    break;
                case ActionExecutionStatus.Succeeded:
                    w.StatusText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeSuccess");
                    break;
                case ActionExecutionStatus.Failed:
                    w.StatusText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                    break;
                default:
                    w.StatusText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                    break;
            }
        }

        private async Task ExecuteSingleActionAsync(LauncherAction action)
        {
            if (action == null || _selectedProject == null || _isLaunching) return;
            ProjectConfig ownerProject = _selectedProject;

            bool prodConfirmed = false;
            if (action.IsProduction || action.Type == ActionType.ProdUrl)
            {
                var confirmDlg = new ProdConfirmDialog(
                    action.ProjectName,
                    action.Label,
                    action.Target,
                    action.ProfileDirectory)
                {
                    Owner = this
                };
                if (confirmDlg.ShowDialog() != true)
                {
                    SetStatus($"已取消打开生产入口：{action.ProjectName} · {action.Label}");
                    return;
                }
                prodConfirmed = true;
            }

            _isLaunching = true;
            try
            {
                SetRowStatus(action, ActionExecutionStatus.Running, "打开中…");
                ProcessLauncher launcher = CreateLauncher();
                ActionExecutionResult result = await Task.Run(() => launcher.Launch(action, prodConfirmed));

                _usage = App.UsageStore.RecordProjectLaunch(action.ProjectId);

                string batchId = Guid.NewGuid().ToString("N").Substring(0, 8);
                App.UsageStore.AppendLog(new LaunchLogEntry
                {
                    Timestamp = result.Timestamp,
                    BatchId = batchId,
                    ProjectId = action.ProjectId,
                    ProjectName = action.ProjectName,
                    ActionType = action.Type.ToString(),
                    ActionLabel = action.Label,
                    Success = result.Success,
                    Summary = result.Message
                });

                if (!ReferenceEquals(_selectedProject, ownerProject))
                {
                    SetStatus($"{action.Label}：{result.Message}（已切换项目）");
                    return;
                }

                if (result.Success)
                    SetRowStatus(action, ActionExecutionStatus.Succeeded, "✓ " + result.Message);
                else
                    SetRowStatus(action, ActionExecutionStatus.Failed, "✕ " + result.Message, result.ErrorDetail);

                SetStatus($"{action.Label}：{result.Message}");
                UpdateSelectedUsageHeader();
                RefreshSidebarUsageOnly();
            }
            finally
            {
                _isLaunching = false;
            }
        }

        private async void WorkStartBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null || _isLaunching) return;
            ProjectConfig project = _selectedProject;
            IReadOnlyList<LauncherAction> actions = ActionPlanner.PlanWorkStart(project);
            if (actions.Count == 0)
            {
                SetStatus("该项目没有可执行的测试环境动作。");
                return;
            }
            await ExecuteActionBatchAsync(project, actions, null);
        }

        private async Task ExecuteActionBatchAsync(ProjectConfig project, IReadOnlyList<LauncherAction> actions, string sceneName)
        {
            if (project == null || actions == null || actions.Count == 0 || _isLaunching) return;

            _isLaunching = true;
            WorkStartBtn.IsEnabled = false;
            foreach (Button sceneBtn in _sceneButtons) sceneBtn.IsEnabled = false;
            BatchSummaryBanner.Visibility = Visibility.Visible;
            BatchSummaryBanner.SetResourceReference(Border.BackgroundProperty, "ThemeCardBg");
            BatchSummaryBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeAccent");
            BatchSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextPrimary");
            string modePrefix = string.IsNullOrEmpty(sceneName) ? string.Empty : sceneName + " · ";
            BatchSummaryText.Text = $"{modePrefix}正在启动「{project.Name}」共 {actions.Count} 项（已自动排除生产链接）…";

            foreach (LauncherAction a in actions)
                SetRowStatus(a, ActionExecutionStatus.Pending, string.Empty);

            ProcessLauncher launcher = CreateLauncher();
            string batchId = Guid.NewGuid().ToString("N").Substring(0, 8);
            var logEntries = new List<LaunchLogEntry>();
            int okCount = 0;
            int failCount = 0;
            string currentProjectId = project.Id;
            string currentProjectName = project.Name;

            try
            {
                for (int i = 0; i < actions.Count; i++)
                {
                    LauncherAction action = actions[i];
                    SetRowStatus(action, ActionExecutionStatus.Running, $"打开中… ({i + 1}/{actions.Count})");
                    BatchSummaryText.Text = $"{modePrefix}正在执行 ({i + 1}/{actions.Count})：{action.Label}";

                    ActionExecutionResult result = await Task.Run(() => launcher.Launch(action, prodConfirmed: false));
                    if (result.Success)
                    {
                        okCount++;
                        SetRowStatus(action, ActionExecutionStatus.Succeeded, "✓ " + result.Message);
                    }
                    else
                    {
                        failCount++;
                        SetRowStatus(action, ActionExecutionStatus.Failed, "✕ " + result.Message, result.ErrorDetail);
                    }

                    logEntries.Add(new LaunchLogEntry
                    {
                        Timestamp = result.Timestamp,
                        BatchId = batchId,
                        ProjectId = action.ProjectId,
                        ProjectName = action.ProjectName,
                        ActionType = action.Type.ToString(),
                        ActionLabel = action.Label,
                        Success = result.Success,
                        Summary = result.Message
                    });
                }

                // 一次批量启动只记录一次启动计数
                App.UsageStore.AppendLogs(logEntries);
                _usage = App.UsageStore.RecordProjectLaunch(currentProjectId);

                int prodCount = _selectedProject?.ProdUrls?.Count ?? 0;
                string skipHint = prodCount > 0 ? $"（已跳过 {prodCount} 个生产入口）" : string.Empty;
                BatchSummaryText.Text = $"{modePrefix}已完成 {actions.Count} 项：{okCount} 成功，{failCount} 失败{skipHint}";
                if (failCount > 0)
                {
                    BatchSummaryBanner.SetResourceReference(Border.BackgroundProperty, "ThemeDangerBg");
                    BatchSummaryBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeDangerBorder");
                    BatchSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                }
                else
                {
                    BatchSummaryBanner.SetResourceReference(Border.BackgroundProperty, "ThemeSuccessBg");
                    BatchSummaryBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeSuccessBorder");
                    BatchSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeSuccess");
                }

                SetStatus($"{modePrefix}「{currentProjectName}」完成：{okCount} 成功，{failCount} 失败。");
                UpdateSelectedUsageHeader();
                RefreshSidebarUsageOnly();
            }
            finally
            {
                _isLaunching = false;
                if (_selectedProject != null)
                {
                    int c = ActionPlanner.PlanWorkStart(_selectedProject).Count;
                    WorkStartBtn.IsEnabled = !_selectedProject.Disabled && c > 0;
                    RenderScenes(_selectedProject);
                }
            }
        }

        // ───────────────────────── 场景 / CR 脚手架 / 连通性 / 工具联动 ─────────────────────────

        private void ScaffoldBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            var dlg = new ScaffoldDialog(_selectedProject, App.Settings.PersonalNoteVaultPath)
            {
                Owner = this
            };
            if (dlg.ShowDialog() != true || dlg.Result == null) return;

            CrScaffoldResult result = dlg.Result;
            if (result.Success)
            {
                string msg = "已创建 CR / 排查目录脚手架：\n" + result.CreatedDirectory
                    + "\n\n排查记录模板：\n" + result.NotePath;
                if (!string.IsNullOrWhiteSpace(result.RegisteredNotePath))
                    msg += "\n\n已同步登记到 PersonalNote：\n" + result.RegisteredNotePath;
                if (result.Warnings.Count > 0)
                    msg += "\n\n提示：\n- " + string.Join("\n- ", result.Warnings);
                MessageBox.Show(this, msg, "脚手架已创建", MessageBoxButton.OK, MessageBoxImage.Information);
                SetStatus($"已创建脚手架：{result.CreatedDirectory}");
            }
            else
            {
                MessageBox.Show(this, result.Message, "创建脚手架失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                SetStatus("创建脚手架失败：" + result.Message);
            }
        }

        private async void ProbeBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null || _probing) return;
            ProjectConfig project = _selectedProject;
            IReadOnlyList<ConnectivityTarget> targets = ConnectivityProbe.ExtractTargets(project);
            if (targets.Count == 0)
            {
                SetStatus("该项目没有可探测的测试链接主机。");
                return;
            }

            _probing = true;
            ProbeBtn.IsEnabled = false;
            ConnectivityBanner.Visibility = Visibility.Visible;
            ConnectivityTitle.Text = $"测试主机连通性探测中（{targets.Count} 个，只读 DNS + TCP）…";
            ConnectivityListPanel.Children.Clear();
            SetStatus("正在探测测试主机连通性…");

            try
            {
                // 并行探测缩短等待时间；结果仅展示给发起探测的项目，切换项目后丢弃陈旧结果
                var tasks = targets.Select(t => ConnectivityProbe.ProbeAsync(t.Host, t.Port)).ToArray();
                ConnectivityResult[] results = await Task.WhenAll(tasks);
                if (!ReferenceEquals(_selectedProject, project))
                    return;
                RenderConnectivityResults(results);
                int okCount = results.Count(r => r.DnsOk && r.TcpOk);
                ConnectivityTitle.Text = $"测试主机连通性探测完成：{okCount}/{results.Length} 可达（只读 DNS + TCP）";
                SetStatus($"连通性探测完成：{okCount}/{results.Length} 可达。");
            }
            catch (Exception ex)
            {
                if (!ReferenceEquals(_selectedProject, project)) return;
                ConnectivityListPanel.Children.Clear();
                ConnectivityTitle.Text = "连通性探测失败：" + ex.Message;
                SetStatus("连通性探测失败：" + ex.Message);
            }
            finally
            {
                _probing = false;
                if (_selectedProject != null)
                    ProbeBtn.IsEnabled = !_selectedProject.Disabled && ConnectivityProbe.ExtractTargets(_selectedProject).Count > 0;
            }
        }

        private void RenderConnectivityResults(IReadOnlyList<ConnectivityResult> results)
        {
            ConnectivityListPanel.Children.Clear();
            foreach (ConnectivityResult r in results)
            {
                var row = new StackPanel { Margin = new Thickness(0, 0, 0, 6) };
                var head = new TextBlock
                {
                    Text = $"{r.Host}:{r.Port}　{(r.DnsOk && r.TcpOk ? "✓ 可达" : "✕ 不可达")}　{r.ElapsedMs} ms",
                    FontWeight = FontWeights.SemiBold
                };
                head.SetResourceReference(TextBlock.ForegroundProperty, r.DnsOk && r.TcpOk ? "ThemeSuccess" : "ThemeDanger");
                row.Children.Add(head);

                var dns = new TextBlock { Text = r.DnsSummary, FontSize = 11.5, TextWrapping = TextWrapping.Wrap };
                dns.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextSecondary");
                row.Children.Add(dns);

                var tcp = new TextBlock { Text = r.TcpSummary, FontSize = 11.5, TextWrapping = TextWrapping.Wrap };
                tcp.SetResourceReference(TextBlock.ForegroundProperty, r.DnsOk && r.TcpOk ? "ThemeTextSecondary" : "ThemeDanger");
                row.Children.Add(tcp);

                if (!string.IsNullOrWhiteSpace(r.Error))
                {
                    var err = new TextBlock { Text = "原因：" + r.Error, FontSize = 11, TextWrapping = TextWrapping.Wrap };
                    err.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                    row.Children.Add(err);
                }
                ConnectivityListPanel.Children.Add(row);
            }
        }

        private void DismissConnectivity_Click(object sender, RoutedEventArgs e)
        {
            ConnectivityBanner.Visibility = Visibility.Collapsed;
        }

        private void WorkIndexBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            if (!ToolboxIntegration.TryBuildWorkIndexTerminal(
                    _selectedProject,
                    App.Settings.WorkIndexCommandPath,
                    out ProcessStartInfo psi,
                    out string error))
            {
                MessageBox.Show(this, error, "无法打开 WorkIndex 终端",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                SetStatus("WorkIndex 联动不可用：" + error);
                return;
            }

            try
            {
                Process.Start(psi)?.Dispose();
                SetStatus($"已打开 WorkIndex 终端（仅项目：{ToolboxIntegration.ResolveWorkIndexProjectName(_selectedProject)}）。");
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "启动 WorkIndex 终端失败：" + ex.Message, "启动失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void OpenNoteDirBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            string dir = ToolboxIntegration.ResolveNoteDirectory(_selectedProject);
            if (string.IsNullOrWhiteSpace(dir) || !Directory.Exists(dir))
            {
                MessageBox.Show(this,
                    "未找到可打开的笔记目录：\n- Obsidian 库目录未在 obsidian.json 中找到；\n- 或本地笔记文件不存在；\n- 或项目目录下没有 Note.*.txt。",
                    "未找到笔记目录", MessageBoxButton.OK, MessageBoxImage.Information);
                SetStatus("未找到笔记目录。");
                return;
            }

            try
            {
                string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
                var psi = new ProcessStartInfo { FileName = explorer, UseShellExecute = false };
                psi.ArgumentList.Add(dir);
                Process.Start(psi)?.Dispose();
                SetStatus("已打开笔记目录：" + dir);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "打开笔记目录失败：" + ex.Message, "打开失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void EdgeIconFusionBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;

            string exe = App.Settings.EdgeIconFusionPath?.Trim() ?? string.Empty;
            if (exe.Length == 0 || !File.Exists(exe))
            {
                string located = ToolboxIntegration.ResolveEdgeIconFusionExecutable(
                    App.Settings.EdgeIconFusionPath,
                    App.DataDir);
                if (located == null)
                {
                    MessageBox.Show(this,
                        "未找到 Edge 图标融合程序（EdgeIconFusion.exe）：\n"
                        + "- 请在「设置 → 工具箱联动」中配置 EdgeIconFusion.exe 路径；\n"
                        + "- 或先用 build-to-desktop.ps1 -Tool EdgeIconFusion 编译到桌面；\n"
                        + "- 也可把 EdgeIconFusion.exe 放到桌面或本工具数据目录。",
                        "Edge 图标融合", MessageBoxButton.OK, MessageBoxImage.Information);
                    SetStatus("Edge 图标融合不可用（未找到 EdgeIconFusion.exe）。");
                    return;
                }
                exe = located;
            }

            string profile = _selectedProject.Browser?.ProfileDirectory?.Trim() ?? string.Empty;
            var args = new List<string>();
            if (profile.Length > 0 && ConfigValidator.IsSafeProfileDirectoryName(profile))
            {
                args.Add("--profile");
                args.Add(profile);
            }
            if (!string.IsNullOrWhiteSpace(_selectedProject.Name))
            {
                args.Add("--project-name");
                args.Add(_selectedProject.Name.Trim());
            }

            var action = new LauncherAction
            {
                EntryId = "edge-icon-fusion",
                ProjectId = _selectedProject.Id,
                ProjectName = _selectedProject.Name,
                Type = ActionType.Tool,
                Label = "Edge 图标融合",
                Target = exe,
                Arguments = args.ToArray()
            };
            ActionExecutionResult result = CreateLauncher().Launch(action);
            if (string.IsNullOrWhiteSpace(profile))
                SetStatus(result.Success ? "已启动 Edge 图标融合（该项目未配置 Edge Profile，请在程序内选择）。" : "Edge 图标融合启动失败：" + result.Message);
            else
                SetStatus(result.Success ? $"已启动 Edge 图标融合（预选 Profile：{profile}）。" : "Edge 图标融合启动失败：" + result.Message);
            if (!result.Success)
                MessageBox.Show(this, result.Message, "Edge 图标融合启动失败", MessageBoxButton.OK, MessageBoxImage.Warning);
        }

        // ───────────────────────── 托盘常驻与全局热键 ─────────────────────────

        private void MainWindow_SourceInitialized(object sender, EventArgs e)
        {
            try
            {
                _hwndSource = PresentationSource.FromVisual(this) as HwndSource;
                _hwndSource?.AddHook(WndProc);
            }
            catch (Exception ex)
            {
                Log.Error("初始化窗口消息钩子失败", ex);
            }
        }

        private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if (msg == WmHotkey && wParam.ToInt64() == HotkeyIdShowWindow)
            {
                ShowFromTray();
                handled = true;
            }
            return IntPtr.Zero;
        }

        private void ApplyTrayAndHotkey()
        {
            bool enabled = App.Settings.EnableTrayHotkey;
            if (enabled)
            {
                if (_trayIcon == null)
                {
                    var menu = new System.Windows.Forms.ContextMenuStrip();
                    menu.Items.Add("显示主窗口", null, (s, e) => ShowFromTray());
                    menu.Items.Add("退出", null, (s, e) => ExitApplication());

                    var icon = new System.Windows.Forms.NotifyIcon
                    {
                        Icon = LoadTrayIcon(),
                        Text = "项目工作区启动台",
                        ContextMenuStrip = menu,
                        Visible = true
                    };
                    icon.DoubleClick += (s, e) => ShowFromTray();
                    _trayIcon = icon;
                }
                RegisterGlobalHotkey();
            }
            else
            {
                UnregisterGlobalHotkey();
                DisposeTrayIcon();
            }
        }

        private static System.Drawing.Icon LoadTrayIcon()
        {
            try
            {
                string exe = Environment.ProcessPath;
                if (!string.IsNullOrWhiteSpace(exe) && File.Exists(exe))
                {
                    var icon = System.Drawing.Icon.ExtractAssociatedIcon(exe);
                    if (icon != null) return icon;
                }
            }
            catch { }
            return System.Drawing.SystemIcons.Application;
        }

        private void RegisterGlobalHotkey()
        {
            if (_hotkeyRegistered || _hwndSource == null || _hwndSource.Handle == IntPtr.Zero) return;
            try
            {
                _hotkeyRegistered = RegisterHotKey(_hwndSource.Handle, HotkeyIdShowWindow, ModAlt | ModNoRepeat, VkSpace);
                if (!_hotkeyRegistered)
                    SetStatus("全局热键 Alt+Space 注册失败（可能被其他程序占用），仍可通过托盘图标呼出窗口。");
            }
            catch (Exception ex)
            {
                Log.Error("注册全局热键失败", ex);
            }
        }

        private void UnregisterGlobalHotkey()
        {
            if (!_hotkeyRegistered) return;
            try
            {
                if (_hwndSource != null && _hwndSource.Handle != IntPtr.Zero)
                    UnregisterHotKey(_hwndSource.Handle, HotkeyIdShowWindow);
            }
            catch { }
            _hotkeyRegistered = false;
        }

        private void DisposeTrayIcon()
        {
            try
            {
                if (_trayIcon != null)
                {
                    _trayIcon.Visible = false;
                    _trayIcon.Dispose();
                    _trayIcon = null;
                }
            }
            catch { }
        }

        /// <summary>供第二实例通过命名事件唤醒隐藏到托盘的窗口。</summary>
        public void ShowFromTrayExternal() => ShowFromTray();

        private void ShowFromTray()
        {
            if (!IsVisible) Show();
            if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
            Activate();
            Topmost = true;
            Topmost = false;
            Focus();
        }

        private void ExitApplication()
        {
            _allowExit = true;
            try { UnregisterGlobalHotkey(); } catch { }
            DisposeTrayIcon();
            Application.Current.Shutdown();
        }

        private void MainWindow_Closing(object sender, System.ComponentModel.CancelEventArgs e)
        {
            if (_allowExit || !App.Settings.EnableTrayHotkey)
            {
                UnregisterGlobalHotkey();
                DisposeTrayIcon();
                return;
            }

            e.Cancel = true;
            Hide();
            if (!_trayHintShown && _trayIcon != null)
            {
                _trayHintShown = true;
                try
                {
                    _trayIcon.ShowBalloonTip(2500, "项目工作区启动台", "已最小化到托盘；Alt+Space 呼出，右键托盘图标可退出。", System.Windows.Forms.ToolTipIcon.Info);
                }
                catch { }
            }
        }

        private void MainWindow_Closed(object sender, EventArgs e)
        {
            UnregisterGlobalHotkey();
            DisposeTrayIcon();
            try { _hwndSource?.RemoveHook(WndProc); } catch { }
        }

        private void UpdateSelectedUsageHeader()
        {
            if (_selectedProject == null) return;
            ProjectUsageRecord rec = App.UsageStore.GetRecord(_usage, _selectedProject.Id);
            DetailUsageText.Text = rec?.LastLaunchedAt != null
                ? $"最近启动：{rec.LastLaunchedAt.Value.ToLocalTime():yyyy-MM-dd HH:mm}（累计 {rec.LaunchCount} 次）"
                : "尚未启动过";
        }

        private void RefreshSidebarUsageOnly()
        {
            if (!(ProjectsList.ItemsSource is List<ProjectListItemVm> rows)) return;
            var byId = new Dictionary<string, ProjectListItemVm>(StringComparer.OrdinalIgnoreCase);
            foreach (ProjectListItemVm vm in rows)
            {
                ProjectUsageRecord rec = App.UsageStore.GetRecord(_usage, vm.Project.Id);
                string recentText = rec?.LastLaunchedAt != null
                    ? $"{rec.LastLaunchedAt.Value.ToLocalTime():MM-dd HH:mm} · {rec.LaunchCount}次"
                    : "未启动";
                int testCount = vm.Project.TestUrls?.Count ?? 0;
                int prodCount = vm.Project.ProdUrls?.Count ?? 0;
                vm.SubText = $"测{testCount} / 产{prodCount} · {recentText}";
                byId[vm.Project.Id] = vm;
            }
            // 按最近使用排序：排序开关打开时重新排列侧栏顺序，保持当前选中项与详情状态不变
            if (App.Settings.SortByRecent)
            {
                var ordered = App.UsageStore.SortProjects(rows.Select(r => r.Project).ToList(), _usage, true)
                    .Select(p => byId.TryGetValue(p.Id, out ProjectListItemVm vm) ? vm : null)
                    .Where(vm => vm != null)
                    .ToList();
                if (ordered.Count == rows.Count)
                {
                    var selected = ProjectsList.SelectedItem;
                    _suppressSelectionChange = true;
                    ProjectsList.ItemsSource = ordered;
                    ProjectsList.SelectedItem = selected;
                    _suppressSelectionChange = false;
                    return;
                }
            }
            ProjectsList.Items.Refresh();
        }

        /// <summary>构造整份配置（用候选项目替换/追加）做跨项目校验，返回仅属于候选项目的错误。</summary>
        private Func<ProjectConfig, WorkspaceLauncher.Core.ValidationResult> FullValidatorFor(ProjectConfig replacing)
        {
            return candidate =>
            {
                var copy = _config.Clone();
                copy.Projects = (copy.Projects ?? new List<ProjectConfig>()).Where(p => p != null).ToList();
                int idx = -1;
                if (replacing != null)
                    idx = copy.Projects.FindIndex(p => string.Equals(p.Id, replacing.Id, StringComparison.OrdinalIgnoreCase));
                if (idx >= 0) copy.Projects[idx] = candidate;
                else copy.Projects.Add(candidate);
                WorkspaceLauncher.Core.ValidationResult full = ConfigValidator.Validate(copy, productionHosts: App.Settings.ProductionHosts);
                var scoped = new WorkspaceLauncher.Core.ValidationResult();
                foreach (ValidationIssue issue in full.Errors)
                {
                    if (string.Equals(issue.ProjectId, candidate.Id, StringComparison.OrdinalIgnoreCase)
                        || string.IsNullOrEmpty(issue.ProjectId))
                        scoped.Issues.Add(issue);
                }
                return scoped;
            };
        }

        private void SaveConfigAndRefresh(string selectProjectId, string statusMessage)
        {
            try
            {
                // 仅校验本次修改的项目（避免某个旧项目遗留的非法值导致其它项目的保存/置顶/删除全部失败）
                IEnumerable<string> changedScope = string.IsNullOrWhiteSpace(selectProjectId)
                    ? Array.Empty<string>()
                    : new[] { selectProjectId };
                App.ConfigStore.Save(_config, onlyProjectIds: changedScope);
                ConfigAlertBanner.Visibility = Visibility.Collapsed;
                SetStatus(statusMessage);
                RefreshProjectList(selectProjectId);
            }
            catch (Exception ex)
            {
                Log.Error("保存 projects.json 失败", ex);
                MessageBox.Show(this, "保存配置失败：\n" + ex.Message, "保存失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
                // 保存失败：从磁盘重新加载，撤销内存中未落盘的修改
                try { LoadAllFromDisk(_selectedProject?.Id); } catch { }
            }
        }

        /// <summary>导入/恢复等场景：先保存候选配置，成功后才提交到内存；失败抛出由调用方提示。</summary>
        private void ReplaceConfigAndSave(WorkspaceConfig newConfig, string statusMessage)
        {
            App.ConfigStore.Save(newConfig);
            _config = newConfig;
            ConfigAlertBanner.Visibility = Visibility.Collapsed;
            SetStatus(statusMessage);
            RefreshProjectList(newConfig.Projects?.FirstOrDefault()?.Id);
        }

        // ───────────────────────── 事件处理 ─────────────────────────

        private void ProjectsList_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_suppressSelectionChange) return;
            if (ProjectsList.SelectedItem is ProjectListItemVm vm)
                SelectProject(vm.Project);
            else
                SelectProject(null);
        }

        private void ProjectsList_PreviewMouseRightButtonDown(object sender, MouseButtonEventArgs e)
        {
            // 右键时先选中鼠标下的项目，避免右键菜单仍作用于上一次选中的项目
            DependencyObject source = e.OriginalSource as DependencyObject;
            while (source != null && !(source is ListBoxItem))
                source = VisualTreeHelper.GetParent(source);
            if (source is ListBoxItem item)
            {
                item.IsSelected = true;
                item.Focus();
            }
        }

        private void SearchBox_TextChanged(object sender, TextChangedEventArgs e)
        {
            RefreshProjectList(_selectedProject?.Id);
        }

        private void NewProjectBtn_Click(object sender, RoutedEventArgs e)
        {
            var draft = new ProjectConfig();
            IEnumerable<string> existingIds = _config.Projects.Select(p => p.Id);
            var dlg = new ProjectEditDialog(draft, existingIds, isNew: true, FullValidatorFor(null)) { Owner = this };
            if (dlg.ShowDialog() != true) return;

            _config.Projects.Add(dlg.ResultProject);
            SaveConfigAndRefresh(dlg.ResultProject.Id, $"已新建项目「{dlg.ResultProject.Name}」。");
        }

        private void EditProject_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            int idx = _config.Projects.FindIndex(p => string.Equals(p.Id, _selectedProject.Id, StringComparison.OrdinalIgnoreCase));
            if (idx < 0) return;

            IEnumerable<string> otherIds = _config.Projects
                .Where((p, i) => i != idx)
                .Select(p => p.Id);

            var dlg = new ProjectEditDialog(_selectedProject, otherIds, isNew: false, FullValidatorFor(_selectedProject)) { Owner = this };
            if (dlg.ShowDialog() != true) return;

            _config.Projects[idx] = dlg.ResultProject;
            SaveConfigAndRefresh(dlg.ResultProject.Id, $"已保存项目「{dlg.ResultProject.Name}」。");
        }

        private void DuplicateProject_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            ProjectConfig copy = _selectedProject.Clone();
            copy.Pinned = false;
            copy.Name = _selectedProject.Name + " - 副本";

            var usedIds = new HashSet<string>(_config.Projects.Select(p => p.Id), StringComparer.OrdinalIgnoreCase);
            string baseId = string.IsNullOrWhiteSpace(_selectedProject.Id) ? "project" : _selectedProject.Id + "-copy";
            string newId = baseId;
            int seq = 2;
            while (usedIds.Contains(newId))
            {
                newId = baseId + "-" + seq++;
            }
            copy.Id = newId;

            var dlg = new ProjectEditDialog(copy, usedIds, isNew: true, FullValidatorFor(null)) { Owner = this };
            if (dlg.ShowDialog() != true) return;

            _config.Projects.Add(dlg.ResultProject);
            SaveConfigAndRefresh(dlg.ResultProject.Id, $"已复制生成项目「{dlg.ResultProject.Name}」。");
        }

        private void TogglePin_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            _selectedProject.Pinned = !_selectedProject.Pinned;
            SaveConfigAndRefresh(_selectedProject.Id, _selectedProject.Pinned
                ? $"已置顶「{_selectedProject.Name}」。"
                : $"已取消置顶「{_selectedProject.Name}」。");
        }

        private void ToggleDisabled_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            _selectedProject.Disabled = !_selectedProject.Disabled;
            SaveConfigAndRefresh(_selectedProject.Id, _selectedProject.Disabled
                ? $"已停用「{_selectedProject.Name}」。"
                : $"已启用「{_selectedProject.Name}」。");
        }

        private void DeleteProject_Click(object sender, RoutedEventArgs e)
        {
            if (_selectedProject == null) return;
            MessageBoxResult confirm = MessageBox.Show(
                this,
                $"确定删除项目「{_selectedProject.Name}」吗？\n删除前会自动将上一版配置备份到 backups\\。",
                "确认删除项目",
                MessageBoxButton.OKCancel,
                MessageBoxImage.Warning);
            if (confirm != MessageBoxResult.OK) return;

            string removedName = _selectedProject.Name;
            _config.Projects.RemoveAll(p => string.Equals(p.Id, _selectedProject.Id, StringComparison.OrdinalIgnoreCase));
            SaveConfigAndRefresh(null, $"已删除项目「{removedName}」。");
        }

        private void ClearBatchStatus_Click(object sender, RoutedEventArgs e)
        {
            BatchSummaryBanner.Visibility = Visibility.Collapsed;
            foreach (ActionRowWidgets w in _actionRowMap.Values)
            {
                w.StatusText.Visibility = Visibility.Collapsed;
                w.StatusText.Text = string.Empty;
            }
            SetStatus("已清除批量执行状态。");
        }

        private void ClipboardMatchBtn_Click(object sender, RoutedEventArgs e)
        {
            string clipText;
            try
            {
                clipText = Clipboard.ContainsText() ? Clipboard.GetText() : string.Empty;
            }
            catch (Exception ex)
            {
                SetStatus("读取剪贴板失败：" + ex.Message);
                return;
            }

            System.Collections.Generic.IReadOnlyList<string> clipUrls = UrlMatcher.ExtractAllUrls(clipText);
            string pickedUrl = null;
            if (clipUrls.Count > 1)
            {
                pickedUrl = Views.UrlPickerDialog.Pick(this, clipUrls);
                if (string.IsNullOrEmpty(pickedUrl))
                {
                    SetStatus("剪贴板反查：已取消选择。");
                    return;
                }
            }
            UrlMatchResult match = pickedUrl != null
                ? UrlMatcher.MatchUrl(pickedUrl, _config.Projects)
                : UrlMatcher.Match(clipText, _config.Projects);
            MatchBanner.Visibility = Visibility.Visible;
            MatchCandidatesPanel.Children.Clear();
            MatchCandidatesPanel.Visibility = Visibility.Collapsed;
            _highlightedProjectId = null;
            _highlightedEntryKey = null;

            switch (match.Kind)
            {
                case UrlMatchKind.NoUrlInText:
                    MatchBanner.SetResourceReference(Border.BackgroundProperty, "ThemeWarningBg");
                    MatchBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeWarningBorder");
                    MatchBannerTitle.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                    MatchBannerTitle.Text = "未匹配：剪贴板中未检测到 http/https 地址。";
                    MatchBannerUrl.Text = string.IsNullOrWhiteSpace(clipText) ? "(剪贴板为空)" : clipText.Trim();
                    SetStatus("剪贴板反查：未检测到 URL。");
                    break;

                case UrlMatchKind.NoMatch:
                    MatchBanner.SetResourceReference(Border.BackgroundProperty, "ThemeWarningBg");
                    MatchBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeWarningBorder");
                    MatchBannerTitle.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                    MatchBannerTitle.Text = "未匹配：没有任何项目包含该地址前缀。";
                    MatchBannerUrl.Text = match.ExtractedUrl;
                    SetStatus("剪贴板反查：未匹配。");
                    break;

                case UrlMatchKind.UniqueMatch:
                    UrlMatchCandidate hit = match.Matches[0];
                    MatchBanner.SetResourceReference(Border.BackgroundProperty, hit.IsProduction ? "ThemeDangerBg" : "ThemeSuccessBg");
                    MatchBanner.SetResourceReference(Border.BorderBrushProperty, hit.IsProduction ? "ThemeDangerBorder" : "ThemeSuccessBorder");
                    MatchBannerTitle.SetResourceReference(TextBlock.ForegroundProperty, hit.IsProduction ? "ThemeDanger" : "ThemeSuccess");
                    string envTag = hit.IsProduction ? "生产环境" : "测试环境";
                    MatchBannerTitle.Text = $"唯一命中：{hit.Project.Name} · {hit.Entry.Label}（{envTag}）";
                    MatchBannerUrl.Text = match.ExtractedUrl;
                    LocateAndHighlight(hit);
                    SetStatus($"剪贴板反查命中：{hit.Project.Name} · {hit.Entry.Label}");
                    break;

                case UrlMatchKind.MultipleMatches:
                    MatchBanner.SetResourceReference(Border.BackgroundProperty, "ThemeWarningBg");
                    MatchBanner.SetResourceReference(Border.BorderBrushProperty, "ThemeWarningBorder");
                    MatchBannerTitle.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                    MatchBannerTitle.Text = $"命中 {match.Matches.Count} 个候选（请手动选择，不自动猜测）：";
                    MatchBannerUrl.Text = match.ExtractedUrl;
                    MatchCandidatesPanel.Visibility = Visibility.Visible;
                    foreach (UrlMatchCandidate cand in match.Matches)
                    {
                        UrlMatchCandidate captured = cand;
                        string env = cand.IsProduction ? "生产" : "测试";
                        var chip = new Button
                        {
                            Content = $"{cand.Project.Name} · {cand.Entry.Label} ({env})",
                            Style = (Style)FindResource(cand.IsProduction ? "DangerOutlineButton" : "SmallButton"),
                            Margin = new Thickness(0, 0, 8, 6)
                        };
                        chip.Click += (s, args) => LocateAndHighlight(captured);
                        MatchCandidatesPanel.Children.Add(chip);
                    }
                    SetStatus($"剪贴板反查：共 {match.Matches.Count} 个候选。");
                    break;
            }
        }

        private void LocateAndHighlight(UrlMatchCandidate candidate)
        {
            _highlightedProjectId = candidate.Project.Id;
            _highlightedEntryKey = MakeHighlightKey(candidate.IsProduction, candidate.Entry);
            SearchBox.Text = string.Empty;
            RefreshProjectList(candidate.Project.Id);
        }

        private void DismissMatchBanner_Click(object sender, RoutedEventArgs e)
        {
            MatchBanner.Visibility = Visibility.Collapsed;
            _highlightedProjectId = null;
            _highlightedEntryKey = null;
            if (_selectedProject != null)
                RenderActionSections(_selectedProject);
        }

        private void ImportExampleBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                string json = ExampleConfigLoader.LoadExampleJson();
                ConfigImportResult imported = App.ConfigStore.ImportFromJson(json, "projects.example.json");
                if (!imported.Success)
                {
                    MessageBox.Show(this, imported.Message, "导入示例失败",
                        MessageBoxButton.OK, MessageBoxImage.Warning);
                    return;
                }

                ReplaceConfigAndSave(imported.Config,
                    $"已导入示例配置（{imported.Config.Projects.Count} 个脱敏项目）。");
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导入示例失败：" + ex.Message, "错误",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void QuickImportBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "导入项目配置 JSON",
                Filter = "JSON 配置 (*.json)|*.json|所有文件 (*.*)|*.*"
            };
            if (dlg.ShowDialog(this) != true) return;

            ConfigImportResult imported = App.ConfigStore.ImportFromFile(dlg.FileName);
            if (!imported.Success)
            {
                MessageBox.Show(this, imported.Message, "导入校验失败",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            if (_config.Projects.Count > 0)
            {
                MessageBoxResult confirm = MessageBox.Show(
                    this,
                    $"即将导入 {imported.Config.Projects.Count} 个项目并替换当前 {_config.Projects.Count} 个项目（上一版自动备份至 backups\\）。是否继续？",
                    "确认导入配置",
                    MessageBoxButton.OKCancel,
                    MessageBoxImage.Question);
                if (confirm != MessageBoxResult.OK) return;
            }

            try
            {
                ReplaceConfigAndSave(imported.Config,
                    $"已从 {Path.GetFileName(dlg.FileName)} 导入 {imported.Config.Projects.Count} 个项目。");
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导入保存失败：" + ex.Message, "导入失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void QuickExportBtn_Click(object sender, RoutedEventArgs e)
        {
            MessageBoxResult warn = MessageBox.Show(
                this,
                "导出的配置文件可能包含内部环境地址与本机路径，分享给他人前请先检查并脱敏。\n是否继续导出？",
                "导出配置提醒",
                MessageBoxButton.OKCancel,
                MessageBoxImage.Information);
            if (warn != MessageBoxResult.OK) return;

            var dlg = new SaveFileDialog
            {
                Title = "导出项目配置",
                Filter = "JSON 配置 (*.json)|*.json",
                FileName = $"projects-export-{DateTime.Now:yyyyMMdd}.json"
            };
            if (dlg.ShowDialog(this) != true) return;

            try
            {
                App.ConfigStore.ExportTo(dlg.FileName, _config);
                SetStatus("已导出配置到：" + dlg.FileName);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "导出失败：" + ex.Message, "导出失败",
                    MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private void SettingsBtn_Click(object sender, RoutedEventArgs e) => OpenSettingsDialog(0);
        private void OpenBackupsBtn_Click(object sender, RoutedEventArgs e) => OpenSettingsDialog(1);

        private void OpenSettingsDialog(int tabIndex)
        {
            var dlg = new SettingsWindow(
                () => _config,
                (newConfig, message) =>
                {
                    ReplaceConfigAndSave(newConfig, message);
                },
                () =>
                {
                    // 设置变更（例如生产主机清单）后立即重校验并提示
                    WorkspaceLauncher.Core.ValidationResult validation = ConfigValidator.Validate(_config, productionHosts: App.Settings.ProductionHosts);
                    if (validation.HasErrors)
                    {
                        ConfigAlertBanner.Visibility = Visibility.Visible;
                        ConfigAlertText.Text = "当前配置存在校验错误：\n" + string.Join("；", validation.Errors.Take(3).Select(e => e.ToString()));
                    }
                    else
                    {
                        ConfigAlertBanner.Visibility = Visibility.Collapsed;
                    }
                    RefreshProjectList(_selectedProject?.Id);
                },
                tabIndex)
            {
                Owner = this
            };
            dlg.ShowDialog();
            ApplyTrayAndHotkey();
        }

        private void ThemeButton_Click(object sender, RoutedEventArgs e)
        {
            bool toDark = !string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);
            App.Settings.Theme = toDark ? "dark" : "light";
            App.ApplyTheme(Theme.Get(App.Settings.Theme));
            App.SaveSettings();
            UpdateThemeButtonLabel();
            if (_selectedProject != null) RenderActionSections(_selectedProject);
        }

        private void UpdateThemeButtonLabel()
        {
            bool isDark = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);
            ThemeButton.Content = isDark ? "浅色模式" : "深色模式";
        }

        private void OpenDataDir_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                Directory.CreateDirectory(App.DataDir);
                string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
                var psi = new ProcessStartInfo { FileName = explorer, UseShellExecute = false };
                psi.ArgumentList.Add(App.DataDir);
                Process.Start(psi);
            }
            catch (Exception ex)
            {
                SetStatus("打开数据目录失败：" + ex.Message);
            }
        }

        private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
            {
                SearchBox.Focus();
                SearchBox.SelectAll();
                e.Handled = true;
            }
            else if (e.Key == Key.N && Keyboard.Modifiers == ModifierKeys.Control)
            {
                NewProjectBtn_Click(this, new RoutedEventArgs());
                e.Handled = true;
            }
            else if (e.Key == Key.V && Keyboard.Modifiers == (ModifierKeys.Control | ModifierKeys.Shift))
            {
                ClipboardMatchBtn_Click(this, new RoutedEventArgs());
                e.Handled = true;
            }
            else if (e.Key == Key.F5 && Keyboard.Modifiers == ModifierKeys.None)
            {
                if (_isLaunching || _probing) { e.Handled = true; return; }
                LoadAllFromDisk(_selectedProject?.Id);
                e.Handled = true;
            }
        }

        private void SetStatus(string message)
        {
            StatusText.Text = $"{DateTime.Now:HH:mm:ss}　{message}";
        }

        private sealed class ProjectListItemVm
        {
            public ProjectConfig Project { get; set; }
            public string Name { get; set; }
            public string Group { get; set; }
            public Visibility GroupVisibility { get; set; }
            public string PinGlyph { get; set; }
            public string DisabledText { get; set; }
            public double TextOpacity { get; set; }
            public string SubText { get; set; }
        }

        private sealed class ActionRowWidgets
        {
            public Border RowBorder { get; set; }
            public TextBlock StatusText { get; set; }
            public Button OpenButton { get; set; }
            public bool IsProduction { get; set; }
        }
    }
}
