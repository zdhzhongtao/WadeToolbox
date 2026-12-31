using System.Diagnostics;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Security.Cryptography;
using System.Text;
using ICSharpCode.Decompiler;
using ICSharpCode.Decompiler.CSharp;
using ICSharpCode.Decompiler.CSharp.OutputVisitor;
using ICSharpCode.Decompiler.CSharp.Syntax;
using ICSharpCode.Decompiler.Disassembler;
using ICSharpCode.Decompiler.Metadata;
using ICSharpCode.Decompiler.TypeSystem;
using Microsoft.Extensions.Logging;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;
using CoreSymbolKind = NetPeek.Core.Models.SymbolKind;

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
    private const int MaxCachedPeBytesEntries = 6;

    private readonly ILogger<IcsDecompilerService>? _logger;
    private readonly SemaphoreSlim _decompileGate = new(2, 2);
    private readonly object _cacheLock = new();
    private readonly Dictionary<string, LinkedListNode<CacheEntry>> _cacheMap = new(StringComparer.Ordinal);
    private readonly LinkedList<CacheEntry> _lruList = new();
    private readonly object _peBytesLock = new();
    private readonly Dictionary<string, LinkedListNode<PeBytesEntry>> _peBytesMap = new(StringComparer.Ordinal);
    private readonly LinkedList<PeBytesEntry> _peBytesLru = new();
    private long _currentCacheBytes;

    private sealed record CacheEntry(string Key, string Code, IReadOnlyList<SymbolReferenceSpan> SymbolSpans, long ByteCost);
    private sealed record PeBytesEntry(string Key, byte[] Bytes);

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
        lock (_peBytesLock)
        {
            _peBytesMap.Clear();
            _peBytesLru.Clear();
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
        string fileHash;
        try
        {
            fileHash = await ComputeFileSha256Async(moduleFilePath, ct).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            sw.Stop();
            _logger?.LogWarning(ex, "Failed to hash file {File} before decompilation", moduleFilePath);
            return new DecompileResult(false, language, $"// Unable to read file: {moduleFilePath}\n// Reason: {ex.Message}", ex.Message, false, sw.Elapsed, AnalysisConfidence.Unknown);
        }

        var peKey = $"{fileHash}|{fi.Length}";
        var cacheKey = $"{fileHash}|{VersionInfo.EngineVersion}|0x{metadataToken:X8}|{language}|{options.ComputeOptionsHash()}";

        if (TryGetCache(cacheKey, out var cachedCode, out var cachedSpans))
        {
            sw.Stop();
            return new DecompileResult(true, language, cachedCode, null, FromCache: true, sw.Elapsed, AnalysisConfidence.Exact)
            {
                SymbolSpans = cachedSpans
            };
        }

        // Large assemblies (> 15 MB) acquire both permits to prevent simultaneous LOH spikes
        int permits = fi.Length >= LargeAssemblyThresholdBytes ? 2 : 1;
        await AcquirePermitsAsync(permits, ct).ConfigureAwait(false);
        try
        {
            var peBytes = fi.Length <= LargeAssemblyThresholdBytes ? GetOrReadPeBytes(peKey, moduleFilePath) : null;
            var (code, spans) = await Task.Run(() =>
            {
                ct.ThrowIfCancellationRequested();
                return language == DecompileLanguage.CSharp
                    ? DecompileCSharpCore(moduleFilePath, peBytes, metadataToken, isType, isHeader, options, ct)
                    : (DisassembleILCore(moduleFilePath, peBytes, metadataToken, isType, isHeader, ct), (IReadOnlyList<SymbolReferenceSpan>)Array.Empty<SymbolReferenceSpan>());
            }, ct).ConfigureAwait(false);

            PutCache(cacheKey, code, spans);
            sw.Stop();
            return new DecompileResult(true, language, code, null, FromCache: false, sw.Elapsed, AnalysisConfidence.Exact)
            {
                SymbolSpans = spans
            };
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

    private static PEFile OpenPeFile(string moduleFilePath, byte[]? cachedBytes)
    {
        if (cachedBytes is not null)
        {
            var ms = new MemoryStream(cachedBytes, writable: false);
            return new PEFile(moduleFilePath, ms);
        }
        return new PEFile(moduleFilePath);
    }

    private byte[] GetOrReadPeBytes(string key, string moduleFilePath)
    {
        lock (_peBytesLock)
        {
            if (_peBytesMap.TryGetValue(key, out var existing))
            {
                _peBytesLru.Remove(existing);
                _peBytesLru.AddFirst(existing);
                return existing.Value.Bytes;
            }
        }

        var bytes = File.ReadAllBytes(moduleFilePath);
        lock (_peBytesLock)
        {
            if (_peBytesMap.TryGetValue(key, out var existing))
            {
                _peBytesLru.Remove(existing);
                _peBytesLru.AddFirst(existing);
                return existing.Value.Bytes;
            }

            while (_peBytesLru.Count >= MaxCachedPeBytesEntries && _peBytesLru.Last is not null)
            {
                var tail = _peBytesLru.Last;
                _peBytesLru.RemoveLast();
                _peBytesMap.Remove(tail.Value.Key);
            }

            var node = new LinkedListNode<PeBytesEntry>(new PeBytesEntry(key, bytes));
            _peBytesLru.AddFirst(node);
            _peBytesMap[key] = node;
        }
        return bytes;
    }

    private static async Task<string> ComputeFileSha256Async(string filePath, CancellationToken ct)
    {
        await using var fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, 81920, useAsync: true);
        var bytes = await SHA256.HashDataAsync(fs, ct).ConfigureAwait(false);
        return Convert.ToHexString(bytes);
    }

    private static (string Code, IReadOnlyList<SymbolReferenceSpan> Spans) DecompileCSharpCore(
        string moduleFilePath,
        byte[]? cachedBytes,
        int metadataToken,
        bool isType,
        bool isHeader,
        DecompilerOptions options,
        CancellationToken ct)
    {
        var settings = BuildSettings(options);
        using var peFile = OpenPeFile(moduleFilePath, cachedBytes);
        var resolver = BuildResolver(moduleFilePath, options.AdditionalSearchPaths);
        var decompiler = new CSharpDecompiler(peFile, resolver, settings)
        {
            CancellationToken = ct
        };

        SyntaxTree tree;
        if (isHeader)
        {
            tree = decompiler.DecompileModuleAndAssemblyAttributes();
        }
        else
        {
            var entityHandle = MetadataTokens.EntityHandle(metadataToken);
            if (entityHandle.IsNil)
                throw new ArgumentException($"Invalid metadata token 0x{metadataToken:X8}.");
            tree = decompiler.Decompile(entityHandle);
        }

        if (!options.DecompileAttributes)
        {
            foreach (var attrSection in tree.Descendants.OfType<AttributeSection>().ToList())
                attrSection.Remove();
        }

        var output = new SymbolCapturingTextOutput(settings.CSharpFormattingOptions.IndentationString);
        var tokenWriter = new SymbolCapturingTokenWriter(output, settings, decompiler.TypeSystem);
        var visitor = new CSharpOutputVisitor(tokenWriter, settings.CSharpFormattingOptions);
        tree.AcceptVisitor(visitor);

        return (output.ToString(), output.Spans);
    }

    private sealed class SymbolCapturingTokenWriter : TextTokenWriter
    {
        public SymbolCapturingTokenWriter(
            SymbolCapturingTextOutput output,
            DecompilerSettings settings,
            IDecompilerTypeSystem typeSystem)
            : base(output, settings, typeSystem)
        {
        }
    }

    private sealed class SymbolCapturingTextOutput : ITextOutput
    {
        private readonly StringBuilder _sb = new();
        private readonly List<SymbolReferenceSpan> _spans = new();
        private int _indent;
        private bool _needsIndent;

        public string IndentationString { get; set; }
        public IReadOnlyList<SymbolReferenceSpan> Spans => _spans;

        public SymbolCapturingTextOutput(string indentationString)
        {
            IndentationString = string.IsNullOrEmpty(indentationString) ? "\t" : indentationString;
        }

        public void Indent() => _indent++;

        public void Unindent()
        {
            if (_indent > 0) _indent--;
        }

        public void Write(char ch)
        {
            WriteIndent();
            _sb.Append(ch);
        }

        public void Write(string text)
        {
            if (string.IsNullOrEmpty(text)) return;
            WriteIndent();
            _sb.Append(text);
        }

        public void WriteLine()
        {
            _sb.AppendLine();
            _needsIndent = true;
        }

        public void WriteReference(OpCodeInfo opCode, bool omitSuffix = false)
        {
            if (omitSuffix)
            {
                int dot = opCode.Name.LastIndexOf('.');
                Write(dot > 0 ? opCode.Name.Remove(dot + 1) : opCode.Name);
            }
            else
            {
                Write(opCode.Name);
            }
        }

        public void WriteReference(MetadataFile metadata, Handle handle, string text, string protocol = "decompile", bool isDefinition = false)
        {
            if (string.IsNullOrEmpty(text)) return;
            WriteIndent();
            int startOffset = _sb.Length;
            _sb.Append(text);

            if (isDefinition) return;

            var kind = MapHandleKind(handle.Kind);
            if (kind is null) return;

            var entityHandle = (EntityHandle)handle;
            if (entityHandle.IsNil) return;

            int token = MetadataTokens.GetToken(entityHandle);
            if (token == 0) return;

            var asmName = ResolveMetadataAssemblyName(metadata);
            var fullName = ResolveMetadataFullName(metadata, entityHandle);
            if (string.IsNullOrEmpty(asmName) || string.IsNullOrEmpty(fullName)) return;

            AddSpan(new SymbolReferenceSpan(
                startOffset,
                text.Length,
                asmName,
                string.IsNullOrWhiteSpace(metadata.FileName) ? null : metadata.FileName,
                token,
                fullName,
                kind.Value));
        }

        public void WriteReference(IType type, string text, bool isDefinition = false)
        {
            if (string.IsNullOrEmpty(text)) return;
            WriteIndent();
            int startOffset = _sb.Length;
            _sb.Append(text);

            if (isDefinition) return;

            var typeDef = type.GetDefinition();
            if (typeDef is null || typeDef.MetadataToken.IsNil) return;

            int token = MetadataTokens.GetToken(typeDef.MetadataToken);
            if (token == 0) return;

            var module = typeDef.ParentModule;
            var asmName = module?.AssemblyName;
            if (string.IsNullOrEmpty(asmName)) return;

            var modPath = module?.MetadataFile?.FileName;
            AddSpan(new SymbolReferenceSpan(
                startOffset,
                text.Length,
                asmName,
                string.IsNullOrWhiteSpace(modPath) ? null : modPath,
                token,
                typeDef.FullName,
                CoreSymbolKind.Type));
        }

        public void WriteReference(IMember member, string text, bool isDefinition = false)
        {
            if (string.IsNullOrEmpty(text)) return;
            WriteIndent();
            int startOffset = _sb.Length;
            _sb.Append(text);

            if (isDefinition) return;

            var def = member.MemberDefinition;
            if (def.MetadataToken.IsNil) return;

            var kind = MapHandleKind(def.MetadataToken.Kind);
            if (kind is null || kind == CoreSymbolKind.Type)
            {
                kind = def switch
                {
                    IProperty => CoreSymbolKind.Property,
                    IField => CoreSymbolKind.Field,
                    IEvent => CoreSymbolKind.Event,
                    IMethod => CoreSymbolKind.Method,
                    _ => null
                };
            }
            if (kind is null) return;

            int token = MetadataTokens.GetToken(def.MetadataToken);
            if (token == 0) return;

            var module = def.ParentModule;
            var asmName = module?.AssemblyName;
            if (string.IsNullOrEmpty(asmName)) return;

            var modPath = module?.MetadataFile?.FileName;
            AddSpan(new SymbolReferenceSpan(
                startOffset,
                text.Length,
                asmName,
                string.IsNullOrWhiteSpace(modPath) ? null : modPath,
                token,
                def.FullName,
                kind.Value));
        }

        public void WriteLocalReference(string text, object reference, bool isDefinition = false) => Write(text);

        public void MarkFoldStart(string collapsedText = "...", bool defaultCollapsed = false, bool isDefinition = false) { }

        public void MarkFoldEnd() { }

        public override string ToString() => _sb.ToString();

        private void WriteIndent()
        {
            if (!_needsIndent) return;
            _needsIndent = false;
            for (int i = 0; i < _indent; i++)
                _sb.Append(IndentationString);
        }

        private void AddSpan(SymbolReferenceSpan span)
        {
            if (span.Length <= 0 || span.TargetMetadataToken == 0) return;
            if (_spans.Count > 0 && span.StartOffset < _spans[^1].EndOffset) return;
            _spans.Add(span);
        }

        private static CoreSymbolKind? MapHandleKind(HandleKind kind) => kind switch
        {
            HandleKind.TypeDefinition => CoreSymbolKind.Type,
            HandleKind.MethodDefinition => CoreSymbolKind.Method,
            HandleKind.PropertyDefinition => CoreSymbolKind.Property,
            HandleKind.FieldDefinition => CoreSymbolKind.Field,
            HandleKind.EventDefinition => CoreSymbolKind.Event,
            _ => null
        };

        private static string ResolveMetadataAssemblyName(MetadataFile metadata)
        {
            try
            {
                if (metadata.Metadata.IsAssembly)
                    return metadata.Metadata.GetString(metadata.Metadata.GetAssemblyDefinition().Name);
            }
            catch
            {
                // Fallback to file name below
            }
            return string.IsNullOrWhiteSpace(metadata.FileName) ? "" : Path.GetFileNameWithoutExtension(metadata.FileName);
        }

        private static string ResolveMetadataFullName(MetadataFile metadata, EntityHandle handle)
        {
            var mr = metadata.Metadata;
            try
            {
                return handle.Kind switch
                {
                    HandleKind.TypeDefinition => GetTypeFullName(mr, (TypeDefinitionHandle)handle),
                    HandleKind.MethodDefinition => GetMethodFullName(mr, (MethodDefinitionHandle)handle),
                    HandleKind.FieldDefinition => GetFieldFullName(mr, (FieldDefinitionHandle)handle),
                    HandleKind.PropertyDefinition => GetPropertyFullName(mr, (PropertyDefinitionHandle)handle),
                    HandleKind.EventDefinition => GetEventFullName(mr, (EventDefinitionHandle)handle),
                    _ => ""
                };
            }
            catch
            {
                return "";
            }
        }

        private static string GetTypeFullName(MetadataReader mr, TypeDefinitionHandle h)
        {
            var td = mr.GetTypeDefinition(h);
            var name = mr.GetString(td.Name);
            var decl = td.GetDeclaringType();
            if (!decl.IsNil)
                return $"{GetTypeFullName(mr, decl)}+{name}";
            var ns = mr.GetString(td.Namespace);
            return string.IsNullOrEmpty(ns) ? name : $"{ns}.{name}";
        }

        private static string GetMethodFullName(MetadataReader mr, MethodDefinitionHandle h)
        {
            var md = mr.GetMethodDefinition(h);
            return $"{GetTypeFullName(mr, md.GetDeclaringType())}.{mr.GetString(md.Name)}";
        }

        private static string GetFieldFullName(MetadataReader mr, FieldDefinitionHandle h)
        {
            var fd = mr.GetFieldDefinition(h);
            return $"{GetTypeFullName(mr, fd.GetDeclaringType())}.{mr.GetString(fd.Name)}";
        }

        private static string GetPropertyFullName(MetadataReader mr, PropertyDefinitionHandle h)
        {
            var pd = mr.GetPropertyDefinition(h);
            return $"{GetTypeFullName(mr, pd.GetDeclaringType())}.{mr.GetString(pd.Name)}";
        }

        private static string GetEventFullName(MetadataReader mr, EventDefinitionHandle h)
        {
            var ed = mr.GetEventDefinition(h);
            return $"{GetTypeFullName(mr, ed.GetDeclaringType())}.{mr.GetString(ed.Name)}";
        }
    }

    private static string DisassembleILCore(
        string moduleFilePath,
        byte[]? cachedBytes,
        int metadataToken,
        bool isType,
        bool isHeader,
        CancellationToken ct)
    {
        using var peFile = OpenPeFile(moduleFilePath, cachedBytes);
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
        var settings = new DecompilerSettings(LanguageVersion.Latest)
        {
            ThrowOnAssemblyResolveErrors = false,
            UsingDeclarations = opts.ShowNamespaces,
            RemoveDeadCode = false,
            ShowXmlDocumentation = true,
            DecompileMemberBodies = true,
            AlwaysShowEnumMemberValues = true,
            UseDebugSymbols = false
        };

        if (opts.ShowCompilerGenerated)
        {
            // Disable syntactic sugar transforms that hide compiler-generated state machines,
            // closures, backing fields, and helper types in CSharpDecompiler.MemberIsHidden.
            settings.AsyncAwait = false;
            settings.AsyncEnumerator = false;
            settings.YieldReturn = false;
            settings.AnonymousMethods = false;
            settings.AnonymousTypes = false;
            settings.UseLambdaSyntax = false;
            settings.AutomaticProperties = false;
            settings.GetterOnlyAutomaticProperties = false;
            settings.AutomaticEvents = false;
            settings.ArrayInitializers = false;
            settings.LocalFunctions = false;
            settings.FixedBuffers = false;
            settings.RecordClasses = false;
            settings.RecordStructs = false;
            settings.UsePrimaryConstructorSyntaxForNonRecordTypes = false;
        }
        else
        {
            settings.AsyncAwait = opts.DecompileAsyncAwait;
            settings.AsyncEnumerator = opts.DecompileAsyncAwait;
            settings.AnonymousMethods = opts.DecompileLambdas;
            settings.AnonymousTypes = opts.DecompileLambdas;
            settings.UseLambdaSyntax = opts.DecompileLambdas;
            settings.AutomaticProperties = opts.DecompilePropertiesAndEvents;
            settings.GetterOnlyAutomaticProperties = opts.DecompilePropertiesAndEvents;
            settings.AutomaticEvents = opts.DecompilePropertiesAndEvents;
        }

        return settings;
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

    private bool TryGetCache(string key, out string code, out IReadOnlyList<SymbolReferenceSpan> symbolSpans)
    {
        lock (_cacheLock)
        {
            if (_cacheMap.TryGetValue(key, out var node))
            {
                _lruList.Remove(node);
                _lruList.AddFirst(node);
                code = node.Value.Code;
                symbolSpans = node.Value.SymbolSpans;
                return true;
            }
        }
        code = string.Empty;
        symbolSpans = Array.Empty<SymbolReferenceSpan>();
        return false;
    }

    private void PutCache(string key, string code, IReadOnlyList<SymbolReferenceSpan> symbolSpans)
    {
        long cost = (long)code.Length * 2 + 128 + EstimateSpansByteCost(symbolSpans);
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

            var node = new LinkedListNode<CacheEntry>(new CacheEntry(key, code, symbolSpans, cost));
            _lruList.AddFirst(node);
            _cacheMap[key] = node;
            _currentCacheBytes += cost;
        }
    }

    private static long EstimateSpansByteCost(IReadOnlyList<SymbolReferenceSpan> spans)
    {
        long total = 0;
        for (int i = 0; i < spans.Count; i++)
        {
            var s = spans[i];
            total += 64L + ((long)s.TargetAssemblyName.Length + (s.TargetModulePath?.Length ?? 0) + s.FullName.Length) * 2;
        }
        return total;
    }
}
