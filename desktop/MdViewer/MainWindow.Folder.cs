using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.ComponentModel;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Threading;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>文件树的一个节点。子项懒加载：展开才去读目录，大文件夹不会一打开就卡住。</summary>
    public sealed class FileNode : INotifyPropertyChanged
    {
        public string Name { get; set; }
        public string Path { get; set; }
        public bool IsFolder { get; set; }

        /// <summary>是否书库根节点（只有根节点显示行尾移除按钮）。</summary>
        public bool IsRoot { get; set; }

        public System.Windows.Visibility RootDeleteVisibility
        {
            get { return IsRoot ? System.Windows.Visibility.Visible : System.Windows.Visibility.Collapsed; }
        }

        /// <summary>Segoe MDL2 图标码位：文件夹 / 文档。</summary>
        public string Glyph
        {
            get { return IsFolder ? "\uE8B7" : "\uE8A5"; }
        }

        public ObservableCollection<FileNode> Children { get; private set; }

        private bool _isExpanded;

        public bool IsExpanded
        {
            get { return _isExpanded; }
            set
            {
                if (_isExpanded == value) return;
                _isExpanded = value;
                Raise("IsExpanded");
            }
        }

        /// <summary>子项是否已经读过了（空文件夹也算读过）。</summary>
        public bool Loaded { get; set; }

        public FileNode()
        {
            Children = new ObservableCollection<FileNode>();
        }

        public event PropertyChangedEventHandler PropertyChanged;

        private void Raise(string name)
        {
            var handler = PropertyChanged;
            if (handler != null) handler(this, new PropertyChangedEventArgs(name));
        }
    }

    /// <summary>文件夹全文检索的一条命中结果。</summary>
    public sealed class FolderSearchResult
    {
        public string Path { get; set; }
        public string FileName { get; set; }
        public string Snippet { get; set; }
    }

    /// <summary>
    /// 左侧「文件」页签：把一个文件夹当书库浏览。
    ///
    /// 只列 .md / .epub / .txt 和子目录 —— 把整个目录的 png、bin、obj 都列出来没有意义，
    /// 只会让人找不到要读的那篇。目录变化用 FileSystemWatcher 跟着刷（带防抖）。
    /// </summary>
    public partial class MainWindow
    {
        private static readonly string[] BrowsableExtensions =
        {
            ".md", ".markdown", ".mdown", ".txt", ".epub"
        };

        private readonly ObservableCollection<FileNode> _folderRoots = new ObservableCollection<FileNode>();
        private readonly List<FileSystemWatcher> _folderWatchers = new List<FileSystemWatcher>();
        private readonly WorkspaceIndex _workspaceIndex = CreateWorkspaceIndex();
        private readonly object _indexQueueLock = new object();
        private readonly HashSet<string> _pendingIndexUpserts = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> _pendingIndexRemovals = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private DispatcherTimer _folderRefreshTimer;
        private DispatcherTimer _indexDeltaTimer;
        private DispatcherTimer _folderSearchTimer;
        private CancellationTokenSource _folderSearchCts;
        private CancellationTokenSource _workspaceIndexCts;
        private bool _folderTreePending;
        private int _folderLoadSeq;

        private static WorkspaceIndex CreateWorkspaceIndex()
        {
            string overrideDir = Environment.GetEnvironmentVariable("MDVIEWER_DATA_DIR");
            string cachePath = !string.IsNullOrWhiteSpace(overrideDir)
                ? Path.Combine(App.DataDir, "index", "workspace-index-v1.json")
                : WorkspaceIndex.DefaultCachePath();
            return new WorkspaceIndex(cachePath);
        }

        /// <summary>当前树里展开着的目录，刷新后按这个恢复（不然每次改文件树都塌回去）。</summary>
        private readonly HashSet<string> _expandedFolders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        private void InitFolderPanel()
        {
            _folderRefreshTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(900) };
            _folderRefreshTimer.Tick += (s, e) =>
            {
                _folderRefreshTimer.Stop();
                ReloadFolderTree();
            };

            _indexDeltaTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(450) };
            _indexDeltaTimer.Tick += (s, e) =>
            {
                _indexDeltaTimer.Stop();
                FlushWorkspaceIndexDelta();
            };

            // 文件树面板本身按需从 FolderPanelTemplate 实例化（见 EnsureFolderPanel）。
            if (FolderPanel != null) UpdateFolderHint();
        }

        private void ScheduleWorkspaceIndexRefresh()
        {
            List<string> roots = EffectiveFolderRoots().Where(Directory.Exists).ToList();
            if (_workspaceIndexCts != null)
            {
                try { _workspaceIndexCts.Cancel(); } catch (Exception) { }
                try { _workspaceIndexCts.Dispose(); } catch (Exception) { }
                _workspaceIndexCts = null;
            }

            if (roots.Count == 0)
            {
                _ = _workspaceIndex.BuildOrRefreshAsync(Array.Empty<string>());
                return;
            }

            var cts = new CancellationTokenSource();
            _workspaceIndexCts = cts;
            _ = Task.Run(async () =>
            {
                try
                {
                    await _workspaceIndex.BuildOrRefreshAsync(roots, cts.Token).ConfigureAwait(false);
                    _ = Dispatcher.BeginInvoke(new Action(() =>
                    {
                        if (PalettePopup != null && PalettePopup.IsOpen && PaletteInput != null)
                        {
                            string q = PaletteInput.Text ?? string.Empty;
                            if (!q.StartsWith(">", StringComparison.Ordinal) && !q.StartsWith("@", StringComparison.Ordinal))
                                RefreshPaletteItems(q);
                        }
                    }));
                }
                catch (OperationCanceledException) { }
                catch (Exception ex) { Log.Error("构建书库增量索引失败", ex); }
            }, cts.Token);
        }

        private void UpsertWorkspaceIndexFile(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            string root = FolderRootForPath(path);
            _ = Task.Run(() =>
            {
                try
                {
                    _workspaceIndex.UpsertFile(path, root);
                    _workspaceIndex.SaveCache();
                }
                catch (Exception ex) { Log.Error("单文件增量更新索引失败：" + path, ex); }
            });
        }

        private void RemoveWorkspaceIndexFile(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            _ = Task.Run(() =>
            {
                try
                {
                    _workspaceIndex.RemoveFile(path);
                    _workspaceIndex.SaveCache();
                }
                catch (Exception ex) { Log.Error("单文件移除索引失败：" + path, ex); }
            });
        }

        private void QueueWorkspaceIndexDelta(string path, bool isDelete)
        {
            if (string.IsNullOrWhiteSpace(path)) return;
            lock (_indexQueueLock)
            {
                if (isDelete)
                {
                    _pendingIndexUpserts.Remove(path);
                    _pendingIndexRemovals.Add(path);
                }
                else
                {
                    _pendingIndexRemovals.Remove(path);
                    _pendingIndexUpserts.Add(path);
                }
            }
            Dispatcher.BeginInvoke(new Action(() =>
            {
                if (_indexDeltaTimer == null) return;
                _indexDeltaTimer.Stop();
                _indexDeltaTimer.Start();
            }));
        }

        private void FlushWorkspaceIndexDelta()
        {
            List<string> upserts;
            List<string> removals;
            lock (_indexQueueLock)
            {
                upserts = new List<string>(_pendingIndexUpserts);
                removals = new List<string>(_pendingIndexRemovals);
                _pendingIndexUpserts.Clear();
                _pendingIndexRemovals.Clear();
            }
            if (upserts.Count == 0 && removals.Count == 0) return;

            _ = Task.Run(() =>
            {
                try
                {
                    foreach (string p in removals) _workspaceIndex.RemoveFile(p);
                    foreach (string p in upserts) _workspaceIndex.UpsertFile(p, FolderRootForPath(p));
                    _workspaceIndex.SaveCache();
                }
                catch (Exception ex) { Log.Error("增量同步书库索引失败", ex); }
            });
        }

        /// <summary>当前生效的书库文件夹列表（兼容只有旧 FolderRoot 字段的配置）。</summary>
        private static List<string> EffectiveFolderRoots()
        {
            var roots = new List<string>();
            AppSettings settings = App.Settings;
            if (settings == null) return roots;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (settings.FolderRoots != null)
            {
                foreach (string root in settings.FolderRoots)
                {
                    string normalized = NormalizeFolderRootPath(root);
                    if (normalized != null && seen.Add(normalized)) roots.Add(normalized);
                }
            }
            if (roots.Count == 0)
            {
                string legacy = NormalizeFolderRootPath(settings.FolderRoot);
                if (legacy != null && seen.Add(legacy)) roots.Add(legacy);
            }
            return roots;
        }

        private static string NormalizeFolderRootPath(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string value = raw.Trim().Trim('"');
            if (value.Length == 0) return null;
            try { value = Path.GetFullPath(value); }
            catch (Exception) { }
            if (value.Length > 3) value = value.TrimEnd('\\', '/');
            return value.Length == 0 ? null : value;
        }

        private static string FolderRootName(string root)
        {
            if (string.IsNullOrWhiteSpace(root)) return "文件";
            string trimmed = root.TrimEnd('\\', '/');
            string name = Path.GetFileName(trimmed);
            if (!string.IsNullOrWhiteSpace(name)) return name;
            return root;
        }

        private static void SaveFolderRoots(List<string> roots)
        {
            var cleaned = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string raw in roots)
            {
                string normalized = NormalizeFolderRootPath(raw);
                if (normalized != null && seen.Add(normalized)) cleaned.Add(normalized);
            }
            if (App.Settings == null) return;
            App.Settings.FolderRoots = cleaned;
            App.Settings.FolderRoot = cleaned.Count > 0 ? cleaned[0] : string.Empty;
            App.SaveSettings();
        }

        /// <summary>包含指定文档的书库根目录；不在任何书库里时回退到第一个存在的书库。</summary>
        private static string FolderRootForPath(string path)
        {
            List<string> roots = EffectiveFolderRoots();
            string best = null;
            if (!string.IsNullOrEmpty(path))
            {
                foreach (string root in roots)
                {
                    string prefix = root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                    if (path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)
                        && (best == null || root.Length > best.Length))
                    {
                        best = root;
                    }
                }
            }
            if (best != null) return best;
            foreach (string root in roots)
            {
                if (Directory.Exists(root)) return root;
            }
            return null;
        }

        private void UpdateFolderHint()
        {
            List<string> roots = EffectiveFolderRoots();
            bool hasRoot = roots.Count > 0;

            if (FolderEmptyHint != null)
                FolderEmptyHint.Visibility = hasRoot ? Visibility.Collapsed : Visibility.Visible;
            // 未添加书库时隐藏顶部「搜索 / 添加 / 刷新 / 清空」工具行，避免与下方主按钮重复入口。
            if (FolderToolbar != null)
                FolderToolbar.Visibility = hasRoot ? Visibility.Visible : Visibility.Collapsed;
            if (FolderModeBar != null)
                FolderModeBar.Visibility = hasRoot ? Visibility.Visible : Visibility.Collapsed;

            if (PickFolderButton != null)
                PickFolderButton.ToolTip = hasRoot
                    ? "添加书库文件夹（可多选）"
                    : "添加文件夹作为书库";

            if (TabFiles != null && TabFiles.IsChecked == true)
                UpdateSidebarContextLabel("files");
        }

        /// <summary>添加一个或多个书库文件夹（重复的自动忽略）。</summary>
        private void AddFolderRoots(IEnumerable<string> folders)
        {
            if (folders == null) return;
            List<string> roots = EffectiveFolderRoots();
            var seen = new HashSet<string>(roots, StringComparer.OrdinalIgnoreCase);
            int added = 0;
            foreach (string raw in folders)
            {
                string normalized = NormalizeFolderRootPath(raw);
                if (normalized == null || !seen.Add(normalized)) continue;
                roots.Add(normalized);
                added++;
            }
            if (added == 0)
            {
                StatusRight.Text = "所选文件夹已在书库列表中";
                return;
            }
            SaveFolderRoots(roots);
            ScheduleWorkspaceIndexRefresh();
            SyncFolderWatchers();
            _folderTreePending = FileTree == null;
            if (FileTree != null) ReloadFolderTree();
            SwitchSidebarTab("files");
            UpdateBreadcrumb();
            StatusRight.Text = added == 1
                ? "已添加书库文件夹：" + FolderRootName(roots[roots.Count - 1])
                : "已添加 " + added + " 个书库文件夹";
        }

        private void RemoveFolderRoot_Click(object sender, RoutedEventArgs e)
        {
            var node = (sender as FrameworkElement)?.DataContext as FileNode;
            if (node == null || !node.IsRoot || string.IsNullOrEmpty(node.Path)) return;
            e.Handled = true;
            List<string> roots = EffectiveFolderRoots();
            int removed = roots.RemoveAll(r => string.Equals(r, node.Path, StringComparison.OrdinalIgnoreCase));
            if (removed == 0) return;
            SaveFolderRoots(roots);
            ScheduleWorkspaceIndexRefresh();
            SyncFolderWatchers();
            if (roots.Count == 0 && FolderSearchBox != null) FolderSearchBox.Text = string.Empty;
            ReloadFolderTree();
            UpdateFolderHint();
            UpdateBreadcrumb();
            StatusRight.Text = "已移除书库文件夹：" + node.Name;
        }

        private void ClearFolders_Click(object sender, RoutedEventArgs e)
        {
            if (EffectiveFolderRoots().Count == 0) return;
            SaveFolderRoots(new List<string>());
            ScheduleWorkspaceIndexRefresh();
            SyncFolderWatchers();
            if (FolderSearchBox != null) FolderSearchBox.Text = string.Empty;
            ReloadFolderTree();
            UpdateFolderHint();
            UpdateBreadcrumb();
            StatusRight.Text = "已清空书库文件夹";
        }

        /// <summary>文件页签标题：有书库就是文件夹名（多个则显示数量），否则"文件"。</summary>
        private static string FolderTitleText()
        {
            List<string> roots = EffectiveFolderRoots();
            if (roots.Count == 0) return "文件";
            if (roots.Count == 1) return FolderRootName(roots[0]);
            return roots.Count + " 个书库";
        }

        /// <summary>添加书库文件夹（支持一次多选）。.NET 10 的 WPF 自带 OpenFolderDialog，不用 WinForms 兜底。</summary>
        private void PickFolder()
        {
            var dialog = new Microsoft.Win32.OpenFolderDialog
            {
                Title = "添加书库文件夹（可多选）",
                Multiselect = true
            };

            List<string> current = EffectiveFolderRoots();
            foreach (string root in current)
            {
                if (Directory.Exists(root)) { dialog.InitialDirectory = root; break; }
            }

            if (dialog.ShowDialog(this) != true) return;

            var picked = new List<string>();
            if (dialog.FolderNames != null) picked.AddRange(dialog.FolderNames);
            if (picked.Count == 0 && !string.IsNullOrWhiteSpace(dialog.FolderName)) picked.Add(dialog.FolderName);
            AddFolderRoots(picked);
        }

        /// <summary>
        /// 启动时延迟加载文件树：如果用户停留在「文件」页签，放后台线程扫描不卡主线程；
        /// 否则仅打标记，等切到「文件」页签时再按需加载。
        /// </summary>
        private void ScheduleInitialFolderLoad()
        {
            if (EffectiveFolderRoots().Count == 0) return;
            ScheduleWorkspaceIndexRefresh();
            StartFolderWatcher(EffectiveFolderRoots().Where(Directory.Exists));
            if (string.Equals(App.Settings.SidebarTab, "files", StringComparison.OrdinalIgnoreCase))
            {
                _folderTreePending = false;
                _ = ReloadFolderTreeAsync();
            }
            else
            {
                _folderTreePending = true;
            }
        }

        /// <summary>切到「文件」侧栏页签时确保书库树已加载。</summary>
        private void EnsureFolderTreeLoaded()
        {
            if (!_folderTreePending) return;
            _folderTreePending = false;
            _ = ReloadFolderTreeAsync();
        }

        /// <summary>重建整棵树，尽量恢复展开状态（目录扫描放后台线程，不阻塞界面）。</summary>
        private void ReloadFolderTree()
        {
            _folderTreePending = false;
            if (FileTree == null)
            {
                _folderTreePending = true;
                UpdateFolderHint();
                return;
            }
            _ = ReloadFolderTreeAsync();
        }

        private async Task ReloadFolderTreeAsync()
        {
            if (FileTree == null) return;

            int seq = ++_folderLoadSeq;
            CaptureExpanded(_folderRoots);
            List<string> roots = EffectiveFolderRoots();
            string rootsKey = string.Join("\n", roots);
            string currentDoc = _currentPath;
            var expandedSnapshot = new HashSet<string>(_expandedFolders, StringComparer.OrdinalIgnoreCase);

            UpdateFolderHint();

            if (roots.Count == 0)
            {
                _folderRoots.Clear();
                StopFolderWatcher();
                UpdateFolderHint();
                return;
            }

            List<FileNode> built = null;
            try
            {
                built = await Task.Run(() =>
                {
                    var list = new List<FileNode>(roots.Count);
                    foreach (string root in roots)
                    {
                        var node = new FileNode
                        {
                            Name = FolderRootName(root),
                            Path = root,
                            IsFolder = true,
                            IsRoot = true,
                            IsExpanded = true
                        };
                        if (Directory.Exists(root))
                        {
                            LoadChildrenStatic(node);
                            RestoreExpandedStatic(new[] { node }, expandedSnapshot);
                            ExpandToDocumentStatic(node, root, currentDoc);
                        }
                        list.Add(node);
                    }
                    return list;
                });
            }
            catch (Exception ex)
            {
                if (seq == _folderLoadSeq)
                {
                    Log.Error("读取书库文件夹失败", ex);
                    StatusRight.Text = "读文件夹失败：" + ex.Message;
                }
                return;
            }

            if (seq != _folderLoadSeq) return;
            if (!string.Equals(rootsKey, string.Join("\n", EffectiveFolderRoots()), StringComparison.Ordinal)) return;

            UpdateFolderHint();
            _folderRoots.Clear();
            if (built != null)
            {
                foreach (FileNode node in built) _folderRoots.Add(node);
            }
            StartFolderWatcher(roots.Where(Directory.Exists));
        }

        private static void LoadChildrenStatic(FileNode parent)
        {
            if (parent == null || !parent.IsFolder || parent.Loaded) return;

            parent.Loaded = true;
            parent.Children.Clear();

            try
            {
                var dir = new DirectoryInfo(parent.Path);
                var folders = new List<FileNode>();
                var files = new List<FileNode>();

                foreach (DirectoryInfo sub in dir.EnumerateDirectories())
                {
                    if ((sub.Attributes & FileAttributes.Hidden) != 0) continue;
                    if (string.Equals(sub.Name, "node_modules", StringComparison.OrdinalIgnoreCase)) continue;
                    folders.Add(new FileNode { Name = sub.Name, Path = sub.FullName, IsFolder = true });
                }

                foreach (FileInfo file in dir.EnumerateFiles())
                {
                    string ext = file.Extension.ToLowerInvariant();
                    if (Array.IndexOf(BrowsableExtensions, ext) < 0) continue;
                    files.Add(new FileNode { Name = file.Name, Path = file.FullName, IsFolder = false });
                }

                folders.Sort((a, b) => string.Compare(a.Name, b.Name, StringComparison.CurrentCultureIgnoreCase));
                files.Sort((a, b) => string.Compare(a.Name, b.Name, StringComparison.CurrentCultureIgnoreCase));

                foreach (var item in folders) parent.Children.Add(item);
                foreach (var item in files) parent.Children.Add(item);

                foreach (var item in folders)
                {
                    if (HasBrowsableContent(item.Path)) item.Children.Add(new FileNode());
                }
            }
            catch (Exception ex)
            {
                Log.Error("读取目录失败：" + parent.Path, ex);
            }
        }

        private static void LoadChildrenIntoStatic(FileNode node)
        {
            node.Loaded = false;
            LoadChildrenStatic(node);
        }

        private static void RestoreExpandedStatic(IEnumerable<FileNode> nodes, HashSet<string> expanded)
        {
            foreach (var node in nodes)
            {
                if (!node.IsFolder) continue;
                if (!expanded.Contains(node.Path)) continue;

                if (!node.Loaded) LoadChildrenIntoStatic(node);
                node.IsExpanded = true;
                RestoreExpandedStatic(node.Children, expanded);
            }
        }

        private static void ExpandToDocumentStatic(FileNode rootNode, string root, string currentPath)
        {
            if (string.IsNullOrEmpty(currentPath) || rootNode == null || string.IsNullOrEmpty(root)) return;

            string rootTrimmed = root.TrimEnd('\\', '/');
            string rootPrefix = rootTrimmed + Path.DirectorySeparatorChar;
            if (!currentPath.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase)) return;

            var chain = new List<string>();
            string dir = Path.GetDirectoryName(currentPath);
            while (!string.IsNullOrEmpty(dir)
                   && dir.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase)
                   && !string.Equals(dir.TrimEnd('\\', '/'), rootTrimmed, StringComparison.OrdinalIgnoreCase))
            {
                chain.Insert(0, dir);
                dir = Path.GetDirectoryName(dir);
            }

            FileNode current = rootNode;
            foreach (string folder in chain)
            {
                FileNode next = null;
                foreach (var child in current.Children)
                {
                    if (child.IsFolder && string.Equals(child.Path, folder, StringComparison.OrdinalIgnoreCase))
                    {
                        next = child;
                        break;
                    }
                }
                if (next == null) break;
                if (!next.Loaded) LoadChildrenIntoStatic(next);
                next.IsExpanded = true;
                current = next;
            }
        }


        private static bool HasBrowsableContent(string dir)
        {
            try
            {
                foreach (string sub in Directory.EnumerateDirectories(dir))
                {
                    var info = new DirectoryInfo(sub);
                    if ((info.Attributes & FileAttributes.Hidden) != 0) continue;
                    if (string.Equals(info.Name, "node_modules", StringComparison.OrdinalIgnoreCase)) continue;
                    return true;
                }
                foreach (string file in Directory.EnumerateFiles(dir))
                {
                    if (Array.IndexOf(BrowsableExtensions, System.IO.Path.GetExtension(file).ToLowerInvariant()) >= 0)
                        return true;
                }
            }
            catch (Exception)
            {
                // 没权限就当空的
            }
            return false;
        }

        private void FileTree_Expanded(object sender, RoutedEventArgs e)
        {
            var item = e.OriginalSource as TreeViewItem;
            if (item == null) return;
            var node = item.DataContext as FileNode;
            if (node == null || !node.IsFolder) return;

            _expandedFolders.Add(node.Path);

            if (node.Loaded) return;

            // 先清掉占位子项，再真读
            node.Loaded = true;
            node.Children.Clear();
            LoadChildrenIntoStatic(node);
        }

        private void CaptureExpanded(IEnumerable<FileNode> nodes)
        {
            foreach (var node in nodes)
            {
                if (!node.IsFolder) continue;
                if (node.IsExpanded) _expandedFolders.Add(node.Path);
                else _expandedFolders.Remove(node.Path);
                if (node.Loaded) CaptureExpanded(node.Children);
            }
        }


        private void FileTree_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            var item = e.OriginalSource as DependencyObject;
            while (item != null && !(item is TreeViewItem)) item = System.Windows.Media.VisualTreeHelper.GetParent(item);
            var treeItem = item as TreeViewItem;
            if (treeItem == null) return;

            var node = treeItem.DataContext as FileNode;
            if (node == null || node.IsFolder) return;

            e.Handled = true;
            OpenFile(node.Path, true);
        }

        private void FileTree_KeyDown(object sender, KeyEventArgs e)
        {
            var node = FileTree.SelectedItem as FileNode;
            if (node == null) return;

            if (e.Key == Key.Enter && !node.IsFolder)
            {
                e.Handled = true;
                OpenFile(node.Path, true);
            }
            else if (e.Key == Key.F2 && !node.IsRoot)
            {
                e.Handled = true;
                _ = RenameNodeAsync(node);
            }
            else if (e.Key == Key.Delete && !node.IsRoot)
            {
                e.Handled = true;
                _ = DeleteNodeToRecycleBinAsync(node);
            }
        }

        // ───────────────────────── 目录变化监听 ─────────────────────────

        /// <summary>
        /// 书库根目录变化后立刻同步目录监听句柄。
        /// 文件树面板是懒加载的：FileTree 还没实例化时 ReloadFolderTree 只会打标记，
        /// 不会走到 StartFolderWatcher，旧根目录的监听就会一直挂着不释放。
        /// </summary>
        private void SyncFolderWatchers()
        {
            StartFolderWatcher(EffectiveFolderRoots().Where(Directory.Exists));
        }

        private void StartFolderWatcher(IEnumerable<string> roots)
        {
            StopFolderWatcher();
            if (roots == null) return;
            foreach (string root in roots)
            {
                try
                {
                    var watcher = new FileSystemWatcher(root)
                    {
                        IncludeSubdirectories = true,
                        NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName |
                                       NotifyFilters.LastWrite | NotifyFilters.Size,
                        InternalBufferSize = 64 * 1024
                    };
                    watcher.Created += FolderChanged;
                    watcher.Deleted += FolderChanged;
                    watcher.Renamed += FolderRenamed;
                    watcher.Changed += FolderContentChanged;
                    watcher.Error += FolderWatcherError;
                    watcher.EnableRaisingEvents = true;
                    _folderWatchers.Add(watcher);
                }
                catch (Exception ex)
                {
                    Log.Error("监听文件夹失败：" + root, ex);
                }
            }
        }

        private void StopFolderWatcher()
        {
            if (_folderRefreshTimer != null) _folderRefreshTimer.Stop();
            if (_indexDeltaTimer != null) _indexDeltaTimer.Stop();
            foreach (FileSystemWatcher watcher in _folderWatchers)
            {
                try
                {
                    watcher.EnableRaisingEvents = false;
                    watcher.Created -= FolderChanged;
                    watcher.Deleted -= FolderChanged;
                    watcher.Renamed -= FolderRenamed;
                    watcher.Changed -= FolderContentChanged;
                    watcher.Error -= FolderWatcherError;
                    watcher.Dispose();
                }
                catch (Exception) { }
            }
            _folderWatchers.Clear();
        }

        /// <summary>监听出错（缓冲区溢出 / 目录被删）时重启，别让文件树悄悄停止刷新。</summary>
        private void FolderWatcherError(object sender, ErrorEventArgs e)
        {
            Log.Error("文件树监听出错", e.GetException());
            Dispatcher.BeginInvoke(new Action(() =>
            {
                List<string> roots = EffectiveFolderRoots().Where(Directory.Exists).ToList();
                if (roots.Count > 0) StartFolderWatcher(roots);
            }));
        }

        /// <summary>单文件改内容时只增量更新书库索引（防抖 450ms），不重建整棵 UI 文件树。</summary>
        private void FolderContentChanged(object sender, FileSystemEventArgs e)
        {
            string ext = Path.GetExtension(e.FullPath).ToLowerInvariant();
            if (Array.IndexOf(BrowsableExtensions, ext) < 0) return;
            QueueWorkspaceIndexDelta(e.FullPath, isDelete: false);
        }

        private void FolderRenamed(object sender, RenamedEventArgs e)
        {
            QueueWorkspaceIndexDelta(e.OldFullPath, isDelete: true);
            string newExt = Path.GetExtension(e.FullPath).ToLowerInvariant();
            if (Directory.Exists(e.FullPath))
                Dispatcher.BeginInvoke(new Action(ScheduleWorkspaceIndexRefresh));
            else if (Array.IndexOf(BrowsableExtensions, newExt) >= 0)
                QueueWorkspaceIndexDelta(e.FullPath, isDelete: false);

            FolderChanged(sender, e);
        }

        private void FolderChanged(object sender, FileSystemEventArgs e)
        {
            // 只关心「多了 / 少了」文档或目录，改内容不影响树形。
            // 目录被删除时 Directory.Exists 已经返回 false，且通常没有扩展名，也要放行刷新。
            string ext = Path.GetExtension(e.FullPath).ToLowerInvariant();
            bool isDir = Directory.Exists(e.FullPath)
                         || (e.ChangeType == WatcherChangeTypes.Deleted && string.IsNullOrEmpty(ext));
            bool isDoc = Array.IndexOf(BrowsableExtensions, ext) >= 0;
            bool relevant = e is RenamedEventArgs || isDir || isDoc;
            if (!relevant) return;

            if (!(e is RenamedEventArgs))
            {
                if (e.ChangeType == WatcherChangeTypes.Deleted)
                    QueueWorkspaceIndexDelta(e.FullPath, isDelete: true);
                else if (isDoc)
                    QueueWorkspaceIndexDelta(e.FullPath, isDelete: false);
                else if (isDir)
                    Dispatcher.BeginInvoke(new Action(ScheduleWorkspaceIndexRefresh));
            }

            Dispatcher.BeginInvoke(new Action(() =>
            {
                if (_folderRefreshTimer == null) return;
                // 一次批量操作会连发几十个事件，攒一下再刷
                _folderRefreshTimer.Stop();
                _folderRefreshTimer.Start();
            }));
        }

        // ───────────────────────── 本地文件夹全文检索 ─────────────────────────

        private void CancelFolderSearch()
        {
            if (_folderSearchTimer != null) _folderSearchTimer.Stop();
            if (_folderSearchCts != null)
            {
                try { _folderSearchCts.Cancel(); } catch (Exception) { }
                _folderSearchCts.Dispose();
                _folderSearchCts = null;
            }
        }

        private void FolderSearch_TextChanged(object sender, TextChangedEventArgs e)
        {
            string query = FolderSearchBox != null ? (FolderSearchBox.Text ?? string.Empty).Trim() : string.Empty;
            if (query.Length == 0)
            {
                CancelFolderSearch();
                if (FolderSearchList != null)
                {
                    FolderSearchList.ItemsSource = null;
                    FolderSearchList.Visibility = Visibility.Collapsed;
                }
                SwitchFolderViewMode(_folderViewMode);
                return;
            }

            if (_folderSearchTimer == null)
            {
                _folderSearchTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(260) };
                _folderSearchTimer.Tick += async (s, args) =>
                {
                    _folderSearchTimer.Stop();
                    await RunFolderSearchAsync();
                };
            }
            _folderSearchTimer.Stop();
            _folderSearchTimer.Start();
        }

        private void FolderSearch_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape)
            {
                FolderSearchBox.Text = string.Empty;
                e.Handled = true;
            }
            else if (e.Key == Key.Enter)
            {
                var first = FolderSearchList != null && FolderSearchList.Items.Count > 0
                    ? FolderSearchList.Items[0] as FolderSearchResult
                    : null;
                if (first != null && !string.IsNullOrEmpty(first.Path))
                {
                    _ = OpenFolderSearchResultAsync(first);
                    e.Handled = true;
                }
            }
            else if (e.Key == Key.Down && FolderSearchList != null && FolderSearchList.Items.Count > 0)
            {
                FolderSearchList.Focus();
                if (FolderSearchList.SelectedIndex < 0) FolderSearchList.SelectedIndex = 0;
                e.Handled = true;
            }
        }

        private void FolderSearchList_MouseDoubleClick(object sender, MouseButtonEventArgs e)
        {
            var hit = FolderSearchList.SelectedItem as FolderSearchResult;
            if (hit == null || string.IsNullOrEmpty(hit.Path)) return;
            e.Handled = true;
            _ = OpenFolderSearchResultAsync(hit);
        }

        private void FolderSearchList_KeyDown(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Enter)
            {
                var hit = FolderSearchList.SelectedItem as FolderSearchResult;
                if (hit != null && !string.IsNullOrEmpty(hit.Path))
                {
                    _ = OpenFolderSearchResultAsync(hit);
                    e.Handled = true;
                }
            }
            else if (e.Key == Key.Escape)
            {
                FolderSearchBox.Text = string.Empty;
                FolderSearchBox.Focus();
                e.Handled = true;
            }
        }

        /// <summary>打开文件夹检索命中文档后，自动唤起页内查找定位到首个命中词。</summary>
        private async Task OpenFolderSearchResultAsync(FolderSearchResult hit)
        {
            if (hit == null || string.IsNullOrEmpty(hit.Path)) return;
            string query = FolderSearchBox != null ? (FolderSearchBox.Text ?? string.Empty).Trim() : string.Empty;
            await OpenFileAsync(hit.Path, true);
            if (!string.IsNullOrEmpty(query) && _webReady)
            {
                await Task.Delay(260);
                if (EnsureFindBar())
                {
                    FindBar.Visibility = Visibility.Visible;
                    FindReplaceRow.Visibility = Visibility.Collapsed;
                    _suppressFind = true;
                    FindBox.Text = query;
                    _suppressFind = false;
                    StartFind();
                }
            }
        }

        private async Task RunFolderSearchAsync()
        {
            string query = FolderSearchBox != null ? (FolderSearchBox.Text ?? string.Empty).Trim() : string.Empty;
            List<string> roots = EffectiveFolderRoots().Where(Directory.Exists).ToList();
            if (query.Length == 0 || roots.Count == 0) return;

            CancelFolderSearch();
            var cts = new CancellationTokenSource();
            _folderSearchCts = cts;

            List<FolderSearchResult> results;
            try
            {
                results = await Task.Run(() =>
                {
                    if (_workspaceIndex.DocumentCount == 0)
                        _workspaceIndex.BuildOrRefresh(roots, cts.Token);
                    cts.Token.ThrowIfCancellationRequested();

                    List<WorkspaceSearchHit> hits = _workspaceIndex.Search(query, new WorkspaceSearchOptions
                    {
                        Limit = 200
                    });
                    var mapped = new List<FolderSearchResult>(hits.Count);
                    foreach (var hit in hits)
                    {
                        mapped.Add(new FolderSearchResult
                        {
                            Path = hit.Path,
                            FileName = hit.FileName,
                            Snippet = hit.Snippet
                        });
                    }
                    return mapped;
                }, cts.Token);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (Exception ex)
            {
                Log.Error("文件夹全文检索失败", ex);
                return;
            }

            if (cts.IsCancellationRequested) return;

            if (FileTree != null) FileTree.Visibility = Visibility.Collapsed;
            if (FolderTagsView != null) FolderTagsView.Visibility = Visibility.Collapsed;
            if (FolderTasksView != null) FolderTasksView.Visibility = Visibility.Collapsed;
            if (FolderSearchList != null)
            {
                FolderSearchList.ItemsSource = results;
                FolderSearchList.Visibility = Visibility.Visible;
                if (results.Count > 0) FolderSearchList.SelectedIndex = 0;
            }
            StatusRight.Text = results.Count == 0
                ? "书库里没有找到「" + query + "」"
                : string.Format("在书库里找到 {0} 篇匹配文档", results.Count);
        }
    }
}
