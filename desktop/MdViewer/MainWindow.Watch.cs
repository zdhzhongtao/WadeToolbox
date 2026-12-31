using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using MdViewer.Core;
using Microsoft.Web.WebView2.Core;

namespace MdViewer
{
    public partial class MainWindow
    {
        // ───────────────────────── 文件监听 ─────────────────────────

        /// <summary>
        /// 盯住当前文档。别的程序（编辑器、git、同步盘）一改就自动重新渲染。
        /// 用目录 + Filter 而不是直接盯文件，因为很多编辑器保存时是「删了重建」，
        /// 盯 inode 的写法会立刻失效。
        /// </summary>
        private void StartWatching()
        {
            StopWatching();

            if (string.IsNullOrEmpty(_currentPath)) return;
            if (!App.Settings.AutoReload) return;

            string dir = Path.GetDirectoryName(_currentPath);
            if (string.IsNullOrEmpty(dir) || !Directory.Exists(dir)) return;

            try
            {
                var watcher = new FileSystemWatcher(dir)
                {
                    Filter = Path.GetFileName(_currentPath),
                    NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.Size |
                                   NotifyFilters.FileName | NotifyFilters.CreationTime,
                    IncludeSubdirectories = false,
                    EnableRaisingEvents = false
                };

                watcher.Changed += OnSourceTouched;
                watcher.Created += OnSourceTouched;
                watcher.Deleted += OnSourceGone;
                watcher.Renamed += OnSourceRenamed;
                watcher.Error += OnWatcherError;
                watcher.EnableRaisingEvents = true;

                _watcher = watcher;
            }
            catch (Exception ex)
            {
                Log.Error("启动文件监听失败", ex);
                _watcher = null;
            }

            UpdateWatchHint();
        }

        private void StopWatching()
        {
            if (_watcher == null) return;
            try
            {
                _watcher.EnableRaisingEvents = false;
                _watcher.Changed -= OnSourceTouched;
                _watcher.Created -= OnSourceTouched;
                _watcher.Deleted -= OnSourceGone;
                _watcher.Renamed -= OnSourceRenamed;
                _watcher.Error -= OnWatcherError;
                _watcher.Dispose();
            }
            catch (Exception ex)
            {
                Log.Error("停止文件监听失败", ex);
            }
            _watcher = null;
            UpdateWatchHint();
        }

        private void OnWatcherError(object sender, ErrorEventArgs e)
        {
            // 缓冲区溢出之类的：重启监听，别让自动刷新就这么静默死掉。
            // FileSystemWatcher 的事件在 ThreadPool 线程上，StartWatching 会碰 WPF 控件，
            // 必须切回 UI 线程，否则跨线程异常会让进程静默退出。
            Log.Error("文件监听出错", e.GetException());
            Dispatcher.BeginInvoke(new Action(StartWatching));
        }

        /// <summary>文件被写入：阅读态防抖自动热重载并高亮变更段落；编辑态/标脏时对比磁盘差异并弹出非阻塞冲突条。</summary>
        private void OnSourceTouched(object sender, FileSystemEventArgs e)
        {
            if (!App.Settings.AutoReload || _suppressSelfTaskWatch || _suppressSelfSaveWatch) return;

            Dispatcher.BeginInvoke(new Action(() =>
            {
                if (_watcher == null) return;
                if (_currentMode == ModeRead && !_editDirty)
                {
                    _reloadTimer.Stop();
                    _reloadTimer.Start();
                }
                else
                {
                    ScheduleExternalConflictCheck();
                }
            }));
        }

        private void OnSourceGone(object sender, FileSystemEventArgs e)
        {
            Dispatcher.BeginInvoke(new Action(() =>
            {
                _reloadTimer.Stop();
                StatusRight.Text = "文件被删除或移走了，内容还是上次读到的";
                ShowReloadHint("文件已不存在", false);
            }));
        }

