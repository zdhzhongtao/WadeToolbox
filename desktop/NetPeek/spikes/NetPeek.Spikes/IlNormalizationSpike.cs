using System.Buffers.Binary;
using System.Collections.Immutable;
using System.Globalization;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text;

namespace NetPeek.Spikes;

/// <summary>
/// Spike 2: Verifies Normalized IL hashing, token-order independence,
/// same-source rebuild noise isolation, compiler-generated attribution,
/// and exact 1-method change detection.
/// </summary>
internal static class IlNormalizationSpike
{
    public static async Task RunAsync()
    {
        Console.WriteLine("------------------------------------------------------------");
        Console.WriteLine("[Spike 2] Normalized IL & Compile-Noise Verification");
        Console.WriteLine("------------------------------------------------------------");

        var workDir = Path.Combine(Path.GetTempPath(), "NetPeekSpike_IL_" + Guid.NewGuid().ToString("N")[..8]);
        Directory.CreateDirectory(workDir);

        try
        {
            var cscPath = NetModuleSpike.FindCscDll();
            var refDir = NetModuleSpike.FindNet10RefDir();
            var refArgs = NetModuleSpike.BuildCoreRefArgs(refDir);

            var baseCode = """
                using System;
                using System.Collections.Generic;
                using System.Linq;
                using System.Threading.Tasks;

                namespace Demo.Analysis
                {
                    [AttributeUsage(AttributeTargets.All)]
                    public sealed class TagAttribute : Attribute
                    {
                        public string Name { get; }
                        public TagAttribute(string name) => Name = name;
                    }

                    [Tag("OrderProcessor")]
                    public class OrderProcessor<T> where T : class
                    {
                        private int _counter;
                        public const double TaxRate = 0.0825;

                        public int ComputeScore(int input, IEnumerable<int> items)
                        {
                            int total = input;
                            try
                            {
                                foreach (var item in items.Where(x => x > input))
                                {
                                    total += item;
                                }
                            }
                            catch (InvalidOperationException ex) when (ex.Message.Length > 0)
                            {
                                total = -1;
                            }
                            finally
                            {
                                _counter++;
                            }
                            return total;
                        }

                        public async Task<string> FormatAsync<TArg>(TArg arg, double weight)
                        {
                            await Task.Yield();
                            var typeHandle = typeof(T);
                            var scaled = weight * TaxRate + double.NaN;
                            return $"{typeHandle.Name}:{arg}:{scaled:R}";
                        }

                        public int BranchSwitch(int code)
                        {
                            return code switch
                            {
                                0 => 10,
                                1 => 20,
                                2 => 30,
                                _ => 99
                            };
                        }
                    }
                }
                """;

            var tokenShiftCode = baseCode.Replace(
                "namespace Demo.Analysis\n{",
                """
                namespace Demo.Analysis
                {
                    // Inserted BEFORE OrderProcessor to shift every subsequent Metadata Token!
                    public sealed class TokenShifterDummy
                    {
                        public int DummyField;
                        public string DummyMethod(int a) => (a + 42).ToString();
                    }
                """);
            // Handle CRLF as well
            if (tokenShiftCode == baseCode)
            {
                tokenShiftCode = baseCode.Replace(
                    "namespace Demo.Analysis\r\n{",
                    "namespace Demo.Analysis\r\n{\r\n    public sealed class TokenShifterDummy\r\n    {\r\n        public int DummyField;\r\n        public string DummyMethod(int a) => (a + 42).ToString();\r\n    }\r\n");
            }

            var oneEditCode = baseCode.Replace("total += item;", "total += item * 2;");

            var srcA = Path.Combine(workDir, "SampleA.cs");
            var srcShift = Path.Combine(workDir, "SampleShift.cs");
            var srcEdit = Path.Combine(workDir, "SampleEdit.cs");
            var resFile = Path.Combine(workDir, "data.txt");

            await File.WriteAllTextAsync(srcA, baseCode);
            await File.WriteAllTextAsync(srcShift, tokenShiftCode);
            await File.WriteAllTextAsync(srcEdit, oneEditCode);
            await File.WriteAllTextAsync(resFile, "sample-resource-payload-v1");

            var dllA1 = Path.Combine(workDir, "SampleA1.dll");
            var dllA2 = Path.Combine(workDir, "SampleA2.dll");
            var dllShift = Path.Combine(workDir, "SampleShift.dll");
            var dllEdit = Path.Combine(workDir, "SampleEdit.dll");

            // Compile SampleA twice with -deterministic- so MVID/timestamp differ (simulating real non-deterministic builds)
            await MustCompile(cscPath, $"-target:library -optimize+ -deterministic- -resource:\"{resFile}\",Demo.data.txt -out:\"{dllA1}\" {refArgs} \"{srcA}\"");
            await Task.Delay(50);
            await MustCompile(cscPath, $"-target:library -optimize+ -deterministic- -resource:\"{resFile}\",Demo.data.txt -out:\"{dllA2}\" {refArgs} \"{srcA}\"");
            await MustCompile(cscPath, $"-target:library -optimize+ -deterministic- -resource:\"{resFile}\",Demo.data.txt -out:\"{dllShift}\" {refArgs} \"{srcShift}\"");
            await MustCompile(cscPath, $"-target:library -optimize+ -deterministic- -resource:\"{resFile}\",Demo.data.txt -out:\"{dllEdit}\" {refArgs} \"{srcEdit}\"");

            var snapA1 = PrototypeAnalyzer.Analyze(dllA1);
            var snapA2 = PrototypeAnalyzer.Analyze(dllA2);
            var snapShift = PrototypeAnalyzer.Analyze(dllShift);
            var snapEdit = PrototypeAnalyzer.Analyze(dllEdit);

            Console.WriteLine($"SampleA1: SHA256={snapA1.FileHash[..12]}.. MVID={snapA1.Mvid} Methods={snapA1.Methods.Count} Unknown={snapA1.UnknownCount}");
            Console.WriteLine($"SampleA2: SHA256={snapA2.FileHash[..12]}.. MVID={snapA2.Mvid} Methods={snapA2.Methods.Count} Unknown={snapA2.UnknownCount}");

            CompareAndPrint("Case 1: Same source compiled twice (A1 vs A2)", snapA1, snapA2);
            CompareAndPrint("Case 2: Token-order shifted by extra class (A1 vs Shift)", snapA1, snapShift);
            CompareAndPrint("Case 3: Single method body edit (A1 vs Edit)", snapA1, snapEdit);
        }
        finally
        {
            try { Directory.Delete(workDir, recursive: true); } catch { }
        }
    }

