using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using MdViewer.Core;

namespace MdViewer
{
    public sealed class TagRowItem
    {
        public string Tag { get; set; }
        public string Display => "#" + Tag;
        public int Count { get; set; }
    }

    public sealed class TaskRowItem
    {
        public string Path { get; set; }
        public string RelativePath { get; set; }
        public int Line { get; set; }
        public int TaskIndex { get; set; }
        public bool Done { get; set; }
        public string Text { get; set; }
        public string Location => RelativePath + ":" + Line;
    }

    /// <summary>
    /// P2-3 侧栏「文件」面板轻量视图切换：目录树 / 标签 / 待办，以及正文 Front Matter 标签点击联动。
    /// </summary>
    public partial class MainWindow
    {
        private string _folderViewMode = "tree"; // tree | tags | tasks
        private string _selectedTagFilter;
        private bool _switchingFolderView;

        private void FolderMode_Checked(object sender, RoutedEventArgs e)
        {
            if (FolderModeTree == null || _switchingFolderView) return;
            string next = "tree";
            if (ReferenceEquals(sender, FolderModeTags)) next = "tags";
            else if (ReferenceEquals(sender, FolderModeTasks)) next = "tasks";
            SwitchFolderViewMode(next);
        }

        private void SwitchFolderViewMode(string mode, string selectTag = null)
        {
            _folderViewMode = (mode == "tags" || mode == "tasks") ? mode : "tree";
            if (!string.IsNullOrWhiteSpace(selectTag)) _selectedTagFilter = selectTag.Trim().TrimStart('#');

            _switchingFolderView = true;
            try
            {
                if (FolderModeTree != null) FolderModeTree.IsChecked = _folderViewMode == "tree";
                if (FolderModeTags != null) FolderModeTags.IsChecked = _folderViewMode == "tags";
                if (FolderModeTasks != null) FolderModeTasks.IsChecked = _folderViewMode == "tasks";
            }
            finally
            {
                _switchingFolderView = false;
            }

            bool searching = FolderSearchBox != null && !string.IsNullOrWhiteSpace(FolderSearchBox.Text);
            if (FileTree != null) FileTree.Visibility = (!searching && _folderViewMode == "tree") ? Visibility.Visible : Visibility.Collapsed;
            if (FolderTagsView != null) FolderTagsView.Visibility = (!searching && _folderViewMode == "tags") ? Visibility.Visible : Visibility.Collapsed;
            if (FolderTasksView != null) FolderTasksView.Visibility = (!searching && _folderViewMode == "tasks") ? Visibility.Visible : Visibility.Collapsed;

            if (_folderViewMode == "tags") _ = RefreshTagsViewAsync();
            else if (_folderViewMode == "tasks") _ = RefreshTasksViewAsync();
        }

        private async Task EnsureIndexReadyForViewsAsync()
        {
            if (_workspaceIndex.DocumentCount > 0) return;
            List<string> roots = EffectiveFolderRoots().Where(Directory.Exists).ToList();
            if (roots.Count > 0) await _workspaceIndex.BuildOrRefreshAsync(roots);
        }

        private async Task RefreshTagsViewAsync()
        {
            if (TagSummaryList == null || TagDocsList == null) return;
            await EnsureIndexReadyForViewsAsync();

            var tags = _workspaceIndex.GetAllTags()
                .Select(t => new TagRowItem { Tag = t.Tag, Count = t.Count })
                .ToList();
            TagSummaryList.ItemsSource = tags;

            if (tags.Count == 0)
            {
                TagDocsList.ItemsSource = null;
                return;
            }

            TagRowItem pick = null;
            if (!string.IsNullOrWhiteSpace(_selectedTagFilter))
                pick = tags.FirstOrDefault(t => string.Equals(t.Tag, _selectedTagFilter, StringComparison.OrdinalIgnoreCase));
            pick = pick ?? tags[0];
            TagSummaryList.SelectedItem = pick;
            ShowDocumentsForTag(pick.Tag);
        }

        private void TagSummaryList_SelectionChanged(object sender, SelectionChangedEventArgs e)
        {
            var item = TagSummaryList?.SelectedItem as TagRowItem;
            if (item == null) return;
            _selectedTagFilter = item.Tag;
            ShowDocumentsForTag(item.Tag);
        }

        private void ShowDocumentsForTag(string tag)
        {
            if (TagDocsList == null) return;
            var docs = _workspaceIndex.GetDocumentsByTag(tag);
            var rows = new List<FolderSearchResult>(docs.Count);
            foreach (var doc in docs)
            {
                rows.Add(new FolderSearchResult
                {
                    Path = doc.Path,
                    FileName = string.IsNullOrWhiteSpace(doc.Title) ? doc.FileName : doc.Title,
                    Snippet = doc.RelativePath
                });
            }
            TagDocsList.ItemsSource = rows;
        }

