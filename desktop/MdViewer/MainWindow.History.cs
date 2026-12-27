using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 本地时光机（版本快照）入口与恢复链路：
    ///   · 保存前 / 外部冲突 / 采纳磁盘前自动留档（VersionSnapshotStore）；
    ///   · 「历史版本（时光机）…」列出快照 → DiffDialog 逐行对比 → 恢复前先给当前内容留 restore-backup 快照；
    ///   · 恢复后写回编辑区或阅读态，并标记为未保存（Ctrl+S 保存，关闭时会提示）。
    /// </summary>
    public partial class MainWindow
    {
        /// <summary>保存覆盖磁盘文件前，把即将被覆盖的上一版正文记一份 save 快照。</summary>
        private void CapturePreSaveSnapshot(string target)
        {
            try
            {
                if (string.IsNullOrEmpty(target) || !File.Exists(target)) return;
                string previous = TextLoader.ReadAllText(target);
                VersionSnapshotStore.Capture(App.DataDir, target, previous, VersionSnapshotStore.ReasonSave);
            }
            catch (Exception ex)
            {
                Log.Error("保存前快照失败：" + target, ex);
            }
        }

        /// <summary>外部冲突检测到磁盘与本地不一致时，把本地稿留一份 conflict 快照。</summary>
        private async Task CaptureConflictSnapshotAsync(string path, string localText)
        {
            try
            {
                if (string.IsNullOrEmpty(path) || localText == null) return;
                await Task.Run(() => VersionSnapshotStore.Capture(
                    App.DataDir, path, localText, VersionSnapshotStore.ReasonConflict));
            }
            catch (Exception ex)
            {
                Log.Error("冲突前快照失败：" + path, ex);
            }
        }

        /// <summary>采纳磁盘版本覆盖本地编辑区之前，把当前编辑区文本强制留一份 adopt 快照。</summary>
        private async Task CaptureAdoptSnapshotAsync(string path)
        {
            try
            {
                if (string.IsNullOrEmpty(path)) return;
                string localText = _currentMode == ModeRead ? _currentText : (await ReadSourceTextAsync() ?? _currentText);
                await Task.Run(() => VersionSnapshotStore.Capture(
                    App.DataDir, path, localText ?? string.Empty, VersionSnapshotStore.ReasonAdopt));
            }
            catch (Exception ex)
            {
                Log.Error("采纳前快照失败：" + path, ex);
            }
        }

        private void ConflictHistory_Click(object sender, RoutedEventArgs e)
        {
            _ = ShowHistoryDialogAsync();
        }

        private void MenuHistory_Click(object sender, RoutedEventArgs e)
        {
            _ = ShowHistoryDialogAsync();
        }

        /// <summary>「历史版本（时光机）…」：列出快照 → 选中对比 → 确认恢复。</summary>
        private async Task ShowHistoryDialogAsync()
        {
            if (!_session.HasDocument)
            {
                StatusRight.Text = "先打开一篇文档再查看历史版本";
                return;
            }
            if (_currentKind == KindEpub)
            {
                StatusRight.Text = "EPUB 只读，没有历史版本";
                return;
            }
            if (string.IsNullOrEmpty(_currentPath))
            {
                StatusRight.Text = "未保存的新文档还没有历史版本，保存一次后再试";
                return;
            }

            string path = _currentPath;
            string docName = Path.GetFileName(path);

            while (true)
            {
                if (!NoteStore.SamePath(path, _currentPath)) return;

                List<SnapshotEntry> entries;
                try
                {
                    entries = await Task.Run(() => VersionSnapshotStore.List(App.DataDir, path));
                }
                catch (Exception ex)
                {
                    Log.Error("读取历史版本列表失败：" + path, ex);
                    entries = new List<SnapshotEntry>();
                }
                if (!NoteStore.SamePath(path, _currentPath)) return;

                var dialog = new HistoryDialog(this, docName, entries);
                if (dialog.ShowDialog() != true) return;

                if (dialog.ClearRequested)
                {
                    try
                    {
                        int removed = await Task.Run(() => VersionSnapshotStore.Clear(App.DataDir, path));
                        StatusRight.Text = "已清空 " + removed.ToString(CultureInfo.InvariantCulture) + " 份历史快照";
                    }
                    catch (Exception ex)
                    {
                        Log.Error("清空历史快照失败：" + path, ex);
                        AppDialog.Error(this, "清空历史快照失败：" + ex.Message, "历史版本");
                    }
                    return;
                }

                SnapshotEntry entry = dialog.SelectedEntry;
                if (entry == null) continue;

                string snapshotText = null;
                try
                {
                    snapshotText = await Task.Run(() => VersionSnapshotStore.ReadContent(App.DataDir, path, entry));
                }
                catch (Exception ex)
                {
                    Log.Error("读取历史快照失败：" + path, ex);
                }
                if (!NoteStore.SamePath(path, _currentPath)) return;
                if (snapshotText == null)
                {
                    AppDialog.Warn(this, "这份历史快照的文件已经不存在，可能已被清理。", "历史版本");
                    continue;
                }

                string currentText = _currentMode == ModeRead
                    ? _currentText
                    : (await ReadSourceTextAsync() ?? _currentText);
                if (!NoteStore.SamePath(path, _currentPath)) return;

                TextDiffSummary diff;
                try
                {
                    diff = await Task.Run(() => TextDiff.Compute(snapshotText, currentText, contextLines: 3));
                }
                catch (Exception ex)
                {
                    Log.Error("计算历史版本差异失败", ex);
                    diff = new TextDiffSummary();
                }

                string when = FormatSnapshotTime(entry);
                var options = new DiffDialogOptions
                {
                    Title = "对比历史版本 — " + docName,
                    HeaderText = "历史版本对比：" + docName,
                    LeftLabel = "历史快照 " + when + "（" + VersionSnapshotStore.ReasonLabel(entry.Reason) + "，-）",
                    RightLabel = "当前内容（+）",
                    PrimaryText = "恢复此版本",
                    SecondaryText = "返回列表",
                    Diff = diff
                };
                var diffDialog = new DiffDialog(this, options);
                if (diffDialog.ShowDialog() == true && diffDialog.AdoptDiskVersion)
                {
                    await RestoreSnapshotAsync(path, entry, snapshotText);
                    return;
                }
                // 取消恢复：回到历史列表继续挑选
            }
        }

        /// <summary>把选中的快照回填到编辑区 / 阅读态；恢复前先给当前内容留一份 restore-backup 快照。</summary>
        private async Task RestoreSnapshotAsync(string path, SnapshotEntry entry, string snapshotText)
        {
            if (string.IsNullOrEmpty(path) || !NoteStore.SamePath(path, _currentPath)) return;
            if (_currentKind == KindEpub) return;

            string currentText = _currentMode == ModeRead
                ? _currentText
                : (await ReadSourceTextAsync() ?? _currentText);
            if (!NoteStore.SamePath(path, _currentPath)) return;

            try
            {
                await Task.Run(() => VersionSnapshotStore.Capture(
                    App.DataDir, path, currentText ?? string.Empty, VersionSnapshotStore.ReasonRestoreBackup));
            }
            catch (Exception ex)
            {
                Log.Error("恢复前快照失败：" + path, ex);
            }
            if (!NoteStore.SamePath(path, _currentPath)) return;

            bool changed = !string.Equals(snapshotText ?? string.Empty, currentText ?? string.Empty, StringComparison.Ordinal);
            string when = FormatSnapshotTime(entry);

            _currentText = snapshotText ?? string.Empty;
            DocumentCache.Invalidate(path);
            _pendingChangedRanges = null;

            if (_currentMode != ModeRead && _webReady)
            {
                // 静默回填编辑区（不触发 sourceChanged），再直接刷新预览避免与 postMessage 竞态
                PostObjectToPage("setSourceText", new { text = _currentText, silent = true });
                _editDirty = changed;
                UpdateEditChrome();
                SyncWatchForEdit();
                await RefreshPreviewAsync(_currentText);
            }
            else
            {
                _editDirty = changed;
                _editRenderAllowed = true;
                try { Render(); }
                finally { _editRenderAllowed = false; }
                UpdateEditChrome();
                SyncWatchForEdit();
            }

            if (changed)
            {
                StatusRight.Text = "已恢复 " + when + " 的历史版本（未保存，Ctrl+S 保存）";
                ShowToast("已恢复历史版本", "来自 " + when + " · " + VersionSnapshotStore.ReasonLabel(entry.Reason), null);
            }
            else
            {
                StatusRight.Text = "该历史快照与当前内容完全相同";
            }
        }

        private static string FormatSnapshotTime(SnapshotEntry entry)
        {
            if (entry == null) return string.Empty;
            if (entry.When == DateTimeOffset.MinValue) return entry.Timestamp ?? string.Empty;
            return entry.When.ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
        }
    }
}
