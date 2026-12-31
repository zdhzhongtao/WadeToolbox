using System;
using System.Collections.Generic;

namespace MdViewer.Core
{
    public sealed class DiffLineRange
    {
        /// <summary>0-based 起始行号（含）。</summary>
        public int StartLine { get; set; }

        /// <summary>0-based 结束行号（含）。</summary>
        public int EndLine { get; set; }
    }

    public sealed class DiffLine
    {
        /// <summary>' ' 上下文、'+' 新增、'-' 删除。</summary>
        public char Kind { get; set; }
        public int? OldLineNumber { get; set; }
        public int? NewLineNumber { get; set; }
        public string Text { get; set; } = string.Empty;
    }

    public sealed class DiffHunk
    {
        public int OldStart { get; set; }
        public int OldCount { get; set; }
        public int NewStart { get; set; }
        public int NewCount { get; set; }
        public List<DiffLine> Lines { get; set; } = new List<DiffLine>();
    }

    public sealed class TextDiffSummary
    {
        public List<DiffLineRange> ChangedNewRanges { get; set; } = new List<DiffLineRange>();
        public List<DiffHunk> Hunks { get; set; } = new List<DiffHunk>();
        public int AddedLines { get; set; }
        public int RemovedLines { get; set; }
        public bool HasChanges => AddedLines > 0 || RemovedLines > 0;
    }

    /// <summary>
    /// 轻量纯 C# 行级文本 Diff 引擎（Myers O(ND) 算法，超过 15,000 行或编辑距离过大时自动安全降级为分段哈希比对）。
    /// 支撑阅读态外部热重载变更段落高亮，以及编辑态外部冲突对比弹窗。
    /// </summary>
    public static class TextDiff
    {
        public const int MaxExactLines = 15_000;
        private const int MaxMyersD = 2000;

        public static TextDiffSummary Compute(string oldText, string newText, int contextLines = 3)
        {
            string[] oldLines = SplitLines(oldText);
            string[] newLines = SplitLines(newText);

            List<EditOp> ops;
            if (oldLines.Length + newLines.Length > MaxExactLines)
            {
                ops = ComputeFallbackChunkDiff(oldLines, newLines);
            }
            else
            {
                ops = ComputeMyersWithTrim(oldLines, newLines);
            }

            var summary = new TextDiffSummary();
            var changedNewLines = new List<int>();
            foreach (var op in ops)
            {
                if (op.Kind == '+')
                {
                    summary.AddedLines++;
                    if (op.NewIndex >= 0) changedNewLines.Add(op.NewIndex);
                }
                else if (op.Kind == '-')
                {
                    summary.RemovedLines++;
                }
            }

            summary.ChangedNewRanges = MergeRanges(changedNewLines);
            summary.Hunks = BuildUnifiedHunks(ops, Math.Max(0, contextLines));
            return summary;
        }

        public static List<DiffLineRange> ComputeChangedNewLines(string oldText, string newText)
        {
            return Compute(oldText, newText, 0).ChangedNewRanges;
        }

        public static List<DiffHunk> ComputeUnifiedHunks(string oldText, string newText, int contextLines = 3)
        {
            return Compute(oldText, newText, contextLines).Hunks;
        }

        /// <summary>
        /// 将旧文档的 0-based 源码行号映射到新文档对应的 0-based 行号（外部修改保活滚动位置用）。
        /// 越界时安全钳制到 [0, maxLine]。
        /// </summary>
        public static int MapLine(string oldText, string newText, int oldZeroBasedLine)
        {
            if (oldZeroBasedLine <= 0) return 0;
            string[] oldLines = SplitLines(oldText);
            string[] newLines = SplitLines(newText);
            if (newLines.Length == 0) return 0;
            if (oldLines.Length == 0) return 0;

            int target = Math.Min(oldZeroBasedLine, oldLines.Length - 1);
            List<EditOp> ops = oldLines.Length + newLines.Length > MaxExactLines
                ? ComputeFallbackChunkDiff(oldLines, newLines)
                : ComputeMyersWithTrim(oldLines, newLines);

            int lastNewLine = 0;
            int pendingOldDeleted = 0;
            bool inDeletedTarget = false;
            int deleteStartNew = 0;

            for (int i = 0; i < ops.Count; i++)
            {
                var op = ops[i];
                if (op.NewIndex >= 0)
                {
                    if (inDeletedTarget)
                        return Math.Max(0, Math.Min(newLines.Length - 1, op.NewIndex));
                    lastNewLine = op.NewIndex;
                }

                if (op.OldIndex == target)
                {
                    if (op.Kind == ' ' && op.NewIndex >= 0)
                        return op.NewIndex;

                    // 目标行本身被删除：映射到替换块同偏移处或删除点后的第一行
                    inDeletedTarget = true;
                    deleteStartNew = lastNewLine;
                    pendingOldDeleted = 0;
                }
                else if (inDeletedTarget && op.Kind == '-')
                {
                    pendingOldDeleted++;
                }
            }

            return Math.Max(0, Math.Min(newLines.Length - 1, inDeletedTarget ? deleteStartNew : lastNewLine));
        }