    private static void CompareAndPrint(string title, AssemblySnapshot a, AssemblySnapshot b)
    {
        Console.WriteLine($"\n[{title}]");
        Console.WriteLine($"  Binary SHA256 equal: {a.FileHash == b.FileHash}, MVID equal: {a.Mvid == b.Mvid}");

        var added = new List<string>();
        var removed = new List<string>();
        var modified = new List<string>();
        var unchanged = 0;

        foreach (var (key, ma) in a.Methods)
        {
            if (!b.Methods.TryGetValue(key, out var mb))
            {
                removed.Add(key);
            }
            else if (ma.CombinedHash != mb.CombinedHash)
            {
                modified.Add($"{key} (A={ma.CombinedHash[..8]} B={mb.CombinedHash[..8]})");
            }
            else
            {
                unchanged++;
            }
        }
        foreach (var key in b.Methods.Keys)
        {
            if (!a.Methods.ContainsKey(key)) added.Add(key);
        }

        Console.WriteLine($"  Logical Methods: Unchanged={unchanged}, Modified={modified.Count}, Added={added.Count}, Removed={removed.Count}");
        foreach (var m in modified) Console.WriteLine($"    [MODIFIED] {m}");
        foreach (var m in added) Console.WriteLine($"    [ADDED]    {m}");
        foreach (var m in removed) Console.WriteLine($"    [REMOVED]  {m}");
    }

    private static async Task MustCompile(string cscPath, string args)
    {
        var r = await NetModuleSpike.RunDotnetCscAsync(cscPath, args);
        if (r.ExitCode != 0) throw new InvalidOperationException($"csc failed ({r.ExitCode}):\n{r.Output}");
    }
}

internal sealed record MethodNormalizedInfo(string LogicalKey, string CombinedHash, bool IsUnknown, string? OwnerSourceMethod);
internal sealed record AssemblySnapshot(
    string FilePath,
    string FileHash,
    Guid Mvid,
    Dictionary<string, MethodNormalizedInfo> Methods,
    int UnknownCount,
    int RawMethodCount);

