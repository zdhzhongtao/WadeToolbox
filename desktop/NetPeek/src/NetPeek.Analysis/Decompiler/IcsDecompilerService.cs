using System.Diagnostics;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using ICSharpCode.Decompiler;
using ICSharpCode.Decompiler.CSharp;
using ICSharpCode.Decompiler.Disassembler;
using ICSharpCode.Decompiler.Metadata;
using Microsoft.Extensions.Logging;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Decompiler;

/// <summary>
/// On-demand C# and IL decompiler built on ICSharpCode.Decompiler.
/// Supports standalone .netmodule decompilation via per-module PEFile,
/// byte-accounted LRU memory cache (128MB cap), bounded concurrency for large assemblies,
/// and per-member fault isolation.
/// </summary>
public sealed class IcsDecompilerService : IDecompilerService
{
    private const long MaxCacheBytes = 128L * 1024 * 1024;
    private const long LargeAssemblyThresholdBytes = 15L * 1024 * 1024;

    private readonly ILogger<IcsDecompilerService>? _logger;
    private readonly SemaphoreSlim _decompileGate = new(2, 2);
    private readonly object _cacheLock = new();
    private readonly Dictionary<string, LinkedListNode<CacheEntry>> _cacheMap = new(StringComparer.Ordinal);
    private readonly LinkedList<CacheEntry> _lruList = new();
    private long _currentCacheBytes;

    private sealed record CacheEntry(string Key, string Code, long ByteCost);

    public IcsDecompilerService(ILogger<IcsDecompilerService>? logger = null)
    {
        _logger = logger;
    }

    public Task<DecompileResult> DecompileAssemblyHeaderAsync(
        string moduleFilePath,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default)
        => ExecuteDecompileAsync(moduleFilePath, metadataToken: 0, isType: false, isHeader: true, language, options ?? new(), cancellationToken);

    public Task<DecompileResult> DecompileTypeAsync(
        string moduleFilePath,
        int typeMetadataToken,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default)
        => ExecuteDecompileAsync(moduleFilePath, typeMetadataToken, isType: true, isHeader: false, language, options ?? new(), cancellationToken);

    public Task<DecompileResult> DecompileMemberAsync(
        string moduleFilePath,
        int memberMetadataToken,
        DecompileLanguage language,
        DecompilerOptions? options = null,
        CancellationToken cancellationToken = default)
        => ExecuteDecompileAsync(moduleFilePath, memberMetadataToken, isType: false, isHeader: false, language, options ?? new(), cancellationToken);

    public void ClearMemoryCache()
    {
        lock (_cacheLock)
        {
            _cacheMap.Clear();
            _lruList.Clear();
            _currentCacheBytes = 0;
        }
    }

    private async Task<DecompileResult> ExecuteDecompileAsync(
        string moduleFilePath,
        int metadataToken,
        bool isType,
        bool isHeader,
        DecompileLanguage language,
        DecompilerOptions options,
        CancellationToken ct)
    {
        var sw = Stopwatch.StartNew();
        if (!File.Exists(moduleFilePath))
            return new DecompileResult(false, language, $"// File not found: {moduleFilePath}", "File not found.", false, sw.Elapsed, AnalysisConfidence.Unknown);

        var fi = new FileInfo(moduleFilePath);
        var cacheKey = $"{moduleFilePath}|{fi.Length}|{fi.LastWriteTimeUtc.Ticks}|0x{metadataToken:X8}|{language}|{options.ComputeOptionsHash()}";

        if (TryGetCache(cacheKey, out var cachedCode))
        {
            sw.Stop();
            return new DecompileResult(true, language, cachedCode, null, FromCache: true, sw.Elapsed, AnalysisConfidence.Exact);
        }

        // Large assemblies (> 15 MB) acquire both permits to prevent simultaneous LOH spikes
        int permits = fi.Length >= LargeAssemblyThresholdBytes ? 2 : 1;
        await AcquirePermitsAsync(permits, ct).ConfigureAwait(false);
        try
        {
            var code = await Task.Run(() =>
            {
                ct.ThrowIfCancellationRequested();
                return language == DecompileLanguage.CSharp
                    ? DecompileCSharpCore(moduleFilePath, metadataToken, isType, isHeader, options, ct)
                    : DisassembleILCore(moduleFilePath, metadataToken, isType, isHeader, ct);
            }, ct).ConfigureAwait(false);

            PutCache(cacheKey, code);
            sw.Stop();
            return new DecompileResult(true, language, code, null, FromCache: false, sw.Elapsed, AnalysisConfidence.Exact);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            sw.Stop();
            _logger?.LogWarning(ex, "Decompilation failed for {File} token 0x{Token:X8}", moduleFilePath, metadataToken);
            var fallback = $"// NetPeek Decompiler Error ({language})\n// Module: {Path.GetFileName(moduleFilePath)}\n// Token:  0x{metadataToken:X8}\n// Reason: {ex.GetType().Name}: {ex.Message}\n// Tip: Switch to IL view to inspect raw instructions.";
            return new DecompileResult(false, language, fallback, ex.Message, false, sw.Elapsed, AnalysisConfidence.Unknown);
        }
        finally
        {
            _decompileGate.Release(permits);
        }
    }

