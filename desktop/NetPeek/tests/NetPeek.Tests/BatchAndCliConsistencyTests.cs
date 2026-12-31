using System.IO.Compression;
using System.Text;
using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Metadata;
using NetPeek.Cli;
using NetPeek.Core.Models;
using NetPeek.Storage;
using Xunit;

namespace NetPeek.Tests;

public sealed class BatchAndCliConsistencyTests
{
    [Fact]
    public async Task FolderAndArchiveCompare_CliAndGuiEngineProduceIdenticalResultsAndValidChineseReports()
    {
        using var ws = new TempWorkspace();
        var dirA = ws.PathOf("DirA");
        var dirB = ws.PathOf("DirB");
        Directory.CreateDirectory(dirA);
        Directory.CreateDirectory(dirB);

        var srcCommon = "namespace S { public class Same { public int X() => 1; } }";
        var srcModA = "namespace S { public class Changed { public int Run(int x) => x + 1; } }";
        var srcModB = "namespace S { public class Changed { public int Run(int x) => x + 2; } }";
        var srcRemoved = "namespace S { public class OldOnly { public int Old() => 0; } }";
        var srcAdded = "namespace S { public class NewOnly { public int New() => 9; } }";

        var sameA = await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirA, "Same.dll"), srcCommon);
        File.Copy(sameA, Path.Combine(dirB, "Same.dll"));
        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirA, "Changed.dll"), srcModA);
        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirB, "Changed.dll"), srcModB);
        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirA, "OldOnly.dll"), srcRemoved);
        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirB, "NewOnly.dll"), srcAdded);

        // Compare via Engine directly (GUI path)
        await using var cache = new SqliteAnalysisCacheStore(ws.PathOf("cli-gui.db"));
        var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), new SafeArchiveExtractor(), cache);
        var guiReport = await engine.CompareAsync(ComparisonSource.FromPath(dirA), ComparisonSource.FromPath(dirB));

        Assert.Equal(1, guiReport.ExitCode);
        Assert.Equal(1, guiReport.Summary.ModifiedAssemblies);
        Assert.Equal(1, guiReport.Summary.AddedAssemblies);
        Assert.Equal(1, guiReport.Summary.RemovedAssemblies);
        Assert.Equal(1, guiReport.Summary.UnchangedAssemblies);

        // Compare via CLI path & export HTML + CSV
        var htmlOut = ws.PathOf("out", "差异报告.html");
        var csvOut = ws.PathOf("out", "差异报告.csv");

        var swOut = new StringWriter();
        var swErr = new StringWriter();
        int cliExitHtml = await CliRunner.RunAsync(["compare", dirA, dirB, "--report", "html", "--out", htmlOut, "--cache"], swOut, swErr, cache);
        int cliExitCsv = await CliRunner.RunAsync(["compare", dirA, dirB, "--report", "csv", "--out", csvOut, "--cache"], swOut, swErr, cache);

        Assert.Equal(guiReport.ExitCode, cliExitHtml);
        Assert.Equal(guiReport.ExitCode, cliExitCsv);

        var htmlText = await File.ReadAllTextAsync(htmlOut, Encoding.UTF8);
        var csvText = await File.ReadAllTextAsync(csvOut, Encoding.UTF8);

        Assert.Contains("NetPeek 程序集差异分析报告", htmlText);
        Assert.Contains("Changed", htmlText);
        Assert.Contains("NewOnly", htmlText);
        Assert.Contains("OldOnly", htmlText);

        var csvLines = csvText.Split('\n', StringSplitOptions.RemoveEmptyEntries);
        // Header + 3 diffs (1 modified IL + 1 added assembly + 1 removed assembly)
        Assert.Equal(1 + guiReport.Summary.TotalDifferences, csvLines.Length);
        Assert.Contains("SessionId,SourceA,SourceB,EngineVersion,AnalysisVersion", csvLines[0]);
        Assert.Contains(dirA, csvLines[1]);
        Assert.Contains(dirB, csvLines[1]);
        Assert.Contains(guiReport.EngineVersion, csvLines[1]);

        // Also verify ZIP vs Folder comparison works identically!
        var zipA = ws.PathOf("DirA.zip");
        ZipFile.CreateFromDirectory(dirA, zipA);
        var zipVsDir = await engine.CompareAsync(ComparisonSource.FromPath(zipA), ComparisonSource.FromPath(dirB));
        Assert.Equal(guiReport.ExitCode, zipVsDir.ExitCode);
        Assert.Equal(guiReport.Summary.ModifiedAssemblies, zipVsDir.Summary.ModifiedAssemblies);
        Assert.Equal(guiReport.Summary.AddedAssemblies, zipVsDir.Summary.AddedAssemblies);
        Assert.Equal(guiReport.Summary.RemovedAssemblies, zipVsDir.Summary.RemovedAssemblies);
    }

    [Fact]
    public async Task CorruptedDllInFolder_IsolatedAndReturnsExitCode2WithoutBlockingSiblings()
    {
        using var ws = new TempWorkspace();
        var dirA = ws.PathOf("A");
        var dirB = ws.PathOf("B");
        Directory.CreateDirectory(dirA);
        Directory.CreateDirectory(dirB);

        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirA, "Good.dll"), "namespace G { public class C { public int F() => 1; } }");
        await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirB, "Good.dll"), "namespace G { public class C { public int F() => 2; } }");
        await File.WriteAllBytesAsync(Path.Combine(dirA, "Broken.dll"), new byte[128]);
        await File.WriteAllBytesAsync(Path.Combine(dirB, "Broken.dll"), new byte[256]);

        var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), new SafeArchiveExtractor());
        var report = await engine.CompareAsync(ComparisonSource.FromPath(dirA), ComparisonSource.FromPath(dirB), new ComparisonOptions { UseCache = false });

        Assert.Equal(2, report.ExitCode); // Priority 2 > 3 > 1 > 0
        Assert.Equal(1, report.Summary.ModifiedAssemblies); // Good.dll still compared accurately!
        Assert.True(report.Summary.FailureCount >= 1);
    }
}
