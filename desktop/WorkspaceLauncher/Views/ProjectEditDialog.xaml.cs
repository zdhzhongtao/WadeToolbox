using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using Microsoft.Win32;
using WorkspaceLauncher.Core;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Views
{
    public partial class ProjectEditDialog : Window
    {
        private readonly HashSet<string> _otherProjectIds;
        private readonly List<SceneConfig> _scenes;
        private readonly List<UrlEntry> _testUrls;
        private readonly List<UrlEntry> _prodUrls;
        private readonly List<FolderEntry> _folders;
        private readonly List<ToolEntry> _tools;
        private readonly string _originalNoteId;
        private readonly string _noteId;
        private readonly Func<ProjectConfig, WorkspaceLauncher.Core.ValidationResult> _fullValidator;
        private readonly System.Windows.Threading.DispatcherTimer _validationTimer;
        private bool _isInitializing = true;

        public ProjectConfig ResultProject { get; private set; }

        public ProjectEditDialog(ProjectConfig source, IEnumerable<string> otherProjectIds, bool isNew,
            Func<ProjectConfig, WorkspaceLauncher.Core.ValidationResult> fullValidator = null)
        {
            InitializeComponent();
            Title = isNew ? "新建项目" : $"编辑项目 · {source?.Name}";
            _fullValidator = fullValidator;
            _validationTimer = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(220) };
            _validationTimer.Tick += (s, e) => { _validationTimer.Stop(); RefreshValidation(); };

            _otherProjectIds = new HashSet<string>(
                (otherProjectIds ?? Enumerable.Empty<string>()).Where(s => !string.IsNullOrWhiteSpace(s)),
                StringComparer.OrdinalIgnoreCase);

            ProjectConfig p = source != null ? source.Clone() : new ProjectConfig();
            p.EnsureChildIds();
            _scenes = CloneScenes(p.Scenes);
            _testUrls = (p.TestUrls ?? new List<UrlEntry>()).Where(e => e != null).ToList();
            _prodUrls = (p.ProdUrls ?? new List<UrlEntry>()).Where(e => e != null).ToList();
            _folders = (p.Folders ?? new List<FolderEntry>()).Where(e => e != null).ToList();
            _tools = (p.Tools ?? new List<ToolEntry>()).Where(e => e != null).ToList();
            _originalNoteId = p.Note?.Id;
            _noteId = !string.IsNullOrWhiteSpace(_originalNoteId) ? _originalNoteId.Trim() : "note-1";

            IdBox.Text = p.Id ?? string.Empty;
            if (!isNew)
            {
                // 项目 id 是 usage / 日志 / 地址反查的稳定标识，编辑既有项目时锁定避免产生孤儿数据
                IdBox.IsReadOnly = true;
                IdBox.ToolTip = "稳定标识，创建后不可修改（如需改 id 请复制为新项目）";
            }
            NameBox.Text = p.Name ?? string.Empty;
            GroupBox.Text = p.Group ?? string.Empty;
            AliasesBox.Text = p.Aliases != null ? string.Join(", ", p.Aliases) : string.Empty;
            ProfileBox.Text = p.Browser?.ProfileDirectory ?? string.Empty;
            PinnedCheck.IsChecked = p.Pinned;
            DisabledCheck.IsChecked = p.Disabled;

            // Note
            if (ActionPlanner.HasConfiguredNote(p.Note))
            {
                string type = (p.Note.Type ?? "file").Trim().ToLowerInvariant();
                NoteTypeCombo.SelectedIndex = type == "obsidian" ? 1 : 2;
                NoteLabelBox.Text = p.Note.Label ?? string.Empty;
                NoteVaultBox.Text = p.Note.Vault ?? string.Empty;
                NotePathBox.Text = p.Note.Path ?? string.Empty;
            }
            else
            {
                NoteTypeCombo.SelectedIndex = 0;
            }

            // 扩展字段
            VpnHintBox.Text = p.VpnHint ?? string.Empty;
            WorkIndexBox.Text = p.WorkIndexProject ?? string.Empty;
            CrRootBox.Text = p.CrScaffold?.WorkRoot ?? string.Empty;
            CrPrefixBox.Text = p.CrScaffold?.Prefix ?? string.Empty;
            CrSubDirsBox.Text = p.CrScaffold?.SubDirs != null ? string.Join(", ", p.CrScaffold.SubDirs) : string.Empty;

            UpdateNoteFieldVisibility();
            RebuildUrlPanel(TestUrlsPanel, _testUrls, isProd: false);
            RebuildUrlPanel(ProdUrlsPanel, _prodUrls, isProd: true);
            RebuildFoldersPanel();
            RebuildToolsPanel();
            RebuildScenesPanel();

            _isInitializing = false;
            RefreshValidation();
        }

        private ProjectConfig BuildProject()
        {
            var project = new ProjectConfig
            {
                Id = (IdBox.Text ?? string.Empty).Trim(),
                Name = (NameBox.Text ?? string.Empty).Trim(),
                Group = (GroupBox.Text ?? string.Empty).Trim(),
                Aliases = (AliasesBox.Text ?? string.Empty)
                    .Split(new[] { ',', '，' }, StringSplitOptions.RemoveEmptyEntries)
                    .Select(s => s.Trim())
                    .Where(s => s.Length > 0)
                    .Distinct(StringComparer.OrdinalIgnoreCase)
                    .ToList(),
                Pinned = PinnedCheck.IsChecked == true,
                Disabled = DisabledCheck.IsChecked == true,
                Browser = new BrowserConfig
                {
                    ProfileDirectory = (ProfileBox.Text ?? string.Empty).Trim()
                },
                TestUrls = _testUrls.Select(e => new UrlEntry
                {
                    Id = e.Id,
                    Label = (e.Label ?? string.Empty).Trim(),
                    Url = (e.Url ?? string.Empty).Trim()
                }).ToList(),
                ProdUrls = _prodUrls.Select(e => new UrlEntry
                {
                    Id = e.Id,
                    Label = (e.Label ?? string.Empty).Trim(),
                    Url = (e.Url ?? string.Empty).Trim()
                }).ToList(),
                Folders = _folders.Select(e => new FolderEntry
                {
                    Id = e.Id,
                    Label = (e.Label ?? string.Empty).Trim(),
                    Path = (e.Path ?? string.Empty).Trim()
                }).ToList(),
                Tools = _tools.Select(e => new ToolEntry
                {
                    Id = e.Id,
                    Label = (e.Label ?? string.Empty).Trim(),
                    Exe = (e.Exe ?? string.Empty).Trim(),
                    Args = e.Args != null ? new List<string>(e.Args) : new List<string>()
                }).ToList(),
                Scenes = _scenes
                    .Where(s => s != null && !string.IsNullOrWhiteSpace(s.Name))
                    .Select(s => new SceneConfig
                    {
                        Id = s.Id,
                        Name = s.Name.Trim(),
                        ActionIds = s.ActionIds != null
                            ? s.ActionIds.Where(a => !string.IsNullOrWhiteSpace(a)).Select(a => a.Trim()).Distinct(StringComparer.OrdinalIgnoreCase).ToList()
                            : new List<string>()
                    })
                    .ToList()
            };

            string noteTag = GetSelectedNoteTag();
            if (noteTag == "obsidian" || noteTag == "file")
            {
                project.Note = new NoteConfig
                {
                    Id = _noteId,
                    Type = noteTag,
                    Label = (NoteLabelBox.Text ?? string.Empty).Trim(),
                    Vault = noteTag == "obsidian" ? (NoteVaultBox.Text ?? string.Empty).Trim() : null,
                    Path = (NotePathBox.Text ?? string.Empty).Trim()
                };
            }

            string vpn = (VpnHintBox.Text ?? string.Empty).Trim();
            project.VpnHint = vpn.Length > 0 ? vpn : null;

            string workIndex = (WorkIndexBox.Text ?? string.Empty).Trim();
            project.WorkIndexProject = workIndex.Length > 0 ? workIndex : null;

            string crRoot = (CrRootBox.Text ?? string.Empty).Trim();
            string crPrefix = (CrPrefixBox.Text ?? string.Empty).Trim();
            var crSubDirs = (CrSubDirsBox.Text ?? string.Empty)
                .Split(new[] { ',', '，' }, StringSplitOptions.RemoveEmptyEntries)
                .Select(s => s.Trim())
                .Where(s => s.Length > 0)
                .ToList();

            if (crRoot.Length > 0 || crPrefix.Length > 0 || crSubDirs.Count > 0)
            {
                project.CrScaffold = new CrScaffoldConfig
                {
                    WorkRoot = crRoot,
                    Prefix = crPrefix,
                    SubDirs = crSubDirs
                };
            }

            return project;
        }

        private static List<SceneConfig> CloneScenes(List<SceneConfig> source)
        {
            var list = new List<SceneConfig>();
            if (source == null) return list;
            foreach (SceneConfig scene in source)
            {
                if (scene == null) continue;
                list.Add(new SceneConfig
                {
                    Id = scene.Id ?? string.Empty,
                    Name = scene.Name ?? string.Empty,
                    ActionIds = scene.ActionIds != null ? new List<string>(scene.ActionIds) : new List<string>()
                });
            }
            return list;
        }

        private static string NewChildId(string prefix) =>
            prefix + "-" + Guid.NewGuid().ToString("N").Substring(0, 6);

        private List<KeyValuePair<string, string>> GetSceneActionOptions()
        {
            var options = new List<KeyValuePair<string, string>>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            void AddOption(string id, string label)
            {
                string trimmedId = (id ?? string.Empty).Trim();
                if (trimmedId.Length == 0 || !seen.Add(trimmedId)) return;
                string display = string.IsNullOrWhiteSpace(label) ? trimmedId : label.Trim();
                options.Add(new KeyValuePair<string, string>(trimmedId, display));
            }

            foreach (UrlEntry e in _testUrls)
            {
                if (e != null) AddOption(e.Id, "测试链接：" + (e.Label ?? ""));
            }
            foreach (FolderEntry e in _folders)
            {
                if (e != null) AddOption(e.Id, "目录：" + (e.Label ?? ""));
            }
            foreach (ToolEntry e in _tools)
            {
                if (e != null) AddOption(e.Id, "工具：" + (e.Label ?? ""));
            }
            if (GetSelectedNoteTag() != "none")
                AddOption(_noteId, "项目笔记");
            return options;
        }

        private void RebuildScenesPanel()
        {
            ScenesPanel.Children.Clear();
            if (_scenes.Count == 0)
            {
                ScenesPanel.Children.Add(new TextBlock
                {
                    Text = "尚未定义场景模板。点击「+ 添加场景」后勾选该场景要包含的动作。",
                    Style = (Style)FindResource("MutedText"),
                    Margin = new Thickness(0, 4, 0, 2)
                });
                return;
            }

            List<KeyValuePair<string, string>> options = GetSceneActionOptions();
            for (int i = 0; i < _scenes.Count; i++)
            {
                int index = i;
                SceneConfig scene = _scenes[i];
                if (scene.ActionIds == null) scene.ActionIds = new List<string>();

                var card = new Border
                {
                    CornerRadius = new CornerRadius(6),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(10, 8, 10, 8),
                    Margin = new Thickness(0, 0, 0, 8)
                };
                card.SetResourceReference(Border.BackgroundProperty, "ThemeWindowBg");
                card.SetResourceReference(Border.BorderBrushProperty, "ThemeCardBorder");

                var stack = new StackPanel();
                var topRow = new Grid { Margin = new Thickness(0, 0, 0, 6) };
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var nameBox = new TextBox
                {
                    Text = scene.Name ?? string.Empty,
                    ToolTip = "场景名称（如：日常开发 / 排障 / 发版）"
                };
                nameBox.TextChanged += (s, e) => { scene.Name = nameBox.Text; RefreshValidation(); };
                Grid.SetColumn(nameBox, 0);
                topRow.Children.Add(nameBox);

                var delBtn = new Button
                {
                    Content = "删除场景",
                    Style = (Style)FindResource("SmallButton"),
                    Margin = new Thickness(8, 0, 0, 0)
                };
                delBtn.SetResourceReference(Button.ForegroundProperty, "ThemeDanger");
                delBtn.Click += (s, e) =>
                {
                    _scenes.RemoveAt(index);
                    RebuildScenesPanel();
                    RefreshValidation();
                };
                Grid.SetColumn(delBtn, 1);
                topRow.Children.Add(delBtn);
                stack.Children.Add(topRow);

                var checkWrap = new WrapPanel();
                if (options.Count == 0)
                {
                    checkWrap.Children.Add(new TextBlock
                    {
                        Text = "尚无可选动作（先在上方标签页添加测试链接 / 目录 / 工具 / 笔记）。",
                        Style = (Style)FindResource("MutedText")
                    });
                }
                else
                {
                    foreach (KeyValuePair<string, string> opt in options)
                    {
                        string actionId = opt.Key;
                        var cb = new CheckBox
                        {
                            Content = $"{opt.Value}（{actionId}）",
                            IsChecked = scene.ActionIds.Any(a => string.Equals(a?.Trim(), actionId, StringComparison.OrdinalIgnoreCase)),
                            Margin = new Thickness(0, 0, 14, 6)
                        };
                        cb.Checked += (s, e) =>
                        {
                            if (!scene.ActionIds.Any(a => string.Equals(a?.Trim(), actionId, StringComparison.OrdinalIgnoreCase)))
                                scene.ActionIds.Add(actionId);
                            RefreshValidation();
                        };
                        cb.Unchecked += (s, e) =>
                        {
                            scene.ActionIds.RemoveAll(a => string.Equals(a?.Trim(), actionId, StringComparison.OrdinalIgnoreCase));
                            RefreshValidation();
                        };
                        checkWrap.Children.Add(cb);
                    }
                }
                stack.Children.Add(checkWrap);

                stack.Children.Add(new TextBlock
                {
                    Text = "生产入口不在场景选项中（生产链接只允许逐个点击并二次确认）。",
                    Style = (Style)FindResource("MutedText"),
                    FontSize = 11
                });

                card.Child = stack;
                ScenesPanel.Children.Add(card);
            }
        }

        private void AddScene_Click(object sender, RoutedEventArgs e)
        {
            _scenes.Add(new SceneConfig
            {
                Id = NewChildId("scene"),
                Name = "新场景",
                ActionIds = new List<string>()
            });
            RebuildScenesPanel();
            RefreshValidation();
        }

        private void BrowseEdgeProfiles_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new EdgeProfilePickerDialog { Owner = this };
            if (dlg.ShowDialog() == true && !string.IsNullOrWhiteSpace(dlg.SelectedProfileDirectory))
            {
                ProfileBox.Text = dlg.SelectedProfileDirectory;
            }
        }

        /// <summary>输入变化时防抖校验，避免每次按键都同步做磁盘存在性检查卡顿 UI。</summary>
        private void ScheduleValidation()
        {
            if (_isInitializing) return;
            _validationTimer.Stop();
            _validationTimer.Start();
        }

        private void RefreshValidation()
        {
            if (_isInitializing) return;

            ProjectConfig draft = BuildProject();
            WorkspaceLauncher.Core.ValidationResult result = ConfigValidator.ValidateProject(draft, _otherProjectIds, productionHosts: App.Settings.ProductionHosts);
            if (_fullValidator != null)
            {
                // 合并跨项目校验（例如生产主机/生产链接冲突）
                WorkspaceLauncher.Core.ValidationResult full = _fullValidator(draft);
                if (full != null)
                {
                    foreach (ValidationIssue issue in full.Issues)
                    {
                        if (!result.Issues.Any(i => i.Field == issue.Field && i.Message == issue.Message && i.ProjectId == issue.ProjectId))
                            result.Issues.Add(issue);
                    }
                }
            }

            ValidationList.Children.Clear();
            if (result.Issues.Count == 0)
            {
                ValidationPanel.Visibility = Visibility.Collapsed;
                ValidationSummaryText.Text = "校验通过，无错误或提示。";
                ValidationSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeSuccess");
                SaveButton.IsEnabled = true;
                return;
            }

            ValidationPanel.Visibility = Visibility.Visible;
            int errCount = 0;
            int warnCount = 0;
            foreach (ValidationIssue issue in result.Issues)
            {
                var tb = new TextBlock
                {
                    Text = issue.ToString(),
                    FontSize = 12,
                    TextWrapping = TextWrapping.Wrap,
                    Margin = new Thickness(0, 1, 0, 2)
                };
                if (issue.Severity == ValidationSeverity.Error)
                {
                    errCount++;
                    tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                }
                else
                {
                    warnCount++;
                    tb.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                }
                ValidationList.Children.Add(tb);
            }

            if (errCount > 0)
            {
                ValidationSummaryText.Text = $"发现 {errCount} 个错误、{warnCount} 条提示（请先修复错误后再保存）。";
                ValidationSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeDanger");
                SaveButton.IsEnabled = false;
            }
            else
            {
                ValidationSummaryText.Text = $"无错误，有 {warnCount} 条提示（可直接保存）。";
                ValidationSummaryText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeWarning");
                SaveButton.IsEnabled = true;
            }
        }

        private void RebuildUrlPanel(StackPanel panel, List<UrlEntry> list, bool isProd)
        {
            panel.Children.Clear();
            if (list.Count == 0)
            {
                panel.Children.Add(new TextBlock
                {
                    Text = isProd ? "尚未添加生产链接。" : "尚未添加测试链接。",
                    Style = (Style)FindResource("MutedText"),
                    Margin = new Thickness(0, 4, 0, 2)
                });
                return;
            }

            for (int i = 0; i < list.Count; i++)
            {
                int index = i;
                UrlEntry entry = list[i];

                var row = new Grid { Margin = new Thickness(0, 0, 0, 8) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(170) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var labelBox = new TextBox { Text = entry.Label ?? string.Empty, ToolTip = "显示名称" };
                labelBox.TextChanged += (s, e) => { entry.Label = labelBox.Text; RefreshValidation(); };
                Grid.SetColumn(labelBox, 0);
                row.Children.Add(labelBox);

                var urlBox = new TextBox
                {
                    Text = entry.Url ?? string.Empty,
                    ToolTip = isProd ? "完整生产环境 URL" : "完整测试环境 URL",
                    FontFamily = new FontFamily("Consolas, Microsoft YaHei UI")
                };
                urlBox.TextChanged += (s, e) => { entry.Url = urlBox.Text; RefreshValidation(); };
                Grid.SetColumn(urlBox, 2);
                row.Children.Add(urlBox);

                var ops = BuildReorderButtons(
                    index,
                    list.Count,
                    () => { MoveItem(list, index, -1); RebuildUrlPanel(panel, list, isProd); RefreshValidation(); },
                    () => { MoveItem(list, index, 1); RebuildUrlPanel(panel, list, isProd); RefreshValidation(); },
                    () => { list.RemoveAt(index); RebuildUrlPanel(panel, list, isProd); PruneSceneActionIds(); if (!isProd) RebuildScenesPanel(); RefreshValidation(); });
                Grid.SetColumn(ops, 3);
                row.Children.Add(ops);

                panel.Children.Add(row);
            }
        }

        private void RebuildFoldersPanel()
        {
            FoldersPanel.Children.Clear();
            if (_folders.Count == 0)
            {
                FoldersPanel.Children.Add(new TextBlock
                {
                    Text = "尚未添加目录。",
                    Style = (Style)FindResource("MutedText"),
                    Margin = new Thickness(0, 4, 0, 2)
                });
                return;
            }

            for (int i = 0; i < _folders.Count; i++)
            {
                int index = i;
                FolderEntry entry = _folders[i];

                var row = new Grid { Margin = new Thickness(0, 0, 0, 8) };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var labelBox = new TextBox { Text = entry.Label ?? string.Empty, ToolTip = "目录名称" };
                labelBox.TextChanged += (s, e) => { entry.Label = labelBox.Text; RefreshValidation(); };
                Grid.SetColumn(labelBox, 0);
                row.Children.Add(labelBox);

                var pathBox = new TextBox
                {
                    Text = entry.Path ?? string.Empty,
                    ToolTip = "目录绝对路径",
                    FontFamily = new FontFamily("Consolas, Microsoft YaHei UI")
                };
                pathBox.TextChanged += (s, e) => { entry.Path = pathBox.Text; RefreshValidation(); };
                Grid.SetColumn(pathBox, 2);
                row.Children.Add(pathBox);

                var browseBtn = new Button
                {
                    Content = "浏览…",
                    Style = (Style)FindResource("SmallButton"),
                    Margin = new Thickness(8, 0, 0, 0)
                };
                browseBtn.Click += (s, e) =>
                {
                    var dlg = new OpenFolderDialog { Title = "选择项目目录" };
                    if (System.IO.Directory.Exists(entry.Path)) dlg.InitialDirectory = entry.Path;
                    if (dlg.ShowDialog(this) == true)
                    {
                        pathBox.Text = dlg.FolderName;
                        if (string.IsNullOrWhiteSpace(labelBox.Text))
                            labelBox.Text = System.IO.Path.GetFileName(dlg.FolderName.TrimEnd('\\'));
                    }
                };
                Grid.SetColumn(browseBtn, 3);
                row.Children.Add(browseBtn);

                var ops = BuildReorderButtons(
                    index,
                    _folders.Count,
                    () => { MoveItem(_folders, index, -1); RebuildFoldersPanel(); RefreshValidation(); },
                    () => { MoveItem(_folders, index, 1); RebuildFoldersPanel(); RefreshValidation(); },
                    () => { _folders.RemoveAt(index); RebuildFoldersPanel(); PruneSceneActionIds(); RebuildScenesPanel(); RefreshValidation(); });
                Grid.SetColumn(ops, 4);
                row.Children.Add(ops);

                FoldersPanel.Children.Add(row);
            }
        }

        private void RebuildToolsPanel()
        {
            ToolsPanel.Children.Clear();
            if (_tools.Count == 0)
            {
                ToolsPanel.Children.Add(new TextBlock
                {
                    Text = "尚未添加本地工具。",
                    Style = (Style)FindResource("MutedText"),
                    Margin = new Thickness(0, 4, 0, 2)
                });
                return;
            }

            for (int i = 0; i < _tools.Count; i++)
            {
                int index = i;
                ToolEntry entry = _tools[i];

                var card = new Border
                {
                    CornerRadius = new CornerRadius(6),
                    BorderThickness = new Thickness(1),
                    Padding = new Thickness(10, 8, 10, 8),
                    Margin = new Thickness(0, 0, 0, 8)
                };
                card.SetResourceReference(Border.BackgroundProperty, "ThemeWindowBg");
                card.SetResourceReference(Border.BorderBrushProperty, "ThemeCardBorder");

                var stack = new StackPanel();
                var topRow = new Grid { Margin = new Thickness(0, 0, 0, 6) };
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                topRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                var labelBox = new TextBox { Text = entry.Label ?? string.Empty, ToolTip = "工具名称" };
                labelBox.TextChanged += (s, e) => { entry.Label = labelBox.Text; RefreshValidation(); };
                Grid.SetColumn(labelBox, 0);
                topRow.Children.Add(labelBox);

                var exeBox = new TextBox
                {
                    Text = entry.Exe ?? string.Empty,
                    ToolTip = "可执行文件绝对路径（.exe）",
                    FontFamily = new FontFamily("Consolas, Microsoft YaHei UI")
                };
                exeBox.TextChanged += (s, e) => { entry.Exe = exeBox.Text; RefreshValidation(); };
                Grid.SetColumn(exeBox, 2);
                topRow.Children.Add(exeBox);

                var browseBtn = new Button
                {
                    Content = "浏览…",
                    Style = (Style)FindResource("SmallButton"),
                    Margin = new Thickness(8, 0, 0, 0)
                };
                browseBtn.Click += (s, e) =>
                {
                    var dlg = new OpenFileDialog
                    {
                        Title = "选择可执行文件",
                        Filter = "可执行程序 (*.exe)|*.exe|所有文件 (*.*)|*.*"
                    };
                    if (dlg.ShowDialog(this) == true)
                    {
                        exeBox.Text = dlg.FileName;
                        if (string.IsNullOrWhiteSpace(labelBox.Text))
                            labelBox.Text = System.IO.Path.GetFileNameWithoutExtension(dlg.FileName);
                    }
                };
                Grid.SetColumn(browseBtn, 3);
                topRow.Children.Add(browseBtn);

                var ops = BuildReorderButtons(
                    index,
                    _tools.Count,
                    () => { MoveItem(_tools, index, -1); RebuildToolsPanel(); RefreshValidation(); },
                    () => { MoveItem(_tools, index, 1); RebuildToolsPanel(); RefreshValidation(); },
                    () => { _tools.RemoveAt(index); RebuildToolsPanel(); PruneSceneActionIds(); RebuildScenesPanel(); RefreshValidation(); });
                Grid.SetColumn(ops, 4);
                topRow.Children.Add(ops);

                stack.Children.Add(topRow);

                var argsRow = new Grid();
                argsRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
                argsRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
                argsRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

                argsRow.Children.Add(new TextBlock
                {
                    Text = "参数（每行一个，可选）",
                    Style = (Style)FindResource("MutedText"),
                    VerticalAlignment = VerticalAlignment.Center
                });

                var argsBox = new TextBox
                {
                    Text = entry.Args != null ? string.Join(Environment.NewLine, entry.Args) : string.Empty,
                    AcceptsReturn = true,
                    MinHeight = 32,
                    MaxHeight = 84,
                    VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                    VerticalContentAlignment = VerticalAlignment.Top,
                    FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                    ToolTip = "每行一个独立参数（保留空格，不走 shell 命令拼接）"
                };
                argsBox.TextChanged += (s, e) =>
                {
                    entry.Args = (argsBox.Text ?? string.Empty)
                        .Split(new[] { "\r\n", "\n" }, StringSplitOptions.None)
                        .Where(line => line.Length > 0)
                        .ToList();
                    RefreshValidation();
                };
                Grid.SetColumn(argsBox, 2);
                argsRow.Children.Add(argsBox);

                stack.Children.Add(argsRow);
                card.Child = stack;
                ToolsPanel.Children.Add(card);
            }
        }

        private StackPanel BuildReorderButtons(int index, int count, Action onUp, Action onDown, Action onDelete)
        {
            var sp = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(6, 0, 0, 0) };

            var upBtn = new Button
            {
                Content = "↑",
                Style = (Style)FindResource("SmallButton"),
                Padding = new Thickness(7, 4, 7, 4),
                IsEnabled = index > 0,
                ToolTip = "上移"
            };
            upBtn.Click += (s, e) => onUp();
            sp.Children.Add(upBtn);

            var downBtn = new Button
            {
                Content = "↓",
                Style = (Style)FindResource("SmallButton"),
                Padding = new Thickness(7, 4, 7, 4),
                Margin = new Thickness(4, 0, 0, 0),
                IsEnabled = index < count - 1,
                ToolTip = "下移"
            };
            downBtn.Click += (s, e) => onDown();
            sp.Children.Add(downBtn);

            var delBtn = new Button
            {
                Content = "删除",
                Style = (Style)FindResource("SmallButton"),
                Margin = new Thickness(4, 0, 0, 0)
            };
            delBtn.SetResourceReference(Button.ForegroundProperty, "ThemeDanger");
            delBtn.Click += (s, e) => onDelete();
            sp.Children.Add(delBtn);

            return sp;
        }

        private static void MoveItem<T>(List<T> list, int index, int delta)
        {
            int target = index + delta;
            if (index < 0 || index >= list.Count || target < 0 || target >= list.Count) return;
            T item = list[index];
            list.RemoveAt(index);
            list.Insert(target, item);
        }

        private string GetSelectedNoteTag()
        {
            if (NoteTypeCombo.SelectedItem is ComboBoxItem item && item.Tag is string tag)
                return tag;
            return "none";
        }

        private void UpdateNoteFieldVisibility()
        {
            string tag = GetSelectedNoteTag();
            bool isNone = tag == "none";
            bool isObsidian = tag == "obsidian";

            NoteLabelBox.IsEnabled = !isNone;
            NotePathBox.IsEnabled = !isNone;
            NoteVaultLabel.Visibility = isObsidian ? Visibility.Visible : Visibility.Collapsed;
            NoteVaultBox.Visibility = isObsidian ? Visibility.Visible : Visibility.Collapsed;
            BrowseNoteBtn.Visibility = tag == "file" ? Visibility.Visible : Visibility.Collapsed;
            NotePathLabel.Text = isObsidian ? "库内相对路径" : "本地文件绝对路径";
        }

        private void Field_Changed(object sender, TextChangedEventArgs e) => ScheduleValidation();

        private void NoteTypeCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_isInitializing) return;
            UpdateNoteFieldVisibility();
            PruneSceneActionIds();
            RebuildScenesPanel();
            RefreshValidation();
        }

        private void BrowseNoteBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择本地笔记文件",
                Filter = "Markdown 与文本 (*.md;*.markdown;*.txt)|*.md;*.markdown;*.txt|所有文件 (*.*)|*.*"
            };
            if (dlg.ShowDialog(this) == true)
            {
                NotePathBox.Text = dlg.FileName;
                if (string.IsNullOrWhiteSpace(NoteLabelBox.Text))
                    NoteLabelBox.Text = System.IO.Path.GetFileName(dlg.FileName);
            }
        }

        private void AddTestUrl_Click(object sender, RoutedEventArgs e)
        {
            _testUrls.Add(new UrlEntry { Id = NewChildId("test"), Label = string.Empty, Url = "https://" });
            RebuildUrlPanel(TestUrlsPanel, _testUrls, isProd: false);
            RebuildScenesPanel();
            RefreshValidation();
        }

        private void AddProdUrl_Click(object sender, RoutedEventArgs e)
        {
            _prodUrls.Add(new UrlEntry { Id = NewChildId("prod"), Label = string.Empty, Url = "https://" });
            RebuildUrlPanel(ProdUrlsPanel, _prodUrls, isProd: true);
            RefreshValidation();
        }

        private void AddFolder_Click(object sender, RoutedEventArgs e)
        {
            _folders.Add(new FolderEntry { Id = NewChildId("folder"), Label = string.Empty, Path = string.Empty });
            RebuildFoldersPanel();
            RebuildScenesPanel();
            RefreshValidation();
        }

        private void AddTool_Click(object sender, RoutedEventArgs e)
        {
            _tools.Add(new ToolEntry { Id = NewChildId("tool"), Label = string.Empty, Exe = string.Empty, Args = new List<string>() });
            RebuildToolsPanel();
            RebuildScenesPanel();
            RefreshValidation();
        }

        private void PruneSceneActionIds()
        {
            var validIds = new HashSet<string>(GetSceneActionOptions().Select(o => o.Key), StringComparer.OrdinalIgnoreCase);
            foreach (SceneConfig scene in _scenes)
            {
                scene.ActionIds?.RemoveAll(id => !validIds.Contains((id ?? string.Empty).Trim()));
            }
        }

        private void SaveButton_Click(object sender, RoutedEventArgs e)
        {
            ProjectConfig candidate = BuildProject();
            WorkspaceLauncher.Core.ValidationResult result = ConfigValidator.ValidateProject(candidate, _otherProjectIds, productionHosts: App.Settings.ProductionHosts);
            if (_fullValidator != null)
            {
                WorkspaceLauncher.Core.ValidationResult full = _fullValidator(candidate);
                if (full != null)
                {
                    foreach (ValidationIssue issue in full.Issues)
                    {
                        if (!result.Issues.Any(i => i.Field == issue.Field && i.Message == issue.Message && i.ProjectId == issue.ProjectId))
                            result.Issues.Add(issue);
                    }
                }
            }
            RefreshValidation();

            if (result.HasErrors)
            {
                MessageBox.Show(this, "请先修复标红的校验错误再保存。", "校验未通过",
                    MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }

            // testUrls 保存前二次核对：把所有测试链接主机列出来让用户确认均非生产环境
            if (candidate.TestUrls != null && candidate.TestUrls.Count > 0)
            {
                var hosts = new List<string>();
                foreach (UrlEntry entry in candidate.TestUrls)
                {
                    if (entry == null) continue;
                    if (ConfigValidator.TryValidateHttpUrl(entry.Url, out Uri uri, out _)
                        && !hosts.Contains(uri.Host.ToLowerInvariant()))
                        hosts.Add(uri.Host.ToLowerInvariant());
                }
                if (hosts.Count > 0)
                {
                    MessageBoxResult check = MessageBox.Show(
                        this,
                        "保存前请再次核对以下测试链接主机，确认均不属于生产环境：\n\n" + string.Join("\n", hosts)
                            + "\n\n如确认无误点「确定」继续保存；否则点「取消」返回修改。",
                        "测试链接主机二次核对",
                        MessageBoxButton.OKCancel,
                        MessageBoxImage.Warning,
                        MessageBoxResult.Cancel);
                    if (check != MessageBoxResult.OK) return;
                }
            }

            candidate.EnsureChildIds();
            ResultProject = candidate;
            DialogResult = true;
        }
    }
}
