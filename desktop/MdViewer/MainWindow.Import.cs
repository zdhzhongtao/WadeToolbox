using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;
using MdViewer.Core;
using MdViewer.Core.Importers;
using Microsoft.Win32;

namespace MdViewer
{
    /// <summary>
    /// P1 能力闭环：
    ///   · P1-1 万能文档拖入即读 / 转 Markdown（只读源文件 + ImportBanner + 另存为 .md + 批量导入）
    ///   · P1-2 剪贴板 CF_HTML 富文本智能粘贴转 Markdown + 一键「为 AI 复制」
    ///   · P1-3 AI 外部修改协同（变更段落高亮跳转 + 编辑态冲突提示条与 Diff 对比）
    /// </summary>
    public partial class MainWindow
    {
        private ImportResult _activeImport;
        private string _lastKnownDiskText;
        private string _conflictDiskText;
        private TextDiffSummary _conflictDiff;
        private List<DiffLineRange> _pendingChangedRanges;
        private System.Windows.Threading.DispatcherTimer _conflictCheckTimer;
        private bool _suppressSelfSaveWatch;

        // ───────────────────────── P1-1 万能文档导入 ─────────────────────────

        private async Task ImportExternalDocumentAsync(string sourcePath)
        {
            if (string.IsNullOrWhiteSpace(sourcePath) || !File.Exists(sourcePath)) return;
            if (!await ConfirmDiscardChangesAsync()) return;

            StopWatching();
            StopSpeak(true);
            HideExternalConflictBanner();
            HideZipArchiveBanner();

            ShowBusy("正在转换为 Markdown…");
            ImportResult result;
            try
            {
                result = await DocumentImporter.ConvertAsync(sourcePath, App.Settings.MarkItDownPath);
            }
            catch (Exception ex)
            {
                Log.Error("导入文档失败：" + sourcePath, ex);
                result = ImportResult.Fail(sourcePath, "builtin", ex.Message);
            }
            finally
            {
                HideBusy();
            }

            if (result == null || !result.Success)
            {
                AppDialog.Warn(this, result?.Error ?? "文档转换失败。", "无法导入文档");
                return;
            }

            await Task.WhenAll(EnsureWebViewAsync(), App.AssetsInitTask);
            if (!_web.IsReady)
            {
                StatusRight.Text = "WebView2 不可用，无法预览转换结果";
                return;
            }

            UnmapCurrentHosts();
            ImageStore.CleanupDraft(_draftId);
            _session.ResetForWelcome();
            _session.IsUntitled = true;
            _currentKind = KindMarkdown;
            _currentMode = ModeRead;
            _currentText = result.Markdown ?? string.Empty;
            _draftId = ImageStore.NewDraftId();
            _editDirty = false; // 导入预览态先不标脏，避免用户只是看一眼关窗被拦截；编辑或另存为由用户决定
            _activeImport = result;

            _doc = MarkdownRenderer.Render(_currentText, true, App.Settings.TocMaxLevel);
            HideLoadingSkeleton();
            UncloakWindow();
            WelcomePanel.Visibility = Visibility.Collapsed;
            FallbackPanel.Visibility = Visibility.Collapsed;
            View.Visibility = Visibility.Visible;

            _editRenderAllowed = true;
            try { Render(_doc); }
            finally { _editRenderAllowed = false; }

            FillToc();
            UpdateWindowTitle();
            UpdateStatus();
            UpdateEditChrome();
            RefreshTabBar();
            ShowImportBanner(result);
            StatusRight.Text = "已通过「" + result.EngineName + "」转换预览（源文件只读未修改）";
        }

        private void ShowImportBanner(ImportResult result)
        {
            if (ImportBanner == null || ImportBannerText == null || result == null) return;
            string name = Path.GetFileName(result.SourcePath ?? string.Empty);
            string warnPart = result.Warnings != null && result.Warnings.Count > 0
                ? string.Format(" · {0} 条提示", result.Warnings.Count)
                : string.Empty;
            ImportBannerText.Text = string.Format("已转换预览：{0}（{1}{2}）· 源文件只读未改动",
                name, result.EngineName, warnPart);
            ImportBanner.ToolTip = result.Warnings != null && result.Warnings.Count > 0
                ? string.Join("\n", result.Warnings)
                : result.SourcePath;
            ImportBanner.Visibility = Visibility.Visible;
        }

