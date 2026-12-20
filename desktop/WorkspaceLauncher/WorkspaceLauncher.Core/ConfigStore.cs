using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public enum ConfigLoadStatus
    {
        Loaded,
        NotFound,
        UnsupportedVersion,
        Corrupt
    }

    public sealed class ConfigLoadResult
    {
        public ConfigLoadStatus Status { get; set; }
        public WorkspaceConfig Config { get; set; } = new WorkspaceConfig();
        public ValidationResult Validation { get; set; } = new ValidationResult();
        public string FilePath { get; set; } = string.Empty;
        public string Message { get; set; } = string.Empty;
        public IReadOnlyList<string> BackupFiles { get; set; } = Array.Empty<string>();
    }

    public sealed class ConfigImportResult
    {
        public bool Success { get; set; }
        public WorkspaceConfig Config { get; set; }
        public ValidationResult Validation { get; set; } = new ValidationResult();
        public string Message { get; set; } = string.Empty;
    }

    public sealed class ConfigValidationException : InvalidOperationException
    {
        public ValidationResult Validation { get; }

        public ConfigValidationException(ValidationResult validation)
            : base(BuildMessage(validation))
        {
            Validation = validation ?? new ValidationResult();
        }

        private static string BuildMessage(ValidationResult validation)
        {
            if (validation == null || !validation.HasErrors) return "配置校验未通过。";
            return string.Join(Environment.NewLine, validation.Errors.Select(e => e.ToString()));
        }
    }

    /// <summary>
    /// 负责 projects.json 的读写、自动轮转备份（保留最近 10 份）与导入导出校验。
    /// 解析失败或版本不兼容时保留原文件不动，由界面提示从 backups\ 恢复。
    /// </summary>
    public sealed class ConfigStore
    {
        public const int MaxBackups = 10;

        public string DataDir { get; }
        public string ProjectsPath => Path.Combine(DataDir, "projects.json");
        public string BackupsDir => Path.Combine(DataDir, "backups");

        /// <summary>设置页维护的生产主机名清单；保存/导入校验时用于拦截误录 testUrls。</summary>
        public IReadOnlyList<string> ProductionHosts { get; set; } = Array.Empty<string>();

        public ConfigStore(string dataDir)
        {
            if (string.IsNullOrWhiteSpace(dataDir))
                throw new ArgumentException("dataDir 不能为空", nameof(dataDir));
            DataDir = dataDir;
        }

        public ConfigLoadResult Load(IFileSystemProbe fs = null)
        {
            var result = new ConfigLoadResult
            {
                FilePath = ProjectsPath,
                BackupFiles = ListBackups()
            };

            if (!File.Exists(ProjectsPath))
            {
                result.Status = ConfigLoadStatus.NotFound;
                result.Config = new WorkspaceConfig();
                result.Message = "尚未创建项目配置文件。";
                return result;
            }

            try
            {
                string json = File.ReadAllText(ProjectsPath, Encoding.UTF8);
                return ParseAndValidate(json, ProjectsPath, result.BackupFiles, fs, ProductionHosts);
            }
            catch (Exception ex)
            {
                result.Status = ConfigLoadStatus.Corrupt;
                result.Config = new WorkspaceConfig();
                result.Message = "读取 projects.json 失败（原文件已保留未改动）：" + ex.Message;
                return result;
            }
        }

        /// <summary>
        /// 保存配置。onlyProjectIds 为 null 时校验全部项目；传入集合时仅阻断“全局错误 + 本次修改项目的错误”，
        /// 避免某个旧项目里遗留的非法值导致其它项目的保存/排序/删除/置顶全部失败。
        /// </summary>
        public void Save(WorkspaceConfig config, IFileSystemProbe fs = null, IEnumerable<string> onlyProjectIds = null)
        {
            if (config == null) throw new ArgumentNullException(nameof(config));

            config.SchemaVersion = config.SchemaVersion == 0 ? WorkspaceConfig.CurrentSchemaVersion : config.SchemaVersion;
            if (config.Projects != null)
            {
                foreach (var p in config.Projects)
                    p?.EnsureChildIds();
            }

            ValidationResult validation = ConfigValidator.Validate(config, fs, ProductionHosts);
            if (validation.HasErrors)
            {
                if (onlyProjectIds == null)
                    throw new ConfigValidationException(validation);

                var scope = new HashSet<string>(onlyProjectIds.Where(id => !string.IsNullOrWhiteSpace(id)).Select(id => id.Trim()), StringComparer.OrdinalIgnoreCase);
                var blocking = new ValidationResult();
                foreach (ValidationIssue issue in validation.Errors)
                {
                    if (string.IsNullOrEmpty(issue.ProjectId) || scope.Contains(issue.ProjectId))
                        blocking.Issues.Add(issue);
                }
                if (blocking.HasErrors)
                    throw new ConfigValidationException(blocking);
            }

            Directory.CreateDirectory(DataDir);

            // 先把上一版 projects.json 留存到 backups\（保留最近 10 份）；不再额外写 .bak，避免两套备份
            if (File.Exists(ProjectsPath))
            {
                BackupExistingFile(ProjectsPath);
            }

            string json = JsonSerializer.Serialize(config, LauncherJsonContext.Readable.WorkspaceConfig);
            AtomicFile.WriteAllText(ProjectsPath, json, writeBackup: false);
        }

        public void ExportTo(string destinationPath, WorkspaceConfig config, IFileSystemProbe fs = null)
        {
            if (string.IsNullOrWhiteSpace(destinationPath))
                throw new ArgumentException("导出路径不能为空。", nameof(destinationPath));
            if (config == null)
                throw new ArgumentNullException(nameof(config));

            ValidationResult validation = ConfigValidator.Validate(config, fs, ProductionHosts);
            if (validation.HasErrors)
                throw new ConfigValidationException(validation);

            string json = JsonSerializer.Serialize(config, LauncherJsonContext.Readable.WorkspaceConfig);
            AtomicFile.WriteAllText(destinationPath, json, writeBackup: false);
        }

        public ConfigImportResult ImportFromFile(string sourcePath, IFileSystemProbe fs = null)
        {
            if (string.IsNullOrWhiteSpace(sourcePath) || !File.Exists(sourcePath))
            {
                return new ConfigImportResult
                {
                    Success = false,
                    Message = "找不到导入文件：" + sourcePath
                };
            }

            try
            {
                string json = File.ReadAllText(sourcePath, Encoding.UTF8);
                return ImportFromJson(json, sourcePath, fs);
            }
            catch (Exception ex)
            {
                return new ConfigImportResult
                {
                    Success = false,
                    Message = "读取导入文件失败：" + ex.Message
                };
            }
        }

        public ConfigImportResult ImportFromJson(string json, string sourceLabel = "import.json", IFileSystemProbe fs = null)
        {
            ConfigLoadResult parsed = ParseAndValidate(json, sourceLabel, Array.Empty<string>(), fs, ProductionHosts);
            if (parsed.Status != ConfigLoadStatus.Loaded)
            {
                return new ConfigImportResult
                {
                    Success = false,
                    Validation = parsed.Validation,
                    Message = parsed.Message
                };
            }

            if (parsed.Validation.HasErrors)
            {
                return new ConfigImportResult
                {
                    Success = false,
                    Validation = parsed.Validation,
                    Message = "配置校验未通过，未覆盖现有数据：" + Environment.NewLine
                        + string.Join(Environment.NewLine, parsed.Validation.Errors.Select(e => e.ToString()))
                };
            }

            return new ConfigImportResult
            {
                Success = true,
                Config = parsed.Config,
                Validation = parsed.Validation,
                Message = $"校验通过，共 {parsed.Config.Projects.Count} 个项目。"
            };
        }

        public IReadOnlyList<string> ListBackups()
        {
            try
            {
                if (!Directory.Exists(BackupsDir)) return Array.Empty<string>();
                string[] files = Directory.GetFiles(BackupsDir, "projects-*.json");
                Array.Sort(files, StringComparer.OrdinalIgnoreCase);
                Array.Reverse(files);
                return files;
            }
            catch
            {
                return Array.Empty<string>();
            }
        }

        public ConfigImportResult RestoreFromBackup(string backupPath, IFileSystemProbe fs = null)
        {
            ConfigImportResult imported = ImportFromFile(backupPath, fs);
            if (!imported.Success) return imported;

            Save(imported.Config, fs);
            return imported;
        }

        private void BackupExistingFile(string sourcePath)
        {
            Directory.CreateDirectory(BackupsDir);
            string stamp = DateTime.Now.ToString("yyyyMMdd-HHmmss-fff");
            string dest = Path.Combine(BackupsDir, $"projects-{stamp}.json");
            int seq = 1;
            while (File.Exists(dest))
            {
                dest = Path.Combine(BackupsDir, $"projects-{stamp}-{seq:00}.json");
                seq++;
            }

            File.Copy(sourcePath, dest, false);
            PruneBackups();
        }

        private void PruneBackups()
        {
            try
            {
                string[] files = Directory.GetFiles(BackupsDir, "projects-*.json");
                if (files.Length <= MaxBackups) return;
                Array.Sort(files, StringComparer.OrdinalIgnoreCase);
                int removeCount = files.Length - MaxBackups;
                for (int i = 0; i < removeCount; i++)
                {
                    try { File.Delete(files[i]); } catch { }
                }
            }
            catch { }
        }

        private static ConfigLoadResult ParseAndValidate(
            string json,
            string filePath,
            IReadOnlyList<string> backups,
            IFileSystemProbe fs,
            IReadOnlyList<string> productionHosts = null)
        {
            var result = new ConfigLoadResult
            {
                FilePath = filePath,
                BackupFiles = backups
            };

            if (string.IsNullOrWhiteSpace(json))
            {
                result.Status = ConfigLoadStatus.Corrupt;
                result.Message = "配置文件为空（原文件已保留未改动）。";
                return result;
            }

            // 先用 JsonDocument 精确检查 schemaVersion 与根结构
            int schemaVersion;
            try
            {
                using (var doc = JsonDocument.Parse(json, new JsonDocumentOptions { AllowTrailingCommas = true }))
                {
                    if (doc.RootElement.ValueKind != JsonValueKind.Object)
                    {
                        result.Status = ConfigLoadStatus.Corrupt;
                        result.Message = "配置根节点必须是 JSON 对象（原文件已保留未改动）。";
                        return result;
                    }

                    if (!TryGetPropertyCaseInsensitive(doc.RootElement, "schemaVersion", out JsonElement verEl)
                        || verEl.ValueKind != JsonValueKind.Number
                        || !verEl.TryGetInt32(out schemaVersion))
                    {
                        result.Status = ConfigLoadStatus.Corrupt;
                        result.Message = "缺少有效的整数 schemaVersion 字段（原文件已保留未改动）。";
                        return result;
                    }

                    if (schemaVersion > WorkspaceConfig.CurrentSchemaVersion)
                    {
                        result.Status = ConfigLoadStatus.UnsupportedVersion;
                        result.Message = $"配置版本 schemaVersion={schemaVersion} 高于当前工具支持的版本 {WorkspaceConfig.CurrentSchemaVersion}，已拒绝加载，请升级工具（原文件已保留未改动）。";
                        return result;
                    }

                    if (schemaVersion != WorkspaceConfig.CurrentSchemaVersion)
                    {
                        result.Status = ConfigLoadStatus.Corrupt;
                        result.Message = $"不支持的 schemaVersion={schemaVersion}，要求为 {WorkspaceConfig.CurrentSchemaVersion}（原文件已保留未改动）。";
                        return result;
                    }
                }
            }
            catch (JsonException ex)
            {
                result.Status = ConfigLoadStatus.Corrupt;
                result.Message = $"JSON 解析失败（原文件已保留未改动）：{ex.Message}";
                return result;
            }

            WorkspaceConfig config;
            try
            {
                config = JsonSerializer.Deserialize(json, LauncherJsonContext.Readable.WorkspaceConfig);
                if (config == null)
                {
                    result.Status = ConfigLoadStatus.Corrupt;
                    result.Message = "配置文件反序列化为空（原文件已保留未改动）。";
                    return result;
                }
            }
            catch (Exception ex)
            {
                result.Status = ConfigLoadStatus.Corrupt;
                result.Message = $"配置结构解析失败（原文件已保留未改动）：{ex.Message}";
                return result;
            }

            result.Config = config;
            result.Validation = ConfigValidator.Validate(config, fs, productionHosts);
            result.Status = ConfigLoadStatus.Loaded;
            result.Message = result.Validation.HasErrors
                ? "配置已读取，但存在校验错误。"
                : $"已加载 {config.Projects?.Count ?? 0} 个项目。";
            NormalizeNullCollections(config);
            return result;
        }

        /// <summary>读取后规范化空集合与 null 条目，避免后续界面/统计出现空引用崩溃。</summary>
        private static void NormalizeNullCollections(WorkspaceConfig config)
        {
            if (config == null) return;
            config.Projects = (config.Projects ?? new List<ProjectConfig>())
                .Where(p => p != null)
                .ToList();
            foreach (ProjectConfig p in config.Projects)
            {
                p.TestUrls = (p.TestUrls ?? new List<UrlEntry>()).Where(e => e != null).ToList();
                p.ProdUrls = (p.ProdUrls ?? new List<UrlEntry>()).Where(e => e != null).ToList();
                p.Folders = (p.Folders ?? new List<FolderEntry>()).Where(e => e != null).ToList();
                p.Tools = (p.Tools ?? new List<ToolEntry>()).Where(e => e != null).ToList();
                p.Aliases = (p.Aliases ?? new List<string>()).Where(a => !string.IsNullOrWhiteSpace(a)).ToList();
                p.Scenes = (p.Scenes ?? new List<SceneConfig>()).Where(s => s != null).ToList();
                p.Browser = p.Browser ?? new BrowserConfig();
                if (p.CrScaffold != null)
                    p.CrScaffold.SubDirs = (p.CrScaffold.SubDirs ?? new List<string>()).Where(s => s != null).ToList();
            }
        }

        private static bool TryGetPropertyCaseInsensitive(JsonElement obj, string name, out JsonElement value)
        {
            foreach (var prop in obj.EnumerateObject())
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
