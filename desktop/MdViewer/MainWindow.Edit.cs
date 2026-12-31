using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using MdViewer.Core;
using Microsoft.Win32;

namespace MdViewer
{
    /// <summary>
    /// 编辑能力：三态切换、分屏预览、单屏即时渲染、图片落盘、保存 / 另存为 / 草稿搬迁。
    /// 只处理宿主这一侧；页面脚本在 app.js，纯逻辑在 MdViewer.Core.ImageStore。
    /// </summary>
    public partial class MainWindow
    {
        private const string ModeRead = "read";
        private const string ModeSplit = "split";
        private const string ModeIr = "ir";

        /// <summary>当前模式。阅读态是默认值，打开文档不会自动进入编辑。</summary>
        private string _currentMode { get { return _session.Mode; } set { _session.Mode = value; } }

        /// <summary>这一轮编辑用的草稿编号；保存 / 放弃时整目录搬走或删掉。</summary>
        private string _draftId { get { return _session.DraftId; } set { _session.DraftId = value; } }

        /// <summary>有改动还没写回磁盘。编辑期间所有自动刷新都靠它挡住。</summary>
        private bool _editDirty { get { return _session.EditDirty; } set { _session.EditDirty = value; } }

        /// <summary>源码改动防抖 400ms；只有预览会更新，页面不重建。</summary>
        private readonly System.Windows.Threading.DispatcherTimer _sourceTimer =
            new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(400) };

        /// <summary>
        /// 只有模式切换 / 保存这类用户自己发起的动作才允许重建页面。
        /// 其它任何 Render() 在编辑态都必须跳过 —— 重渲染会直接吞掉光标。
        /// </summary>
        private bool _editRenderAllowed
        {
            get { return _session.EditRenderAllowed; }
            set { _session.EditRenderAllowed = value; }
        }

        /// <summary>模式切换期间再点一次菜单/快捷键时直接忽略，避免两个 Render 交错。</summary>
        private bool _switchingMode;

        /// <summary>保存重入保护：连按 Ctrl+S 时避免并发写盘。</summary>
        private bool _saving;

        /// <summary>预览版本号：保存或新一轮预览开始时递增，丢掉迟到的旧渲染结果。</summary>
        private int _previewVersion;

        /// <summary>新建空白 Markdown 草稿（Ctrl+N），直接进入分屏编辑，按 Ctrl+S 时选保存位置。</summary>
        private Task NewDocumentAsync()
        {
            return NewDocumentInternalAsync("# 未命名文档\n\n", false, null);
        }

        /// <summary>从内置模板新建：内容预填并标脏，保存时再选落盘位置。</summary>
        private Task NewDocumentFromTemplateAsync(DocumentTemplate template)
        {
            if (template == null) return Task.CompletedTask;
            return NewDocumentInternalAsync(template.Content ?? string.Empty, true, template);
        }

        private async Task NewDocumentInternalAsync(string initialText, bool dirty, DocumentTemplate template)
        {
            if (!await ConfirmDiscardChangesAsync()) return;
            StopWatching();
            StopSpeak(true);
            UnmapCurrentHosts();
            ImageStore.CleanupDraft(_draftId);

            await Task.WhenAll(EnsureWebViewAsync(), App.AssetsInitTask);
            if (!_web.IsReady)
            {
                StatusRight.Text = "WebView2 不可用，无法新建编辑草稿";
                return;
            }

            _session.ResetForWelcome();
            _session.IsUntitled = true;
            _currentKind = KindMarkdown;
            _currentMode = ModeSplit;
            _currentText = string.IsNullOrEmpty(initialText) ? "# 未命名文档\n\n" : initialText;
            _draftId = ImageStore.NewDraftId();
            // 空白草稿不标脏：误点新建后直接点 × 可以无打扰关闭。模板带有内容，必须标脏，
            // 否则误关时会把预填内容丢掉；一旦开始输入也同样标脏。
            _editDirty = dirty;

            _doc = MarkdownRenderer.Render(_currentText, true);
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
            if (template != null)
                StatusRight.Text = "已从模板新建：" + template.Name + "，Ctrl+S 保存";
        }

