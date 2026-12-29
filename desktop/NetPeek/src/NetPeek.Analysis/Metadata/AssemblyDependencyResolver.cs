using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Metadata;

/// <summary>
/// 6-tier static assembly dependency resolver (never loads assemblies into CLR).
/// Respects Name + PublicKeyToken + Version identity and logs conflicts/misses without crashing browsing.
/// </summary>
public sealed class AssemblyDependencyResolver : IAssemblyDependencyResolver
{
    private readonly Lazy<IReadOnlyList<string>> _dotnetRuntimeDirs;
    private readonly Lazy<IReadOnlyList<string>> _netFxRefDirs;
    private readonly string _nugetPackagesDir;

    public AssemblyDependencyResolver()
    {
        _nugetPackagesDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".nuget", "packages");
        _dotnetRuntimeDirs = new Lazy<IReadOnlyList<string>>(DiscoverDotnetRuntimeDirs);
        _netFxRefDirs = new Lazy<IReadOnlyList<string>>(DiscoverNetFxRefDirs);
    }

    public IReadOnlyList<DependencyResolutionResult> ResolveAll(
        AssemblyModel assembly,
        IReadOnlyList<string>? additionalSearchPaths = null)
    {
        var results = new List<DependencyResolutionResult>(assembly.AssemblyReferences.Count);
        foreach (var reference in assembly.AssemblyReferences)
        {
            results.Add(Resolve(reference, assembly.FilePath, additionalSearchPaths));
        }
        return results;
    }

    public DependencyResolutionResult Resolve(
        AssemblyReferenceModel reference,
        string requestingAssemblyPath,
        IReadOnlyList<string>? additionalSearchPaths = null)
    {
        var fileNameDll = reference.Name + ".dll";
        var fileNameExe = reference.Name + ".exe";

        // 1. Same directory
        var baseDir = Path.GetDirectoryName(requestingAssemblyPath);
        if (!string.IsNullOrEmpty(baseDir))
        {
            var hit = ProbeDirectory(baseDir, fileNameDll, fileNameExe, reference, "SameDirectory");
            if (hit is not null) return hit;
        }

        // 2. User-configured additional search paths
        if (additionalSearchPaths is not null)
        {
            foreach (var dir in additionalSearchPaths)
            {
                if (string.IsNullOrWhiteSpace(dir) || !Directory.Exists(dir)) continue;
                var hit = ProbeDirectory(dir, fileNameDll, fileNameExe, reference, "UserSearchPath");
                if (hit is not null) return hit;
            }
        }

        // 3. Local NuGet cache
        var nugetHit = ProbeNuGetCache(reference, fileNameDll);
        if (nugetHit is not null) return nugetHit;

        // 4. .NET Runtime / Reference Packs
        foreach (var dir in _dotnetRuntimeDirs.Value)
        {
            var hit = ProbeDirectory(dir, fileNameDll, fileNameExe, reference, "DotNetRuntime");
            if (hit is not null) return hit;
        }

        // 5. .NET Framework Reference Assemblies
        foreach (var dir in _netFxRefDirs.Value)
        {
            var hit = ProbeDirectory(dir, fileNameDll, fileNameExe, reference, "NetFrameworkReference");
            if (hit is not null) return hit;
        }

        return new DependencyResolutionResult(
            reference,
            Resolved: false,
            ResolvedPath: null,
            ResolutionSource: "Unresolved",
            VersionMismatch: false,
            Diagnostic: $"Dependency '{reference.FullName}' not found in local directory, user paths, NuGet cache, or .NET runtime packs.");
    }

    private static DependencyResolutionResult? ProbeDirectory(
        string directory,
        string dllName,
        string exeName,
        AssemblyReferenceModel target,
        string sourceLabel)
    {
        foreach (var candidateName in new[] { dllName, exeName })
        {
            var full = Path.Combine(directory, candidateName);
            if (!File.Exists(full)) continue;

            var identity = TryReadQuickIdentity(full);
            if (identity is null) continue;

            // PublicKeyToken must match when target is strong-named
            if (target.PublicKeyToken != "null" &&
                !string.Equals(identity.Value.PublicKeyToken, target.PublicKeyToken, StringComparison.OrdinalIgnoreCase))
            {
                return new DependencyResolutionResult(
                    target,
                    Resolved: false,
                    ResolvedPath: full,
                    ResolutionSource: sourceLabel,
                    VersionMismatch: true,
                    Diagnostic: $"PublicKeyToken mismatch at '{full}': expected {target.PublicKeyToken}, found {identity.Value.PublicKeyToken}.");
            }

            bool versionMismatch = !string.Equals(identity.Value.Version, target.Version, StringComparison.Ordinal);
            string? diag = versionMismatch
                ? $"Resolved with version difference: requested {target.Version}, found {identity.Value.Version}."
                : null;

            return new DependencyResolutionResult(target, Resolved: true, full, sourceLabel, versionMismatch, diag);
        }
        return null;
    }

    private DependencyResolutionResult? ProbeNuGetCache(AssemblyReferenceModel target, string dllName)
    {
        if (!Directory.Exists(_nugetPackagesDir)) return null;
        var pkgDir = Path.Combine(_nugetPackagesDir, target.Name.ToLowerInvariant());
        if (!Directory.Exists(pkgDir)) return null;

        try
        {
            var versionDirs = Directory.GetDirectories(pkgDir)
                .OrderByDescending(d => Path.GetFileName(d), StringComparer.OrdinalIgnoreCase);

            foreach (var vDir in versionDirs)
            {
                var libDir = Path.Combine(vDir, "lib");
                if (!Directory.Exists(libDir)) continue;
                var match = Directory.EnumerateFiles(libDir, dllName, SearchOption.AllDirectories).FirstOrDefault();
                if (match is null) continue;
                var hit = ProbeDirectory(Path.GetDirectoryName(match)!, dllName, "", target, "NuGetCache");
                if (hit is not null && hit.Resolved) return hit;
            }
        }
        catch
        {
            // Ignore unreadable cache dirs
        }
        return null;
    }

    private static (string Name, string Version, string PublicKeyToken)? TryReadQuickIdentity(string path)
    {
        try
        {
            using var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            using var pe = new PEReader(fs, PEStreamOptions.Default);
            if (!pe.HasMetadata) return null;
            var mr = pe.GetMetadataReader();
            if (!mr.IsAssembly) return null;
            var ad = mr.GetAssemblyDefinition();
            var pk = ad.PublicKey.IsNil ? Array.Empty<byte>() : mr.GetBlobBytes(ad.PublicKey);
            return (
                mr.GetString(ad.Name),
                ad.Version.ToString(),
                MetadataNameHelper.ComputePublicKeyToken(pk, isFullPublicKey: true));
        }
        catch
        {
            return null;
        }
    }

    private static IReadOnlyList<string> DiscoverDotnetRuntimeDirs()
    {
        var dirs = new List<string>();
        var dotnetRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "dotnet");
        foreach (var sub in new[]
        {
            Path.Combine(dotnetRoot, "shared", "Microsoft.NETCore.App"),
            Path.Combine(dotnetRoot, "shared", "Microsoft.WindowsDesktop.App"),
            Path.Combine(dotnetRoot, "shared", "Microsoft.AspNetCore.App")
        })
        {
            if (!Directory.Exists(sub)) continue;
            dirs.AddRange(Directory.GetDirectories(sub).OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase));
        }
        return dirs;
    }

    private static IReadOnlyList<string> DiscoverNetFxRefDirs()
    {
        var dirs = new List<string>();
        var refRoot = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            "Reference Assemblies", "Microsoft", "Framework", ".NETFramework");
        if (Directory.Exists(refRoot))
        {
            dirs.AddRange(Directory.GetDirectories(refRoot).OrderByDescending(d => d, StringComparer.OrdinalIgnoreCase));
        }
        var winFx = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "Microsoft.NET", "Framework64", "v4.0.30319");
        if (Directory.Exists(winFx)) dirs.Add(winFx);
        return dirs;
    }
}
