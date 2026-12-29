using System.IO.Compression;
using System.Text;
using NetPeek.Analysis.Adapters.Dataverse;
using NetPeek.Analysis.Archives;
using NetPeek.Analysis.Diff;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;
using Xunit;

namespace NetPeek.Tests;

public sealed class DataverseAnalyzerTests
{
    private const string StubPluginSource = """
        using System;
        namespace Microsoft.Xrm.Sdk
        {
            public interface IPlugin { void Execute(IServiceProvider serviceProvider); }
            public interface IPluginExecutionContext { string MessageName { get; } string PrimaryEntityName { get; } }
            public interface IOrganizationService { Guid Create(Entity entity); void Update(Entity entity); }
            public class Entity
            {
                public Entity(string logicalName) { }
                public object this[string attributeName] { get => ""; set { } }
            }
        }
        namespace Microsoft.Xrm.Sdk.Query
        {
            public class QueryExpression { public QueryExpression(string entityName) { } }
        }
        namespace Demo.Plugins
        {
            public abstract class PluginBase : Microsoft.Xrm.Sdk.IPlugin
            {
                public abstract void Execute(IServiceProvider serviceProvider);
            }
            public sealed class OrderValidationPlugin : PluginBase
            {
                public override void Execute(IServiceProvider sp)
                {
                    var ctx = (Microsoft.Xrm.Sdk.IPluginExecutionContext)sp.GetService(typeof(Microsoft.Xrm.Sdk.IPluginExecutionContext));
                    var svc = (Microsoft.Xrm.Sdk.IOrganizationService)sp.GetService(typeof(Microsoft.Xrm.Sdk.IOrganizationService));
                    var _ = ctx.MessageName;
                    var e = new Microsoft.Xrm.Sdk.Entity("qcm_order");
                    e["qcm_status"] = "ok";
                    var q = new Microsoft.Xrm.Sdk.Query.QueryExpression("qcm_orderline");
                    var fetch = "<fetch><entity name='qcm_order' /></fetch>";
                    if (fetch.Length > 0 && q != null) svc.Update(e);
                }
            }
        }
        """;

