using System;
using System.IO;
using System.Reflection;

namespace MdViewer.Core
{
    /// <summary>内嵌资源（CSS / JS）。禁止 CDN，也禁止读程序目录下的散文件。</summary>
    public static class Assets
    {
        private static readonly Lazy<string> CssLazy = new Lazy<string>(() => Load("MdViewer.Core.Assets.style.css", "style.css"));
        private static readonly Lazy<string> JsLazy = new Lazy<string>(() => Load("MdViewer.Core.Assets.app.js", "app.js"));

        public static string StyleCss => CssLazy.Value;
        public static string AppJs => JsLazy.Value;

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
            using (var reader = new StreamReader(stream, System.Text.Encoding.UTF8))
                return reader.ReadToEnd();
        }
    }
}
