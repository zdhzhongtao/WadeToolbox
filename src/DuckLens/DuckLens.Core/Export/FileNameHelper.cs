using System;
using System.IO;

namespace DuckLens.Core.Export
{
    /// <summary>导出文件名清洗与重名自动追加序号工具（绝不静默覆盖已有文件）。</summary>
    public static class FileNameHelper
    {
        private static readonly char[] InvalidChars = { '\\', '/', ':', '*', '?', '"', '<', '>', '|' };

        public static string Sanitize(string raw, string fallback = "query_result")
        {
            string s = raw ?? string.Empty;
            foreach (char ch in InvalidChars) s = s.Replace(ch, '_');
            s = s.Replace('\r', ' ').Replace('\n', ' ').Replace('\t', ' ').Trim(' ', '.');
            if (s.Length > 80) s = s.Substring(0, 80).TrimEnd(' ', '.');
            return s.Length == 0 ? fallback : s;
        }

        /// <summary>若目标路径已存在，自动追加 (1), (2)... 返回不存在的新完整路径。</summary>
        public static string ResolveUnique(string fullPath)
        {
            if (string.IsNullOrWhiteSpace(fullPath)) throw new ArgumentException("导出路径不能为空。", nameof(fullPath));
            if (!File.Exists(fullPath)) return fullPath;

            string dir = Path.GetDirectoryName(fullPath) ?? ".";
            string baseName = Path.GetFileNameWithoutExtension(fullPath);
            string ext = Path.GetExtension(fullPath);

            int index = 1;
            while (true)
            {
                string candidate = Path.Combine(dir, baseName + " (" + index++ + ")" + ext);
                if (!File.Exists(candidate)) return candidate;
            }
        }

        /// <summary>
        /// 将临时文件原子地落位到目标路径：ensureUnique=true 时绝不覆盖已有文件，
        /// 若并发下候选名被抢占则自动顺延下一个序号。
        /// </summary>
        public static string MoveToUnique(string tempPath, string targetPath, bool ensureUnique)
        {
            if (!ensureUnique)
            {
                File.Move(tempPath, targetPath, true);
                return targetPath;
            }

            string candidate = ResolveUnique(targetPath);
            for (int attempt = 0; attempt < 1000; attempt++)
            {
                try
                {
                    File.Move(tempPath, candidate, false);
                    return candidate;
                }
                catch (IOException) when (File.Exists(candidate))
                {
                    candidate = ResolveUnique(targetPath);
                }
            }
            throw new IOException("无法为导出文件分配未被占用的文件名：" + targetPath);
        }

        public static string DefaultExportName(string prefix, string extension)
        {
            string safePrefix = Sanitize(prefix, "DuckLens_Result");
            string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss");
            return safePrefix + "_" + stamp + extension;
        }
    }
}
