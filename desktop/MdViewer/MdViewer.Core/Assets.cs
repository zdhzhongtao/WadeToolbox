using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>内嵌资源（CSS / JS）。禁止 CDN，也禁止读程序目录下的散文件。</summary>
    public static class Assets
    {
        private const string StyleExactName = "MdViewer.Core.Assets.style.css";
        private const string JsExactName = "MdViewer.Core.Assets.app.js";
        private const string EditorJsExactName = "MdViewer.Core.Assets.app-editor.js";
        private const string ExtrasJsExactName = "MdViewer.Core.Assets.app-extras.js";
        private const string ThemesExactName = "themes.json";

        private static readonly Lazy<string> CssLazy = new Lazy<string>(() => Load(StyleExactName, "style.css"));
        private static readonly Lazy<string> JsLazy = new Lazy<string>(() => Load(JsExactName, "app.js"));
        private static readonly Lazy<string> EditorJsLazy = new Lazy<string>(() => Load(EditorJsExactName, "app-editor.js"));
        private static readonly Lazy<string> ExtrasJsLazy = new Lazy<string>(() => Load(ExtrasJsExactName, "app-extras.js"));
        private static readonly Lazy<string> VersionLazy = new Lazy<string>(ComputeAssetsVersion);

        public static string StyleCss => CssLazy.Value;
        public static string AppJs => JsLazy.Value;
        public static string AppEditorJs => EditorJsLazy.Value;
        public static string AppExtrasJs => ExtrasJsLazy.Value;

        /// <summary>由 style.css + themes.json + app.js 原始字节流生成的短哈希，用于外部静态资源缓存失效，不触发大字符串常驻内存。</summary>
        public static string AssetsVersion => VersionLazy.Value;

        /// <summary>
        /// 把 style.css / themes.css / app.js 释放到 &lt;cacheDir&gt;\assets，供阅读器页面通过虚拟域
        /// 外链引用（避免每次打开文档都把 ~210KB 样式脚本重复内联写盘，同时让 Chromium 复用 V8 CodeCache）。
        /// 导出给他人看的 HTML 仍走内联路径，不依赖此目录。
        /// </summary>
        public static string EnsureExternal(string cacheDir)
        {
            if (string.IsNullOrWhiteSpace(cacheDir)) return null;

            string target = Path.Combine(cacheDir, "assets");
            string marker = Path.Combine(target, "version.txt");
            string expected = AssetsVersion;

            try
            {
                if (File.Exists(marker)
                    && string.Equals(File.ReadAllText(marker).Trim(), expected, StringComparison.Ordinal)
                    && IsExternalUsable(target))
                {
                    return target;
                }

                Directory.CreateDirectory(target);
                WriteResourceAtomically(Path.Combine(target, "style.css"), StyleExactName, "style.css");
                AtomicFile.WriteAllText(Path.Combine(target, "themes.css"), MarkdownThemes.Css ?? string.Empty, keepBackup: false);
                WriteResourceAtomically(Path.Combine(target, "app.js"), JsExactName, "app.js");
                WriteResourceAtomically(Path.Combine(target, "app-editor.js"), EditorJsExactName, "app-editor.js");
                WriteResourceAtomically(Path.Combine(target, "app-extras.js"), ExtrasJsExactName, "app-extras.js");
                AtomicFile.WriteAllText(marker, expected, keepBackup: false);
                return target;
            }
            catch (Exception)
            {
                return IsExternalUsable(target) ? target : null;
            }
        }

        /// <summary>检查外链静态资源目录是否齐全。</summary>
        public static bool IsExternalUsable(string assetsDir)
        {
            if (string.IsNullOrWhiteSpace(assetsDir) || !Directory.Exists(assetsDir)) return false;
            try
            {
                return File.Exists(Path.Combine(assetsDir, "style.css"))
                    && File.Exists(Path.Combine(assetsDir, "themes.css"))
                    && File.Exists(Path.Combine(assetsDir, "app.js"))
                    && File.Exists(Path.Combine(assetsDir, "app-editor.js"))
                    && File.Exists(Path.Combine(assetsDir, "app-extras.js"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static string ComputeAssetsVersion()
        {
            using (var hasher = IncrementalHash.CreateHash(HashAlgorithmName.SHA256))
            {
                byte[] buffer = new byte[4096];
                byte[] separator = { (byte)'\n', (byte)'-', (byte)'-', (byte)'-', (byte)'\n' };

                AppendResourceHash(hasher, StyleExactName, "style.css", buffer);
                hasher.AppendData(separator);
                AppendResourceHash(hasher, ThemesExactName, "themes.json", buffer);
                hasher.AppendData(separator);
                AppendResourceHash(hasher, JsExactName, "app.js", buffer);
                hasher.AppendData(separator);
                AppendResourceHash(hasher, EditorJsExactName, "app-editor.js", buffer);
                hasher.AppendData(separator);
                AppendResourceHash(hasher, ExtrasJsExactName, "app-extras.js", buffer);

                byte[] hash = hasher.GetHashAndReset();
                return Convert.ToHexString(hash, 0, 8).ToLowerInvariant();
            }
        }

        private static void AppendResourceHash(IncrementalHash hasher, string exactName, string fallbackSuffix, byte[] buffer)
        {
            using (Stream stream = OpenResourceStream(exactName, fallbackSuffix))
            {
                if (stream == null) return;
                int read;
                while ((read = stream.Read(buffer, 0, buffer.Length)) > 0)
                {
                    hasher.AppendData(buffer, 0, read);
                }
            }
        }

        private static void WriteResourceAtomically(string dest, string exactName, string fallbackSuffix)
        {
            using (Stream stream = OpenResourceStream(exactName, fallbackSuffix))
            {
                if (stream == null)
                {
                    AtomicFile.WriteAllText(dest, string.Empty, keepBackup: false);
                    return;
                }

                string tmp = dest + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try
                {
                    using (var file = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        byte[] buffer = new byte[8192];
                        int firstRead = stream.Read(buffer, 0, buffer.Length);
                        if (firstRead > 0)
                        {
                            int offset = 0;
                            if (firstRead >= 3 && buffer[0] == 0xEF && buffer[1] == 0xBB && buffer[2] == 0xBF)
                                offset = 3;
                            if (firstRead > offset)
                                file.Write(buffer, offset, firstRead - offset);

                            int read;
                            while ((read = stream.Read(buffer, 0, buffer.Length)) > 0)
                                file.Write(buffer, 0, read);
                        }
                    }

                    try
                    {
                        File.Move(tmp, dest, true);
                    }
                    catch (IOException)
                    {
                        if (!File.Exists(dest)) throw;
                    }
                }
                finally
                {
                    try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
                }
            }
        }

        private static Stream OpenResourceStream(string exactName, string fallbackSuffix)
        {
            var assembly = typeof(Assets).GetTypeInfo().Assembly;
            Stream stream = assembly.GetManifestResourceStream(exactName);
            if (stream != null) return stream;

            string suffix = "." + fallbackSuffix;
            foreach (var candidate in assembly.GetManifestResourceNames())
            {
                if (candidate.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
                    return assembly.GetManifestResourceStream(candidate);
            }
            return null;
        }

        private static string Load(string exactName, string fallbackSuffix)
        {
            Stream stream = OpenResourceStream(exactName, fallbackSuffix);
            if (stream == null) return string.Empty;

            using (stream)
            using (var reader = new StreamReader(stream, Encoding.UTF8))
                return reader.ReadToEnd();
        }
    }
}
