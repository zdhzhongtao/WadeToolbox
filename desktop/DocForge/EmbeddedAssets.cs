using System;
using System.IO;
using System.Reflection;
using System.Text.Json;
using DocForge.Core.Config;

namespace DocForge
{
    public static class EmbeddedAssets
    {
        private const string MermaidResource = "DocForge.Assets.mermaid.min.js";
        private const string DefaultDotxResource = "DocForge.Templates.default.dotx";
        private const string DefaultManifestResource = "DocForge.Templates.template.json";

        public static string EnsureMermaidScript(string cacheDir)
        {
            if (string.IsNullOrWhiteSpace(cacheDir)) return null;
            string dir = Path.Combine(cacheDir, "mermaid");
            string dest = Path.Combine(dir, "mermaid.min.js");

            try
            {
                var asm = typeof(EmbeddedAssets).Assembly;
                using (var stream = asm.GetManifestResourceStream(MermaidResource))
                {
                    if (stream == null) return null;
                    Directory.CreateDirectory(dir);
                    if (File.Exists(dest) && new FileInfo(dest).Length == stream.Length)
                        return dest;

                    string tmp = dest + "." + Guid.NewGuid().ToString("N") + ".tmp";
                    using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                        stream.CopyTo(fs);
                    File.Move(tmp, dest, true);
                    return dest;
                }
            }
            catch (Exception ex)
            {
                AuditLog.Error("释放 mermaid.min.js 失败", ex);
                return File.Exists(dest) ? dest : null;
            }
        }

        public static TemplateEntry LoadBuiltInDefaultTemplate()
        {
            byte[] dotxBytes = ReadResourceBytes(DefaultDotxResource);
            byte[] manifestBytes = ReadResourceBytes(DefaultManifestResource);
            TemplateManifest manifest = null;

            if (manifestBytes != null && manifestBytes.Length > 0)
            {
                try
                {
                    manifest = JsonSerializer.Deserialize(manifestBytes, DocForgeJsonContext.Default.TemplateManifest);
                }
                catch (Exception ex)
                {
                    AuditLog.Error("解析内置 template.json 失败，改用默认配置", ex);
                }
            }

            return TemplateStore.CreateBuiltInDefault(dotxBytes, manifest);
        }

        private static byte[] ReadResourceBytes(string name)
        {
            var asm = typeof(EmbeddedAssets).Assembly;
            using (var stream = asm.GetManifestResourceStream(name))
            {
                if (stream == null) return null;
                using (var ms = new MemoryStream())
                {
                    stream.CopyTo(ms);
                    return ms.ToArray();
                }
            }
        }
    }
}
