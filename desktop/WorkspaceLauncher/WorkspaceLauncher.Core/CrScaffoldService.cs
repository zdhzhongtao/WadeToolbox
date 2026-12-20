using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public enum CrScaffoldKind
    {
        CR,
        Issue,
        ProdCheck
    }

    public sealed class CrScaffoldRequest
    {
        public CrScaffoldKind Kind { get; set; } = CrScaffoldKind.CR;
        public string Number { get; set; } = string.Empty;
        public DateTime? Date { get; set; }
        /// <summary>可选：同时登记到 PersonalNote 的 _work\WorkspaceLauncher\。</summary>
        public bool RegisterToPersonalNote { get; set; }
        public string PersonalNoteVaultPath { get; set; } = string.Empty;
    }

    public sealed class CrScaffoldResult
    {
        public bool Success { get; set; }
        public string Message { get; set; } = string.Empty;
        public string DirectoryName { get; set; } = string.Empty;
        public string CreatedDirectory { get; set; } = string.Empty;
        public string NotePath { get; set; } = string.Empty;
        public string RegisteredNotePath { get; set; } = string.Empty;
        public IReadOnlyList<string> SubDirs { get; set; } = Array.Empty<string>();
        public List<string> Warnings { get; } = new List<string>();
    }

    /// <summary>
    /// 标准化 CR / Issue / ProdCheck 目录脚手架：只在项目配置的 crScaffold.workRoot 下创建，
    /// 使用固定模板生成排查记录 .md，绝不覆盖已有目录或文件。
    /// </summary>
    public static class CrScaffoldService
    {
        public const string DefaultPersonalNoteVault = @"C:\1A.Work\Tools.Document\PersonalNote";
        public const string NoteFileName = "排查记录.md";

        public static readonly IReadOnlyList<string> DefaultSubDirs = new[] { "Code", "Document", "Evidence" };

        public static string GetPrefix(CrScaffoldConfig config, CrScaffoldKind kind)
        {
            if (kind != CrScaffoldKind.CR) return kind == CrScaffoldKind.Issue ? "Issue" : "ProdCheck";
            string prefix = config?.Prefix?.Trim() ?? string.Empty;
            return prefix.Length > 0 ? prefix : "CR";
        }

        public static string GetKindLabel(CrScaffoldKind kind)
        {
            switch (kind)
            {
                case CrScaffoldKind.Issue: return "Issue";
                case CrScaffoldKind.ProdCheck: return "ProdCheck";
                default: return "CR";
            }
        }

        public static string BuildDirectoryName(CrScaffoldConfig config, CrScaffoldKind kind, string number, DateTime date)
        {
            string prefix = GetPrefix(config, kind);
            string num = (number ?? string.Empty).Trim();
            return $"{prefix}{num}.{date:yyyyMMdd}";
        }

        public static CrScaffoldResult Create(ProjectConfig project, CrScaffoldRequest request)
        {
            var result = new CrScaffoldResult();
            if (project == null)
            {
                result.Message = "项目为空。";
                return result;
            }
            if (request == null)
            {
                result.Message = "缺少脚手架参数。";
                return result;
            }

            CrScaffoldConfig config = project.CrScaffold;
            string workRoot = config?.WorkRoot?.Trim() ?? string.Empty;
            if (workRoot.Length == 0)
            {
                result.Message = "未配置 CR 脚手架根目录（crScaffold.workRoot），请先在项目配置中填写。";
                return result;
            }
            if (!ConfigValidator.IsAbsoluteLocalPath(workRoot))
            {
                result.Message = $"CR 脚手架根目录必须为本机绝对路径：{workRoot}";
                return result;
            }

            string number = (request.Number ?? string.Empty).Trim();
            if (!IsSafeNumber(number))
            {
                result.Message = "编号不能为空，且仅允许字母、数字、下划线与连字符（如 85412）。";
                return result;
            }

            string prefix = GetPrefix(config, request.Kind);
            if (!ConfigValidator.IsSafeScaffoldPrefix(prefix))
            {
                result.Message = $"CR 命名前缀非法：{prefix}";
                return result;
            }

            DateTime date = (request.Date ?? DateTime.Today).Date;
            string dirName = BuildDirectoryName(config, request.Kind, number, date);

            List<string> subDirs = ResolveSubDirs(config);
            foreach (string sub in subDirs)
            {
                if (!ConfigValidator.IsSafeScaffoldSubDirName(sub))
                {
                    result.Message = $"子目录名非法（必须是单级目录名）：{sub}";
                    return result;
                }
            }

            string rootFull;
            string targetFull;
            try
            {
                rootFull = Path.GetFullPath(workRoot);
                targetFull = Path.GetFullPath(Path.Combine(rootFull, dirName));
            }
            catch (Exception ex)
            {
                result.Message = "脚手架路径解析失败：" + ex.Message;
                return result;
            }

            if (!IsStrictlyUnder(targetFull, rootFull))
            {
                result.Message = "目标目录越界：只允许在项目配置的 workRoot 下创建。";
                return result;
            }

            if (Directory.Exists(targetFull) || File.Exists(targetFull))
            {
                result.Message = $"目标目录已存在，已中止（不覆盖已有目录）：{targetFull}";
                return result;
            }

            var createdDirs = new List<string>();
            bool createdTarget = false;
            try
            {
                Directory.CreateDirectory(rootFull);
                CreateNewDirectoryExclusive(targetFull);
                createdTarget = true;

                foreach (string sub in subDirs)
                {
                    string subFull = Path.GetFullPath(Path.Combine(targetFull, sub));
                    if (!IsStrictlyUnder(subFull, targetFull))
                    {
                        throw new InvalidOperationException("子目录越界：" + sub);
                    }
                    CreateNewDirectoryExclusive(subFull);
                    createdDirs.Add(subFull);
                }

                string notePath = Path.Combine(targetFull, NoteFileName);
                string content = BuildNoteContent(project, dirName, request.Kind, number, date);
                WriteNewFile(notePath, content);

                result.Success = true;
                result.DirectoryName = dirName;
                result.CreatedDirectory = targetFull;
                result.NotePath = notePath;
                result.SubDirs = subDirs;
                result.Message = $"已创建脚手架目录：{targetFull}";
            }
            catch (Exception ex)
            {
                // 仅删除本次调用真正创建的空目录（不递归删，避免误删并发进程/用户写入的内容）
                if (createdTarget)
                {
                    for (int i = createdDirs.Count - 1; i >= 0; i--)
                    {
                        try { if (Directory.Exists(createdDirs[i]) && !Directory.EnumerateFileSystemEntries(createdDirs[i]).Any()) Directory.Delete(createdDirs[i]); } catch { }
                    }
                    try
                    {
                        string notePath = Path.Combine(targetFull, NoteFileName);
                        if (File.Exists(notePath)) File.Delete(notePath);
                        if (Directory.Exists(targetFull) && !Directory.EnumerateFileSystemEntries(targetFull).Any()) Directory.Delete(targetFull);
                    }
                    catch { }
                }
                result.Message = "创建脚手架失败：" + ex.Message;
                return result;
            }

            if (request.RegisterToPersonalNote)
            {
                RegisterToPersonalNote(project, request, result, dirName, targetFull, date);
            }

            return result;
        }

        public static string BuildNoteContent(ProjectConfig project, string dirName, CrScaffoldKind kind, string number, DateTime date)
        {
            string prefix = GetPrefix(project?.CrScaffold, kind);
            string projectId = project?.Id ?? string.Empty;
            string projectName = project?.Name ?? string.Empty;
            var sb = new StringBuilder();
            sb.AppendLine("---");
            sb.AppendLine($"title: \"{EscapeYaml(dirName)} 排查记录\"");
            sb.AppendLine($"date: {date:yyyy-MM-dd}");
            sb.AppendLine($"project: \"{EscapeYaml(projectId)}\"");
            sb.AppendLine("source: \"workspacelauncher\"");
            sb.AppendLine("tags:");
            sb.AppendLine("  - 排查记录");
            if (!string.IsNullOrWhiteSpace(projectId))
                sb.AppendLine($"  - \"{EscapeYaml(projectId)}\"");
            sb.AppendLine("---");
            sb.AppendLine();
            sb.AppendLine($"# {dirName} 排查记录");
            sb.AppendLine();
            sb.AppendLine($"- 关联项目：{projectName}（{projectId}）");
            sb.AppendLine($"- 工单编号：{prefix}{number}（{GetKindLabel(kind)}）");
            sb.AppendLine($"- 记录日期：{date:yyyy-MM-dd}");
            sb.AppendLine("- 涉及环境：测试 / 生产（按需填写）");
            sb.AppendLine();
            sb.AppendLine("## 问题现象");
            sb.AppendLine();
            sb.AppendLine("## 排查过程");
            sb.AppendLine();
            sb.AppendLine("## 根因分析");
            sb.AppendLine();
            sb.AppendLine("## 解决与验证");
            sb.AppendLine();
            sb.AppendLine("## 后续跟进");
            sb.AppendLine();
            return sb.ToString();
        }

        private static List<string> ResolveSubDirs(CrScaffoldConfig config)
        {
            var list = new List<string>();
            if (config?.SubDirs != null)
            {
                foreach (string raw in config.SubDirs)
                {
                    string sub = (raw ?? string.Empty).Trim();
                    if (sub.Length > 0 && !list.Contains(sub, StringComparer.OrdinalIgnoreCase))
                        list.Add(sub);
                }
            }
            if (list.Count == 0) list.AddRange(DefaultSubDirs);
            return list;
        }

        private static void RegisterToPersonalNote(
            ProjectConfig project,
            CrScaffoldRequest request,
            CrScaffoldResult result,
            string dirName,
            string createdDir,
            DateTime date)
        {
            string vault = request.PersonalNoteVaultPath?.Trim() ?? string.Empty;
            if (vault.Length == 0) vault = DefaultPersonalNoteVault;

            try
            {
                if (!ConfigValidator.IsAbsoluteLocalPath(vault))
                {
                    result.Warnings.Add($"PersonalNote 库路径必须为绝对路径，未登记：{vault}");
                    return;
                }
                string vaultFull = Path.GetFullPath(vault);
                if (!Directory.Exists(vaultFull))
                {
                    result.Warnings.Add($"PersonalNote 库不存在，未登记：{vaultFull}");
                    return;
                }

                string registryDir = Path.GetFullPath(Path.Combine(vaultFull, "_work", "WorkspaceLauncher"));
                if (!IsStrictlyUnder(registryDir, vaultFull))
                {
                    result.Warnings.Add("PersonalNote 登记目录越界，未登记。");
                    return;
                }
                Directory.CreateDirectory(registryDir);

                string regPath = Path.Combine(registryDir, dirName + ".md");
                if (File.Exists(regPath))
                {
                    result.Warnings.Add($"登记文件已存在，未覆盖：{regPath}");
                    return;
                }

                string content = BuildRegistrationContent(project, dirName, createdDir, Path.Combine(createdDir, NoteFileName), date);
                WriteNewFile(regPath, content);
                result.RegisteredNotePath = regPath;
                result.Message += $"；已登记到 PersonalNote：{regPath}";
            }
            catch (Exception ex)
            {
                result.Warnings.Add("PersonalNote 登记失败：" + ex.Message);
            }
        }

        private static string BuildRegistrationContent(ProjectConfig project, string dirName, string createdDir, string notePath, DateTime date)
        {
            string projectId = project?.Id ?? string.Empty;
            string projectName = project?.Name ?? string.Empty;
            var sb = new StringBuilder();
            sb.AppendLine("---");
            sb.AppendLine($"title: \"{EscapeYaml(dirName)} 脚手架登记\"");
            sb.AppendLine($"project: \"{EscapeYaml(projectId)}\"");
            sb.AppendLine("source: \"workspacelauncher\"");
            sb.AppendLine($"archived: {date:yyyy-MM-dd}");
            sb.AppendLine("tags:");
            sb.AppendLine("  - 排查记录");
            sb.AppendLine("  - \"workspacelauncher\"");
            sb.AppendLine("---");
            sb.AppendLine();
            sb.AppendLine($"# {dirName} 登记");
            sb.AppendLine();
            sb.AppendLine($"- 关联项目：{projectName}（{projectId}）");
            sb.AppendLine($"- 脚手架目录：`{createdDir}`");
            sb.AppendLine($"- 排查记录：`{notePath}`");
            sb.AppendLine($"- 登记日期：{date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)}");
            sb.AppendLine();
            return sb.ToString();
        }

        private static bool IsSafeNumber(string number)
        {
            if (string.IsNullOrWhiteSpace(number)) return false;
            if (number.Length > 32) return false;
            foreach (char ch in number)
            {
                if (!(char.IsLetterOrDigit(ch) || ch == '_' || ch == '-')) return false;
            }
            return true;
        }

        private static bool IsStrictlyUnder(string candidateFull, string rootFull)
        {
            string root = Path.GetFullPath(rootFull).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string candidate = Path.GetFullPath(candidateFull);
            if (string.Equals(candidate, root, StringComparison.OrdinalIgnoreCase)) return false;
            string prefix = root + Path.DirectorySeparatorChar;
            return candidate.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }

        /// <summary>独占创建目录：已存在时抛异常（避免检查后创建与并发进程竞争）。</summary>
        private static void CreateNewDirectoryExclusive(string path)
        {
            if (Directory.Exists(path) || File.Exists(path))
                throw new IOException("目标目录已存在，已中止（不覆盖已有目录）：" + path);
            Directory.CreateDirectory(path);
        }

        private static void WriteNewFile(string path, string content)
        {
            byte[] bytes = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(content);
            using (var fs = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                fs.Write(bytes, 0, bytes.Length);
            }
        }

        private static string EscapeYaml(string text)
        {
            return (text ?? string.Empty)
                .Replace("\\", "\\\\")
                .Replace("\"", "\\\"")
                .Replace("\r", " ")
                .Replace("\n", " ");
        }
    }
}
