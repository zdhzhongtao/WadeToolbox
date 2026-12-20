using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using DocForge.Core.Config;

namespace DocForge.Core.Sanitizer
{
    /// <summary>
    /// 脱敏对照映射表持久化存储：
    /// 1. 仅写入 %LOCALAPPDATA%\WadeToolbox\DocForge\maps\（绝不允许写入交付输出目录）；
    /// 2. Windows 上默认通过 DPAPI (CryptProtectData CurrentUser) 加密保存；
    /// 3. 自动清理超过 retentionDays（默认 7 天）的历史映射文件。
    /// </summary>
    public static class MapStore
    {
        private const int CryptProtectUiForbidden = 0x1;

        public static string Save(
            MappingTable table,
            string mapsDir,
            string forbiddenOutputDir = null,
            bool encryptWithDpapi = true,
            int retentionDays = 7)
        {
            if (table == null) throw new ArgumentNullException(nameof(table));
            if (string.IsNullOrWhiteSpace(mapsDir)) throw new ArgumentException("映射表目录不能为空。", nameof(mapsDir));

            string fullMapsDir = Path.GetFullPath(mapsDir);
            if (!string.IsNullOrWhiteSpace(forbiddenOutputDir)
                && DocForgePaths.IsSameOrSubPath(fullMapsDir, forbiddenOutputDir))
            {
                throw new InvalidOperationException("安全拦截：脱敏映射表目录禁止位于交付输出目录之内。");
            }

            Directory.CreateDirectory(fullMapsDir);
            CleanupExpired(fullMapsDir, retentionDays);

            string json = JsonSerializer.Serialize(table, DocForgeJsonContext.Default.MappingTable);
            byte[] plainBytes = new UTF8Encoding(false).GetBytes(json);
            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss-fff");
            string safeSession = string.IsNullOrWhiteSpace(table.SessionId) ? "session" : table.SessionId;
            string uniqueSuffix = Guid.NewGuid().ToString("N").Substring(0, 6);

            if (encryptWithDpapi && OperatingSystem.IsWindows())
            {
                byte[] cipher = ProtectCurrentUser(plainBytes);
                string path = Path.Combine(fullMapsDir, $"map-{stamp}-{safeSession}-{uniqueSuffix}.dpapi");
                AtomicFile.WriteAllBytes(path, cipher, writeBackup: false);
                return path;
            }
            else
            {
                string path = Path.Combine(fullMapsDir, $"map-{stamp}-{safeSession}-{uniqueSuffix}.json");
                AtomicFile.WriteAllText(path, json, writeBackup: false);
                return path;
            }
        }

        public static MappingTable Load(string mapFilePath)
        {
            if (string.IsNullOrWhiteSpace(mapFilePath) || !File.Exists(mapFilePath))
                throw new FileNotFoundException("找不到映射表文件。", mapFilePath);

            string json;
            if (mapFilePath.EndsWith(".dpapi", StringComparison.OrdinalIgnoreCase))
            {
                if (!OperatingSystem.IsWindows())
                    throw new PlatformNotSupportedException("DPAPI 加密映射表仅支持在 Windows 上解密。");
                byte[] cipher = File.ReadAllBytes(mapFilePath);
                byte[] plain = UnprotectCurrentUser(cipher);
                json = Encoding.UTF8.GetString(plain);
            }
            else
            {
                json = File.ReadAllText(mapFilePath, Encoding.UTF8);
            }

            return JsonSerializer.Deserialize(json, DocForgeJsonContext.Default.MappingTable);
        }

        public static int CleanupExpired(string mapsDir, int retentionDays)
        {
            if (retentionDays <= 0 || string.IsNullOrWhiteSpace(mapsDir) || !Directory.Exists(mapsDir))
                return 0;

            int removed = 0;
            DateTime cutoff = DateTime.UtcNow.AddDays(-retentionDays);
            foreach (var file in Directory.GetFiles(mapsDir, "map-*.*"))
            {
                try
                {
                    if (!file.EndsWith(".dpapi", StringComparison.OrdinalIgnoreCase)
                        && !file.EndsWith(".json", StringComparison.OrdinalIgnoreCase))
                        continue;

                    if (File.GetLastWriteTimeUtc(file) < cutoff)
                    {
                        File.Delete(file);
                        removed++;
                    }
                }
                catch { }
            }
            return removed;
        }

        private static byte[] ProtectCurrentUser(byte[] plainBytes)
        {
            DATA_BLOB input = CreateBlob(plainBytes);
            DATA_BLOB output = default;
            try
            {
                bool ok = CryptProtectData(
                    ref input,
                    "DocForgeMap",
                    IntPtr.Zero,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    CryptProtectUiForbidden,
                    out output);
                if (!ok)
                {
                    int err = Marshal.GetLastWin32Error();
                    throw new InvalidOperationException($"DPAPI 加密映射表失败（Win32 错误码 {err}）。");
                }
                return ReadAndFreeBlob(ref output);
            }
            finally
            {
                FreeManagedInputBlob(ref input);
            }
        }

        private static byte[] UnprotectCurrentUser(byte[] cipherBytes)
        {
            DATA_BLOB input = CreateBlob(cipherBytes);
            DATA_BLOB output = default;
            try
            {
                bool ok = CryptUnprotectData(
                    ref input,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    CryptProtectUiForbidden,
                    out output);
                if (!ok)
                {
                    int err = Marshal.GetLastWin32Error();
                    throw new InvalidOperationException($"DPAPI 解密映射表失败（Win32 错误码 {err}）。");
                }
                return ReadAndFreeBlob(ref output);
            }
            finally
            {
                FreeManagedInputBlob(ref input);
            }
        }

        private static DATA_BLOB CreateBlob(byte[] bytes)
        {
            byte[] data = bytes ?? Array.Empty<byte>();
            IntPtr ptr = Marshal.AllocHGlobal(Math.Max(1, data.Length));
            if (data.Length > 0) Marshal.Copy(data, 0, ptr, data.Length);
            return new DATA_BLOB { cbData = data.Length, pbData = ptr };
        }

        private static void FreeManagedInputBlob(ref DATA_BLOB blob)
        {
            if (blob.pbData != IntPtr.Zero)
            {
                Marshal.FreeHGlobal(blob.pbData);
                blob.pbData = IntPtr.Zero;
                blob.cbData = 0;
            }
        }

        private static byte[] ReadAndFreeBlob(ref DATA_BLOB blob)
        {
            try
            {
                if (blob.cbData <= 0 || blob.pbData == IntPtr.Zero)
                    return Array.Empty<byte>();
                byte[] result = new byte[blob.cbData];
                Marshal.Copy(blob.pbData, result, 0, blob.cbData);
                return result;
            }
            finally
            {
                if (blob.pbData != IntPtr.Zero)
                {
                    LocalFree(blob.pbData);
                    blob.pbData = IntPtr.Zero;
                    blob.cbData = 0;
                }
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct DATA_BLOB
        {
            public int cbData;
            public IntPtr pbData;
        }

        [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern bool CryptProtectData(
            ref DATA_BLOB pDataIn,
            string szDataDescr,
            IntPtr pOptionalEntropy,
            IntPtr pvReserved,
            IntPtr pPromptStruct,
            int dwFlags,
            out DATA_BLOB pDataOut);

        [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern bool CryptUnprotectData(
            ref DATA_BLOB pDataIn,
            IntPtr ppszDataDescr,
            IntPtr pOptionalEntropy,
            IntPtr pvReserved,
            IntPtr pPromptStruct,
            int dwFlags,
            out DATA_BLOB pDataOut);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr LocalFree(IntPtr hMem);
    }
}