        private void OnSourceRenamed(object sender, RenamedEventArgs e)
        {
            if (!App.Settings.AutoReload || _suppressSelfTaskWatch || _suppressSelfSaveWatch) return;

            // 许多编辑器和 Agent 通过「写临时文件 → 原子 rename 覆盖目标」保存：
            // 当 FullPath 仍等于当前文档路径时，等同于文件被写入，应自动热重载并保持滚动位置。
            if (!string.IsNullOrEmpty(_currentPath) && NoteStore.SamePath(e.FullPath, _currentPath))
            {
                OnSourceTouched(sender, e);
                return;
            }

            Dispatcher.BeginInvoke(new Action(() =>
            {
                _reloadTimer.Stop();
                StatusRight.Text = "文件被重命名了：" + Path.GetFileName(e.FullPath);
                ShowReloadHint("文件已被重命名", false);
            }));
        }

        private void UpdateWatchHint()
        {
            bool on = _watcher != null;
            ReloadButton.ToolTip = on
                ? "重新读取 (F5) · 已开启外部改动自动刷新"
                : "重新读取 (F5)";
        }

        private void ShowReloadHint(string text, bool positive)
        {
            ReloadHint.Text = text;
            ReloadHint.Foreground = positive
                ? Resolve("ThemeSuccess", System.Windows.Media.Brushes.Transparent)
                : Resolve("ThemeWarning", System.Windows.Media.Brushes.Transparent);
            ReloadHint.Visibility = Visibility.Visible;
            _reloadHintTimer.Stop();
            _reloadHintTimer.Start();
        }

        // ───────────────────────── 刷新 ─────────────────────────

        private void Reload_Click(object sender, RoutedEventArgs e)
        {
            _ = ReloadCurrentAsync(false);
        }

        /// <summary>
        /// 重新从磁盘读一遍。auto = 由文件监听触发，内容没变就什么都不做，
        /// 免得编辑器每次自动保存都闪一下。
        /// </summary>
        private async Task ReloadCurrentAsync(bool auto)
        {
            if (string.IsNullOrEmpty(_currentPath)) return;
            // 自动刷新绝不打断编辑态或有未保存改动的文档（防止排队中的定时器 tick 吞光标）
            if (auto && (_currentMode != ModeRead || _editDirty)) return;

            if (!auto && !await ConfirmDiscardChangesAsync()) return;

            int seq = _openSeq;
            string path = _currentPath;

            if (!File.Exists(path))
            {
                StatusRight.Text = "文件已经不在了，保留上次读到的内容";
                ShowReloadHint("文件已不存在", false);
                return;
            }

            await CaptureScrollAsync();
            if (seq != _openSeq) return;

            if (_currentKind == KindEpub)
            {
                bool ok = await OpenEpubAsync(path, false, true, seq);
                if (ok && seq == _openSeq) ShowReloadHint(auto ? "已自动重新载入" : "已重新载入", true);
                return;
            }

            string text = null;
            for (int attempt = 0; attempt < 3; attempt++)
            {
                if (seq != _openSeq) return;
                try
                {
                    text = await Task.Run(() => TextLoader.ReadAllText(path));
                    break;
                }
                catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException)
                {
                    await Task.Delay(180);
                }
                catch (Exception ex)
                {
                    Log.Error("重新读取失败", ex);
                    break;
                }
            }

            if (seq != _openSeq) return;
            if (text == null)
            {
                _restorePending = false;
                StatusRight.Text = "读不出来，可能正被别的程序占用";
                ShowReloadHint("读取失败", false);
                return;
            }

            bool changed = !string.Equals(text, _currentText, StringComparison.Ordinal);
            if (auto && !changed)
            {
                _restorePending = false;
                return;
            }