        /// <summary>文件 → 从模板新建：菜单项在构造时按 Core 里的模板表动态生成。</summary>
        private void BuildTemplateMenu()
        {
            if (TemplateMenu == null) return;
            TemplateMenu.Items.Clear();
            foreach (var template in DocumentTemplates.All)
            {
                var item = new MenuItem
                {
                    Header = template.Name,
                    ToolTip = template.Description,
                    Tag = template
                };
                item.Click += TemplateMenuItem_Click;
                TemplateMenu.Items.Add(item);
            }
        }

        private void TemplateMenuItem_Click(object sender, RoutedEventArgs e)
        {
            var item = sender as MenuItem;
            var template = item == null ? null : item.Tag as DocumentTemplate;
            if (template != null) _ = NewDocumentFromTemplateAsync(template);
        }

        /// <summary>编辑 → 插入静态目录：把当前渲染出的标题树写成 Markdown 列表，插到光标处。</summary>
        private void InsertStaticToc()
        {
            if (_currentMode == ModeRead || !_session.HasDocument)
            {
                StatusRight.Text = "切到分屏或即时渲染后可以插入目录";
                return;
            }
            if (_currentKind == KindEpub)
            {
                StatusRight.Text = "EPUB 只读，不能插入目录";
                return;
            }

            var toc = _doc == null ? null : _doc.Toc;
            if (toc == null || toc.Count == 0)
            {
                StatusRight.Text = "当前文档还没有标题，无法生成目录";
                return;
            }

            var sb = new StringBuilder(toc.Count * 48);
            sb.Append("<!-- 由 MdViewer 插入的静态目录 -->\n");
            foreach (var item in toc)
            {
                int level = item.Level < 1 ? 1 : (item.Level > 6 ? 6 : item.Level);
                sb.Append(' ', (level - 1) * 2);
                string text = (item.Text ?? string.Empty)
                    .Replace("\\", "\\\\")
                    .Replace("[", "\\[")
                    .Replace("]", "\\]");
                string id = (item.Id ?? string.Empty).Replace(")", "%29");
                sb.Append("- [").Append(text).Append("](#").Append(id).Append(")\n");
            }

            PostToPage("insertText", sb.ToString());
            _editDirty = true;
            UpdateEditChrome();
            SyncWatchForEdit();
            StatusRight.Text = "已插入静态目录（" + toc.Count + " 项）";
        }

        // ───────────────────────── 模式 ─────────────────────────
        // 入口和下拉菜单在 MainWindow.ModeMenu.cs；这里只负责切换本身。
        // SwitchModeAsync 的滚动恢复 / 草稿 / 图片搬迁逻辑保持原样。

        private async Task SwitchModeAsync(string next)
        {
            if (_switchingMode) return;
            _switchingMode = true;
            try
            {
                next = HistoryStore.NormalizeTabMode(next);

                // 离开编辑态前先把页面里的字收回来，不然切到别的模式再切回来就没了
                if (_currentMode == ModeSplit || _currentMode == ModeIr) await CaptureSourceTextAsync();

                // 复用现有滚动通道：CaptureScrollAsync 会打上 _restorePending，
                // 新页面 ready 时 RestoreScrollIfPending 把位置放回去。
                await CaptureScrollAsync();

                _currentMode = next;
                if (!_session.IsUntitled && !string.IsNullOrEmpty(_currentPath))
                    SetTabMode(_currentPath, next, deferSave: true);
                if ((next == ModeSplit || next == ModeIr) && string.IsNullOrEmpty(_draftId))
                    _draftId = ImageStore.NewDraftId();

                _editRenderAllowed = true;
                try { Render(); }
                finally { _editRenderAllowed = false; }
                UpdateEditChrome();
                SyncWatchForEdit();

                // 状态栏不再写长句模式说明：模式在按钮和「模式」菜单里看，保存状态在右下角图标上看。
                // 但不能直接清空 —— Render() 刚填好的「标题 / 字符 / 字数」会一起被抹掉，
                // 切到编辑态后统计就一直是空的，直到第一次编辑才回来。这里先清临时消息再补回统计。
                StatusRight.Text = string.Empty;
                UpdateStatus();
            }
            finally
            {
                _switchingMode = false;
            }
        }

