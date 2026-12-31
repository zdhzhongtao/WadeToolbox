using NetPeek.Analysis.Decompiler;
using NetPeek.Analysis.Export;
using NetPeek.Analysis.Metadata;
using NetPeek.Analysis.Resources;
using NetPeek.Cli;
using NetPeek.Core.Models;
using NetPeek.Storage;
using Xunit;

namespace NetPeek.Tests;

public sealed class ExportResourceAndCliTests
{
    [Fact]
    public async Task CodeExporter_ExportsSolutionProjectAndAnnotatedCsFiles()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("ExportSample.dll"),
            """
            namespace Export.Demo
            {
                public sealed class Alpha { public int A() => 1; }
                public sealed class Beta { public string B() => "hello"; }
            }
            """);

        var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);
        var exporter = new CodeExporterService(new IcsDecompilerService());
        var outDir = ws.PathOf("exported");

        var result = await exporter.ExportAsync(asm, new CodeExportOptions(outDir, CodeExportScope.Assembly, GenerateProjectAndSolution: true));
        Assert.Equal(2, result.ExportedFileCount);
        Assert.Empty(result.Failures);
        Assert.NotNull(result.ProjectPath);
        Assert.NotNull(result.SolutionPath);
        Assert.True(File.Exists(result.ProjectPath));
        Assert.True(File.Exists(result.SolutionPath));

        var alphaCs = await File.ReadAllTextAsync(Path.Combine(outDir, "Export", "Demo", "Alpha.cs"));
        Assert.Contains("Decompiled by NetPeek", alphaCs);
        Assert.Contains("class Alpha", alphaCs);
    }

    [Fact]
    public async Task ResourceContentService_ReadsClassifiesAndSavesTextAndImageResources()
    {
        using var ws = new TempWorkspace();
        var txtPath = ws.PathOf("info.txt");
        await File.WriteAllTextAsync(txtPath, "NetPeek 中文资源内容");

        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("ResDemo.dll"),
            "namespace R { public class Dummy {} }",
            embeddedResourcePath: txtPath,
            embeddedResourceName: "R.info.txt");

        var svc = new ResourceContentService();
        var payload = await svc.ReadEmbeddedResourceAsync(dll, "R.info.txt");
        Assert.Equal(ResourceContentKind.Text, payload.Kind);
        Assert.Contains("NetPeek 中文资源内容", payload.TextPreview);

        var saved = ws.PathOf("saved_info.txt");
        await svc.SaveResourceAsync(dll, "R.info.txt", saved);
        Assert.Equal("NetPeek 中文资源内容", await File.ReadAllTextAsync(saved));
    }

    [Fact]
    public void UserPreferencesStore_DefaultsToLightThemeAndPersistsChanges()
    {
        using var ws = new TempWorkspace();
        var store = new UserPreferencesStore(ws.PathOf("settings.json"));
        var defaults = store.Load();
        Assert.False(defaults.IsDarkTheme); // Daytime Light theme MUST be default!

        defaults.EditorFontSize = 15;
        defaults.RecentFiles.Add(@"C:\Demo\Test.dll");
        store.Save(defaults);

        var reloaded = store.Load();
        Assert.Equal(15, reloaded.EditorFontSize);
        Assert.Single(reloaded.RecentFiles);
    }

    [Fact]
    public async Task CliCommands_DecompileSearchAndExport_WorkEndToEnd()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("CliDemo.dll"),
            """
            namespace Cli.Sample
            {
                public sealed class Greeter { public string Say() => "HELLO_CLI_FTS5"; }
            }
            """);

        var stdout = new StringWriter();
        var stderr = new StringWriter();

        int decExit = await CliRunner.RunAsync(["decompile", dll, "--type", "Cli.Sample.Greeter"], stdout, stderr);
        Assert.Equal(0, decExit);
        Assert.Contains("class Greeter", stdout.ToString());

        await using var cache = new SqliteAnalysisCacheStore(ws.PathOf("cli_search.db"));
        var searchOut = new StringWriter();
        int searchExit = await CliRunner.RunAsync(["search", dll, "HELLO_CLI_FTS5", "--kind", "stringliteral"], searchOut, stderr, cache);
        Assert.Equal(0, searchExit);
        Assert.Contains("HELLO_CLI_FTS5", searchOut.ToString());

        var exportDir = ws.PathOf("cli_export");
        var expOut = new StringWriter();
        int expExit = await CliRunner.RunAsync(["export", dll, "--out", exportDir], expOut, stderr);
        Assert.Equal(0, expExit);
        Assert.True(File.Exists(Path.Combine(exportDir, "CliDemo.csproj")));
    }

    [Fact]
    public async Task CliArgumentsAndExeSearch_ValidateStrictly()
    {
        using var ws = new TempWorkspace();
        var dir = ws.PathOf("search_exe");
        var exe = await TestAssemblyCompiler.CompileExeAsync(
            Path.Combine(dir, "CliApp.exe"),
            """
            namespace Cli.ExeApp
            {
                public static class Program { public static void Main() { var _ = "EXE_SEARCH_TOKEN"; } }
            }
            """);
        Assert.True(File.Exists(exe));

        var stdout = new StringWriter();
        var stderr = new StringWriter();

        Assert.Equal(2, await CliRunner.RunAsync(["compare", exe, exe, "--parallel", "abc"], stdout, stderr));
        Assert.Equal(2, await CliRunner.RunAsync(["decompile", exe, "--lang", "invalid"], stdout, stderr));
        Assert.Equal(2, await CliRunner.RunAsync(["search", dir, "EXE_SEARCH_TOKEN", "--limit", "0"], stdout, stderr));
        Assert.Equal(0, await CliRunner.RunAsync(["compare", exe, exe, "--parallel", "2", "--no-cache"], stdout, stderr));

        await using var cache = new SqliteAnalysisCacheStore(ws.PathOf("exe_search.db"));
        var searchOut = new StringWriter();
        Assert.Equal(0, await CliRunner.RunAsync(["search", dir, "EXE_SEARCH_TOKEN", "--kind", "stringliteral"], searchOut, stderr, cache));
        Assert.Contains("EXE_SEARCH_TOKEN", searchOut.ToString());
    }
}
