using System;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 在 Markdown 源码中按顺序切换第 N 个 GFM 任务列表项（- [ ] ↔ - [x]）。
    /// 跳过围栏代码块（``` / ~~~），避免误改示例代码里的 checkbox。
    /// </summary>
    public static class TaskListToggler
    {
        private static readonly Regex FenceLine = new Regex(
            @"^\s{0,3}(?:>\s*)*(`{3,}|~{3,})(.*)$",
            RegexOptions.Compiled);

        private static readonly Regex TaskLine = new Regex(
            @"^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)([ xX])(\](?:\s|$))",
            RegexOptions.Compiled);

        /// <summary>
        /// 切换第 <paramref name="taskIndex"/> 个（0-based）任务框状态。
        /// 找不到对应项时返回原文本且 <paramref name="changed"/> 为 false。
        /// </summary>
        public static string Toggle(string markdown, int taskIndex, out bool changed, out bool newChecked)
        {
            changed = false;
            newChecked = false;
            if (string.IsNullOrEmpty(markdown) || taskIndex < 0) return markdown ?? string.Empty;

            bool useCrLf = markdown.Contains("\r\n");
            string normalized = markdown.Replace("\r\n", "\n").Replace('\r', '\n');
            string[] lines = normalized.Split('\n');

            char fenceChar = '\0';
            int fenceLen = 0;
            int current = 0;

            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                var fence = FenceLine.Match(line);
                if (fence.Success)
                {
                    string marker = fence.Groups[1].Value;
                    string info = fence.Groups[2].Value;
                    if (fenceChar == '\0')
                    {
                        // CommonMark 规则：反引号开围栏的 info string 不能包含反引号
                        if (marker[0] != '`' || info.IndexOf('`') < 0)
                        {
                            fenceChar = marker[0];
                            fenceLen = marker.Length;
                            continue;
                        }
                    }
                    else if (marker[0] == fenceChar && marker.Length >= fenceLen && string.IsNullOrWhiteSpace(info))
                    {
                        // CommonMark 规则：闭围栏后只能有空白字符，绝不允许带 info string
                        fenceChar = '\0';
                        fenceLen = 0;
                        continue;
                    }
                }

                if (fenceChar != '\0') continue;

                var m = TaskLine.Match(line);
                if (!m.Success) continue;

                if (current == taskIndex)
                {
                    bool wasChecked = m.Groups[2].Value != " ";
                    newChecked = !wasChecked;
                    string replacement = newChecked ? "x" : " ";
                    lines[i] = line.Substring(0, m.Groups[2].Index)
                               + replacement
                               + line.Substring(m.Groups[2].Index + m.Groups[2].Length);
                    changed = true;
                    break;
                }
                current++;
            }

            if (!changed) return markdown;
            string joined = string.Join("\n", lines);
            return useCrLf ? joined.Replace("\n", "\r\n") : joined;
        }
    }
}
