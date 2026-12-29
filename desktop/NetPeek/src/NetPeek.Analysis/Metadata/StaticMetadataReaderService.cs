using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Extensions.Logging;
using NetPeek.Analysis.IL;
using NetPeek.Core;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Metadata;

/// <summary>
/// Strictly static PE/Metadata reader based on System.Reflection.Metadata.
/// Never calls Assembly.Load, never executes static constructors, never instantiates target types.
/// Enforces start/end file snapshot integrity verification and multi-module (.netmodule) discovery.
/// </summary>
public sealed class StaticMetadataReaderService : IMetadataReaderService
{
    private readonly ILogger<StaticMetadataReaderService>? _logger;

    public StaticMetadataReaderService(ILogger<StaticMetadataReaderService>? logger = null)
    {
        _logger = logger;
    }

    public Task<AssemblyModel> ReadAssemblyAsync(
        string filePath,
        AssemblyReadOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        options ??= new AssemblyReadOptions();
        return Task.Run(() => ReadAssemblyCore(filePath, options, cancellationToken), cancellationToken);
    }

    private AssemblyModel ReadAssemblyCore(string filePath, AssemblyReadOptions options, CancellationToken ct)
    {
        ct.ThrowIfCancellationRequested();
        var fullPath = Path.GetFullPath(filePath);
        var fileName = Path.GetFileName(fullPath);

        if (!File.Exists(fullPath))
            return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.Failed, "File does not exist.");

        // Attempt up to 2 reads if file changes during analysis (TOCTOU integrity check per ClaudePlan2.md)
        for (int attempt = 0; attempt < 2; attempt++)
        {
            ct.ThrowIfCancellationRequested();
            var startTime = DateTimeOffset.UtcNow;
            var fiBefore = new FileInfo(fullPath);
            long sizeBefore = fiBefore.Length;
            DateTime mtimeBefore = fiBefore.LastWriteTimeUtc;

            try
            {
                using var fs = new FileStream(fullPath, FileMode.Open, FileAccess.Read, FileShare.Read);
                string fileHash = Convert.ToHexString(SHA256.HashData(fs));
                fs.Position = 0;

                if (sizeBefore < 64)
                    return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.CorruptedPE, "File is too small to be a valid PE image.", fileHash, sizeBefore);

                // Validate MZ DOS signature before passing to PEReader so garbage files are classified as CorruptedPE, not Native
                Span<byte> dosSig = stackalloc byte[2];
                if (fs.Read(dosSig) < 2 || dosSig[0] != (byte)'M' || dosSig[1] != (byte)'Z')
                    return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.CorruptedPE, "Invalid PE image: missing MZ DOS header signature.", fileHash, sizeBefore);
                fs.Position = 0;

