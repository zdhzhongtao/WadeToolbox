using System.Diagnostics;

namespace NetPeek.Tests;

internal sealed class TempWorkspace : IDisposable
{
    public string Root { get; }

    public TempWorkspace(string prefix = "NetPeekTest")
    {
        Root = Path.Combine(Path.GetTempPath(), $"{prefix}_{Guid.NewGuid():N}");
        Directory.CreateDirectory(Root);
    }

    public string PathOf(params string[] segments) => Path.Combine([Root, .. segments]);

    public void Dispose()
    {
        try
        {
            if (Directory.Exists(Root))
                Directory.Delete(Root, recursive: true);
        }
        catch
        {
            // Ignore locked temp files on Windows teardown
        }
    }
}

internal static class TestAssemblyCompiler
{
    private static readonly Lazy<string> CscPath = new(FindCscDll);
    private static readonly Lazy<string> RefDir = new(FindNet10RefDir);
    private static readonly Lazy<string> RefArgs = new(() => BuildCoreRefArgs(RefDir.Value));

    public static async Task<string> CompileLibraryAsync(
        string outputDllPath,
        string csharpSource,
        string? embeddedResourcePath = null,
        string? embeddedResourceName = null,
        string? addModulePath = null,
        bool deterministic = false,
        IReadOnlyList<string>? extraReferences = null)
    {
        var dir = Path.GetDirectoryName(outputDllPath)!;
        Directory.CreateDirectory(dir);
        var srcPath = Path.Combine(dir, Path.GetFileNameWithoutExtension(outputDllPath) + "_" + Guid.NewGuid().ToString("N")[..6] + ".cs");
        await File.WriteAllTextAsync(srcPath, csharpSource);

        var extra = "";
        if (!string.IsNullOrEmpty(embeddedResourcePath) && !string.IsNullOrEmpty(embeddedResourceName))
            extra += $" -resource:\"{embeddedResourcePath}\",{embeddedResourceName}";
        if (!string.IsNullOrEmpty(addModulePath))
            extra += $" -addmodule:\"{addModulePath}\"";
        if (extraReferences is not null)
        {
            foreach (var r in extraReferences)
            {
                if (!string.IsNullOrWhiteSpace(r))
                    extra += $" -r:\"{r}\"";
            }
        }

        var detFlag = deterministic ? "-deterministic+" : "-deterministic-";
        var args = $"-target:library -optimize+ {detFlag}{extra} -out:\"{outputDllPath}\" {RefArgs.Value} \"{srcPath}\"";
        var (code, output) = await RunCscAsync(args);
        if (code != 0)
            throw new InvalidOperationException($"csc library compile failed ({code}):\n{output}");

        return outputDllPath;
    }

    public static async Task<string> CompileNetModuleAsync(string outputModulePath, string csharpSource)
    {
        var dir = Path.GetDirectoryName(outputModulePath)!;
        Directory.CreateDirectory(dir);
        var srcPath = Path.Combine(dir, Path.GetFileNameWithoutExtension(outputModulePath) + ".cs");
        await File.WriteAllTextAsync(srcPath, csharpSource);

        var args = $"-target:module -optimize+ -deterministic- -out:\"{outputModulePath}\" {RefArgs.Value} \"{srcPath}\"";
        var (code, output) = await RunCscAsync(args);
        if (code != 0)
            throw new InvalidOperationException($"csc module compile failed ({code}):\n{output}");

        return outputModulePath;
    }

    public static async Task<string> CompileExeAsync(string outputExePath, string csharpSource)
    {
        var dir = Path.GetDirectoryName(outputExePath)!;
        Directory.CreateDirectory(dir);
        var srcPath = Path.Combine(dir, Path.GetFileNameWithoutExtension(outputExePath) + "_" + Guid.NewGuid().ToString("N")[..6] + ".cs");
        await File.WriteAllTextAsync(srcPath, csharpSource);

        var args = $"-target:exe -optimize+ -deterministic- -out:\"{outputExePath}\" {RefArgs.Value} \"{srcPath}\"";
        var (code, output) = await RunCscAsync(args);
        if (code != 0)
            throw new InvalidOperationException($"csc exe compile failed ({code}):\n{output}");

        return outputExePath;
    }

    private static async Task<(int ExitCode, string Output)> RunCscAsync(string args)
    {
        var psi = new ProcessStartInfo("dotnet", $"\"{CscPath.Value}\" {args}")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true
        };
        psi.Environment["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1";

        using var p = Process.Start(psi)!;
        var stdout = await p.StandardOutput.ReadToEndAsync();
        var stderr = await p.StandardError.ReadToEndAsync();
        await p.WaitForExitAsync();
        return (p.ExitCode, stdout + stderr);
    }

    private static string FindCscDll()
    {
        var sdkRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet", "sdk");
        return Directory.GetDirectories(sdkRoot)
            .OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase)
            .Select(d => Path.Combine(d, "Roslyn", "bincore", "csc.dll"))
            .First(File.Exists);
    }

    private static string FindNet10RefDir()
    {
        var sharedRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet", "shared", "Microsoft.NETCore.App");
        return Directory.GetDirectories(sharedRoot)
            .Where(d => Path.GetFileName(d).StartsWith("10.", StringComparison.Ordinal))
            .OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase)
            .FirstOrDefault() ?? Path.GetDirectoryName(typeof(object).Assembly.Location)!;
    }

    private static string BuildCoreRefArgs(string refDir)
    {
        var needed = new[]
        {
            "System.Private.CoreLib.dll",
            "System.Runtime.dll",
            "System.Console.dll",
            "System.Collections.dll",
            "System.Linq.dll",
            "System.Threading.Tasks.dll",
            "System.ComponentModel.dll",
            "netstandard.dll"
        };
        return string.Join(" ", needed
            .Select(f => Path.Combine(refDir, f))
            .Where(File.Exists)
            .Select(p => $"-r:\"{p}\""));
    }
}
