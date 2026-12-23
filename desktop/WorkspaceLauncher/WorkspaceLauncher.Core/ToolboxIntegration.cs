using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    /// <summary>
    /// 与 WorkIndex / 本地笔记目录 / EdgeIconFusion 周边工具的安全联动。
    /// 所有外部调用仍走白名单可执行文件与参数数组，不拼接任意用户输入命令。
    /// </summary>
    public static class ToolboxIntegration
    {
        public const string ObsidianConfigFileName = "obsidian.json";

        public static string DefaultObsidianConfigPath => Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            "obsidian",
            ObsidianConfigFileName);

        /// <summary>解析 WorkIndex 的 wi.cmd：优先配置路径，否则按 PATH 查找。</summary>
        public static string ResolveWorkIndexCommand(string configuredPath, string pathEnv = null)
        {
            string configured = configuredPath?.Trim() ?? string.Empty;
            if (configured.Length > 0)
            {
                return File.Exists(configured) ? Path.GetFullPath(configured) : null;
            }

            string pathValue = pathEnv ?? Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            foreach (string rawDir in pathValue.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string dir = rawDir.Trim().Trim('"');
                if (dir.Length == 0) continue;
                try
                {
                    foreach (string name in new[] { "wi.cmd", "wi.exe", "wi.bat" })
                    {
                        string candidate = Path.Combine(dir, name);
                        if (File.Exists(candidate)) return Path.GetFullPath(candidate);
                    }
                }
                catch
                {
                    // 忽略 PATH 中非法目录
                }
            }
            return null;
        }

        /// <summary>
        /// 解析 Edge 图标融合程序（EdgeIconFusion.exe）：优先设置路径 → 数据目录 → 桌面 → 当前目录 → PATH。
        /// 找不到返回 null。
        /// </summary>
        public static string ResolveEdgeIconFusionExecutable(string configuredPath, string dataDir, string pathEnv = null, string desktopDir = null)
        {
            string configured = configuredPath?.Trim() ?? string.Empty;
            if (configured.Length > 0)
            {
                return File.Exists(configured) ? Path.GetFullPath(configured) : null;
            }

            var candidates = new List<string>();
            if (!string.IsNullOrWhiteSpace(dataDir))
                candidates.Add(Path.Combine(dataDir, "EdgeIconFusion.exe"));
            string desktop = desktopDir ?? Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            if (!string.IsNullOrWhiteSpace(desktop))
            {
                try
                {
                    if (Directory.Exists(desktop))
                    {
                        foreach (string file in Directory.GetFiles(desktop, "EdgeIconFusion-*.exe"))
                            candidates.Add(file);
                    }
                }
                catch { }
            }
            candidates.Add(Path.Combine(AppContext.BaseDirectory, "EdgeIconFusion.exe"));

            foreach (string candidate in candidates)
            {
                try { if (File.Exists(candidate)) return Path.GetFullPath(candidate); } catch { }
            }

            string pathValue = pathEnv ?? Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            foreach (string rawDir in pathValue.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string dir = rawDir.Trim().Trim('"');
                if (dir.Length == 0) continue;
                try
                {
                    string candidate = Path.Combine(dir, "EdgeIconFusion.exe");
                    if (File.Exists(candidate)) return Path.GetFullPath(candidate);
                }
                catch { }
            }
            return null;
        }

        public static string ResolveWorkIndexProjectName(ProjectConfig project)
        {
            if (project == null) return string.Empty;
            string configured = project.WorkIndexProject?.Trim() ?? string.Empty;
            return configured.Length > 0 ? configured : (project.Id ?? string.Empty).Trim();
        }

        /// <summary>
        /// 构造“仅搜当前项目的 WorkIndex 终端命令”启动信息：打开新控制台执行
        /// <c>wi search --project &lt;项目名&gt;</c>，项目名与路径均经过白名单字符校验与引号包裹。
        /// </summary>
        public static bool TryBuildWorkIndexTerminal(
            ProjectConfig project,
            string configuredCommandPath,
            out ProcessStartInfo startInfo,
            out string error,
            string pathEnv = null)
        {
            startInfo = null;
            error = string.Empty;
            if (project == null)
            {
                error = "项目为空。";
                return false;
            }

            string token = ResolveWorkIndexProjectName(project);
            if (token.Length == 0)
            {
                error = "项目缺少 id / workIndexProject，无法构造 WorkIndex 项目过滤条件。";
                return false;
            }
            if (!ConfigValidator.IsSafeWorkIndexToken(token))
            {
                error = $"WorkIndex 项目名包含不安全字符：{token}";
                return false;
            }

            string command = ResolveWorkIndexCommand(configuredCommandPath, pathEnv);
            if (string.IsNullOrEmpty(command))
            {
                error = string.IsNullOrWhiteSpace(configuredCommandPath)
                    ? "未找到 wi.cmd（PATH 中不存在）。请在「设置 → 外部程序」填写 WorkIndex 的 wi.cmd 路径。"
                    : $"WorkIndex 命令路径不存在：{configuredCommandPath}";
                return false;
            }
            if (command.IndexOfAny(new[] { '"', '%', '\r', '\n' }) >= 0)
            {
                error = $"WorkIndex 命令路径包含不安全字符：{command}";
                return false;
            }

            string systemDir = Environment.GetFolderPath(Environment.SpecialFolder.System);
            string cmdExe = !string.IsNullOrWhiteSpace(systemDir)
                ? Path.Combine(systemDir, "cmd.exe")
                : "cmd.exe";

            startInfo = new ProcessStartInfo
            {
                FileName = cmdExe,
                UseShellExecute = true,
                WorkingDirectory = Path.GetDirectoryName(command) ?? string.Empty,
                Arguments = $"/k \"\"{command}\" search --project \"{token}\"\""
            };
            return true;
        }

        /// <summary>
        /// 解析项目关联笔记目录：Obsidian 库目录（读取 obsidian.json 的 vaults 路径）、
        /// 本地笔记文件所在目录，或包含项目根级 Note.*.txt 的目录。
        /// </summary>
        public static string ResolveNoteDirectory(ProjectConfig project, string obsidianConfigPath = null)
        {
            if (project == null) return null;

            string noteType = (project.Note?.Type ?? string.Empty).Trim().ToLowerInvariant();
            string notePath = project.Note?.Path?.Trim() ?? string.Empty;

            if (noteType == "obsidian" && !string.IsNullOrWhiteSpace(project.Note?.Vault))
            {
                string vaultPath = TryResolveObsidianVaultPath(project.Note.Vault, obsidianConfigPath);
                if (!string.IsNullOrEmpty(vaultPath) && Directory.Exists(vaultPath))
                    return vaultPath;
            }

            if (noteType == "file" && notePath.Length > 0)
            {
                try
                {
                    if (File.Exists(notePath))
                    {
                        string parent = Path.GetDirectoryName(Path.GetFullPath(notePath));
                        if (!string.IsNullOrEmpty(parent) && Directory.Exists(parent)) return parent;
                    }
                }
                catch { }
            }

            if (project.Folders != null)
            {
                foreach (FolderEntry folder in project.Folders)
                {
                    string dir = folder?.Path?.Trim() ?? string.Empty;
                    if (dir.Length == 0 || !Directory.Exists(dir)) continue;
                    try
                    {
                        bool hasNoteTxt = Directory.EnumerateFiles(dir, "Note.*.txt", SearchOption.TopDirectoryOnly).Any();
                        if (hasNoteTxt) return dir;
                    }
                    catch
                    {
                        // 无权访问的目录跳过
                    }
                }
            }

            if (notePath.Length > 0 && ConfigValidator.IsAbsoluteLocalPath(notePath))
            {
                try
                {
                    string parent = Path.GetDirectoryName(Path.GetFullPath(notePath));
                    if (!string.IsNullOrEmpty(parent) && Directory.Exists(parent)) return parent;
                }
                catch { }
            }

            if (noteType == "obsidian" && !string.IsNullOrWhiteSpace(project.Note?.Vault))
            {
                string vaultPath = TryResolveObsidianVaultPath(project.Note.Vault, obsidianConfigPath);
                if (!string.IsNullOrEmpty(vaultPath) && Directory.Exists(vaultPath)) return vaultPath;
            }

            return null;
        }

        public static string TryResolveObsidianVaultPath(string vaultName, string obsidianConfigPath = null)
        {
            string vault = vaultName?.Trim() ?? string.Empty;
            if (vault.Length == 0) return null;
            string configPath = string.IsNullOrWhiteSpace(obsidianConfigPath) ? DefaultObsidianConfigPath : obsidianConfigPath;
            if (!File.Exists(configPath)) return null;

            try
            {
                using (JsonDocument doc = JsonDocument.Parse(File.ReadAllText(configPath)))
                {
                    JsonElement root = doc.RootElement;
                    if (root.ValueKind != JsonValueKind.Object) return null;
                    if (!TryGetPropertyIgnoreCase(root, "vaults", out JsonElement vaults) || vaults.ValueKind != JsonValueKind.Object)
                        return null;

                    foreach (JsonProperty prop in vaults.EnumerateObject())
                    {
                        if (prop.Value.ValueKind != JsonValueKind.Object) continue;
                        if (!TryGetPropertyIgnoreCase(prop.Value, "path", out JsonElement pathEl) || pathEl.ValueKind != JsonValueKind.String)
                            continue;
                        string path = (pathEl.GetString() ?? string.Empty).Trim();
                        if (path.Length == 0) continue;
                        string dirName = Path.GetFileName(path.TrimEnd('\\', '/'));
                        if (string.Equals(dirName, vault, StringComparison.OrdinalIgnoreCase)
                            || string.Equals(path, vault, StringComparison.OrdinalIgnoreCase))
                        {
                            return path;
                        }
                    }
                }
            }
            catch
            {
                return null;
            }
            return null;
        }

        private static bool TryGetPropertyIgnoreCase(JsonElement obj, string name, out JsonElement value)
        {
            foreach (JsonProperty prop in obj.EnumerateObject())
            {
                if (string.Equals(prop.Name, name, StringComparison.OrdinalIgnoreCase))
                {
                    value = prop.Value;
                    return true;
                }
            }
            value = default;
            return false;
        }
    }
}
