using System;
using System.IO;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// Word（.docx / altChunk）导出前处理：
    /// 把页面里的本地相对路径图片（png/jpg/jpeg/gif/webp/bmp）读取并内联为 Base64 data URI，
    /// 这样 .docx 挪到没有原图目录的机器上离线打开也不会丢图。
    /// 只处理导出快照 HTML 字符串，不影响阅读态 DOM 与无脚本 HTML 导出。
    /// </summary>
    public static class ExportMediaInliner
    {
        /// <summary>单张图片内联上限（超过则保留原相对路径，避免 .docx 过大）。</summary>
        public const long MaxImageBytes = 20L * 1024 * 1024;

        private static readonly Regex ImgSrcRegex = new Regex(
            "(<img\\b[^>]*?\\bsrc\\s*=\\s*)([\"'])(.*?)\\2",
            RegexOptions.IgnoreCase | RegexOptions.Compiled | RegexOptions.Singleline);

        public static string InlineLocalImages(string html, string baseDir)
        {
            if (string.IsNullOrEmpty(html)) return html;
            return ImgSrcRegex.Replace(html, match =>
            {
                string prefix = match.Groups[1].Value;
                string quote = match.Groups[2].Value;
                string src = match.Groups[3].Value;
                string dataUri = TryBuildDataUri(src, baseDir);
                if (dataUri == null) return match.Value;
                return prefix + quote + dataUri + quote;
            });
        }

        /// <summary>把单个 src 解析成本地文件并生成 data URI；不是本地图片 / 不存在 / 超限时返回 null。</summary>
        public static string TryBuildDataUri(string src, string baseDir)
        {
            if (string.IsNullOrWhiteSpace(src)) return null;
            // 完整 HTML 实体解码（含 &#x2e; 等数字实体），再做边界与协议校验
            string value = System.Net.WebUtility.HtmlDecode(src.Trim());
            if (string.IsNullOrWhiteSpace(value)) return null;
            if (value.StartsWith("data:", StringComparison.OrdinalIgnoreCase)) return null;
            if (ImagePathResolver.IsRemote(value) && !value.StartsWith("file:", StringComparison.OrdinalIgnoreCase))
                return null;
            if (SafeLocalPath.LooksLikeUncOrDevice(value)) return null;

            // 图片必须落在文档目录 baseDir 内（含 file:/// 绝对地址），拒绝目录外与 UNC
            if (string.IsNullOrWhiteSpace(baseDir) || SafeLocalPath.LooksLikeUncOrDevice(baseDir)) return null;

            string localPath;
            if (value.StartsWith("file:", StringComparison.OrdinalIgnoreCase))
            {
                try
                {
                    var uri = new Uri(value, UriKind.Absolute);
                    if (!uri.IsFile) return null;
                    if (!string.IsNullOrEmpty(uri.Host) && !string.Equals(uri.Host, "localhost", StringComparison.OrdinalIgnoreCase))
                        return null;
                    localPath = uri.LocalPath;
                }
                catch (Exception) { return null; }
            }
            else
            {
                string rel = value;
                int cut = rel.IndexOfAny(new[] { '#', '?' });
                if (cut >= 0) rel = rel.Substring(0, cut);
                if (!SafeLocalPath.TryResolveUnderRoot(rel, baseDir, out localPath)) return null;
            }

            if (string.IsNullOrEmpty(localPath) || SafeLocalPath.LooksLikeUncOrDevice(localPath)) return null;
            if (!ImagePathResolver.IsUnderRoot(localPath, baseDir)) return null;
            if (!File.Exists(localPath)) return null;
            string mime = MimeFor(localPath);
            if (mime == null) return null;

            try
            {
                var info = new FileInfo(localPath);
                if (info.Length <= 0 || info.Length > MaxImageBytes) return null;
                byte[] bytes = File.ReadAllBytes(localPath);
                return "data:" + mime + ";base64," + Convert.ToBase64String(bytes);
            }
            catch (Exception)
            {
                return null;
            }
        }

        public static string MimeFor(string path)
        {
            switch ((Path.GetExtension(path) ?? string.Empty).ToLowerInvariant())
            {
                case ".png": return "image/png";
                case ".jpg":
                case ".jpeg": return "image/jpeg";
                case ".gif": return "image/gif";
                case ".webp": return "image/webp";
                case ".bmp": return "image/bmp";
                default: return null;
            }
        }
    }
}
