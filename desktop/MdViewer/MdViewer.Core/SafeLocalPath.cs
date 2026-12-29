using System;
using System.IO;

namespace MdViewer.Core
{
    /// <summary>
    /// 「安全本地路径」共用校验：把文档目录下的相对路径解析成绝对路径，并要求落在 baseDir 内。
    /// 拒绝 UNC（\\ / // / %5C%5C / 双重编码）、盘符绝对路径、前导斜杠与 .. 目录逃逸。
    /// 纯字符串/路径运算，不触发 File.Exists 等磁盘或网络访问。
    /// </summary>
    public static class SafeLocalPath
    {
        public static bool TryResolveUnderRoot(string relative, string baseDir, out string fullPath)
        {
            fullPath = null;
            if (string.IsNullOrWhiteSpace(relative) || string.IsNullOrWhiteSpace(baseDir)) return false;
            if (LooksLikeUncOrDevice(baseDir)) return false;

            try
            {
                string decoded = relative.Trim();
                // 最多解码两轮，防止 %252e%252e 之类双重编码在后续环节被二次还原
                for (int i = 0; i < 2 && decoded.IndexOf('%') >= 0; i++)
                {
                    string next;
                    try { next = Uri.UnescapeDataString(decoded); }
                    catch (UriFormatException) { return false; }
                    if (string.Equals(next, decoded, StringComparison.Ordinal)) break;
                    decoded = next;
                }

                decoded = decoded.Trim();
                if (decoded.Length == 0 || IsUnsafeRelativeToken(decoded)) return false;

                string normalized = decoded.Replace('/', '\\');
                if (LooksLikeUncOrDevice(normalized) || Path.IsPathRooted(normalized)) return false;

                string root = Path.GetFullPath(baseDir);
                if (LooksLikeUncOrDevice(root)) return false;

                string candidate = Path.GetFullPath(Path.Combine(root, normalized));
                if (LooksLikeUncOrDevice(candidate)) return false;
                if (!ImagePathResolver.IsUnderRoot(candidate, root)) return false;

                fullPath = candidate;
                return true;
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
            {
                return false;
            }
        }

        public static bool LooksLikeUncOrDevice(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) return false;
            string t = text.Trim();
            return t.StartsWith("\\\\", StringComparison.Ordinal)
                || t.StartsWith("//", StringComparison.Ordinal)
                || t.StartsWith("\\\\?\\", StringComparison.Ordinal)
                || t.StartsWith("\\\\.\\", StringComparison.Ordinal);
        }

        private static bool IsUnsafeRelativeToken(string text)
        {
            if (text.Length == 0) return true;
            if (text[0] == '/' || text[0] == '\\') return true;
            if (text.Length >= 2 && char.IsLetter(text[0]) && text[1] == ':') return true;
            return LooksLikeUncOrDevice(text);
        }
    }
}