        /// <summary>
        /// 将 <paramref name="currentText"/> 中第 <paramref name="hunkIndex"/> 个变更块（contextLines = 0）
        /// 恢复为 <paramref name="snapshotText"/> 里的对应内容，其余改动保持不变，并保留换行风格。
        /// </summary>
        public static string RevertHunk(string snapshotText, string currentText, int hunkIndex)
        {
            if (hunkIndex < 0) return currentText ?? string.Empty;
            return RevertHunks(snapshotText, currentText, new[] { hunkIndex });
        }

        /// <summary>
        /// 将 <paramref name="currentText"/> 中指定的若干变更块（contextLines = 0 下标）
        /// 批量恢复为 <paramref name="snapshotText"/> 里的对应内容。
        /// </summary>
        public static string RevertHunks(string snapshotText, string currentText, IEnumerable<int> hunkIndices)
        {
            string snap = snapshotText ?? string.Empty;
            string cur = currentText ?? string.Empty;
            if (hunkIndices == null) return cur;

            var selected = new HashSet<int>();
            foreach (int idx in hunkIndices)
                if (idx >= 0) selected.Add(idx);
            if (selected.Count == 0) return cur;

            string[] oldLines = SplitLines(snap);
            string[] newLines = SplitLines(cur);
            if (string.Equals(snap, cur, StringComparison.Ordinal)) return cur;

            List<EditOp> ops = oldLines.Length + newLines.Length > MaxExactLines
                ? ComputeFallbackChunkDiff(oldLines, newLines)
                : ComputeMyersWithTrim(oldLines, newLines);

            var result = new List<string>(Math.Max(oldLines.Length, newLines.Length));
            int hunkIdx = -1;
            int i = 0;
            while (i < ops.Count)
            {
                if (ops[i].Kind == ' ')
                {
                    result.Add(ops[i].Text);
                    i++;
                    continue;
                }

                hunkIdx++;
                int start = i;
                while (i < ops.Count && ops[i].Kind != ' ') i++;

                bool revert = selected.Contains(hunkIdx);
                for (int k = start; k < i; k++)
                {
                    if (revert)
                    {
                        if (ops[k].Kind == '-') result.Add(ops[k].Text);
                    }
                    else
                    {
                        if (ops[k].Kind == '+') result.Add(ops[k].Text);
                    }
                }
            }

            string eol = cur.Contains("\r\n") ? "\r\n" : "\n";
            // 如果原 currentText 全文为空而 snapshot 不为空且被还原，沿用 snapshot 的换行风格
            if (cur.Length == 0 && snap.Contains("\r\n")) eol = "\r\n";

            if (result.Count == 0) return string.Empty;
            return string.Join(eol, result);
        }

        private static string[] SplitLines(string text)
        {
            if (string.IsNullOrEmpty(text)) return Array.Empty<string>();
            return text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        }

        private struct EditOp
        {
            public char Kind; // ' ', '+', '-'
            public int OldIndex;
            public int NewIndex;
            public string Text;
        }