        /// <summary>状态栏和按钮跟着模式 / 保存状态走。</summary>
        private void UpdateEditChrome()
        {
            if (EditStatus == null) return;

            string label = _currentMode == ModeSplit ? "分屏"
                : _currentMode == ModeIr ? "即时渲染" : "阅读";

            // 保存图标常驻：有未保存改动才亮起、可点；已经保存（或只读）就是灰色，
            // 点不动，tooltip 里直接说清楚当前没有要保存的东西。
            bool editing = _currentMode == ModeSplit || _currentMode == ModeIr;
            bool open = _session.HasDocument && _currentKind != KindEpub;
            bool canSave = open && (_editDirty || _session.IsUntitled);
            SaveButton.IsEnabled = canSave;
            SaveButton.Visibility = Visibility.Visible;
            SaveButton.SetResourceReference(System.Windows.Controls.Control.ForegroundProperty,
                canSave ? "ThemeAccent" : "ThemeTextSecondary");
            SaveButton.ToolTip = !open
                ? (_currentKind == KindEpub ? "EPUB 只读，不能保存" : "还没有打开文档")
                : canSave ? "有未保存改动，点此保存 (Ctrl+S)"
                : "已保存，没有未保存改动 (Ctrl+S)";

            if (SaveMenuItem != null) SaveMenuItem.IsEnabled = canSave;
            if (SaveAsMenuItem != null) SaveAsMenuItem.IsEnabled = open;
            if (InsertImageMenuItem != null) InsertImageMenuItem.IsEnabled = editing && open;
            if (InsertTocMenuItem != null) InsertTocMenuItem.IsEnabled = editing && open;

            bool canDiscard = open && (_editDirty || _session.IsUntitled);
            if (DiscardMenuItem != null)
            {
                DiscardMenuItem.IsEnabled = canDiscard;
                DiscardMenuItem.Header = _session.IsUntitled ? "放弃并关闭草稿" : "放弃未保存改动";
            }
            if (DiscardButton != null)
            {
                DiscardButton.Visibility = canDiscard ? Visibility.Visible : Visibility.Collapsed;
                DiscardButton.ToolTip = _session.IsUntitled
                    ? "放弃并关闭当前草稿 (Ctrl+W)"
                    : "放弃未保存的改动并恢复原文";
            }

            // 精简模式状态：去掉“阅读 · 只读”的重复字样，只在有未保存改动时额外提示
            EditStatus.Text = _editDirty ? label + " · 未保存" : label;
            UpdateWindowTitle();
            UpdateModeMenuChecks();
            RefreshTabBar();
        }

        /// <summary>编辑中保持 FileSystemWatcher 开启以检测外部修改冲突，仅停止自动热重载定时器。</summary>
        private void SyncWatchForEdit()
        {
            if (_currentMode != ModeRead || _editDirty)
            {
                _reloadTimer.Stop();
                if (_watcher == null && !string.IsNullOrEmpty(_currentPath) && App.Settings.AutoReload)
                    StartWatching();
            }
            else
            {
                StartWatching();
            }
        }

        private void QueueSourceRefresh()
        {
            _editDirty = true;
            _reloadTimer.Stop();
            UpdateEditChrome();

            _sourceTimer.Stop();
            _sourceTimer.Start();
            ScheduleRecoverySnapshot();
        }

        private async Task<string> ReadSourceTextAsync()
        {
            if (!_webReady || _web.Core == null) return null;
            try
            {
                string raw = await _web.ExecuteScriptAsync(
                    "window.__mdviewer ? window.__mdviewer.getSource() : ''");
                if (raw == null) return null;
                return JsonSerializer.Deserialize(raw, HostJsonContext.Default.String) ?? string.Empty;
            }
            catch (Exception ex)
            {
                Log.Error("读取源码失败", ex);
                return null;
            }
        }

        private async Task CaptureSourceTextAsync()
        {
            if (_currentMode == ModeRead || _currentKind != KindMarkdown) return;
            string text = await ReadSourceTextAsync();
            if (text == null) return;
            if (!string.Equals(text, _currentText, StringComparison.Ordinal))
            {
                _currentText = text;
                _editDirty = true;
            }
        }

