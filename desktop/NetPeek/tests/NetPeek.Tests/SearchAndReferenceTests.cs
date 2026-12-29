using NetPeek.Analysis.Metadata;
using NetPeek.Analysis.Search;
using NetPeek.Core;
using NetPeek.Core.Models;
using NetPeek.Storage;
using Xunit;

namespace NetPeek.Tests;

public sealed class SearchAndReferenceTests
{
    [Fact]
    public async Task Fts5Search_And_StaticReferences_CoverTypesMembersStringsCallsFieldsAndOverrides()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(
            ws.PathOf("SearchDemo.dll"),
            """
            namespace Search.Sample
            {
                public interface IProcessor { int Execute(int x); }
                public class BaseProcessor : IProcessor
                {
                    protected int _counter = 10;
                    public virtual int Execute(int x) { _counter = x; return _counter; }
                }
                public sealed class BillingProcessor : BaseProcessor
                {
                    public override int Execute(int x)
                    {
                        var msg = "INVOICE_CALCULATION_TOKEN_XYZ";
                        _ = msg.Length;
                        return base.Execute(x) + _counter;
                    }
                }
            }
            """);

        var asm = await new StaticMetadataReaderService().ReadAssemblyAsync(dll);
        var analyzer = new StaticReferenceAnalyzer();
        var doc = await analyzer.AnalyzeAssemblyAsync(asm);

        await using var store = new SqliteAnalysisCacheStore(ws.PathOf("p4.db"));
        Assert.False(await store.IsIndexedAsync(asm.FileHash, VersionInfo.SearchIndexVersion));

        await store.IndexAssemblyAsync(doc, VersionInfo.SearchIndexVersion);
        Assert.True(await store.IsIndexedAsync(asm.FileHash, VersionInfo.SearchIndexVersion));

        // Type search
        var typeHits = await store.SearchAsync(new SearchQuery("BillingProcessor", SearchEntityKind.Type));
        Assert.Contains(typeHits, h => h.DisplayName == "BillingProcessor");

        // String literal search
        var strHits = await store.SearchAsync(new SearchQuery("INVOICE_CALCULATION_TOKEN_XYZ", SearchEntityKind.StringLiteral));
        Assert.Single(strHits);

        // Exotic C# syntax characters must NEVER crash FTS5 query parser
        var safeExotic = await store.SearchAsync(new SearchQuery("List<int>::Foo(bar) - test"));
        Assert.NotNull(safeExotic);

        // Reference search: interface implementation, field read/write, override
        var ifaceRefs = await store.FindReferencesAsync("IProcessor");
        Assert.Contains(ifaceRefs.ImplementationsOrOverrides, r => r.Kind == ReferenceKind.InterfaceImplementation && r.SourceTypeFullName.EndsWith("BaseProcessor"));

        var fieldRefs = await store.FindReferencesAsync("_counter");
        Assert.Contains(fieldRefs.IncomingReferences, r => r.Kind == ReferenceKind.FieldWrite);
        Assert.Contains(fieldRefs.IncomingReferences, r => r.Kind == ReferenceKind.FieldRead);

        var overrideRefs = await store.FindReferencesAsync("BaseProcessor::Execute");
        Assert.Contains(overrideRefs.ImplementationsOrOverrides, r => r.Kind == ReferenceKind.MethodOverride);
    }
}
