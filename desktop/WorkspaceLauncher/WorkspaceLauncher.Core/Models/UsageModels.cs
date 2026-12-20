using System;
using System.Collections.Generic;

namespace WorkspaceLauncher.Core.Models
{
    public sealed class ProjectUsageRecord
    {
        public string ProjectId { get; set; } = string.Empty;
        public DateTimeOffset? LastLaunchedAt { get; set; }
        public int LaunchCount { get; set; }
    }

    public sealed class UsageData
    {
        public int Version { get; set; } = 1;
        public List<ProjectUsageRecord> Projects { get; set; } = new List<ProjectUsageRecord>();
    }

    public sealed class LaunchLogEntry
    {
        public DateTimeOffset Timestamp { get; set; }
        public string BatchId { get; set; } = string.Empty;
        public string ProjectId { get; set; } = string.Empty;
        public string ProjectName { get; set; } = string.Empty;
        public string ActionType { get; set; } = string.Empty;
        public string ActionLabel { get; set; } = string.Empty;
        public bool Success { get; set; }
        public string Summary { get; set; } = string.Empty;
    }
}
