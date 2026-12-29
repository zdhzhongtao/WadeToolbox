using NetPeek.Analysis.Decompiler;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using Xunit;

namespace NetPeek.Tests;

public sealed class MetadataAndDecompilerTests
{
    [Fact]
    public async Task ReadAssembly_ValidNet10Dll_ExtractsTypesMembersReferencesAndResources()
    {
        using var ws = new TempWorkspace();
        var resFile = ws.PathOf("payload.txt");
        await File.WriteAllTextAsync(resFile, "hello-netpeek");

        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("SampleLib.dll"),
            """
            using System;
            namespace Demo.Core
            {
                public interface IRunner { int Run(int x); }
                public sealed class Calculator : IRunner
                {
                    public const int Magic = 42;
                    public string Label { get; set; } = "default";
                    public event EventHandler? Done;
                    public int Run(int x) { Done?.Invoke(this, EventArgs.Empty); return x + Magic; }
                }
            }
            """,
            embeddedResourcePath: resFile,
            embeddedResourceName: "Demo.payload.txt");

        var reader = new StaticMetadataReaderService();
        var asm = await reader.ReadAssemblyAsync(dll);

        Assert.Equal(AssemblyLoadStatus.Succeeded, asm.LoadStatus);
        Assert.Equal("SampleLib", asm.Name);
        Assert.True(asm.Snapshot?.IntegrityVerified);
        Assert.NotEmpty(asm.AssemblyReferences);
        Assert.Single(asm.Resources);
        Assert.Equal("Demo.payload.txt", asm.Resources[0].Name);
        Assert.NotNull(asm.Resources[0].ContentSha256);

        var calc = Assert.Single(asm.AllTypes, t => t.FullName == "Demo.Core.Calculator");
        Assert.Contains(calc.Fields, f => f.Name == "Magic" && f.ConstantValue == "42");
        Assert.Contains(calc.Properties, p => p.Name == "Label");
        Assert.Contains(calc.Events, e => e.Name == "Done");
        Assert.Contains(calc.Methods, m => m.Name == "Run" && m.NormalizedILHash is not null);
    }

    [Fact]
    public async Task ReadAssembly_MultiModuleNetModule_ReadsAndDecompilesBothModules()
    {
        using var ws = new TempWorkspace();
        var subMod = await TestAssemblyCompiler.CompileNetModuleAsync(
            ws.PathOf("SubHelper.netmodule"),
            """
            namespace Demo.Mod
            {
                public sealed class SubWorker { public int Double(int v) => v * 2; }
            }
            """);

        var mainDll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("HostApp.dll"),
            """
            namespace Demo.Mod
            {
                public sealed class HostEntry { public int Exec(int v) => new SubWorker().Double(v) + 1; }
            }
            """,
            addModulePath: subMod);

        var reader = new StaticMetadataReaderService();
        var asm = await reader.ReadAssemblyAsync(mainDll);

        Assert.Equal(AssemblyLoadStatus.Succeeded, asm.LoadStatus);
        Assert.Equal(2, asm.ModuleCount);
        Assert.False(asm.HasMissingModules);
        Assert.NotNull(asm.CompositeAssemblyHash);

        var subType = Assert.Single(asm.AllTypes, t => t.FullName == "Demo.Mod.SubWorker");
        Assert.Equal("SubHelper.netmodule", subType.ModuleName);

        // Verify ICSharpCode.Decompiler decompiles the .netmodule type via its own module path
        var decompiler = new IcsDecompilerService();
        var cs = await decompiler.DecompileTypeAsync(subType.ModuleFilePath, subType.MetadataToken, DecompileLanguage.CSharp);
        Assert.True(cs.Succeeded);
        Assert.Contains("class SubWorker", cs.Code);
        Assert.False(cs.FromCache);

        // Second call must hit memory LRU cache
        var csCached = await decompiler.DecompileTypeAsync(subType.ModuleFilePath, subType.MetadataToken, DecompileLanguage.CSharp);
        Assert.True(csCached.Succeeded);
        Assert.True(csCached.FromCache);

        // IL view works too
        var il = await decompiler.DecompileTypeAsync(subType.ModuleFilePath, subType.MetadataToken, DecompileLanguage.IL);
        Assert.True(il.Succeeded);
        Assert.Contains(".method", il.Code);

        // Deleting .netmodule must mark HasMissingModules = true and clear CompositeAssemblyHash
        File.Delete(subMod);
        var asmMissing = await reader.ReadAssemblyAsync(mainDll);
        Assert.Equal(AssemblyLoadStatus.MissingModules, asmMissing.LoadStatus);
        Assert.True(asmMissing.HasMissingModules);
        Assert.Null(asmMissing.CompositeAssemblyHash);
    }

    [Fact]
    public async Task ReadAssembly_CorruptedAndNativeFiles_IsolatedWithoutCrash()
    {
        using var ws = new TempWorkspace();
        var corruptPath = ws.PathOf("corrupt.dll");
        await File.WriteAllBytesAsync(corruptPath, new byte[512]);

        var reader = new StaticMetadataReaderService();
        var corruptAsm = await reader.ReadAssemblyAsync(corruptPath);
        Assert.Equal(AssemblyLoadStatus.CorruptedPE, corruptAsm.LoadStatus);

        // Check a genuine Windows native DLL (kernel32.dll) is detected as NativeOrNonManaged
        var nativePath = Path.Combine(Environment.SystemDirectory, "kernel32.dll");
        if (File.Exists(nativePath))
        {
            var nativeAsm = await reader.ReadAssemblyAsync(nativePath);
            Assert.Equal(AssemblyLoadStatus.NativeOrNonManaged, nativeAsm.LoadStatus);
        }
    }

    [Fact]
    public async Task ReadAssembly_SupportsCancellationAndDependencyResolution()
    {
        var sysDll = typeof(object).Assembly.Location;
        var reader = new StaticMetadataReaderService();
        using var cts = new CancellationTokenSource();
        cts.Cancel();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => reader.ReadAssemblyAsync(sysDll, cancellationToken: cts.Token));

        var resolver = new AssemblyDependencyResolver();
        var fakeMissing = new AssemblyReferenceModel("NonExistent.Custom.Library", "1.2.3.4", "neutral", "null", "NonExistent.Custom.Library, Version=1.2.3.4");
        var res = resolver.Resolve(fakeMissing, sysDll);
        Assert.False(res.Resolved);
        Assert.Equal("Unresolved", res.ResolutionSource);
    }
}
