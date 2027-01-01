using System;
using System.IO;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>
    /// 阅读页右键「复制图片」：把页面上 &lt;img&gt; 的地址还原成本地图片字节。
    /// 只认页面自己改写过的两类地址：
    ///   · https://{docHost}/相对路径（ImageRewriter 把文档内图片改成的虚拟域名）
    ///   · data:image/...;base64,...
    /// 远程地址不联网抓取（阅读页 CSP 本来也只放行本机虚拟域名与 data:）。
    /// </summary>
    public static class ImageCopySource
    {
        /// <summary>单张可复制图片的大小上限。</summary>
        public const long MaxImageBytes = 64L * 1024 * 1024;

        /// <summary>
        /// 把页面里的图片地址解析成文档目录内的本地文件路径；解析不了或文件不存在返回 null。
        /// docHost 是当前文档映射的虚拟域名（如 md-doc.local / md1.local / epub 虚拟域名）。
        /// </summary>
        public static string ResolveLocalFile(string sourceUri, string docHost, string baseDir)
        {
            if (string.IsNullOrWhiteSpace(sourceUri)) return null;
            string text = sourceUri.Trim();

            if (text.StartsWith("data:", StringComparison.OrdinalIgnoreCase)) return null;

            if (!Uri.TryCreate(text, UriKind.Absolute, out Uri uri))
            {
                return TryResolveUnderBase(text, baseDir);
            }
            if (uri.IsFile)
            {
                if (!string.IsNullOrEmpty(uri.Host) && !string.Equals(uri.Host, "localhost", StringComparison.OrdinalIgnoreCase))
                    return null;
                string local = uri.LocalPath;
                if (string.IsNullOrWhiteSpace(local) || !File.Exists(local)) return null;
                return Path.GetFullPath(local);
            }
            if (!string.IsNullOrWhiteSpace(docHost) && string.Equals(uri.Host, docHost.Trim(), StringComparison.OrdinalIgnoreCase))
            {
                string relative;
                try { relative = Uri.UnescapeDataString(uri.AbsolutePath ?? string.Empty); }
                catch (UriFormatException) { return null; }
                return TryResolveUnderBase(relative.TrimStart('/'), baseDir);
            }
            return null;
        }

        /// <summary>解出 data:image/...;base64,... 的字节；不是 data URI、格式不对或过大返回 null。</summary>
        public static byte[] DecodeDataUri(string sourceUri)
        {
            if (string.IsNullOrWhiteSpace(sourceUri)) return null;
            string text = sourceUri.Trim();
            if (!text.StartsWith("data:", StringComparison.OrdinalIgnoreCase)) return null;
            int comma = text.IndexOf(',');
            if (comma < 0) return null;

            string meta = text.Substring(5, comma - 5);
            string payload = text.Substring(comma + 1);
            bool base64 = meta.IndexOf(";base64", StringComparison.OrdinalIgnoreCase) >= 0;

            try
            {
                if (base64)
                {
                    // 先按长度粗算一下，别为超大 data URI 先分配一大块内存
                    if (payload.Length > (MaxImageBytes / 3) * 4 + 8) return null;
                    byte[] bytes = Convert.FromBase64String(payload);
                    if (bytes.Length == 0 || bytes.Length > MaxImageBytes) return null;
                    return bytes;
                }
                byte[] plain = Encoding.UTF8.GetBytes(Uri.UnescapeDataString(payload));
                if (plain.Length == 0 || plain.Length > MaxImageBytes) return null;
                return plain;
            }
            catch (Exception ex) when (ex is FormatException || ex is UriFormatException || ex is ArgumentException || ex is OutOfMemoryException)
            {
                return null;
            }
        }

        private static string TryResolveUnderBase(string relative, string baseDir)
        {
            if (string.IsNullOrWhiteSpace(relative) || string.IsNullOrWhiteSpace(baseDir)) return null;
            string full = ImagePathResolver.Resolve(relative, baseDir);
            if (full == null) return null;
            if (!ImagePathResolver.IsUnderRoot(full, baseDir)) return null;
            return File.Exists(full) ? full : null;
        }
    }
}
