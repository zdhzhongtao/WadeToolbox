using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using DocForge.Core.Config;
using DocForge.Core.Markdown;
using DocForge.Core.Pipeline;
using DocForge.Core.Sanitizer;
using DocForge.Core.Scanning;
using DocForge.Views;
using Microsoft.Win32;

namespace DocForge
{
    public partial class MainWindow : Window
    {
        private readonly DeliveryPipeline _pipeline = new DeliveryPipeline();
        private string _sourcePath = string.Empty;
        private ScanResult _lastScan;
        private List<TemplateEntry> _templates = new List<TemplateEntry>();
        private string _lastOutputDocx = string.Empty;
        private string _lastOutputHtml = string.Empty;
        private bool _suppressOptionReload;
        private bool _isBusy;

        public MainWindow(string initialPath = null)
        {
            InitializeComponent();
            _suppressOptionReload = true;

            ThemeBtn.Content = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase)
                ? "浅色"
                : "深色";
            OutputDirBox.Text = string.IsNullOrWhiteSpace(App.Settings.DefaultOutputDir)
                ? DocForgePaths.DefaultOutputDir
                : App.Settings.DefaultOutputDir;
            EscalatePiiCheck.IsChecked = App.Settings.EscalatePiiToBlock;
            HtmlCheck.IsChecked = App.Settings.ExportHtmlWithDocx;
            MermaidCheck.IsChecked = App.Settings.RenderMermaid;
            CoverCheck.IsChecked = App.Settings.IncludeCover;
            TocCheck.IsChecked = App.Settings.IncludeToc;
            PdfCheck.IsChecked = App.Settings.ExportPdfWithDocx;
            OutputDirBox.TextChanged += (s, e) =>
            {
                _lastOutputDocx = string.Empty;
                _lastOutputHtml = string.Empty;
                UpdateResultActionButtons();
            };

            RefreshCustomers();
            RefreshTemplates();
            _suppressOptionReload = false;

            if (!string.IsNullOrWhiteSpace(initialPath) && (File.Exists(initialPath) || Directory.Exists(initialPath)))
            {
                LoadSource(initialPath);
            }
            else if (!string.IsNullOrWhiteSpace(App.Settings.LastSourcePath)
                     && (File.Exists(App.Settings.LastSourcePath) || Directory.Exists(App.Settings.LastSourcePath)))
            {
                LoadSource(App.Settings.LastSourcePath);
            }
        }

        private void RefreshCustomers()
        {
            _suppressOptionReload = true;
            try
            {
                var items = new List<CustomerChoice> { new CustomerChoice(string.Empty, "不指定目标客户（不启用串名比对）") };
                foreach (var p in App.CustomRules.CustomerProfiles ?? new List<CustomerProfile>())
                {
                    if (p == null || string.IsNullOrWhiteSpace(p.Id)) continue;
                    items.Add(new CustomerChoice(p.Id, p.DisplayName + " (" + p.Id + ")"));
                }

                CustomerCombo.ItemsSource = items;
                var match = items.FirstOrDefault(i => string.Equals(i.Id, App.Settings.DefaultCustomerProfileId, StringComparison.OrdinalIgnoreCase));
                CustomerCombo.SelectedItem = match ?? items[0];
            }
            finally
            {
                _suppressOptionReload = false;
            }
        }

        private void RefreshTemplates()
        {
            var builtIn = EmbeddedAssets.LoadBuiltInDefaultTemplate();
            _templates = TemplateStore.LoadAll(DocForgePaths.UserTemplatesDir, builtIn);
            TemplateCombo.ItemsSource = _templates;
            var match = _templates.FirstOrDefault(t => string.Equals(t.Manifest.Id, App.Settings.DefaultTemplateId, StringComparison.OrdinalIgnoreCase));
            TemplateCombo.SelectedItem = match ?? _templates[0];
        }

        private void Window_DragOver(object sender, DragEventArgs e)
        {
            if (e.Data.GetDataPresent(DataFormats.FileDrop))
                e.Effects = DragDropEffects.Copy;
            else
                e.Effects = DragDropEffects.None;
            e.Handled = true;
        }

        private void Window_Drop(object sender, DragEventArgs e)
        {
            if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
            var files = e.Data.GetData(DataFormats.FileDrop) as string[];
            if (files == null || files.Length == 0) return;
            LoadSource(files[0]);
        }

