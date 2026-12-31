using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 编辑态的图片落盘。纯逻辑，不引用 WPF。
    ///
    /// 图片先落在 %TEMP%\MdViewer\drafts\&lt;draft-id&gt;\assets\，
    /// 保存 / 另存为时整目录搬到目标文档旁边的 &lt;文档名&gt;.assets\。
    /// 所有文件写入都走 AtomicFile，不在磁盘上留半张图。
    /// </summary>
    public static class ImageStore
    {
        private static readonly string[] SafeExtensions =
        {
            ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"
        };

        private static readonly Regex DraftIdPattern =
            new Regex(@"^[A-Za-z0-9_-]{1,64}$", RegexOptions.Compiled);

        private static readonly Regex SequenceTail =
            new Regex(@"-(\d{3})$", RegexOptions.Compiled);

        private static readonly Regex ImgTag = new Regex(@"<img\b[^>]*>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex ImgSrc = new Regex(
            @"\bsrc\s*=\s*(?<q>[""'])(?<v>[^""']*)\k<q>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly string[] ReservedNames =
        {
            "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5",
            "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4",
            "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
        };

        /// <summary>草稿根目录。所有草稿 id 都拼在它下面，越界路径一律拒绝。</summary>
        public static string DraftRoot
        {
            get { return Path.Combine(Path.GetTempPath(), "MdViewer", "drafts"); }
        }

        /// <summary>每次进入编辑态发一个新号；只含字母数字、连字符、下划线。</summary>
        public static string NewDraftId()
        {
            return Guid.NewGuid().ToString("N");
        }

        /// <summary>只放行常见的位图格式；svg 能带脚本，绝不接受。</summary>
        public static bool IsSafeImageExtension(string ext)
        {
            string value = NormalizeExtension(ext);
            if (value.Length == 0) return false;
            foreach (string candidate in SafeExtensions)
            {
                if (string.Equals(candidate, value, StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }

        /// <summary>
        /// 写一张图片，返回给 md 用的相对路径（一律用 / 做分隔符）。
        /// docPathOrNull 有值 → 文档旁的 &lt;名&gt;.assets/；为空 → 草稿目录的 assets/。
        /// </summary>
        public static string SaveImage(byte[] bytes, string extension, string docPathOrNull, string draftId)
        {
            if (bytes == null || bytes.Length == 0)
                throw new ArgumentException("图片内容是空的，没法保存", nameof(bytes));
            if (bytes.Length > ImageRewriter.MaxInlineBytes)
                throw new ArgumentException("图片超过 8 MB，请先压缩再插入", nameof(bytes));

            string ext = NormalizeExtension(extension);
            if (!IsSafeImageExtension(ext))
                throw new ArgumentException("只支持 png、jpg、jpeg、gif、bmp、webp 图片，其它格式放不进来", nameof(extension));

            ValidateDraftId(draftId);

            string prefix;
            string dir;
            if (!string.IsNullOrWhiteSpace(docPathOrNull))
            {
                string fullDoc = Path.GetFullPath(docPathOrNull);
                string parent = Path.GetDirectoryName(fullDoc);
                if (string.IsNullOrEmpty(parent))
                    throw new ArgumentException("这份文档没有所在文件夹，图片不知道往哪放", nameof(docPathOrNull));

                string folder = FolderNameOf(fullDoc);
                prefix = folder + ".assets/";
                dir = Path.Combine(parent, folder + ".assets");
            }
            else
            {
                prefix = "assets/";
                dir = Path.Combine(DraftRoot, draftId, "assets");
            }

            dir = Path.GetFullPath(dir);
            if (!ImagePathResolver.IsUnderRoot(dir,
                    string.IsNullOrWhiteSpace(docPathOrNull) ? Path.Combine(DraftRoot, draftId) : Path.GetDirectoryName(Path.GetFullPath(docPathOrNull))))
                throw new InvalidOperationException("图片目录跑出了允许的文件夹，已停止保存");

            Directory.CreateDirectory(dir);

            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss");
            string name = null;
            string full = null;
            for (int i = 0; i < 1000; i++)
            {
                string candidate = "paste-" + stamp + (i == 0 ? string.Empty : "-" + i.ToString("D3")) + ext;
                string candidateFull = Path.Combine(dir, candidate);
                if (!ImagePathResolver.IsUnderRoot(candidateFull, dir))
                    throw new InvalidOperationException("图片文件名不合法，已停止保存");
                if (!File.Exists(candidateFull))
                {
                    name = candidate;
                    full = candidateFull;
                    break;
                }
            }
            if (name == null)
                throw new IOException("这一秒里同一张图插了太多次，请稍等一秒再试");

            AtomicFile.WriteAllBytes(full, bytes, false);
            return prefix + name;
        }

        /// <summary>
        /// 把草稿图片搬到目标文档旁边。返回「旧相对路径 → 新相对路径」，
        /// 调用方拿它替换 md 里的图片链接。
        /// </summary>
        public static Dictionary<string, string> PromoteDraftAssets(string draftId, string targetMdPath, bool cleanupSource = true)
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            ValidateDraftId(draftId);
            if (string.IsNullOrWhiteSpace(targetMdPath))
                throw new ArgumentException("还没选好要保存到哪里", nameof(targetMdPath));

            string sourceDir = Path.GetFullPath(Path.Combine(DraftRoot, draftId, "assets"));
            if (!Directory.Exists(sourceDir)) return map;
            if (!ImagePathResolver.IsUnderRoot(sourceDir, Path.GetFullPath(Path.Combine(DraftRoot, draftId))))
                throw new InvalidOperationException("草稿目录不在允许的位置，已停止搬运");

            string fullTarget = Path.GetFullPath(targetMdPath);
            string targetParent = Path.GetDirectoryName(fullTarget);
            if (string.IsNullOrEmpty(targetParent))
                throw new ArgumentException("保存位置没有文件夹", nameof(targetMdPath));

            string folder = FolderNameOf(fullTarget);
            string targetDir = Path.GetFullPath(Path.Combine(targetParent, folder + ".assets"));
            if (!ImagePathResolver.IsUnderRoot(targetDir, targetParent))
                throw new InvalidOperationException("目标图片目录跑出了文档所在文件夹，已停止搬运");

            Directory.CreateDirectory(targetDir);

            foreach (string source in Directory.GetFiles(sourceDir))
            {
                if (!ImagePathResolver.IsUnderRoot(Path.GetFullPath(source), sourceDir))
                    throw new InvalidOperationException("草稿里有不该出现的图片，已停止搬运");

                string name = Path.GetFileName(source);
                if (!IsSafeImageExtension(Path.GetExtension(name)))
                    continue;   // 草稿里混进了别的东西：留着，但不写进文档

                string destName = FreeName(targetDir, name);
                string dest = Path.Combine(targetDir, destName);
                if (!ImagePathResolver.IsUnderRoot(dest, targetDir))
                    throw new InvalidOperationException("目标图片路径不合法，已停止搬运");

                AtomicFile.WriteAllBytes(dest, File.ReadAllBytes(source), false);
                map["assets/" + name.Replace('\\', '/')] = folder + ".assets/" + destName;
            }

            if (cleanupSource) CleanupDraft(draftId);
            return map;
        }

        /// <summary>删掉一个草稿目录（保存成功、或者放弃编辑时调用）。</summary>
        public static void CleanupDraft(string draftId)
        {
            // 没进过编辑态就没有草稿；关窗清理时别因为这个报错
            if (string.IsNullOrEmpty(draftId)) return;
            ValidateDraftId(draftId);
            string dir = Path.GetFullPath(Path.Combine(DraftRoot, draftId));
            if (!ImagePathResolver.IsUnderRoot(dir, Path.GetFullPath(DraftRoot))) return;
            try
            {
                if (Directory.Exists(dir)) Directory.Delete(dir, true);
            }
            catch (Exception)
            {
                // Core 不引用主程序日志；草稿删不掉也不该打断保存
            }
        }

        /// <summary>
        /// 定期清理没人认领的草稿：超过 7 天的直接删，最多留最近 10 个。
        /// 程序启动和退出时各跑一次，草稿目录就不会无限长。
        /// </summary>
        public static int CleanupOldDrafts(int maxAgeDays = 7, int keep = 10, DateTime? now = null)
        {
            int removed = 0;
            string root = DraftRoot;
            if (!Directory.Exists(root)) return 0;

            DateTime reference = now ?? DateTime.Now;
            var entries = new List<KeyValuePair<string, DateTime>>();
            foreach (string dir in Directory.GetDirectories(root))
            {
                if (!ImagePathResolver.IsUnderRoot(dir, root)) continue;
                if (!DraftIdPattern.IsMatch(Path.GetFileName(dir))) continue;
                DateTime stamp = Directory.GetLastWriteTime(dir);
                string assetsDir = Path.Combine(dir, "assets");
                if (Directory.Exists(assetsDir))
                {
                    DateTime assetsStamp = Directory.GetLastWriteTime(assetsDir);
                    if (assetsStamp > stamp) stamp = assetsStamp;
                }
                entries.Add(new KeyValuePair<string, DateTime>(dir, stamp));
            }
            entries.Sort((a, b) => b.Value.CompareTo(a.Value));

            for (int i = 0; i < entries.Count; i++)
            {
                bool tooOld = (reference - entries[i].Value).TotalDays > maxAgeDays;
                if (!tooOld && i < keep) continue;
                try
                {
                    Directory.Delete(entries[i].Key, true);
                    removed++;
                }
                catch (Exception) { }
            }
            return removed;
        }

        /// <summary>
        /// 找一张已保存图片的实际位置。先看草稿，再看文档旁边；越界路径返回 null。
        /// 导出时用 ToDataUri 内联，导出物就不依赖这些临时文件了。
        /// </summary>
        public static string ResolveImagePath(string relativePath, string docPathOrNull, string draftId)
        {
            if (string.IsNullOrWhiteSpace(relativePath)) return null;
            string text = relativePath.Trim();
            if (text.IndexOf('%') >= 0)
            {
                try { text = Uri.UnescapeDataString(text); }
                catch (UriFormatException) { }
            }
            text = text.Replace('\\', '/');
            if (text.StartsWith("./", StringComparison.Ordinal)) text = text.Substring(2);
            if (ImagePathResolver.IsRemote(text) || text.StartsWith("/", StringComparison.Ordinal)) return null;
            if (!string.IsNullOrEmpty(draftId) && DraftIdPattern.IsMatch(draftId))
            {
                string draftBase = Path.GetFullPath(Path.Combine(DraftRoot, draftId));
                string draftFull = SafeCombine(draftBase, text);
                if (draftFull != null && File.Exists(draftFull)) return draftFull;
            }
            if (!string.IsNullOrWhiteSpace(docPathOrNull))
            {
                string parent = Path.GetDirectoryName(Path.GetFullPath(docPathOrNull));
                string docFull = SafeCombine(parent, text);
                if (docFull != null && File.Exists(docFull)) return docFull;
            }
            return null;
        }

        /// <summary>
        /// 预览 / 导出前把草稿里的 assets/ 图片换成 data: URI。
        /// 必须在 ImageRewriter.Rewrite 之前做 —— 草稿图片不在文档目录里，
        /// 先改写成虚拟域名就再也找不到了。导出物因此也不依赖临时目录。
        /// </summary>
        public static string InlineDraftImages(string html, string draftId)
        {
            if (string.IsNullOrEmpty(html) || string.IsNullOrEmpty(draftId)) return html;
            if (html.IndexOf("assets/", StringComparison.OrdinalIgnoreCase) < 0) return html;

            return ImgTag.Replace(html, match =>
            {
                string tag = match.Value;
                Match src = ImgSrc.Match(tag);
                if (!src.Success) return tag;

                string value = src.Groups["v"].Value;
                string trimmed = value.StartsWith("./", StringComparison.Ordinal) ? value.Substring(2) : value;
                if (!trimmed.StartsWith("assets/", StringComparison.OrdinalIgnoreCase)) return tag;

                string full = ResolveImagePath(trimmed, null, draftId);
                if (full == null) return tag;
                string data = ImageRewriter.ToDataUri(full);
                if (data == null) return tag;

                string quote = src.Groups["q"].Value;
                return tag.Substring(0, src.Index) + "src=" + quote + data + quote
                       + tag.Substring(src.Index + src.Length);
            });
        }

        /// <summary>
        /// 把草稿里的 assets/ 前缀换成目标文档自己的 &lt;名&gt;.assets/。
        /// 同时兼容 CommonMark 尖括号写法 ![](&lt;assets/...&gt;)、普通写法 ![](assets/...) 以及 HTML img src。
        /// </summary>
        public static string ReplaceAssetLinks(string markdown, IDictionary<string, string> map)
        {
            if (string.IsNullOrEmpty(markdown) || map == null || map.Count == 0) return markdown;
            string result = markdown;
            foreach (var pair in map)
            {
                if (string.IsNullOrEmpty(pair.Key) || string.IsNullOrEmpty(pair.Value)) continue;
                string keySlash = pair.Key.Replace('\\', '/');
                string keyBack = keySlash.Replace('/', '\\');
                string valSlash = pair.Value.Replace('\\', '/');
                bool needsAngle = valSlash.IndexOfAny(new[] { ' ', '(', ')', '\t' }) >= 0;
                string plainReplacement = needsAngle ? "](<" + valSlash + ">)" : "](" + valSlash + ")";

                foreach (string k in keySlash == keyBack ? new[] { keySlash } : new[] { keySlash, keyBack })
                {
                    result = result
                        .Replace("](<" + k + ">)", "](<" + valSlash + ">)")
                        .Replace("](" + k + ")", plainReplacement)
                        .Replace("src=\"" + k + "\"", "src=\"" + valSlash + "\"")
                        .Replace("src='" + k + "'", "src='" + valSlash + "'");
                }
            }
            return result;
        }

        private static string SafeCombine(string baseDir, string relative)
        {
            if (string.IsNullOrEmpty(baseDir)) return null;
            try
            {
                string full = Path.GetFullPath(Path.Combine(baseDir, relative.Replace('/', '\\')));
                return ImagePathResolver.IsUnderRoot(full, baseDir) ? full : null;
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NotSupportedException || ex is PathTooLongException)
            {
                return null;
            }
        }

        private static string FreeName(string dir, string name)
        {
            string candidate = Path.Combine(dir, name);
            if (!File.Exists(candidate)) return name;

            string extension = Path.GetExtension(name);
            string stem = Path.GetFileNameWithoutExtension(name);
            string baseStem = SequenceTail.Replace(stem, string.Empty);
            for (int i = 1; i < 1000; i++)
            {
                string next = baseStem + "-" + i.ToString("D3") + extension;
                if (!File.Exists(Path.Combine(dir, next))) return next;
            }
            // 真撞到一千次同名就换个随机尾巴，总比覆盖别人的图强
            return baseStem + "-" + Guid.NewGuid().ToString("N").Substring(0, 6) + extension;
        }

        internal static string FolderNameOf(string docPath)
        {
            string name = Path.GetFileNameWithoutExtension(docPath);
            if (string.IsNullOrWhiteSpace(name)) return "文档";
            var chars = Path.GetInvalidFileNameChars();
            var sb = new System.Text.StringBuilder(name.Length + 8);
            foreach (char ch in name)
            {
                sb.Append(Array.IndexOf(chars, ch) >= 0 ? '_' : ch);
            }
            string safe = sb.ToString().Trim(' ', '.');
            if (safe.Length == 0) return "文档";
            foreach (string reserved in ReservedNames)
            {
                if (string.Equals(safe, reserved, StringComparison.OrdinalIgnoreCase)) return "_" + safe;
            }
            return safe;
        }

        private static string NormalizeExtension(string ext)
        {
            if (string.IsNullOrWhiteSpace(ext)) return string.Empty;
            string value = ext.Trim().TrimStart('.').ToLowerInvariant();
            return value.Length == 0 ? string.Empty : "." + value;
        }

        private static void ValidateDraftId(string draftId)
        {
            if (string.IsNullOrEmpty(draftId) || !DraftIdPattern.IsMatch(draftId))
                throw new ArgumentException("草稿编号不合法，请重新进入编辑模式", nameof(draftId));
        }
    }
}
