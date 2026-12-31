using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using Xunit;

namespace NetPeek.Tests;

/// <summary>
/// Golden Regression Tests covering all 10 mandatory acceptance cases in ClaudePlan.md §7.10
/// plus resource content hash and async state machine attribution from ClaudePlan2.md.
/// </summary>
public sealed class ComparisonGoldenTests
{
    private static AssemblyComparisonEngine CreateEngine()
        => new(new StaticMetadataReaderService(), new SafeArchiveExtractor(), cacheStore: null);

    private const string BaseSource = """
        using System;
        using System.Collections.Generic;
        using System.Linq;
        using System.Threading.Tasks;

        namespace Golden.Demo
        {
            [AttributeUsage(AttributeTargets.All)]
            public sealed class AuditTagAttribute : Attribute
            {
                public string Tag { get; }
                public AuditTagAttribute(string tag) => Tag = tag;
            }

            [AuditTag("v1")]
            public class InvoiceService
            {
                public const int DefaultTax = 10;
                private int _scale = 2;

                public int Calculate(int amount, IEnumerable<int> adjustments)
                {
                    int sum = amount * _scale;
                    try
                    {
                        foreach (var a in adjustments.Where(x => x > 0))
                            sum += a;
                    }
                    catch (InvalidOperationException ex) when (ex.Message.Length > 0)
                    {
                        sum = -1;
                    }
                    return sum + DefaultTax;
                }

                public async Task<string> BuildSummaryAsync(int id)
                {
                    await Task.Yield();
                    return $"INV-{id}";
                }

                public int KeepMethod(int v) => v + 1;
            }
        }
        """;

