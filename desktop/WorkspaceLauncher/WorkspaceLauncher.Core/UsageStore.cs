using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    /// <summary>
    /// 管理最近使用统计（usage.json）与启动动作日志（launch.log，最多保留最近 100 条，自动轮转）。
    /// 两者均可安全删除并自动重建。
    /// </summary>
    public sealed class UsageStore
    {
        public const int MaxLogEntries = 100;
        private readonly object _logGate = new object();

        public string DataDir { get; }
        public string UsagePath => Path.Combine(DataDir, "usage.json");
        public string LogPath => Path.Combine(DataDir, "launch.log");

        public UsageStore(string dataDir)
        {
            if (string.IsNullOrWhiteSpace(dataDir))
                throw new ArgumentException("dataDir 不能为空", nameof(dataDir));
            DataDir = dataDir;
        }

        public UsageData LoadUsage()
        {
            try
            {
                UsageData data = AtomicFile.ReadJson(UsagePath, LauncherJsonContext.Readable.UsageData);
                if (data == null) return new UsageData();
                if (data.Projects == null) data.Projects = new List<ProjectUsageRecord>();
                return data;
            }
            catch
            {
                return new UsageData();
            }
        }

        public void SaveUsage(UsageData data)
        {
            if (data == null) return;
            Directory.CreateDirectory(DataDir);
            string json = JsonSerializer.Serialize(data, LauncherJsonContext.Readable.UsageData);
            AtomicFile.WriteAllText(UsagePath, json, writeBackup: true);
        }

        /// <summary>
        /// 记录一次项目启动（按批次调用一次，不对批内单个动作重复累加）。
        /// </summary>
        public UsageData RecordProjectLaunch(string projectId, DateTimeOffset? timestamp = null)
        {
            if (string.IsNullOrWhiteSpace(projectId)) return LoadUsage();

            UsageData data = LoadUsage();
            DateTimeOffset now = timestamp ?? DateTimeOffset.Now;

            ProjectUsageRecord rec = data.Projects.FirstOrDefault(
                p => p != null && string.Equals(p.ProjectId, projectId, StringComparison.OrdinalIgnoreCase));

            if (rec == null)
            {
                rec = new ProjectUsageRecord
                {
                    ProjectId = projectId,
                    LaunchCount = 0
                };
                data.Projects.Add(rec);
            }

            rec.LaunchCount += 1;
            rec.LastLaunchedAt = now;
            SaveUsage(data);
            return data;
        }

        public ProjectUsageRecord GetRecord(UsageData data, string projectId)
        {
            if (data?.Projects == null || string.IsNullOrWhiteSpace(projectId)) return null;
            return data.Projects.FirstOrDefault(
                p => p != null && string.Equals(p.ProjectId, projectId, StringComparison.OrdinalIgnoreCase));
        }

        public IReadOnlyList<ProjectConfig> SortProjects(
            IEnumerable<ProjectConfig> projects,
            UsageData usage,
            bool sortByRecent)
        {
            if (projects == null) return Array.Empty<ProjectConfig>();

            var indexed = projects
                .Where(p => p != null)
                .Select((p, idx) => new
                {
                    Project = p,
                    Index = idx,
                    Record = GetRecord(usage, p.Id)
                });

            return indexed
                .OrderBy(x => x.Project.Disabled ? 1 : 0)
                .ThenBy(x => x.Project.Pinned ? 0 : 1)
                .ThenByDescending(x => sortByRecent ? (x.Record?.LastLaunchedAt ?? DateTimeOffset.MinValue) : DateTimeOffset.MinValue)
                .ThenBy(x => x.Index)
                .Select(x => x.Project)
                .ToList();
        }

        public void AppendLog(LaunchLogEntry entry)
        {
            if (entry == null) return;
            AppendLogs(new[] { entry });
        }

        public void AppendLogs(IEnumerable<LaunchLogEntry> newEntries)
        {
            if (newEntries == null) return;
            var batch = newEntries.Where(e => e != null).ToList();
            if (batch.Count == 0) return;

            lock (_logGate)
            {
                Directory.CreateDirectory(DataDir);
                List<string> lines = new List<string>();
                if (File.Exists(LogPath))
                {
                    try
                    {
                        lines.AddRange(File.ReadAllLines(LogPath, Encoding.UTF8)
                            .Where(l => !string.IsNullOrWhiteSpace(l)));
                    }
                    catch
                    {
                        lines.Clear();
                    }
                }

                foreach (LaunchLogEntry e in batch)
                    lines.Add(FormatLine(e));

                if (lines.Count > MaxLogEntries)
                    lines = lines.Skip(lines.Count - MaxLogEntries).ToList();

                string content = string.Join(Environment.NewLine, lines) + Environment.NewLine;
                AtomicFile.WriteAllText(LogPath, content, writeBackup: false);
            }
        }

        public IReadOnlyList<LaunchLogEntry> ReadRecentLogs()
        {
            lock (_logGate)
            {
                if (!File.Exists(LogPath)) return Array.Empty<LaunchLogEntry>();

                string[] lines;
                try
                {
                    lines = File.ReadAllLines(LogPath, Encoding.UTF8);
                }
                catch
                {
                    return Array.Empty<LaunchLogEntry>();
                }

                var entries = new List<LaunchLogEntry>();
                for (int i = lines.Length - 1; i >= 0; i--)
                {
                    LaunchLogEntry parsed = ParseLine(lines[i]);
                    if (parsed != null) entries.Add(parsed);
                }
                return entries;
            }
        }

        public void ClearLogs()
        {
            lock (_logGate)
            {
                try
                {
                    if (File.Exists(LogPath)) File.Delete(LogPath);
                }
                catch { }
            }
        }

        private static string FormatLine(LaunchLogEntry e)
        {
            string ts = (e.Timestamp == default ? DateTimeOffset.Now : e.Timestamp)
                .ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture);
            string status = e.Success ? "OK" : "FAIL";
            return string.Join(" | ",
                ts,
                status,
                Sanitize(e.BatchId),
                Sanitize(e.ProjectId),
                Sanitize(e.ProjectName),
                Sanitize(e.ActionType),
                Sanitize(e.ActionLabel),
                Sanitize(e.Summary));
        }

        private static LaunchLogEntry ParseLine(string line)
        {
            if (string.IsNullOrWhiteSpace(line)) return null;
            string[] parts = line.Split(new[] { " | " }, 8, StringSplitOptions.None);
            if (parts.Length < 8) return null;

            DateTimeOffset ts;
            if (!DateTimeOffset.TryParse(parts[0], CultureInfo.InvariantCulture, DateTimeStyles.AssumeLocal, out ts))
                ts = DateTimeOffset.MinValue;

            return new LaunchLogEntry
            {
                Timestamp = ts,
                Success = string.Equals(parts[1], "OK", StringComparison.OrdinalIgnoreCase),
                BatchId = parts[2],
                ProjectId = parts[3],
                ProjectName = parts[4],
                ActionType = parts[5],
                ActionLabel = parts[6],
                Summary = parts[7]
            };
        }

        private static string Sanitize(string text)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            return text
                .Replace("\r\n", " ")
                .Replace('\r', ' ')
                .Replace('\n', ' ')
                .Replace(" | ", " / ")
                .Replace('|', '¦')
                .Trim();
        }
    }
}