        private void BrowseFileBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFileDialog
            {
                Title = "选择待扫描或导出的交付文档",
                Filter = "Markdown 与常见文本|*.md;*.markdown;*.txt;*.json;*.xml;*.csv;*.ps1;*.cs;*.config;*.yaml;*.yml;*.ini;*.env|所有文件|*.*"
            };
            if (dlg.ShowDialog(this) == true)
                LoadSource(dlg.FileName);
        }

        private void BrowseFolderBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFolderDialog { Title = "选择待扫描的交付目录（严格只读）" };
            if (dlg.ShowDialog(this) == true)
                LoadSource(dlg.FolderName);
        }

        private void BrowseOutputBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new OpenFolderDialog { Title = "选择独立交付输出目录" };
            if (dlg.ShowDialog(this) == true)
            {
                OutputDirBox.Text = dlg.FolderName;
                App.Settings.DefaultOutputDir = dlg.FolderName;
                App.SaveSettings();
            }
        }

        private void LoadSource(string path)
        {
            if (string.IsNullOrWhiteSpace(path) || (!File.Exists(path) && !Directory.Exists(path)))
                return;

            _sourcePath = Path.GetFullPath(path);
            SourceTitleText.Text = File.Exists(_sourcePath)
                ? "已载入文件：" + Path.GetFileName(_sourcePath)
                : "已载入目录：" + Path.GetFileName(_sourcePath.TrimEnd(Path.DirectorySeparatorChar));
            SourcePathText.Text = _sourcePath;
            RescanBtn.IsEnabled = true;
            SanitizeCopyBtn.IsEnabled = true;

            App.Settings.LastSourcePath = _sourcePath;
            App.SaveSettings();

            RunScanAndPreview();
        }

        private ScanOptions BuildCurrentScanOptions()
        {
            string customerId = (CustomerCombo.SelectedItem as CustomerChoice)?.Id ?? string.Empty;
            return new ScanOptions
            {
                TargetCustomerProfile = customerId,
                CustomRules = App.CustomRules ?? new CustomRulesConfig(),
                EscalatePiiToBlock = EscalatePiiCheck.IsChecked == true,
                ExcludeOutputDir = (OutputDirBox.Text ?? string.Empty).Trim()
            };
        }

        private async void RunScanAndPreview()
        {
            if (string.IsNullOrWhiteSpace(_sourcePath)) return;
            if (_isBusy) return;
            string sourcePath = _sourcePath;
            var scanOpts = BuildCurrentScanOptions();
            SetBusy(true, "正在扫描…");
            try
            {
                // 目录扫描/正则匹配放到后台线程，避免冻结 UI
                var (preview, mdFiles) = await Task.Run(() =>
                {
                    var sanitizer = new TextSanitizer();
                    var p = sanitizer.Preview(sourcePath, scanOpts);
                    var mds = p.ScanBefore.ScannedFiles
                        .Where(path => path.EndsWith(".md", StringComparison.OrdinalIgnoreCase)
                                    || path.EndsWith(".markdown", StringComparison.OrdinalIgnoreCase))
                        .ToList();
                    return (p, mds);
                });
                var scan = preview.ScanBefore;
                _lastScan = scan;

                BlockCountText.Text = $"阻断 {_lastScan.BlockCount}";
                WarnCountText.Text = $"警告 {_lastScan.WarningCount}";
                IgnoredCountText.Text = $"忽略 {_lastScan.IgnoredCount}";
                FileCountText.Text = $"文件 {_lastScan.ScannedFileCount}";

                FindingsGrid.ItemsSource = _lastScan.Findings
                    .Select(f => new FindingRow
                    {
                        SeverityLabel = f.IsIgnored ? "已忽略" : f.SeverityLabel,
                        RuleGroup = f.RuleGroup,
                        RuleName = f.RuleName,
                        RelativePath = f.RelativePath,
                        Location = $"{f.Line}:{f.Column}",
                        ContextSnippet = f.ContextSnippet,
                        SuggestedAction = f.SuggestedAction
                    })
                    .ToList();

                DiffGrid.ItemsSource = preview.Files
                    .SelectMany(f => f.DiffLines)
                    .ToList();

                if (_lastScan.ImageCount > 0)
                {
                    ImageBannerText.Text = "⚠ " + _lastScan.ImageReminder;
                    ImageBanner.Visibility = Visibility.Visible;
                }
                else
                {
                    ImageBanner.Visibility = Visibility.Collapsed;
                }

                // 刷新待导出的主 Markdown 文件选项
                if (Directory.Exists(sourcePath) && mdFiles.Count > 0)
                {
                    TargetMdCombo.ItemsSource = mdFiles.Select(p => new MdChoice(p, Path.GetRelativePath(sourcePath, p))).ToList();
                    TargetMdCombo.SelectedIndex = 0;
                    TargetMdRow.Visibility = Visibility.Visible;
                }
                else
                {
                    TargetMdRow.Visibility = Visibility.Collapsed;
                    TargetMdCombo.ItemsSource = null;
                }

                ExportBtn.IsEnabled = mdFiles.Count > 0;
                ShowStatus(
                    _lastScan.HasBlockingFindings
                        ? $"扫描完成（耗时 {_lastScan.DurationMs} ms）：发现 {_lastScan.BlockCount} 项阻断级告警，导出前将触发安全门禁拦截。"
                        : $"扫描完成（耗时 {_lastScan.DurationMs} ms）：无阻断级告警，可执行品牌文档导出。",
                    isError: _lastScan.HasBlockingFindings);
            }
            catch (Exception ex)
            {
                AuditLog.Error("扫描失败", ex);
                ShowStatus("扫描失败：" + ex.Message, isError: true);
            }
            finally
            {
                SetBusy(false, null);
            }
        }

        private async void SanitizeCopyBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_isBusy || string.IsNullOrWhiteSpace(_sourcePath)) return;
            string outDir = (OutputDirBox.Text ?? string.Empty).Trim();
            if (string.IsNullOrWhiteSpace(outDir))
            {
                ShowStatus("请先选择独立的输出目录。", isError: true);
                return;
            }

            SetBusy(true, "正在生成一致性脱敏副本，请稍候…");
            try
            {
                string copyDir = Path.Combine(outDir, "sanitized-" + DateTime.Now.ToString("yyyyMMdd-HHmmss"));
                var scanOpts = BuildCurrentScanOptions();
                string sourcePath = _sourcePath;
                var result = await Task.Run(() => _pipeline.Sanitize(
                    sourcePath,
                    copyDir,
                    scanOpts,
                    DocForgePaths.MapsDir,
                    App.Settings.EncryptMapsWithDpapi,
                    App.Settings.MapRetentionDays));

                _lastOutputDocx = string.Empty;
                _lastOutputHtml = string.Empty;
                UpdateResultActionButtons();

                string msg = $"已生成一致性脱敏副本至 {result.OutputDir}（修改 {result.ModifiedFiles}/{result.TotalFiles} 文件，替换 {result.TotalReplacements} 处，映射 {result.UniqueEntitiesMapped} 个唯一实体）。";
                if (!string.IsNullOrEmpty(result.MapFilePath))
                    msg += " 映射对照表仅保存于本地 %LOCALAPPDATA% 目录（严禁外发）。";
                if (result.UnresolvedManualReviewBlocks > 0)
                    msg += $" ⚠ 尚有 {result.UnresolvedManualReviewBlocks} 项阻断级命中需人工核对。";
                if (result.UncopiedFiles.Count > 0)
                    msg += $" ⚠ {result.UncopiedReminder}";
                if (result.UnsanitizedOoxmlFiles.Count > 0)
                    msg += $" ⚠ {result.UnsanitizedOoxmlReminder}";
                if (result.UnsanitizedTruncatedFiles.Count > 0)
                    msg += $" ⚠ {result.UnsanitizedTruncatedReminder}";

                bool hasWarnings = result.UnresolvedManualReviewBlocks > 0
                    || result.UncopiedFiles.Count > 0
                    || result.UnsanitizedOoxmlFiles.Count > 0
                    || result.UnsanitizedTruncatedFiles.Count > 0;
                ShowStatus(msg, isError: hasWarnings);
            }
            catch (Exception ex)
            {
                AuditLog.Error("脱敏副本生成失败", ex);
                ShowStatus("生成脱敏副本失败：" + ex.Message, isError: true);
            }
            finally
            {
                SetBusy(false, null);
            }
        }

        private async void ExportBtn_Click(object sender, RoutedEventArgs e)
        {
            if (_isBusy || string.IsNullOrWhiteSpace(_sourcePath)) return;

            string mdPath = File.Exists(_sourcePath)
                ? _sourcePath
                : (TargetMdCombo.SelectedItem as MdChoice)?.FullPath;

            if (string.IsNullOrWhiteSpace(mdPath) || !File.Exists(mdPath))
            {
                ShowStatus("当前源路径中未找到可导出的 Markdown 文件。", isError: true);
                return;
            }

            string outDir = (OutputDirBox.Text ?? string.Empty).Trim();
            if (string.IsNullOrWhiteSpace(outDir))
            {
                ShowStatus("请先指定独立的输出目录。", isError: true);
                return;
            }

            var template = (TemplateCombo.SelectedItem as TemplateEntry) ?? EmbeddedAssets.LoadBuiltInDefaultTemplate();
            var scanOpts = BuildCurrentScanOptions();

            bool sanitizeFirst = false;
            bool allowBlocked = false;
            string exemptReason = string.Empty;

            SetBusy(true, "正在执行导出前敏感扫描，请稍候…");
            ScanResult preScan;
            try
            {
                // 预检与 BuildAsync 保持同一扫描范围（含引用图片的元数据/SVG 扫描），避免预检放行后静默拦截
                preScan = await Task.Run(() => _pipeline.ScanForBuild(mdPath, scanOpts));
            }
            catch (Exception ex)
            {
                AuditLog.Error("导出前扫描失败", ex);
                ShowStatus("导出前扫描失败：" + ex.Message, isError: true);
                SetBusy(false, null);
                return;
            }
            SetBusy(false, null);

            if (preScan.HasBlockingFindings)
            {
                int manualCount = preScan.Findings.Count(f => !f.IsIgnored && f.Severity == ScanSeverity.Block && f.ManualReviewRequired);
                var gate = new GateDialog(preScan.BlockCount, manualCount) { Owner = this };
                if (gate.ShowDialog() != true || gate.Decision == GateDecision.Cancel)
                {
                    ShowStatus("已取消导出（敏感扫描门禁拦截未放行）。", isError: true);
                    return;
                }

                if (gate.Decision == GateDecision.SanitizeAndExport)
                    sanitizeFirst = true;
                else if (gate.Decision == GateDecision.ExemptAndExport)
                {
                    allowBlocked = true;
                    exemptReason = gate.ExemptionReason;
                }
            }

            SaveUiPreferences(outDir, template.Manifest.Id);
            SetBusy(true, "正在渲染品牌交付文档，请稍候…");

            WebView2MermaidRenderer wvRenderer = null;
            try
            {
                IMermaidRenderer renderer;
                if (MermaidCheck.IsChecked == true)
                {
                    wvRenderer = new WebView2MermaidRenderer(DocForgePaths.CacheDir);
                    renderer = wvRenderer;
                }
                else
                {
                    renderer = new NullMermaidRenderer("界面已关闭 Mermaid 离屏渲染");
                }

                var result = await _pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = mdPath,
                    OutputDir = outDir,
                    Template = template,
                    ScanOptions = scanOpts,
                    SanitizeBeforeExport = sanitizeFirst,
                    AllowBlockedWithExemption = allowBlocked,
                    ExemptionReason = exemptReason,
                    ExportHtml = HtmlCheck.IsChecked == true,
                    IncludeCover = CoverCheck.IsChecked == true,
                    IncludeToc = TocCheck.IsChecked == true,
                    RenderMermaid = MermaidCheck.IsChecked == true,
                    MermaidRenderer = renderer,
                    MapsDir = DocForgePaths.MapsDir,
                    EncryptMapsWithDpapi = App.Settings.EncryptMapsWithDpapi,
                    MapRetentionDays = App.Settings.MapRetentionDays
                }, CancellationToken.None);

                if (result.BlockedByGate)
                {
                    ShowStatus(result.Message, isError: true);
                    return;
                }

                _lastOutputDocx = result.OutputDocxPath;
                _lastOutputHtml = result.OutputHtmlPath;
                UpdateResultActionButtons();

                string msg = $"导出成功：{Path.GetFileName(result.OutputDocxPath)}";
                if (!string.IsNullOrEmpty(result.OutputHtmlPath))
                    msg += $" + {Path.GetFileName(result.OutputHtmlPath)}";
                if (PdfCheck.IsChecked == true && !string.IsNullOrEmpty(result.OutputDocxPath))
                {
                    string pdfPath = Path.ChangeExtension(result.OutputDocxPath, ".pdf");
                    string htmlForPdf = result.OutputHtmlPath ?? string.Empty;
                    var pdfResult = await Task.Run(() => DocForge.Core.Pdf.PdfExporter.Export(
                        result.OutputDocxPath,
                        pdfPath,
                        new DocForge.Core.Pdf.PdfExportOptions
                        {
                            Method = DocForge.Core.Pdf.PdfExportMethod.Auto,
                            CompanionHtmlPath = htmlForPdf
                        }));
                    if (pdfResult.Success) msg += $" + {Path.GetFileName(pdfResult.OutputPath)}（{pdfResult.MethodLabel}）";
                    else msg += "；PDF 导出失败：" + pdfResult.Message;
                }
                if (result.MermaidTotalCount > 0)
                    msg += $"（Mermaid 图表 {result.MermaidRenderedCount}/{result.MermaidTotalCount} 已离屏渲染）";
                if (result.Warnings.Count > 0)
                    msg += "；提示：" + string.Join(" / ", result.Warnings.Take(2));

                ShowStatus(msg, isError: false);
            }
            catch (Exception ex)
            {
                AuditLog.Error("导出交付文档失败", ex);
                ShowStatus("导出失败：" + ex.Message, isError: true);
            }
            finally
            {
                wvRenderer?.Dispose();
                SetBusy(false, null);
            }
        }

        private void SetBusy(bool busy, string message)
        {
            _isBusy = busy;
            ExportBtn.IsEnabled = !busy && !string.IsNullOrWhiteSpace(_sourcePath);
            SanitizeCopyBtn.IsEnabled = !busy && !string.IsNullOrWhiteSpace(_sourcePath);
            RescanBtn.IsEnabled = !busy && !string.IsNullOrWhiteSpace(_sourcePath);
            if (!string.IsNullOrEmpty(message))
                ShowStatus(message, isError: false);
        }

        private void SaveUiPreferences(string outDir, string templateId)
        {
            App.Settings.DefaultOutputDir = outDir;
            App.Settings.DefaultTemplateId = templateId;
            App.Settings.DefaultCustomerProfileId = (CustomerCombo.SelectedItem as CustomerChoice)?.Id ?? string.Empty;
            App.Settings.EscalatePiiToBlock = EscalatePiiCheck.IsChecked == true;
            App.Settings.ExportHtmlWithDocx = HtmlCheck.IsChecked == true;
            App.Settings.RenderMermaid = MermaidCheck.IsChecked == true;
            App.Settings.IncludeCover = CoverCheck.IsChecked == true;
            App.Settings.IncludeToc = TocCheck.IsChecked == true;
            App.Settings.ExportPdfWithDocx = PdfCheck.IsChecked == true;
            App.SaveSettings();
        }

        private void UpdateResultActionButtons()
        {
            bool hasDocx = !string.IsNullOrEmpty(_lastOutputDocx) && File.Exists(_lastOutputDocx);
            bool hasHtml = !string.IsNullOrEmpty(_lastOutputHtml) && File.Exists(_lastOutputHtml);
            OpenDocxBtn.Visibility = hasDocx ? Visibility.Visible : Visibility.Collapsed;
            OpenHtmlBtn.Visibility = hasHtml ? Visibility.Visible : Visibility.Collapsed;
            ResultActionsPanel.Visibility = (hasDocx || hasHtml || Directory.Exists(OutputDirBox.Text))
                ? Visibility.Visible
                : Visibility.Collapsed;
        }

        private void ShowStatus(string message, bool isError)
        {
            StatusText.Text = message;
            StatusBanner.Style = (Style)FindResource(isError ? "DangerBanner" : "SuccessBanner");
            StatusText.SetResourceReference(TextBlock.ForegroundProperty, isError ? "ThemeDanger" : "ThemeTextPrimary");
            StatusBanner.Visibility = Visibility.Visible;
        }

        private void RescanBtn_Click(object sender, RoutedEventArgs e) => RunScanAndPreview();

        private void CustomerCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            if (_suppressOptionReload) return;
            App.Settings.DefaultCustomerProfileId = (CustomerCombo.SelectedItem as CustomerChoice)?.Id ?? string.Empty;
            App.SaveSettings();
            if (!string.IsNullOrWhiteSpace(_sourcePath)) RunScanAndPreview();
        }

        private void ScanOption_Changed(object sender, RoutedEventArgs e)
        {
            if (_suppressOptionReload) return;
            App.Settings.EscalatePiiToBlock = EscalatePiiCheck.IsChecked == true;
            App.SaveSettings();
            if (!string.IsNullOrWhiteSpace(_sourcePath)) RunScanAndPreview();
        }

        private void EditRulesBtn_Click(object sender, RoutedEventArgs e)
        {
            var dlg = new ProfilesWindow(App.CustomRules) { Owner = this };
            if (dlg.ShowDialog() == true && dlg.SavedConfig != null)
            {
                App.CustomRules = dlg.SavedConfig;
                RefreshCustomers();
                if (!string.IsNullOrWhiteSpace(_sourcePath)) RunScanAndPreview();
            }
        }

        private void OpenTemplatesBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                Directory.CreateDirectory(DocForgePaths.UserTemplatesDir);
                Process.Start(new ProcessStartInfo("explorer.exe", DocForgePaths.UserTemplatesDir) { UseShellExecute = true });
                // 刷新改由窗口重新激活时触发（用户拷贝 .dotx 后切回窗口即可看到新模板）
            }
            catch { }
        }

        protected override void OnActivated(EventArgs e)
        {
            base.OnActivated(e);
            // 模板目录可能已被外部变更：仅在模板数量/路径变化时刷新，不打断当前选择
            try
            {
                var builtIn = EmbeddedAssets.LoadBuiltInDefaultTemplate();
                var latest = TemplateStore.LoadAll(DocForgePaths.UserTemplatesDir, builtIn);
                var currentIds = string.Join("|", _templates.Select(t => t.Manifest.Id + ":" + t.DotxPath));
                var latestIds = string.Join("|", latest.Select(t => t.Manifest.Id + ":" + t.DotxPath));
                if (currentIds != latestIds)
                    RefreshTemplates();
            }
            catch { }
        }

        private void OpenOutputBtn_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                string dir = (OutputDirBox.Text ?? string.Empty).Trim();
                if (Directory.Exists(dir))
                    Process.Start(new ProcessStartInfo("explorer.exe", dir) { UseShellExecute = true });
            }
            catch { }
        }

        private void OpenDocxBtn_Click(object sender, RoutedEventArgs e)
        {
            if (!string.IsNullOrEmpty(_lastOutputDocx) && File.Exists(_lastOutputDocx))
                Process.Start(new ProcessStartInfo(_lastOutputDocx) { UseShellExecute = true });
        }

        private void OpenHtmlBtn_Click(object sender, RoutedEventArgs e)
        {
            if (!string.IsNullOrEmpty(_lastOutputHtml) && File.Exists(_lastOutputHtml))
                Process.Start(new ProcessStartInfo(_lastOutputHtml) { UseShellExecute = true });
        }

        private void ThemeBtn_Click(object sender, RoutedEventArgs e)
        {
            string next = string.Equals(App.Settings.Theme, "dark", StringComparison.OrdinalIgnoreCase) ? "light" : "dark";
            App.Settings.Theme = next;
            App.ApplyTheme(Theme.Get(next));
            App.SaveSettings();
            ThemeBtn.Content = next == "dark" ? "浅色" : "深色";
        }

        private sealed class CustomerChoice
        {
            public string Id { get; }
            public string Label { get; }
            public CustomerChoice(string id, string label) { Id = id; Label = label; }
            public override string ToString() => Label;
        }

        private sealed class MdChoice
        {
            public string FullPath { get; }
            public string RelativePath { get; }
            public MdChoice(string fullPath, string relativePath) { FullPath = fullPath; RelativePath = relativePath; }
            public override string ToString() => RelativePath;
        }

        private sealed class FindingRow
        {
            public string SeverityLabel { get; set; }
            public string RuleGroup { get; set; }
            public string RuleName { get; set; }
            public string RelativePath { get; set; }
            public string Location { get; set; }
            public string ContextSnippet { get; set; }
            public string SuggestedAction { get; set; }
        }
    }
}