        private void HideImportBanner()
        {
            _activeImport = null;
            if (ImportBanner != null) ImportBanner.Visibility = Visibility.Collapsed;
        }

        private void ImportSaveMd_Click(object sender, RoutedEventArgs e)
        {
            _ = SaveImportedAsMarkdownAsync();
        }

        private async Task SaveImportedAsMarkdownAsync()
        {
            if (!_session.HasDocument) return;
            string sourceDir = _activeImport != null && !string.IsNullOrEmpty(_activeImport.SourcePath)
                ? Path.GetDirectoryName(_activeImport.SourcePath)
                : App.Settings.LastDir;
            string suggested = _activeImport != null && !string.IsNullOrEmpty(_activeImport.SuggestedFileName)
                ? _activeImport.SuggestedFileName
                : "imported.md";

            var dialog = new SaveFileDialog
            {
                Title = "另存为 Markdown",
                Filter = "Markdown 文件|*.md|所有文件|*.*",
                FileName = suggested,
                AddExtension = true,
                OverwritePrompt = true,
                InitialDirectory = !string.IsNullOrWhiteSpace(sourceDir) && Directory.Exists(sourceDir) ? sourceDir : null
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                string text = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
                AtomicFile.WriteAllText(dialog.FileName, text, keepBackup: false);
                HideImportBanner();
                _editDirty = false;
                UpsertWorkspaceIndexFile(dialog.FileName);
                await LoadDocumentAsync(dialog.FileName, true);
                ShowToast("已另存为 Markdown", Path.GetFileName(dialog.FileName), dialog.FileName);
            }
            catch (Exception ex)
            {
                Log.Error("另存为导入 Markdown 失败", ex);
                AppDialog.Error(this, "另存为失败：" + ex.Message, "保存失败");
            }
        }

        private void ImportEdit_Click(object sender, RoutedEventArgs e)
        {
            SetModeFromMenu(ModeSplit);
        }

        private void ImportCopyMd_Click(object sender, RoutedEventArgs e)
        {
            try
            {
                Clipboard.SetText(_currentText ?? string.Empty);
                StatusRight.Text = "已复制转换后的 Markdown 全文";
            }
            catch (Exception ex)
            {
                Log.Error("复制 Markdown 失败", ex);
            }
        }

        private void ImportBannerClose_Click(object sender, RoutedEventArgs e)
        {
            HideImportBanner();
        }

        private void ImportDocument_Click(object sender, RoutedEventArgs e)
        {
            var dialog = new OpenFileDialog
            {
                Title = "导入外部文档为 Markdown",
                Filter = "支持导入的文档|*.docx;*.xlsx;*.pptx;*.html;*.htm;*.csv;*.tsv;*.json;*.xml;*.pdf|"
                         + "Office 文档|*.docx;*.xlsx;*.pptx|"
                         + "网页与数据|*.html;*.htm;*.csv;*.tsv;*.json;*.xml|"
                         + "PDF（需本机 markitdown）|*.pdf|所有文件|*.*",
                CheckFileExists = true,
                Multiselect = false
            };
            if (!string.IsNullOrWhiteSpace(App.Settings.LastDir) && Directory.Exists(App.Settings.LastDir))
                dialog.InitialDirectory = App.Settings.LastDir;

            if (dialog.ShowDialog(this) == true)
                _ = ImportExternalDocumentAsync(dialog.FileName);
        }

