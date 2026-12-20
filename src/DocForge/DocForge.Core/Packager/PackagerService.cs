using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using DocForge.Core.Config;

namespace DocForge.Core.Packager
{
    /// <summary>发布包打包请求（F-07）。</summary>
    public sealed class PackRequest
    {
        /// <summary>当前待交付的发布目录（只读）。</summary>
        public string CurrentDir { get; set; } = string.Empty;
        /// <summary>上一版基线目录（可为空；为空时全部文件记为 Added）。</summary>
        public string BaselineDir { get; set; } = string.Empty;
        /// <summary>输出 zip 路径；为空时输出到当前目录的上级目录，命名 Release-&lt;名称&gt;-&lt;时间&gt;.zip。</summary>
        public string OutputZipPath { get; set; } = string.Empty;
        public string ReleaseName { get; set; } = string.Empty;
    }

    /// <summary>发布包打包结果。</summary>
    public sealed class PackResult
    {
        public string OutputZipPath { get; set; } = string.Empty;
        public string ReleaseName { get; set; } = string.Empty;
        public ReleaseManifest Manifest { get; set; } = new ReleaseManifest();
        public int AddedCount { get; set; }
        public int ModifiedCount { get; set; }
        public int DeletedCount { get; set; }
        public int UnchangedCount { get; set; }
        public List<string> Warnings { get; set; } = new List<string>();
        public long DurationMs { get; set; }
    }

    /// <summary>F-07 基线对比器：按相对路径对比两个发布目录，输出新增/修改/删除清单（未变化项不列出）。</summary>
    public sealed class BaselineDiffer : IBaselineDiffer
    {
        public IReadOnlyList<BaselineDiffItem> Compare(string baselineDir, string currentDir)
        {
            return CompareCore(baselineDir, currentDir, out _);
        }

        internal static List<BaselineDiffItem> CompareCore(string baselineDir, string currentDir, out int unchangedCount)
        {
            unchangedCount = 0;
            if (string.IsNullOrWhiteSpace(currentDir)) throw new ArgumentException("当前发布目录不能为空。");
            if (!Directory.Exists(currentDir)) throw new DirectoryNotFoundException("当前发布目录不存在：" + currentDir);

            bool hasBaseline = !string.IsNullOrWhiteSpace(baselineDir);
            if (hasBaseline && !Directory.Exists(baselineDir))
                throw new DirectoryNotFoundException("基线目录不存在：" + baselineDir);

            var currentFiles = EnumerateRelativeFiles(currentDir);
            var baselineFiles = hasBaseline
                ? EnumerateRelativeFiles(baselineDir)
                : new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

            var allKeys = new HashSet<string>(currentFiles.Keys, StringComparer.OrdinalIgnoreCase);
            allKeys.UnionWith(baselineFiles.Keys);

            var items = new List<BaselineDiffItem>();
            foreach (string rel in allKeys.OrderBy(k => k, StringComparer.OrdinalIgnoreCase))
            {
                bool inCurrent = currentFiles.TryGetValue(rel, out string curPath);
                bool inBaseline = baselineFiles.TryGetValue(rel, out string oldPath);

                if (inCurrent && !inBaseline)
                {
                    items.Add(new BaselineDiffItem
                    {
                        RelativePath = rel,
                        ChangeKind = "Added",
                        OldSha256 = string.Empty,
                        NewSha256 = FileHasher.Sha256Hex(curPath),
                        SizeBytes = new FileInfo(curPath).Length
                    });
                }
                else if (!inCurrent && inBaseline)
                {
                    items.Add(new BaselineDiffItem
                    {
                        RelativePath = rel,
                        ChangeKind = "Deleted",
                        OldSha256 = FileHasher.Sha256Hex(oldPath),
                        NewSha256 = string.Empty,
                        SizeBytes = 0
                    });
                }
                else
                {
                    string newHash = FileHasher.Sha256Hex(curPath);
                    string oldHash = FileHasher.Sha256Hex(oldPath);
                    if (string.Equals(newHash, oldHash, StringComparison.OrdinalIgnoreCase))
                    {
                        unchangedCount++;
                        continue;
                    }
                    items.Add(new BaselineDiffItem
                    {
                        RelativePath = rel,
                        ChangeKind = "Modified",
                        OldSha256 = oldHash,
                        NewSha256 = newHash,
                        SizeBytes = new FileInfo(curPath).Length
                    });
                }
            }
            return items;
        }