internal static class PrototypeAnalyzer
{
    public static AssemblySnapshot Analyze(string path)
    {
        var bytes = File.ReadAllBytes(path);
        var fileHash = Convert.ToHexString(SHA256.HashData(bytes));

        using var ms = new MemoryStream(bytes, writable: false);
        using var pe = new PEReader(ms);
        if (!pe.HasMetadata)
        {
            return new AssemblySnapshot(path, fileHash, Guid.Empty, new(), 0, 0);
        }

        var mr = pe.GetMetadataReader();
        var mvid = mr.GetGuid(mr.GetModuleDefinition().Mvid);
        var tokenCache = new Dictionary<int, string>(4096);

        // Map compiler-generated state machines back to their source methods via AsyncStateMachineAttribute / IteratorStateMachineAttribute
        var stateMachineTypeToOwner = new Dictionary<string, string>(StringComparer.Ordinal);
        var rawMethods = new List<(string DeclType, string MethodKey, string IlHash, bool IsUnknown, bool IsCompilerGenType, string? StateMachineTarget)>();

        foreach (var th in mr.TypeDefinitions)
        {
            var td = mr.GetTypeDefinition(th);
            var typeFullName = GetTypeDefFullName(mr, th);
            if (typeFullName == "<Module>") continue;
            var isCompilerGenType = HasAttribute(mr, td.GetCustomAttributes(), "System.Runtime.CompilerServices.CompilerGeneratedAttribute");

            foreach (var mh in td.GetMethods())
            {
                var md = mr.GetMethodDefinition(mh);
                var methodName = mr.GetString(md.Name);
                var sig = DecodeMethodSignature(mr, md.Signature);
                var genCount = md.GetGenericParameters().Count;
                var methodKey = $"{typeFullName}::{methodName}`{genCount}{sig}";

                var smTarget = TryGetStateMachineTypeName(mr, md.GetCustomAttributes());
                if (smTarget != null)
                {
                    stateMachineTypeToOwner[smTarget] = methodKey;
                }

                string ilHash;
                bool isUnknown = false;
                if (md.RelativeVirtualAddress == 0)
                {
                    ilHash = "NO_BODY";
                }
                else
                {
                    try
                    {
                        var body = pe.GetMethodBody(md.RelativeVirtualAddress);
                        var normalized = NormalizedIlEncoder.Encode(mr, body, tokenCache);
                        ilHash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(normalized)));
                    }
                    catch
                    {
                        ilHash = "UNKNOWN";
                        isUnknown = true;
                    }
                }

                rawMethods.Add((typeFullName, methodKey, ilHash, isUnknown, isCompilerGenType, smTarget));
            }
        }

        // Fold state machine methods into their source method hash; keep non-attributed compiler-gen methods independently
        var foldedParts = new Dictionary<string, List<string>>(StringComparer.Ordinal);
        var unknownFlags = new Dictionary<string, bool>(StringComparer.Ordinal);

        foreach (var item in rawMethods)
        {
            string targetKey;
            if (item.IsCompilerGenType && stateMachineTypeToOwner.TryGetValue(item.DeclType, out var owner))
            {
                targetKey = owner;
            }
            else if (item.IsCompilerGenType && item.DeclType.Contains("<>c", StringComparison.Ordinal))
            {
                // Level-2 attribution: keep compiler-generated closure independently normalized without display-class numeric drift if possible
                targetKey = item.MethodKey;
            }
            else
            {
                targetKey = item.MethodKey;
            }

            if (!foldedParts.TryGetValue(targetKey, out var list))
            {
                list = new List<string>();
                foldedParts[targetKey] = list;
            }
            list.Add(item.IlHash);
            if (item.IsUnknown) unknownFlags[targetKey] = true;
        }

        var result = new Dictionary<string, MethodNormalizedInfo>(StringComparer.Ordinal);
        int unknownCount = 0;
        foreach (var (key, parts) in foldedParts)
        {
            parts.Sort(StringComparer.Ordinal);
            var combined = parts.Count == 1
                ? parts[0]
                : Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(string.Join("|", parts))));
            var isUnk = unknownFlags.GetValueOrDefault(key);
            if (isUnk) unknownCount++;
            result[key] = new MethodNormalizedInfo(key, combined, isUnk, null);
        }

        return new AssemblySnapshot(path, fileHash, mvid, result, unknownCount, rawMethods.Count);
    }

    private static bool HasAttribute(MetadataReader mr, CustomAttributeHandleCollection attrs, string attrFullName)
    {
        foreach (var ah in attrs)
        {
            var ca = mr.GetCustomAttribute(ah);
            var ctorType = GetCtorDeclaringType(mr, ca.Constructor);
            if (ctorType == attrFullName) return true;
        }
        return false;
    }

    private static string? TryGetStateMachineTypeName(MetadataReader mr, CustomAttributeHandleCollection attrs)
    {
        foreach (var ah in attrs)
        {
            var ca = mr.GetCustomAttribute(ah);
            var ctorType = GetCtorDeclaringType(mr, ca.Constructor);
            if (ctorType is "System.Runtime.CompilerServices.AsyncStateMachineAttribute"
                or "System.Runtime.CompilerServices.IteratorStateMachineAttribute"
                or "System.Runtime.CompilerServices.AsyncIteratorStateMachineAttribute")
            {
                var blob = mr.GetBlobReader(ca.Value);
                if (blob.Length >= 4 && blob.ReadUInt16() == 0x0001)
                {
                    var serialized = blob.ReadSerializedString();
                    if (!string.IsNullOrEmpty(serialized))
                    {
                        var comma = serialized.IndexOf(',');
                        return comma > 0 ? serialized[..comma].Trim() : serialized.Trim();
                    }
                }
            }
        }
        return null;
    }

    private static string GetCtorDeclaringType(MetadataReader mr, EntityHandle ctor)
    {
        return ctor.Kind switch
        {
            HandleKind.MemberReference => GetEntityFullName(mr, mr.GetMemberReference((MemberReferenceHandle)ctor).Parent),
            HandleKind.MethodDefinition => GetTypeDefFullName(mr, mr.GetMethodDefinition((MethodDefinitionHandle)ctor).GetDeclaringType()),
            _ => ""
        };
    }

    internal static string GetTypeDefFullName(MetadataReader mr, TypeDefinitionHandle handle)
    {
        var td = mr.GetTypeDefinition(handle);
        var name = mr.GetString(td.Name);
        var ns = mr.GetString(td.Namespace);
        var decl = td.GetDeclaringType();
        if (!decl.IsNil)
        {
            return $"{GetTypeDefFullName(mr, decl)}+{name}";
        }
        return string.IsNullOrEmpty(ns) ? name : $"{ns}.{name}";
    }

    internal static string GetEntityFullName(MetadataReader mr, EntityHandle handle)
    {
        if (handle.IsNil) return "<nil>";
        switch (handle.Kind)
        {
            case HandleKind.TypeDefinition:
                return GetTypeDefFullName(mr, (TypeDefinitionHandle)handle);
            case HandleKind.TypeReference:
            {
                var tr = mr.GetTypeReference((TypeReferenceHandle)handle);
                var name = mr.GetString(tr.Name);
                var ns = mr.GetString(tr.Namespace);
                var scope = tr.ResolutionScope;
                if (scope.Kind == HandleKind.TypeReference)
                    return $"{GetEntityFullName(mr, scope)}+{name}";
                var scopePrefix = scope.Kind == HandleKind.AssemblyReference
                    ? $"[{mr.GetString(mr.GetAssemblyReference((AssemblyReferenceHandle)scope).Name)}]"
                    : "";
                return string.IsNullOrEmpty(ns) ? $"{scopePrefix}{name}" : $"{scopePrefix}{ns}.{name}";
            }
            case HandleKind.TypeSpecification:
            {
                var ts = mr.GetTypeSpecification((TypeSpecificationHandle)handle);
                return ts.DecodeSignature(SimpleTypeProvider.Instance, default);
            }
            case HandleKind.MethodDefinition:
            {
                var md = mr.GetMethodDefinition((MethodDefinitionHandle)handle);
                var dt = GetTypeDefFullName(mr, md.GetDeclaringType());
                return $"{dt}::{mr.GetString(md.Name)}{DecodeMethodSignature(mr, md.Signature)}";
            }
            case HandleKind.MemberReference:
            {
                var mref = mr.GetMemberReference((MemberReferenceHandle)handle);
                var parent = GetEntityFullName(mr, mref.Parent);
                var name = mr.GetString(mref.Name);
                var kind = mref.GetKind();
                var sig = kind == MemberReferenceKind.Method
                    ? DecodeMethodSignature(mr, mref.Signature)
                    : ":" + mref.DecodeFieldSignature(SimpleTypeProvider.Instance, default);
                return $"{parent}::{name}{sig}";
            }
            case HandleKind.MethodSpecification:
            {
                var ms = mr.GetMethodSpecification((MethodSpecificationHandle)handle);
                var m = GetEntityFullName(mr, ms.Method);
                var inst = ms.DecodeSignature(SimpleTypeProvider.Instance, default);
                return $"{m}<{string.Join(",", inst)}>";
            }
            case HandleKind.FieldDefinition:
            {
                var fd = mr.GetFieldDefinition((FieldDefinitionHandle)handle);
                var dt = GetTypeDefFullName(mr, fd.GetDeclaringType());
                var ftype = fd.DecodeSignature(SimpleTypeProvider.Instance, default);
                return $"{dt}::{mr.GetString(fd.Name)}:{ftype}";
            }
            case HandleKind.StandaloneSignature:
            {
                var ss = mr.GetStandaloneSignature((StandaloneSignatureHandle)handle);
                if (ss.GetKind() == StandaloneSignatureKind.Method)
                    return DecodeMethodSignature(mr, ss.Signature);
                return "LOCAL_SIG";
            }
            default:
                return $"<{handle.Kind}>";
        }
    }

    internal static string DecodeMethodSignature(MetadataReader mr, BlobHandle sigHandle)
    {
        var reader = mr.GetBlobReader(sigHandle);
        var decoder = new SignatureDecoder<string, object?>(SimpleTypeProvider.Instance, mr, null);
        var sig = decoder.DecodeMethodSignature(ref reader);
        return $"({string.Join(",", sig.ParameterTypes)}):{sig.ReturnType}";
    }
}

