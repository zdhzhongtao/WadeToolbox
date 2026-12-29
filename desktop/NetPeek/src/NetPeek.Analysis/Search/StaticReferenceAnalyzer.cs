using System.Buffers.Binary;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Abstractions;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Search;

/// <summary>
/// Purely static IL & Metadata analyzer extracting:
/// - Types & Members for FTS5 search
/// - User string literals (ldstr) capped at 4KB per literal
/// - Outgoing MethodCalls, FieldReads, FieldWrites, TypeReferences
/// - InterfaceImplementation & MethodOverride metadata edges
/// Supports multi-module (.netmodule) assemblies without ever executing target code.
/// </summary>
public sealed class StaticReferenceAnalyzer : IStaticReferenceAnalyzer
{
    private const int MaxStringLiteralLength = 4096;

    public Task<AssemblyIndexDocument> AnalyzeAssemblyAsync(
        AssemblyModel assembly,
        CancellationToken cancellationToken = default)
        => Task.Run(() => AnalyzeCore(assembly, cancellationToken), cancellationToken);

    private static AssemblyIndexDocument AnalyzeCore(AssemblyModel assembly, CancellationToken ct)
    {
        var symbols = new List<IndexedSymbolEntry>(256);
        var references = new List<IndexedReferenceEntry>(512);

        foreach (var module in assembly.Modules)
        {
            ct.ThrowIfCancellationRequested();
            if (module.IsMissing || !File.Exists(module.FilePath)) continue;

            try
            {
                using var fs = new FileStream(module.FilePath, FileMode.Open, FileAccess.Read, FileShare.Read);
                using var pe = new PEReader(fs, PEStreamOptions.Default);
                if (!pe.HasMetadata) continue;
                var mr = pe.GetMetadataReader();
                var tokenCache = new Dictionary<int, string>(2048);

                foreach (var th in mr.TypeDefinitions)
                {
                    ct.ThrowIfCancellationRequested();
                    var td = mr.GetTypeDefinition(th);
                    var rawTypeName = mr.GetString(td.Name);
                    if (rawTypeName == "<Module>") continue;

                    var typeTok = MetadataTokens.GetToken(th);
                    var typeFullName = MetadataNameHelper.GetTypeDefFullName(mr, th);
                    var ns = mr.GetString(td.Namespace);

                    symbols.Add(new IndexedSymbolEntry(
                        assembly.FileHash, assembly.Name, module.FilePath,
                        typeTok, IsType: true, SearchEntityKind.Type,
                        rawTypeName, ns, $"{typeFullName} {ns}"));

                    // Interface implementations
                    foreach (var iih in td.GetInterfaceImplementations())
                    {
                        var ii = mr.GetInterfaceImplementation(iih);
                        var ifaceName = MetadataNameHelper.StripAssemblyPrefix(
                            MetadataNameHelper.GetEntityFullName(mr, ii.Interface));
                        references.Add(new IndexedReferenceEntry(
                            assembly.FileHash, assembly.Name, module.FilePath,
                            typeTok, typeFullName, rawTypeName,
                            ifaceName, ReferenceKind.InterfaceImplementation));
                    }

                    // Fields
                    foreach (var fh in td.GetFields())
                    {
                        var fd = mr.GetFieldDefinition(fh);
                        var fName = mr.GetString(fd.Name);
                        symbols.Add(new IndexedSymbolEntry(
                            assembly.FileHash, assembly.Name, module.FilePath,
                            MetadataTokens.GetToken(fh), IsType: false, SearchEntityKind.Member,
                            fName, typeFullName, $"{typeFullName}.{fName}"));
                    }

                    // Properties
                    foreach (var ph in td.GetProperties())
                    {
                        var pd = mr.GetPropertyDefinition(ph);
                        var pName = mr.GetString(pd.Name);
                        symbols.Add(new IndexedSymbolEntry(
                            assembly.FileHash, assembly.Name, module.FilePath,
                            MetadataTokens.GetToken(ph), IsType: false, SearchEntityKind.Member,
                            pName, typeFullName, $"{typeFullName}.{pName}"));
                    }

                    // Events
                    foreach (var eh in td.GetEvents())
                    {
                        var ed = mr.GetEventDefinition(eh);
                        var eName = mr.GetString(ed.Name);
                        symbols.Add(new IndexedSymbolEntry(
                            assembly.FileHash, assembly.Name, module.FilePath,
                            MetadataTokens.GetToken(eh), IsType: false, SearchEntityKind.Member,
                            eName, typeFullName, $"{typeFullName}.{eName}"));
                    }

                    // Methods: symbol + override edges + IL scan (ldstr & calls/fields/types)
                    foreach (var mh in td.GetMethods())
                    {
                        var md = mr.GetMethodDefinition(mh);
                        var mTok = MetadataTokens.GetToken(mh);
                        var mName = mr.GetString(md.Name);

                        symbols.Add(new IndexedSymbolEntry(
                            assembly.FileHash, assembly.Name, module.FilePath,
                            mTok, IsType: false, SearchEntityKind.Member,
                            mName, typeFullName, $"{typeFullName}.{mName}"));

                        // Virtual override edge (Virtual && !NewSlot)
                        if ((md.Attributes & MethodAttributes.Virtual) != 0 &&
                            (md.Attributes & MethodAttributes.NewSlot) == 0 &&
                            !td.BaseType.IsNil)
                        {
                            var baseType = MetadataNameHelper.StripAssemblyPrefix(
                                MetadataNameHelper.GetEntityFullName(mr, td.BaseType));
                            references.Add(new IndexedReferenceEntry(
                                assembly.FileHash, assembly.Name, module.FilePath,
                                mTok, typeFullName, mName,
                                $"{baseType}::{mName}", ReferenceKind.MethodOverride));
                        }

                        if (md.RelativeVirtualAddress == 0) continue;

                        try
                        {
                            var body = pe.GetMethodBody(md.RelativeVirtualAddress);
                            ScanMethodBodyForSearchAndRefs(
                                mr, body, tokenCache,
                                assembly.FileHash, assembly.Name, module.FilePath,
                                mTok, typeFullName, mName,
                                symbols, references);
                        }
                        catch
                        {
                            // Skip corrupt single method body without failing assembly indexing
                        }
                    }
                }
            }
            catch
            {
                // Skip unreadable module safely
            }
        }

        return new AssemblyIndexDocument(
            assembly.FileHash, assembly.Name, assembly.FilePath, symbols, references);
    }

