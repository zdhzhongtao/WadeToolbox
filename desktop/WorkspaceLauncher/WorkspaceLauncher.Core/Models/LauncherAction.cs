using System;

namespace WorkspaceLauncher.Core.Models
{
    /// <summary>
    /// 经 ActionPlanner 生成的单个待执行动作。
    /// </summary>
    public sealed class LauncherAction
    {
        public string EntryId { get; set; } = string.Empty;
        public string ProjectId { get; set; } = string.Empty;
        public string ProjectName { get; set; } = string.Empty;
        public ActionType Type { get; set; }
        public string Label { get; set; } = string.Empty;
        /// <summary>URL、目录路径、exe 绝对路径、笔记路径或 obsidian:// URI。</summary>
        public string Target { get; set; } = string.Empty;
        /// <summary>传给工具 exe 的参数数组（禁止拼成命令行字符串）。</summary>
        public string[] Arguments { get; set; } = Array.Empty<string>();
        /// <summary>Edge Profile 目录名；空表示系统默认浏览器。</summary>
        public string ProfileDirectory { get; set; } = string.Empty;
        /// <summary>Obsidian 库名（仅 ObsidianNote）。</summary>
        public string Vault { get; set; } = string.Empty;
        /// <summary>是否属于生产环境入口（绝不进入一键开工，且启动前必须二次确认）。</summary>
        public bool IsProduction { get; set; }
        /// <summary>未配置 Profile 时回退系统默认浏览器，仅用于界面提示。</summary>
        public bool UseDefaultBrowser { get; set; }
    }

    public enum ActionExecutionStatus
    {
        Pending,
        Running,
        Succeeded,
        Failed,
        Skipped
    }

    public sealed class ActionExecutionResult
    {
        public LauncherAction Action { get; set; }
        public bool Success { get; set; }
        public string Message { get; set; } = string.Empty;
        public string ErrorDetail { get; set; } = string.Empty;
        public DateTimeOffset Timestamp { get; set; } = DateTimeOffset.Now;

        public static ActionExecutionResult Ok(LauncherAction action, string message) =>
            new ActionExecutionResult
            {
                Action = action,
                Success = true,
                Message = message ?? "已打开",
                Timestamp = DateTimeOffset.Now
            };

        public static ActionExecutionResult Fail(LauncherAction action, string message, string detail = null) =>
            new ActionExecutionResult
            {
                Action = action,
                Success = false,
                Message = message ?? "打开失败",
                ErrorDetail = detail ?? string.Empty,
                Timestamp = DateTimeOffset.Now
            };
    }
}
