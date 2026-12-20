using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Xml;
using DuckLens.Core;
using DuckLens.Core.Engine;
using DuckLens.Core.Export;
using DuckLens.Core.Persistence;
using DuckLens.Views;
using ICSharpCode.AvalonEdit;
using ICSharpCode.AvalonEdit.Highlighting;
using ICSharpCode.AvalonEdit.Highlighting.Xshd;
using Microsoft.Win32;

namespace DuckLens
{
    public partial class MainWindow : Window
    {
        /// <summary>单页行包装器：避免 DataTable 对含特殊字符列名的绑定异常。</summary>
        public sealed class ResultRowItem
        {
            public string[] Cells { get; }

            public ResultRowItem(string[] cells)
            {
                Cells = cells ?? Array.Empty<string>();
            }

            public string this[int index]
            {
                get
                {
                    if (index < 0 || index >= Cells.Length) return string.Empty;
                    return Cells[index] ?? "(NULL)";
                }
            }
        }

        private sealed class QueryTabState
        {
            public TabItem TabItem { get; set; }
            public TextBlock TitleBlock { get; set; }
            public TextEditor Editor { get; set; }
            public string Title { get; set; }
        }

        private readonly DuckSession _session;
        private readonly QueryRunner _runner;
        private readonly List<QueryTabState> _tabs = new List<QueryTabState>();
        private readonly IHighlightingDefinition _lightSqlHighlight;
        private readonly IHighlightingDefinition _darkSqlHighlight;

        private CancellationTokenSource _activeCts;
        private QueryResultPage _currentResult;
        /// <summary>与 _currentResult 严格配套的 SQL（仅在查询成功后更新）。</summary>
        private string _resultSql = string.Empty;
        private Task _runningTask;
        private bool _closing;
        private bool _allowClose;
        private int _tabSeq = 1;
        private int _pageSize = 2000;
        private bool _busy;
        private bool _loadingUi = true;
        private bool _lastAttachCancelled;
        private bool _hasResultForShortcuts;

        private const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        public MainWindow(string[] startupArgs = null)
        {
            InitializeComponent();

            _session = new DuckSession(App.TempDir);
            _runner = new QueryRunner(_session);
            _lightSqlHighlight = LoadEmbeddedHighlighting("DuckLens.Assets.SqlLight.xshd");
            _darkSqlHighlight = LoadEmbeddedHighlighting("DuckLens.Assets.SqlDark.xshd");

            _pageSize = App.Settings.DefaultPageSize;
            AllTextToggle.IsChecked = App.Settings.DefaultAllText;
            SelectPageSizeCombo(_pageSize);
            UpdateThemeButton();

            AddQueryTab("查询 1", "-- 欢迎使用 DuckLens（纯离线 · 源文件严格只读）\r\n-- 1. 拖入任意 CSV / TSV / XLSX / Parquet / JSON 文件到窗口\r\n-- 2. 自动分配短表名 t1 / t2，双击左侧字段快速插入\r\n-- 3. 按 Ctrl+Enter 或 F5 执行 SQL（支持选中片段执行）\r\n\r\nSELECT 'DuckLens Ready' AS status, version() AS duckdb_version;");
            _loadingUi = false;

            if (startupArgs != null && startupArgs.Length > 0)
            {
                string sessionArg = startupArgs.FirstOrDefault(a =>
                    !string.IsNullOrWhiteSpace(a) && File.Exists(a)
                    && a.EndsWith(".ducklens.json", StringComparison.OrdinalIgnoreCase));
                if (sessionArg != null)
                {
                    Loaded += async (_, __) => await OpenSessionFileAsync(sessionArg, confirmReplace: false);
                }
                else
                {
                    var files = startupArgs.Where(a => !string.IsNullOrWhiteSpace(a) && File.Exists(a) && FileLoader.IsSupportedExtension(a)).ToArray();
                    if (files.Length > 0)
                    {
                        Loaded += async (_, __) => await AttachFilesAsync(files);
                    }
                }
            }
        }

        protected override void OnSourceInitialized(EventArgs e)
        {
            base.OnSourceInitialized(e);
            ApplyWindowTitleBarTheme();
        }

        /// <summary>按当前主题切换标题栏深浅（DWMWA_USE_IMMERSIVE_DARK_MODE）。</summary>
        private void ApplyWindowTitleBarTheme()
        {
            try
            {
                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                if (hwnd == IntPtr.Zero) return;
                int dark = IsDark ? 1 : 0;
                DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ref dark, sizeof(int));
            }
            catch { }
        }

        protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
        {
            // 后台挂接/查询/导出仍在运行时延迟关闭：取消任务并等待（最多 5 秒）后再释放会话
            if (!_allowClose && _runningTask != null && !_runningTask.IsCompleted)
            {
                e.Cancel = true;
                StartDelayedClose();
                return;
            }
            base.OnClosing(e);
        }

        private async void StartDelayedClose()
        {
            if (_closing) return;
            _closing = true;
            SetStatus("正在等待后台任务结束…");
            CancelActiveWork();
            bool finished = true;
            try
            {
                var task = _runningTask;
                if (task != null)
                {
                    Task completed = await Task.WhenAny(task, Task.Delay(5000));
                    finished = ReferenceEquals(completed, task);
                }
            }
            catch { finished = false; }
            if (!Dispatcher.HasShutdownStarted)
            {
                // 仅当后台任务已真正结束才释放原生连接；否则由 DuckSession.Dispose 内部串行闸门兜底，
                // 绝不在任务仍访问连接时并发释放（避免 access violation）
                _allowClose = true;
                Close();
            }
        }

        protected override void OnClosed(EventArgs e)
        {
            CancelActiveWork();
            // DuckSession.Dispose 内部会等待操作闸门（最多 5 秒），拿不到闸门时不释放连接，
            // 避免与仍在运行的后台查询并发访问原生连接导致进程崩溃
            try { _session?.Dispose(); } catch { }
            base.OnClosed(e);
        }

        /// <summary>统一登记当前后台任务，供关闭窗口时等待其结束。</summary>
        private async Task<T> RunInBackgroundAsync<T>(Func<T> work)
        {
            Task<T> task = Task.Run(work);
            _runningTask = task;
            try { return await task; }
            finally
            {
                if (ReferenceEquals(_runningTask, task)) _runningTask = null;
            }
        }

        // ---------------- 主题与高亮 ----------------