    [Fact]
    public async Task AnalyzePluginAssembly_DetectsIPluginBaseAndStaticUsages()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("DemoPlugins.dll"), StubPluginSource);

        var extractor = new SafeArchiveExtractor();
        var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), extractor);
        var dv = new DataverseAnalyzer(extractor, engine);

        var types = await dv.AnalyzePluginAssemblyAsync(dll);
        Assert.Contains(types, t => t.FullName == "Demo.Plugins.PluginBase" && t.Role == DataversePluginRole.PluginBaseClass);

        var plugin = Assert.Single(types, t => t.FullName == "Demo.Plugins.OrderValidationPlugin");
        Assert.Equal(DataversePluginRole.IPlugin, plugin.Role);
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "EntityLogicalName" && u.Value == "qcm_order");
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "FieldLogicalName" && u.Value == "qcm_status");
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "QueryExpression" && u.Value == "qcm_orderline");
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "FetchXml");
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "OrganizationServiceCall" && u.Value == "Update");
        Assert.Contains(plugin.StaticUsages, u => u.Kind == "ExecutionContextCall" && u.Value == "MessageName");
    }

    [Fact]
    public async Task CompareSolutions_IdenticalDllWithChangedStepConfig_ReportsStepDiffAndRedactsSecrets()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("DemoPlugins.dll"), StubPluginSource);

        var solA = CreateSyntheticSolutionZip(ws.PathOf("SolA.zip"), dll, "1.0.0.1", "qcm_status", "SUPER_SECRET_A", "9ebdbb1b-ea3e-db11-86a7-000a3a5473e8");
        var solB = CreateSyntheticSolutionZip(ws.PathOf("SolB.zip"), dll, "1.0.0.2", "qcm_status,qcm_amount", "SUPER_SECRET_B", "9ebdbb1b-ea3e-db11-86a7-000a3a5473e8");

        var extractor = new SafeArchiveExtractor();
        var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), extractor);
        var dv = new DataverseAnalyzer(extractor, engine);

        var report = await dv.CompareSolutionsAsync(solA, solB);

        // DLLs are byte-identical => code report must show 0 modified assemblies
        Assert.Equal(0, report.AssemblyCodeReport.Summary.ModifiedAssemblies);
        // Step config changed => ExitCode MUST be 1 and StepDifferences populated!
        Assert.Equal(1, report.ExitCode);
        Assert.Contains(report.StepDifferences, d => d.ChangeField == "FilteringAttributes");
        Assert.Contains(report.StepDifferences, d => d.ChangeField == "UnsecureConfig"
            && !d.OldValue!.Contains("SUPER_SECRET_A") && !d.NewValue!.Contains("SUPER_SECRET_B")
            && d.OldValue.Contains("REDACTED"));
    }

    [Fact]
    public async Task AnalyzeSolution_UnknownMessageGuid_MarkedUnknownExplicitly()
    {
        using var ws = new TempWorkspace();
        var dll = await TestAssemblyCompiler.CompileLibraryAsync(ws.PathOf("DemoPlugins.dll"), StubPluginSource);
        var sol = CreateSyntheticSolutionZip(ws.PathOf("SolUnk.zip"), dll, "1.0.0.1", "qcm_status", "cfg", "11111111-2222-3333-4444-555555555555");

        var extractor = new SafeArchiveExtractor();
        var engine = new AssemblyComparisonEngine(new StaticMetadataReaderService(), extractor);
        var dv = new DataverseAnalyzer(extractor, engine);

        var model = await dv.AnalyzeSolutionAsync(sol);
        var step = Assert.Single(model.Steps);
        Assert.Equal(AnalysisConfidence.Unknown, step.Confidence);
        Assert.StartsWith("Unknown (", step.MessageName);
    }

    private static string CreateSyntheticSolutionZip(
        string zipPath, string dllPath, string version, string filteringAttrs, string unsecureCfg, string messageId)
    {
        var solXml = $"""
            <ImportExportXml>
              <SolutionManifest>
                <UniqueName>TestQcmSol</UniqueName>
                <Version>{version}</Version>
                <Managed>0</Managed>
              </SolutionManifest>
            </ImportExportXml>
            """;

        var custXml = $$"""
            <ImportExportXml>
              <SolutionPluginAssemblies>
                <PluginAssembly FullName="DemoPlugins, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null" PluginAssemblyId="aaaa0000-0000-0000-0000-000000000001">
                  <IsolationMode>2</IsolationMode>
                  <FileName>/PluginAssemblies/DemoPlugins/DemoPlugins.dll</FileName>
                  <PluginTypes>
                    <PluginType AssemblyQualifiedName="Demo.Plugins.OrderValidationPlugin, DemoPlugins" PluginTypeId="bbbb0000-0000-0000-0000-000000000001" Name="OrderValidationPlugin" />
                  </PluginTypes>
                </PluginAssembly>
              </SolutionPluginAssemblies>
              <SdkMessageProcessingSteps>
                <SdkMessageProcessingStep Name="Validate Order" SdkMessageProcessingStepId="{cccc0000-0000-0000-0000-000000000001}">
                  <SdkMessageId>{{messageId}}</SdkMessageId>
                  <PluginTypeName>Demo.Plugins.OrderValidationPlugin, DemoPlugins</PluginTypeName>
                  <PluginTypeId>bbbb0000-0000-0000-0000-000000000001</PluginTypeId>
                  <PrimaryEntity>qcm_order</PrimaryEntity>
                  <Stage>20</Stage>
                  <Mode>0</Mode>
                  <Rank>1</Rank>
                  <Configuration>{{unsecureCfg}}</Configuration>
                  <FilteringAttributes>{{filteringAttrs}}</FilteringAttributes>
                  <SdkMessageProcessingStepImages>
                    <SdkMessageProcessingStepImage Name="PreImg">
                      <SdkMessageProcessingStepImageId>{dddd0000-0000-0000-0000-000000000001}</SdkMessageProcessingStepImageId>
                      <ImageType>0</ImageType>
                      <EntityAlias>pre</EntityAlias>
                      <MessagePropertyName>Target</MessagePropertyName>
                      <Attributes>qcm_status</Attributes>
                    </SdkMessageProcessingStepImage>
                  </SdkMessageProcessingStepImages>
                </SdkMessageProcessingStep>
              </SdkMessageProcessingSteps>
            </ImportExportXml>
            """;

        using var zip = ZipFile.Open(zipPath, ZipArchiveMode.Create);
        WriteText(zip, "solution.xml", solXml);
        WriteText(zip, "customizations.xml", custXml);
        zip.CreateEntryFromFile(dllPath, "PluginAssemblies/DemoPlugins/DemoPlugins.dll");
        return zipPath;
    }

    private static void WriteText(ZipArchive zip, string name, string content)
    {
        var e = zip.CreateEntry(name);
        using var s = new StreamWriter(e.Open(), Encoding.UTF8);
        s.Write(content);
    }
}
