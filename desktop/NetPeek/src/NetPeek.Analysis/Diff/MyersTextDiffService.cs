using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Diff;

/// <summary>
/// Zero-dependency Myers O(ND) line diff producing aligned side-by-side diff rows
/// for C# and IL code comparison. Trims common prefix/suffix first and stores a
/// compact trace slice per edit step to minimize memory allocations.
/// </summary>
public sealed class MyersTextDiffService : ITextDiffService
{
    private const int MaxLinesForExactMyers = 12_000;
    private const int MaxEditDistance = 2_500;

    public SideBySideDiffModel ComputeSideBySide(string leftTitle, string leftText, string rightTitle, string rightText)
    {
        var a = SplitLines(leftText);
        var b = SplitLines(rightText);

        var ops = ComputeEditScriptWithTrim(a, b);

        var leftLines = new List<DiffLineModel>(Math.Max(a.Length, b.Length));
        var rightLines = new List<DiffLineModel>(Math.Max(a.Length, b.Length));
        int added = 0, removed = 0, modified = 0;
        int lineA = 1, lineB = 1;

        int i = 0;
        while (i < ops.Count)
        {
            if (ops[i].Kind == EditKind.Equal)
            {
                leftLines.Add(new DiffLineModel(lineA++, ops[i].Text, DiffLineKind.Unchanged));
                rightLines.Add(new DiffLineModel(lineB++, ops[i].Text, DiffLineKind.Unchanged));
                i++;
                continue;
            }

            // Collect contiguous delete + insert block and pair as Modified where possible
            var dels = new List<string>();
            var ins = new List<string>();
            while (i < ops.Count && ops[i].Kind != EditKind.Equal)
            {
                if (ops[i].Kind == EditKind.Delete) dels.Add(ops[i].Text);
                else ins.Add(ops[i].Text);
                i++;
            }

            int pairCount = Math.Min(dels.Count, ins.Count);
            for (int k = 0; k < pairCount; k++)
            {
                leftLines.Add(new DiffLineModel(lineA++, dels[k], DiffLineKind.Modified));
                rightLines.Add(new DiffLineModel(lineB++, ins[k], DiffLineKind.Modified));
                modified++;
            }
            for (int k = pairCount; k < dels.Count; k++)
            {
                leftLines.Add(new DiffLineModel(lineA++, dels[k], DiffLineKind.Removed));
                rightLines.Add(new DiffLineModel(null, "", DiffLineKind.Imaginary));
                removed++;
            }
            for (int k = pairCount; k < ins.Count; k++)
            {
                leftLines.Add(new DiffLineModel(null, "", DiffLineKind.Imaginary));
                rightLines.Add(new DiffLineModel(lineB++, ins[k], DiffLineKind.Added));
                added++;
            }
        }

        return new SideBySideDiffModel(leftTitle, rightTitle, leftLines, rightLines, added, removed, modified);
    }

    private enum EditKind : byte { Equal, Delete, Insert }
    private readonly record struct EditOp(EditKind Kind, string Text);

    private static string[] SplitLines(string text)
        => string.IsNullOrEmpty(text)
            ? Array.Empty<string>()
            : text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');

