using NetPeek.Analysis.Diff;
using NetPeek.Core.Models;
using Xunit;

namespace NetPeek.Tests;

public sealed class MyersTextDiffServiceTests
{
    private readonly MyersTextDiffService _svc = new();

    [Fact]
    public void EmptyAndIdenticalInputsProduceNoChanges()
    {
        var empty = _svc.ComputeSideBySide("A", "", "B", "");
        Assert.Equal(0, empty.AddedLines);
        Assert.Equal(0, empty.RemovedLines);
        Assert.Equal(0, empty.ModifiedLines);
        Assert.Empty(empty.LeftLines);
        Assert.Empty(empty.RightLines);

        var same = _svc.ComputeSideBySide("A", "line1\nline2\nline3", "B", "line1\r\nline2\r\nline3");
        Assert.Equal(0, same.AddedLines);
        Assert.Equal(0, same.RemovedLines);
        Assert.Equal(0, same.ModifiedLines);
        Assert.Equal(3, same.LeftLines.Count);
        Assert.All(same.LeftLines, l => Assert.Equal(DiffLineKind.Unchanged, l.Kind));
    }

    [Fact]
    public void TrimmedPrefixSuffixAndCompactTraceMatchExactDiff()
    {
        var left = "header1\nheader2\nalpha\nbeta\ngamma\nfooter1\nfooter2";
        var right = "header1\nheader2\nalpha\nBETA\ngamma\nextra\nfooter1\nfooter2";

        var diff = _svc.ComputeSideBySide("A", left, "B", right);
        Assert.Equal(diff.LeftLines.Count, diff.RightLines.Count);
        Assert.Equal(1, diff.ModifiedLines);
        Assert.Equal(1, diff.AddedLines);
        Assert.Equal(0, diff.RemovedLines);
        Assert.Contains(diff.LeftLines, l => l.Kind == DiffLineKind.Modified && l.Text == "beta");
        Assert.Contains(diff.RightLines, l => l.Kind == DiffLineKind.Modified && l.Text == "BETA");
        Assert.Contains(diff.RightLines, l => l.Kind == DiffLineKind.Added && l.Text == "extra");
    }

    [Fact]
    public void LargeDivergentInputsFallBackCleanly()
    {
        var left = string.Join('\n', Enumerable.Range(0, 3000).Select(i => $"L{i}"));
        var right = string.Join('\n', Enumerable.Range(0, 3000).Select(i => $"R{i}"));

        var diff = _svc.ComputeSideBySide("A", left, "B", right);
        Assert.Equal(3000, diff.LeftLines.Count);
        Assert.Equal(3000, diff.RightLines.Count);
        Assert.Equal(3000, diff.ModifiedLines);
    }
}