internal sealed class SimpleTypeProvider : ISignatureTypeProvider<string, object?>
{
    public static readonly SimpleTypeProvider Instance = new();
    public string GetArrayType(string elementType, ArrayShape shape) => $"{elementType}[rank={shape.Rank}]";
    public string GetByReferenceType(string elementType) => $"{elementType}&";
    public string GetFunctionPointerType(MethodSignature<string> signature) => $"fn({string.Join(",", signature.ParameterTypes)}):{signature.ReturnType}";
    public string GetGenericInstantiation(string genericType, ImmutableArray<string> typeArguments) => $"{genericType}<{string.Join(",", typeArguments)}>";
    public string GetGenericMethodParameter(object? genericContext, int index) => $"!!{index}";
    public string GetGenericTypeParameter(object? genericContext, int index) => $"!{index}";
    public string GetModifiedType(string modifier, string unmodifiedType, bool isRequired) => $"{unmodifiedType}{(isRequired ? " modreq" : " modopt")}({modifier})";
    public string GetPinnedType(string elementType) => $"pinned {elementType}";
    public string GetPointerType(string elementType) => $"{elementType}*";
    public string GetPrimitiveType(PrimitiveTypeCode typeCode) => typeCode.ToString();
    public string GetSZArrayType(string elementType) => $"{elementType}[]";
    public string GetTypeFromDefinition(MetadataReader reader, TypeDefinitionHandle handle, byte rawTypeKind) => PrototypeAnalyzer.GetTypeDefFullName(reader, handle);
    public string GetTypeFromReference(MetadataReader reader, TypeReferenceHandle handle, byte rawTypeKind) => PrototypeAnalyzer.GetEntityFullName(reader, handle);
    public string GetTypeFromSpecification(MetadataReader reader, object? genericContext, TypeSpecificationHandle handle, byte rawTypeKind) => PrototypeAnalyzer.GetEntityFullName(reader, handle);
}

