using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public enum ValidationSeverity
    {
        Warning,
        Error
    }

    public sealed class ValidationIssue
    {
        public ValidationSeverity Severity { get; set; }
        public string ProjectId { get; set; } = string.Empty;
        public string Field { get; set; } = string.Empty;
        public string Message { get; set; } = string.Empty;

        public override string ToString()
        {
            string prefix = Severity == ValidationSeverity.Error ? "[错误]" : "[提示]";
            string scope = string.IsNullOrEmpty(ProjectId) ? Field : ProjectId + " · " + Field;
            return prefix + " " + scope + "：" + Message;
        }
    }

    public sealed class ValidationResult
    {
        public List<ValidationIssue> Issues { get; } = new List<ValidationIssue>();

        public bool HasErrors => Issues.Any(i => i.Severity == ValidationSeverity.Error);
        public bool HasWarnings => Issues.Any(i => i.Severity == ValidationSeverity.Warning);

        public IEnumerable<ValidationIssue> Errors => Issues.Where(i => i.Severity == ValidationSeverity.Error);
        public IEnumerable<ValidationIssue> Warnings => Issues.Where(i => i.Severity == ValidationSeverity.Warning);

        public void AddError(string projectId, string field, string message)
        {
            Issues.Add(new ValidationIssue
            {
                Severity = ValidationSeverity.Error,
                ProjectId = projectId ?? string.Empty,
                Field = field ?? string.Empty,
                Message = message ?? string.Empty
            });
        }

        public void AddWarning(string projectId, string field, string message)
        {
            Issues.Add(new ValidationIssue
            {
                Severity = ValidationSeverity.Warning,
                ProjectId = projectId ?? string.Empty,
                Field = field ?? string.Empty,
                Message = message ?? string.Empty
            });
        }
    }

    public interface IFileSystemProbe
    {
        bool FileExists(string path);
        bool DirectoryExists(string path);
    }

    public sealed class SystemFileSystemProbe : IFileSystemProbe
    {
        public static readonly SystemFileSystemProbe Instance = new SystemFileSystemProbe();

        public bool FileExists(string path) => !string.IsNullOrWhiteSpace(path) && File.Exists(path);
        public bool DirectoryExists(string path) => !string.IsNullOrWhiteSpace(path) && Directory.Exists(path);
    }

    /// <summary>
    /// 配置校验器：区分阻断保存/导入的 Error 与仅提示的 Warning（例如本地路径暂不存在）。
    /// 硬红线：禁止任何含 prod 关键字或生产环境特征的 URL 录入 testUrls，禁止保存账号密码/Token。
    /// </summary>
    public static class ConfigValidator
    {
        private static readonly Regex ProjectIdRegex = new Regex("^[a-z0-9][a-z0-9-]*$", RegexOptions.Compiled);
        private static readonly Regex ProdTokenRegex = new Regex("(?<![a-z])(prod|production|prd)(\\d)*(?![a-z])", RegexOptions.IgnoreCase | RegexOptions.Compiled);
        private static readonly Regex LiveTokenRegex = new Regex("(?<![a-z])live(\\d)*(?![a-z])", RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly HashSet<string> EnvQueryKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "env", "environment", "stage", "tier", "mode", "ring"
        };

        private static readonly HashSet<string> SecretQueryKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "password", "passwd", "pwd", "token", "access_token", "id_token", "refresh_token",
            "client_secret", "secret", "api_key", "apikey", "cookie", "sessionid"
        };

        public static ValidationResult Validate(WorkspaceConfig config, IFileSystemProbe fs = null, IEnumerable<string> productionHosts = null)
        {
            fs = fs ?? SystemFileSystemProbe.Instance;
            var matchedProductionHosts = new HashSet<string>(NormalizeProductionHosts(productionHosts), StringComparer.OrdinalIgnoreCase);
            var result = new ValidationResult();

            if (config == null)
            {
                result.AddError(string.Empty, "config", "配置内容为空。");
                return result;
            }

            if (config.SchemaVersion > WorkspaceConfig.CurrentSchemaVersion)
            {
                result.AddError(
                    string.Empty,
                    "schemaVersion",
                    $"配置文件版本为 {config.SchemaVersion}，高于当前工具支持的版本 {WorkspaceConfig.CurrentSchemaVersion}，请先升级工具。");
                return result;
            }

            if (config.SchemaVersion != WorkspaceConfig.CurrentSchemaVersion)
            {
                result.AddError(
                    string.Empty,
                    "schemaVersion",
                    $"schemaVersion 必须为 {WorkspaceConfig.CurrentSchemaVersion}（当前：{config.SchemaVersion}）。");
            }

            if (config.Projects == null)
            {
                result.AddError(string.Empty, "projects", "缺少 projects 数组。");
                return result;
            }

            var seenProjectIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < config.Projects.Count; i++)
            {
                ProjectConfig project = config.Projects[i];
                if (project == null)
                {
                    result.AddError(string.Empty, $"projects[{i}]", "项目条目为空。");
                    continue;
                }

                ValidateProjectInto(project, seenProjectIds, fs, result, $"projects[{i}]", matchedProductionHosts);
            }

            // 跨项目生产隔离：任何项目录入 prodUrls 的主机(+appid / 路径) 都禁止再出现在任何项目的 testUrls
            ValidateCrossProjectProductionIsolation(config, result);

            return result;
        }

        private static void ValidateCrossProjectProductionIsolation(WorkspaceConfig config, ValidationResult result)
        {
            var prodIdentities = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (ProjectConfig project in config.Projects)
            {
                if (project == null) continue;
                string pid = string.IsNullOrWhiteSpace(project.Id) ? "未命名项目" : project.Id.Trim();
                if (project.ProdUrls == null) continue;
                foreach (UrlEntry entry in project.ProdUrls)
                {
                    if (entry == null || !TryValidateHttpUrl(entry.Url, out Uri prodUri, out _)) continue;
                    string identity = BuildUrlIdentity(prodUri);
                    if (!string.IsNullOrEmpty(identity) && !prodIdentities.ContainsKey(identity))
                    {
                        string label = string.IsNullOrWhiteSpace(entry.Label) ? entry.Url.Trim() : entry.Label.Trim();
                        prodIdentities[identity] = $"项目「{pid}」的生产链接「{label}」";
                    }
                }
            }
            if (prodIdentities.Count == 0) return;

            foreach (ProjectConfig project in config.Projects)
            {
                if (project == null) continue;
                string pid = string.IsNullOrWhiteSpace(project.Id) ? string.Empty : project.Id.Trim();
                if (project.TestUrls == null) continue;
                for (int i = 0; i < project.TestUrls.Count; i++)
                {
                    UrlEntry entry = project.TestUrls[i];
                    if (entry == null || !TryValidateHttpUrl(entry.Url, out Uri testUri, out _)) continue;
                    string identity = BuildUrlIdentity(testUri);
                    if (string.IsNullOrEmpty(identity)) continue;
                    if (prodIdentities.TryGetValue(identity, out string prodDesc))
                    {
                        string msg = $"该地址与{prodDesc}使用同一生产主机/应用（{testUri.Host}），禁止将生产地址录入 testUrls。";
                        result.AddError(
                            string.IsNullOrEmpty(pid) ? $"testUrls[{i}]" : pid,
                            $"testUrls[{i}].url",
                            msg);
                        // 同时归属到生产链接所属项目：按项目局部保存时也能拦截“新增生产链接与其它项目测试链接冲突”
                        foreach (ProjectConfig prodOwner in config.Projects)
                        {
                            if (prodOwner?.ProdUrls == null) continue;
                            string ownerPid = string.IsNullOrWhiteSpace(prodOwner.Id) ? string.Empty : prodOwner.Id.Trim();
                            if (string.Equals(ownerPid, pid, StringComparison.OrdinalIgnoreCase)) continue;
                            bool owns = false;
                            foreach (UrlEntry pe in prodOwner.ProdUrls)
                            {
                                if (pe != null && TryValidateHttpUrl(pe.Url, out Uri pu, out _)
                                    && string.Equals(BuildUrlIdentity(pu), identity, StringComparison.OrdinalIgnoreCase))
                                {
                                    owns = true;
                                    break;
                                }
                            }
                            if (owns)
                            {
                                result.AddError(ownerPid, "prodUrls", $"该项目生产链接与项目「{(string.IsNullOrEmpty(pid) ? "未命名" : pid)}」的测试链接主机/应用相同（{testUri.Host}），请确认是否录错项目或环境。");
                            }
                        }
                    }
                }
            }
        }

        /// <summary>
        /// URL 环境身份：主机名 + appid（若有）；无 appid 时退回 主机名 + 规范化路径。
        /// 共享域名（如 make.powerautomate.cn）的不同环境通常靠路径或 appid 区分。
        /// </summary>
        public static string BuildUrlIdentity(Uri uri)
        {
            if (uri == null) return string.Empty;
            string host = uri.IdnHost.ToLowerInvariant();
            string appId = string.Empty;
            foreach (var kv in ParseQueryParameters(uri.Query))
            {
                if (string.Equals(kv.Key, "appid", StringComparison.OrdinalIgnoreCase)
                    && !string.IsNullOrWhiteSpace(kv.Value))
                {
                    appId = kv.Value.Trim().ToLowerInvariant();
                    break;
                }
            }
            if (!string.IsNullOrEmpty(appId))
                return host + "|appid=" + appId;

            string path = (uri.AbsolutePath ?? "/").TrimEnd('/').ToLowerInvariant();
            if (path.Length == 0) path = "/";
            return host + "|path=" + path;
        }

        public static ValidationResult ValidateProject(ProjectConfig project, IEnumerable<string> otherProjectIds = null, IFileSystemProbe fs = null, IEnumerable<string> productionHosts = null)
        {
            fs = fs ?? SystemFileSystemProbe.Instance;
            var result = new ValidationResult();
            if (project == null)
            {
                result.AddError(string.Empty, "project", "项目内容为空。");
                return result;
            }

            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (otherProjectIds != null)
            {
                foreach (string existing in otherProjectIds)
                {
                    if (!string.IsNullOrWhiteSpace(existing))
                        seen.Add(existing.Trim());
                }
            }

            ValidateProjectInto(project, seen, fs, result, "project",
                new HashSet<string>(NormalizeProductionHosts(productionHosts), StringComparer.OrdinalIgnoreCase));
            return result;
        }

        /// <summary>把设置页维护的生产主机清单规范化为小写主机名（支持直接填写 host 或完整 URL），去重并忽略空项。</summary>
        public static IReadOnlyList<string> NormalizeProductionHosts(IEnumerable<string> raw)
        {
            var list = new List<string>();
            if (raw == null) return list;
            foreach (string item in raw)
            {
                string value = (item ?? string.Empty).Trim();
                if (value.Length == 0) continue;
                string host = value;
                if (value.Contains("://", StringComparison.Ordinal) && Uri.TryCreate(value, UriKind.Absolute, out Uri uri))
                {
                    host = uri.Host;
                }
                else
                {
                    int slash = value.IndexOf('/');
                    if (slash > 0) host = value.Substring(0, slash);
                    if (host.StartsWith("*.", StringComparison.Ordinal)) host = host.Substring(2);
                }
                host = host.Trim().TrimEnd('.').ToLowerInvariant();
                if (host.Length == 0) continue;
                if (!list.Contains(host)) list.Add(host);
            }
            return list;
        }

        /// <summary>生产主机匹配：精确匹配或子域名匹配（清单中的 crm.dynamics.cn 也拦截 xxx.crm.dynamics.cn）。</summary>
        public static bool MatchesProductionHost(string host, IEnumerable<string> productionHosts)
        {
            if (string.IsNullOrWhiteSpace(host) || productionHosts == null) return false;
            string h = host.Trim().TrimEnd('.').ToLowerInvariant();
            foreach (string raw in productionHosts)
            {
                string entry = (raw ?? string.Empty).Trim().TrimEnd('.').ToLowerInvariant();
                if (entry.Length == 0) continue;
                if (string.Equals(h, entry, StringComparison.Ordinal)) return true;
                if (h.EndsWith("." + entry, StringComparison.Ordinal)) return true;
            }
            return false;
        }

        public static bool IsAllowedToolExtension(string path)
        {
            string ext = Path.GetExtension(path ?? string.Empty);
            return string.Equals(ext, ".exe", StringComparison.OrdinalIgnoreCase)
                || string.Equals(ext, ".com", StringComparison.OrdinalIgnoreCase)
                || string.Equals(ext, ".lnk", StringComparison.OrdinalIgnoreCase);
        }

        private static void ValidateProjectInto(
            ProjectConfig project,
            HashSet<string> seenProjectIds,
            IFileSystemProbe fs,
            ValidationResult result,
            string fallbackScope,
            HashSet<string> productionHosts = null)
        {
            string pid = (project.Id ?? string.Empty).Trim();
            string scope = string.IsNullOrEmpty(pid) ? fallbackScope : pid;

            if (string.IsNullOrEmpty(pid))
            {
                result.AddError(scope, "id", "项目 id 不能为空（仅允许小写字母、数字和连字符）。");
            }
            else if (!ProjectIdRegex.IsMatch(pid))
            {
                result.AddError(scope, "id", $"项目 id「{pid}」格式无效，仅允许小写字母、数字与连字符，且须以字母或数字开头。");
            }
            else if (!seenProjectIds.Add(pid))
            {
                result.AddError(scope, "id", $"项目 id「{pid}」重复。");
            }

            if (string.IsNullOrWhiteSpace(project.Name))
            {
                result.AddError(scope, "name", "项目名称不能为空。");
            }

            string profile = project.Browser?.ProfileDirectory?.Trim() ?? string.Empty;
            if (string.IsNullOrEmpty(profile))
            {
                result.AddWarning(scope, "browser.profileDirectory", "未配置 Edge Profile，打开链接时将使用系统默认浏览器。");
            }
            else if (!IsSafeProfileDirectoryName(profile))
            {
                result.AddError(scope, "browser.profileDirectory", $"Profile 目录名「{profile}」非法：只需填目录名（如 Default、Profile 1），不要包含路径分隔符或特殊字符。");
            }

            var childIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var testUrlSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            // testUrls
            if (project.TestUrls != null)
            {
                for (int i = 0; i < project.TestUrls.Count; i++)
                {
                    var entry = project.TestUrls[i];
                    string field = $"testUrls[{i}]";
                    if (entry == null)
                    {
                        result.AddError(scope, field, "测试链接条目为空。");
                        continue;
                    }

                    CheckChildId(scope, field + ".id", entry.Id, childIds, result);

                    if (string.IsNullOrWhiteSpace(entry.Label))
                        result.AddError(scope, field + ".label", "测试链接名称不能为空。");

                    if (LooksLikeProductionLabel(entry.Label, out string labelReason))
                    {
                        result.AddError(
                            scope,
                            field + ".label",
                            $"测试链接名称包含生产标识（{labelReason}），禁止录入 testUrls，请移至「生产链接」分区。");
                    }

                    if (!TryValidateHttpUrl(entry.Url, out Uri uri, out string urlError))
                    {
                        result.AddError(scope, field + ".url", urlError);
                        continue;
                    }

                    if (HasCredentialLeak(uri, out string leakReason))
                    {
                        result.AddError(scope, field + ".url", $"URL 疑似包含凭据或敏感参数（{leakReason}），工具禁止保存账号、密码或 Token。");
                    }

                    if (LooksLikeProductionUrl(uri.AbsoluteUri, out string prodReason))
                    {
                        result.AddError(
                            scope,
                            field + ".url",
                            $"检测到生产环境特征（{prodReason}），禁止将生产地址录入 testUrls，请改填到「生产链接」。");
                    }
                    else if (productionHosts != null && productionHosts.Count > 0
                        && MatchesProductionHost(uri.Host, productionHosts))
                    {
                        result.AddError(
                            scope,
                            field + ".url",
                            $"主机「{uri.Host}」在设置页的「生产主机名清单」中，禁止将生产主机录入 testUrls，请改填到「生产链接」。");
                    }

                    testUrlSet.Add(NormalizeUrlForCompare(uri));
                }
            }

            // prodUrls
            if (project.ProdUrls != null)
            {
                for (int i = 0; i < project.ProdUrls.Count; i++)
                {
                    var entry = project.ProdUrls[i];
                    string field = $"prodUrls[{i}]";
                    if (entry == null)
                    {
                        result.AddError(scope, field, "生产链接条目为空。");
                        continue;
                    }

                    CheckChildId(scope, field + ".id", entry.Id, childIds, result);

                    if (string.IsNullOrWhiteSpace(entry.Label))
                        result.AddError(scope, field + ".label", "生产链接名称不能为空。");

                    if (!TryValidateHttpUrl(entry.Url, out Uri uri, out string urlError))
                    {
                        result.AddError(scope, field + ".url", urlError);
                        continue;
                    }

                    if (HasCredentialLeak(uri, out string leakReason))
                    {
                        result.AddError(scope, field + ".url", $"URL 疑似包含凭据或敏感参数（{leakReason}），工具禁止保存账号、密码或 Token。");
                    }

                    if (testUrlSet.Contains(NormalizeUrlForCompare(uri)))
                    {
                        result.AddWarning(scope, field + ".url", $"该地址同时出现在 testUrls 与 prodUrls 中：{entry.Url}");
                    }
                }
            }

            // folders
            if (project.Folders != null)
            {
                for (int i = 0; i < project.Folders.Count; i++)
                {
                    var entry = project.Folders[i];
                    string field = $"folders[{i}]";
                    if (entry == null)
                    {
                        result.AddError(scope, field, "目录条目为空。");
                        continue;
                    }

                    CheckChildId(scope, field + ".id", entry.Id, childIds, result);

                    if (string.IsNullOrWhiteSpace(entry.Label))
                        result.AddError(scope, field + ".label", "目录名称不能为空。");

                    string path = entry.Path?.Trim() ?? string.Empty;
                    if (string.IsNullOrEmpty(path))
                    {
                        result.AddError(scope, field + ".path", "目录路径不能为空。");
                    }
                    else if (!IsAbsoluteLocalPath(path))
                    {
                        result.AddError(scope, field + ".path", $"目录路径必须为绝对路径（不支持 UNC 网络路径与设备路径）：{path}");
                    }
                    else if (!fs.DirectoryExists(path))
                    {
                        result.AddWarning(scope, field + ".path", $"目录当前不存在（启动时将标红提示）：{path}");
                    }
                }
            }

            // tools
            if (project.Tools != null)
            {
                for (int i = 0; i < project.Tools.Count; i++)
                {
                    var entry = project.Tools[i];
                    string field = $"tools[{i}]";
                    if (entry == null)
                    {
                        result.AddError(scope, field, "工具条目为空。");
                        continue;
                    }

                    CheckChildId(scope, field + ".id", entry.Id, childIds, result);

                    if (string.IsNullOrWhiteSpace(entry.Label))
                        result.AddError(scope, field + ".label", "工具名称不能为空。");

                    string exe = entry.Exe?.Trim() ?? string.Empty;
                    if (string.IsNullOrEmpty(exe))
                    {
                        result.AddError(scope, field + ".exe", "可执行文件路径不能为空。");
                    }
                    else if (!IsAbsoluteLocalPath(exe))
                    {
                        result.AddError(scope, field + ".exe", $"工具路径必须为绝对路径（不支持 UNC 网络路径与设备路径）：{exe}");
                    }
                    else if (!IsAllowedToolExtension(exe))
                    {
                        result.AddError(scope, field + ".exe", $"工具仅允许 .exe / .com / .lnk，不支持 .bat / .cmd 等脚本包装：{exe}");
                    }
                    else if (!fs.FileExists(exe))
                    {
                        result.AddWarning(scope, field + ".exe", $"程序文件当前不存在（启动时将标红提示）：{exe}");
                    }

                    if (entry.Args != null)
                    {
                        for (int j = 0; j < entry.Args.Count; j++)
                        {
                            string arg = entry.Args[j] ?? string.Empty;
                            if (arg.IndexOf('\0') >= 0)
                                result.AddError(scope, $"{field}.args[{j}]", "参数包含非法空字符。");
                        }
                    }
                }
            }

            // note
            if (project.Note != null && (!string.IsNullOrWhiteSpace(project.Note.Type) || !string.IsNullOrWhiteSpace(project.Note.Path) || !string.IsNullOrWhiteSpace(project.Note.Vault)))
            {
                CheckChildId(scope, "note.id", project.Note.Id, childIds, result);
                string noteType = (project.Note.Type ?? string.Empty).Trim().ToLowerInvariant();
                if (noteType == "obsidian")
                {
                    if (string.IsNullOrWhiteSpace(project.Note.Vault))
                        result.AddError(scope, "note.vault", "Obsidian 笔记必须填写库名（vault）。");

                    string notePath = project.Note.Path?.Trim() ?? string.Empty;
                    if (string.IsNullOrEmpty(notePath))
                        result.AddError(scope, "note.path", "Obsidian 笔记必须填写库内相对路径。");
                    else if (HasParentTraversal(notePath))
                        result.AddError(scope, "note.path", "Obsidian 相对路径不能包含 .. 跳转。");
                }
                else if (noteType == "file")
                {
                    string notePath = project.Note.Path?.Trim() ?? string.Empty;
                    if (string.IsNullOrEmpty(notePath))
                        result.AddError(scope, "note.path", "本地笔记文件路径不能为空。");
                    else if (!IsAbsoluteLocalPath(notePath))
                        result.AddError(scope, "note.path", $"本地笔记路径必须为绝对路径：{notePath}");
                    else if (!fs.FileExists(notePath))
                        result.AddWarning(scope, "note.path", $"笔记文件当前不存在（启动时将标红提示）：{notePath}");
                }
                else
                {
                    result.AddError(scope, "note.type", $"笔记类型「{project.Note.Type}」无效，仅支持 obsidian 或 file。");
                }
            }

            // CR / 排查目录脚手架（仅允许在配置的 workRoot 下创建）
            if (project.CrScaffold != null)
            {
                string crRoot = project.CrScaffold.WorkRoot?.Trim() ?? string.Empty;
                if (crRoot.Length > 0 && !IsAbsoluteLocalPath(crRoot))
                    result.AddError(scope, "crScaffold.workRoot", $"CR 脚手架根目录必须为本机绝对路径：{crRoot}");

                string crPrefix = project.CrScaffold.Prefix?.Trim() ?? string.Empty;
                if (crPrefix.Length > 0 && !IsSafeScaffoldPrefix(crPrefix))
                    result.AddError(scope, "crScaffold.prefix", $"CR 命名前缀仅允许字母、数字、下划线与连字符：{crPrefix}");

                if (project.CrScaffold.SubDirs != null)
                {
                    for (int i = 0; i < project.CrScaffold.SubDirs.Count; i++)
                    {
                        string sub = project.CrScaffold.SubDirs[i]?.Trim() ?? string.Empty;
                        if (!IsSafeScaffoldSubDirName(sub))
                            result.AddError(scope, $"crScaffold.subDirs[{i}]", $"子目录名非法（必须是单级目录名，不能包含路径分隔符或 ..）：{project.CrScaffold.SubDirs[i]}");
                    }
                }
            }

            // WorkIndex 联动项目名：会传给终端命令，禁止 shell 元字符
            string workIndexProject = project.WorkIndexProject?.Trim() ?? string.Empty;
            if (workIndexProject.Length > 0 && !IsSafeWorkIndexToken(workIndexProject))
                result.AddError(scope, "workIndexProject", "WorkIndex 项目名包含不安全字符（禁止引号、管道、重定向与 % ! 等 shell 元字符）。");

            // 场景模板
            if (project.Scenes != null)
            {
                var seenSceneIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var prodIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                if (project.ProdUrls != null)
                {
                    foreach (UrlEntry prod in project.ProdUrls)
                    {
                        if (prod != null && !string.IsNullOrWhiteSpace(prod.Id)) prodIds.Add(prod.Id.Trim());
                    }
                }

                for (int i = 0; i < project.Scenes.Count; i++)
                {
                    var scene = project.Scenes[i];
                    string field = $"scenes[{i}]";
                    if (scene == null)
                    {
                        result.AddError(scope, field, "场景条目为空。");
                        continue;
                    }

                    string sceneId = scene.Id?.Trim() ?? string.Empty;
                    if (sceneId.Length > 0 && !seenSceneIds.Add(sceneId))
                        result.AddError(scope, field + ".id", $"场景 id「{sceneId}」在同一项目内重复。");

                    if (string.IsNullOrWhiteSpace(scene.Name))
                        result.AddError(scope, field + ".name", "场景名称不能为空。");

                    if (scene.ActionIds == null || scene.ActionIds.Count == 0)
                    {
                        result.AddWarning(scope, field + ".actionIds", "场景未引用任何动作。");
                        continue;
                    }

                    var seenActions = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    for (int j = 0; j < scene.ActionIds.Count; j++)
                    {
                        string actionId = scene.ActionIds[j]?.Trim() ?? string.Empty;
                        if (actionId.Length == 0) continue;
                        if (!seenActions.Add(actionId))
                        {
                            result.AddWarning(scope, $"scenes[{i}].actionIds[{j}]", $"场景内动作 id 重复：{actionId}");
                            continue;
                        }
                        if (prodIds.Contains(actionId))
                        {
                            result.AddWarning(scope, $"scenes[{i}].actionIds[{j}]", $"场景引用了生产入口 id「{actionId}」，批量执行时会自动跳过（生产入口永不自动打开）。");
                        }
                        else if (!childIds.Contains(actionId))
                        {
                            result.AddWarning(scope, $"scenes[{i}].actionIds[{j}]", $"引用了不存在的动作 id：{actionId}");
                        }
                    }
                }
            }
        }

        public static bool IsSafeScaffoldPrefix(string prefix)
        {
            if (string.IsNullOrWhiteSpace(prefix)) return false;
            string value = prefix.Trim();
            if (value.Length > 24) return false;
            foreach (char ch in value)
            {
                if (!(char.IsLetterOrDigit(ch) || ch == '_' || ch == '-')) return false;
            }
            return true;
        }

        public static bool IsSafeScaffoldSubDirName(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return false;
            string value = name.Trim();
            if (value == "." || value == ".." || value.Contains("..")) return false;
            if (value.Length > 80) return false;
            if (value.IndexOfAny(new[] { '/', '\\', ':', '*', '?', '"', '<', '>', '|' }) >= 0) return false;
            foreach (char ch in value)
            {
                if (char.IsControl(ch)) return false;
            }
            return value == value.TrimEnd('.', ' ');
        }

        public static bool IsSafeWorkIndexToken(string token)
        {
            if (string.IsNullOrWhiteSpace(token)) return false;
            string value = token.Trim();
            if (value.Length > 120) return false;
            foreach (char ch in value)
            {
                if (ch == '"' || ch == '\'' || ch == '&' || ch == '|' || ch == '<' || ch == '>' || ch == '^'
                    || ch == '%' || ch == '!' || ch == '(' || ch == ')' || ch == ';' || ch == '`'
                    || ch == '\r' || ch == '\n' || ch == '\t' || char.IsControl(ch))
                    return false;
            }
            return true;
        }

        public static bool LooksLikeProductionUrl(string url, out string reason)
        {
            reason = string.Empty;
            if (string.IsNullOrWhiteSpace(url)) return false;

            if (!Uri.TryCreate(url.Trim(), UriKind.Absolute, out Uri uri))
                return false;

            Match hostProd = ProdTokenRegex.Match(uri.Host);
            if (hostProd.Success)
            {
                reason = $"主机名含「{hostProd.Value}」";
                return true;
            }

            Match hostLive = LiveTokenRegex.Match(uri.Host);
            if (hostLive.Success)
            {
                reason = $"主机名含「{hostLive.Value}」";
                return true;
            }

            string decodedPath = Uri.UnescapeDataString(uri.AbsolutePath ?? string.Empty);
            Match pathProd = ProdTokenRegex.Match(decodedPath);
            if (pathProd.Success)
            {
                reason = $"路径含「{pathProd.Value}」";
                return true;
            }

            foreach (var kv in ParseQueryParameters(uri.Query))
            {
                if (EnvQueryKeys.Contains(kv.Key))
                {
                    if (ProdTokenRegex.IsMatch(kv.Value) || LiveTokenRegex.IsMatch(kv.Value))
                    {
                        reason = $"查询参数 {kv.Key}={kv.Value}";
                        return true;
                    }
                }
                else if (ProdTokenRegex.IsMatch(kv.Key))
                {
                    reason = $"查询参数名含「{kv.Key}」";
                    return true;
                }
            }

            return false;
        }

        private static readonly Regex NonProdQualifierRegex = new Regex(
            @"(?i)(?:^|(?<=[^a-z0-9]))(?:pre|non|staging|uat|sandbox|test|dev)[-_ ]?(?:prod|production|prd)(?:\d)*(?![a-z])",
            RegexOptions.Compiled);

        private static readonly string[] NonProdChineseMarkers =
        {
            "非生产", "类生产", "准生产", "生产数据副本", "生产副本", "生产模拟", "模拟生产", "生产演练"
        };

        public static bool LooksLikeProductionLabel(string label, out string reason)
        {
            reason = string.Empty;
            if (string.IsNullOrWhiteSpace(label)) return false;

            // 明确的非生产限定（pre-prod / non-prod / 非生产 / 类生产 / 生产数据副本 等）不按生产拦截
            if (NonProdQualifierRegex.IsMatch(label)) return false;
            foreach (string marker in NonProdChineseMarkers)
            {
                if (label.IndexOf(marker, StringComparison.Ordinal) >= 0) return false;
            }

            if (label.IndexOf("生产", StringComparison.Ordinal) >= 0)
            {
                reason = "生产";
                return true;
            }

            Match m = ProdTokenRegex.Match(label);
            if (m.Success)
            {
                reason = m.Value;
                return true;
            }

            return false;
        }

        public static bool TryValidateHttpUrl(string rawUrl, out Uri uri, out string error)
        {
            uri = null;
            error = string.Empty;

            if (string.IsNullOrWhiteSpace(rawUrl))
            {
                error = "URL 不能为空。";
                return false;
            }

            string trimmed = rawUrl.Trim();
            if (!Uri.TryCreate(trimmed, UriKind.Absolute, out uri))
            {
                error = $"URL 格式无效：{trimmed}";
                return false;
            }

            if (!string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
                && !string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
            {
                error = $"仅允许 http:// 或 https:// 链接：{trimmed}";
                return false;
            }

            if (string.IsNullOrWhiteSpace(uri.Host))
            {
                error = $"URL 缺少主机名：{trimmed}";
                return false;
            }

            return true;
        }

        public static bool IsSafeProfileDirectoryName(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return false;
            if (name == "." || name == ".." || name.Contains("..")) return false;
            if (name.IndexOfAny(new[] { '/', '\\', ':', '*', '?', '"', '<', '>', '|' }) >= 0) return false;
            foreach (char ch in name)
            {
                if (char.IsControl(ch)) return false;
            }
            return true;
        }

        public static bool IsAbsoluteLocalPath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return false;
            string trimmed = path.Trim();
            // 拒绝 UNC 网络路径（\\server\share）与 Windows 设备路径（\\?\ / \\.\）
            if (trimmed.StartsWith("\\\\", StringComparison.Ordinal) || trimmed.StartsWith("//", StringComparison.Ordinal))
                return false;
            try
            {
                if (!Path.IsPathFullyQualified(trimmed)) return false;
                // 盘符路径必须具备 "X:" 形式（排除只以单个反斜杠开头的根相对路径）
                return trimmed.Length >= 3 && char.IsLetter(trimmed[0]) && trimmed[1] == ':' && (trimmed[2] == '\\' || trimmed[2] == '/');
            }
            catch
            {
                return false;
            }
        }

        private static bool HasParentTraversal(string relativePath)
        {
            string[] segments = relativePath.Split(new[] { '/', '\\' }, StringSplitOptions.RemoveEmptyEntries);
            return segments.Any(s => s == "..");
        }

        private static bool HasCredentialLeak(Uri uri, out string reason)
        {
            reason = string.Empty;
            if (!string.IsNullOrEmpty(uri.UserInfo))
            {
                reason = "URL 内嵌用户名/密码";
                return true;
            }

            foreach (var kv in ParseQueryParameters(uri.Query))
            {
                if (SecretQueryKeys.Contains(kv.Key))
                {
                    reason = kv.Key;
                    return true;
                }
            }

            return false;
        }

        private static void CheckChildId(string scope, string field, string id, HashSet<string> used, ValidationResult result)
        {
            if (string.IsNullOrWhiteSpace(id)) return;
            string trimmed = id.Trim();
            if (!used.Add(trimmed))
                result.AddError(scope, field, $"条目 id「{trimmed}」在同一项目内重复。");
        }

        private static string NormalizeUrlForCompare(Uri uri)
        {
            string path = (uri.AbsolutePath ?? "/").TrimEnd('/');
            if (path.Length == 0) path = "/";
            return $"{uri.Scheme.ToLowerInvariant()}://{uri.IdnHost.ToLowerInvariant()}:{uri.Port}{path}{uri.Query}";
        }

        internal static List<KeyValuePair<string, string>> ParseQueryParameters(string query)
        {
            var list = new List<KeyValuePair<string, string>>();
            if (string.IsNullOrEmpty(query)) return list;

            string q = query.TrimStart('?');
            if (q.Length == 0) return list;

            foreach (string part in q.Split('&', StringSplitOptions.RemoveEmptyEntries))
            {
                int idx = part.IndexOf('=');
                if (idx < 0)
                {
                    list.Add(new KeyValuePair<string, string>(
                        Uri.UnescapeDataString(part.Replace('+', ' ')),
                        string.Empty));
                }
                else
                {
                    string key = Uri.UnescapeDataString(part.Substring(0, idx).Replace('+', ' '));
                    string val = Uri.UnescapeDataString(part.Substring(idx + 1).Replace('+', ' '));
                    list.Add(new KeyValuePair<string, string>(key, val));
                }
            }
            return list;
        }
    }
}
