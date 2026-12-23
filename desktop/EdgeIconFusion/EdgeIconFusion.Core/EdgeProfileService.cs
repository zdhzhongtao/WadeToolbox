using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace EdgeIconFusion.Core
{
    /// <summary>本机 Edge 的一个用户 Profile（只读解析自 Local State 的 profile.info_cache）。</summary>
    public sealed class EdgeProfile
    {
        public string DirectoryName { get; set; } = string.Empty;
        public string DisplayName { get; set; } = string.Empty;
        public string IconPath { get; set; } = string.Empty;
        public string PicturePath { get; set; } = string.Empty;
        public bool IconExists { get; set; }

        public string DisplayText => string.IsNullOrWhiteSpace(DisplayName) || string.Equals(DisplayName, DirectoryName, StringComparison.OrdinalIgnoreCase)
            ? DirectoryName
            : $"{DirectoryName} · {DisplayName}";

        public string PrimaryLabel => string.IsNullOrWhiteSpace(DisplayName) ? DirectoryName : DisplayName;

        public bool HasDistinctDisplayName => !string.IsNullOrWhiteSpace(DisplayName)
            && !string.Equals(DisplayName, DirectoryName, StringComparison.OrdinalIgnoreCase);

        public string StatusHint => IconExists ? "已有图标" : "无图标";
    }

    public sealed class ApplyIconResult
    {
        public bool Success { get; set; }
        public string Message { get; set; } = string.Empty;
        public string ProfileDirectory { get; set; } = string.Empty;
        public string TargetPath { get; set; } = string.Empty;
        public string BackupPath { get; set; } = string.Empty;
        public string OriginalBackupPath { get; set; } = string.Empty;
        public bool OriginalExisted { get; set; }
        public string PicturePath { get; set; } = string.Empty;
        public bool PictureRewritten { get; set; }
        public string PictureBackupPath { get; set; } = string.Empty;
    }

    /// <summary>
    /// Edge Profile 发现、图标文件路径解析与安全写入。
    /// 备份统一落在 %APPDATA%\WadeToolbox\EdgeIconFusion\backups\&lt;Profile&gt;\，不污染 Edge 数据目录。
    /// </summary>
    public static class EdgeProfileService
    {
        public const string IconFileName = "Edge Profile.ico";
        public const string PictureFileName = "Edge Profile Picture.png";
        public const string OriginalBackupFileName = "Edge Profile.original.ico";
        public const string OriginalPictureBackupFileName = "Edge Profile Picture.original.png";
        public const string MissingOriginalMarkerName = "Edge Profile.original.missing";
        public const int MaxTimestampedBackups = 10;

        private static readonly HashSet<string> ReservedWindowsNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "CON", "PRN", "AUX", "NUL",
            "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
            "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
        };

        public static string DefaultUserDataDir => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Microsoft", "Edge", "User Data");

        public static string DefaultBackupRoot => Path.Combine(IconFusionPaths.ResolveDataDir(), "backups");

        public static string IconPathFor(string userDataDir, string profileDirectory)
        {
            if (!IsSafeProfileDirectoryName(profileDirectory))
                throw new IconFusionException($"Edge Profile 目录名非法：{profileDirectory}");
            string baseDir = string.IsNullOrWhiteSpace(userDataDir) ? DefaultUserDataDir : userDataDir;
            return Path.Combine(baseDir, profileDirectory.Trim(), IconFileName);
        }

        public static string PicturePathFor(string userDataDir, string profileDirectory)
        {
            if (!IsSafeProfileDirectoryName(profileDirectory))
                throw new IconFusionException($"Edge Profile 目录名非法：{profileDirectory}");
            string baseDir = string.IsNullOrWhiteSpace(userDataDir) ? DefaultUserDataDir : userDataDir;
            return Path.Combine(baseDir, profileDirectory.Trim(), PictureFileName);
        }

        public static bool IsSafeProfileDirectoryName(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return false;
            string trimmed = name.Trim();
            if (trimmed == "." || trimmed == ".." || trimmed.Contains("..") || trimmed.EndsWith(".", StringComparison.Ordinal)) return false;
            if (trimmed.IndexOfAny(new[] { '/', '\\', ':', '*', '?', '"', '<', '>', '|' }) >= 0) return false;
            foreach (char ch in trimmed)
            {
                if (char.IsControl(ch)) return false;
            }
            string baseName = trimmed;
            int dot = trimmed.IndexOf('.');
            if (dot > 0) baseName = trimmed.Substring(0, dot);
            if (ReservedWindowsNames.Contains(baseName)) return false;
            return true;
        }

        /// <summary>读取本机 Edge Profile 列表（只读；Local State 不存在或损坏时返回空列表并给出 warning）。</summary>
        public static IReadOnlyList<EdgeProfile> ReadProfiles(out string warning, string userDataDir = null)
        {
            warning = string.Empty;
            string baseDir = string.IsNullOrWhiteSpace(userDataDir) ? DefaultUserDataDir : userDataDir;
            string localStatePath = Path.Combine(baseDir, "Local State");
            if (!File.Exists(localStatePath))
            {
                warning = "未找到 Edge Local State 文件：" + localStatePath;
                return Array.Empty<EdgeProfile>();
            }

            try
            {
                using (var fs = new FileStream(localStatePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                using (JsonDocument doc = JsonDocument.Parse(fs))
                {
                    JsonElement root = doc.RootElement;
                    if (root.ValueKind != JsonValueKind.Object
                        || !TryGetPropertyIgnoreCase(root, "profile", out JsonElement profile)
                        || profile.ValueKind != JsonValueKind.Object
                        || !TryGetPropertyIgnoreCase(profile, "info_cache", out JsonElement infoCache)
                        || infoCache.ValueKind != JsonValueKind.Object)
                    {
                        warning = "Edge Local State 中没有 profile.info_cache 记录。";
                        return Array.Empty<EdgeProfile>();
                    }

                    var result = new List<EdgeProfile>();
                    foreach (JsonProperty prop in infoCache.EnumerateObject())
                    {
                        string directoryName = (prop.Name ?? string.Empty).Trim();
                        if (!IsSafeProfileDirectoryName(directoryName)) continue;

                        string displayName = string.Empty;
                        if (prop.Value.ValueKind == JsonValueKind.Object
                            && TryGetPropertyIgnoreCase(prop.Value, "name", out JsonElement nameEl)
                            && nameEl.ValueKind == JsonValueKind.String)
                        {
                            displayName = nameEl.GetString() ?? string.Empty;
                        }

                        string iconPath = Path.Combine(baseDir, directoryName, IconFileName);
                        string picturePath = Path.Combine(baseDir, directoryName, PictureFileName);
                        result.Add(new EdgeProfile
                        {
                            DirectoryName = directoryName,
                            DisplayName = string.IsNullOrWhiteSpace(displayName) ? directoryName : displayName,
                            IconPath = iconPath,
                            PicturePath = picturePath,
                            IconExists = File.Exists(iconPath)
                        });
                    }

                    if (result.Count == 0)
                    {
                        warning = "Edge Local State 中没有可用的 Profile 记录。";
                        return Array.Empty<EdgeProfile>();
                    }

                    result.Sort(CompareProfiles);
                    return result;
                }
            }
            catch (Exception ex)
            {
                warning = "解析 Edge Local State 失败：" + ex.Message;
                return Array.Empty<EdgeProfile>();
            }
        }

        private static int CompareProfiles(EdgeProfile a, EdgeProfile b)
        {
            string da = a?.DirectoryName ?? string.Empty;
            string db = b?.DirectoryName ?? string.Empty;
            bool aDefault = string.Equals(da, "Default", StringComparison.OrdinalIgnoreCase);
            bool bDefault = string.Equals(db, "Default", StringComparison.OrdinalIgnoreCase);
            if (aDefault != bDefault) return aDefault ? -1 : 1;

            bool aNumOk = TryParseProfileNumber(da, out int aNum);
            bool bNumOk = TryParseProfileNumber(db, out int bNum);
            if (aNumOk && bNumOk)
            {
                int cmp = aNum.CompareTo(bNum);
                if (cmp != 0) return cmp;
            }
            else if (aNumOk != bNumOk)
            {
                return aNumOk ? -1 : 1;
            }

            return StringComparer.OrdinalIgnoreCase.Compare(da, db);
        }

        private static bool TryParseProfileNumber(string dirName, out int number)
        {
            number = 0;
            const string prefix = "Profile ";
            if (dirName != null && dirName.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                return int.TryParse(dirName.Substring(prefix.Length).Trim(), out number) && number >= 0;
            }
            return false;
        }

        /// <summary>
        /// 把多尺寸 ICO 写入目标 Profile 目录的 Edge Profile.ico（可选同时替换 Edge Profile Picture.png）。
        /// 写前备份原图标到 backupRoot；首次替换会额外保留一份 original 备份，用于「恢复原图标」。
        /// </summary>
        public static ApplyIconResult ApplyToProfile(
            byte[] icoBytes,
            string userDataDir,
            string profileDirectory,
            byte[] picturePngBytes = null,
            string backupRoot = null,
            string timestamp = null)
        {
            if (icoBytes == null || icoBytes.Length < 6 || icoBytes[0] != 0 || icoBytes[1] != 0 || icoBytes[2] != 1 || icoBytes[3] != 0)
                throw new IconFusionException("ICO 数据无效，无法写入。");

            string targetPath = IconPathFor(userDataDir, profileDirectory);
            string profileDir = Path.GetDirectoryName(targetPath) ?? string.Empty;
            if (!Directory.Exists(profileDir))
                throw new IconFusionException($"找不到 Edge Profile 目录：{profileDir}（请确认目录名）");

            string stamp = string.IsNullOrWhiteSpace(timestamp) ? DateTime.Now.ToString("yyyyMMdd-HHmmss") : SanitizeStamp(timestamp);
            string root = string.IsNullOrWhiteSpace(backupRoot) ? DefaultBackupRoot : backupRoot;
            string profileBackupDir = Path.Combine(root, profileDirectory.Trim());
            string originalBackupPath = Path.Combine(profileBackupDir, OriginalBackupFileName);
            string timestampBackupPath = Path.Combine(profileBackupDir, IconFileName + "." + stamp + ".bak");

            bool originalExisted = File.Exists(targetPath);
            try
            {
                Directory.CreateDirectory(profileBackupDir);
                if (originalExisted)
                {
                    // 保留第一份原始图标（只在首次替换时创建，后续替换不会覆盖它）
                    if (!File.Exists(originalBackupPath))
                        File.Copy(targetPath, originalBackupPath, false);
                    string candidate = timestampBackupPath;
                    int n = 1;
                    while (File.Exists(candidate)) candidate = Path.Combine(profileBackupDir, IconFileName + "." + stamp + "-" + (n++) + ".bak");
                    File.Copy(targetPath, candidate, false);
                    timestampBackupPath = candidate;
                }
                else if (!File.Exists(originalBackupPath))
                {
                    // 原 Profile 没有 Edge Profile.ico：留标记，便于「恢复原图标」时删除我们写入的文件
                    File.WriteAllText(Path.Combine(profileBackupDir, MissingOriginalMarkerName),
                        "替换前该 Profile 没有 " + IconFileName + "；恢复时会删除生成的图标。", new System.Text.UTF8Encoding(false));
                }
            }
            catch (Exception ex)
            {
                throw new IconFusionException("备份原有 Edge 图标失败（未做任何修改）：" + ex.Message, ex);
            }

            try
            {
                WriteAtomic(targetPath, icoBytes);
            }
            catch (Exception ex)
            {
                throw new IconFusionException("写入 Edge Profile.ico 失败（请先完全退出 Edge 后重试）：" + ex.Message, ex);
            }

            PruneTimestampedBackups(profileBackupDir);

            var result = new ApplyIconResult
            {
                Success = true,
                ProfileDirectory = profileDirectory.Trim(),
                TargetPath = targetPath,
                OriginalExisted = originalExisted,
                OriginalBackupPath = originalExisted ? originalBackupPath : string.Empty,
                BackupPath = originalExisted ? timestampBackupPath : string.Empty,
                PicturePath = PicturePathFor(userDataDir, profileDirectory)
            };

            if (picturePngBytes != null && picturePngBytes.Length > 0 && File.Exists(result.PicturePath))
            {
                try
                {
                    string originalPictureBackup = Path.Combine(profileBackupDir, OriginalPictureBackupFileName);
                    if (!File.Exists(originalPictureBackup))
                        File.Copy(result.PicturePath, originalPictureBackup, false);

                    string pictureBackup = Path.Combine(profileBackupDir, PictureFileName + "." + stamp + ".bak");
                    int pn = 1;
                    while (File.Exists(pictureBackup))
                        pictureBackup = Path.Combine(profileBackupDir, PictureFileName + "." + stamp + "-" + (pn++) + ".bak");
                    File.Copy(result.PicturePath, pictureBackup, false);

                    WriteAtomic(result.PicturePath, picturePngBytes);
                    PruneTimestampedBackups(profileBackupDir, PictureFileName + ".*.bak");
                    result.PictureRewritten = true;
                    result.PictureBackupPath = pictureBackup;
                }
                catch (Exception ex)
                {
                    result.PictureRewritten = false;
                    result.Message = "图标已写入，但 Edge Profile Picture.png 写入失败：" + ex.Message;
                }
            }

            if (string.IsNullOrEmpty(result.Message))
            {
                result.Message = originalExisted
                    ? "已替换 Edge Profile.ico（原图标已备份）。"
                    : "已写入 Edge Profile.ico。";
            }
            return result;
        }

        /// <summary>恢复首次替换前备份的原图标（含已备份的 Edge Profile Picture.png）；若原 Profile 本来没有图标，则删除我们写入的图标。</summary>
        public static ApplyIconResult RestoreOriginal(string userDataDir, string profileDirectory, string backupRoot = null)
        {
            string targetPath = IconPathFor(userDataDir, profileDirectory);
            string profileDir = Path.GetDirectoryName(targetPath) ?? string.Empty;
            if (!Directory.Exists(profileDir))
                throw new IconFusionException($"找不到 Edge Profile 目录：{profileDir}");

            string root = string.IsNullOrWhiteSpace(backupRoot) ? DefaultBackupRoot : backupRoot;
            string profileBackupDir = Path.Combine(root, profileDirectory.Trim());
            string originalBackupPath = Path.Combine(profileBackupDir, OriginalBackupFileName);
            string originalPictureBackupPath = Path.Combine(profileBackupDir, OriginalPictureBackupFileName);
            var result = new ApplyIconResult
            {
                ProfileDirectory = profileDirectory.Trim(),
                TargetPath = targetPath,
                PicturePath = PicturePathFor(userDataDir, profileDirectory)
            };

            try
            {
                bool restoredIcon = false;
                if (File.Exists(originalBackupPath))
                {
                    WriteAtomic(targetPath, File.ReadAllBytes(originalBackupPath));
                    result.Success = true;
                    result.OriginalExisted = true;
                    result.OriginalBackupPath = originalBackupPath;
                    result.Message = "已恢复原始 Edge Profile.ico。";
                    restoredIcon = true;
                }
                else
                {
                    string missingMarker = Path.Combine(profileBackupDir, MissingOriginalMarkerName);
                    if (File.Exists(missingMarker))
                    {
                        if (File.Exists(targetPath)) File.Delete(targetPath);
                        File.Delete(missingMarker);
                        result.Success = true;
                        result.OriginalExisted = false;
                        result.Message = "该 Profile 原本没有 Edge Profile.ico，已删除生成的图标。";
                        restoredIcon = true;
                    }
                }

                if (File.Exists(originalPictureBackupPath))
                {
                    WriteAtomic(result.PicturePath, File.ReadAllBytes(originalPictureBackupPath));
                    result.PictureRewritten = true;
                    result.PictureBackupPath = originalPictureBackupPath;
                    if (restoredIcon)
                    {
                        result.Message = result.Message.TrimEnd('。') + "，并已恢复原始头像 PNG。";
                    }
                    else
                    {
                        result.Success = true;
                        result.Message = "已恢复原始 Edge Profile Picture.png。";
                    }
                }

                if (!result.Success)
                    result.Message = "没有找到可恢复的原始图标备份。";
                return result;
            }
            catch (Exception ex)
            {
                throw new IconFusionException("恢复原图标失败（请先完全退出 Edge 后重试）：" + ex.Message, ex);
            }
        }

        public static bool HasOriginalBackup(string profileDirectory, string backupRoot = null)
        {
            if (!IsSafeProfileDirectoryName(profileDirectory)) return false;
            string root = string.IsNullOrWhiteSpace(backupRoot) ? DefaultBackupRoot : backupRoot;
            string dir = Path.Combine(root, profileDirectory.Trim());
            return File.Exists(Path.Combine(dir, OriginalBackupFileName))
                || File.Exists(Path.Combine(dir, MissingOriginalMarkerName))
                || File.Exists(Path.Combine(dir, OriginalPictureBackupFileName));
        }

        public static IReadOnlyList<string> ListBackups(string profileDirectory, string backupRoot = null)
        {
            if (!IsSafeProfileDirectoryName(profileDirectory)) return Array.Empty<string>();
            string root = string.IsNullOrWhiteSpace(backupRoot) ? DefaultBackupRoot : backupRoot;
            string dir = Path.Combine(root, profileDirectory.Trim());
            try
            {
                if (!Directory.Exists(dir)) return Array.Empty<string>();
                return Directory.GetFiles(dir, IconFileName + ".*.bak")
                    .OrderByDescending(f => Path.GetFileName(f), StringComparer.OrdinalIgnoreCase)
                    .ToList();
            }
            catch
            {
                return Array.Empty<string>();
            }
        }

        private static void PruneTimestampedBackups(string profileBackupDir, string pattern = IconFileName + ".*.bak")
        {
            try
            {
                string[] files = Directory.GetFiles(profileBackupDir, pattern);
                if (files.Length <= MaxTimestampedBackups) return;
                Array.Sort(files, StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < files.Length - MaxTimestampedBackups; i++)
                {
                    try { File.Delete(files[i]); } catch { }
                }
            }
            catch { }
        }

        private static string SanitizeStamp(string stamp)
        {
            var chars = stamp.Trim().ToCharArray();
            for (int i = 0; i < chars.Length; i++)
            {
                char ch = chars[i];
                if (!(char.IsLetterOrDigit(ch) || ch == '-' || ch == '_')) chars[i] = '_';
            }
            string s = new string(chars);
            return s.Length == 0 ? DateTime.Now.ToString("yyyyMMdd-HHmmss") : s;
        }

        private static void WriteAtomic(string targetPath, byte[] bytes)
        {
            string dir = Path.GetDirectoryName(targetPath);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            string tmp = targetPath + ".tmp-" + Guid.NewGuid().ToString("N");
            try
            {
                using (var fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    fs.Write(bytes, 0, bytes.Length);
                    fs.Flush(true);
                }
                File.Move(tmp, targetPath, true);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        private static bool TryGetPropertyIgnoreCase(JsonElement obj, string name, out JsonElement value)
        {
            foreach (JsonProperty prop in obj.EnumerateObject())
            {
                if (string.Equals(prop.Name, name, StringComparison.OrdinalIgnoreCase))
                {
                    value = prop.Value;
                    return true;
                }
            }
            value = default;
            return false;
        }
    }
}