            // 外部修改把旧正文从磁盘覆盖掉之前，先给旧正文留一份 conflict 快照
            if (changed)
            {
                try
                {
                    string previousText = _currentText;
                    await Task.Run(() => VersionSnapshotStore.Capture(
                        App.DataDir, path, previousText ?? string.Empty, VersionSnapshotStore.ReasonConflict));
                }
                catch (Exception ex)
                {
                    Log.Error("外部更新前快照失败：" + path, ex);
                }
                if (seq != _openSeq) return;
            }

            List<DiffLineRange> changedRanges = null;
            string prevText = _currentText;
            if (auto && changed && _currentMode == ModeRead)
            {
                changedRanges = await Task.Run(() => TextDiff.ComputeChangedNewLines(prevText, text));
            }

            // 外部修改若在当前阅读位置上方增删行，用行级 Diff 将旧源码行号映射到新行号以防滚动漂移
            if (changed && _restoreSourceLine >= 0)
            {
                int oldLine = _restoreSourceLine;
                _restoreSourceLine = await Task.Run(() => TextDiff.MapLine(prevText, text, oldLine));
                if (seq != _openSeq) return;
            }

            bool needLines = true;
            int tocLevel = App.Settings.TocMaxLevel;
            RenderedMarkdown prepared = await Task.Run(() => MarkdownRenderer.Render(text, needLines, tocLevel));
            if (seq != _openSeq) return;

            if (prepared != null && prepared.Error == null)
                DocumentCache.Put(path, needLines, tocLevel, text, prepared);

            _lastKnownDiskText = text;
            _currentText = text;
            _pendingChangedRanges = changedRanges;
            _reloadPreserveScroll = true;
            _editRenderAllowed = true;
            try { Render(prepared); }
            finally
            {
                _editRenderAllowed = false;
                _reloadPreserveScroll = false;
            }
            HideExternalConflictBanner();

            if (auto && changedRanges != null && changedRanges.Count > 0)
                ShowReloadHint(string.Format("外部已更新（{0} 处变更）", changedRanges.Count), true);
            else
                ShowReloadHint(auto ? "已自动重新载入" : "已重新载入", true);
        }

        // ───────────────────────── EPUB ─────────────────────────

        /// <summary>书的身份：路径 + 大小 + 修改时间。书没被动过就复用上次解压的目录。</summary>
        private static string EpubKey(string path)
        {
            string stamp = string.Empty;
            try
            {
                var info = new FileInfo(path);
                stamp = info.Length.ToString() + "|" + info.LastWriteTimeUtc.Ticks.ToString();
            }
            catch (Exception)
            {
                stamp = DateTime.UtcNow.Ticks.ToString();
            }

            byte[] hash = SHA1.HashData(Encoding.UTF8.GetBytes(path.ToLowerInvariant() + "|" + stamp));
            var sb = new StringBuilder(16);
            for (int i = 0; i < 8; i++) sb.Append(hash[i].ToString("x2"));
            return sb.ToString();
        }