        /// <summary>
        /// 防抖到期：只把正文换掉，不 Navigate、不重建页面。
        /// Markdig 渲染放到后台线程；回来后校验版本，迟到的结果不覆盖新一轮。
        /// </summary>
        private async Task RefreshPreviewAsync(string overrideText = null, bool forceFull = false)
        {
            if (_currentMode == ModeRead || _currentKind != KindMarkdown || !_session.HasDocument) return;

            int version = ++_previewVersion;
            string path = _currentPath;
            string mode = _currentMode;
            bool untitled = _session.IsUntitled;

            string text = overrideText ?? await ReadSourceTextAsync();
            if (text == null || version != _previewVersion || mode != _currentMode) return;
            if (!untitled && !NoteStore.SamePath(path, _currentPath)) return;

            bool needLines = mode == ModeSplit;
            RenderedMarkdown doc = await Task.Run(() => MarkdownRenderer.Render(text, needLines, App.Settings.TocMaxLevel));
            if (version != _previewVersion || mode != _currentMode) return;
            if (!untitled && !NoteStore.SamePath(path, _currentPath)) return;

            _currentText = text;
            UpdateEditChrome();

            _doc = doc;
            string dir = string.IsNullOrEmpty(_currentPath) ? App.DataDir : (Path.GetDirectoryName(_currentPath) ?? App.DataDir);
            string body = ImageStore.InlineDraftImages(doc.BodyHtml, _draftId);
            if (!string.IsNullOrEmpty(_docHost))
            {
                string cacheBust = forceFull
                    ? _docSeq.ToString(CultureInfo.InvariantCulture) + "-" + version.ToString(CultureInfo.InvariantCulture)
                    : null;
                body = ImageRewriter.Rewrite(body, dir, _docHost, cacheBust);
                body = ImageRewriter.RewriteLinks(body, dir, _docHost);
            }

            FillToc();
            UpdateStatus();
            if (forceFull)
                PostObjectToPage("previewHtml", new { html = body, force = true });
            else
                PostToPage("previewHtml", body);
            if (_currentMode != ModeIr) PostAnnotationsToPage();
        }

        // ───────────────────────── 图片 ─────────────────────────

        private void InsertImage_Click(object sender, RoutedEventArgs e)
        {
            if (_currentMode == ModeRead || !_session.HasDocument) return;

            var dialog = new OpenFileDialog
            {
                Title = "插入图片",
                Filter = "图片|*.png;*.jpg;*.jpeg;*.gif;*.bmp;*.webp|所有文件|*.*",
                CheckFileExists = true,
                Multiselect = false
            };
            if (dialog.ShowDialog(this) != true) return;

            try
            {
                byte[] bytes = File.ReadAllBytes(dialog.FileName);
                string ext = Path.GetExtension(dialog.FileName).TrimStart('.');
                SavePastedImage(bytes, ext);
            }
            catch (Exception ex)
            {
                Log.Error("读取图片失败", ex);
                AppDialog.Error(this, "这张图片读不出来：" + ex.Message, "插入图片失败");
            }
        }

        /// <summary>页面粘贴 / 拖入的图片走这里；base64 解码后统一交给 ImageStore。</summary>
        private void HandlePasteImage(string base64, string ext)
        {
            if (_currentMode == ModeRead || !_session.HasDocument) return;
            if (string.IsNullOrWhiteSpace(base64))
            {
                StatusRight.Text = "图片内容是空的，没插进去";
                return;
            }

            try
            {
                byte[] bytes = Convert.FromBase64String(base64);
                SavePastedImage(bytes, ext);
            }
            catch (FormatException)
            {
                StatusRight.Text = "图片数据坏了，换一张再试";
            }
            catch (Exception ex)
            {
                Log.Error("保存粘贴图片失败", ex);
                StatusRight.Text = "图片没存上：" + ex.Message;
            }
        }

