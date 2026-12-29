using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;

namespace MdViewer.Core
{
    /// <summary>
    /// 书库文件/文件夹 CRUD 的安全校验与 Windows 回收站删除封装。
    /// 严禁静默永久删除；所有路径操作必须先通过合法名称与书库根目录越界校验。
    /// </summary>
    public static class RecycleBin
    {
        private static readonly HashSet<char> ForbiddenNameChars = new HashSet<char>(
            new[] { '\\', '/', ':', '*', '?', '"', '<', '>', '|' });

        private static readonly HashSet<string> ReservedDeviceNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "CON", "PRN", "AUX", "NUL",
            "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
            "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
        };

        /// <summary>
        /// 校验单级文件/文件夹名是否合法：
        /// 拒绝空名、. / ..、非法路径字符、控制字符、末尾点号/空格及 Windows 保留设备名。
        /// </summary>
        public static bool ValidateRelativeName(string name, out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(name))
            {
                error = "名称不能为空。";
                return false;
            }

            string trimmed = name.Trim();
            if (trimmed == "." || trimmed == "..")
            {
                error = "不能使用 \".\" 或 \"..\" 作为名称。";
                return false;
            }

            if (trimmed.EndsWith(".", StringComparison.Ordinal) || name.EndsWith(" ", StringComparison.Ordinal))
            {
                error = "名称不能以空格或句点结尾。";
                return false;
            }

            if (trimmed.Length > 200)
            {
                error = "名称过长（最多 200 个字符）。";
                return false;
            }

            for (int i = 0; i < trimmed.Length; i++)
            {
                char ch = trimmed[i];
                if (ch < 32 || ForbiddenNameChars.Contains(ch))
                {
                    error = "名称包含非法字符（\\ / : * ? \" < > |）。";
                    return false;
                }
            }

            string stem = trimmed;
            int dot = trimmed.IndexOf('.');
            if (dot >= 0) stem = trimmed.Substring(0, dot);
            if (ReservedDeviceNames.Contains(stem))
            {
                error = "不能使用 Windows 保留名称：" + stem.ToUpperInvariant();
                return false;
            }

