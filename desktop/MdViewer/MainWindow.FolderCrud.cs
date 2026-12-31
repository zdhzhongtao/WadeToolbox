using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// P0-3 侧栏文件树完整 CRUD：新建文档、新建子文件夹、重命名、安全移入 Windows 回收站，
    /// 以及面包屑点击定位目录、复制路径/WikiLink。
    /// </summary>
    public partial class MainWindow
    {
        private void FileTree_PreviewMouseRightButtonDown(object sender, MouseButtonEventArgs e)
        {
            if (FileTree == null) return;
            var dep = e.OriginalSource as DependencyObject;
            while (dep != null && !(dep is TreeViewItem))
                dep = VisualTreeHelper.GetParent(dep);

            var treeItem = dep as TreeViewItem;
            if (treeItem == null)
            {
                FileTree.ContextMenu = null;
                return;
            }

            treeItem.IsSelected = true;
            treeItem.Focus();

            var node = treeItem.DataContext as FileNode;
            if (node == null || string.IsNullOrEmpty(node.Path))
            {
                FileTree.ContextMenu = null;
                return;
            }

            FileTree.ContextMenu = BuildFileTreeContextMenu(node);
        }

        private ContextMenu BuildFileTreeContextMenu(FileNode node)
        {
            var menu = new ContextMenu();

            if (node.IsFolder)
            {
                var newDoc = new MenuItem { Header = "新建 Markdown 文档…" };
                newDoc.Click += (s, e) => _ = CreateNewMarkdownInFolderAsync(node.Path);
                menu.Items.Add(newDoc);

                var newSub = new MenuItem { Header = "新建子文件夹…" };
                newSub.Click += (s, e) => CreateNewSubFolder(node.Path);
                menu.Items.Add(newSub);

                if (!node.IsRoot)
                {
                    menu.Items.Add(new Separator());
                    var rename = new MenuItem { Header = "重命名…", InputGestureText = "F2" };
                    rename.Click += (s, e) => _ = RenameNodeAsync(node);
                    menu.Items.Add(rename);

                    var del = new MenuItem { Header = "移入回收站…", InputGestureText = "Del" };
                    del.Click += (s, e) => _ = DeleteNodeToRecycleBinAsync(node);
                    menu.Items.Add(del);
                }

                menu.Items.Add(new Separator());
                var openExplorer = new MenuItem { Header = "在资源管理器中打开" };
                openExplorer.Click += (s, e) => OpenExternal(node.Path);
                menu.Items.Add(openExplorer);

                var copyAbs = new MenuItem { Header = "复制绝对路径" };
                copyAbs.Click += (s, e) => CopyTextWithStatus(node.Path, "已复制绝对路径");
                menu.Items.Add(copyAbs);

                var copyRel = new MenuItem { Header = "复制相对路径" };
                copyRel.Click += (s, e) => CopyTextWithStatus(RelativeToLibrary(node.Path), "已复制相对路径");
                menu.Items.Add(copyRel);
            }
            else
            {
                var open = new MenuItem { Header = "打开" };
                open.Click += (s, e) => OpenFile(node.Path, true);
                menu.Items.Add(open);

                var openExt = new MenuItem { Header = "在外部编辑器打开" };
                openExt.Click += (s, e) => OpenPathInExternalEditor(node.Path);
                menu.Items.Add(openExt);

                menu.Items.Add(new Separator());
                var rename = new MenuItem { Header = "重命名…", InputGestureText = "F2" };
                rename.Click += (s, e) => _ = RenameNodeAsync(node);
                menu.Items.Add(rename);

                var del = new MenuItem { Header = "移入回收站…", InputGestureText = "Del" };
                del.Click += (s, e) => _ = DeleteNodeToRecycleBinAsync(node);
                menu.Items.Add(del);

                menu.Items.Add(new Separator());
                var copyWiki = new MenuItem { Header = "复制 [[WikiLink]]" };
                copyWiki.Click += (s, e) => CopyTextWithStatus(BuildWikiLinkForPath(node.Path), "已复制 WikiLink");
                menu.Items.Add(copyWiki);

                var copyRel = new MenuItem { Header = "复制相对路径" };
                copyRel.Click += (s, e) => CopyTextWithStatus(RelativeToLibrary(node.Path), "已复制相对路径");
                menu.Items.Add(copyRel);

                var reveal = new MenuItem { Header = "在资源管理器中定位" };
                reveal.Click += (s, e) => RevealInExplorer(node.Path);
                menu.Items.Add(reveal);
            }

            return menu;
        }

        private async Task CreateNewMarkdownInFolderAsync(string folderPath)
        {
            List<string> roots = EffectiveFolderRoots();
            if (!RecycleBin.EnsureWithinRoot(folderPath, roots, allowRootItself: true, out string rootErr))
            {
                AppDialog.Warn(this, rootErr, "无法新建文档");
                return;
            }

            string raw = AppDialog.Prompt(
                this,
                "新建 Markdown 文档",
                "输入新文档名称（可省略 .md 后缀）：",
                initialValue: "新建文档.md",
                selectStemOnly: true,
                confirmText: "创建");
            if (raw == null) return;

            string name = raw.Trim();
            if (name.Length == 0) return;
            if (string.IsNullOrEmpty(Path.GetExtension(name))) name += ".md";

            if (!RecycleBin.TryCombineSafeChild(folderPath, name, roots, out string targetPath, out string err))
            {
                AppDialog.Warn(this, err, "文件名不合法");
                return;
            }

            if (File.Exists(targetPath) || Directory.Exists(targetPath))
            {
                AppDialog.Warn(this, "目标已存在：\n" + targetPath, "无法新建文档");
                return;
            }

            try
            {
                string stem = Path.GetFileNameWithoutExtension(targetPath);
                AtomicFile.WriteAllText(targetPath, "# " + stem + "\n\n", keepBackup: false);
                _expandedFolders.Add(folderPath);
                UpsertWorkspaceIndexFile(targetPath);
                ReloadFolderTree();
                await OpenFileAsync(targetPath, true);
                StatusRight.Text = "已新建文档：" + Path.GetFileName(targetPath);
            }
            catch (Exception ex)
            {
                Log.Error("新建 Markdown 文档失败：" + targetPath, ex);
                AppDialog.Error(this, "新建文档失败：" + ex.Message, "出错了");
            }
        }

        private void CreateNewSubFolder(string folderPath)
        {
            List<string> roots = EffectiveFolderRoots();
            if (!RecycleBin.EnsureWithinRoot(folderPath, roots, allowRootItself: true, out string rootErr))
            {
                AppDialog.Warn(this, rootErr, "无法新建文件夹");
                return;
            }

            string raw = AppDialog.Prompt(
                this,
                "新建子文件夹",
                "输入文件夹名称：",
                initialValue: "新建文件夹",
                selectStemOnly: false,
                confirmText: "创建");
            if (raw == null) return;

            if (!RecycleBin.TryCombineSafeChild(folderPath, raw, roots, out string targetDir, out string err))
            {
                AppDialog.Warn(this, err, "文件夹名不合法");
                return;
            }

            if (Directory.Exists(targetDir) || File.Exists(targetDir))
            {
                AppDialog.Warn(this, "目标已存在：\n" + targetDir, "无法新建文件夹");
                return;
            }

            try
            {
                Directory.CreateDirectory(targetDir);
                _expandedFolders.Add(folderPath);
                _expandedFolders.Add(targetDir);
                ReloadFolderTree();
                StatusRight.Text = "已新建文件夹：" + Path.GetFileName(targetDir);
            }
            catch (Exception ex)
            {
                Log.Error("新建子文件夹失败：" + targetDir, ex);
                AppDialog.Error(this, "新建文件夹失败：" + ex.Message, "出错了");
            }
        }

        private async Task RenameNodeAsync(FileNode node)
        {
            if (node == null || string.IsNullOrEmpty(node.Path) || node.IsRoot) return;
            List<string> roots = EffectiveFolderRoots();
            if (!RecycleBin.EnsureWithinRoot(node.Path, roots, allowRootItself: false, out string rootErr))
            {
                AppDialog.Warn(this, rootErr, "无法重命名");
                return;
            }

            // 如果重命名的是当前正在编辑且有未保存改动的文档，先提示保存
            bool affectsCurrent = !string.IsNullOrEmpty(_currentPath) &&
                (NoteStore.SamePath(_currentPath, node.Path)
                 || (node.IsFolder && IsPathUnderDirectory(_currentPath, node.Path)));
            if (affectsCurrent && _editDirty)
            {
                if (!await ConfirmDiscardChangesAsync()) return;
            }

            string parentDir = Path.GetDirectoryName(node.Path);
            string currentName = Path.GetFileName(node.Path);
            string raw = AppDialog.Prompt(
                this,
                node.IsFolder ? "重命名文件夹" : "重命名文件",
                "输入新名称：",
                initialValue: currentName,
                selectStemOnly: !node.IsFolder,
                confirmText: "重命名");
            if (raw == null) return;

            string trimmed = raw.Trim();
            if (trimmed.Length == 0 || string.Equals(trimmed, currentName, StringComparison.Ordinal)) return;

            if (!RecycleBin.TryCombineSafeChild(parentDir, trimmed, roots, out string newPath, out string err))
            {
                AppDialog.Warn(this, err, "名称不合法");
                return;
            }

            bool caseOnlyRename = string.Equals(node.Path, newPath, StringComparison.OrdinalIgnoreCase);
            if (!caseOnlyRename && (File.Exists(newPath) || Directory.Exists(newPath)))
            {
                AppDialog.Warn(this, "同名目标已存在：\n" + newPath, "无法重命名");
                return;
            }

            try
            {
                string oldPath = node.Path;
                if (affectsCurrent) StopWatching();

                if (node.IsFolder)
                {
                    if (caseOnlyRename)
                    {
                        string tmp = oldPath + ".__mdv_case_" + Guid.NewGuid().ToString("N");
                        Directory.Move(oldPath, tmp);
                        Directory.Move(tmp, newPath);
                    }
                    else
                    {
                        Directory.Move(oldPath, newPath);
                    }
                }
                else
                {
                    if (caseOnlyRename)
                    {
                        string tmp = oldPath + ".__mdv_case_" + Guid.NewGuid().ToString("N");
                        File.Move(oldPath, tmp);
                        File.Move(tmp, newPath);
                    }
                    else
                    {
                        File.Move(oldPath, newPath);
                    }
                }

                SyncAfterPathRenamed(oldPath, newPath, node.IsFolder);
                ReloadFolderTree();
                StatusRight.Text = "已重命名为：" + Path.GetFileName(newPath);
            }
            catch (Exception ex)
            {
                Log.Error("重命名失败：" + node.Path, ex);
                AppDialog.Error(this, "重命名失败：" + ex.Message, "出错了");
                if (affectsCurrent) StartWatching();
            }
        }

        private async Task DeleteNodeToRecycleBinAsync(FileNode node)
        {
            if (node == null || string.IsNullOrEmpty(node.Path) || node.IsRoot) return;
            List<string> roots = EffectiveFolderRoots();
            if (!RecycleBin.EnsureWithinRoot(node.Path, roots, allowRootItself: false, out string rootErr))
            {
                AppDialog.Warn(this, rootErr, "无法删除");
                return;
            }

            string targetLabel = node.IsFolder ? "文件夹" : "文件";
            string assetsDirToRecycle = null;
            if (!node.IsFolder && IsMarkdown(node.Path) && AttachmentLifecycle.CanRecycleEntireAssetsDir(node.Path))
                assetsDirToRecycle = AttachmentLifecycle.ManagedAssetsDirFor(node.Path);

            string extraAssetsHint = !string.IsNullOrEmpty(assetsDirToRecycle)
                ? "\n\n关联附件目录「" + Path.GetFileName(assetsDirToRecycle) + "」未被其他文档引用，也将一并移入回收站。"
                : string.Empty;

            bool ok = AppDialog.Confirm(
                this,
                string.Format("确定将{0}「{1}」移入 Windows 回收站吗？\n\n{2}{3}\n\n（可在回收站中随时恢复）",
                    targetLabel, node.Name, node.Path, extraAssetsHint),
                "移入回收站",
                confirmText: "移入回收站",
                cancelText: "取消",
                icon: AppDialogIcon.Warning,
                isDanger: true);
            if (!ok) return;

            string oldPath = node.Path;
            bool affectsCurrent = !string.IsNullOrEmpty(_currentPath) &&
                (NoteStore.SamePath(_currentPath, oldPath)
                 || (node.IsFolder && IsPathUnderDirectory(_currentPath, oldPath)));

            if (affectsCurrent) StopWatching();

            if (!RecycleBin.MoveToRecycleBin(oldPath, out string err))
            {
                AppDialog.Error(this, err ?? "移入回收站失败。", "删除失败");
                if (affectsCurrent) StartWatching();
                return;
            }

            if (!string.IsNullOrEmpty(assetsDirToRecycle) && Directory.Exists(assetsDirToRecycle))
            {
                if (!RecycleBin.MoveToRecycleBin(assetsDirToRecycle, out string assetErr))
                    Log.Error("联动回收附件目录失败：" + assetsDirToRecycle + " · " + assetErr, null);
            }

            RemoveWorkspaceIndexFile(oldPath);
            DocumentCache.Invalidate(oldPath);
            WikiLinks.InvalidateCache(oldPath);
            RemoveRecentSilently(oldPath);

            // 关闭受影响的已打开标签
            var toClose = new List<string>();
            foreach (var tab in _tabs)
            {
                if (NoteStore.SamePath(tab.Path, oldPath)
                    || (node.IsFolder && IsPathUnderDirectory(tab.Path, oldPath)))
                {
                    toClose.Add(tab.Path);
                }
            }

            foreach (string tabPath in toClose)
            {
                if (!NoteStore.SamePath(tabPath, _currentPath))
                    _tabs.RemoveAll(t => NoteStore.SamePath(t.Path, tabPath));
            }
            PersistTabs();

            if (affectsCurrent)
            {
                _editDirty = false;
                if (!string.IsNullOrEmpty(_currentPath) && FindTab(_currentPath) != null)
                {
                    await CloseTabAsync(_currentPath);
                }
                else
                {
                    ShowWelcome();
                    RefreshTabBar();
                }
            }
            else
            {
                RefreshTabBar();
            }

            ReloadFolderTree();
            StatusRight.Text = "已移入回收站：" + node.Name;
        }

        private void SyncAfterPathRenamed(string oldPath, string newPath, bool isFolder)
        {
            Func<string, string> remap = p => RemapPath(p, oldPath, newPath, isFolder);

            foreach (var tab in _tabs)
            {
                string mapped = remap(tab.Path);
                if (!string.Equals(mapped, tab.Path, StringComparison.Ordinal))
                {
                    tab.Path = mapped;
                    tab.Title = Path.GetFileNameWithoutExtension(mapped);
                }
            }

            for (int i = 0; i < _history.Count; i++)
                _history[i] = remap(_history[i]);

            if (App.Settings.RecentEntries != null)
            {
                foreach (var entry in App.Settings.RecentEntries)
                    if (entry != null && !string.IsNullOrEmpty(entry.Path))
                        entry.Path = remap(entry.Path);
            }

            if (!string.IsNullOrEmpty(_currentPath))
            {
                string mappedCurrent = remap(_currentPath);
                if (!string.Equals(mappedCurrent, _currentPath, StringComparison.Ordinal))
                {
                    DocumentCache.Invalidate(_currentPath);
                    WikiLinks.InvalidateCache(_currentPath);
                    _currentPath = mappedCurrent;
                    App.Settings.LastDocument = mappedCurrent;
                    UpdateWindowTitle();
                    UpdateStatus();
                    UpdateBreadcrumb();
                    StartWatching();
                }
            }

            if (isFolder)
            {
                _expandedFolders.Remove(oldPath);
                _expandedFolders.Add(newPath);
                ScheduleWorkspaceIndexRefresh();
            }
            else
            {
                RemoveWorkspaceIndexFile(oldPath);
                UpsertWorkspaceIndexFile(newPath);
            }

            PersistTabs();
            RefreshTabBar();
            RefreshWelcomeRecent();
        }

        private static string RemapPath(string candidate, string oldPath, string newPath, bool isFolder)
        {
            if (string.IsNullOrEmpty(candidate)) return candidate;
            if (NoteStore.SamePath(candidate, oldPath)) return newPath;
            if (isFolder && IsPathUnderDirectory(candidate, oldPath))
            {
                string oldPrefix = oldPath.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                string suffix = candidate.Substring(oldPrefix.Length);
                return Path.Combine(newPath, suffix);
            }
            return candidate;
        }

        private static bool IsPathUnderDirectory(string path, string dir)
        {
            if (string.IsNullOrEmpty(path) || string.IsNullOrEmpty(dir)) return false;
            string prefix = dir.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
            return path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }

        private string RelativeToLibrary(string path)
        {
            string root = FolderRootForPath(path);
            if (!string.IsNullOrEmpty(root) && IsPathUnderDirectory(path, root))
                return Path.GetRelativePath(root, path).Replace('\\', '/');
            return Path.GetFileName(path);
        }

        private string BuildWikiLinkForPath(string path)
        {
            string rel = RelativeToLibrary(path);
            string ext = Path.GetExtension(rel);
            if (!string.IsNullOrEmpty(ext))
                rel = rel.Substring(0, rel.Length - ext.Length);
            return "[[" + rel + "]]";
        }

        private void CopyTextWithStatus(string text, string status)
        {
            if (string.IsNullOrEmpty(text)) return;
            try
            {
                Clipboard.SetText(text);
                StatusRight.Text = status;
            }
            catch (Exception ex)
            {
                Log.Error("写入剪贴板失败", ex);
            }
        }

        private void OpenPathInExternalEditor(string filePath)
        {
            if (string.IsNullOrEmpty(filePath) || !File.Exists(filePath)) return;
            string editor = App.Settings.ExternalEditor;
            if (string.IsNullOrWhiteSpace(editor)) editor = FindEditor();
            if (string.IsNullOrWhiteSpace(editor))
            {
                OpenExternal(filePath);
                return;
            }
            try
            {
                var info = new ProcessStartInfo(editor) { UseShellExecute = true };
                info.ArgumentList.Add(filePath);
                Process.Start(info);
                StatusRight.Text = "已用 " + Path.GetFileNameWithoutExtension(editor) + " 打开";
            }
            catch (Exception ex)
            {
                Log.Error("在外部编辑器中打开失败：" + filePath, ex);
                AppDialog.Error(this, "打不开编辑器：" + ex.Message, "出错了");
            }
        }

        /// <summary>面包屑点击父目录：展开侧栏、切到「文件」页签并展开定位到该目录。</summary>
        private void RevealDirectoryInFileTree(string dirPath)
        {
            if (string.IsNullOrWhiteSpace(dirPath) || !Directory.Exists(dirPath)) return;

            if (TocToggle != null && TocToggle.IsChecked != true)
            {
                TocToggle.IsChecked = true;
                UpdateChrome();
            }

            List<string> roots = EffectiveFolderRoots();
            bool inLibrary = false;
            foreach (string r in roots)
            {
                if (NoteStore.SamePath(r, dirPath) || IsPathUnderDirectory(dirPath, r))
                {
                    inLibrary = true;
                    // 展开从根目录到目标目录的整条路径
                    string cur = dirPath;
                    while (!string.IsNullOrEmpty(cur))
                    {
                        _expandedFolders.Add(cur);
                        if (NoteStore.SamePath(cur, r)) break;
                        cur = Path.GetDirectoryName(cur);
                    }
                    break;
                }
            }

            if (!inLibrary)
            {
                OpenExternal(dirPath);
                return;
            }

            SwitchSidebarTab("files");
            ReloadFolderTree();
        }
    }
}