        /// <summary>直接从系统剪贴板插入图片（支持位图截图与复制的图片文件）。</summary>
        private void PasteClipboardImage()
        {
            if (!_session.HasDocument || _currentKind == KindEpub)
            {
                StatusRight.Text = "请先打开一篇可编辑的 Markdown 文档";
                return;
            }
            if (_currentMode == ModeRead)
            {
                StatusRight.Text = "请先切换到「分屏」或「即时渲染」编辑模式后再粘贴图片";
                return;
            }

            try
            {
                if (Clipboard.ContainsImage())
                {
                    var img = Clipboard.GetImage();
                    if (img != null)
                    {
                        var encoder = new System.Windows.Media.Imaging.PngBitmapEncoder();
                        encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(img));
                        using (var ms = new MemoryStream())
                        {
                            encoder.Save(ms);
                            SavePastedImage(ms.ToArray(), "png");
                            StatusRight.Text = "已从剪贴板插入截图并落盘到附件目录";
                            return;
                        }
                    }
                }

                if (Clipboard.ContainsFileDropList())
                {
                    var files = Clipboard.GetFileDropList();
                    int inserted = 0;
                    foreach (string file in files)
                    {
                        if (string.IsNullOrWhiteSpace(file) || !File.Exists(file)) continue;
                        string ext = Path.GetExtension(file).TrimStart('.');
                        if (!ImageStore.IsSafeImageExtension(ext)) continue;
                        SavePastedImage(File.ReadAllBytes(file), ext);
                        inserted++;
                    }
                    if (inserted > 0)
                    {
                        StatusRight.Text = string.Format("已插入 {0} 张剪贴板图片", inserted);
                        return;
                    }
                }

                StatusRight.Text = "剪贴板里没有可插入的图片";
            }
            catch (Exception ex)
            {
                Log.Error("从剪贴板插入图片失败", ex);
                StatusRight.Text = "插入剪贴板图片失败：" + ex.Message;
            }
        }

        private void SavePastedImage(byte[] bytes, string ext)
        {
            if (string.IsNullOrEmpty(_draftId)) _draftId = ImageStore.NewDraftId();

            // 分屏：先落草稿，预览用 data URI 内联，保存时再搬到文档旁。
            // IR：Vditor 直接按文档虚拟域名加载图片，草稿目录不在映射里；
            //     直接写到目标文档的 <名>.assets/，粘贴后立刻能看见，保存时也不用再搬。
            bool direct = _currentMode == ModeIr && !string.IsNullOrEmpty(_currentPath);
            string relative = direct
                ? ImageStore.SaveImage(bytes, ext, _currentPath, _draftId)
                : ImageStore.SaveImage(bytes, ext, null, _draftId);
            // 文档名含空格或括号时 folder（<名>.assets）也含空格/括号，用 CommonMark <...> 包裹避免链接被截断
            string safeRelative = relative.Replace('\\', '/');
            string mdTarget = "<" + safeRelative + ">";
            PostToPage("insertText", "![](" + mdTarget + ")");
            _editDirty = true;
            UpdateEditChrome();
            SyncWatchForEdit();
        }

        // ───────────────────────── 保存 / 另存为 ─────────────────────────

        private void Save_Click(object sender, RoutedEventArgs e)
        {
            _ = SaveAsync(false);
        }

        private async Task<bool> SaveAsync(bool saveAs)
        {
            if (_saving) return false;
            if (!_session.HasDocument || _currentKind == KindEpub) return false;
            if (_session.IsUntitled) saveAs = true;
            bool refreshSplitOnly = !_editDirty && !saveAs && _currentMode == ModeSplit && _webReady;
            if (!_editDirty && !saveAs && !refreshSplitOnly) return false;

            _saving = true;
            try
            {
                _previewVersion++;

                string preReadText = _currentMode == ModeRead ? _currentText : await ReadSourceTextAsync();
                if (refreshSplitOnly)
                {
                    if (preReadText != null && !string.Equals(preReadText, _currentText, StringComparison.Ordinal))
                    {
                        _editDirty = true;
                    }
                    else
                    {
                        _sourceTimer.Stop();
                        await RefreshPreviewAsync(preReadText ?? _currentText, forceFull: true);
                        _ = RefreshBacklinksAsync();
                        StatusRight.Text = "已刷新右侧预览";
                        return true;
                    }
                }

                string text = preReadText;
                if (text == null)
                {
                    StatusRight.Text = "读不到当前源码，保存取消了";
                    return false;
                }

                string oldPath = _currentPath;
                string target = _currentPath;
                if (saveAs)
                {
                    var dialog = new SaveFileDialog
                    {
                        Title = _session.IsUntitled ? "保存文档" : "另存为",
                        Filter = "Markdown 文件|*.md|所有文件|*.*",
                        FileName = string.IsNullOrEmpty(_currentPath) ? "未命名文档.md" : Path.GetFileName(_currentPath),
                        AddExtension = true,
                        OverwritePrompt = true
                    };
                    if (!string.IsNullOrWhiteSpace(App.Settings.LastDir) && Directory.Exists(App.Settings.LastDir))
                        dialog.InitialDirectory = App.Settings.LastDir;
                    if (dialog.ShowDialog(this) != true) return false;
                    target = dialog.FileName;
                }

                _suppressSelfSaveWatch = true;
                StopWatching();
                _reloadTimer.Stop();
                _sourceTimer.Stop();

                try
                {
                    Dictionary<string, string> promotedMap = null;
                    if (!string.IsNullOrEmpty(_draftId))
                    {
                        promotedMap = ImageStore.PromoteDraftAssets(_draftId, target, cleanupSource: false);
                        text = ReplaceAssetLinks(text, promotedMap);
                    }

                    // 覆盖磁盘文件前把上一版正文记入本地时光机，并保留旧正文用于附件生命周期回收
                    string previousDiskText = null;
                    if (!string.IsNullOrEmpty(target) && File.Exists(target))
                    {
                        try { previousDiskText = TextLoader.ReadAllText(target); }
                        catch (Exception) { previousDiskText = null; }
                    }
                    await Task.Run(() => CapturePreSaveSnapshot(target));
                    AtomicFile.WriteAllText(target, text, false);
                    _lastKnownDiskText = text;
                    HideImportBanner();
                    HideExternalConflictBanner();
                    DocumentCache.Invalidate(target);
                    WikiLinks.InvalidateCache(target);
                    UpsertWorkspaceIndexFile(target);
                    if (!string.IsNullOrEmpty(oldPath))
                    {
                        DocumentCache.Invalidate(oldPath);
                        WikiLinks.InvalidateCache(oldPath);
                    }
                    ImageStore.CleanupDraft(_draftId);
                    ClearCurrentRecoveryDraft();
                    _draftId = ImageStore.NewDraftId();

                    bool pathChanged = _session.IsUntitled || !NoteStore.SamePath(target, oldPath);

                    // 附件生命周期管理：删除图片链接并保存时，自动回收不再被引用的受管附件图片至回收站
                    if (!saveAs && !pathChanged && App.Settings != null && App.Settings.RecycleUnusedAssets
                        && previousDiskText != null && !string.Equals(previousDiskText, text, StringComparison.Ordinal))
                    {
                        string savedTarget = target;
                        string prevSnap = previousDiskText;
                        string currSnap = text;
                        _ = Task.Run(() =>
                        {
                            try
                            {
                                var removed = AttachmentLifecycle.FindRemovedAssets(prevSnap, currSnap, savedTarget);
                                if (removed.Count == 0) return;
                                AttachmentLifecycle.RecycleAssets(removed, savedTarget, out var recycled, out _);
                                if (recycled.Count > 0)
                                {
                                    Dispatcher.BeginInvoke(new Action(() =>
                                    {
                                        ShowToast("已回收未引用附件",
                                            string.Format("已将 {0} 张已移除链接的图片移入回收站", recycled.Count), null);
                                    }));
                                }
                            }
                            catch (Exception ex) { Log.Error("回收未引用附件失败：" + savedTarget, ex); }
                        });
                    }
                    _currentText = text;
                    _editDirty = false;

                    if (pathChanged)
                    {
                        await CaptureScrollAsync(true);
                        if (!string.IsNullOrEmpty(oldPath)) SaveScrollPosition(oldPath, _liveRatio);
                        _session.IsUntitled = false;
                        App.Settings.LastDir = Path.GetDirectoryName(target) ?? string.Empty;

                        double keepRatio = _restoreRatio;
                        double keepY = _restoreY;
                        _editRenderAllowed = true;
                        try
                        {
                            await LoadDocumentAsync(target, true);
                            _restoreRatio = keepRatio;
                            _restoreY = keepY;
                            _restorePending = true;
                        }
                        finally { _editRenderAllowed = false; }
                    }
                    else
                    {
                        if (promotedMap != null && promotedMap.Count > 0)
                            PostObjectToPage("replaceAssetLinks", promotedMap);

                        if (_currentMode == ModeSplit && _webReady)
                        {
                            await RefreshPreviewAsync(text, forceFull: true);
                            _ = RefreshBacklinksAsync();
                        }
                        else if (_currentMode == ModeIr && _webReady)
                        {
                            await RefreshPreviewAsync(text);
                        }
                    }

                    UpdateWindowTitle();
                    UpdateStatus();
                    UpdateEditChrome();
                    StatusRight.Text = (saveAs ? "已另存为 " : "已保存 ") + target;
                    return true;
                }
                catch (Exception ex)
                {
                    Log.Error("保存文档失败：" + target, ex);
                    AppDialog.Error(this, "保存没成功：" + ex.Message + "\n\n文件还在，可以先复制一份内容再试。", "保存失败");
                    return false;
                }
                finally
                {
                    SyncWatchForEdit();
                    _ = Task.Delay(700).ContinueWith(_ => _suppressSelfSaveWatch = false);
                }
            }
            finally
            {
                _saving = false;
            }
        }

        /// <summary>把草稿里的 assets/ 前缀换成目标文档自己的 &lt;名&gt;.assets/。</summary>
        private static string ReplaceAssetLinks(string text, Dictionary<string, string> map)
        {
            return ImageStore.ReplaceAssetLinks(text, map);
        }

        private void Discard_Click(object sender, RoutedEventArgs e)
        {
            _ = DiscardCurrentChangesAsync();
        }

        /// <summary>主动放弃当前草稿（新建文档直接关闭，已有文档恢复为磁盘原文）。</summary>
        private async Task DiscardCurrentChangesAsync()
        {
            if (!_session.HasDocument) return;

            if (_session.IsUntitled)
            {
                if (_editDirty)
                {
                    bool confirmed = AppDialog.Confirm(
                        this,
                        "新建草稿包含未保存的内容，放弃后将直接关闭且无法恢复。",
                        "放弃新建草稿？",
                        confirmText: "放弃并关闭",
                        cancelText: "继续编辑",
                        icon: AppDialogIcon.Warning,
                        isDanger: true);
                    if (!confirmed) return;
                }

                DiscardDraft();
                await CloseUntitledToFallbackAsync();
                return;
            }

            if (!_editDirty) return;

            string docName = string.IsNullOrEmpty(_currentPath) ? "当前文档" : Path.GetFileName(_currentPath);
            bool ok = AppDialog.Confirm(
                this,
                "确定要放弃对「" + docName + "」所做的全部未保存修改，并恢复为磁盘上的内容吗？",
                "放弃未保存的改动？",
                confirmText: "放弃改动",
                cancelText: "继续编辑",
                icon: AppDialogIcon.Warning,
                isDanger: true);
            if (!ok) return;

            DiscardDraft();
            _currentMode = ModeRead;
            if (!string.IsNullOrEmpty(_currentPath))
                SetTabMode(_currentPath, ModeRead, deferSave: true);
            _editRenderAllowed = true;
            try { Render(); }
            finally { _editRenderAllowed = false; }
            UpdateEditChrome();
            StatusRight.Text = "已放弃未保存改动";
        }

        /// <summary>切文档 / 关标签 / 重新读取前问一句，别悄悄丢改动。</summary>
        private async Task<bool> ConfirmDiscardChangesAsync()
        {
            if (!_editDirty) return true;

            string docName = _session.IsUntitled
                ? "未命名文档"
                : (string.IsNullOrEmpty(_currentPath) ? "当前文档" : Path.GetFileName(_currentPath));

            var answer = AppDialog.ConfirmSave(
                this,
                "保存对文档的更改？",
                "「" + docName + "」还有未保存的改动。如果直接继续，这些修改将会丢失。",
                saveText: "保存",
                discardText: "不保存",
                cancelText: "取消");

            if (answer == AppDialogResult.Cancel) return false;
            if (answer == AppDialogResult.Primary) return await SaveAsync(false);

            DiscardDraft();
            return true;
        }

        private void DiscardDraft()
        {
            ImageStore.CleanupDraft(_draftId);
            ClearCurrentRecoveryDraft();
            _draftId = null;
            _editDirty = false;
            UpdateEditChrome();

            // 内存里的文字也要回到磁盘版本，不然预览还留着刚丢弃的内容
            try
            {
                if (!string.IsNullOrEmpty(_currentPath) && File.Exists(_currentPath))
                    _currentText = TextLoader.ReadAllText(_currentPath);
            }
            catch (Exception ex) { Log.Error("恢复磁盘内容失败", ex); }
            SyncWatchForEdit();
        }
    }
}