        private async void BatchImportFolder_Click(object sender, RoutedEventArgs e)
        {
            var srcDlg = new OpenFolderDialog { Title = "选择要批量转换的源文件夹" };
            if (!string.IsNullOrWhiteSpace(App.Settings.LastDir) && Directory.Exists(App.Settings.LastDir))
                srcDlg.InitialDirectory = App.Settings.LastDir;
            if (srcDlg.ShowDialog(this) != true || string.IsNullOrWhiteSpace(srcDlg.FolderName)) return;

            var dstDlg = new OpenFolderDialog
            {
                Title = "选择输出 Markdown 的目标文件夹",
                InitialDirectory = srcDlg.FolderName
            };
            if (dstDlg.ShowDialog(this) != true || string.IsNullOrWhiteSpace(dstDlg.FolderName)) return;

            string srcDir = srcDlg.FolderName;
            string dstDir = dstDlg.FolderName;

            var candidates = new List<string>();
            try
            {
                foreach (string file in Directory.EnumerateFiles(srcDir, "*.*", SearchOption.AllDirectories))
                {
                    if (DocumentImporter.IsSupported(file)) candidates.Add(file);
                }
            }
            catch (Exception ex)
            {
                AppDialog.Error(this, "扫描源目录失败：" + ex.Message, "批量导入");
                return;
            }

            if (candidates.Count == 0)
            {
                AppDialog.Info(this, "所选文件夹里没有可导入的文档（.docx / .xlsx / .pptx / .html / .csv / .json / .xml / .pdf）。", "批量导入");
                return;
            }

            // 批量导入前自动创建目标文件夹的 Copy-on-Write 快照
            string snapRoot = FolderRootForPath(dstDir) ?? dstDir;
            _ = Task.Run(() => WorkspaceSnapshotStore.Capture(
                App.DataDir, snapRoot, WorkspaceSnapshotStore.ReasonBatchImport, "批量导入前"));

            ShowBusy(string.Format("正在批量转换 {0} 个文档…", candidates.Count));
            int okCount = 0;
            int failCount = 0;
            string markItDownPath = App.Settings.MarkItDownPath;
            var writeLock = new object();

            try
            {
                await Task.Run(() =>
                {
                    var opts = new ParallelOptions { MaxDegreeOfParallelism = Math.Max(1, Math.Min(4, Environment.ProcessorCount)) };
                    Parallel.ForEach(candidates, opts, file =>
                    {
                        ImportResult res = DocumentImporter.Convert(file, markItDownPath);
                        if (!res.Success)
                        {
                            Interlocked.Increment(ref failCount);
                            return;
                        }

                        try
                        {
                            string relDir = Path.GetDirectoryName(Path.GetRelativePath(srcDir, file)) ?? string.Empty;
                            string outDir = Path.Combine(dstDir, relDir);
                            Directory.CreateDirectory(outDir);

                            string stem = Path.GetFileNameWithoutExtension(file);
                            string target;
                            lock (writeLock)
                            {
                                target = Path.Combine(outDir, stem + ".md");
                                int suffix = 1;
                                while (File.Exists(target))
                                    target = Path.Combine(outDir, stem + "-" + (suffix++) + ".md");
                                AtomicFile.WriteAllText(target, res.Markdown, keepBackup: false);
                            }
                            Interlocked.Increment(ref okCount);
                        }
                        catch (Exception)
                        {
                            Interlocked.Increment(ref failCount);
                        }
                    });
                });
            }
            finally
            {
                HideBusy();
            }

            string summary = string.Format("成功转换 {0} 个，失败 {1} 个（不覆盖同名已有文件）", okCount, failCount);
            StatusRight.Text = "批量导入完成：" + summary;
            ShowToast("批量导入完成", summary, dstDir);
        }

        // ───────────────────────── P1-2 智能粘贴 & 为 AI 复制 ─────────────────────────

        private void HandlePasteRichHtml(string html, string plain)
        {
            if (_currentMode == ModeRead || !_session.HasDocument) return;

            bool useSmart = App.Settings != null && App.Settings.SmartHtmlPaste;
            if (useSmart && !string.IsNullOrWhiteSpace(html) && HtmlToMarkdownConverter.HasRichSemanticMarkup(html))
            {
                string md = HtmlToMarkdownConverter.ConvertHtml(html);
                if (!string.IsNullOrWhiteSpace(md))
                {
                    PostToPage("insertText", md);
                    _editDirty = true;
                    UpdateEditChrome();
                    StatusRight.Text = "已将富文本转换为 Markdown 粘贴（Ctrl+Z 可撤回）";
                    return;
                }
            }

            if (plain != null)
            {
                PostToPage("insertText", plain);
                _editDirty = true;
                UpdateEditChrome();
            }
        }