    private static List<EditOp> ComputeEditScriptWithTrim(string[] a, string[] b)
    {
        int prefix = 0;
        while (prefix < a.Length && prefix < b.Length && string.Equals(a[prefix], b[prefix], StringComparison.Ordinal))
            prefix++;

        int suffix = 0;
        while (suffix < a.Length - prefix && suffix < b.Length - prefix &&
               string.Equals(a[a.Length - 1 - suffix], b[b.Length - 1 - suffix], StringComparison.Ordinal))
            suffix++;

        int midA = a.Length - prefix - suffix;
        int midB = b.Length - prefix - suffix;

        var ops = new List<EditOp>(Math.Max(a.Length, b.Length));
        for (int i = 0; i < prefix; i++)
            ops.Add(new EditOp(EditKind.Equal, a[i]));

        if (midA == 0)
        {
            for (int i = 0; i < midB; i++) ops.Add(new EditOp(EditKind.Insert, b[prefix + i]));
        }
        else if (midB == 0)
        {
            for (int i = 0; i < midA; i++) ops.Add(new EditOp(EditKind.Delete, a[prefix + i]));
        }
        else if (midA + midB <= MaxLinesForExactMyers)
        {
            var midOps = ComputeMyersEditScript(
                a.AsSpan(prefix, midA),
                b.AsSpan(prefix, midB));
            if (midOps is not null)
            {
                ops.AddRange(midOps);
            }
            else
            {
                for (int i = 0; i < midA; i++) ops.Add(new EditOp(EditKind.Delete, a[prefix + i]));
                for (int i = 0; i < midB; i++) ops.Add(new EditOp(EditKind.Insert, b[prefix + i]));
            }
        }
        else
        {
            for (int i = 0; i < midA; i++) ops.Add(new EditOp(EditKind.Delete, a[prefix + i]));
            for (int i = 0; i < midB; i++) ops.Add(new EditOp(EditKind.Insert, b[prefix + i]));
        }

        for (int i = a.Length - suffix; i < a.Length; i++)
            ops.Add(new EditOp(EditKind.Equal, a[i]));

        return ops;
    }

    /// <summary>
    /// Compact Myers O(ND) returning null if edit distance exceeds MaxEditDistance,
    /// allowing caller to fall back cleanly without large allocations.
    /// </summary>
    private static List<EditOp>? ComputeMyersEditScript(ReadOnlySpan<string> a, ReadOnlySpan<string> b)
    {
        int n = a.Length;
        int m = b.Length;
        int max = Math.Min(n + m, MaxEditDistance);
        if (max == 0) return new List<EditOp>();

        int offset = max;
        var v = new int[2 * max + 1];
        // Store only the active slice k in [-d..+d] at each step d (2*d+1 ints instead of 2*max+1).
        var trace = new List<int[]>(Math.Min(max + 1, 256));

        bool found = false;
        for (int d = 0; d <= max; d++)
        {
            var snap = new int[2 * d + 1];
            Array.Copy(v, offset - d, snap, 0, snap.Length);
            trace.Add(snap);

            for (int k = -d; k <= d; k += 2)
            {
                int x;
                if (k == -d || (k != d && v[offset + k - 1] < v[offset + k + 1]))
                    x = v[offset + k + 1];
                else
                    x = v[offset + k - 1] + 1;

                int y = x - k;
                while (x < n && y < m && string.Equals(a[x], b[y], StringComparison.Ordinal))
                {
                    x++;
                    y++;
                }

                v[offset + k] = x;
                if (x >= n && y >= m)
                {
                    found = true;
                    break;
                }
            }

            if (found) break;
        }

        if (!found) return null;

        // Backtrack using compact slices where prevV[k] == trace[d][k + d]
        var ops = new List<EditOp>(Math.Max(n, m));
        int curX = n, curY = m;
        for (int d = trace.Count - 1; d > 0; d--)
        {
            var prevV = trace[d];
            int k = curX - curY;
            int prevK = (k == -d || (k != d && prevV[k - 1 + d] < prevV[k + 1 + d]))
                ? k + 1
                : k - 1;

            int prevX = prevV[prevK + d];
            int prevY = prevX - prevK;

            while (curX > prevX && curY > prevY)
            {
                ops.Add(new EditOp(EditKind.Equal, a[curX - 1]));
                curX--;
                curY--;
            }

            if (curX == prevX)
            {
                ops.Add(new EditOp(EditKind.Insert, b[curY - 1]));
                curY--;
            }
            else
            {
                ops.Add(new EditOp(EditKind.Delete, a[curX - 1]));
                curX--;
            }
        }

        while (curX > 0 && curY > 0)
        {
            ops.Add(new EditOp(EditKind.Equal, a[curX - 1]));
            curX--;
            curY--;
        }
        while (curX > 0) { ops.Add(new EditOp(EditKind.Delete, a[curX - 1])); curX--; }
        while (curY > 0) { ops.Add(new EditOp(EditKind.Insert, b[curY - 1])); curY--; }

        ops.Reverse();
        return ops;
    }
}
