using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>
    /// 第三方渲染库（KaTeX / Mermaid / highlight.js）的落地与版本管理。
    ///
    /// 为什么不直接内联进 HTML：这三个加起来 3.2MB，内联会让**每一篇**文档的页面都背上 3MB，
    /// 而绝大多数文档里既没有公式也没有图表。所以走「内嵌资源 → 首次运行释放到缓存目录 →
    /// 页面按 <c>&lt;script src&gt;</c> 按需加载」，整个过程仍然零联网。
    ///
    /// 缓存目录已经映射到 <c>https://mdviewer.tmp</c>，所以释放出来的文件同源可用，
    /// 不用再开第二个虚拟域名，CSP 也只需要放行这一个源。
    /// </summary>
    public static class VendorAssets
    {
        /// <summary>
        /// 资源的版本标识。内容有更新就改这个值，下次启动会自动重写一遍缓存目录。
        /// （改版本号是唯一的失效手段 —— 比逐个文件比对哈希便宜得多。）
        /// </summary>
        public const string Version = "mermaid-11.4.1_vditor-4.0.1-trim3_svg-pan-zoom-3.6.1";

        private const string ResourcePrefix = "vendor:";

        /// <summary>
        /// 把内嵌的第三方资源释放到 <c>&lt;cacheDir&gt;\vendor</c>，返回该目录；失败返回 null。
        /// 版本一致且关键文件齐全就直接返回；缺文件时自动补全修复，不盲目整目录删除导致双实例互相踩锁。
        /// </summary>
        public static string Ensure(string cacheDir)
        {
            if (string.IsNullOrWhiteSpace(cacheDir)) return null;

            string target = Path.Combine(cacheDir, "vendor");
            string marker = Path.Combine(target, "version.txt");

            try
            {
                if (File.Exists(marker) && File.ReadAllText(marker).Trim() == Version && IsUsable(target))
                    return target;

                Directory.CreateDirectory(target);

                var assembly = typeof(VendorAssets).GetTypeInfo().Assembly;
                int written = 0;
                var createdDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                foreach (var resource in assembly.GetManifestResourceNames())
                {
                    if (!resource.StartsWith(ResourcePrefix, StringComparison.Ordinal)) continue;

                    string relative = resource.Substring(ResourcePrefix.Length)
                        .Replace('\\', Path.DirectorySeparatorChar)
                        .Replace('/', Path.DirectorySeparatorChar);
                    if (relative.Length == 0) continue;

                    string dest = Path.Combine(target, relative);
                    string dir = Path.GetDirectoryName(dest);
                    if (!string.IsNullOrEmpty(dir) && createdDirs.Add(dir)) Directory.CreateDirectory(dir);

                    using (var stream = assembly.GetManifestResourceStream(resource))
                    {
                        if (stream == null) continue;
                        WriteResourceAtomically(dest, stream);
                    }
                    written++;
                }

                if (written == 0) return null;

                // Vditor IR 动态按 ${cdn}/dist/js/mermaid/mermaid.min.js 加载图表库；
                // 从已释放的 vendor/mermaid/mermaid.min.js 同步一份过去，exe 不多占 1 字节。
                string srcMermaid = Path.Combine(target, "mermaid", "mermaid.min.js");
                string vditorMermaid = Path.Combine(target, "vditor", "dist", "js", "mermaid", "mermaid.min.js");
                if (File.Exists(srcMermaid))
                {
                    string mDir = Path.GetDirectoryName(vditorMermaid);
                    if (!string.IsNullOrEmpty(mDir)) Directory.CreateDirectory(mDir);
                    CopyFileAtomically(srcMermaid, vditorMermaid);
                }

                AtomicFile.WriteAllText(marker, Version, false);
                return target;
            }
            catch (Exception)
            {
                // 如果另一实例刚释放完且目录可用，直接复用
                if (IsUsable(target)) return target;
                return null;
            }
        }

        private static void WriteResourceAtomically(string dest, Stream stream)
        {
            string tmp = dest + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var file = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
                    stream.CopyTo(file);
                try { File.Move(tmp, dest, true); }
                catch (IOException)
                {
                    // 另一实例正读同一个目标文件时忽略覆盖，保留已存在的完整文件
                    if (!File.Exists(dest)) throw;
                }
            }
            finally
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch (Exception) { }
            }
        }

        private static void CopyFileAtomically(string source, string dest)
        {
            string tmp = dest + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.Copy(source, tmp, true);
                try { File.Move(tmp, dest, true); }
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

        /// <summary>校验释放是否完整（少一个文件就让调用方别声称支持数学/图表/IR）。</summary>
        public static bool IsUsable(string vendorDir)
        {
            if (string.IsNullOrWhiteSpace(vendorDir) || !Directory.Exists(vendorDir)) return false;
            try
            {
                return File.Exists(Path.Combine(vendorDir, "vditor", "dist", "js", "katex", "katex.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "js", "katex", "katex.min.css"))
                    && File.Exists(Path.Combine(vendorDir, "mermaid", "mermaid.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "svg-pan-zoom", "svg-pan-zoom.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "js", "mermaid", "mermaid.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "js", "highlight.js", "highlight.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "index.min.js"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "index.css"))
                    && File.Exists(Path.Combine(vendorDir, "vditor", "dist", "js", "lute", "lute.min.js"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        /// <summary>内嵌资源清单（自检与测试用）。</summary>
        public static List<string> ListResources()
        {
            var names = new List<string>();
            var assembly = typeof(VendorAssets).GetTypeInfo().Assembly;
            foreach (var resource in assembly.GetManifestResourceNames())
            {
                if (resource.StartsWith(ResourcePrefix, StringComparison.Ordinal))
                    names.Add(resource.Substring(ResourcePrefix.Length).Replace('\\', '/'));
            }
            names.Sort(StringComparer.OrdinalIgnoreCase);
            return names;
        }
    }
}