        private async Task<bool> OpenEpubAsync(string full, bool addToRecent, bool keepScroll = false, int? openSeq = null)
        {
            int seq = openSeq ?? _openSeq;
            await Task.WhenAll(EnsureWebViewAsync(), App.AssetsInitTask);
            if (seq != _openSeq) return false;
            if (_webFailed)
            {
                AppDialog.Warn(this, "这台机器上没有 WebView2 运行时，EPUB 的排版显示不了。\n" +
                    "可以点下面的按钮去装一个，装完重启本程序。", "打不开 EPUB");
                return false;
            }

            if (!keepScroll)
            {
                if (!string.IsNullOrEmpty(_currentPath) && !NoteStore.SamePath(_currentPath, full))
                {
                    await CaptureScrollAsync(false);
                    if (seq != _openSeq) return false;
                    SaveScrollPosition(_currentPath, _liveRatio, deferSave: true);
                }
            }

            string host = "epub" + (_docSeq + 1) + ".local";
            string dir = Path.Combine(App.EpubCacheDir, EpubKey(full));

            try
            {
                // 放在所有 seq 校验之后进入 try，保证任何提前 return 或异常都能由 finally 清理 BusyPanel
                ShowBusy("正在解析 EPUB…");
                var document = await Task.Run(() =>
                    EpubReader.Open(full, dir, "https://" + host, keepScroll));

                if (seq != _openSeq) return false;

                UnmapCurrentHosts();
                _epub = document;
                _epubHost = host;
                _currentKind = KindEpub;
                _currentMode = ModeRead;
                _session.IsUntitled = false;
                _editDirty = false;
                _currentPath = full;
                _currentText = HtmlSanitizer.ToPlainText(document.BodyHtml ?? string.Empty);
                App.Settings.LastDir = Path.GetDirectoryName(full) ?? string.Empty;
                App.Settings.LastDocument = full;

                if (!keepScroll)
                {
                    _restoreY = 0;
                    _restoreRatio = 0;
                    _restorePending = App.Settings.RememberScroll && TryRecallScroll(full);
                }

                _web.Map(host, document.RootDir);

                UpdateWindowTitle();
                ShowDocumentView();
                ApplyTocVisibility();
                RenderEpubPage();

                if (addToRecent)
                {
                    AddRecent(full);
                    PushHistory(full);
                }

                if (document.SkippedChapters > 0)
                    StatusRight.Text = "有 " + document.SkippedChapters + " 章读不出来，已跳过";

                StartWatching();
                return true;
            }
            catch (FriendlyException ex)
            {
                Log.Error("EPUB 解析失败：" + full, ex);
                if (seq == _openSeq)
                {
                    AppDialog.Error(this, ex.Message, "打不开这本 EPUB");
                    if (string.IsNullOrEmpty(_currentPath)) ShowWelcome();
                }
                return false;
            }
            catch (Exception ex)
            {
                Log.Error("EPUB 解析失败：" + full, ex);
                if (seq == _openSeq)
                {
                    AppDialog.Error(this, "这本 EPUB 打不开：\n" + ex.Message, "出错了");
                    if (string.IsNullOrEmpty(_currentPath)) ShowWelcome();
                }
                return false;
            }
            finally
            {
                // 无条件清理：切走文档后 seq 已变化，若仍判断 seq == _openSeq 会把「正在解析 EPUB…」留在屏幕上
                HideBusy();
            }
        }

        private bool _busy { get { return _session.Busy; } set { _session.Busy = value; } }
        private int _busyCount;

        private void ShowBusy(string text)
        {
            _busyCount++;
            _busy = true;
            EnsureBusyPanel();
            if (BusyText != null) BusyText.Text = text;
            // BusyPanel 和 WebView2 在同一个 Grid 里，HwndHost 会把它盖住；
            // 解析期间先把正文藏起来，用户才能看见「正在解析」。
            HideLoadingSkeleton();
            UncloakWindow();
            View.Visibility = Visibility.Collapsed;
            BusyPanel.Visibility = Visibility.Visible;
        }

        private void HideBusy()
        {
            if (_busyCount > 0) _busyCount--;
            if (_busyCount > 0) return;
            _busy = false;
            BusyPanel.Visibility = Visibility.Collapsed;
            if (!_webFailed && _session.HasDocument)
            {
                View.Visibility = Visibility.Visible;
            }
        }

        // ───────────────────────── 设置 / 更新 / 关于 ─────────────────────────

        /// <summary>设置窗口里改了东西，立刻把主窗口和页面同步过去（不等关窗口）。</summary>
        public void ApplySettingsPreview()
        {
            UpdateChrome();
            if (!_webReady) return;

            PostThemeToPage();
            PostToPage("fontSize", App.Settings.FontSize.ToString());
            PostFontsToPage();
            PostWidthToPage();
            PostTypographyToPage();
            PostSidebarStateToPage();
            PostToPage("typewriterMode", App.Settings.TypewriterMode ? "1" : "0");
            PostToPage("editCtrlKLink", App.Settings.EditCtrlKInsertsLink ? "1" : "0");
            PostToPage("editInlinePreview", App.Settings.EditInlinePreview ? "1" : "0");
        }