        /// <summary>递归枚举目录文件，key 为 / 分隔的相对路径。</summary>
        internal static Dictionary<string, string> EnumerateRelativeFiles(string rootDir)
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string root = Path.GetFullPath(rootDir);
            var pending = new Stack<string>();
            pending.Push(root);
            while (pending.Count > 0)
            {
                string dir = pending.Pop();
                IEnumerable<string> files;
                IEnumerable<string> subDirs;
                try
                {
                    files = Directory.EnumerateFiles(dir);
                    subDirs = Directory.EnumerateDirectories(dir);
                }
                catch (Exception ex) when (ex is UnauthorizedAccessException || ex is IOException || ex is DirectoryNotFoundException)
                {
                    AuditLog.Warn($"枚举发布目录时跳过不可访问目录 {dir}: {ex.Message}");
                    continue;
                }
                foreach (string file in files)
                {
                    try
                    {
                        string rel = Path.GetRelativePath(root, file).Replace('\\', '/');
                        if (rel.StartsWith("../", StringComparison.Ordinal) || rel == "..") continue;
                        map[rel] = file;
                    }
                    catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
                    {
                        AuditLog.Warn($"枚举文件失败，已跳过 {file}: {ex.Message}");
                    }
                }
                foreach (string sub in subDirs)
                {
                    // 不跟随符号链接/联接，避免循环或越界读取
                    try
                    {
                        var attr = File.GetAttributes(sub);
                        if ((attr & FileAttributes.ReparsePoint) != 0) continue;
                    }
                    catch (Exception) { continue; }
                    pending.Push(sub);
                }
            }
            return map;
        }
    }

    internal static class FileHasher
    {
        public static string Sha256Hex(string path)
        {
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                byte[] hash = SHA256.HashData(fs);
                var sb = new StringBuilder(hash.Length * 2);
                foreach (byte b in hash) sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }

        public static string Sha256Hex(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
    }

    /// <summary>F-07 发布包打包器：current 目录 → 规范命名 zip（含 files/、manifest.json、SHA256SUMS.txt、部署/回滚签收单）。</summary>
    public sealed class ReleaseZipper : IReleaseZipper
    {
        public const string FilesPrefix = "files/";
        public const string ChecksumsEntryName = "SHA256SUMS.txt";
        public const string ManifestEntryName = "manifest.json";
        public const string ChecklistEntryName = "DEPLOY-CHECKLIST.md";

        public string Pack(string currentDir, string outputZipPath, ReleaseManifest manifest)
        {
            if (string.IsNullOrWhiteSpace(currentDir)) throw new ArgumentException("当前发布目录不能为空。");
            if (!Directory.Exists(currentDir)) throw new DirectoryNotFoundException("当前发布目录不存在：" + currentDir);
            if (string.IsNullOrWhiteSpace(outputZipPath)) throw new ArgumentException("输出 zip 路径不能为空。");
            if (manifest == null) throw new ArgumentNullException(nameof(manifest));

            string fullCurrent = Path.GetFullPath(currentDir);
            string fullOutput = Path.GetFullPath(outputZipPath);
            string outDir = Path.GetDirectoryName(fullOutput);
            if (!string.IsNullOrEmpty(outDir)) Directory.CreateDirectory(outDir);

            string currentWithSep = fullCurrent.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (fullOutput.StartsWith(currentWithSep, StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("输出 zip 不能位于当前发布目录内，请选择目录外的路径：" + fullOutput);

            // 先枚举文件再创建临时 zip，避免临时文件被自身打包
            var files = BaselineDiffer.EnumerateRelativeFiles(fullCurrent)
                .OrderBy(kv => kv.Key, StringComparer.OrdinalIgnoreCase)
                .ToList();

            Directory.CreateDirectory(Path.GetDirectoryName(fullOutput) ?? ".");
            string tmp = fullOutput + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                using (var zip = new ZipArchive(fs, ZipArchiveMode.Create))
                {
                    var checksums = new StringBuilder();
                    foreach (var kv in files)
                    {
                        string entryName = FilesPrefix + kv.Key;
                        string hash = FileHasher.Sha256Hex(kv.Value);
                        checksums.Append(hash).Append("  ").Append(entryName).Append('\n');

                        var entry = zip.CreateEntry(entryName, CompressionLevel.Optimal);
                        try
                        {
                            entry.LastWriteTime = new DateTimeOffset(File.GetLastWriteTime(kv.Value));
                        }
                        catch { }
                        using (var input = new FileStream(kv.Value, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                        using (var output = entry.Open())
                        {
                            input.CopyTo(output);
                        }
                    }

                    WriteTextEntry(zip, ChecksumsEntryName, checksums.ToString());
                    string manifestJson = JsonSerializer.Serialize(manifest, DocForgeJsonContext.Default.ReleaseManifest);
                    WriteTextEntry(zip, ManifestEntryName, manifestJson);
                    WriteTextEntry(zip, ChecklistEntryName, PackagerService.BuildDeployChecklist(manifest));
                }

                File.Move(tmp, fullOutput, true);
                return fullOutput;
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        private static void WriteTextEntry(ZipArchive zip, string entryName, string text)
        {
            var entry = zip.CreateEntry(entryName, CompressionLevel.Optimal);
            using (var stream = entry.Open())
            using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
                writer.Write(text ?? string.Empty);
        }
    }

    /// <summary>F-07 打包编排：对比 → 生成 manifest → 打 zip（含校验清单与签收单）。</summary>
    public static class PackagerService
    {
        public static string SafeFileToken(string text)
        {
            string s = (text ?? string.Empty).Trim();
            if (s.Length == 0) s = "Release";
            foreach (char ch in Path.GetInvalidFileNameChars()) s = s.Replace(ch, '-');
            s = s.Replace(' ', '-');
            while (s.Contains("--")) s = s.Replace("--", "-");
            s = s.Trim('-', '.');
            if (s.Length == 0) s = "Release";
            if (s.Length > 60) s = s.Substring(0, 60).Trim('-', '.');
            return s;
        }

        public static PackResult Pack(PackRequest request, CancellationToken ct = default)
        {
            if (request == null) throw new ArgumentNullException(nameof(request));
            if (string.IsNullOrWhiteSpace(request.CurrentDir))
                throw new ArgumentException("请指定当前发布目录。");

            var sw = Stopwatch.StartNew();
            string currentFull = Path.GetFullPath(request.CurrentDir);
            if (!Directory.Exists(currentFull))
                throw new DirectoryNotFoundException("当前发布目录不存在：" + currentFull);

            string releaseName = string.IsNullOrWhiteSpace(request.ReleaseName)
                ? Path.GetFileName(currentFull.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar))
                : request.ReleaseName.Trim();
            if (string.IsNullOrWhiteSpace(releaseName))
                releaseName = "Release";

            string baseline = string.IsNullOrWhiteSpace(request.BaselineDir) ? string.Empty : Path.GetFullPath(request.BaselineDir);
            if (baseline.Length > 0 && !Directory.Exists(baseline))
                throw new DirectoryNotFoundException("基线目录不存在：" + baseline);

            var manifest = new ReleaseManifest
            {
                ReleaseName = releaseName,
                GeneratedAtUtc = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ"),
                Items = BaselineDiffer.CompareCore(baseline, currentFull, out int unchanged)
            };

            ct.ThrowIfCancellationRequested();

            string outputZip = request.OutputZipPath;
            if (string.IsNullOrWhiteSpace(outputZip))
            {
                string parent = Path.GetDirectoryName(currentFull.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar)) ?? currentFull;
                outputZip = Path.Combine(parent, $"Release-{SafeFileToken(releaseName)}-{DateTime.Now:yyyyMMdd-HHmmss}.zip");
            }
            outputZip = Path.GetFullPath(outputZip);

            var zipper = new ReleaseZipper();
            string packed = zipper.Pack(currentFull, outputZip, manifest);

            sw.Stop();
            var result = new PackResult
            {
                OutputZipPath = packed,
                ReleaseName = releaseName,
                Manifest = manifest,
                UnchangedCount = unchanged,
                DurationMs = sw.ElapsedMilliseconds
            };
            foreach (var item in manifest.Items)
            {
                if (item.ChangeKind == "Added") result.AddedCount++;
                else if (item.ChangeKind == "Modified") result.ModifiedCount++;
                else if (item.ChangeKind == "Deleted") result.DeletedCount++;
            }
            try
            {
                AuditLog.RecordAction(
                    "PACK",
                    $"release={releaseName}, added={result.AddedCount}, modified={result.ModifiedCount}, deleted={result.DeletedCount}, unchanged={unchanged}, zip={packed}");
            }
            catch { }
            return result;
        }

        public static string BuildDeployChecklist(ReleaseManifest manifest)
        {
            manifest = manifest ?? new ReleaseManifest();
            int added = manifest.Items.Count(i => i.ChangeKind == "Added");
            int modified = manifest.Items.Count(i => i.ChangeKind == "Modified");
            int deleted = manifest.Items.Count(i => i.ChangeKind == "Deleted");

            var sb = new StringBuilder();
            sb.AppendLine("# 发布包部署与回滚签收单");
            sb.AppendLine();
            sb.AppendLine($"- 发布名称：{manifest.ReleaseName}");
            sb.AppendLine($"- 生成时间（UTC）：{manifest.GeneratedAtUtc}");
            sb.AppendLine($"- 文件变更：新增 {added} / 修改 {modified} / 删除 {deleted}（共 {manifest.Items.Count} 项）");
            sb.AppendLine("- 压缩包结构：`files/` 为发布文件本体，`SHA256SUMS.txt` 为校验清单，`manifest.json` 为机器可读变更清单，本文件为部署/回滚签收单。");
            sb.AppendLine();
            sb.AppendLine("## 一、变更文件清单");
            sb.AppendLine();
            if (manifest.Items.Count == 0)
            {
                sb.AppendLine("> 与上一版基线对比无文件变更（新增 0 / 修改 0 / 删除 0）。");
            }
            else
            {
                sb.AppendLine("| 变更 | 相对路径 | 大小（字节） | 旧 SHA-256 | 新 SHA-256 |");
                sb.AppendLine("| --- | --- | ---: | --- | --- |");
                foreach (var item in manifest.Items)
                {
                    string kind = item.ChangeKind switch
                    {
                        "Added" => "新增",
                        "Modified" => "修改",
                        "Deleted" => "删除",
                        _ => item.ChangeKind
                    };
                    sb.Append("| ").Append(kind)
                      .Append(" | `").Append(item.RelativePath.Replace("|", "\\|")).Append("`")
                      .Append(" | ").Append(item.SizeBytes)
                      .Append(" | ").Append(string.IsNullOrEmpty(item.OldSha256) ? "—" : "`" + item.OldSha256 + "`")
                      .Append(" | ").Append(string.IsNullOrEmpty(item.NewSha256) ? "—" : "`" + item.NewSha256 + "`")
                      .AppendLine(" |");
                }
            }
            sb.AppendLine();
            sb.AppendLine("## 二、部署步骤");
            sb.AppendLine();
            sb.AppendLine("1. 将本压缩包完整解压到临时目录，保持 `files/` 目录结构不变。");
            sb.AppendLine("2. 校验完整性：在解压目录执行 `sha256sum -c SHA256SUMS.txt`（Windows 可用 `Get-FileHash -Algorithm SHA256` 逐项与 `SHA256SUMS.txt` 比对）。");
            sb.AppendLine("3. 备份目标环境中的现有文件（建议保留上一版基线发布包，便于回滚）。");
            sb.AppendLine("4. 按下表/变更清单把 `files/` 下的新增与修改文件复制到目标目录；删除项请确认目标环境存在后再移除，并先在测试环境验证。");
            sb.AppendLine("5. 启动/抽查关键功能，确认版本与文件校验值一致后签收。");
            sb.AppendLine();
            sb.AppendLine("## 三、回滚步骤");
            sb.AppendLine();
            sb.AppendLine("1. 停止相关服务（如需）。");
            sb.AppendLine("2. 用部署前备份的上一版文件恢复被覆盖/删除的文件，或直接重新部署上一版基线发布包。");
            sb.AppendLine("3. 按上一版基线校验清单重新核对文件哈希。");
            sb.AppendLine("4. 重启服务并复核关键功能，记录回滚原因。");
            sb.AppendLine();
            sb.AppendLine("## 四、签收");
            sb.AppendLine();
            sb.AppendLine("| 角色 | 姓名 | 日期 | 备注 |");
            sb.AppendLine("| --- | --- | --- | --- |");
            sb.AppendLine("| 实施人 |  |  |  |");
            sb.AppendLine("| 复核人 |  |  |  |");
            sb.AppendLine("| 客户签收 |  |  |  |");
            return sb.ToString();
        }
    }
}