                using var pe = new PEReader(fs, PEStreamOptions.Default);
                // Force PE header validation (throws BadImageFormatException on corrupt PE headers)
                if (pe.PEHeaders.PEHeader is null)
                    return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.CorruptedPE, "Invalid PE image: missing PE optional header.", fileHash, sizeBefore);

                if (!pe.HasMetadata)
                {
                    return CreateErrorAssembly(
                        fullPath, fileName,
                        AssemblyLoadStatus.NativeOrNonManaged,
                        "Non-managed native PE binary (no CLR metadata header). Excluded from .NET decompilation.",
                        fileHash, sizeBefore);
                }

                var mr = pe.GetMetadataReader();
                var modDef = mr.GetModuleDefinition();
                var mainMvid = mr.GetGuid(modDef.Mvid);
                var mainModName = mr.GetString(modDef.Name);

                string asmName;
                string asmVersion = "0.0.0.0";
                string asmCulture = "neutral";
                string publicKeyToken = "null";
                string fullName;
                string? targetFramework = null;
                IReadOnlyList<CustomAttributeModel> asmAttrs = Array.Empty<CustomAttributeModel>();

                if (mr.IsAssembly)
                {
                    var ad = mr.GetAssemblyDefinition();
                    asmName = mr.GetString(ad.Name);
                    asmVersion = ad.Version.ToString();
                    var cult = mr.GetString(ad.Culture);
                    asmCulture = string.IsNullOrEmpty(cult) ? "neutral" : cult;
                    var pkBytes = ad.PublicKey.IsNil ? Array.Empty<byte>() : mr.GetBlobBytes(ad.PublicKey);
                    publicKeyToken = MetadataNameHelper.ComputePublicKeyToken(pkBytes, isFullPublicKey: true);
                    fullName = $"{asmName}, Version={asmVersion}, Culture={asmCulture}, PublicKeyToken={publicKeyToken}";
                    asmAttrs = MetadataNameHelper.ReadCustomAttributes(mr, ad.GetCustomAttributes());
                    targetFramework = MetadataNameHelper.TryReadFirstAttributeString(
                        mr, ad.GetCustomAttributes(), "System.Runtime.Versioning.TargetFrameworkAttribute");
                }
                else
                {
                    // Standalone .netmodule opened directly
                    asmName = Path.GetFileNameWithoutExtension(mainModName);
                    fullName = $"{mainModName} (standalone .netmodule)";
                }

                // Read assembly references
                var refs = new List<AssemblyReferenceModel>(mr.AssemblyReferences.Count);
                foreach (var arh in mr.AssemblyReferences)
                {
                    var ar = mr.GetAssemblyReference(arh);
                    var rName = mr.GetString(ar.Name);
                    var rVer = ar.Version.ToString();
                    var rCult = mr.GetString(ar.Culture);
                    if (string.IsNullOrEmpty(rCult)) rCult = "neutral";
                    var rPkBytes = ar.PublicKeyOrToken.IsNil ? Array.Empty<byte>() : mr.GetBlobBytes(ar.PublicKeyOrToken);
                    bool isFullKey = (ar.Flags & AssemblyFlags.PublicKey) != 0;
                    var rPkt = MetadataNameHelper.ComputePublicKeyToken(rPkBytes, isFullKey);
                    var rFull = $"{rName}, Version={rVer}, Culture={rCult}, PublicKeyToken={rPkt}";
                    refs.Add(new AssemblyReferenceModel(rName, rVer, rCult, rPkt, rFull));
                }
                refs.Sort((a, b) => string.CompareOrdinal(a.FullName, b.FullName));

                // Read manifest resources (including content SHA-256 per ClaudePlan2.md)
                var resources = ReadResources(pe, mr, fullPath, options.ComputeResourceHashes);

                // Read main module types & normalized IL
                var mainTypes = ReadModuleTypes(pe, mr, mainModName, fullPath, options.ComputeNormalizedIL, ct);
                var modules = new List<ModuleModel>
                {
                    new(mainModName, fullPath, sizeBefore, fileHash, mainMvid, IsMainModule: true, IsMissing: false, DiagnosticMessage: null, Types: mainTypes)
                };

                // Discover linked .netmodule files via AssemblyFiles table
                bool hasMissingModules = false;
                var dir = Path.GetDirectoryName(fullPath) ?? "";
                var linkedFileEntries = new List<(string Name, string Hash)>();

                foreach (var afh in mr.AssemblyFiles)
                {
                    ct.ThrowIfCancellationRequested();
                    var af = mr.GetAssemblyFile(afh);
                    if (!af.ContainsMetadata) continue;
                    var subName = mr.GetString(af.Name);
                    var subPath = LocateLinkedModule(dir, subName, options.AdditionalSearchPaths);
                    if (subPath is null)
                    {
                        hasMissingModules = true;
                        modules.Add(new ModuleModel(subName, Path.Combine(dir, subName), 0, "", Guid.Empty, IsMainModule: false, IsMissing: true,
                            DiagnosticMessage: $"Linked .netmodule '{subName}' not found.", Types: Array.Empty<TypeModel>()));
                        continue;
                    }

                    var subModule = ReadLinkedNetModule(subPath, subName, options.ComputeNormalizedIL, ct);
                    modules.Add(subModule);
                    if (subModule.IsMissing)
                        hasMissingModules = true;
                    else
                        linkedFileEntries.Add((subName, subModule.FileHash));
                }

                // Compute CompositeAssemblyHash covering main module + all .netmodule files
                string? compositeHash;
                if (hasMissingModules)
                {
                    compositeHash = null; // Missing module => never allow Unchanged fast-path
                }
                else if (linkedFileEntries.Count == 0)
                {
                    compositeHash = fileHash;
                }
                else
                {
                    linkedFileEntries.Sort((a, b) => string.CompareOrdinal(a.Name, b.Name));
                    var sb = new StringBuilder(fileHash);
                    foreach (var (n, h) in linkedFileEntries)
                        sb.Append('|').Append(n).Append('=').Append(h);
                    compositeHash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(sb.ToString())));
                }

                // Verify file was NOT modified during analysis
                var fiAfter = new FileInfo(fullPath);
                var endTime = DateTimeOffset.UtcNow;
                bool integrityVerified = fiAfter.Exists && fiAfter.Length == sizeBefore && fiAfter.LastWriteTimeUtc == mtimeBefore;

                if (!integrityVerified)
                {
                    _logger?.LogWarning("File modified during analysis: {FilePath} (attempt {Attempt})", fullPath, attempt + 1);
                    if (attempt == 0) continue; // Retry once
                    return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.Failed,
                        "File changed on disk during analysis; snapshot rejected for consistency.", fileHash, sizeBefore);
                }

                var snapshot = new AnalysisSnapshot(
                    fullPath,
                    sizeBefore,
                    new DateTimeOffset(mtimeBefore, TimeSpan.Zero),
                    fileHash,
                    startTime,
                    endTime,
                    VersionInfo.EngineVersion,
                    VersionInfo.AnalysisVersion,
                    IntegrityVerified: true);

                var status = hasMissingModules ? AssemblyLoadStatus.MissingModules : AssemblyLoadStatus.Succeeded;
                var diag = hasMissingModules ? "One or more linked .netmodule files are missing; assembly marked Unknown for diff." : null;

                return new AssemblyModel(
                    asmName, fullName, asmVersion, asmCulture, publicKeyToken, mainMvid,
                    targetFramework, fullPath, sizeBefore, fileHash, compositeHash,
                    modules.Count, hasMissingModules, status, diag, snapshot,
                    modules, refs, resources, asmAttrs);
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (BadImageFormatException ex)
            {
                return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.CorruptedPE, $"Corrupted or invalid PE/CLR metadata: {ex.Message}");
            }
            catch (Exception ex)
            {
                _logger?.LogError(ex, "Failed to read assembly metadata: {FilePath}", fullPath);
                return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.Failed, $"{ex.GetType().Name}: {ex.Message}");
            }
        }

        return CreateErrorAssembly(fullPath, fileName, AssemblyLoadStatus.Failed, "Analysis integrity check failed after retry.");
    }

    private static ModuleModel ReadLinkedNetModule(string subPath, string subName, bool computeIl, CancellationToken ct)
    {
        try
        {
            var fi = new FileInfo(subPath);
            using var fs = new FileStream(subPath, FileMode.Open, FileAccess.Read, FileShare.Read);
            string hash = Convert.ToHexString(SHA256.HashData(fs));
            fs.Position = 0;
            using var pe = new PEReader(fs, PEStreamOptions.Default);
            if (!pe.HasMetadata)
                return new ModuleModel(subName, subPath, fi.Length, hash, Guid.Empty, false, true, "Linked module has no CLR metadata.", Array.Empty<TypeModel>());

            var mr = pe.GetMetadataReader();
            var mvid = mr.GetGuid(mr.GetModuleDefinition().Mvid);
            var types = ReadModuleTypes(pe, mr, subName, subPath, computeIl, ct);
            return new ModuleModel(subName, subPath, fi.Length, hash, mvid, false, false, null, types);
        }
        catch (Exception ex)
        {
            return new ModuleModel(subName, subPath, 0, "", Guid.Empty, false, true, $"Failed to read linked .netmodule: {ex.Message}", Array.Empty<TypeModel>());
        }
    }

    private static string? LocateLinkedModule(string baseDir, string moduleName, IReadOnlyList<string> extraPaths)
    {
        var candidate = Path.Combine(baseDir, moduleName);
        if (File.Exists(candidate)) return candidate;
        foreach (var p in extraPaths)
        {
            var c = Path.Combine(p, moduleName);
            if (File.Exists(c)) return c;
        }
        return null;
    }

    private static IReadOnlyList<ResourceModel> ReadResources(PEReader pe, MetadataReader mr, string mainFilePath, bool computeHashes)
    {
        if (mr.ManifestResources.Count == 0) return Array.Empty<ResourceModel>();
        var list = new List<ResourceModel>(mr.ManifestResources.Count);
        var resourcesDir = pe.PEHeaders.CorHeader?.ResourcesDirectory ?? default;
        var baseDir = Path.GetDirectoryName(mainFilePath) ?? "";

        foreach (var mrh in mr.ManifestResources)
        {
            var res = mr.GetManifestResource(mrh);
            var name = mr.GetString(res.Name);

            if (res.Implementation.IsNil)
            {
                // Embedded resource
                long len = 0;
                string? hash = null;
                var conf = AnalysisConfidence.Exact;
                string? diag = null;

                if (resourcesDir.Size > 0)
                {
                    try
                    {
                        var section = pe.GetSectionData(resourcesDir.RelativeVirtualAddress);
                        var reader = section.GetReader((int)res.Offset, section.Length - (int)res.Offset);
                        int byteLen = reader.ReadInt32();
                        len = byteLen;
                        if (computeHashes && byteLen >= 0 && byteLen <= reader.RemainingBytes)
                        {
                            var content = reader.ReadBytes(byteLen);
                            hash = Convert.ToHexString(SHA256.HashData(content));
                        }
                        else if (byteLen < 0 || byteLen > reader.RemainingBytes)
                        {
                            conf = AnalysisConfidence.Unknown;
                            diag = "Embedded resource length out of bounds.";
                        }
                    }
                    catch (Exception ex)
                    {
                        conf = AnalysisConfidence.Unknown;
                        diag = $"Failed to read embedded resource payload: {ex.Message}";
                    }
                }
                else
                {
                    conf = AnalysisConfidence.Unknown;
                    diag = "CLR header has empty resources directory.";
                }

                list.Add(new ResourceModel(name, ResourceTypeKind.Embedded, len, hash, null, conf, diag));
            }
            else if (res.Implementation.Kind == HandleKind.AssemblyFile)
            {
                var af = mr.GetAssemblyFile((AssemblyFileHandle)res.Implementation);
                var linkedFile = mr.GetString(af.Name);
                var linkedPath = Path.Combine(baseDir, linkedFile);
                if (File.Exists(linkedPath))
                {
                    var fi = new FileInfo(linkedPath);
                    string? hash = null;
                    if (computeHashes)
                    {
                        using var lfs = File.OpenRead(linkedPath);
                        hash = Convert.ToHexString(SHA256.HashData(lfs));
                    }
                    list.Add(new ResourceModel(name, ResourceTypeKind.LinkedFile, fi.Length, hash, linkedFile, AnalysisConfidence.Exact));
                }
                else
                {
                    list.Add(new ResourceModel(name, ResourceTypeKind.LinkedFile, 0, null, linkedFile, AnalysisConfidence.Unknown, $"Linked resource file '{linkedFile}' is missing."));
                }
            }
            else
            {
                list.Add(new ResourceModel(name, ResourceTypeKind.AssemblyLinked, 0, null, null, AnalysisConfidence.Partial, "Resource linked to external assembly."));
            }
        }

        list.Sort((a, b) => string.CompareOrdinal(a.Name, b.Name));
        return list;
    }

    private static IReadOnlyList<TypeModel> ReadModuleTypes(
        PEReader pe,
        MetadataReader mr,
        string moduleName,
        string moduleFilePath,
        bool computeIl,
        CancellationToken ct)
    {
        var tokenCache = new Dictionary<int, string>(Math.Min(mr.TypeDefinitions.Count * 4 + 256, 32768));

        // First pass: map compiler-generated state machines back to their source methods
        // (AsyncStateMachineAttribute / IteratorStateMachineAttribute / AsyncIteratorStateMachineAttribute)
        var stateMachineTypeToOwnerMethod = new Dictionary<string, string>(StringComparer.Ordinal);
        var stateMachineCombinedParts = new Dictionary<string, List<(string PartHash, bool IsUnknown)>>(StringComparer.Ordinal);

        // Pre-index method keys so properties/events can reference them cleanly
        var methodKeyByHandle = new Dictionary<MethodDefinitionHandle, string>();
        var rawTypesByHandle = new Dictionary<TypeDefinitionHandle, TypeModel>();
        var nestedMap = new Dictionary<TypeDefinitionHandle, List<TypeDefinitionHandle>>();
        var topLevelHandles = new List<TypeDefinitionHandle>();

        foreach (var th in mr.TypeDefinitions)
        {
            ct.ThrowIfCancellationRequested();
            var td = mr.GetTypeDefinition(th);
            var typeName = mr.GetString(td.Name);
            if (typeName == "<Module>") continue;

            var decl = td.GetDeclaringType();
            if (decl.IsNil)
                topLevelHandles.Add(th);
            else
            {
                if (!nestedMap.TryGetValue(decl, out var list))
                {
                    list = new List<TypeDefinitionHandle>();
                    nestedMap[decl] = list;
                }
                list.Add(th);
            }

            var typeFullName = MetadataNameHelper.GetTypeDefFullName(mr, th);
            foreach (var mh in td.GetMethods())
            {
                var md = mr.GetMethodDefinition(mh);
                var mName = mr.GetString(md.Name);
                var genCount = md.GetGenericParameters().Count;
                string sig;
                try { sig = MetadataNameHelper.DecodeMethodSignature(mr, md.Signature); }
                catch { sig = "(<bad-sig>)"; }
                var mKey = $"{typeFullName}::{mName}`{genCount}{sig}";
                methodKeyByHandle[mh] = mKey;

                var smTarget = TryGetStateMachineTypeName(mr, md.GetCustomAttributes());
                if (smTarget is not null)
                    stateMachineTypeToOwnerMethod[smTarget] = mKey;
            }
        }

        // Second pass: read every type's full metadata & IL
        var tempMethodLookup = new Dictionary<TypeDefinitionHandle, List<MethodModel>>();
        foreach (var th in mr.TypeDefinitions)
        {
            ct.ThrowIfCancellationRequested();
            var td = mr.GetTypeDefinition(th);
            if (mr.GetString(td.Name) == "<Module>") continue;

            var typeFullName = MetadataNameHelper.GetTypeDefFullName(mr, th);
            var typeAttrs = MetadataNameHelper.ReadCustomAttributes(mr, td.GetCustomAttributes());
            bool isCompilerGenType = typeAttrs.Any(a => MetadataNameHelper.StripAssemblyPrefix(a.AttributeType) == "System.Runtime.CompilerServices.CompilerGeneratedAttribute");
            stateMachineTypeToOwnerMethod.TryGetValue(typeFullName, out var stateMachineOwnerKey);

            var methods = new List<MethodModel>(td.GetMethods().Count);
            foreach (var mh in td.GetMethods())
            {
                var md = mr.GetMethodDefinition(mh);
                var mName = mr.GetString(md.Name);
                var mKey = methodKeyByHandle[mh];
                var mAttrs = MetadataNameHelper.ReadCustomAttributes(mr, md.GetCustomAttributes());
                bool isCompilerGenMethod = isCompilerGenType || mAttrs.Any(a => MetadataNameHelper.StripAssemblyPrefix(a.AttributeType) == "System.Runtime.CompilerServices.CompilerGeneratedAttribute");

                var genParams = ReadGenericParameters(mr, md.GetGenericParameters());
                var (retType, paramModels) = ReadMethodParameters(mr, md);
                var pinvoke = ReadPInvoke(mr, md);

                string? ilHash = null;
                AnalysisConfidence bodyConf = AnalysisConfidence.Exact;
                string? bodyDiag = null;
                bool hasBody = md.RelativeVirtualAddress != 0;

                if (computeIl && hasBody)
                {
                    try
                    {
                        var body = pe.GetMethodBody(md.RelativeVirtualAddress);
                        var ilRes = NormalizedILEncoder.EncodeAndHash(mr, body, tokenCache);
                        ilHash = ilRes.NormalizedHash;
                        bodyConf = ilRes.Confidence;
                        bodyDiag = ilRes.Diagnostic;
                    }
                    catch (Exception ex)
                    {
                        ilHash = null;
                        bodyConf = AnalysisConfidence.Unknown;
                        bodyDiag = $"MethodBody read failed: {ex.Message}";
                    }
                }

                // Level-1 compiler-generated attribution: fold state machine methods into owner method
                if (stateMachineOwnerKey is not null && hasBody)
                {
                    if (!stateMachineCombinedParts.TryGetValue(stateMachineOwnerKey, out var parts))
                    {
                        parts = new List<(string, bool)>();
                        stateMachineCombinedParts[stateMachineOwnerKey] = parts;
                    }
                    parts.Add(($"{mName}:{ilHash ?? "UNK"}", bodyConf == AnalysisConfidence.Unknown));
                }

                methods.Add(new MethodModel(
                    MetadataTokens.GetToken(mh),
                    mName,
                    typeFullName,
                    mKey,
                    retType,
                    paramModels,
                    genParams,
                    mAttrs,
                    MapMethodVisibility(md.Attributes),
                    (uint)md.Attributes,
                    (uint)md.ImplAttributes,
                    pinvoke,
                    (md.Attributes & MethodAttributes.Static) != 0,
                    (md.Attributes & MethodAttributes.Virtual) != 0,
                    (md.Attributes & MethodAttributes.Abstract) != 0,
                    mName is ".ctor" or ".cctor",
                    isCompilerGenMethod,
                    hasBody,
                    ilHash,
                    stateMachineOwnerKey,
                    bodyConf,
                    bodyDiag));
            }
            tempMethodLookup[th] = methods;
        }

        // Apply Level-1 folded state machine hashes onto owner methods
        if (stateMachineCombinedParts.Count > 0)
        {
            foreach (var (th, mlist) in tempMethodLookup)
            {
                for (int i = 0; i < mlist.Count; i++)
                {
                    var m = mlist[i];
                    if (!stateMachineCombinedParts.TryGetValue(m.SignatureKey, out var smParts)) continue;
                    smParts.Sort((a, b) => string.CompareOrdinal(a.PartHash, b.PartHash));
                    bool anyUnknown = m.BodyConfidence == AnalysisConfidence.Unknown || smParts.Any(p => p.IsUnknown);
                    if (anyUnknown)
                    {
                        mlist[i] = m with
                        {
                            NormalizedILHash = null,
                            BodyConfidence = AnalysisConfidence.Unknown,
                            BodyDiagnostic = (m.BodyDiagnostic ?? "") + " [Associated state machine contains Unknown method body]"
                        };
                    }
                    else
                    {
                        var combined = $"{m.NormalizedILHash ?? "NO_BODY"}|SM:{string.Join("|", smParts.Select(p => p.PartHash))}";
                        var foldedHash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(combined)));
                        mlist[i] = m with { NormalizedILHash = foldedHash, BodyConfidence = AnalysisConfidence.Normalized };
                    }
                }
            }
        }

        // Build TypeModel hierarchy recursively
        TypeModel BuildType(TypeDefinitionHandle th)
        {
            if (rawTypesByHandle.TryGetValue(th, out var existing)) return existing;
            var td = mr.GetTypeDefinition(th);
            var fullName = MetadataNameHelper.GetTypeDefFullName(mr, th);
            var ns = mr.GetString(td.Namespace);
            var name = mr.GetString(td.Name);
            var baseType = td.BaseType.IsNil ? null : MetadataNameHelper.GetEntityFullName(mr, td.BaseType);
            var typeKind = DetermineTypeKind(td.Attributes, baseType);
            var attrs = MetadataNameHelper.ReadCustomAttributes(mr, td.GetCustomAttributes());
            bool isCompilerGen = attrs.Any(a => MetadataNameHelper.StripAssemblyPrefix(a.AttributeType) == "System.Runtime.CompilerServices.CompilerGeneratedAttribute");

            var ifaces = new List<string>();
            foreach (var iih in td.GetInterfaceImplementations())
            {
                var ii = mr.GetInterfaceImplementation(iih);
                ifaces.Add(MetadataNameHelper.GetEntityFullName(mr, ii.Interface));
            }
            ifaces.Sort(StringComparer.Ordinal);

            var genParams = ReadGenericParameters(mr, td.GetGenericParameters());
            var fields = ReadFields(mr, td, fullName);
            var props = ReadProperties(mr, td, fullName, methodKeyByHandle);
            var events = ReadEvents(mr, td, fullName, methodKeyByHandle);
            var methods = tempMethodLookup.TryGetValue(th, out var ml) ? ml : new List<MethodModel>();

            var nested = nestedMap.TryGetValue(th, out var nhs)
                ? nhs.Select(BuildType).OrderBy(t => t.Name, StringComparer.Ordinal).ToList()
                : (IReadOnlyList<TypeModel>)Array.Empty<TypeModel>();

            var model = new TypeModel(
                MetadataTokens.GetToken(th),
                moduleName,
                moduleFilePath,
                fullName,
                ns,
                name,
                typeKind,
                MapTypeVisibility(td.Attributes),
                (uint)td.Attributes,
                baseType,
                ifaces,
                genParams,
                attrs,
                methods,
                fields,
                props,
                events,
                nested,
                isCompilerGen);
            rawTypesByHandle[th] = model;
            return model;
        }

        var result = topLevelHandles
            .Select(BuildType)
            .OrderBy(t => t.Namespace, StringComparer.Ordinal)
            .ThenBy(t => t.Name, StringComparer.Ordinal)
            .ToList();
        return result;
    }

    private static IReadOnlyList<GenericParameterModel> ReadGenericParameters(MetadataReader mr, GenericParameterHandleCollection handles)
    {
        if (handles.Count == 0) return Array.Empty<GenericParameterModel>();
        var list = new List<GenericParameterModel>(handles.Count);
        foreach (var gph in handles)
        {
            var gp = mr.GetGenericParameter(gph);
            var constraints = new List<string>();
            foreach (var ch in gp.GetConstraints())
            {
                var c = mr.GetGenericParameterConstraint(ch);
                constraints.Add(MetadataNameHelper.GetEntityFullName(mr, c.Type));
            }
            constraints.Sort(StringComparer.Ordinal);
            list.Add(new GenericParameterModel(gp.Index, mr.GetString(gp.Name), (uint)gp.Attributes, constraints));
        }
        return list;
    }

    private static (string ReturnType, IReadOnlyList<ParameterModel> Parameters) ReadMethodParameters(MetadataReader mr, MethodDefinition md)
    {
        try
        {
            var sig = MetadataNameHelper.DecodeMethodSignatureStruct(mr, md.Signature);
            var paramBySeq = new Dictionary<int, Parameter>();
            foreach (var ph in md.GetParameters())
            {
                var p = mr.GetParameter(ph);
                paramBySeq[p.SequenceNumber] = p;
            }

            var list = new List<ParameterModel>(sig.ParameterTypes.Length);
            for (int i = 0; i < sig.ParameterTypes.Length; i++)
            {
                int seq = i + 1;
                if (paramBySeq.TryGetValue(seq, out var p))
                {
                    var pName = mr.GetString(p.Name);
                    var defVal = DecodeConstantSafe(mr, p.GetDefaultValue());
                    var pAttrs = MetadataNameHelper.ReadCustomAttributes(mr, p.GetCustomAttributes());
                    list.Add(new ParameterModel(seq, pName, sig.ParameterTypes[i], (uint)p.Attributes, defVal, pAttrs));
                }
                else
                {
                    list.Add(new ParameterModel(seq, $"arg{i}", sig.ParameterTypes[i], 0, null, Array.Empty<CustomAttributeModel>()));
                }
            }
            return (sig.ReturnType, list);
        }
        catch
        {
            return ("<bad-return>", Array.Empty<ParameterModel>());
        }
    }

    private static PInvokeInfoModel? ReadPInvoke(MetadataReader mr, MethodDefinition md)
    {
        if ((md.Attributes & MethodAttributes.PinvokeImpl) == 0) return null;
        var import = md.GetImport();
        if (import.Module.IsNil) return null;
        var mod = mr.GetModuleReference(import.Module);
        return new PInvokeInfoModel(mr.GetString(mod.Name), mr.GetString(import.Name), (uint)import.Attributes);
    }

    private static IReadOnlyList<FieldModel> ReadFields(MetadataReader mr, TypeDefinition td, string typeFullName)
    {
        var handles = td.GetFields();
        if (handles.Count == 0) return Array.Empty<FieldModel>();
        var list = new List<FieldModel>(handles.Count);
        foreach (var fh in handles)
        {
            var fd = mr.GetFieldDefinition(fh);
            var name = mr.GetString(fd.Name);
            string ftype;
            try { ftype = fd.DecodeSignature(CanonicalTypeProvider.Instance, 0); }
            catch { ftype = "<bad-field-type>"; }
            var attrs = MetadataNameHelper.ReadCustomAttributes(mr, fd.GetCustomAttributes());
            bool isCompGen = attrs.Any(a => MetadataNameHelper.StripAssemblyPrefix(a.AttributeType) == "System.Runtime.CompilerServices.CompilerGeneratedAttribute");
            list.Add(new FieldModel(
                MetadataTokens.GetToken(fh),
                name,
                typeFullName,
                ftype,
                MapFieldVisibility(fd.Attributes),
                (uint)fd.Attributes,
                (fd.Attributes & FieldAttributes.Static) != 0,
                (fd.Attributes & FieldAttributes.Literal) != 0,
                (fd.Attributes & FieldAttributes.InitOnly) != 0,
                DecodeConstantSafe(mr, fd.GetDefaultValue()),
                isCompGen,
                attrs));
        }
        return list;
    }

    private static IReadOnlyList<PropertyModel> ReadProperties(
        MetadataReader mr, TypeDefinition td, string typeFullName, Dictionary<MethodDefinitionHandle, string> methodKeys)
    {
        var handles = td.GetProperties();
        if (handles.Count == 0) return Array.Empty<PropertyModel>();
        var list = new List<PropertyModel>(handles.Count);
        foreach (var ph in handles)
        {
            var pd = mr.GetPropertyDefinition(ph);
            var name = mr.GetString(pd.Name);
            string pType;
            IReadOnlyList<string> indexers;
            try
            {
                var sig = pd.DecodeSignature(CanonicalTypeProvider.Instance, 0);
                pType = sig.ReturnType;
                indexers = sig.ParameterTypes;
            }
            catch
            {
                pType = "<bad-prop-type>";
                indexers = Array.Empty<string>();
            }
            var acc = pd.GetAccessors();
            string? getter = !acc.Getter.IsNil && methodKeys.TryGetValue(acc.Getter, out var gk) ? gk : null;
            string? setter = !acc.Setter.IsNil && methodKeys.TryGetValue(acc.Setter, out var sk) ? sk : null;
            var attrs = MetadataNameHelper.ReadCustomAttributes(mr, pd.GetCustomAttributes());
            list.Add(new PropertyModel(MetadataTokens.GetToken(ph), name, typeFullName, pType, indexers, getter, setter, (uint)pd.Attributes, attrs));
        }
        return list;
    }

    private static IReadOnlyList<EventModel> ReadEvents(
        MetadataReader mr, TypeDefinition td, string typeFullName, Dictionary<MethodDefinitionHandle, string> methodKeys)
    {
        var handles = td.GetEvents();
        if (handles.Count == 0) return Array.Empty<EventModel>();
        var list = new List<EventModel>(handles.Count);
        foreach (var eh in handles)
        {
            var ed = mr.GetEventDefinition(eh);
            var name = mr.GetString(ed.Name);
            var handlerType = ed.Type.IsNil ? "<nil>" : MetadataNameHelper.GetEntityFullName(mr, ed.Type);
            var acc = ed.GetAccessors();
            string? adder = !acc.Adder.IsNil && methodKeys.TryGetValue(acc.Adder, out var ak) ? ak : null;
            string? remover = !acc.Remover.IsNil && methodKeys.TryGetValue(acc.Remover, out var rk) ? rk : null;
            string? raiser = !acc.Raiser.IsNil && methodKeys.TryGetValue(acc.Raiser, out var fk) ? fk : null;
            var attrs = MetadataNameHelper.ReadCustomAttributes(mr, ed.GetCustomAttributes());
            list.Add(new EventModel(MetadataTokens.GetToken(eh), name, typeFullName, handlerType, adder, remover, raiser, (uint)ed.Attributes, attrs));
        }
        return list;
    }

    private static string? DecodeConstantSafe(MetadataReader mr, ConstantHandle handle)
    {
        if (handle.IsNil) return null;
        try
        {
            var c = mr.GetConstant(handle);
            var br = mr.GetBlobReader(c.Value);
            return c.TypeCode switch
            {
                ConstantTypeCode.Boolean => br.ReadBoolean().ToString(),
                ConstantTypeCode.Char => MetadataNameHelper.DecodeCharSafe(br),
                ConstantTypeCode.SByte => br.ReadSByte().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.Byte => br.ReadByte().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.Int16 => br.ReadInt16().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.UInt16 => br.ReadUInt16().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.Int32 => br.ReadInt32().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.UInt32 => br.ReadUInt32().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.Int64 => br.ReadInt64().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.UInt64 => br.ReadUInt64().ToString(System.Globalization.CultureInfo.InvariantCulture),
                ConstantTypeCode.Single => $"r4:0x{BitConverter.SingleToUInt32Bits(br.ReadSingle()):X8}",
                ConstantTypeCode.Double => $"r8:0x{BitConverter.DoubleToUInt64Bits(br.ReadDouble()):X16}",
                ConstantTypeCode.String => br.ReadUTF16(br.Length),
                ConstantTypeCode.NullReference => "null",
                _ => $"<{c.TypeCode}>"
            };
        }
        catch
        {
            return "<bad-constant>";
        }
    }

    private static string? TryGetStateMachineTypeName(MetadataReader mr, CustomAttributeHandleCollection attrs)
    {
        foreach (var attrName in new[]
        {
            "System.Runtime.CompilerServices.AsyncStateMachineAttribute",
            "System.Runtime.CompilerServices.IteratorStateMachineAttribute",
            "System.Runtime.CompilerServices.AsyncIteratorStateMachineAttribute"
        })
        {
            var raw = MetadataNameHelper.TryReadFirstAttributeString(mr, attrs, attrName);
            if (!string.IsNullOrEmpty(raw))
            {
                var comma = raw.IndexOf(',');
                return comma > 0 ? raw[..comma].Trim() : raw.Trim();
            }
        }
        return null;
    }

    private static TypeKind DetermineTypeKind(TypeAttributes attrs, string? baseType)
    {
        if ((attrs & TypeAttributes.Interface) != 0) return TypeKind.Interface;
        if (baseType is not null)
        {
            if (baseType.EndsWith("System.Enum", StringComparison.Ordinal)) return TypeKind.Enum;
            if (baseType.EndsWith("System.ValueType", StringComparison.Ordinal)) return TypeKind.Struct;
            if (baseType.EndsWith("System.MulticastDelegate", StringComparison.Ordinal) ||
                baseType.EndsWith("System.Delegate", StringComparison.Ordinal)) return TypeKind.Delegate;
        }
        return TypeKind.Class;
    }

    private static MemberVisibility MapTypeVisibility(TypeAttributes a) => (a & TypeAttributes.VisibilityMask) switch
    {
        TypeAttributes.Public or TypeAttributes.NestedPublic => MemberVisibility.Public,
        TypeAttributes.NestedPrivate => MemberVisibility.Private,
        TypeAttributes.NestedFamily => MemberVisibility.Protected,
        TypeAttributes.NestedFamORAssem => MemberVisibility.ProtectedInternal,
        TypeAttributes.NestedFamANDAssem => MemberVisibility.PrivateProtected,
        _ => MemberVisibility.Internal
    };

    private static MemberVisibility MapMethodVisibility(MethodAttributes a) => (a & MethodAttributes.MemberAccessMask) switch
    {
        MethodAttributes.Public => MemberVisibility.Public,
        MethodAttributes.Private => MemberVisibility.Private,
        MethodAttributes.Family => MemberVisibility.Protected,
        MethodAttributes.FamORAssem => MemberVisibility.ProtectedInternal,
        MethodAttributes.FamANDAssem => MemberVisibility.PrivateProtected,
        _ => MemberVisibility.Internal
    };

    private static MemberVisibility MapFieldVisibility(FieldAttributes a) => (a & FieldAttributes.FieldAccessMask) switch
    {
        FieldAttributes.Public => MemberVisibility.Public,
        FieldAttributes.Private => MemberVisibility.Private,
        FieldAttributes.Family => MemberVisibility.Protected,
        FieldAttributes.FamORAssem => MemberVisibility.ProtectedInternal,
        FieldAttributes.FamANDAssem => MemberVisibility.PrivateProtected,
        _ => MemberVisibility.Internal
    };

    private static AssemblyModel CreateErrorAssembly(
        string fullPath,
        string fileName,
        AssemblyLoadStatus status,
        string diagnostic,
        string fileHash = "",
        long fileSize = 0)
    {
        return new AssemblyModel(
            Path.GetFileNameWithoutExtension(fileName),
            fileName,
            "0.0.0.0",
            "neutral",
            "null",
            Guid.Empty,
            null,
            fullPath,
            fileSize,
            fileHash,
            null,
            0,
            false,
            status,
            diagnostic,
            null,
            Array.Empty<ModuleModel>(),
            Array.Empty<AssemblyReferenceModel>(),
            Array.Empty<ResourceModel>(),
            Array.Empty<CustomAttributeModel>());
    }
}