    private static void ScanMethodBodyForSearchAndRefs(
        MetadataReader mr,
        MethodBodyBlock body,
        Dictionary<int, string> tokenCache,
        string fileHash,
        string asmName,
        string modulePath,
        int methodToken,
        string typeFullName,
        string methodName,
        List<IndexedSymbolEntry> symbols,
        List<IndexedReferenceEntry> references)
    {
        var il = body.GetILBytes();
        if (il is null || il.Length == 0) return;

        var seenStrings = new HashSet<string>(StringComparer.Ordinal);
        var seenRefs = new HashSet<(ReferenceKind, string)>();

        int pos = 0;
        while (pos < il.Length)
        {
            ushort op = il[pos++];
            if (op == 0xFE)
            {
                if (pos >= il.Length) break;
                op = (ushort)(0xFE00 | il[pos++]);
            }

            int operandSize = GetOperandSize(op, il, pos);
            if (operandSize < 0 || pos + operandSize > il.Length) break;

            if (op == 0x72 && operandSize == 4) // ldstr
            {
                int strTok = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                try
                {
                    var us = mr.GetUserString(MetadataTokens.UserStringHandle(strTok & 0x00FFFFFF));
                    if (!string.IsNullOrWhiteSpace(us))
                    {
                        var trimmed = us.Length > MaxStringLiteralLength ? us[..MaxStringLiteralLength] : us;
                        if (seenStrings.Add(trimmed))
                        {
                            var disp = trimmed.Length > 80 ? trimmed[..80] + "..." : trimmed;
                            symbols.Add(new IndexedSymbolEntry(
                                fileHash, asmName, modulePath, methodToken, IsType: false,
                                SearchEntityKind.StringLiteral, disp, $"{typeFullName}.{methodName}", trimmed));
                        }
                    }
                }
                catch { }
            }
            else if (TryMapReferenceKind(op, out var refKind) && operandSize == 4)
            {
                int tok = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                try
                {
                    if (!tokenCache.TryGetValue(tok, out var resolved))
                    {
                        resolved = NormalizeReferenceTarget(mr, MetadataTokens.EntityHandle(tok));
                        tokenCache[tok] = resolved;
                    }
                    if (!string.IsNullOrEmpty(resolved) && seenRefs.Add((refKind, resolved)))
                    {
                        references.Add(new IndexedReferenceEntry(
                            fileHash, asmName, modulePath, methodToken,
                            typeFullName, methodName, resolved, refKind));
                    }
                }
                catch { }
            }

            pos += operandSize;
        }
    }