        private void PastePlainText()
        {
            if (_currentMode == ModeRead || !_session.HasDocument)
            {
                StatusRight.Text = "切到编辑模式后可粘贴纯文本";
                return;
            }

            try
            {
                if (!Clipboard.ContainsText()) return;
                string plain = Clipboard.GetText(TextDataFormat.UnicodeText);
                if (string.IsNullOrEmpty(plain)) return;
                PostToPage("insertText", plain);
                _editDirty = true;
                UpdateEditChrome();
                StatusRight.Text = "已粘贴纯文本";
            }
            catch (Exception ex)
            {
                Log.Error("粘贴纯文本失败", ex);
            }
        }

        private async Task CopyForLlmAsync(bool selectionOnly)
        {
            if (!_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再复制给 AI";
                return;
            }

            string selectedText = null;
            string sectionHeading = null;

            if (selectionOnly && _webReady && _web.IsReady)
            {
                try
                {
                    string raw = await _web.ExecuteScriptAsync(
                        "window.__mdviewer && window.__mdviewer.getSelectionContext ? window.__mdviewer.getSelectionContext() : ''");
                    if (!string.IsNullOrEmpty(raw) && raw != "\"\"" && raw != "null")
                    {
                        string inner = JsonSerializer.Deserialize<string>(raw);
                        if (!string.IsNullOrWhiteSpace(inner))
                        {
                            using (var doc = JsonDocument.Parse(inner))
                            {
                                if (doc.RootElement.TryGetProperty("text", out var t)) selectedText = t.GetString();
                                if (doc.RootElement.TryGetProperty("heading", out var h)) sectionHeading = h.GetString();
                            }
                        }
                    }
                }
                catch (Exception ex)
                {
                    Log.Error("读取页面选区失败", ex);
                }
            }

            string source = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
            string label = string.IsNullOrEmpty(_currentPath) ? "未命名文档.md" : RelativeToLibrary(_currentPath);

            var formatted = LlmCopyFormatter.Format(source, new LlmCopyOptions
            {
                RelativeOrFileName = label,
                SelectedText = selectedText,
                SectionHeading = sectionHeading,
                StripFrontMatter = true
            });

            try
            {
                Clipboard.SetText(formatted.Text);
                string scope = formatted.IsSelection ? "选区" : "全文";
                string tokenNote = string.Format("≈ {0:N0} tokens", formatted.EstimatedTokens);
                StatusRight.Text = string.Format("已复制{0}给 AI（{1}）", scope, tokenNote);
                ShowToast("已复制为 AI 上下文", string.Format("{0}（{1}）· {2}", label, scope, tokenNote), null);
            }
            catch (Exception ex)
            {
                Log.Error("复制 AI 上下文失败", ex);
                StatusRight.Text = "复制失败：" + ex.Message;
            }
        }

        // ───────────────────────── P1-3 AI 外部修改协同 ─────────────────────────

        private void ScheduleExternalConflictCheck()
        {
            if (_conflictCheckTimer == null)
            {
                _conflictCheckTimer = new System.Windows.Threading.DispatcherTimer
                {
                    Interval = TimeSpan.FromMilliseconds(450)
                };
                _conflictCheckTimer.Tick += async (s, e) =>
                {
                    _conflictCheckTimer.Stop();
                    await CheckExternalConflictAsync();
                };
            }
            _conflictCheckTimer.Stop();
            _conflictCheckTimer.Start();
        }

        private async Task CheckExternalConflictAsync()
        {
            if (string.IsNullOrEmpty(_currentPath) || !File.Exists(_currentPath)) return;
            if (_suppressSelfSaveWatch || _suppressSelfTaskWatch) return;

            string path = _currentPath;
            string diskText = null;
            for (int attempt = 0; attempt < 3; attempt++)
            {
                try
                {
                    diskText = await Task.Run(() => TextLoader.ReadAllText(path));
                    break;
                }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
                {
                    await Task.Delay(150);
                }
                catch (Exception) { break; }
            }

            if (diskText == null || !NoteStore.SamePath(path, _currentPath)) return;
            if (string.Equals(diskText, _lastKnownDiskText, StringComparison.Ordinal)) return;

            string localText = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
            if (string.Equals(diskText, localText, StringComparison.Ordinal))
            {
                _lastKnownDiskText = diskText;
                HideExternalConflictBanner();
                return;
            }

            _conflictDiskText = diskText;
            _conflictDiff = await Task.Run(() => TextDiff.Compute(localText, diskText, contextLines: 3));
            // 冲突发现时自动把本地稿留一份 conflict 快照：即使之后误点「采纳磁盘版本」也能从历史版本找回
            await CaptureConflictSnapshotAsync(path, localText);
            if (!NoteStore.SamePath(path, _currentPath)) return;
            ShowExternalConflictBanner(_conflictDiff);
        }

