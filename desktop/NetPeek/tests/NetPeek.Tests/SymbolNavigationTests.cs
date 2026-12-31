using NetPeek.Analysis.Decompiler;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using Xunit;

namespace NetPeek.Tests;

public sealed class SymbolNavigationTests
{
    private const string NavigationSampleSource = """
        using System;
        namespace NavDemo
        {
            public interface IGreeter
            {
                string Greet(string target);
            }

            public sealed class GreeterHelper
            {
                public int Offset = 10;
                public string Prefix { get; set; } = "Hi";
                public event EventHandler? Invoked;

                public string Format(string name)
                {
                    Invoked?.Invoke(this, EventArgs.Empty);
                    return Prefix + ":" + name + ":" + Offset;
                }
            }

            public sealed class Runner : IGreeter
            {
                private readonly GreeterHelper _helper = new();
                public string Greet(string target)
                {
                    _helper.Prefix = "Hello";
                    var currentOffset = _helper.Offset;
                    _helper.Invoked += OnInvoked;
                    var text = _helper.Format(target);
                    return currentOffset + "-" + text;
                }

                private void OnInvoked(object? sender, EventArgs e)
                {
                }
            }
        }
        """;

    [Fact]
    public async Task DecompileCSharp_SymbolSpans_OffsetsMatchExactCodeSubstringsAndAreSorted()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("NavSample.dll"), NavigationSampleSource);
        var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);
        var runner = Assert.Single(asm.AllTypes, t => t.FullName == "NavDemo.Runner");

        var decompiler = new IcsDecompilerService();
        var result = await decompiler.DecompileTypeAsync(runner.ModuleFilePath, runner.MetadataToken, DecompileLanguage.CSharp);

        Assert.True(result.Succeeded);
        Assert.NotEmpty(result.SymbolSpans);

        int prevEnd = -1;
        foreach (var span in result.SymbolSpans)
        {
            Assert.True(span.StartOffset >= 0);
            Assert.True(span.Length > 0);
            Assert.True(span.EndOffset <= result.Code.Length);
            Assert.True(span.StartOffset >= prevEnd, $"Span at {span.StartOffset} overlaps previous end {prevEnd}");
            Assert.NotEqual(0, span.TargetMetadataToken);
            Assert.False(string.IsNullOrWhiteSpace(span.TargetAssemblyName));
            Assert.False(string.IsNullOrWhiteSpace(span.FullName));

            var slice = result.Code.Substring(span.StartOffset, span.Length);
            Assert.False(string.IsNullOrWhiteSpace(slice));
            prevEnd = span.EndOffset;
        }
    }

    [Fact]
    public async Task DecompileCSharp_SymbolSpans_CapturesTypeMethodPropertyFieldEventTokensAccurately()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("NavTokens.dll"), NavigationSampleSource);
        var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);
        var helper = Assert.Single(asm.AllTypes, t => t.FullName == "NavDemo.GreeterHelper");
        var runner = Assert.Single(asm.AllTypes, t => t.FullName == "NavDemo.Runner");

        var formatMethod = Assert.Single(helper.Methods, m => m.Name == "Format");
        var prefixProp = Assert.Single(helper.Properties, p => p.Name == "Prefix");
        var offsetField = Assert.Single(helper.Fields, f => f.Name == "Offset");
        var invokedEvent = Assert.Single(helper.Events, e => e.Name == "Invoked");

        var decompiler = new IcsDecompilerService();
        var result = await decompiler.DecompileTypeAsync(runner.ModuleFilePath, runner.MetadataToken, DecompileLanguage.CSharp);

        Assert.True(result.Succeeded);

        var typeSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.Kind == SymbolKind.Type &&
            s.TargetMetadataToken == helper.MetadataToken &&
            result.Code.Substring(s.StartOffset, s.Length) == "GreeterHelper");
        Assert.NotNull(typeSpan);
        Assert.Equal("NavTokens", typeSpan.TargetAssemblyName);

        var methodSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.Kind == SymbolKind.Method &&
            s.TargetMetadataToken == formatMethod.MetadataToken &&
            result.Code.Substring(s.StartOffset, s.Length) == "Format");
        Assert.NotNull(methodSpan);

        var propSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.Kind == SymbolKind.Property &&
            s.TargetMetadataToken == prefixProp.MetadataToken &&
            result.Code.Substring(s.StartOffset, s.Length) == "Prefix");
        Assert.NotNull(propSpan);

        var fieldSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.Kind == SymbolKind.Field &&
            s.TargetMetadataToken == offsetField.MetadataToken &&
            result.Code.Substring(s.StartOffset, s.Length) == "Offset");
        Assert.NotNull(fieldSpan);

        var eventSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.Kind == SymbolKind.Event &&
            s.TargetMetadataToken == invokedEvent.MetadataToken &&
            result.Code.Substring(s.StartOffset, s.Length) == "Invoked");
        Assert.NotNull(eventSpan);
    }

    [Fact]
    public async Task DecompileCSharp_SymbolSpans_CacheHitReturnsIdenticalSpans_AndILUnaffected()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("NavCache.dll"), NavigationSampleSource);
        var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);
        var runner = Assert.Single(asm.AllTypes, t => t.FullName == "NavDemo.Runner");

        var decompiler = new IcsDecompilerService();
        var first = await decompiler.DecompileTypeAsync(runner.ModuleFilePath, runner.MetadataToken, DecompileLanguage.CSharp);
        var second = await decompiler.DecompileTypeAsync(runner.ModuleFilePath, runner.MetadataToken, DecompileLanguage.CSharp);

        Assert.True(first.Succeeded);
        Assert.False(first.FromCache);
        Assert.True(second.Succeeded);
        Assert.True(second.FromCache);
        Assert.Equal(first.Code, second.Code);
        Assert.Equal(first.SymbolSpans, second.SymbolSpans);

        // IL view must remain pure text with no symbol spans
        var il = await decompiler.DecompileTypeAsync(runner.ModuleFilePath, runner.MetadataToken, DecompileLanguage.IL);
        Assert.True(il.Succeeded);
        Assert.Contains(".method", il.Code);
        Assert.Empty(il.SymbolSpans);
    }

    [Fact]
    public void SymbolSpanLookup_BinarySearch_HandlesBoundariesAndGaps()
    {
        var spans = new[]
        {
            new SymbolReferenceSpan(10, 5, "Asm", null, 0x02000001, "Ns.Alpha", SymbolKind.Type),
            new SymbolReferenceSpan(20, 4, "Asm", null, 0x06000002, "Ns.Alpha.Beta", SymbolKind.Method),
            new SymbolReferenceSpan(30, 6, "Asm", null, 0x04000003, "Ns.Alpha.Gamma", SymbolKind.Field)
        };

        Assert.Null(SymbolSpanLookup.FindAtOffset(Array.Empty<SymbolReferenceSpan>(), 0));
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, -1));
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, 9));
        Assert.Equal(0x02000001, SymbolSpanLookup.FindAtOffset(spans, 10)?.TargetMetadataToken);
        Assert.Equal(0x02000001, SymbolSpanLookup.FindAtOffset(spans, 14)?.TargetMetadataToken);
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, 15, allowEndBoundary: false));
        Assert.Equal(0x02000001, SymbolSpanLookup.FindAtOffset(spans, 15, allowEndBoundary: true)?.TargetMetadataToken);
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, 17, allowEndBoundary: true));
        Assert.Equal(0x06000002, SymbolSpanLookup.FindAtOffset(spans, 22)?.TargetMetadataToken);
        Assert.Equal(0x04000003, SymbolSpanLookup.FindAtOffset(spans, 35)?.TargetMetadataToken);
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, 36, allowEndBoundary: false));
        Assert.Equal(0x04000003, SymbolSpanLookup.FindAtOffset(spans, 36, allowEndBoundary: true)?.TargetMetadataToken);
        Assert.Null(SymbolSpanLookup.FindAtOffset(spans, 37, allowEndBoundary: true));
    }

    [Fact]
    public async Task DecompileCSharp_CrossAssemblyReference_CapturesDependencyAndResolvesReadOnly()
    {
        using var ws = new TempWorkspace();
        var depDll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("DepLib.dll"),
            """
            namespace ExternalDep
            {
                public sealed class TaxCalculator
                {
                    public int Compute(int amount) => amount * 2;
                }
            }
            """);

        var consumerDll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("Consumer.dll"),
            """
            using ExternalDep;
            namespace AppLayer
            {
                public sealed class OrderService
                {
                    public int Calc(TaxCalculator calculator, int raw) => calculator.Compute(raw);
                }
            }
            """,
            extraReferences: [depDll]);

        var reader = new StaticMetadataReaderService();
        var depAsm = await reader.ReadAssemblyAsync(depDll);
        var consumerAsm = await reader.ReadAssemblyAsync(consumerDll);
        var orderSvc = Assert.Single(consumerAsm.AllTypes, t => t.FullName == "AppLayer.OrderService");
        var taxType = Assert.Single(depAsm.AllTypes, t => t.FullName == "ExternalDep.TaxCalculator");
        var computeMethod = Assert.Single(taxType.Methods, m => m.Name == "Compute");

        var decompiler = new IcsDecompilerService();
        var result = await decompiler.DecompileTypeAsync(orderSvc.ModuleFilePath, orderSvc.MetadataToken, DecompileLanguage.CSharp);
        Assert.True(result.Succeeded);

        var depTypeSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.TargetAssemblyName == "DepLib" &&
            s.Kind == SymbolKind.Type &&
            s.TargetMetadataToken == taxType.MetadataToken);
        Assert.NotNull(depTypeSpan);

        var depMethodSpan = result.SymbolSpans.FirstOrDefault(s =>
            s.TargetAssemblyName == "DepLib" &&
            s.Kind == SymbolKind.Method &&
            s.TargetMetadataToken == computeMethod.MetadataToken);
        Assert.NotNull(depMethodSpan);

        var resolver = new AssemblyDependencyResolver();
        var asmRef = Assert.Single(consumerAsm.AssemblyReferences, r => r.Name == "DepLib");
        var resolved = resolver.Resolve(asmRef, consumerDll);
        Assert.True(resolved.Resolved);
        Assert.Equal("SameDirectory", resolved.ResolutionSource);
        Assert.Equal(Path.GetFullPath(depDll), Path.GetFullPath(resolved.ResolvedPath!));
    }
}
