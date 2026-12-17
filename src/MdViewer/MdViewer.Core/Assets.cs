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
        private static readonly Lazy<string> CssLazy = new Lazy<string>(() => Load("MdViewer.Core.Assets.style.css", "style.css"));
        private static readonly Lazy<string> JsLazy = new Lazy<string>(() => Load("MdViewer.Core.Assets.app.js", "app.js"));
        private static readonly Lazy<string> VersionLazy = new Lazy<string>(ComputeAssetsVersion);

        public static string StyleCss => CssLazy.Value;
        public static string AppJs => JsLazy.Value;

        /// <summary>由 style.css + themes.css + app.js 内容生成的短哈希，用于外部静态资源缓存失效。</summary>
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
                AtomicFile.WriteAllText(Path.Combine(target, "style.css"), StyleCss ?? string.Empty, keepBackup: false);
                AtomicFile.WriteAllText(Path.Combine(target, "themes.css"), MarkdownThemes.Css ?? string.Empty, keepBackup: false);
                AtomicFile.WriteAllText(Path.Combine(target, "app.js"), AppJs ?? string.Empty, keepBackup: false);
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
                    && File.Exists(Path.Combine(assetsDir, "app.js"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static string ComputeAssetsVersion()
        {
            string combined = (StyleCss ?? string.Empty) + "\n---\n"
                + (MarkdownThemes.Css ?? string.Empty) + "\n---\n"
                + (AppJs ?? string.Empty);
            byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(combined));
            var sb = new StringBuilder(16);
            for (int i = 0; i < 8; i++) sb.Append(hash[i].ToString("x2"));
            return sb.ToString();
        }

        private static string Load(string exactName, string fallbackSuffix)
        {
            var assembly = typeof(Assets).GetTypeInfo().Assembly;
            Stream stream = assembly.GetManifestResourceStream(exactName);
            if (stream == null)
            {
                string suffix = "." + fallbackSuffix;
                foreach (var candidate in assembly.GetManifestResourceNames())
                {
                    if (candidate.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
                    {
                        stream = assembly.GetManifestResourceStream(candidate);
                        break;
                    }
                }
            }
            if (stream == null) return string.Empty;

            using (stream)
            using (var reader = new StreamReader(stream, Encoding.UTF8))
                return reader.ReadToEnd();
        }
    }
}
