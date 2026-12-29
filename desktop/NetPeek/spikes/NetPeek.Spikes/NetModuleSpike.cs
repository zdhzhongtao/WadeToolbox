using System.Diagnostics;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using ICSharpCode.Decompiler;
using ICSharpCode.Decompiler.CSharp;
using ICSharpCode.Decompiler.Metadata;

namespace NetPeek.Spikes;

internal static class NetModuleSpike
{
    public static async Task RunAsync()
    {
        Console.WriteLine("------------------------------------------------------------");
        Console.WriteLine("[Spike 1] Multi-Module Assembly (.netmodule) Verification");
        Console.WriteLine("------------------------------------------------------------");

        var workDir = Path.Combine(Path.GetTempPath(), "NetPeekSpike_NetModule_" + Guid.NewGuid().ToString("N")[..8]);
        Directory.CreateDirectory(workDir);

        try
        {
            var cscPath = FindCscDll();
            var refDir = FindNet10RefDir();
            Console.WriteLine($"Using Roslyn csc: {cscPath}");
            Console.WriteLine($"Using Ref Dir:    {refDir}");

            var modSrc = Path.Combine(workDir, "SubModule.cs");
            var hostSrc = Path.Combine(workDir, "MainHost.cs");
            var netmodulePath = Path.Combine(workDir, "SubModule.netmodule");
            var mainDllPath = Path.Combine(workDir, "MainHost.dll");

            await File.WriteAllTextAsync(modSrc, """
                using System;
                namespace Demo.MultiMod
                {
                    public sealed class ModuleCalculator
                    {
                        public int Compute(int x, int y) => checked(x * 3 + y);
                        public string Describe() => "From SubModule.netmodule";
                    }
                }
                """);

            await File.WriteAllTextAsync(hostSrc, """
                using System;
                namespace Demo.MultiMod
                {
                    public sealed class HostRunner
                    {
                        public string Run(int a, int b)
                        {
                            var calc = new ModuleCalculator();
                            return $"{calc.Describe()}: {calc.Compute(a, b)}";
                        }
                    }
                }
                """);

            var refArgs = BuildCoreRefArgs(refDir);

            // Step 1: Compile SubModule.netmodule
            var r1 = await RunDotnetCscAsync(cscPath, $"-target:module -optimize+ -deterministic- -out:\"{netmodulePath}\" {refArgs} \"{modSrc}\"");
            Console.WriteLine($"[Compile .netmodule] Exit={r1.ExitCode}, Exists={File.Exists(netmodulePath)}, Size={(File.Exists(netmodulePath) ? new FileInfo(netmodulePath).Length : 0)} B");
            if (r1.ExitCode != 0)
            {
                Console.WriteLine($"  stdout/stderr: {r1.Output}");
                return;
            }

            // Step 2: Compile MainHost.dll linking SubModule.netmodule
            var r2 = await RunDotnetCscAsync(cscPath, $"-target:library -optimize+ -deterministic- -addmodule:\"{netmodulePath}\" -out:\"{mainDllPath}\" {refArgs} \"{hostSrc}\"");
            Console.WriteLine($"[Compile MainHost.dll + addmodule] Exit={r2.ExitCode}, Exists={File.Exists(mainDllPath)}, Size={(File.Exists(mainDllPath) ? new FileInfo(mainDllPath).Length : 0)} B");
            if (r2.ExitCode != 0)
            {
                Console.WriteLine($"  stdout/stderr: {r2.Output}");
                return;
            }

            // Step 3: Read with System.Reflection.Metadata (SRM)
            Console.WriteLine("\n[SRM Metadata Inspection]");
            InspectWithSrm(mainDllPath, "MainHost.dll");
            InspectWithSrm(netmodulePath, "SubModule.netmodule");

            // Step 4: Inspect and Decompile with ICSharpCode.Decompiler
            Console.WriteLine("\n[ICSharpCode.Decompiler Inspection]");
            InspectWithIcsDecompiler(mainDllPath, netmodulePath);
        }
        finally
        {
            try { Directory.Delete(workDir, recursive: true); } catch { }
        }
    }

    private static void InspectWithSrm(string path, string label)
    {
        using var fs = File.OpenRead(path);
        using var pe = new PEReader(fs);
        var mr = pe.GetMetadataReader();
        var modDef = mr.GetModuleDefinition();
        Console.WriteLine($"  {label}: IsAssembly={mr.IsAssembly}, ModuleName={mr.GetString(modDef.Name)}, MVID={mr.GetGuid(modDef.Mvid)}");
        Console.WriteLine($"    TypeDefinitions ({mr.TypeDefinitions.Count}):");
        foreach (var th in mr.TypeDefinitions)
        {
            var td = mr.GetTypeDefinition(th);
            var name = mr.GetString(td.Name);
            if (name == "<Module>") continue;
            Console.WriteLine($"      - {mr.GetString(td.Namespace)}.{name} (Methods={td.GetMethods().Count})");
        }
        Console.WriteLine($"    AssemblyFiles ({mr.AssemblyFiles.Count}):");
        foreach (var afh in mr.AssemblyFiles)
        {
            var af = mr.GetAssemblyFile(afh);
            var hashHex = Convert.ToHexString(mr.GetBlobBytes(af.HashValue));
            Console.WriteLine($"      - {mr.GetString(af.Name)} (ContainsMetadata={af.ContainsMetadata}, Hash={hashHex[..Math.Min(16, hashHex.Length)]}...)");
        }
        Console.WriteLine($"    ExportedTypes ({mr.ExportedTypes.Count}):");
        foreach (var eth in mr.ExportedTypes)
        {
            var et = mr.GetExportedType(eth);
            Console.WriteLine($"      - {mr.GetString(et.Namespace)}.{mr.GetString(et.Name)} (ImplKind={et.Implementation.Kind})");
        }
    }