        private static List<EditOp> ComputeMyersWithTrim(string[] a, string[] b)
        {
            int n = a.Length;
            int m = b.Length;

            int prefix = 0;
            while (prefix < n && prefix < m && string.Equals(a[prefix], b[prefix], StringComparison.Ordinal))
                prefix++;

            int suffix = 0;
            while (suffix < (n - prefix) && suffix < (m - prefix)
                   && string.Equals(a[n - 1 - suffix], b[m - 1 - suffix], StringComparison.Ordinal))
                suffix++;

            var result = new List<EditOp>(Math.Max(n, m));
            for (int i = 0; i < prefix; i++)
                result.Add(new EditOp { Kind = ' ', OldIndex = i, NewIndex = i, Text = a[i] });

            int midN = n - prefix - suffix;
            int midM = m - prefix - suffix;

            if (midN == 0 && midM > 0)
            {
                for (int j = 0; j < midM; j++)
                    result.Add(new EditOp { Kind = '+', OldIndex = -1, NewIndex = prefix + j, Text = b[prefix + j] });
            }
            else if (midM == 0 && midN > 0)
            {
                for (int i = 0; i < midN; i++)
                    result.Add(new EditOp { Kind = '-', OldIndex = prefix + i, NewIndex = -1, Text = a[prefix + i] });
            }
            else if (midN > 0 && midM > 0)
            {
                List<EditOp> midOps = RunMyers(a, prefix, midN, b, prefix, midM);
                if (midOps != null)
                {
                    result.AddRange(midOps);
                }
                else
                {
                    // 编辑距离过大时降级为块级分段哈希比对，保证 O(N) 不卡顿
                    var subA = new string[midN];
                    var subB = new string[midM];
                    Array.Copy(a, prefix, subA, 0, midN);
                    Array.Copy(b, prefix, subB, 0, midM);
                    var fb = ComputeFallbackChunkDiff(subA, subB);
                    for (int k = 0; k < fb.Count; k++)
                    {
                        var op = fb[k];
                        if (op.OldIndex >= 0) op.OldIndex += prefix;
                        if (op.NewIndex >= 0) op.NewIndex += prefix;
                        result.Add(op);
                    }
                }
            }

            for (int i = 0; i < suffix; i++)
            {
                int ai = n - suffix + i;
                int bi = m - suffix + i;
                result.Add(new EditOp { Kind = ' ', OldIndex = ai, NewIndex = bi, Text = a[ai] });
            }

            return result;
        }

        private static List<EditOp> RunMyers(string[] a, int aOff, int n, string[] b, int bOff, int m)
        {
            int max = Math.Min(n + m, MaxMyersD);
            int offset = max;
            int[] v = new int[2 * max + 1];
            var trace = new List<int[]>();

            for (int d = 0; d <= max; d++)
            {
                int[] snapshot = new int[2 * d + 1];
                for (int k = -d; k <= d; k += 2)
                {
                    int x;
                    if (k == -d || (k != d && v[offset + k - 1] < v[offset + k + 1]))
                        x = v[offset + k + 1];
                    else
                        x = v[offset + k - 1] + 1;

                    int y = x - k;
                    while (x < n && y < m && string.Equals(a[aOff + x], b[bOff + y], StringComparison.Ordinal))
                    {
                        x++;
                        y++;
                    }
                    v[offset + k] = x;
                    snapshot[k + d] = x;

                    if (x >= n && y >= m)
                    {
                        trace.Add(snapshot);
                        return BacktrackMyers(trace, a, aOff, n, b, bOff, m);
                    }
                }
                trace.Add(snapshot);
            }

            return null; // 超过 MaxMyersD，走降级
        }

        private static List<EditOp> BacktrackMyers(
            List<int[]> trace, string[] a, int aOff, int n, string[] b, int bOff, int m)
        {
            var rev = new List<EditOp>(n + m);
            int x = n;
            int y = m;

            for (int d = trace.Count - 1; d > 0; d--)
            {
                int[] prev = trace[d - 1];
                int prevD = d - 1;
                int k = x - y;

                int prevK;
                if (k == -d || (k != d && prev[k - 1 + prevD] < prev[k + 1 + prevD]))
                    prevK = k + 1;
                else
                    prevK = k - 1;

                int prevX = prev[prevK + prevD];
                int prevY = prevX - prevK;

                while (x > prevX && y > prevY)
                {
                    x--;
                    y--;
                    rev.Add(new EditOp { Kind = ' ', OldIndex = aOff + x, NewIndex = bOff + y, Text = a[aOff + x] });
                }

                if (x == prevX)
                {
                    y--;
                    rev.Add(new EditOp { Kind = '+', OldIndex = -1, NewIndex = bOff + y, Text = b[bOff + y] });
                }
                else
                {
                    x--;
                    rev.Add(new EditOp { Kind = '-', OldIndex = aOff + x, NewIndex = -1, Text = a[aOff + x] });
                }
            }

            while (x > 0 && y > 0)
            {
                x--;
                y--;
                rev.Add(new EditOp { Kind = ' ', OldIndex = aOff + x, NewIndex = bOff + y, Text = a[aOff + x] });
            }

            rev.Reverse();
            return rev;
        }