    private static string NormalizeReferenceTarget(MetadataReader mr, EntityHandle handle)
    {
        var full = MetadataNameHelper.GetEntityFullName(mr, handle);
        full = MetadataNameHelper.StripAssemblyPrefix(full);
        // Strip signature suffix after '(' so FindReferences("Type::Method") and exact keys match cleanly
        return full;
    }

    private static bool TryMapReferenceKind(ushort op, out ReferenceKind kind)
    {
        switch (op)
        {
            case 0x28: // call
            case 0x6F: // callvirt
            case 0x73: // newobj
            case 0xFE06: // ldftn
            case 0xFE07: // ldvirtftn
                kind = ReferenceKind.MethodCall;
                return true;
            case 0x7B: // ldfld
            case 0x7C: // ldflda
            case 0x7E: // ldsfld
            case 0x7F: // ldsflda
                kind = ReferenceKind.FieldRead;
                return true;
            case 0x7D: // stfld
            case 0x80: // stsfld
                kind = ReferenceKind.FieldWrite;
                return true;
            case 0x74: // castclass
            case 0x75: // isinst
            case 0x8C: // box
            case 0x8D: // newarr
            case 0xA5: // unbox.any
            case 0xD0: // ldtoken
            case 0xFE15: // initobj
            case 0xFE16: // constrained.
                kind = ReferenceKind.TypeReference;
                return true;
            default:
                kind = default;
                return false;
        }
    }

    private static int GetOperandSize(ushort op, byte[] il, int pos) => op switch
    {
        0x0E or 0x0F or 0x10 or 0x11 or 0x12 or 0x13 or 0x1F or >= 0x2B and <= 0x37 or 0xDE or 0xFE12 => 1,
        0xFE09 or 0xFE0A or 0xFE0B or 0xFE0C or 0xFE0D or 0xFE0E => 2,
        0x20 or 0x22 or 0x27 or 0x28 or 0x29 or >= 0x38 and <= 0x44 or 0x6F or 0x70 or 0x71 or 0x72 or 0x73
            or 0x74 or 0x75 or 0x79 or 0x7B or 0x7C or 0x7D or 0x7E or 0x7F or 0x80 or 0x81 or 0x8C or 0x8D
            or 0x8F or 0xA3 or 0xA4 or 0xA5 or 0xC2 or 0xC6 or 0xD0 or 0xDD
            or 0xFE06 or 0xFE07 or 0xFE15 or 0xFE16 or 0xFE1C => 4,
        0x21 or 0x23 => 8,
        0x45 => pos + 4 <= il.Length
            ? 4 + (int)Math.Min(BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4)), 1_000_000u) * 4
            : -1,
        _ => 0
    };
}