    private static void InspectWithIcsDecompiler(string mainDllPath, string netmodulePath)
    {
        var settings = new DecompilerSettings(LanguageVersion.Latest)
        {
            ThrowOnAssemblyResolveErrors = false
        };

        // 4a: Decompile MainHost.dll directly
        try
        {
            var decompiler = new CSharpDecompiler(mainDllPath, settings);
            var fullCode = decompiler.DecompileWholeModuleAsString();
            var hasHost = fullCode.Contains("class HostRunner");
            var hasSub = fullCode.Contains("class ModuleCalculator");
            Console.WriteLine($"  Decompile MainHost.dll: SUCCESS (Length={fullCode.Length}, HasHostRunner={hasHost}, HasModuleCalculatorInMain={hasSub})");

            // Check PEFile.Reader / Metadata / referenced modules in TypeSystem
            var ts = decompiler.TypeSystem;
            var allTypes = ts.MainModule.TypeDefinitions.Select(t => t.FullName).ToList();
            Console.WriteLine($"  TypeSystem.MainModule.TypeDefinitions: [{string.Join(", ", allTypes)}]");
            Console.WriteLine($"  TypeSystem.Modules count: {ts.Modules.Count}");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  Decompile MainHost.dll: FAILED ({ex.GetType().Name}: {ex.Message})");
        }

        // 4b: Decompile SubModule.netmodule standalone
        try
        {
            using var peFile = new PEFile(netmodulePath);
            var resolver = new UniversalAssemblyResolver(mainDllPath, throwOnError: false, targetFramework: null);
            var decompiler = new CSharpDecompiler(peFile, resolver, settings);
            var modCode = decompiler.DecompileWholeModuleAsString();
            Console.WriteLine($"  Decompile SubModule.netmodule standalone: SUCCESS (Length={modCode.Length}, HasModuleCalculator={modCode.Contains("class ModuleCalculator")})");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  Decompile SubModule.netmodule standalone: FAILED ({ex.GetType().Name}: {ex.Message})");
        }

        // 4c: Try DecompileWholeModule on MainHost with custom resolver / PEFile
        try
        {
            using var mainPe = new PEFile(mainDllPath);
            var files = mainPe.Metadata.AssemblyFiles.Select(h => mainPe.Metadata.GetString(mainPe.Metadata.GetAssemblyFile(h).Name)).ToList();
            Console.WriteLine($"  PEFile(MainHost.dll) detected linked AssemblyFiles: [{string.Join(", ", files)}]");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  PEFile(MainHost.dll) inspection failed: {ex.Message}");
        }
    }

    internal static string FindCscDll()
    {
        var sdkRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet", "sdk");
        var candidates = Directory.GetDirectories(sdkRoot)
            .OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase)
            .Select(d => Path.Combine(d, "Roslyn", "bincore", "csc.dll"))
            .Where(File.Exists)
            .ToList();
        return candidates.FirstOrDefault() ?? throw new FileNotFoundException("Roslyn csc.dll not found under dotnet sdk.");
    }

    internal static string FindNet10RefDir()
    {
        var sharedRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet", "shared", "Microsoft.NETCore.App");
        var dir = Directory.GetDirectories(sharedRoot)
            .Where(d => Path.GetFileName(d).StartsWith("10.", StringComparison.Ordinal))
            .OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase)
            .FirstOrDefault();
        return dir ?? Path.GetDirectoryName(typeof(object).Assembly.Location)!;
    }

    internal static string BuildCoreRefArgs(string refDir)
    {
        var needed = new[]
        {
            "System.Private.CoreLib.dll",
            "System.Runtime.dll",
            "System.Console.dll",
            "System.Collections.dll",
            "System.Linq.dll",
            "System.Threading.Tasks.dll",
            "netstandard.dll"
        };
        return string.Join(" ", needed
            .Select(f => Path.Combine(refDir, f))
            .Where(File.Exists)
            .Select(p => $"-r:\"{p}\""));
    }

    internal static async Task<(int ExitCode, string Output)> RunDotnetCscAsync(string cscDll, string args)
    {
        var psi = new ProcessStartInfo("dotnet", $"\"{cscDll}\" {args}")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true
        };
        using var p = Process.Start(psi)!;
        var stdout = await p.StandardOutput.ReadToEndAsync();
        var stderr = await p.StandardError.ReadToEndAsync();
        await p.WaitForExitAsync();
        return (p.ExitCode, stdout + stderr);
    }
}