        private void ShowExternalConflictBanner(TextDiffSummary diff)
        {
            if (ExternalConflictBanner == null || ExternalConflictText == null || diff == null) return;
            ExternalConflictText.Text = string.Format("文件已被外部程序修改（检测到 +{0} / -{1} 行变动）· 已自动备份本地稿",
                diff.AddedLines, diff.RemovedLines);
            ExternalConflictBanner.Visibility = Visibility.Visible;
        }

        private void HideExternalConflictBanner()
        {
            _conflictDiskText = null;
            _conflictDiff = null;
            if (ExternalConflictBanner != null) ExternalConflictBanner.Visibility = Visibility.Collapsed;
        }

        private async void ConflictCompare_Click(object sender, RoutedEventArgs e)
        {
            if (_conflictDiskText == null) return;
            string localText = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
            var freshDiff = await Task.Run(() => TextDiff.Compute(localText, _conflictDiskText, contextLines: 3));
            string name = string.IsNullOrEmpty(_currentPath) ? "当前文档" : Path.GetFileName(_currentPath);

            var dlg = new DiffDialog(this, name, freshDiff);
            if (dlg.ShowDialog() == true && dlg.AdoptDiskVersion)
                await AdoptDiskVersionAsync();
        }

        private async void ConflictReload_Click(object sender, RoutedEventArgs e)
        {
            await AdoptDiskVersionAsync();
        }

        private void ConflictKeep_Click(object sender, RoutedEventArgs e)
        {
            if (_conflictDiskText != null) _lastKnownDiskText = _conflictDiskText;
            HideExternalConflictBanner();
            StatusRight.Text = "已保留当前编辑内容";
        }

        private async Task AdoptDiskVersionAsync()
        {
            if (string.IsNullOrEmpty(_currentPath) || !File.Exists(_currentPath)) return;
            // 覆盖本地编辑区之前强制留一份 adopt 快照，避免误点「采纳磁盘版本」后本地稿找不回来
            if (_editDirty) await CaptureAdoptSnapshotAsync(_currentPath);
            if (string.IsNullOrEmpty(_currentPath) || !File.Exists(_currentPath)) return;
            await CaptureScrollAsync();
            string prevText = _currentText;
            string disk = _conflictDiskText ?? await Task.Run(() => TextLoader.ReadAllText(_currentPath));
            if (_restoreSourceLine >= 0)
            {
                int oldLine = _restoreSourceLine;
                _restoreSourceLine = await Task.Run(() => TextDiff.MapLine(prevText, disk, oldLine));
            }
            HideExternalConflictBanner();

            _lastKnownDiskText = disk;
            _currentText = disk;
            _editDirty = false;
            DocumentCache.Invalidate(_currentPath);

            if (_currentMode != ModeRead && _webReady)
            {
                // 静默回填编辑区（不触发 sourceChanged 重新标脏），并直接用磁盘文本刷新预览避免与 postMessage 竞态
                PostObjectToPage("setSourceText", new { text = disk, silent = true });
                _editDirty = false;
                UpdateEditChrome();
                await RefreshPreviewAsync(disk);
            }
            else
            {
                _reloadPreserveScroll = true;
                _editRenderAllowed = true;
                try { Render(); }
                finally
                {
                    _editRenderAllowed = false;
                    _reloadPreserveScroll = false;
                }
            }
            UpdateEditChrome();
            StatusRight.Text = "已重新加载磁盘最新版本";
        }

        private void PostPendingChangedLinesToPage()
        {
            if (_pendingChangedRanges == null || _pendingChangedRanges.Count == 0 || !_webReady) return;
            var ranges = _pendingChangedRanges;
            _pendingChangedRanges = null;
            PostObjectToPage("highlightChangedLines", ranges);
        }

        private void ReloadHint_MouseLeftButtonUp(object sender, MouseButtonEventArgs e)
        {
            if (!_webReady) return;
            PostToPage("scrollToChangedBlock", "1");
        }
    }
}
