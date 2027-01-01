using System;
using System.Collections.Generic;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using MdViewer.Core;
using Microsoft.Win32;

namespace MdViewer
{
    /// <summary>
    /// 兼容「在资源管理器 / 压缩包管理器里直接双击压缩包内的 md」：
    /// 这类操作只会把被点的那一个文件解压到 %TEMP%，同目录的图片、别的 md 都不在。
    /// 打开时识别临时解压路径，找回原压缩包并整包解压到应用缓存，再把文档路径重定向过去；
    /// 找不到原压缩包时在顶部提示条里让用户手动选择（选择过一次后会记住位置）。
    /// </summary>
    public partial class MainWindow
    {
        private static readonly TimeSpan ArchiveSearchBudget = TimeSpan.FromMilliseconds(1200);

        /// <summary>未自动找到原压缩包的临时文档：临时路径 → 来源信息，用于显示提示条和手动选择。</summary>
        private readonly Dictionary<string, ArchiveTempSource.Origin> _pendingArchiveOrigins =
            new Dictionary<string, ArchiveTempSource.Origin>(StringComparer.OrdinalIgnoreCase);

        private ArchiveTempSource.Origin _zipBannerOrigin;

        /// <summary>
        /// 压缩包临时目录里的文档 → 解压缓存的完整副本路径。
        /// 解析不了（未找到原压缩包 / 解压失败）时返回原路径，并记录下来等待提示条引导。
        /// </summary>
        private async Task<string> ResolveArchiveTempAsync(string full)
        {
            if (!IsReadableDocument(full)) return full;
            ArchiveTempSource.Origin origin = ArchiveTempSource.Detect(full);
            if (origin == null) return full;

            string cacheRoot = App.ZipCacheDir;
            List<string> candidates = RememberedArchivePaths(origin.ArchiveName);
            List<string> roots = BuildArchiveSearchRoots();
            TimeSpan budget = ArchiveSearchBudget;

            Tuple<string, string, string> result;
            try
            {
                result = await Task.Run(() =>
                {
                    string foundArchive;
                    string error;
                    string mapped = ArchiveTempSource.LocateAndMaterialize(
                        origin, cacheRoot, candidates, roots, budget, out foundArchive, out error);
                    return Tuple.Create(mapped, foundArchive ?? string.Empty, error ?? string.Empty);
                });
            }
            catch (Exception ex)
            {
                Log.Error("解析压缩包临时文档失败：" + full, ex);
                return full;
            }

            string mappedPath = result.Item1;
            string archivePath = result.Item2;
            if (!string.IsNullOrEmpty(mappedPath))
            {
                RememberZipArchive(origin.ArchiveName, archivePath);
                _pendingArchiveOrigins.Remove(full);
                Log.Info("压缩包临时文档已重定向：" + full + " → " + mappedPath + "（原压缩包：" + archivePath + "）");
                ShowToast("已从压缩包加载完整内容", Path.GetFileName(archivePath) + " · 图片与相对链接可正常显示", null);
                return mappedPath;
            }

            if (!string.IsNullOrEmpty(archivePath))
                Log.Error("找到原压缩包但解压失败：" + archivePath + "：" + result.Item3, null);
            else
                Log.Info("未自动找到原压缩包，等待手动选择：" + full + "（" + (origin.ArchiveName ?? origin.Source) + "）");

            _pendingArchiveOrigins[full] = origin;
            return full;
        }

        private List<string> RememberedArchivePaths(string archiveName)
        {
            var paths = new List<string>();
            if (string.IsNullOrWhiteSpace(archiveName) || App.Settings == null || App.Settings.ZipArchivePaths == null) return paths;
            string remembered;
            if (!App.Settings.ZipArchivePaths.TryGetValue(archiveName, out remembered) || string.IsNullOrWhiteSpace(remembered)) return paths;
            paths.Add(remembered);
            string dir = Path.GetDirectoryName(remembered);
            if (!string.IsNullOrEmpty(dir)) paths.Add(dir);   // 压缩包可能移动/改名过，同目录再按文件名找一遍
            return paths;
        }

        private void RememberZipArchive(string archiveName, string archivePath)
        {
            if (string.IsNullOrWhiteSpace(archiveName) || string.IsNullOrWhiteSpace(archivePath)) return;
            if (App.Settings == null) return;
            Dictionary<string, string> map = App.Settings.ZipArchivePaths;
            if (map == null)
            {
                map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                App.Settings.ZipArchivePaths = map;
            }
            if (!map.ContainsKey(archiveName) && map.Count >= 32)
            {
                string oldestKey = null;
                foreach (string key in map.Keys) { oldestKey = key; break; }
                if (oldestKey != null) map.Remove(oldestKey);
            }
            map[archiveName] = archivePath;
            App.SaveSettingsDeferred();
        }

