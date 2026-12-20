using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.RegularExpressions;

namespace AiCliConsoleTray.Core
{
    /// <summary>Builds allow-listed aicli arguments so UI input can never inject shell commands.</summary>
    public static class TrayCommandPlanner
    {
        private static readonly Regex PresetToken = new Regex(@"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$", RegexOptions.Compiled);
        public static readonly string[] Tools = { "claude", "codex", "kimi" };

        public static IReadOnlyList<string> StatusArguments() => new[] { "status", "--json" };

        public static IReadOnlyList<string> ProvidersArguments() => new[] { "providers", "--json" };

        public static IReadOnlyList<string> CredentialsArguments(int warningDays)
        {
            int days = warningDays > 0 && warningDays <= 365 ? warningDays : 7;
            return new[] { "creds-health", "list", "--window", days.ToString(CultureInfo.InvariantCulture), "--json" };
        }

        public static IReadOnlyList<string> BuildSwitchArguments(string tool, string preset)
        {
            if (Array.IndexOf(Tools, tool ?? "") < 0)
            {
                throw new ArgumentException("未知工具：" + tool, nameof(tool));
            }
            if (string.IsNullOrEmpty(preset) || !PresetToken.IsMatch(preset))
            {
                throw new ArgumentException("预设名不合法：" + preset, nameof(preset));
            }
            return new[] { "use", tool, preset, "--yes", "--json" };
        }

        public static string BuildBalloonText(IReadOnlyList<CredAlertInfo> alerts)
        {
            if (alerts == null || alerts.Count == 0)
            {
                return "";
            }
            const int max = 200;
            string prefix = alerts.Count + " 项凭据到期提醒：";
            var parts = new List<string>();
            int used = TextLength(prefix);
            foreach (CredAlertInfo alert in alerts)
            {
                string part = alert.Label + "（" + alert.Message + "）";
                int extra = TextLength(part) + (parts.Count > 0 ? 1 : 0);
                if (used + extra > max) break;
                parts.Add(part);
                used += extra;
            }
            if (parts.Count == 0)
            {
                // 第一条就超长时至少保留截断后的摘要，保证提示有用
                string first = ComposeLabel(alerts[0]);
                int room = Math.Max(0, max - TextLength(prefix) - 1);
                return prefix + TruncateTextElements(first, room);
            }
            string text = prefix + string.Join("；", parts);
            if (alerts.Count > parts.Count)
            {
                int room = max - TextLength(text);
                const string more = " 等";
                if (room >= TextLength(more)) text += more;
            }
            return text.Length <= max ? text : TruncateTextElements(text, max);
        }

        private static string ComposeLabel(CredAlertInfo alert) =>
            alert.Label + "（" + alert.Message + "）";

        private static int TextLength(string s) => string.IsNullOrEmpty(s) ? 0 : s.Length;

        /// <summary>按 UTF-16 文本元素截断，避免切断代理对（emoji 等）。</summary>
        private static string TruncateTextElements(string text, int maxElements)
        {
            var info = new StringInfo(text ?? "");
            if (info.LengthInTextElements <= maxElements) return text ?? "";
            if (maxElements <= 0) return "";
            return info.SubstringByTextElements(0, maxElements);
        }
    }
}
