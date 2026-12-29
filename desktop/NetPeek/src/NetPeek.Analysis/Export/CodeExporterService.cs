using System.Diagnostics;
using System.Text;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Export;

/// <summary>
/// Exports decompiled C# code for an Assembly, Namespace, or single Type,
/// optionally generating an SDK-style .csproj and .sln preserving references.
/// Isolates per-type decompilation failures and writes EXPORT-FAILURES.txt.
/// </summary>
public sealed class CodeExporterService : ICodeExporterService
{
    private readonly IDecompilerService _decompiler;

    public CodeExporterService(IDecompilerService decompiler)
    {
        _decompiler = decompiler;
    }

    public async Task<CodeExportResult> ExportAsync(
        AssemblyModel assembly,
        CodeExportOptions options,
        IProgress<(int Done, int Total, string Current)>? progress = null,
        CancellationToken cancellationToken = default)
    {
        var sw = Stopwatch.StartNew();
        var outDir = Path.GetFullPath(options.OutputDirectory);
        Directory.CreateDirectory(outDir);

        var targets = SelectTypes(assembly, options).ToList();
        var failures = new List<CodeExportFailure>();
        var decOpts = options.DecompilerOptions ?? new DecompilerOptions();
        int exported = 0;

        for (int i = 0; i < targets.Count; i++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var type = targets[i];
            progress?.Report((i, targets.Count, type.FullName));

            try
            {
                var res = await _decompiler.DecompileTypeAsync(
                    type.ModuleFilePath, type.MetadataToken, DecompileLanguage.CSharp, decOpts, cancellationToken)
                    .ConfigureAwait(false);

                if (!res.Succeeded)
                {
                    failures.Add(new CodeExportFailure(type.FullName, res.ErrorMessage ?? "Decompilation failed."));
                }

                var relDir = string.IsNullOrEmpty(type.Namespace)
                    ? ""
                    : Path.Combine(type.Namespace.Split('.').Select(SanitizeFileSegment).ToArray());
                var fileDir = string.IsNullOrEmpty(relDir) ? outDir : Path.Combine(outDir, relDir);
                Directory.CreateDirectory(fileDir);

                var fileName = SanitizeFileSegment(type.Name) + ".cs";
                var filePath = Path.Combine(fileDir, fileName);

                var banner = $"""
                    // Decompiled by NetPeek v{VersionInfo.AppVersion} ({VersionInfo.EngineVersion})
                    // Assembly: {assembly.FullName}
                    // Module:   {type.ModuleName} (Token: 0x{type.MetadataToken:X8})
                    // Notice:   Decompiled output for analysis; not guaranteed to recompile without edits.

                    """;
                await File.WriteAllTextAsync(filePath, banner + res.Code, new UTF8Encoding(false), cancellationToken)
                    .ConfigureAwait(false);
                exported++;
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (Exception ex)
            {
                failures.Add(new CodeExportFailure(type.FullName, ex.Message));
            }
        }

        string? csprojPath = null;
        string? slnPath = null;

        if (options.GenerateProjectAndSolution && options.Scope != CodeExportScope.Type)
        {
            var safeAsmName = SanitizeFileSegment(assembly.Name);
            csprojPath = Path.Combine(outDir, $"{safeAsmName}.csproj");
            await File.WriteAllTextAsync(csprojPath, BuildCsproj(assembly), new UTF8Encoding(false), cancellationToken)
                .ConfigureAwait(false);

            slnPath = Path.Combine(outDir, $"{safeAsmName}.sln");
            await File.WriteAllTextAsync(slnPath, BuildSln(safeAsmName, $"{safeAsmName}.csproj"), new UTF8Encoding(false), cancellationToken)
                .ConfigureAwait(false);
        }

        if (failures.Count > 0)
        {
            var failLines = failures.Select(f => $"{f.TypeFullName}\t{f.ErrorMessage}");
            var failFile = Path.Combine(outDir, "EXPORT-FAILURES.txt");
            await File.WriteAllTextAsync(failFile,
                $"NetPeek Export Failures ({failures.Count})\n" + string.Join("\n", failLines),
                new UTF8Encoding(true), cancellationToken).ConfigureAwait(false);
        }

        progress?.Report((targets.Count, targets.Count, "Done"));
        sw.Stop();
        return new CodeExportResult(outDir, slnPath, csprojPath, exported, failures, sw.Elapsed);
    }

    private static IEnumerable<TypeModel> SelectTypes(AssemblyModel asm, CodeExportOptions opts)
    {
        var allTop = asm.AllTypes.Where(t => !t.IsCompilerGenerated);
        return opts.Scope switch
        {
            CodeExportScope.Type when opts.TypeMetadataToken is int tok =>
                Flatten(asm.AllTypes).Where(t => t.MetadataToken == tok),
            CodeExportScope.Namespace when !string.IsNullOrEmpty(opts.NamespaceFilter) =>
                allTop.Where(t => string.Equals(
                    string.IsNullOrEmpty(t.Namespace) ? "-" : t.Namespace,
                    opts.NamespaceFilter, StringComparison.Ordinal)),
            _ => allTop
        };
    }

    private static IEnumerable<TypeModel> Flatten(IEnumerable<TypeModel> types)
    {
        foreach (var t in types)
        {
            yield return t;
            foreach (var n in Flatten(t.NestedTypes)) yield return n;
        }
    }

    private static string BuildCsproj(AssemblyModel asm)
    {
        var tfm = MapTargetFramework(asm.TargetFramework);
        var refs = asm.AssemblyReferences
            .Where(r => !r.Name.Equals("mscorlib", StringComparison.OrdinalIgnoreCase)
                        && !r.Name.Equals("System.Runtime", StringComparison.OrdinalIgnoreCase)
                        && !r.Name.Equals("System.Private.CoreLib", StringComparison.OrdinalIgnoreCase))
            .Select(r => $"    <Reference Include=\"{System.Security.SecurityElement.Escape(r.Name)}\" />")
            .Distinct()
            .ToList();

        var refBlock = refs.Count == 0
            ? ""
            : "\n  <ItemGroup>\n" + string.Join("\n", refs) + "\n  </ItemGroup>\n";

        return $"""
            <!-- Generated by NetPeek v{VersionInfo.AppVersion} from decompiled assembly. May require manual adjustments to compile. -->
            <Project Sdk="Microsoft.NET.Sdk">
              <PropertyGroup>
                <TargetFramework>{tfm}</TargetFramework>
                <AssemblyName>{System.Security.SecurityElement.Escape(asm.Name)}</AssemblyName>
                <Version>{System.Security.SecurityElement.Escape(asm.Version)}</Version>
                <LangVersion>latest</LangVersion>
                <Nullable>disable</Nullable>
                <ImplicitUsings>disable</ImplicitUsings>
              </PropertyGroup>{refBlock}</Project>
            """;
    }

    private static string BuildSln(string projectName, string csprojFile)
    {
        var projGuid = Guid.NewGuid().ToString("B").ToUpperInvariant();
        var typeGuid = "{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}";
        return $"""
            Microsoft Visual Studio Solution File, Format Version 12.00
            # Visual Studio Version 17
            Project("{typeGuid}") = "{projectName}", "{csprojFile}", "{projGuid}"
            EndProject
            Global
            	GlobalSection(SolutionConfigurationPlatforms) = preSolution
            		Debug|Any CPU = Debug|Any CPU
            		Release|Any CPU = Release|Any CPU
            	EndGlobalSection
            	GlobalSection(ProjectConfigurationPlatforms) = postSolution
            		{projGuid}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
            		{projGuid}.Debug|Any CPU.Build.0 = Debug|Any CPU
            		{projGuid}.Release|Any CPU.ActiveCfg = Release|Any CPU
            		{projGuid}.Release|Any CPU.Build.0 = Release|Any CPU
            	EndGlobalSection
            EndGlobal
            """;
    }

    private static string MapTargetFramework(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return "net10.0";
        if (raw.Contains(".NETFramework,Version=v4.8", StringComparison.OrdinalIgnoreCase)) return "net48";
        if (raw.Contains(".NETFramework,Version=v4.7.2", StringComparison.OrdinalIgnoreCase)) return "net472";
        if (raw.Contains(".NETFramework,Version=v4.6.2", StringComparison.OrdinalIgnoreCase)) return "net462";
        if (raw.Contains(".NETFramework,Version=v4.", StringComparison.OrdinalIgnoreCase)) return "net48";
        if (raw.Contains(".NETStandard,Version=v2.0", StringComparison.OrdinalIgnoreCase)) return "netstandard2.0";
        if (raw.Contains(".NETStandard,Version=v2.1", StringComparison.OrdinalIgnoreCase)) return "netstandard2.1";
        if (raw.Contains("v8.0", StringComparison.OrdinalIgnoreCase)) return "net8.0";
        if (raw.Contains("v9.0", StringComparison.OrdinalIgnoreCase)) return "net9.0";
        if (raw.Contains("v10.0", StringComparison.OrdinalIgnoreCase)) return "net10.0";
        return "net10.0";
    }

    private static string SanitizeFileSegment(string name)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var sb = new StringBuilder(name.Length);
        foreach (var ch in name)
        {
            sb.Append(invalid.Contains(ch) || ch is '<' or '>' or '`' or ':' ? '_' : ch);
        }
        return sb.Length > 0 ? sb.ToString() : "Type";
    }
}
