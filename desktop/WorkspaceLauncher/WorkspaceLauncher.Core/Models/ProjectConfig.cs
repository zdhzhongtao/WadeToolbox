using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace WorkspaceLauncher.Core.Models
{
    /// <summary>
    /// projects.json 根对象（schemaVersion = 1）。
    /// </summary>
    public sealed class WorkspaceConfig
    {
        public const int CurrentSchemaVersion = 1;

        [JsonIgnore(Condition = JsonIgnoreCondition.Never)]
        public int SchemaVersion { get; set; } = CurrentSchemaVersion;

        public List<ProjectConfig> Projects { get; set; } = new List<ProjectConfig>();

        public WorkspaceConfig Clone()
        {
            string json = JsonSerializer.Serialize(this, LauncherJsonContext.Default.WorkspaceConfig);
            return JsonSerializer.Deserialize(json, LauncherJsonContext.Default.WorkspaceConfig) ?? new WorkspaceConfig();
        }
    }

    public sealed class ProjectConfig
    {
        public string Id { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
        public string Group { get; set; } = string.Empty;
        public List<string> Aliases { get; set; } = new List<string>();
        public bool Pinned { get; set; }
        public bool Disabled { get; set; }

        public BrowserConfig Browser { get; set; } = new BrowserConfig();
        public List<UrlEntry> TestUrls { get; set; } = new List<UrlEntry>();
        public List<UrlEntry> ProdUrls { get; set; } = new List<UrlEntry>();
        public List<FolderEntry> Folders { get; set; } = new List<FolderEntry>();
        public List<ToolEntry> Tools { get; set; } = new List<ToolEntry>();
        public NoteConfig Note { get; set; }

        // ── 扩展字段（场景模板 / CR 脚手架 / VPN 提示 / WorkIndex 联动） ──
        public string VpnHint { get; set; }
        public CrScaffoldConfig CrScaffold { get; set; }
        public string WorkIndexProject { get; set; }
        public List<SceneConfig> Scenes { get; set; }

        public ProjectConfig Clone()
        {
            string json = JsonSerializer.Serialize(this, LauncherJsonContext.Default.ProjectConfig);
            return JsonSerializer.Deserialize(json, LauncherJsonContext.Default.ProjectConfig) ?? new ProjectConfig();
        }

        public void EnsureChildIds()
        {
            EnsureIds(TestUrls, "test", e => e.Id, (e, v) => e.Id = v);
            EnsureIds(ProdUrls, "prod", e => e.Id, (e, v) => e.Id = v);
            EnsureIds(Folders, "folder", e => e.Id, (e, v) => e.Id = v);
            EnsureIds(Tools, "tool", e => e.Id, (e, v) => e.Id = v);
            EnsureIds(Note != null ? new List<NoteConfig> { Note } : new List<NoteConfig>(), "note", e => e.Id, (e, v) => e.Id = v);
            EnsureIds(Scenes, "scene", e => e.Id, (e, v) => e.Id = v);
        }

        private static void EnsureIds<T>(
            List<T> items,
            string prefix,
            Func<T, string> getter,
            Action<T, string> setter)
        {
            if (items == null) return;
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var item in items)
            {
                if (item == null) continue;
                string existing = getter(item);
                if (!string.IsNullOrWhiteSpace(existing))
                    used.Add(existing.Trim());
            }

            int seq = 1;
            foreach (var item in items)
            {
                if (item == null) continue;
                if (!string.IsNullOrWhiteSpace(getter(item))) continue;
                string candidate;
                do
                {
                    candidate = prefix + "-" + seq++;
                } while (!used.Add(candidate));
                setter(item, candidate);
            }
        }
    }

    public sealed class BrowserConfig
    {
        public string ProfileDirectory { get; set; } = string.Empty;
    }

    public sealed class UrlEntry
    {
        public string Id { get; set; }
        public string Label { get; set; } = string.Empty;
        public string Url { get; set; } = string.Empty;
    }

    public sealed class FolderEntry
    {
        public string Id { get; set; }
        public string Label { get; set; } = string.Empty;
        public string Path { get; set; } = string.Empty;
    }

    public sealed class ToolEntry
    {
        public string Id { get; set; }
        public string Label { get; set; } = string.Empty;
        public string Exe { get; set; } = string.Empty;
        public List<string> Args { get; set; } = new List<string>();
    }

    public sealed class NoteConfig
    {
        public string Id { get; set; }
        public string Label { get; set; } = string.Empty;
        /// <summary>"obsidian" 或 "file"。</summary>
        public string Type { get; set; } = "file";
        /// <summary>Obsidian 库名（仅 type = obsidian 使用）。</summary>
        public string Vault { get; set; }
        /// <summary>Obsidian 库内相对路径，或本地文件绝对路径。</summary>
        public string Path { get; set; } = string.Empty;
    }

    /// <summary>标准化 CR / 排查目录脚手架配置：仅允许在 WorkRoot 下创建目录与模板 `.md`。</summary>
    public sealed class CrScaffoldConfig
    {
        public string WorkRoot { get; set; } = string.Empty;
        public string Prefix { get; set; } = string.Empty;
        public List<string> SubDirs { get; set; } = new List<string>();
    }

    /// <summary>场景模板配置：Name 为场景显示名，ActionIds 引用项目内测试链接 / 目录 / 工具 / 笔记的稳定 id（生产入口永不自动执行）。</summary>
    public sealed class SceneConfig
    {
        public string Id { get; set; } = string.Empty;
        public string Name { get; set; } = string.Empty;
        public List<string> ActionIds { get; set; } = new List<string>();
    }
}