        /// <summary>自定义 CSS 皮肤或大纲层级变化时立即重渲染当前文档，保留滚动位置。</summary>
        public void ApplySkinOrTocChangedPreview()
        {
            _skinCacheKey = null;
            if (!_webReady || !_session.HasDocument) return;
            _restorePending = App.Settings.RememberScroll;
            Render();
        }

        private void Settings_Click(object sender, RoutedEventArgs e)
        {
            ShowSettings(null);
        }

        private void UpdateBadge_Click(object sender, RoutedEventArgs e)
        {
            ShowSettings(SettingsWindow.SectionUpdate);
        }

        private void ShowSettings(string section)
        {
            // 比 id 而不是明暗：同明暗下换主题（github-light → sepia）也得重新推给页面
            string beforeThemeId = App.EffectiveMarkdownTheme.Id;
            int beforeFont = App.Settings.FontSize;
            double beforeWidth = App.Settings.MaxContentWidth;
            bool beforeWide = App.Settings.WideMode;
            bool beforeWatch = App.Settings.AutoReload;
            string beforeSkin = App.Settings.SkinFile ?? string.Empty;
            int beforeTocLevel = App.Settings.TocMaxLevel;

            var dialog = new SettingsWindow { Owner = this };
            if (!string.IsNullOrEmpty(section)) dialog.RequestSection(section);
            dialog.ShowDialog();

            UpdateChrome();

            bool themeChanged = !string.Equals(beforeThemeId, App.EffectiveMarkdownTheme.Id, StringComparison.Ordinal);
            bool layoutChanged = beforeFont != App.Settings.FontSize ||
                                 beforeWide != App.Settings.WideMode ||
                                 Math.Abs(beforeWidth - App.Settings.MaxContentWidth) > 0.5;
            bool skinOrTocChanged = !string.Equals(beforeSkin, App.Settings.SkinFile ?? string.Empty, StringComparison.OrdinalIgnoreCase)
                                    || beforeTocLevel != App.Settings.TocMaxLevel;

            if (themeChanged)
            {
                ApplyViewBackground();
                PostThemeToPage();
            }

            if (layoutChanged && _webReady)
            {
                PostToPage("fontSize", App.Settings.FontSize.ToString());
                PostWidthToPage();
            }

            if (_webReady) PostTypographyToPage();

            if (beforeWatch != App.Settings.AutoReload)
            {
                SyncWatchForEdit();
            }

            if ((dialog.NeedsRerender || skinOrTocChanged) && _webReady)
            {
                _skinCacheKey = null;
                _restorePending = App.Settings.RememberScroll;
                Render();
            }
        }

        public void ShowUpdateBadge(UpdateResult result)
        {
            if (result == null || !result.CanDownload)
            {
                UpdateBadge.Visibility = Visibility.Collapsed;
                return;
            }
            UpdateBadgeText.Text = "新版本 " + result.Latest;
            UpdateBadge.ToolTip = "有新版本 " + result.Latest + "，点这里查看";
            UpdateBadge.Visibility = Visibility.Visible;
        }

        public void HideUpdateBadge()
        {
            UpdateBadge.Visibility = Visibility.Collapsed;
        }

        private void ShowAbout()
        {
            string version = App.VersionText;
            AppDialog.Info(this,
                "Markdown 阅读器 " + version + "\n"
                + ".md / .epub 本地阅读与编辑，纯离线运行\n\n"
                + "数据目录：" + App.DataDir + "\n"
                + "日志文件：" + Log.FilePath + "\n\n"
                + "按 F5 重新读取，设置里可以开启自动刷新。",
                "关于 Markdown 阅读器");
        }
    }
}