    [Fact]
    public async Task G01_IdenticalCopy_ExactUnchanged_ExitCode0()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = ws.PathOf("b", "Demo.dll");
        Directory.CreateDirectory(Path.GetDirectoryName(b)!);
        File.Copy(a, b);

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false, IncludeUnchangedInReport = true });
        Assert.Equal(0, report.ExitCode);
        Assert.Equal(1, report.Summary.UnchangedAssemblies);
        Assert.Equal(0, report.Summary.ModifiedAssemblies);
    }

    [Fact]
    public async Task G02_SameSourceCompiledTwice_ZeroCodeDiff_CompilationNoise()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource, deterministic: false);
        await Task.Delay(20);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"), BaseSource, deterministic: false);

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(0, report.ExitCode); // Compilation noise alone has no semantic code change!
        Assert.Equal(0, report.Summary.ModifiedAssemblies);
        Assert.Equal(1, report.Summary.CompilationNoiseAssemblies);
    }

    [Fact]
    public async Task G03_SingleMethodBodyEdit_ExactPinpoint()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("=> v + 1;", "=> v + 99;"));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        var diffs = report.Assemblies.SelectMany(x => x.Differences).ToList();
        var ilDiff = Assert.Single(diffs);
        Assert.Equal(ChangeCategory.IL, ilDiff.ChangeCategory);
        Assert.Equal("KeepMethod", ilDiff.MemberName);
    }

    [Fact]
    public async Task G04_AddedType_Detected()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource + "\nnamespace Golden.Demo { public sealed class NewReportHelper { public int Ping() => 7; } }");

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences),
            d => d.DifferenceType == DifferenceType.Added && d.TypeFullName == "Golden.Demo.NewReportHelper");
    }

    [Fact]
    public async Task G05_RemovedMethod_Detected()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("public int KeepMethod(int v) => v + 1;", ""));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences),
            d => d.DifferenceType == DifferenceType.Removed && d.MemberName == "KeepMethod");
    }

    [Fact]
    public async Task G06_ModifiedMethodSignature_HeuristicDetected()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("public int KeepMethod(int v) => v + 1;", "public long KeepMethod(long v) => v + 1;"));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        var sigDiff = report.Assemblies.SelectMany(x => x.Differences)
            .FirstOrDefault(d => d.ChangeCategory == ChangeCategory.Signature && d.MemberName == "KeepMethod");
        Assert.NotNull(sigDiff);
        Assert.Equal(AnalysisConfidence.Heuristic, sigDiff.Confidence);
        Assert.True(report.Summary.HeuristicCount >= 1);
    }

    [Fact]
    public async Task G07_ModifiedFieldAndConst_Detected()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("public const int DefaultTax = 10;", "public const int DefaultTax = 15;"));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences),
            d => d.ChangeCategory == ChangeCategory.Metadata && d.MemberName == "DefaultTax");
    }

    [Fact]
    public async Task G08_ModifiedCustomAttribute_Detected()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("[AuditTag(\"v1\")]", "[AuditTag(\"v2\")]"));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences),
            d => d.ChangeCategory == ChangeCategory.Attribute && d.TypeFullName == "Golden.Demo.InvoiceService");
    }

    [Fact]
    public async Task G09_TokenOrderShift_ZeroFalsePositivesOnUnchangedTypes()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var shiftedSrc = BaseSource.Replace(
            "namespace Golden.Demo\n{",
            "namespace Golden.Demo\n{\n    public sealed class TokenShifter { public int X(int a) => a + 5; }")
            .Replace(
            "namespace Golden.Demo\r\n{",
            "namespace Golden.Demo\r\n{\r\n    public sealed class TokenShifter { public int X(int a) => a + 5; }");
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"), shiftedSrc);

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        var diffs = report.Assemblies.SelectMany(x => x.Differences).ToList();
        var onlyDiff = Assert.Single(diffs);
        Assert.Equal(DifferenceType.Added, onlyDiff.DifferenceType);
        Assert.Equal("Golden.Demo.TokenShifter", onlyDiff.TypeFullName);
    }

    [Fact]
    public async Task G10_MissingNetModule_MarkedUnknown_ExitCode3()
    {
        using var ws = new TempWorkspace();
        var modA = await TestAssemblyCompiler.CompileNetModuleAsync(ws.PathOf("a", "Sub.netmodule"),
            "namespace M { public class S { public int V() => 1; } }");
        var dllA = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Main.dll"),
            "namespace M { public class H { public int R() => new S().V(); } }", addModulePath: modA);

        var modB = await TestAssemblyCompiler.CompileNetModuleAsync(ws.PathOf("b", "Sub.netmodule"),
            "namespace M { public class S { public int V() => 1; } }");
        var dllB = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Main.dll"),
            "namespace M { public class H { public int R() => new S().V(); } }", addModulePath: modB);

        // Delete B's .netmodule so B is incomplete -> must be Unknown & exit code 3!
        File.Delete(modB);

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(dllA), ComparisonSource.FromPath(dllB), new ComparisonOptions { UseCache = false });
        Assert.Equal(3, report.ExitCode);
        Assert.Equal(1, report.Summary.UnknownAssemblies);
    }

    [Fact]
    public async Task G11_ResourceContentChanged_SameLength_Detected()
    {
        using var ws = new TempWorkspace();
        var rA = ws.PathOf("a", "cfg.txt");
        var rB = ws.PathOf("b", "cfg.txt");
        Directory.CreateDirectory(Path.GetDirectoryName(rA)!);
        Directory.CreateDirectory(Path.GetDirectoryName(rB)!);
        await File.WriteAllTextAsync(rA, "VALUE=1000");
        await File.WriteAllTextAsync(rB, "VALUE=2000"); // Exact same length!

        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource, rA, "Golden.cfg.txt");
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"), BaseSource, rB, "Golden.cfg.txt");

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences),
            d => d.ChangeCategory == ChangeCategory.Resource && d.MemberName == "Golden.cfg.txt");
    }

    [Fact]
    public async Task G12_AsyncStateMachineBodyEdit_AttributedToOwnerMethod()
    {
        using var ws = new TempWorkspace();
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Demo.dll"), BaseSource);
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Demo.dll"),
            BaseSource.Replace("return $\"INV-{id}\";", "return $\"INVOICE-{id}\";"));

        var report = await CreateEngine().CompareAsync(ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        var diffs = report.Assemblies.SelectMany(x => x.Differences).ToList();
        Assert.Contains(diffs, d => d.ChangeCategory == ChangeCategory.IL && d.MemberName == "BuildSummaryAsync");
    }

    [Fact]
    public void MyersTextDiff_AlignsAddedRemovedAndModifiedLines()
    {
        var diffSvc = new MyersTextDiffService();
        var res = diffSvc.ComputeSideBySide("A", "line1\noldLine\nline3", "B", "line1\nnewLine\nline3\naddedLine");

        Assert.Equal(1, res.ModifiedLines);
        Assert.Equal(1, res.AddedLines);
        Assert.Equal(0, res.RemovedLines);
        Assert.Equal(res.LeftLines.Count, res.RightLines.Count);
    }

    [Fact]
    public async Task PairFiles_TwoStageIdentityMatching_MarksHeuristicAndPrioritizesVersion()
    {
        using var ws = new TempWorkspace();
        var dirA = ws.PathOf("RenameA");
        var dirB = ws.PathOf("RenameB");
        Directory.CreateDirectory(dirA);
        Directory.CreateDirectory(dirB);

        var v1Src = """
            [assembly: System.Reflection.AssemblyVersion("1.0.0.0")]
            namespace R { public sealed class Worker { public int Calc(int x) => x + 1; } }
            """;
        var v2Src = """
            [assembly: System.Reflection.AssemblyVersion("2.0.0.0")]
            namespace R { public sealed class Worker { public int Calc(int x) => x + 2; } }
            """;

        var builtA = await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirA, "SharedIdentity.dll"), v1Src);
        var builtB = await TestAssemblyCompiler.CompileLibraryAsync(Path.Combine(dirB, "SharedIdentity.dll"), v2Src);
        File.Move(builtA, Path.Combine(dirA, "OldName.dll"));
        File.Move(builtB, Path.Combine(dirB, "NewName.dll"));

        var report = await CreateEngine().CompareAsync(
            ComparisonSource.FromPath(dirA), ComparisonSource.FromPath(dirB), new ComparisonOptions { UseCache = false });

        Assert.Equal(1, report.Summary.TotalAssembliesPaired);
        var asm = Assert.Single(report.Assemblies);
        Assert.Equal(AnalysisConfidence.Heuristic, asm.Confidence);
        Assert.All(asm.Differences.Where(d => d.DifferenceType != DifferenceType.Unknown),
            d => Assert.Equal(AnalysisConfidence.Heuristic, d.Confidence));
    }

    [Fact]
    public async Task CompareAssembly_MultiVersionAndResourceChanges_DoNotThrow()
    {
        using var ws = new TempWorkspace();
        var r1 = ws.PathOf("r1.txt");
        await File.WriteAllTextAsync(r1, "A");
        var a = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("a", "Dup.dll"), BaseSource, r1, "Res.One");
        var b = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("b", "Dup.dll"), BaseSource, r1, "Res.Two");

        var report = await CreateEngine().CompareAsync(
            ComparisonSource.FromPath(a), ComparisonSource.FromPath(b), new ComparisonOptions { UseCache = false });
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences), d => d.ChangeCategory == ChangeCategory.Resource && d.DifferenceType == DifferenceType.Removed);
        Assert.Contains(report.Assemblies.SelectMany(x => x.Differences), d => d.ChangeCategory == ChangeCategory.Resource && d.DifferenceType == DifferenceType.Added);
    }
}
