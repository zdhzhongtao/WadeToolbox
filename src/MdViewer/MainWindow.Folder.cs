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
        private FileSystemWatcher _folderWatcher;
        private DispatcherTimer _folderRefreshTimer;
        private DispatcherTimer _folderSearchTimer;
        private CancellationTokenSource _folderSearchCts;
        private bool _folderTreePending;
        private int _folderLoadSeq;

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

            if (FileTree != null)
            {
                FileTree.ItemsSource = _folderRoots;
                // TreeView 自己没有 Expanded 事件，得挂在 TreeViewItem 的路由事件上
                FileTree.AddHandler(TreeViewItem.ExpandedEvent,
                    new RoutedEventHandler(FileTree_Expanded));
            }
            UpdateFolderHint();
        }

        private void UpdateFolderHint()
        {
            if (FolderEmptyHint == null) return;

            bool hasRoot = !string.IsNullOrWhiteSpace(App.Settings.FolderRoot) && Directory.Exists(App.Settings.FolderRoot);
            FolderEmptyHint.Visibility = hasRoot ? Visibility.Collapsed : Visibility.Visible;

            if (PickFolderButton != null)
                PickFolderButton.ToolTip = hasRoot
                    ? "切换文件夹（当前：" + App.Settings.FolderRoot + "）"
                    : "选择文件夹作为书库";

            if (TabFiles != null && TabFiles.IsChecked == true)
                UpdateSidebarContextLabel("files");
        }

        /// <summary>文件页签标题：有书库就是文件夹名，否则"文件"。</summary>
        private static string FolderTitleText()
        {
            string root = App.Settings.FolderRoot;
            if (string.IsNullOrWhiteSpace(root)) return "文件";

            string name = Path.GetFileName(root.TrimEnd('\\', '/'));
            return string.IsNullOrWhiteSpace(name) ? root.TrimEnd('\\', '/') : name;
        }

        /// <summary>选一个文件夹当书库。.NET 10 的 WPF 自带 OpenFolderDialog，不用 WinForms 兜底。</summary>
        private void PickFolder()
        {
            var dialog = new Microsoft.Win32.OpenFolderDialog
            {
                Title = "选择一个文件夹",
                Multiselect = false
            };

            string current = App.Settings.FolderRoot;
            if (!string.IsNullOrWhiteSpace(current) && Directory.Exists(current))
                dialog.InitialDirectory = current;

            if (dialog.ShowDialog(this) != true) return;

            App.Settings.FolderRoot = dialog.FolderName;
            App.SaveSettings();
            ReloadFolderTree();
            SwitchSidebarTab("files");
        }

        /// <summary>
        /// 启动时延迟加载文件树：如果用户停留在「文件」页签，放后台线程扫描不卡主线程；
        /// 否则仅打标记，等切到「文件」页签时再按需加载。
        /// </summary>
        private void ScheduleInitialFolderLoad()
        {
            if (string.IsNullOrWhiteSpace(App.Settings.FolderRoot)) return;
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
            _ = ReloadFolderTreeAsync();
        }

        private async Task ReloadFolderTreeAsync()
        {
            if (FileTree == null) return;

            int seq = ++_folderLoadSeq;
            CaptureExpanded(_folderRoots);
            string root = App.Settings.FolderRoot;
            string rootTitle = FolderTitleText();
            string currentDoc = _currentPath;
            var expandedSnapshot = new HashSet<string>(_expandedFolders, StringComparer.OrdinalIgnoreCase);

            UpdateFolderHint();

            if (string.IsNullOrWhiteSpace(root))
            {
                _folderRoots.Clear();
                StopFolderWatcher();
                return;
            }

            FileNode built = null;
            bool exists = false;
            try
            {
                built = await Task.Run(() =>
                {
                    if (!Directory.Exists(root)) return null;
                    exists = true;
                    var node = new FileNode
                    {
                        Name = rootTitle,
                        Path = root,
                        IsFolder = true,
                        IsExpanded = true
                    };
                    LoadChildrenStatic(node);
                    RestoreExpandedStatic(new[] { node }, expandedSnapshot);
                    ExpandToDocumentStatic(node, root, currentDoc);
                    return node;
                });
            }
            catch (Exception ex)
            {
                if (seq == _folderLoadSeq)
                {
                    Log.Error("读取文件夹失败：" + root, ex);
                    StatusRight.Text = "读文件夹失败：" + ex.Message;
                }
                return;
            }

            if (seq != _folderLoadSeq) return;
            if (!string.Equals(root, App.Settings.FolderRoot, StringComparison.OrdinalIgnoreCase)) return;

            _folderRoots.Clear();
            if (!exists || built == null)
            {
                StopFolderWatcher();
                UpdateFolderHint();
                return;
            }

            _folderRoots.Add(built);
            StartFolderWatcher(root);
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
            if (e.Key != Key.Enter) return;
            var node = FileTree.SelectedItem as FileNode;
            if (node == null || node.IsFolder) return;
            e.Handled = true;
            OpenFile(node.Path, true);
        }

        // ───────────────────────── 目录变化监听 ─────────────────────────

        private void StartFolderWatcher(string root)
        {
            StopFolderWatcher();
            try
            {
                _folderWatcher = new FileSystemWatcher(root)
                {
                    IncludeSubdirectories = true,
                    NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName,
                    InternalBufferSize = 32 * 1024
                };
                _folderWatcher.Created += FolderChanged;
                _folderWatcher.Deleted += FolderChanged;
                _folderWatcher.Renamed += FolderChanged;
                _folderWatcher.Error += FolderWatcherError;
                _folderWatcher.EnableRaisingEvents = true;
            }
            catch (Exception ex)
            {
                Log.Error("监听文件夹失败：" + root, ex);
            }
        }

        private void StopFolderWatcher()
        {
            if (_folderRefreshTimer != null) _folderRefreshTimer.Stop();
            if (_folderWatcher == null) return;
            try
            {
                _folderWatcher.EnableRaisingEvents = false;
                _folderWatcher.Created -= FolderChanged;
                _folderWatcher.Deleted -= FolderChanged;
                _folderWatcher.Renamed -= FolderChanged;
                _folderWatcher.Error -= FolderWatcherError;
                _folderWatcher.Dispose();
            }
            catch (Exception) { }
            _folderWatcher = null;
        }

        /// <summary>监听出错（缓冲区溢出 / 目录被删）时重启，别让文件树悄悄停止刷新。</summary>
        private void FolderWatcherError(object sender, ErrorEventArgs e)
        {
            Log.Error("文件树监听出错", e.GetException());
            Dispatcher.BeginInvoke(new Action(() =>
            {
                string root = App.Settings.FolderRoot;
                if (!string.IsNullOrEmpty(root) && Directory.Exists(root)) StartFolderWatcher(root);
            }));
        }

        private void FolderChanged(object sender, FileSystemEventArgs e)
        {
            // 只关心「多了 / 少了」文档或目录，改内容不影响树形。
            // 目录被删除时 Directory.Exists 已经返回 false，且通常没有扩展名，也要放行刷新。
            string ext = Path.GetExtension(e.FullPath).ToLowerInvariant();
            bool relevant = e is RenamedEventArgs
                            || Directory.Exists(e.FullPath)
                            || (e.ChangeType == WatcherChangeTypes.Deleted && string.IsNullOrEmpty(ext))
                            || Array.IndexOf(BrowsableExtensions, ext) >= 0;
            if (!relevant) return;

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
                if (FileTree != null) FileTree.Visibility = Visibility.Visible;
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
                FindBar.Visibility = Visibility.Visible;
                FindReplaceRow.Visibility = Visibility.Collapsed;
                _suppressFind = true;
                FindBox.Text = query;
                _suppressFind = false;
                StartFind();
            }
        }

        private async Task RunFolderSearchAsync()
        {
            string query = FolderSearchBox != null ? (FolderSearchBox.Text ?? string.Empty).Trim() : string.Empty;
            string root = App.Settings.FolderRoot;
            if (query.Length == 0 || string.IsNullOrWhiteSpace(root) || !Directory.Exists(root)) return;

            CancelFolderSearch();
            var cts = new CancellationTokenSource();
            _folderSearchCts = cts;

            List<FolderSearchResult> results;
            try
            {
                results = await Task.Run(() => SearchFolderDocuments(root, query, cts.Token), cts.Token);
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
            if (FolderSearchList != null)
            {
                FolderSearchList.ItemsSource = results;
                FolderSearchList.Visibility = Visibility.Visible;
                if (results.Count > 0) FolderSearchList.SelectedIndex = 0;
            }
            StatusRight.Text = results.Count == 0
                ? "文件夹里没有找到「" + query + "」"
                : string.Format("在文件夹里找到 {0} 篇匹配文档", results.Count);
        }

        private static List<FolderSearchResult> SearchFolderDocuments(string root, string query, CancellationToken token)
        {
            const int maxResults = 60;
            const long maxFileBytes = 2 * 1024 * 1024;
            var results = new List<FolderSearchResult>();
            var stack = new Stack<string>();
            stack.Push(root);

            while (stack.Count > 0 && results.Count < maxResults)
            {
                token.ThrowIfCancellationRequested();
                string dir = stack.Pop();

                string[] subDirs;
                try { subDirs = Directory.GetDirectories(dir); }
                catch (Exception) { continue; }

                foreach (string sub in subDirs)
                {
                    try
                    {
                        var info = new DirectoryInfo(sub);
                        if ((info.Attributes & FileAttributes.Hidden) != 0) continue;
                        if (string.Equals(info.Name, "node_modules", StringComparison.OrdinalIgnoreCase)) continue;
                        if (info.Name.StartsWith(".", StringComparison.Ordinal)) continue;
                        stack.Push(sub);
                    }
                    catch (Exception) { }
                }

                string[] files;
                try { files = Directory.GetFiles(dir); }
                catch (Exception) { continue; }

                foreach (string file in files)
                {
                    token.ThrowIfCancellationRequested();
                    if (results.Count >= maxResults) break;

                    string ext = Path.GetExtension(file).ToLowerInvariant();
                    if (ext != ".md" && ext != ".markdown" && ext != ".mdown" && ext != ".txt") continue;

                    try
                    {
                        var fi = new FileInfo(file);
                        if (fi.Length > maxFileBytes) continue;

                        string fileName = fi.Name;
                        string content = TextLoader.ReadAllText(file);
                        int idx = content.IndexOf(query, StringComparison.OrdinalIgnoreCase);
                        bool nameHit = fileName.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0;
                        if (idx < 0 && !nameHit) continue;

                        string snippet;
                        if (idx >= 0)
                        {
                            int start = Math.Max(0, idx - 24);
                            int len = Math.Min(content.Length - start, query.Length + 64);
                            snippet = content.Substring(start, len)
                                .Replace('\r', ' ').Replace('\n', ' ').Trim();
                            if (start > 0) snippet = "…" + snippet;
                            if (start + len < content.Length) snippet += "…";
                        }
                        else
                        {
                            snippet = Path.GetRelativePath(root, file);
                        }

                        results.Add(new FolderSearchResult
                        {
                            Path = file,
                            FileName = fileName,
                            Snippet = snippet
                        });
                    }
                    catch (Exception) { }
                }
            }
            return results;
        }
    }
}