        /// <summary>超大文件降级策略：按行内容哈希做 O(N) 同步扫描，永不 OOM 或卡死。</summary>
        private static List<EditOp> ComputeFallbackChunkDiff(string[] a, string[] b)
        {
            var ops = new List<EditOp>(Math.Max(a.Length, b.Length));
            var bPositions = new Dictionary<string, Queue<int>>(StringComparer.Ordinal);
            for (int j = 0; j < b.Length; j++)
            {
                if (!bPositions.TryGetValue(b[j], out var q))
                {
                    q = new Queue<int>();
                    bPositions[b[j]] = q;
                }
                q.Enqueue(j);
            }

            int i = 0;
            int jCur = 0;
            while (i < a.Length && jCur < b.Length)
            {
                if (string.Equals(a[i], b[jCur], StringComparison.Ordinal))
                {
                    ops.Add(new EditOp { Kind = ' ', OldIndex = i, NewIndex = jCur, Text = a[i] });
                    i++;
                    jCur++;
                    continue;
                }

                int nextMatchJ = -1;
                if (bPositions.TryGetValue(a[i], out var q))
                {
                    while (q.Count > 0 && q.Peek() < jCur) q.Dequeue();
                    if (q.Count > 0 && q.Peek() - jCur <= 64) nextMatchJ = q.Peek();
                }

                if (nextMatchJ > jCur)
                {
                    while (jCur < nextMatchJ)
                    {
                        ops.Add(new EditOp { Kind = '+', OldIndex = -1, NewIndex = jCur, Text = b[jCur] });
                        jCur++;
                    }
                }
                else
                {
                    ops.Add(new EditOp { Kind = '-', OldIndex = i, NewIndex = -1, Text = a[i] });
                    i++;
                }
            }

            while (i < a.Length)
            {
                ops.Add(new EditOp { Kind = '-', OldIndex = i, NewIndex = -1, Text = a[i] });
                i++;
            }
            while (jCur < b.Length)
            {
                ops.Add(new EditOp { Kind = '+', OldIndex = -1, NewIndex = jCur, Text = b[jCur] });
                jCur++;
            }

            return ops;
        }

        private static List<DiffLineRange> MergeRanges(List<int> sortedLines)
        {
            var ranges = new List<DiffLineRange>();
            if (sortedLines.Count == 0) return ranges;

            sortedLines.Sort();
            int start = sortedLines[0];
            int end = sortedLines[0];
            for (int i = 1; i < sortedLines.Count; i++)
            {
                int line = sortedLines[i];
                if (line <= end + 1)
                {
                    if (line > end) end = line;
                }
                else
                {
                    ranges.Add(new DiffLineRange { StartLine = start, EndLine = end });
                    start = end = line;
                }
            }
            ranges.Add(new DiffLineRange { StartLine = start, EndLine = end });
            return ranges;
        }

        private static List<DiffHunk> BuildUnifiedHunks(List<EditOp> ops, int context)
        {
            var hunks = new List<DiffHunk>();
            if (ops.Count == 0) return hunks;

            // 找出所有变更点区间并扩展上下文
            var spans = new List<Tuple<int, int>>();
            int idx = 0;
            while (idx < ops.Count)
            {
                if (ops[idx].Kind == ' ') { idx++; continue; }
                int s = Math.Max(0, idx - context);
                while (idx < ops.Count && ops[idx].Kind != ' ') idx++;
                int e = Math.Min(ops.Count - 1, idx - 1 + context);

                if (spans.Count > 0 && s <= spans[spans.Count - 1].Item2 + 1)
                    spans[spans.Count - 1] = Tuple.Create(spans[spans.Count - 1].Item1, Math.Max(spans[spans.Count - 1].Item2, e));
                else
                    spans.Add(Tuple.Create(s, e));
            }

            foreach (var span in spans)
            {
                var hunk = new DiffHunk();
                int oldFirst = -1, newFirst = -1;
                int oldCount = 0, newCount = 0;

                for (int k = span.Item1; k <= span.Item2; k++)
                {
                    var op = ops[k];
                    int? oldNum = op.OldIndex >= 0 ? (int?)(op.OldIndex + 1) : null;
                    int? newNum = op.NewIndex >= 0 ? (int?)(op.NewIndex + 1) : null;

                    if (oldNum.HasValue)
                    {
                        if (oldFirst < 0) oldFirst = oldNum.Value;
                        oldCount++;
                    }
                    if (newNum.HasValue)
                    {
                        if (newFirst < 0) newFirst = newNum.Value;
                        newCount++;
                    }

                    hunk.Lines.Add(new DiffLine
                    {
                        Kind = op.Kind,
                        OldLineNumber = oldNum,
                        NewLineNumber = newNum,
                        Text = op.Text
                    });
                }

                hunk.OldStart = oldFirst < 0 ? 1 : oldFirst;
                hunk.OldCount = oldCount;
                hunk.NewStart = newFirst < 0 ? 1 : newFirst;
                hunk.NewCount = newCount;
                hunks.Add(hunk);
            }

            return hunks;
        }
    }
}