            return true;
        }

        /// <summary>
        /// 严格校验目标路径位于已登记的书库根目录之内（规范化绝对路径防 .. 穿越）。
        /// <paramref name="allowRootItself"/> 为 false 时禁止对书库根节点本身执行重命名或删除。
        /// </summary>
        public static bool EnsureWithinRoot(
            string targetPath,
            IReadOnlyList<string> roots,
            bool allowRootItself,
            out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(targetPath))
            {
                error = "目标路径为空。";
                return false;
            }
            if (roots == null || roots.Count == 0)
            {
                error = "尚未配置书库根目录。";
                return false;
            }

            string fullTarget;
            try
            {
                fullTarget = NormalizeDir(Path.GetFullPath(targetPath));
            }
            catch (Exception)
            {
                error = "目标路径格式不合法。";
                return false;
            }

            foreach (string rawRoot in roots)
            {
                if (string.IsNullOrWhiteSpace(rawRoot)) continue;
                string fullRoot;
                try { fullRoot = NormalizeDir(Path.GetFullPath(rawRoot)); }
                catch (Exception) { continue; }

                if (string.Equals(fullTarget, fullRoot, StringComparison.OrdinalIgnoreCase))
                {
                    if (allowRootItself) return true;
                    error = "不允许重命名或删除书库根目录本身（请改用「移除书库」）。";
                    return false;
                }

                string prefix = fullRoot.EndsWith("\\", StringComparison.Ordinal) ? fullRoot : fullRoot + "\\";
                if (fullTarget.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    return true;
            }

            error = "目标路径超出了已授权的书库范围，操作已拦截。";
            return false;
        }

        /// <summary>安全拼接并校验位于指定父目录内的子路径。</summary>
        public static bool TryCombineSafeChild(
            string parentDir,
            string childName,
            IReadOnlyList<string> roots,
            out string fullChildPath,
            out string error)
        {
            fullChildPath = null;
            if (!ValidateRelativeName(childName, out error)) return false;
            if (!EnsureWithinRoot(parentDir, roots, allowRootItself: true, out error)) return false;

            string candidate;
            try
            {
                candidate = Path.GetFullPath(Path.Combine(parentDir, childName.Trim()));
            }
            catch (Exception)
            {
                error = "无法生成合法的目标路径。";
                return false;
            }

            string parentNorm = NormalizeDir(Path.GetFullPath(parentDir));
            string parentPrefix = parentNorm.EndsWith("\\", StringComparison.Ordinal) ? parentNorm : parentNorm + "\\";
            if (!candidate.StartsWith(parentPrefix, StringComparison.OrdinalIgnoreCase))
            {
                error = "目标路径越出了父目录。";
                return false;
            }

            if (!EnsureWithinRoot(candidate, roots, allowRootItself: false, out error)) return false;
            fullChildPath = candidate;
            return true;
        }

        /// <summary>
        /// 将文件或非空文件夹移入 Windows 回收站（使用 shell32 SHFileOperationW + FOF_ALLOWUNDO）。
        /// 严禁永久静默删除。
        /// </summary>
        public static bool MoveToRecycleBin(string path, out string error)
        {
            error = null;
            if (string.IsNullOrWhiteSpace(path))
            {
                error = "路径为空。";
                return false;
            }

            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception ex)
            {
                error = "路径不合法：" + ex.Message;
                return false;
            }

            if (!File.Exists(full) && !Directory.Exists(full))
            {
                error = "目标已不存在。";
                return false;
            }

            if (!OperatingSystem.IsWindows())
            {
                error = "当前平台不支持 Windows 回收站。";
                return false;
            }

            if (!CanMoveToRecycleBinOnVolume(full, out error))
                return false;

            var op = new SHFILEOPSTRUCTW
            {
                hwnd = IntPtr.Zero,
                wFunc = FO_DELETE,
                pFrom = full + "\0\0",
                pTo = null,
                fFlags = (ushort)(FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT),
                fAnyOperationsAborted = false,
                hNameMappings = IntPtr.Zero,
                lpszProgressTitle = null
            };

            int code = SHFileOperationW(ref op);
            if (code != 0 || op.fAnyOperationsAborted)
            {
                error = op.fAnyOperationsAborted
                    ? "移入回收站操作已取消。"
                    : "移入回收站失败（错误码：" + code + "）。";
                return false;
            }

            return true;
        }

        /// <summary>
        /// 判定目标所在卷是否支持回收站：网络共享/UNC、U盘等可移动介质不支持时拒绝删除，
        /// 绝不退回永久删除。纯卷策略判断单独抽出便于单测覆盖。
        /// </summary>
        public static bool CheckVolumeRecyclePolicy(DriveType driveType, bool isUnc, out string error)
        {
            error = null;
            if (isUnc)
            {
                error = "网络共享（UNC）位置不支持可靠的回收站还原，已拒绝删除（未做任何删除操作）。";
                return false;
            }
            if (driveType == DriveType.Network)
            {
                error = "网络映射盘不支持回收站，为避免永久丢失文件已拒绝删除（未做任何删除操作）。";
                return false;
            }
            if (driveType != DriveType.Fixed)
            {
                error = "U盘、移动硬盘或光盘等可移动介质通常不支持回收站，为避免永久丢失文件已拒绝删除（未做任何删除操作）。";
                return false;
            }
            return true;
        }

        private static bool CanMoveToRecycleBinOnVolume(string fullPath, out string error)
        {
            error = null;
            bool unc = fullPath.StartsWith("\\\\", StringComparison.Ordinal)
                       || fullPath.StartsWith("//", StringComparison.Ordinal);
            if (unc) return CheckVolumeRecyclePolicy(DriveType.Network, true, out error);

            string root;
            DriveType driveType;
            try
            {
                root = Path.GetPathRoot(fullPath);
                if (string.IsNullOrWhiteSpace(root))
                {
                    error = "无法确定目标所在磁盘分区，已拒绝删除。";
                    return false;
                }
                driveType = new DriveInfo(root).DriveType;
            }
            catch (Exception ex)
            {
                error = "无法确认目标磁盘是否支持回收站，已拒绝删除：" + ex.Message;
                return false;
            }

            if (!CheckVolumeRecyclePolicy(driveType, false, out error)) return false;

            // 进一步查询该固定卷的回收站状态；查询失败同样拒绝删除（失败关闭）。
            try
            {
                var info = new SHQUERYRBINFO { cbSize = (uint)Marshal.SizeOf<SHQUERYRBINFO>() };
                int hr = SHQueryRecycleBinW(root, ref info);
                if (hr != 0)
                {
                    error = "系统回收站当前不可用（错误码：" + hr + "），已拒绝删除以避免永久丢失文件。";
                    return false;
                }
            }
            catch (Exception ex)
            {
                error = "查询回收站状态失败，已拒绝删除：" + ex.Message;
                return false;
            }
            return true;
        }

        private static string NormalizeDir(string path)
        {
            if (string.IsNullOrEmpty(path)) return string.Empty;
            if (path.Length > 3) return path.TrimEnd('\\', '/');
            return path;
        }

        private const uint FO_DELETE = 0x0003;
        private const ushort FOF_SILENT = 0x0004;
        private const ushort FOF_NOCONFIRMATION = 0x0010;
        private const ushort FOF_ALLOWUNDO = 0x0040;

        [StructLayout(LayoutKind.Sequential)]
        private struct SHQUERYRBINFO
        {
            public uint cbSize;
            public long i64Size;
            public long i64NumItems;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHQueryRecycleBinW(string pszRootPath, ref SHQUERYRBINFO pSHQueryRBInfo);

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct SHFILEOPSTRUCTW
        {
            public IntPtr hwnd;
            public uint wFunc;
            [MarshalAs(UnmanagedType.LPWStr)]
            public string pFrom;
            [MarshalAs(UnmanagedType.LPWStr)]
            public string pTo;
            public ushort fFlags;
            [MarshalAs(UnmanagedType.Bool)]
            public bool fAnyOperationsAborted;
            public IntPtr hNameMappings;
            [MarshalAs(UnmanagedType.LPWStr)]
            public string lpszProgressTitle;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHFileOperationW(ref SHFILEOPSTRUCTW lpFileOp);
    }
}