        /// <summary>自动找压缩包时按顺序搜索的目录：下载 / 桌面 / 文档 / OneDrive / 书库 / 上次目录，最后是用户目录。</summary>
        private List<string> BuildArchiveSearchRoots()
        {
            var roots = new List<string>();
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            Action<string> add = raw =>
            {
                if (string.IsNullOrWhiteSpace(raw)) return;
                try
                {
                    string full = Path.GetFullPath(raw);
                    if (seen.Add(full)) roots.Add(full);
                }
                catch (Exception) { }
            };

            string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            if (!string.IsNullOrEmpty(profile))
            {
                add(Path.Combine(profile, "Downloads"));
                string knownDownloads = ReadKnownDownloadsFolder();
                if (!string.IsNullOrEmpty(knownDownloads)) add(knownDownloads);
            }
            add(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory));
            add(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments));
            add(Environment.GetEnvironmentVariable("OneDrive"));
            add(Environment.GetEnvironmentVariable("OneDriveCommercial"));
            if (App.Settings != null)
            {
                if (App.Settings.FolderRoots != null)
                {
                    foreach (string root in App.Settings.FolderRoots) add(root);
                }
                add(App.Settings.LastDir);
            }
            add(profile);
            return roots;
        }

        /// <summary>Downloads 被重定向到别的盘（比如 D:\Downloads）时，从注册表读真实位置。</summary>
        private static string ReadKnownDownloadsFolder()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(
                    @"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"))
                {
                    string raw = key == null ? null : key.GetValue("{374DE290-123F-4565-9164-39C4925E467B}") as string;
                    if (string.IsNullOrWhiteSpace(raw)) return null;
                    return Environment.ExpandEnvironmentVariables(raw);
                }
            }
            catch (Exception)
            {
                return null;
            }
        }

        private void ShowZipArchiveBanner(ArchiveTempSource.Origin origin)
        {
            if (ZipSourceBanner == null || ZipSourceBannerText == null || origin == null) return;
            _zipBannerOrigin = origin;
            string name = string.IsNullOrWhiteSpace(origin.ArchiveName) ? "压缩包" : origin.ArchiveName;
            ZipSourceBannerText.Text = "这篇文档是从压缩包中直接打开的（" + name + "），同目录的图片和相对链接未一起解出，请选择原压缩包以加载完整内容。";
            ZipSourceBanner.ToolTip = "临时文件：" + origin.TempFile + "\n原压缩包：" + name;
            ZipSourceBanner.Visibility = Visibility.Visible;
        }

        private void HideZipArchiveBanner()
        {
            _zipBannerOrigin = null;
            if (ZipSourceBanner != null) ZipSourceBanner.Visibility = Visibility.Collapsed;
        }

        private void ZipSourceBannerClose_Click(object sender, RoutedEventArgs e)
        {
            ArchiveTempSource.Origin origin = _zipBannerOrigin;
            if (origin != null && !string.IsNullOrEmpty(origin.TempFile))
                _pendingArchiveOrigins.Remove(origin.TempFile);
            HideZipArchiveBanner();
        }

        private async void ZipSourcePick_Click(object sender, RoutedEventArgs e)
        {
            ArchiveTempSource.Origin origin = _zipBannerOrigin;
            if (origin == null)
            {
                HideZipArchiveBanner();
                return;
            }

            var dialog = new OpenFileDialog
            {
                Title = "选择原始压缩包" + (string.IsNullOrWhiteSpace(origin.ArchiveName) ? string.Empty : "（" + origin.ArchiveName + "）"),
                Filter = "ZIP 压缩包|*.zip|所有文件|*.*",
                CheckFileExists = true,
                Multiselect = false
            };
            string startDir = null;
            if (!string.IsNullOrWhiteSpace(origin.ArchiveName) && App.Settings != null && App.Settings.ZipArchivePaths != null)
            {
                string remembered;
                if (App.Settings.ZipArchivePaths.TryGetValue(origin.ArchiveName, out remembered) && !string.IsNullOrWhiteSpace(remembered))
                    startDir = Path.GetDirectoryName(remembered);
            }
            if (string.IsNullOrEmpty(startDir) || !Directory.Exists(startDir))
            {
                string downloads = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
                if (Directory.Exists(downloads)) startDir = downloads;
                else startDir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            }
            if (!string.IsNullOrEmpty(startDir) && Directory.Exists(startDir)) dialog.InitialDirectory = startDir;

            if (dialog.ShowDialog(this) != true) return;
            string archive = dialog.FileName;

            Tuple<string, string> result;
            try
            {
                result = await Task.Run(() =>
                {
                    string error;
                    string mapped = ArchiveTempSource.Materialize(archive, origin, App.ZipCacheDir, true, out error);
                    return Tuple.Create(mapped, error ?? string.Empty);
                });
            }
            catch (Exception ex)
            {
                Log.Error("手动解析压缩包失败：" + archive, ex);
                AppDialog.Warn(this, "读取所选压缩包失败：" + ex.Message, "无法加载压缩包");
                return;
            }

            string mappedPath = result.Item1;
            if (string.IsNullOrEmpty(mappedPath))
            {
                string message = result.Item2 == "压缩包与当前文档不匹配"
                    ? "所选压缩包里没有与这篇文档内容一致的条目，请确认选对了压缩包。"
                    : "解压所选压缩包失败：" + result.Item2;
                AppDialog.Warn(this, message, "无法加载压缩包");
                return;
            }

            if (!await ConfirmDiscardChangesAsync()) return;

            RememberZipArchive(origin.ArchiveName, archive);
            _pendingArchiveOrigins.Remove(origin.TempFile);
            RemoveRecentSilently(origin.TempFile);
            Log.Info("已手动选择压缩包：" + archive + " → " + mappedPath);

            // 把当前临时路径的标签原地换成解压副本，避免标签栏里多出一个迟早失效的临时标签
            var oldTab = FindTab(origin.TempFile);
            if (oldTab != null)
            {
                oldTab.Path = mappedPath;
                PersistTabs();
            }
            HideZipArchiveBanner();
            await LoadDocumentAsync(mappedPath, true);
            ShowToast("已从压缩包加载完整内容", Path.GetFileName(archive) + " · 图片与相对链接可正常显示", null);
        }

        private static bool SameDirectory(string a, string b)
        {
            if (string.IsNullOrWhiteSpace(a) || string.IsNullOrWhiteSpace(b)) return false;
            try
            {
                string left = Path.GetFullPath(a).TrimEnd('\\', '/');
                string right = Path.GetFullPath(b).TrimEnd('\\', '/');
                return string.Equals(left, right, StringComparison.OrdinalIgnoreCase);
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
            {
                return false;
            }
        }
    }
}