        private static IHighlightingDefinition LoadEmbeddedHighlighting(string resourceName)
        {
            try
            {
                using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(resourceName))
                {
                    if (stream == null) return null;
                    using (var reader = XmlReader.Create(stream))
                        return HighlightingLoader.Load(reader, HighlightingManager.Instance);
                }
            }
            catch (Exception ex)
            {
                Log.Error("加载 SQL 高亮失败: " + resourceName, ex);
                return null;
            }
        }

        private bool IsDark => string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase);

        private void ApplyEditorTheme(TextEditor editor)
        {
            if (editor == null) return;
            var theme = Theme.Get(App.Settings.Theme);
            editor.Background = FreezeBrush(theme.EditorBg);
            editor.Foreground = FreezeBrush(theme.EditorFg);
            editor.LineNumbersForeground = FreezeBrush(theme.EditorLineNumFg);
            editor.TextArea.TextView.CurrentLineBackground = FreezeBrush(theme.EditorCurrentLineBg);
            editor.TextArea.SelectionBrush = FreezeBrush(theme.EditorSelectionBg);
            editor.TextArea.SelectionForeground = null;
            editor.SyntaxHighlighting = IsDark ? _darkSqlHighlight : _lightSqlHighlight;
        }

        private static SolidColorBrush FreezeBrush(string hex)
        {
            var color = (Color)ColorConverter.ConvertFromString(hex);
            var brush = new SolidColorBrush(color);
            brush.Freeze();
            return brush;
        }

        private void Theme_Click(object sender, RoutedEventArgs e)
        {
            App.Settings.Theme = IsDark ? "light" : "dark";
            App.ApplyTheme(Theme.Get(App.Settings.Theme));
            foreach (var tab in _tabs) ApplyEditorTheme(tab.Editor);
            UpdateThemeButton();
            ApplyWindowTitleBarTheme();
            RefreshSchemaTree();
            App.SaveSettings();
        }

        private void UpdateThemeButton()
        {
            ThemeButton.Content = IsDark ? "浅色模式" : "深色模式";
        }

        private void AllTextToggle_Click(object sender, RoutedEventArgs e)
        {
            App.Settings.DefaultAllText = AllTextToggle.IsChecked == true;
            App.SaveSettings();
            SetStatus(App.Settings.DefaultAllText
                ? "默认「全文本读」已开启（CSV/TSV 全文本与 Excel 文本格式单元格可完整保留前导零与长单号）。"
                : "默认「全文本读」已关闭（新挂接文件将自动推断数值/日期类型）。");
        }

        // ---------------- 多标签 SQL 编辑器 ----------------

        private QueryTabState CurrentTab => _tabs.FirstOrDefault(t => t.TabItem == EditorTabs.SelectedItem);

        private QueryTabState AddQueryTab(string title, string initialSql = "")
        {
            var editor = new TextEditor
            {
                FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                FontSize = 13.5,
                ShowLineNumbers = true,
                WordWrap = false,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                Text = initialSql ?? string.Empty,
                Padding = new Thickness(6)
            };
            editor.Options.HighlightCurrentLine = true;
            editor.Options.ConvertTabsToSpaces = true;
            editor.Options.IndentationSize = 4;
            ApplyEditorTheme(editor);

            var titleBlock = new TextBlock { Text = title, FontSize = 12, Margin = new Thickness(0, 0, 6, 0) };
            var closeBtn = new Button
            {
                Content = "×",
                FontSize = 11,
                Width = 18,
                Height = 18,
                Padding = new Thickness(0),
                BorderThickness = new Thickness(0),
                Background = Brushes.Transparent,
                Foreground = new SolidColorBrush(Colors.Gray),
                Cursor = Cursors.Hand,
                ToolTip = "关闭标签"
            };

            var headerPanel = new StackPanel { Orientation = Orientation.Horizontal };
            headerPanel.Children.Add(titleBlock);
            headerPanel.Children.Add(closeBtn);

            var tabItem = new TabItem { Header = headerPanel, Content = editor };
            var state = new QueryTabState
            {
                TabItem = tabItem,
                TitleBlock = titleBlock,
                Editor = editor,
                Title = title
            };
            closeBtn.Click += (_, __) => CloseQueryTab(state);

            _tabs.Add(state);
            EditorTabs.Items.Add(tabItem);
            EditorTabs.SelectedItem = tabItem;
            return state;
        }

        private void CloseQueryTab(QueryTabState state)
        {
            if (_tabs.Count <= 1)
            {
                state.Editor.Text = string.Empty;
                return;
            }
            _tabs.Remove(state);
            EditorTabs.Items.Remove(state.TabItem);
        }

        private void NewTab_Click(object sender, RoutedEventArgs e)
        {
            AddQueryTab("查询 " + (++_tabSeq));
        }

        private void EditorTabs_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            CurrentTab?.Editor?.Focus();
        }

        private void InsertTextAtCursor(string snippet)
        {
            var tab = CurrentTab ?? AddQueryTab("查询 " + (++_tabSeq));
            int offset = tab.Editor.SelectionStart;
            int len = tab.Editor.SelectionLength;
            tab.Editor.Document.Replace(offset, len, snippet);
            tab.Editor.CaretOffset = offset + snippet.Length;
            tab.Editor.Focus();
        }

        private void OpenSqlInTab(string title, string sql, bool runImmediately)
        {
            var tab = AddQueryTab(title + " " + (++_tabSeq), sql);
            EditorTabs.SelectedItem = tab.TabItem;
            if (runImmediately)
            {
                if (_busy)
                {
                    SetStatus("当前有任务正在执行，已插入 SQL，请等待任务结束后点击「执行」。");
                    return;
                }
                _ = ExecuteSqlAsync(sql, 0);
            }
        }

        // ---------------- 文件挂接与拖放 ----------------

        private void Window_DragOver(object sender, DragEventArgs e)
        {
            if (e.Data.GetDataPresent(DataFormats.FileDrop))
            {
                e.Effects = DragDropEffects.Copy;
                DropOverlay.Visibility = Visibility.Visible;
            }
            else
            {
                e.Effects = DragDropEffects.None;
            }
            e.Handled = true;
        }

        private void Window_DragLeave(object sender, DragEventArgs e)
        {
            DropOverlay.Visibility = Visibility.Collapsed;
        }

        private async void Window_Drop(object sender, DragEventArgs e)
        {
            DropOverlay.Visibility = Visibility.Collapsed;
            if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
            var files = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (files == null || files.Length == 0) return;
            // 拖入 .ducklens.json 会话文件时直接打开会话，而不是当普通 JSON 数据挂接
            string sessionFile = files.FirstOrDefault(f =>
                !string.IsNullOrWhiteSpace(f) && File.Exists(f) && f.EndsWith(".ducklens.json", StringComparison.OrdinalIgnoreCase));
            if (sessionFile != null && files.Length == 1)
            {
                await OpenSessionFileAsync(sessionFile, confirmReplace: true);
                return;
            }
            await AttachFilesAsync(files.Where(f =>
                !f.EndsWith(".ducklens.json", StringComparison.OrdinalIgnoreCase)).ToArray());
        }

        private async void AddFile_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择要挂接的本地数据文件",
                Multiselect = true,
                Filter = "全部支持格式|*.csv;*.tsv;*.xlsx;*.xlsm;*.parquet;*.json;*.jsonl;*.ndjson|" +
                         "Excel 工作簿|*.xlsx;*.xlsm|" +
                         "CSV / TSV|*.csv;*.tsv|" +
                         "Parquet|*.parquet|" +
                         "JSON / JSONL|*.json;*.jsonl;*.ndjson|" +
                         "所有文件|*.*"
            };
            if (!string.IsNullOrEmpty(App.Settings.LastOpenDir) && Directory.Exists(App.Settings.LastOpenDir))
                dlg.InitialDirectory = App.Settings.LastOpenDir;

            if (dlg.ShowDialog(this) != true) return;
            try { App.Settings.LastOpenDir = Path.GetDirectoryName(dlg.FileName); App.SaveSettings(); } catch { }
            await AttachFilesAsync(dlg.FileNames);
        }

        private async Task AttachFilesAsync(IEnumerable<string> paths)
        {
            if (_busy)
            {
                MessageBox.Show(this, "当前有任务正在执行，请等待完成或先点击停止。", "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            AttachedTable lastAttached = null;
            _lastAttachCancelled = false;
            var warnings = new List<string>();
            bool defaultAllText = AllTextToggle.IsChecked == true;
            string defaultEnc = App.Settings.DefaultEncoding ?? "auto";

            // 整批挂接共用一个 CTS：点“停止”后立即中断当前文件并退出后续文件，_busy 仅在整批结束时释放
            using (var cts = new CancellationTokenSource())
            {
                _activeCts = cts;
                SetBusy(true, "准备挂接文件…");
                try
                {
                    foreach (var rawPath in paths)
                    {
                        if (cts.IsCancellationRequested) { _lastAttachCancelled = true; break; }
                        if (string.IsNullOrWhiteSpace(rawPath) || !File.Exists(rawPath)) continue;
                        try
                        {
                            SourceFormat format = FileLoader.DetectFormat(rawPath);
                            var sheetsToLoad = new List<string> { null };
                            bool allTextForFile = defaultAllText;

                            if (format == SourceFormat.Excel)
                            {
                                SetBusy(true, "正在读取 Excel 工作表目录：" + Path.GetFileName(rawPath) + " …");
                                var sheets = await RunInBackgroundAsync(() => ExcelBridge.ListSheets(rawPath));
                                if (cts.IsCancellationRequested) break;

                                if (sheets.Count > 1)
                                {
                                    var picker = new SheetPickerDialog(rawPath, sheets, defaultAllText) { Owner = this };
                                    if (picker.ShowDialog() != true) continue;
                                    sheetsToLoad = picker.SelectedSheets;
                                    allTextForFile = picker.AllText;
                                }
                                else if (sheets.Count == 1)
                                {
                                    sheetsToLoad[0] = sheets[0].Name;
                                }
                            }

                            foreach (var sheet in sheetsToLoad)
                            {
                                if (cts.IsCancellationRequested) break;
                                SetBusy(true, "正在挂接 " + Path.GetFileName(rawPath) + " …");
                                var opt = new AttachOptions
                                {
                                    AllText = allTextForFile,
                                    EncodingName = defaultEnc,
                                    SheetName = sheet
                                };
                                var attached = await RunInBackgroundAsync(() =>
                                    _session.AttachFile(rawPath, opt, msg => Dispatcher.BeginInvoke(new Action(() => SetStatus(msg))), cts.Token));
                                lastAttached = attached;
                                if (!string.IsNullOrEmpty(attached.Warning) && !warnings.Contains(attached.Warning))
                                    warnings.Add(attached.Warning);
                            }
                        }
                        catch (OperationCanceledException)
                        {
                            _lastAttachCancelled = true;
                            SetStatus("已取消挂接。");
                            break;
                        }
                        catch (FriendlyException ex)
                        {
                            SetStatus(ex.Message);
                            MessageBox.Show(this, ex.Message, "挂接失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                        }
                        catch (Exception ex)
                        {
                            Log.Error("挂接文件失败: " + rawPath, ex);
                            SetStatus("挂接失败：" + ex.Message);
                            MessageBox.Show(this, "挂接失败：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Error);
                        }
                    }
                    if (cts.IsCancellationRequested) _lastAttachCancelled = true;
                }
                finally
                {
                    _activeCts = null;
                    SetBusy(false, null);
                }
            }

            RefreshSchemaTree();
            if (lastAttached != null)
            {
                SetStatus($"已挂接 {lastAttached.Alias} · {lastAttached.DisplayName}（{lastAttached.RowCount:N0} 行，{lastAttached.Columns.Count} 列，编码 {lastAttached.EncodingName}）");
                bool cancelled = _lastAttachCancelled;
                // 取消后不再自动改写编辑器或执行预览；编辑器已有用户 SQL 时也不覆盖
                if (!cancelled && _currentResult == null)
                {
                    string previewSql = Core.Templates.ReconcileTemplateBuilder.PreviewTop(lastAttached, 100);
                    bool editorEmpty = CurrentTab == null || string.IsNullOrWhiteSpace(CurrentTab.Editor.Text);
                    if (editorEmpty)
                    {
                        if (CurrentTab != null) CurrentTab.Editor.Text = previewSql;
                        await ExecuteSqlAsync(previewSql, 0);
                    }
                    else
                    {
                        // 新标签页展示预览，保留用户正在编辑的 SQL
                        var tab = AddQueryTab(lastAttached.Alias + " 预览", previewSql);
                        EditorTabs.SelectedItem = tab.TabItem;
                        await ExecuteSqlAsync(previewSql, 0);
                    }
                }
            }
            if (warnings.Count > 0)
            {
                MessageBox.Show(this, string.Join("\n\n", warnings), "挂接提示", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }

        // ---------------- 左侧表结构树 ----------------

        private void RefreshSchemaTree()
        {
            var tables = _session.Tables;
            SchemaTree.Items.Clear();
            EmptyTreeHint.Visibility = tables.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
            TableSummaryText.Text = $"{tables.Count} 张表 · {tables.Sum(t => t.RowCount):N0} 行";

            foreach (var t in tables)
            {
                var tableNode = new TreeViewItem
                {
                    Tag = t,
                    IsExpanded = tables.Count <= 4,
                    ToolTip = $"{t.FilePath}\n类型：{t.FormatLabel} · 编码：{t.EncodingName} · 全文本：{(t.AllText ? "是" : "否")}\n挂接为：{(t.IsMaterializedTable ? "离线会话表" : "只读视图")}" + (string.IsNullOrEmpty(t.Warning) ? string.Empty : "\n⚠ " + t.Warning),
                    ContextMenu = BuildTableContextMenu(t)
                };

                var header = new StackPanel { Orientation = Orientation.Vertical, Margin = new Thickness(0, 2, 0, 2) };
                var line1 = new StackPanel { Orientation = Orientation.Horizontal };
                var aliasText = new TextBlock
                {
                    Text = t.Alias,
                    FontWeight = FontWeights.Bold,
                    FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                    Margin = new Thickness(0, 0, 6, 0)
                };
                aliasText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeAccent");
                line1.Children.Add(aliasText);
                line1.Children.Add(new TextBlock
                {
                    Text = t.DisplayName,
                    FontWeight = FontWeights.SemiBold,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                    MaxWidth = 175
                });
                var line2 = new TextBlock
                {
                    Text = $"{t.FormatLabel} · {t.RowCount:N0} 行 · {t.Columns.Count} 列 · {(t.AllText ? "全文本" : "推断")}" + (string.IsNullOrEmpty(t.Warning) ? string.Empty : " · ⚠ 精度提示"),
                    FontSize = 11
                };
                line2.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                header.Children.Add(line1);
                header.Children.Add(line2);
                tableNode.Header = header;

                foreach (var col in t.Columns)
                {
                    var colNode = new TreeViewItem
                    {
                        Tag = Tuple.Create(t, col),
                        ContextMenu = BuildColumnContextMenu(t, col),
                        ToolTip = $"{t.Alias}.{col.Name} ({col.DataType}) — 双击插入 SQL，右键查看数据画像"
                    };
                    var colHeader = new StackPanel { Orientation = Orientation.Horizontal };
                    colHeader.Children.Add(new TextBlock
                    {
                        Text = col.Name,
                        FontFamily = new FontFamily("Consolas, Microsoft YaHei UI"),
                        FontSize = 12
                    });
                    var typeText = new TextBlock
                    {
                        Text = "  " + col.DataType,
                        FontSize = 10.5,
                        VerticalAlignment = VerticalAlignment.Center
                    };
                    typeText.SetResourceReference(TextBlock.ForegroundProperty, "ThemeTextMuted");
                    colHeader.Children.Add(typeText);
                    colNode.Header = colHeader;
                    tableNode.Items.Add(colNode);
                }

                SchemaTree.Items.Add(tableNode);
            }
        }

        private ContextMenu BuildTableContextMenu(AttachedTable t)
        {
            var menu = new ContextMenu();

            var preview = new MenuItem { Header = $"预览前 100 行 ({t.Alias})" };
            preview.Click += (_, __) => OpenSqlInTab(t.Alias + "预览", Core.Templates.ReconcileTemplateBuilder.PreviewTop(t, 100), true);
            menu.Items.Add(preview);

            var summarize = new MenuItem { Header = "全表概况 (SUMMARIZE)" };
            summarize.Click += (_, __) => OpenSqlInTab(t.Alias + "概况", Core.Templates.ReconcileTemplateBuilder.SummarizeTable(t), true);
            menu.Items.Add(summarize);

            var nullAudit = new MenuItem { Header = "全表空值率检查" };
            nullAudit.Click += (_, __) => OpenSqlInTab(t.Alias + "空值", Core.Templates.ReconcileTemplateBuilder.NullRateAudit(t), true);
            menu.Items.Add(nullAudit);

            menu.Items.Add(new Separator());

            var toggleText = new MenuItem { Header = t.AllText ? "切换为「自动推断」重挂" : "切换为「全文本读」重挂" };
            toggleText.Click += async (_, __) => await ReattachTableAsync(t.Alias, !t.AllText, null);
            menu.Items.Add(toggleText);

            if (t.Format == SourceFormat.Csv || t.Format == SourceFormat.Tsv)
            {
                var encMenu = new MenuItem { Header = "切换编码重挂" };
                foreach (var enc in EncodingDetector.SupportedChoices)
                {
                    var item = new MenuItem { Header = enc.ToUpperInvariant() };
                    string chosen = enc;
                    item.Click += async (_, __) => await ReattachTableAsync(t.Alias, t.AllText, chosen);
                    encMenu.Items.Add(item);
                }
                menu.Items.Add(encMenu);
            }

            menu.Items.Add(new Separator());

            var copyAlias = new MenuItem { Header = "复制表别名" };
            copyAlias.Click += (_, __) => CopyToClipboard(t.Alias);
            menu.Items.Add(copyAlias);

            var reveal = new MenuItem { Header = "打开源文件所在目录" };
            reveal.Click += (_, __) =>
            {
                try { Process.Start("explorer.exe", "/select,\"" + t.FilePath + "\""); } catch { }
            };
            menu.Items.Add(reveal);

            var remove = new MenuItem { Header = "移除挂接" };
            remove.Click += (_, __) =>
            {
                if (_busy)
                {
                    SetStatus("当前有查询/挂接等操作正在进行，请先等待完成或点击“停止”后再移除挂接。");
                    return;
                }
                _session.Detach(t.Alias);
                RefreshSchemaTree();
                ClearCurrentResult("表已移除，结果已失效，请重新执行查询。");
                SetStatus($"已移除挂接：{t.Alias}");
            };
            menu.Items.Add(remove);

            return menu;
        }

        private ContextMenu BuildColumnContextMenu(AttachedTable t, ColumnInfo col)
        {
            var menu = new ContextMenu();

            var insert = new MenuItem { Header = "插入列名到编辑器" };
            insert.Click += (_, __) => InsertTextAtCursor(SqlIdentifier.QuoteIfNeeded(col.Name));
            menu.Items.Add(insert);

            var profile = new MenuItem { Header = "列数据画像（Top 10）…" };
            profile.Click += async (_, __) => await ShowColumnProfileAsync(t.Alias, col.Name, col.DataType);
            menu.Items.Add(profile);

            var dup = new MenuItem { Header = "按此列查重" };
            dup.Click += (_, __) =>
                OpenSqlInTab("查重:" + col.Name, Core.Templates.ReconcileTemplateBuilder.DuplicateKeys(t, new[] { col.Name }), true);
            menu.Items.Add(dup);

            var copy = new MenuItem { Header = "复制列名" };
            copy.Click += (_, __) => CopyToClipboard(col.Name);
            menu.Items.Add(copy);

            return menu;
        }

        private async Task ReattachTableAsync(string alias, bool allText, string encodingName)
        {
            if (_busy)
            {
                SetStatus("当前有任务正在执行，请稍候再重挂。");
                return;
            }
            try
            {
                using (var cts = new CancellationTokenSource())
                {
                    _activeCts = cts;
                    SetBusy(true, $"正在重挂 {alias} …");
                    var updated = await RunInBackgroundAsync(() => _session.Reattach(alias, allText, encodingName, null, cts.Token));
                    RefreshSchemaTree();
                    ClearCurrentResult("表已重挂（列类型可能变化），结果已失效，请重新执行查询。");
                    SetStatus($"已重挂 {updated.Alias}（全文本：{(updated.AllText ? "是" : "否")}，编码：{updated.EncodingName}，{updated.RowCount:N0} 行）");
                }
            }
            catch (OperationCanceledException)
            {
                RefreshSchemaTree();
                SetStatus("已取消重挂。");
            }
            catch (Exception ex)
            {
                Log.Error("重挂表失败: " + alias, ex);
                // 重挂失败后后台会恢复原表或移除该项，这里同步刷新左侧树避免显示“幽灵表”
                RefreshSchemaTree();
                MessageBox.Show(this, "重挂失败：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            finally
            {
                _activeCts = null;
                SetBusy(false, null);
            }
        }

        private void SchemaTree_PreviewMouseRightButtonDown(object sender, MouseButtonEventArgs e)
        {
            var item = FindVisualParent<TreeViewItem>(e.OriginalSource as DependencyObject);
            if (item != null) item.Focus();
        }

        private void SchemaTree_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            if (SchemaTree.SelectedItem is TreeViewItem item)
            {
                if (item.Tag is Tuple<AttachedTable, ColumnInfo> pair)
                {
                    InsertTextAtCursor(SqlIdentifier.QuoteIfNeeded(pair.Item2.Name));
                    e.Handled = true;
                }
                else if (item.Tag is AttachedTable table)
                {
                    InsertTextAtCursor(SqlIdentifier.QuoteIfNeeded(table.Alias));
                    e.Handled = true;
                }
            }
        }

        private void ClearTables_Click(object sender, RoutedEventArgs e)
        {
            if (_busy)
            {
                SetStatus("当前有查询/挂接等操作正在进行，请先等待完成或点击“停止”后再清空挂接表。");
                return;
            }
            if (_session.Tables.Count == 0) return;
            if (MessageBox.Show(this, "确认移除全部已挂接的表与视图？（绝不影响源文件）", "确认", MessageBoxButton.YesNo, MessageBoxImage.Question) != MessageBoxResult.Yes)
                return;
            _session.ClearAll();
            RefreshSchemaTree();
            ClearCurrentResult("已清空全部挂接表，结果已失效。");
            SetStatus("已清空全部挂接表。");
        }

        // ---------------- SQL 执行与取消 ----------------

        private async void Run_Click(object sender, RoutedEventArgs e)
        {
            await RunActiveEditorAsync(selectionOnly: false);
        }

        private async void RunSelection_Click(object sender, RoutedEventArgs e)
        {
            await RunActiveEditorAsync(selectionOnly: true);
        }

        private async Task RunActiveEditorAsync(bool selectionOnly)
        {
            var tab = CurrentTab;
            if (tab == null) return;
            string sql = selectionOnly
                ? tab.Editor.SelectedText
                : (!string.IsNullOrWhiteSpace(tab.Editor.SelectedText) ? tab.Editor.SelectedText : tab.Editor.Text);

            if (string.IsNullOrWhiteSpace(sql))
            {
                SetStatus(selectionOnly ? "请先在编辑器中选中一段 SQL。" : "编辑器为空，请输入 SQL 语句。");
                return;
            }
            await ExecuteSqlAsync(sql, 0);
        }

        private async Task ExecuteSqlAsync(string sql, int pageIndex, long? knownTotalRows = null)
        {
            if (_busy) return;
            HideError();

            using (var cts = new CancellationTokenSource())
            {
                _activeCts = cts;
                SetBusy(true, "正在执行 SQL 查询…（可随时点停止取消）");
                try
                {
                    var page = await RunInBackgroundAsync(() =>
                        _runner.ExecutePage(sql, pageIndex, _pageSize, cts.Token, knownTotalRows));
                    // 仅在成功时把 SQL 与结果成对更新，保证翻页/导出/接力始终使用显示中的结果所对应的 SQL
                    _currentResult = page;
                    _resultSql = sql;
                    RenderResult(page);

                    if (pageIndex == 0)
                        TryRecordHistory(sql, (long)page.Elapsed.TotalMilliseconds, page.TotalRows, true);

                    string preHint = page.PreStatementCount > 0 ? $"已执行 {page.PreStatementCount} 条前置语句 · " : string.Empty;
                    SetStatus(page.IsSelectLike
                        ? $"{preHint}查询完成：{page.TotalRows:N0} 行 · 耗时 {page.Elapsed.TotalMilliseconds:N0} ms"
                        : $"{preHint}{page.Message}（耗时 {page.Elapsed.TotalMilliseconds:N0} ms）");
                    UpdateMemoryHint();
                }
                catch (OperationCanceledException)
                {
                    ClearCurrentResult("查询已取消");
                    SetStatus("查询已取消。");
                }
                catch (FriendlyException ex)
                {
                    ClearCurrentResult("查询失败");
                    ShowError(ex.Message);
                    if (pageIndex == 0)
                        TryRecordHistory(sql, 0, 0, false, ex.Message);
                    SetStatus("查询失败，请查看错误信息。");
                }
                catch (Exception ex)
                {
                    ClearCurrentResult("查询失败");
                    Log.Error("执行 SQL 失败", ex);
                    ShowError(ex.Message);
                    if (pageIndex == 0)
                        TryRecordHistory(sql, 0, 0, false, ex.Message);
                    SetStatus("查询失败：" + ex.Message);
                }
                finally
                {
                    _activeCts = null;
                    SetBusy(false, null);
                    UpdateActionButtons();
                }
            }
        }

        private static void TryRecordHistory(string sql, long elapsedMs, long rows, bool success, string error = null)
        {
            try { App.History?.Record(sql, elapsedMs, rows, success, error); }
            catch (Exception ex) { Log.Error("写入查询历史失败（不影响查询结果）", ex); }
        }

        /// <summary>清空当前结果及其配套 SQL，并禁用依赖结果的导出/复制/接力/翻页按钮。</summary>
        private void ClearCurrentResult(string infoText)
        {
            _currentResult = null;
            _resultSql = string.Empty;
            ResultGrid.Columns.Clear();
            ResultGrid.ItemsSource = null;
            ResultInfoText.Text = infoText ?? string.Empty;
            PageInfoText.Text = "0 / 0";
            UpdateActionButtons();
        }

        private void Stop_Click(object sender, RoutedEventArgs e)
        {
            CancelActiveWork();
        }

        private void CancelActiveWork()
        {
            try
            {
                if (_activeCts != null && !_activeCts.IsCancellationRequested)
                {
                    SetStatus("正在中断任务…");
                    _activeCts.Cancel();
                }
            }
            catch { }
        }

        private void RenderResult(QueryResultPage page)
        {
            ResultGrid.Columns.Clear();
            ResultGrid.ItemsSource = null;

            if (!page.IsSelectLike)
            {
                string preHint0 = page.PreStatementCount > 0 ? $" · 含 {page.PreStatementCount} 条前置语句" : string.Empty;
                ResultInfoText.Text = page.Message + $" · {page.Elapsed.TotalMilliseconds:N0} ms" + preHint0;
                PageInfoText.Text = "0 / 0";
                return;
            }

            for (int c = 0; c < page.Columns.Count; c++)
            {
                var col = page.Columns[c];
                var column = new DataGridTextColumn
                {
                    Header = col.Name,
                    Binding = new Binding($"[{c}]") { Mode = BindingMode.OneWay },
                    MinWidth = 70,
                    Width = page.Columns.Count <= 8 ? new DataGridLength(1, DataGridLengthUnitType.Star) : DataGridLength.Auto
                };
                ResultGrid.Columns.Add(column);
            }

            var items = new List<ResultRowItem>(page.Rows.Count);
            foreach (var r in page.Rows) items.Add(new ResultRowItem(r));
            ResultGrid.ItemsSource = items;

            int shown = page.Rows.Count;
            string preHint = page.PreStatementCount > 0 ? $" · 含 {page.PreStatementCount} 条前置语句" : string.Empty;
            ResultInfoText.Text = (page.TotalRows > shown
                ? $"共 {page.TotalRows:N0} 行（当前页 {shown:N0} 行）· {page.Elapsed.TotalMilliseconds:N0} ms"
                : $"共 {page.TotalRows:N0} 行 · {page.Elapsed.TotalMilliseconds:N0} ms") + preHint;
            PageInfoText.Text = page.TotalRows == 0 ? "0 / 0" : $"{page.PageIndex + 1} / {page.TotalPages}";
        }

        // ---------------- 分页 ----------------

        private async void FirstPage_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult != null && _currentResult.HasPrevPage)
                await ExecuteSqlAsync(_resultSql, 0, _currentResult.TotalRows);
        }

        private async void PrevPage_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult != null && _currentResult.HasPrevPage)
                await ExecuteSqlAsync(_resultSql, _currentResult.PageIndex - 1, _currentResult.TotalRows);
        }

        private async void NextPage_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult != null && _currentResult.HasNextPage)
                await ExecuteSqlAsync(_resultSql, _currentResult.PageIndex + 1, _currentResult.TotalRows);
        }

        private async void LastPage_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult != null && _currentResult.HasNextPage)
                await ExecuteSqlAsync(_resultSql, _currentResult.TotalPages - 1, _currentResult.TotalRows);
        }

        private async void PageSizeCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_loadingUi || _busy) return;
            string tag = (PageSizeCombo.SelectedItem as ComboBoxItem)?.Tag as string;
            if (int.TryParse(tag, out int size) && size > 0)
            {
                _pageSize = size;
                App.Settings.DefaultPageSize = size;
                App.SaveSettings();
                if (!string.IsNullOrWhiteSpace(_resultSql) && _currentResult != null && _currentResult.IsSelectLike)
                    await ExecuteSqlAsync(_resultSql, 0);
            }
        }

        private void SelectPageSizeCombo(int size)
        {
            foreach (ComboBoxItem item in PageSizeCombo.Items)
            {
                if (string.Equals(item.Tag as string, size.ToString(), StringComparison.Ordinal))
                {
                    PageSizeCombo.SelectedItem = item;
                    return;
                }
            }
            PageSizeCombo.SelectedIndex = 2; // 2000
        }

        // ---------------- 数据画像 ----------------

        private async Task ShowColumnProfileAsync(string tableAlias, string colName, string dataType)
        {
            if (_busy)
            {
                SetStatus("当前有任务正在执行，请等待完成或先点击停止后再做列画像。");
                return;
            }
            try
            {
                using (var cts = new CancellationTokenSource())
                {
                    _activeCts = cts;
                    SetBusy(true, $"正在计算 {tableAlias}.{colName} 数据画像…");
                    var profile = await RunInBackgroundAsync(() => _runner.ProfileColumn(tableAlias, colName, dataType, 10, cts.Token));
                    var win = new ProfileWindow(profile, sql => OpenSqlInTab("筛选:" + colName, sql, true)) { Owner = this };
                    win.Show();
                    SetStatus($"画像完成：{tableAlias}.{colName}（唯一值 {profile.DistinctCount:N0}，空值 {profile.NullCount:N0}）");
                }
            }
            catch (OperationCanceledException)
            {
                SetStatus("已取消数据画像。");
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "列画像失败：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            finally
            {
                _activeCts = null;
                SetBusy(false, null);
            }
        }

        private void ProfileResultColumn_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult == null || _currentResult.Columns.Count == 0) return;
            int colIdx = ColumnIndex(ResultGrid.CurrentCell.Column);
            if (colIdx < 0 || colIdx >= _currentResult.Columns.Count) colIdx = 0;
            string colName = _currentResult.Columns[colIdx].Name;

            // 找出含该列名的已挂接表；结果 SQL 中引用的表优先，多表同名列时让用户选择，不静默取第一个
            var candidates = _session.Tables
                .Select(t => new { Table = t, Column = t.Columns.FirstOrDefault(c => string.Equals(c.Name, colName, StringComparison.OrdinalIgnoreCase)) })
                .Where(x => x.Column != null)
                .ToList();

            if (candidates.Count == 0)
            {
                MessageBox.Show(this, "当前结果列不是任何已挂接表的直接字段（可能是计算列/聚合列）。\n请在左侧表结构树中右键对应字段选择「列数据画像」。",
                    "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            if (candidates.Count > 1 && !string.IsNullOrWhiteSpace(_resultSql))
            {
                var referenced = candidates
                    .Where(x => Regex.IsMatch(_resultSql, @"(?<![A-Za-z0-9_])" + Regex.Escape(x.Table.Alias) + @"(?![A-Za-z0-9_])", RegexOptions.IgnoreCase))
                    .ToList();
                if (referenced.Count > 0) candidates = referenced;
            }

            var chosen = candidates[0];
            if (candidates.Count > 1)
            {
                var picker = new TablePickerDialog(
                    colName,
                    candidates.Select(x => new TablePickerItem(x.Table.Alias, x.Table.DisplayName, x.Column.DataType)).ToList())
                { Owner = this };
                if (picker.ShowDialog() != true || picker.Selected == null) return;
                var pickedAlias = picker.Selected.Alias;
                var pickedTable = _session.Tables.FirstOrDefault(t => string.Equals(t.Alias, pickedAlias, StringComparison.OrdinalIgnoreCase));
                if (pickedTable == null) return;
                var pickedCol = pickedTable.Columns.FirstOrDefault(c => string.Equals(c.Name, colName, StringComparison.OrdinalIgnoreCase));
                if (pickedCol == null) return;
                chosen = new { Table = pickedTable, Column = pickedCol };
            }

            _ = ShowColumnProfileAsync(chosen.Table.Alias, chosen.Column.Name, chosen.Column.DataType);
        }

        // ---------------- 快捷复制 ----------------

        private void CopyMenu_Click(object sender, RoutedEventArgs e)
        {
            var menu = new ContextMenu();
            var mIn = new MenuItem { Header = "复制当前列为 SQL IN (...)" };
            mIn.Click += CopySqlIn_Click;
            var mMd = new MenuItem { Header = "复制选中/当前页为 Markdown 表格" };
            mMd.Click += CopyMarkdown_Click;
            var mJson = new MenuItem { Header = "复制选中/当前页为 JSON" };
            mJson.Click += CopyJson_Click;
            menu.Items.Add(mIn);
            menu.Items.Add(mMd);
            menu.Items.Add(mJson);
            menu.PlacementTarget = CopyMenuButton;
            menu.IsOpen = true;
        }

        /// <summary>安全写剪贴板：空串/剪贴板被占用时不抛异常中断流程。</summary>
        private static bool CopyToClipboard(string text)
        {
            string value = string.IsNullOrEmpty(text) ? "(NULL)" : text;
            try
            {
                Clipboard.SetText(value);
                return true;
            }
            catch (Exception)
            {
                try { Clipboard.SetDataObject(value, true); return true; } catch { return false; }
            }
        }

        private (List<string> headers, List<string[]> rows) GetSelectedOrPageData()
        {
            if (_currentResult == null || !_currentResult.IsSelectLike)
                return (new List<string>(), new List<string[]>());

            var headers = _currentResult.Columns.Select(c => c.Name).ToList();
            var selectedRows = new HashSet<ResultRowItem>();
            foreach (var cell in ResultGrid.SelectedCells)
            {
                if (cell.Item is ResultRowItem row) selectedRows.Add(row);
            }

            if (selectedRows.Count > 0)
                return (headers, selectedRows.Select(r => r.Cells).ToList());
            return (headers, _currentResult.Rows);
        }

        /// <summary>按列对象对应的数据索引读取（列被拖动重排后 DisplayIndex 与数据索引不再一致）。</summary>
        private int ColumnIndex(DataGridColumn column)
        {
            if (column == null) return -1;
            // Columns 集合顺序与数据索引一致（拖动表头只改变 DisplayIndex，不改变集合顺序）
            return ResultGrid.Columns.IndexOf(column);
        }

        private void ResultGrid_PreviewMouseRightButtonDown(object sender, MouseButtonEventArgs e)
        {
            // 右键先选中鼠标下的单元格/行，避免右键菜单仍作用于上一次的 CurrentCell
            var cell = FindVisualParent<DataGridCell>(e.OriginalSource as DependencyObject);
            if (cell != null)
            {
                cell.IsSelected = true;
                cell.Focus();
                return;
            }
            var row = FindVisualParent<DataGridRow>(e.OriginalSource as DependencyObject);
            if (row != null)
            {
                row.IsSelected = true;
                row.Focus();
            }
        }

        private void CopyCell_Click(object sender, RoutedEventArgs e)
        {
            var cell = ResultGrid.CurrentCell;
            if (cell.Item is ResultRowItem row && cell.Column != null)
            {
                int idx = ColumnIndex(cell.Column);
                if (idx >= 0 && idx < row.Cells.Length)
                {
                    CopyToClipboard(row.Cells[idx]);
                    SetStatus("已复制单元格内容。");
                }
            }
        }

        private void CopySqlIn_Click(object sender, RoutedEventArgs e)
        {
            if (_currentResult == null || _currentResult.Columns.Count == 0) return;
            int colIdx = ColumnIndex(ResultGrid.CurrentCell.Column);
            if (colIdx < 0 || colIdx >= _currentResult.Columns.Count) colIdx = 0;

            var (_, rows) = GetSelectedOrPageData();
            var values = rows.Select(r => colIdx < r.Length ? r[colIdx] : null);
            string formatted = SqlInFormatter.Format(values);
            CopyToClipboard(formatted);
            SetStatus($"已复制列「{_currentResult.Columns[colIdx].Name}」为 SQL IN (...) 条件。");
        }

        private void CopyMarkdown_Click(object sender, RoutedEventArgs e)
        {
            var (headers, rows) = GetSelectedOrPageData();
            if (headers.Count == 0) return;
            CopyToClipboard(MarkdownTableFormatter.Format(headers, rows));
            SetStatus($"已复制 {Math.Min(rows.Count, 500):N0} 行 Markdown 表格（最多 500 行）。");
        }

        private void CopyJson_Click(object sender, RoutedEventArgs e)
        {
            var (headers, rows) = GetSelectedOrPageData();
            if (headers.Count == 0) return;
            CopyToClipboard(JsonResultFormatter.Format(headers, rows));
            SetStatus($"已复制 {rows.Count:N0} 行 JSON 数组。");
        }

        // ---------------- 导出与接力 TableDiff ----------------

        private async void ExportCsv_Click(object sender, RoutedEventArgs e)
        {
            if (_busy || _currentResult == null || !_currentResult.IsSelectLike || string.IsNullOrWhiteSpace(_resultSql)) return;

            var dlg = new SaveFileDialog
            {
                Title = "流式导出 CSV（UTF-8 BOM）",
                Filter = "CSV 文件 (*.csv)|*.csv",
                DefaultExt = ".csv",
                FileName = FileNameHelper.DefaultExportName("DuckLens", ".csv"),
                OverwritePrompt = false // 内部自动追加序号，不覆盖已有文件
            };
            if (!string.IsNullOrEmpty(App.Settings.LastExportDir) && Directory.Exists(App.Settings.LastExportDir))
                dlg.InitialDirectory = App.Settings.LastExportDir;

            if (dlg.ShowDialog(this) != true) return;
            App.Settings.LastExportDir = Path.GetDirectoryName(dlg.FileName);
            App.SaveSettings();

            string sql = _resultSql;
            string target = dlg.FileName;
            await RunExportAsync(ct => _runner.ExportToCsv(
                sql,
                target,
                ensureUnique: true,
                shieldFormulas: true,
                onProgress: n => Dispatcher.BeginInvoke(new Action(() => SetStatus($"正在流式导出 CSV… 已写 {n:N0} 行"))),
                ct: ct), "CSV 导出完成");
        }

        private async void ExportXlsx_Click(object sender, RoutedEventArgs e)
        {
            if (_busy || _currentResult == null || !_currentResult.IsSelectLike || string.IsNullOrWhiteSpace(_resultSql)) return;

            var dlg = new SaveFileDialog
            {
                Title = "流式导出 Excel (.xlsx)",
                Filter = "Excel 工作簿 (*.xlsx)|*.xlsx",
                DefaultExt = ".xlsx",
                FileName = FileNameHelper.DefaultExportName("DuckLens", ".xlsx"),
                OverwritePrompt = false
            };
            if (!string.IsNullOrEmpty(App.Settings.LastExportDir) && Directory.Exists(App.Settings.LastExportDir))
                dlg.InitialDirectory = App.Settings.LastExportDir;

            if (dlg.ShowDialog(this) != true) return;
            App.Settings.LastExportDir = Path.GetDirectoryName(dlg.FileName);
            App.SaveSettings();

            string sql = _resultSql;
            string target = dlg.FileName;
            await RunExportAsync(ct => _runner.ExportToXlsx(
                sql,
                target,
                ensureUnique: true,
                sheetName: "查询结果",
                onProgress: n => Dispatcher.BeginInvoke(new Action(() => SetStatus($"正在流式导出 XLSX… 已写 {n:N0} 行"))),
                ct: ct), "XLSX 导出完成");
        }

        private async Task RunExportAsync(Func<CancellationToken, string> work, string successTitle)
        {
            if (_busy) return;
            // CTS 在 UI 线程创建并赋值，任务内只读取 Token，避免跨线程写 _activeCts
            using (var cts = new CancellationTokenSource())
            {
                _activeCts = cts;
                SetBusy(true, "正在准备流式导出…");
                try
                {
                    string finalPath = await RunInBackgroundAsync(() => work(cts.Token));
                    SetStatus($"{successTitle}：{finalPath}");
                    MessageBox.Show(this, $"已导出（未覆盖重名文件）：\n{finalPath}", successTitle, MessageBoxButton.OK, MessageBoxImage.Information);
                }
                catch (OperationCanceledException)
                {
                    SetStatus("导出已取消。");
                }
                catch (FriendlyException ex)
                {
                    SetStatus(ex.Message);
                    MessageBox.Show(this, ex.Message, "导出失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                catch (Exception ex)
                {
                    Log.Error("导出失败", ex);
                    SetStatus("导出失败：" + ex.Message);
                    MessageBox.Show(this, "导出失败：" + ex.Message, "导出失败", MessageBoxButton.OK, MessageBoxImage.Error);
                }
                finally
                {
                    _activeCts = null;
                    SetBusy(false, null);
                    UpdateActionButtons();
                }
            }
        }

        private async void RelayTableDiff_Click(object sender, RoutedEventArgs e)
        {
            if (_busy || _currentResult == null || !_currentResult.IsSelectLike || string.IsNullOrWhiteSpace(_resultSql)) return;

            string sql = _resultSql;
            string tempPath = Path.Combine(App.TempDir, "relay_" + DateTime.Now.ToString("yyyyMMdd_HHmmss") + ".csv");
            using (var cts = new CancellationTokenSource())
            {
                _activeCts = cts;
                SetBusy(true, "正在导出临时 CSV 并接力 TableDiff…");
                try
                {
                    string csvPath = await RunInBackgroundAsync(() =>
                        _runner.ExportToCsv(sql, tempPath, ensureUnique: true, shieldFormulas: false, null, cts.Token));

                    CopyToClipboard(csvPath);
                    var relay = TableDiffLauncher.Launch(csvPath, App.Settings.TableDiffPath);
                    SetStatus(relay.Launched ? "已唤起 TableDiff，临时文件路径已复制。" : "已导出临时 CSV，路径已复制到剪贴板。");
                    MessageBox.Show(this, relay.Message, "发往 TableDiff", MessageBoxButton.OK,
                        relay.Launched ? MessageBoxImage.Information : MessageBoxImage.Warning);
                }
                catch (OperationCanceledException)
                {
                    SetStatus("已取消 TableDiff 接力。");
                }
                catch (FriendlyException ex)
                {
                    SetStatus(ex.Message);
                    MessageBox.Show(this, ex.Message, "接力失败", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                catch (Exception ex)
                {
                    Log.Error("接力 TableDiff 失败", ex);
                    MessageBox.Show(this, "接力失败：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Warning);
                }
                finally
                {
                    _activeCts = null;
                    SetBusy(false, null);
                    UpdateActionButtons();
                }
            }
        }

        // ---------------- 工作区会话（.ducklens.json） ----------------

        private void SaveSession_Click(object sender, RoutedEventArgs e)
        {
            if (_busy)
            {
                SetStatus("当前有任务正在执行，请等待完成或先点击“停止”后再保存会话。");
                return;
            }

            var tables = _session.Tables;
            var tabs = _tabs.Select(t => new SessionSqlTab
            {
                Title = t.Title ?? string.Empty,
                Sql = t.Editor?.Text ?? string.Empty
            }).ToList();
            if (tables.Count == 0 && tabs.All(t => string.IsNullOrWhiteSpace(t.Sql)))
            {
                MessageBox.Show(this, "当前既没有已挂接的表，也没有 SQL 内容，无需保存会话。", "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            int selected = Math.Max(0, _tabs.IndexOf(CurrentTab));
            WorkspaceSession session = WorkspaceSession.Capture(tables, tabs, selected);

            var dlg = new SaveFileDialog
            {
                Title = "保存 DuckLens 工作区会话",
                Filter = "DuckLens 会话 (*.ducklens.json)|*.ducklens.json|JSON 文件 (*.json)|*.json",
                DefaultExt = ".ducklens.json",
                AddExtension = true,
                FileName = "DuckLens-" + DateTime.Now.ToString("yyyyMMdd-HHmm") + ".ducklens.json",
                OverwritePrompt = true
            };
            if (!string.IsNullOrEmpty(App.Settings.LastExportDir) && Directory.Exists(App.Settings.LastExportDir))
                dlg.InitialDirectory = App.Settings.LastExportDir;

            if (dlg.ShowDialog(this) != true) return;
            try
            {
                session.Save(dlg.FileName);
                App.Settings.LastExportDir = Path.GetDirectoryName(dlg.FileName);
                App.SaveSettings();
                SetStatus($"会话已保存：{dlg.FileName}（{session.Files.Count} 个挂接文件，{session.Tabs.Count} 个 SQL 标签）");
            }
            catch (Exception ex)
            {
                Log.Error("保存会话失败: " + dlg.FileName, ex);
                MessageBox.Show(this, "保存会话失败：" + ex.Message, "错误", MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }

        private async void OpenSession_Click(object sender, RoutedEventArgs e)
        {
            if (_busy)
            {
                SetStatus("当前有任务正在执行，请等待完成或先点击“停止”后再打开会话。");
                return;
            }

            var dlg = new OpenFileDialog
            {
                Title = "打开 DuckLens 工作区会话",
                Filter = "DuckLens 会话 (*.ducklens.json)|*.ducklens.json|JSON 文件 (*.json)|*.json|所有文件 (*.*)|*.*",
                CheckFileExists = true,
                Multiselect = false
            };
            if (!string.IsNullOrEmpty(App.Settings.LastExportDir) && Directory.Exists(App.Settings.LastExportDir))
                dlg.InitialDirectory = App.Settings.LastExportDir;

            if (dlg.ShowDialog(this) != true) return;
            try
            {
                App.Settings.LastExportDir = Path.GetDirectoryName(dlg.FileName);
                App.SaveSettings();
            }
            catch { }
            await OpenSessionFileAsync(dlg.FileName, confirmReplace: true);
        }

        /// <summary>读取会话文件；确认后替换当前工作区的挂接表与 SQL 标签页。</summary>
        private async Task OpenSessionFileAsync(string path, bool confirmReplace)
        {
            if (_busy) return;
            WorkspaceSession session;
            try
            {
                session = WorkspaceSession.Load(path);
            }
            catch (FriendlyException ex)
            {
                MessageBox.Show(this, ex.Message, "无法打开会话", MessageBoxButton.OK, MessageBoxImage.Warning);
                return;
            }
            catch (Exception ex)
            {
                Log.Error("读取会话失败: " + path, ex);
                MessageBox.Show(this, "无法打开会话：" + ex.Message, "无法打开会话", MessageBoxButton.OK, MessageBoxImage.Error);
                return;
            }

            bool hasWorkspace = _session.Tables.Count > 0
                                || _tabs.Count > 1
                                || _tabs.Any(t => !string.IsNullOrWhiteSpace(t.Editor?.Text));
            if (confirmReplace && hasWorkspace)
            {
                var ans = MessageBox.Show(this,
                    $"打开会话将替换当前工作区（现有 {_session.Tables.Count} 张已挂接表、{_tabs.Count} 个 SQL 标签）。\n是否继续？",
                    "打开会话", MessageBoxButton.YesNo, MessageBoxImage.Question);
                if (ans != MessageBoxResult.Yes) return;
            }

            await RestoreSessionAsync(session);
        }

        private void ResetTabsFromSession(WorkspaceSession session)
        {
            _tabs.Clear();
            EditorTabs.Items.Clear();

            if (session.Tabs != null)
            {
                foreach (var tab in session.Tabs)
                {
                    string title = string.IsNullOrWhiteSpace(tab.Title) ? "查询 " + (++_tabSeq) : tab.Title;
                    AddQueryTab(title, tab.Sql ?? string.Empty);
                    // 从 "查询 N" 标题推断下一个序号，避免恢复后新建标签与旧标题重复
                    if (title.StartsWith("查询 ", StringComparison.Ordinal)
                        && int.TryParse(title.Substring(3).Trim(), out int n) && n > _tabSeq)
                        _tabSeq = n;
                }
            }
            if (_tabs.Count == 0)
                AddQueryTab("查询 " + (++_tabSeq));

            int idx = Math.Max(0, Math.Min(session.SelectedTabIndex, _tabs.Count - 1));
            EditorTabs.SelectedItem = _tabs[idx].TabItem;
        }

        private async Task RestoreSessionAsync(WorkspaceSession session)
        {
            var missing = new List<string>();
            var failed = new List<string>();
            var warnings = new List<string>();

            using (var cts = new CancellationTokenSource())
            {
                _activeCts = cts;
                SetBusy(true, "正在恢复工作区会话…");
                try
                {
                    _session.ClearAll();
                    ResetTabsFromSession(session);
                    RefreshSchemaTree();
                    ClearCurrentResult("会话已恢复，等待执行查询…");

                    foreach (var entry in session.Files)
                    {
                        if (cts.IsCancellationRequested) break;
                        if (!File.Exists(entry.FilePath))
                        {
                            missing.Add(entry.FilePath);
                            continue;
                        }
                        try
                        {
                            SetBusy(true, "正在恢复挂接 " + Path.GetFileName(entry.FilePath) + " …");
                            var opt = new AttachOptions
                            {
                                AllText = entry.AllText,
                                EncodingName = string.IsNullOrWhiteSpace(entry.EncodingName) ? "auto" : entry.EncodingName,
                                SheetName = entry.SheetName,
                                PreferredAlias = entry.Alias
                            };
                            var attached = await RunInBackgroundAsync(() =>
                                _session.AttachFile(entry.FilePath, opt, null, cts.Token));
                            if (!string.IsNullOrWhiteSpace(attached.Warning) && !warnings.Contains(attached.Warning))
                                warnings.Add(attached.Warning);
                        }
                        catch (OperationCanceledException)
                        {
                            break;
                        }
                        catch (Exception ex)
                        {
                            Log.Error("恢复会话挂接失败: " + entry.FilePath, ex);
                            failed.Add(Path.GetFileName(entry.FilePath) + "：" + ex.Message);
                        }
                    }

                    RefreshSchemaTree();
                    UpdateMemoryHint();
                    string suffix = missing.Count > 0 ? $"（{missing.Count} 个文件缺失已跳过）" : string.Empty;
                    SetStatus($"会话已恢复：挂接 {_session.Tables.Count}/{session.Files.Count} 个文件，SQL 标签 {_tabs.Count} 个。{suffix}");

                    if (missing.Count > 0 || failed.Count > 0 || warnings.Count > 0)
                    {
                        var sb = new StringBuilder();
                        if (missing.Count > 0)
                        {
                            sb.AppendLine("以下文件已不存在，已跳过挂接：");
                            foreach (var m in missing) sb.AppendLine("· " + m);
                            sb.AppendLine();
                        }
                        if (failed.Count > 0)
                        {
                            sb.AppendLine("以下文件挂接失败：");
                            foreach (var f in failed) sb.AppendLine("· " + f);
                            sb.AppendLine();
                        }
                        if (warnings.Count > 0)
                            sb.AppendLine(string.Join("\n\n", warnings));
                        MessageBox.Show(this, sb.ToString().TrimEnd(), "会话恢复提示", MessageBoxButton.OK, MessageBoxImage.Warning);
                    }
                }
                finally
                {
                    _activeCts = null;
                    SetBusy(false, null);
                    UpdateActionButtons();
                }
            }
        }

        // ---------------- 对账模板 / 历史收藏 / 设置 ----------------

        private void Templates_Click(object sender, RoutedEventArgs e)
        {
            var tables = _session.Tables;
            if (tables.Count == 0)
            {
                MessageBox.Show(this, "请先拖入至少一个数据文件，再使用对账模板。", "提示", MessageBoxButton.OK, MessageBoxImage.Information);
                return;
            }

            var dlg = new TemplateDialog(tables) { Owner = this };
            if (dlg.ShowDialog() == true)
            {
                OpenSqlInTab(dlg.TemplateTitle, dlg.GeneratedSql, dlg.ExecuteImmediately);
            }
        }

        private void History_Click(object sender, RoutedEventArgs e)
        {
            var win = new SnippetManagerWindow(
                App.Snippets,
                App.History,
                (sql, title) => OpenSqlInTab(title, sql, false),
                initialTabIndex: 1)
            { Owner = this };
            win.ShowDialog();
        }

        private void BookmarkSql_Click(object sender, RoutedEventArgs e)
        {
            string sql = CurrentTab?.Editor?.Text ?? string.Empty;
            var win = new SnippetManagerWindow(
                App.Snippets,
                App.History,
                (s, title) => OpenSqlInTab(title, s, false),
                initialTabIndex: 0,
                prefillSql: sql)
            { Owner = this };
            win.ShowDialog();
        }

        private void Settings_Click(object sender, RoutedEventArgs e)
        {
            string oldTheme = App.Settings.Theme;
            var dlg = new SettingsDialog(App.Settings) { Owner = this };
            if (dlg.ShowDialog() == true)
            {
                App.SaveSettings();
                AllTextToggle.IsChecked = App.Settings.DefaultAllText;
                _pageSize = App.Settings.DefaultPageSize;
                _loadingUi = true;
                SelectPageSizeCombo(_pageSize);
                _loadingUi = false;

                if (!string.Equals(oldTheme, App.Settings.Theme, StringComparison.OrdinalIgnoreCase))
                {
                    App.ApplyTheme(Theme.Get(App.Settings.Theme));
                    foreach (var tab in _tabs) ApplyEditorTheme(tab.Editor);
                    UpdateThemeButton();
                    ApplyWindowTitleBarTheme();
                }
                SetStatus("设置已保存。");
            }
        }

        // ---------------- 快捷键与状态辅助 ----------------

        private void Window_PreviewKeyDown(object sender, KeyEventArgs e)
        {
            bool ctrl = (Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control;
            if ((ctrl && e.Key == Key.Enter) || e.Key == Key.F5)
            {
                if (!_busy) _ = RunActiveEditorAsync(selectionOnly: false);
                e.Handled = true;
                return;
            }
            if (ctrl && e.Key == Key.O)
            {
                AddFile_Click(sender, new RoutedEventArgs());
                e.Handled = true;
                return;
            }
            if (ctrl && e.Key == Key.T)
            {
                NewTab_Click(sender, new RoutedEventArgs());
                e.Handled = true;
            }
        }

        private void SetBusy(bool busy, string statusMessage)
        {
            _busy = busy;
            BusyBar.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
            RunButton.IsEnabled = !busy;
            RunSelectionButton.IsEnabled = !busy;
            AddFileButton.IsEnabled = !busy;
            StopButton.IsEnabled = busy;
            PageSizeCombo.IsEnabled = !busy;
            TemplatesButton.IsEnabled = !busy;
            HistoryButton.IsEnabled = !busy;
            SettingsButton.IsEnabled = !busy;
            if (!string.IsNullOrEmpty(statusMessage)) SetStatus(statusMessage);
            UpdateActionButtons();
        }

        private void UpdateActionButtons()
        {
            _hasResultForShortcuts = !_busy && _currentResult != null && _currentResult.IsSelectLike && !string.IsNullOrWhiteSpace(_resultSql);
            bool hasResult = _hasResultForShortcuts;
            FirstPageButton.IsEnabled = hasResult && _currentResult.HasPrevPage;
            PrevPageButton.IsEnabled = hasResult && _currentResult.HasPrevPage;
            NextPageButton.IsEnabled = hasResult && _currentResult.HasNextPage;
            LastPageButton.IsEnabled = hasResult && _currentResult.HasNextPage;
            CopyMenuButton.IsEnabled = hasResult && _currentResult.Columns.Count > 0;
            ExportCsvButton.IsEnabled = hasResult;
            ExportXlsxButton.IsEnabled = hasResult;
            RelayTableDiffButton.IsEnabled = hasResult;
        }

        private void ShowError(string message)
        {
            ErrorTextBox.Text = message ?? string.Empty;
            ErrorBanner.Visibility = Visibility.Visible;
        }

        private void HideError()
        {
            ErrorBanner.Visibility = Visibility.Collapsed;
            ErrorTextBox.Text = string.Empty;
        }

        private void CopyError_Click(object sender, RoutedEventArgs e)
        {
            if (!string.IsNullOrEmpty(ErrorTextBox.Text))
                CopyToClipboard(ErrorTextBox.Text);
        }

        private void SetStatus(string text)
        {
            StatusText.Text = text ?? string.Empty;
        }

        private void UpdateMemoryHint()
        {
            try
            {
                long mb = Process.GetCurrentProcess().WorkingSet64 / (1024 * 1024);
                MemoryHintText.Text = $"内存约 {mb} MB · 表 {_session.Tables.Count}";
            }
            catch { }
        }

        private static T FindVisualParent<T>(DependencyObject obj) where T : DependencyObject
        {
            while (obj != null)
            {
                if (obj is T match) return match;
                obj = VisualTreeHelper.GetParent(obj);
            }
            return null;
        }
    }
}
