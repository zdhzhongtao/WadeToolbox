using System;
using System.Collections.Generic;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    /// <summary>
    /// 负责把项目配置翻译为有序的待执行动作列表。
    /// 安全红线：PlanWorkStart（一键开工）永远不包含 prodUrls。
    /// </summary>
    public static class ActionPlanner
    {
        /// <summary>
        /// 生成“一键开工”动作列表：测试链接 → 目录 → 笔记 → 工具。
        /// 严格剔除所有生产链接（prodUrls）。
        /// </summary>
        public static IReadOnlyList<LauncherAction> PlanWorkStart(ProjectConfig project)
        {
            var actions = new List<LauncherAction>();
            if (project == null) return actions;

            if (project.TestUrls != null)
            {
                for (int i = 0; i < project.TestUrls.Count; i++)
                {
                    UrlEntry entry = project.TestUrls[i];
                    if (entry == null) continue;
                    actions.Add(PlanSingleUrl(project, entry, isProduction: false, fallbackId: $"test-{i + 1}"));
                }
            }

            if (project.Folders != null)
            {
                for (int i = 0; i < project.Folders.Count; i++)
                {
                    FolderEntry entry = project.Folders[i];
                    if (entry == null) continue;
                    actions.Add(PlanSingleFolder(project, entry, fallbackId: $"folder-{i + 1}"));
                }
            }

            if (HasConfiguredNote(project.Note))
            {
                actions.Add(PlanSingleNote(project, project.Note));
            }

            if (project.Tools != null)
            {
                for (int i = 0; i < project.Tools.Count; i++)
                {
                    ToolEntry entry = project.Tools[i];
                    if (entry == null) continue;
                    actions.Add(PlanSingleTool(project, entry, fallbackId: $"tool-{i + 1}"));
                }
            }

            return actions;
        }

        /// <summary>
        /// 按场景模板生成动作列表：遵循 ActionIds 顺序，跳过未知 id、重复 id 与生产入口（生产入口永不批量执行）。
        /// </summary>
        public static IReadOnlyList<LauncherAction> PlanScene(ProjectConfig project, SceneConfig scene)
        {
            var actions = new List<LauncherAction>();
            if (project == null || scene?.ActionIds == null) return actions;

            var prodIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (project.ProdUrls != null)
            {
                foreach (UrlEntry prod in project.ProdUrls)
                {
                    if (prod != null && !string.IsNullOrWhiteSpace(prod.Id))
                        prodIds.Add(prod.Id.Trim());
                }
            }

            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < scene.ActionIds.Count; i++)
            {
                string id = (scene.ActionIds[i] ?? string.Empty).Trim();
                if (id.Length == 0 || !seen.Add(id) || prodIds.Contains(id)) continue;

                LauncherAction planned = PlanById(project, id);
                if (planned != null) actions.Add(planned);
            }

            return actions;
        }

        public static LauncherAction PlanById(ProjectConfig project, string actionId)
        {
            if (project == null || string.IsNullOrWhiteSpace(actionId)) return null;
            string id = actionId.Trim();

            if (project.TestUrls != null)
            {
                for (int i = 0; i < project.TestUrls.Count; i++)
                {
                    UrlEntry entry = project.TestUrls[i];
                    if (entry == null) continue;
                    string entryId = string.IsNullOrWhiteSpace(entry.Id) ? $"test-{i + 1}" : entry.Id.Trim();
                    if (string.Equals(entryId, id, StringComparison.OrdinalIgnoreCase))
                        return PlanSingleUrl(project, entry, isProduction: false, fallbackId: $"test-{i + 1}");
                }
            }

            if (project.Folders != null)
            {
                for (int i = 0; i < project.Folders.Count; i++)
                {
                    FolderEntry entry = project.Folders[i];
                    if (entry == null) continue;
                    string entryId = string.IsNullOrWhiteSpace(entry.Id) ? $"folder-{i + 1}" : entry.Id.Trim();
                    if (string.Equals(entryId, id, StringComparison.OrdinalIgnoreCase))
                        return PlanSingleFolder(project, entry, fallbackId: $"folder-{i + 1}");
                }
            }

            if (HasConfiguredNote(project.Note))
            {
                string noteId = string.IsNullOrWhiteSpace(project.Note.Id) ? "note-1" : project.Note.Id.Trim();
                if (string.Equals(noteId, id, StringComparison.OrdinalIgnoreCase))
                    return PlanSingleNote(project, project.Note);
            }

            if (project.Tools != null)
            {
                for (int i = 0; i < project.Tools.Count; i++)
                {
                    ToolEntry entry = project.Tools[i];
                    if (entry == null) continue;
                    string entryId = string.IsNullOrWhiteSpace(entry.Id) ? $"tool-{i + 1}" : entry.Id.Trim();
                    if (string.Equals(entryId, id, StringComparison.OrdinalIgnoreCase))
                        return PlanSingleTool(project, entry, fallbackId: $"tool-{i + 1}");
                }
            }

            return null;
        }

        public static LauncherAction PlanSingleUrl(ProjectConfig project, UrlEntry entry, bool isProduction, string fallbackId = null)
        {
            if (project == null) throw new ArgumentNullException(nameof(project));
            if (entry == null) throw new ArgumentNullException(nameof(entry));

            string profile = project.Browser?.ProfileDirectory?.Trim() ?? string.Empty;
            string prefix = isProduction ? "prod" : "test";
            return new LauncherAction
            {
                EntryId = !string.IsNullOrWhiteSpace(entry.Id) ? entry.Id.Trim() : (fallbackId ?? prefix),
                ProjectId = project.Id ?? string.Empty,
                ProjectName = project.Name ?? string.Empty,
                Type = isProduction ? ActionType.ProdUrl : ActionType.TestUrl,
                Label = entry.Label ?? entry.Url ?? string.Empty,
                Target = (entry.Url ?? string.Empty).Trim(),
                ProfileDirectory = profile,
                IsProduction = isProduction,
                UseDefaultBrowser = string.IsNullOrEmpty(profile)
            };
        }

        public static LauncherAction PlanSingleFolder(ProjectConfig project, FolderEntry entry, string fallbackId = null)
        {
            if (project == null) throw new ArgumentNullException(nameof(project));
            if (entry == null) throw new ArgumentNullException(nameof(entry));

            return new LauncherAction
            {
                EntryId = !string.IsNullOrWhiteSpace(entry.Id) ? entry.Id.Trim() : (fallbackId ?? "folder"),
                ProjectId = project.Id ?? string.Empty,
                ProjectName = project.Name ?? string.Empty,
                Type = ActionType.Folder,
                Label = entry.Label ?? entry.Path ?? string.Empty,
                Target = (entry.Path ?? string.Empty).Trim(),
                IsProduction = false
            };
        }

        public static LauncherAction PlanSingleTool(ProjectConfig project, ToolEntry entry, string fallbackId = null)
        {
            if (project == null) throw new ArgumentNullException(nameof(project));
            if (entry == null) throw new ArgumentNullException(nameof(entry));

            string[] args = entry.Args != null ? entry.Args.ToArray() : Array.Empty<string>();
            return new LauncherAction
            {
                EntryId = !string.IsNullOrWhiteSpace(entry.Id) ? entry.Id.Trim() : (fallbackId ?? "tool"),
                ProjectId = project.Id ?? string.Empty,
                ProjectName = project.Name ?? string.Empty,
                Type = ActionType.Tool,
                Label = entry.Label ?? entry.Exe ?? string.Empty,
                Target = (entry.Exe ?? string.Empty).Trim(),
                Arguments = args,
                IsProduction = false
            };
        }

        public static LauncherAction PlanSingleNote(ProjectConfig project, NoteConfig note)
        {
            if (project == null) throw new ArgumentNullException(nameof(project));
            if (note == null) throw new ArgumentNullException(nameof(note));

            string type = (note.Type ?? "file").Trim().ToLowerInvariant();
            string entryId = !string.IsNullOrWhiteSpace(note.Id) ? note.Id.Trim() : "note-1";
            if (type == "obsidian")
            {
                string vault = (note.Vault ?? string.Empty).Trim();
                string path = (note.Path ?? string.Empty).Trim();
                return new LauncherAction
                {
                    EntryId = entryId,
                    ProjectId = project.Id ?? string.Empty,
                    ProjectName = project.Name ?? string.Empty,
                    Type = ActionType.ObsidianNote,
                    Label = !string.IsNullOrWhiteSpace(note.Label) ? note.Label.Trim() : $"Obsidian：{path}",
                    Vault = vault,
                    Target = BuildObsidianUri(vault, path),
                    IsProduction = false
                };
            }

            return new LauncherAction
            {
                EntryId = entryId,
                ProjectId = project.Id ?? string.Empty,
                ProjectName = project.Name ?? string.Empty,
                Type = ActionType.FileNote,
                Label = !string.IsNullOrWhiteSpace(note.Label) ? note.Label.Trim() : (note.Path ?? "本地笔记"),
                Target = (note.Path ?? string.Empty).Trim(),
                IsProduction = false
            };
        }

        public static bool HasConfiguredNote(NoteConfig note)
        {
            if (note == null) return false;
            return !string.IsNullOrWhiteSpace(note.Path) || !string.IsNullOrWhiteSpace(note.Vault);
        }

        public static string BuildObsidianUri(string vault, string relativePath)
        {
            string v = (vault ?? string.Empty).Trim();
            string p = (relativePath ?? string.Empty).Trim().Replace('\\', '/');
            return "obsidian://open?vault=" + Uri.EscapeDataString(v) + "&file=" + Uri.EscapeDataString(p);
        }
    }
}