        private void TagDocsList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            var hit = TagDocsList?.SelectedItem as FolderSearchResult;
            if (hit == null || string.IsNullOrEmpty(hit.Path)) return;
            e.Handled = true;
            OpenFile(hit.Path, true);
        }

        private async Task RefreshTasksViewAsync()
        {
            if (FolderTasksList == null) return;
            await EnsureIndexReadyForViewsAsync();

            var tasks = _workspaceIndex.GetAllTasks(new WorkspaceTaskFilter
            {
                Status = "open",
                Limit = 300
            });
            var rows = tasks.Select(t => new TaskRowItem
            {
                Path = t.Path,
                RelativePath = t.RelativePath,
                Line = t.Line,
                TaskIndex = t.TaskIndex,
                Done = t.Done,
                Text = t.Text
            }).ToList();

            FolderTasksList.ItemsSource = rows;
            if (FolderTasksSummary != null)
                FolderTasksSummary.Text = rows.Count == 0 ? "书库暂无未完成待办" : string.Format("未完成待办 · {0} 项", rows.Count);
        }

        private async void FolderTaskCheck_Click(object sender, RoutedEventArgs e)
        {
            e.Handled = true;
            var fe = sender as FrameworkElement;
            var task = fe?.DataContext as TaskRowItem;
            if (task == null || string.IsNullOrEmpty(task.Path) || !File.Exists(task.Path)) return;

            try
            {
                bool isCurrent = NoteStore.SamePath(task.Path, _currentPath);
                if (isCurrent && _editDirty)
                {
                    StatusRight.Text = "当前文档有未保存修改，请先保存后再从待办列表勾选";
                    await RefreshTasksViewAsync();
                    return;
                }

                string disk = await Task.Run(() => TextLoader.ReadAllText(task.Path));
                string updated = TaskListToggler.Toggle(disk, task.TaskIndex, out bool changed, out bool newChecked);
                if (!changed) return;

                if (isCurrent) _suppressSelfTaskWatch = true;
                try
                {
                    await Task.Run(() => AtomicFile.WriteAllText(task.Path, updated, keepBackup: false));
                    DocumentCache.Invalidate(task.Path);
                    _workspaceIndex.UpsertFile(task.Path, FolderRootForPath(task.Path));
                    _workspaceIndex.SaveCache();

                    if (isCurrent)
                    {
                        _lastKnownDiskText = updated;
                        _currentText = updated;
                        if (_currentMode == ModeRead)
                        {
                            _editRenderAllowed = true;
                            try { Render(); }
                            finally { _editRenderAllowed = false; }
                        }
                        else if (_webReady)
                        {
                            PostObjectToPage("setSourceText", new { text = updated, silent = true });
                            await RefreshPreviewAsync(updated);
                        }
                    }
                }
                finally
                {
                    if (isCurrent) _ = Task.Delay(700).ContinueWith(_ => _suppressSelfTaskWatch = false);
                }

                StatusRight.Text = newChecked ? "已完成待办并写回原文档" : "已恢复待办状态";
                await RefreshTasksViewAsync();
            }
            catch (Exception ex)
            {
                Log.Error("侧栏待办勾选回写失败：" + task.Path, ex);
                StatusRight.Text = "回写待办失败：" + ex.Message;
            }
        }

        private void FolderTasksList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            var task = FolderTasksList?.SelectedItem as TaskRowItem;
            if (task == null || string.IsNullOrEmpty(task.Path)) return;
            e.Handled = true;
            _ = OpenTaskLocationAsync(task.Path, task.Line);
        }

        private async Task OpenTaskLocationAsync(string path, int oneBasedLine)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return;
            await OpenFileAsync(path, true);
            if (_webReady && oneBasedLine > 0)
            {
                await Task.Delay(240);
                PostObjectToPage("gotoLine", new { totalLines = Math.Max(oneBasedLine, 1), line = oneBasedLine });
            }
        }

        /// <summary>点击正文 Front Matter 的 .fm-tag 标签时，自动切到侧栏「文件 → 标签」视图并筛出该标签。</summary>
        private void FilterByTagFromPage(string tag)
        {
            string clean = (tag ?? string.Empty).Trim().TrimStart('#');
            if (clean.Length == 0) return;

            if (EffectiveFolderRoots().Count == 0)
            {
                OpenPalette("#" + clean);
                return;
            }

            if (TocToggle != null && TocToggle.IsChecked != true)
            {
                TocToggle.IsChecked = true;
                UpdateChrome();
            }

            SwitchSidebarTab("files");
            EnsureFolderPanel();
            SwitchFolderViewMode("tags", selectTag: clean);
            StatusRight.Text = "已按标签筛选：#" + clean;
        }
    }
}