internal static class NormalizedIlEncoder
{
    private enum OperandKind : byte
    {
        None,
        I1, U1, I2, U2, I4, I8, R4, R8,
        BrS, Br, Switch,
        Token, String, Sig
    }

    private sealed record Instruction(int Offset, ushort OpCode, OperandKind Kind, string? DirectOperand, int[]? BranchTargets);

    public static string Encode(MetadataReader mr, MethodBodyBlock body, Dictionary<int, string> tokenCache)
    {
        var sb = new StringBuilder(512);
        sb.Append("INITLOCALS=").Append(body.LocalVariablesInitialized ? '1' : '0').Append(';');

        // Local signature
        if (!body.LocalSignature.IsNil)
        {
            int localTok = MetadataTokens.GetToken(body.LocalSignature);
            if (!tokenCache.TryGetValue(localTok, out var localStr))
            {
                var ss = mr.GetStandaloneSignature(body.LocalSignature);
                var locals = ss.DecodeLocalSignature(SimpleTypeProvider.Instance, null);
                localStr = string.Join(",", locals);
                tokenCache[localTok] = localStr;
            }
            sb.Append("LOCALS=[").Append(localStr).Append("];");
        }

        // Decode IL stream into instruction list + offset->index map
        var il = body.GetILBytes() ?? Array.Empty<byte>();
        var instructions = new List<Instruction>(il.Length / 2 + 4);
        var offsetToIndex = new Dictionary<int, int>(il.Length / 2 + 4);

        int pos = 0;
        while (pos < il.Length)
        {
            int start = pos;
            ushort op = il[pos++];
            if (op == 0xFE)
            {
                if (pos >= il.Length) throw new BadImageFormatException("Truncated 0xFE opcode");
                op = (ushort)(0xFE00 | il[pos++]);
            }

            var kind = GetOperandKind(op);
            string? operandText = null;
            int[]? targets = null;

            switch (kind)
            {
                case OperandKind.None:
                    break;
                case OperandKind.I1:
                    operandText = ((sbyte)il[pos]).ToString(CultureInfo.InvariantCulture);
                    pos += 1;
                    break;
                case OperandKind.U1:
                    operandText = il[pos].ToString(CultureInfo.InvariantCulture);
                    pos += 1;
                    break;
                case OperandKind.I2:
                    operandText = BinaryPrimitives.ReadInt16LittleEndian(il.AsSpan(pos, 2)).ToString(CultureInfo.InvariantCulture);
                    pos += 2;
                    break;
                case OperandKind.U2:
                    operandText = BinaryPrimitives.ReadUInt16LittleEndian(il.AsSpan(pos, 2)).ToString(CultureInfo.InvariantCulture);
                    pos += 2;
                    break;
                case OperandKind.I4:
                    operandText = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4)).ToString(CultureInfo.InvariantCulture);
                    pos += 4;
                    break;
                case OperandKind.I8:
                    operandText = BinaryPrimitives.ReadInt64LittleEndian(il.AsSpan(pos, 8)).ToString(CultureInfo.InvariantCulture);
                    pos += 8;
                    break;
                case OperandKind.R4:
                {
                    var bits = BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4));
                    operandText = $"r4:0x{bits:X8}";
                    pos += 4;
                    break;
                }
                case OperandKind.R8:
                {
                    var bits = BinaryPrimitives.ReadUInt64LittleEndian(il.AsSpan(pos, 8));
                    operandText = $"r8:0x{bits:X16}";
                    pos += 8;
                    break;
                }
                case OperandKind.BrS:
                {
                    int delta = (sbyte)il[pos];
                    pos += 1;
                    targets = new[] { pos + delta };
                    break;
                }
                case OperandKind.Br:
                {
                    int delta = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                    pos += 4;
                    targets = new[] { pos + delta };
                    break;
                }
                case OperandKind.Switch:
                {
                    uint count = BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4));
                    pos += 4;
                    int baseOffset = pos + (int)count * 4;
                    targets = new int[count];
                    for (int i = 0; i < count; i++)
                    {
                        int delta = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        pos += 4;
                        targets[i] = baseOffset + delta;
                    }
                    break;
                }
                case OperandKind.String:
                {
                    int token = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                    pos += 4;
                    var handle = System.Reflection.Metadata.Ecma335.MetadataTokens.UserStringHandle(token & 0x00FFFFFF);
                    operandText = "str:" + mr.GetUserString(handle);
                    break;
                }
                case OperandKind.Token:
                case OperandKind.Sig:
                {
                    int token = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                    pos += 4;
                    if (!tokenCache.TryGetValue(token, out operandText))
                    {
                        var handle = MetadataTokens.EntityHandle(token);
                        operandText = PrototypeAnalyzer.GetEntityFullName(mr, handle);
                        tokenCache[token] = operandText;
                    }
                    break;
                }
            }

            offsetToIndex[start] = instructions.Count;
            instructions.Add(new Instruction(start, op, kind, operandText, targets));
        }

        // Emit normalized instruction stream using instruction indices for branches
        for (int i = 0; i < instructions.Count; i++)
        {
            var inst = instructions[i];
            // Canonicalize short-form branches to long-form opcodes so branch distance differences don't create false diffs
            ushort canonicalOp = CanonicalizeShortBranch(inst.OpCode);
            sb.Append(canonicalOp.ToString("X4")).Append(':');
            if (inst.BranchTargets != null)
            {
                for (int t = 0; t < inst.BranchTargets.Length; t++)
                {
                    if (t > 0) sb.Append(',');
                    int targetOff = inst.BranchTargets[t];
                    sb.Append(offsetToIndex.TryGetValue(targetOff, out var idx) ? $"I{idx}" : $"OFF{targetOff}");
                }
            }
            else if (inst.DirectOperand != null)
            {
                sb.Append(inst.DirectOperand);
            }
            sb.Append('\n');
        }

        // Exception handling regions (normalized to instruction indices)
        foreach (var eh in body.ExceptionRegions)
        {
            sb.Append("EH:")
              .Append(eh.Kind).Append(':')
              .Append(MapOffset(offsetToIndex, eh.TryOffset)).Append("..")
              .Append(MapOffset(offsetToIndex, eh.TryOffset + eh.TryLength)).Append('|')
              .Append(MapOffset(offsetToIndex, eh.HandlerOffset)).Append("..")
              .Append(MapOffset(offsetToIndex, eh.HandlerOffset + eh.HandlerLength));
            if (eh.Kind == ExceptionRegionKind.Catch)
                sb.Append('|').Append(PrototypeAnalyzer.GetEntityFullName(mr, eh.CatchType));
            else if (eh.Kind == ExceptionRegionKind.Filter)
                sb.Append("|F:").Append(MapOffset(offsetToIndex, eh.FilterOffset));
            sb.Append('\n');
        }

        return sb.ToString();
    }

    private static string MapOffset(Dictionary<int, int> map, int offset) =>
        map.TryGetValue(offset, out var idx) ? $"I{idx}" : $"E{offset}";

    private static ushort CanonicalizeShortBranch(ushort op) => op switch
    {
        0x2B => 0x38, // br.s -> br
        0x2C => 0x39, // brfalse.s -> brfalse
        0x2D => 0x3A, // brtrue.s -> brtrue
        0x2E => 0x3B, // beq.s -> beq
        0x2F => 0x3C, // bge.s -> bge
        0x30 => 0x3D, // bgt.s -> bgt
        0x31 => 0x3E, // ble.s -> ble
        0x32 => 0x3F, // blt.s -> blt
        0x33 => 0x40, // bne.un.s -> bne.un
        0x34 => 0x41, // bge.un.s -> bge.un
        0x35 => 0x42, // bgt.un.s -> bgt.un
        0x36 => 0x43, // ble.un.s -> ble.un
        0x37 => 0x44, // blt.un.s -> blt.un
        0xDE => 0xDD, // leave.s -> leave
        _ => op
    };

    private static OperandKind GetOperandKind(ushort op) => op switch
    {
        0x0E or 0x0F or 0x10 or 0x11 or 0x12 or 0x13 => OperandKind.U1, // ldarg.s..stloc.s
        0x1F => OperandKind.I1, // ldc.i4.s
        0x20 => OperandKind.I4, // ldc.i4
        0x21 => OperandKind.I8, // ldc.i8
        0x22 => OperandKind.R4, // ldc.r4
        0x23 => OperandKind.R8, // ldc.r8
        0x27 or 0x28 or 0x6F or 0x70 or 0x71 or 0x73 or 0x74 or 0x75 or 0x79 or 0x7B or 0x7C or 0x7D or 0x7E or 0x7F or 0x80 or 0x81 or 0x8C or 0x8D or 0x8F or 0xA3 or 0xA4 or 0xA5 or 0xC2 or 0xC6 or 0xD0 => OperandKind.Token,
        0x29 => OperandKind.Sig, // calli
        >= 0x2B and <= 0x37 or 0xDE => OperandKind.BrS,
        >= 0x38 and <= 0x44 or 0xDD => OperandKind.Br,
        0x45 => OperandKind.Switch,
        0x72 => OperandKind.String, // ldstr
        0xFE06 or 0xFE07 or 0xFE15 or 0xFE16 or 0xFE1C => OperandKind.Token, // ldftn, ldvirtftn, initobj, constrained., sizeof
        0xFE09 or 0xFE0A or 0xFE0B or 0xFE0C or 0xFE0D or 0xFE0E => OperandKind.U2, // ldarg..stloc
        0xFE12 => OperandKind.U1, // unaligned.
        _ => OperandKind.None
    };
}