    private static string DecompileCSharpCore(
        string moduleFilePath,
        int metadataToken,
        bool isType,
        bool isHeader,
        DecompilerOptions options,
        CancellationToken ct)
    {
        var settings = BuildSettings(options);
        using var peFile = new PEFile(moduleFilePath);
        var resolver = BuildResolver(moduleFilePath, options.AdditionalSearchPaths);
        var decompiler = new CSharpDecompiler(peFile, resolver, settings)
        {
            CancellationToken = ct
        };

        if (isHeader)
        {
            return decompiler.DecompileModuleAndAssemblyAttributesToString();
        }

        var handle = MetadataTokens.EntityHandle(metadataToken);
        if (handle.IsNil)
            throw new ArgumentException($"Invalid metadata token 0x{metadataToken:X8}.");

        if (isType && handle.Kind == HandleKind.TypeDefinition)
            return decompiler.DecompileAsString(handle);

        return decompiler.DecompileAsString(handle);
    }

    private static string DisassembleILCore(
        string moduleFilePath,
        int metadataToken,
        bool isType,
        bool isHeader,
        CancellationToken ct)
    {
        using var peFile = new PEFile(moduleFilePath);
        var output = new PlainTextOutput();
        var disassembler = new ReflectionDisassembler(output, ct)
        {
            DetectControlStructure = false,
            ShowSequencePoints = false
        };

        if (isHeader)
        {
            disassembler.WriteAssemblyHeader(peFile);
            disassembler.WriteAssemblyReferences(peFile.Metadata);
            disassembler.WriteModuleHeader(peFile);
            return output.ToString();
        }

        var handle = MetadataTokens.EntityHandle(metadataToken);
        switch (handle.Kind)
        {
            case HandleKind.TypeDefinition:
                disassembler.DisassembleType(peFile, (TypeDefinitionHandle)handle);
                break;
            case HandleKind.MethodDefinition:
                disassembler.DisassembleMethod(peFile, (MethodDefinitionHandle)handle);
                break;
            case HandleKind.FieldDefinition:
                disassembler.DisassembleField(peFile, (FieldDefinitionHandle)handle);
                break;
            case HandleKind.PropertyDefinition:
                disassembler.DisassembleProperty(peFile, (PropertyDefinitionHandle)handle);
                break;
            case HandleKind.EventDefinition:
                disassembler.DisassembleEvent(peFile, (EventDefinitionHandle)handle);
                break;
            default:
                disassembler.WriteModuleHeader(peFile);
                break;
        }
        return output.ToString();
    }

    private static DecompilerSettings BuildSettings(DecompilerOptions opts)
    {
        return new DecompilerSettings(LanguageVersion.Latest)
        {
            ThrowOnAssemblyResolveErrors = false,
            UsingDeclarations = opts.ShowNamespaces,
            RemoveDeadCode = false,
            ShowXmlDocumentation = true,
            AsyncAwait = opts.DecompileAsyncAwait,
            AnonymousMethods = opts.DecompileLambdas,
            AnonymousTypes = opts.DecompileLambdas,
            AutomaticProperties = opts.DecompilePropertiesAndEvents,
            AutomaticEvents = opts.DecompilePropertiesAndEvents,
            DecompileMemberBodies = true,
            AlwaysShowEnumMemberValues = true,
            UseDebugSymbols = false
        };
    }

    private static UniversalAssemblyResolver BuildResolver(string moduleFilePath, IReadOnlyList<string> extraPaths)
    {
        var resolver = new UniversalAssemblyResolver(moduleFilePath, throwOnError: false, targetFramework: null);
        foreach (var dir in extraPaths)
        {
            if (!string.IsNullOrWhiteSpace(dir) && Directory.Exists(dir))
                resolver.AddSearchDirectory(dir);
        }
        return resolver;
    }

    private async Task AcquirePermitsAsync(int count, CancellationToken ct)
    {
        int acquired = 0;
        try
        {
            for (int i = 0; i < count; i++)
            {
                await _decompileGate.WaitAsync(ct).ConfigureAwait(false);
                acquired++;
            }
        }
        catch
        {
            if (acquired > 0) _decompileGate.Release(acquired);
            throw;
        }
    }

    private bool TryGetCache(string key, out string code)
    {
        lock (_cacheLock)
        {
            if (_cacheMap.TryGetValue(key, out var node))
            {
                _lruList.Remove(node);
                _lruList.AddFirst(node);
                code = node.Value.Code;
                return true;
            }
        }
        code = string.Empty;
        return false;
    }

    private void PutCache(string key, string code)
    {
        long cost = (long)code.Length * 2 + 128;
        if (cost > MaxCacheBytes / 2) return;

        lock (_cacheLock)
        {
            if (_cacheMap.TryGetValue(key, out var existing))
            {
                _currentCacheBytes -= existing.Value.ByteCost;
                _lruList.Remove(existing);
                _cacheMap.Remove(key);
            }

            while (_currentCacheBytes + cost > MaxCacheBytes && _lruList.Last is not null)
            {
                var tail = _lruList.Last;
                _lruList.RemoveLast();
                _cacheMap.Remove(tail.Value.Key);
                _currentCacheBytes -= tail.Value.ByteCost;
            }

            var node = new LinkedListNode<CacheEntry>(new CacheEntry(key, code, cost));
            _lruList.AddFirst(node);
            _cacheMap[key] = node;
            _currentCacheBytes += cost;
        }
    }
}
