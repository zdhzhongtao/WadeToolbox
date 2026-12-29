using System.Collections.Immutable;
using System.Globalization;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Security.Cryptography;
using System.Text;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.Metadata;

internal sealed class CanonicalTypeProvider : ISignatureTypeProvider<string, int>
{
    public const int MaxRecursionDepth = 64;
    public static readonly CanonicalTypeProvider Instance = new();

    private static void GuardDepth(int depth)
    {
        if (depth > MaxRecursionDepth)
            throw new InvalidOperationException($"Metadata type signature recursion depth exceeded {MaxRecursionDepth}.");
    }

    public string GetArrayType(string elementType, ArrayShape shape)
    {
        var sizes = shape.Sizes.Length > 0 ? string.Join(",", shape.Sizes) : "";
        var bounds = shape.LowerBounds.Length > 0 ? string.Join(",", shape.LowerBounds) : "";
        return $"{elementType}[rank={shape.Rank};s={sizes};lb={bounds}]";
    }

    public string GetByReferenceType(string elementType) => $"{elementType}&";

    public string GetFunctionPointerType(MethodSignature<string> signature)
    {
        var req = signature.RequiredParameterCount;
        var paramList = FormatParametersWithVarArg(signature.ParameterTypes, req, signature.Header.CallingConvention);
        return $"fn<{signature.Header.CallingConvention}>({paramList}):{signature.ReturnType}";
    }

    public string GetGenericInstantiation(string genericType, ImmutableArray<string> typeArguments)
        => $"{genericType}<{string.Join(",", typeArguments)}>";

    public string GetGenericMethodParameter(int genericContext, int index) => $"!!{index}";

    public string GetGenericTypeParameter(int genericContext, int index) => $"!{index}";

    public string GetModifiedType(string modifier, string unmodifiedType, bool isRequired)
        => $"{unmodifiedType}{(isRequired ? " modreq" : " modopt")}({modifier})";

    public string GetPinnedType(string elementType) => $"pinned {elementType}";

    public string GetPointerType(string elementType) => $"{elementType}*";

    public string GetPrimitiveType(PrimitiveTypeCode typeCode) => typeCode.ToString();

    public string GetSZArrayType(string elementType) => $"{elementType}[]";

    public string GetTypeFromDefinition(MetadataReader reader, TypeDefinitionHandle handle, byte rawTypeKind)
    {
        GuardDepth(0);
        return MetadataNameHelper.GetTypeDefFullName(reader, handle);
    }

    public string GetTypeFromReference(MetadataReader reader, TypeReferenceHandle handle, byte rawTypeKind)
    {
        GuardDepth(0);
        return MetadataNameHelper.GetEntityFullName(reader, handle, depth: 1);
    }

    public string GetTypeFromSpecification(MetadataReader reader, int genericContext, TypeSpecificationHandle handle, byte rawTypeKind)
    {
        GuardDepth(genericContext + 1);
        var ts = reader.GetTypeSpecification(handle);
        return ts.DecodeSignature(this, genericContext + 1);
    }

    internal static string FormatParametersWithVarArg(
        ImmutableArray<string> parameterTypes,
        int requiredParameterCount,
        SignatureCallingConvention callingConvention)
    {
        if (callingConvention != SignatureCallingConvention.VarArgs || requiredParameterCount >= parameterTypes.Length)
            return string.Join(",", parameterTypes);

        var sb = new StringBuilder();
        for (int i = 0; i < parameterTypes.Length; i++)
        {
            if (i == requiredParameterCount)
            {
                if (i > 0) sb.Append(',');
                sb.Append("...,");
            }
            else if (i > 0)
            {
                sb.Append(',');
            }
            sb.Append(parameterTypes[i]);
        }
        return sb.ToString();
    }
}

internal static class MetadataNameHelper
{
    public static string GetTypeDefFullName(MetadataReader mr, TypeDefinitionHandle handle, int depth = 0)
    {
        if (depth > CanonicalTypeProvider.MaxRecursionDepth)
            throw new InvalidOperationException("TypeDefinition nesting depth exceeded safety limit.");

        var td = mr.GetTypeDefinition(handle);
        var name = mr.GetString(td.Name);
        var ns = mr.GetString(td.Namespace);
        var decl = td.GetDeclaringType();
        if (!decl.IsNil)
            return $"{GetTypeDefFullName(mr, decl, depth + 1)}+{name}";

        return string.IsNullOrEmpty(ns) ? name : $"{ns}.{name}";
    }

    public static string GetEntityFullName(MetadataReader mr, EntityHandle handle, int depth = 0)
    {
        if (depth > CanonicalTypeProvider.MaxRecursionDepth)
            throw new InvalidOperationException("EntityHandle resolution recursion depth exceeded safety limit.");
        if (handle.IsNil) return "<nil>";

        switch (handle.Kind)
        {
            case HandleKind.TypeDefinition:
                return GetTypeDefFullName(mr, (TypeDefinitionHandle)handle, depth + 1);

            case HandleKind.TypeReference:
            {
                var tr = mr.GetTypeReference((TypeReferenceHandle)handle);
                var name = mr.GetString(tr.Name);
                var ns = mr.GetString(tr.Namespace);
                var scope = tr.ResolutionScope;
                if (scope.Kind == HandleKind.TypeReference)
                    return $"{GetEntityFullName(mr, scope, depth + 1)}+{name}";

                string scopePrefix = scope.Kind switch
                {
                    HandleKind.AssemblyReference => $"[{mr.GetString(mr.GetAssemblyReference((AssemblyReferenceHandle)scope).Name)}]",
                    HandleKind.ModuleReference => $"[mod:{mr.GetString(mr.GetModuleReference((ModuleReferenceHandle)scope).Name)}]",
                    _ => ""
                };
                return string.IsNullOrEmpty(ns) ? $"{scopePrefix}{name}" : $"{scopePrefix}{ns}.{name}";
            }

            case HandleKind.TypeSpecification:
            {
                var ts = mr.GetTypeSpecification((TypeSpecificationHandle)handle);
                return ts.DecodeSignature(CanonicalTypeProvider.Instance, depth + 1);
            }

            case HandleKind.MethodDefinition:
            {
                var md = mr.GetMethodDefinition((MethodDefinitionHandle)handle);
                var dt = GetTypeDefFullName(mr, md.GetDeclaringType(), depth + 1);
                var genCount = md.GetGenericParameters().Count;
                return $"{dt}::{mr.GetString(md.Name)}`{genCount}{DecodeMethodSignature(mr, md.Signature, depth + 1)}";
            }

            case HandleKind.MemberReference:
            {
                var mref = mr.GetMemberReference((MemberReferenceHandle)handle);
                var parent = GetEntityFullName(mr, mref.Parent, depth + 1);
                var name = mr.GetString(mref.Name);
                var kind = mref.GetKind();
                var sig = kind == MemberReferenceKind.Method
                    ? DecodeMethodSignature(mr, mref.Signature, depth + 1)
                    : ":" + mref.DecodeFieldSignature(CanonicalTypeProvider.Instance, depth + 1);
                return $"{parent}::{name}{sig}";
            }

            case HandleKind.MethodSpecification:
            {
                var ms = mr.GetMethodSpecification((MethodSpecificationHandle)handle);
                var m = GetEntityFullName(mr, ms.Method, depth + 1);
                var inst = ms.DecodeSignature(CanonicalTypeProvider.Instance, depth + 1);
                return $"{m}<{string.Join(",", inst)}>";
            }

            case HandleKind.FieldDefinition:
            {
                var fd = mr.GetFieldDefinition((FieldDefinitionHandle)handle);
                var dt = GetTypeDefFullName(mr, fd.GetDeclaringType(), depth + 1);
                var ftype = fd.DecodeSignature(CanonicalTypeProvider.Instance, depth + 1);
                return $"{dt}::{mr.GetString(fd.Name)}:{ftype}";
            }

            case HandleKind.StandaloneSignature:
            {
                var ss = mr.GetStandaloneSignature((StandaloneSignatureHandle)handle);
                if (ss.GetKind() == StandaloneSignatureKind.Method)
                    return "sig:" + DecodeMethodSignature(mr, ss.Signature, depth + 1);
                var locals = ss.DecodeLocalSignature(CanonicalTypeProvider.Instance, depth + 1);
                return "locals:[" + string.Join(",", locals) + "]";
            }

            default:
                return $"<{handle.Kind}>";
        }
    }

    public static string DecodeMethodSignature(MetadataReader mr, BlobHandle sigHandle, int depth = 0)
    {
        var reader = mr.GetBlobReader(sigHandle);
        var decoder = new SignatureDecoder<string, int>(CanonicalTypeProvider.Instance, mr, depth + 1);
        var sig = decoder.DecodeMethodSignature(ref reader);
        var cc = sig.Header.CallingConvention != SignatureCallingConvention.Default
            ? $"[{sig.Header.CallingConvention}]"
            : "";
        var inst = sig.Header.IsInstance ? "instance " : "";
        var paramList = CanonicalTypeProvider.FormatParametersWithVarArg(
            sig.ParameterTypes, sig.RequiredParameterCount, sig.Header.CallingConvention);
        return $"{cc}({inst}{paramList}):{sig.ReturnType}";
    }

    public static MethodSignature<string> DecodeMethodSignatureStruct(MetadataReader mr, BlobHandle sigHandle)
    {
        var reader = mr.GetBlobReader(sigHandle);
        var decoder = new SignatureDecoder<string, int>(CanonicalTypeProvider.Instance, mr, 0);
        return decoder.DecodeMethodSignature(ref reader);
    }

    public static string? DecodeConstant(MetadataReader mr, ConstantHandle handle)
    {
        if (handle.IsNil) return null;
        var c = mr.GetConstant(handle);
        var br = mr.GetBlobReader(c.Value);
        return c.TypeCode switch
        {
            ConstantTypeCode.Boolean => br.ReadBoolean().ToString(),
            ConstantTypeCode.Char => DecodeCharSafe(br),
            ConstantTypeCode.SByte => br.ReadSByte().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.Byte => br.ReadByte().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.Int16 => br.ReadInt16().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.UInt16 => br.ReadUInt16().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.Int32 => br.ReadInt32().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.UInt32 => br.ReadUInt32().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.Int64 => br.ReadInt64().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.UInt64 => br.ReadUInt64().ToString(CultureInfo.InvariantCulture),
            ConstantTypeCode.Single => $"r4:0x{BitConverter.SingleToUInt32Bits(br.ReadSingle()):X8}",
            ConstantTypeCode.Double => $"r8:0x{BitConverter.DoubleToUInt64Bits(br.ReadDouble()):X16}",
            ConstantTypeCode.String => br.ReadUTF16(br.Length),
            ConstantTypeCode.NullReference => "null",
            _ => $"<{c.TypeCode}:{Convert.ToHexString(mr.GetBlobBytes(c.Value))}>"
        };
    }

    public static string DecodeCharSafe(BlobReader br)
    {
        var ch = br.ReadChar();
        return $"char:0x{(ushort)ch:X4}";
    }

    public static IReadOnlyList<CustomAttributeModel> ReadCustomAttributes(MetadataReader mr, CustomAttributeHandleCollection handles)
    {
        if (handles.Count == 0) return Array.Empty<CustomAttributeModel>();
        var list = new List<CustomAttributeModel>(handles.Count);
        foreach (var ah in handles)
        {
            try
            {
                var ca = mr.GetCustomAttribute(ah);
                var attrType = GetCtorDeclaringType(mr, ca.Constructor);
                var rawBytes = ca.Value.IsNil ? Array.Empty<byte>() : mr.GetBlobBytes(ca.Value);
                var rawHash = Convert.ToHexString(SHA256.HashData(rawBytes));
                var preview = TryFormatAttributePreview(mr, ca);
                list.Add(new CustomAttributeModel(attrType, preview, rawHash));
            }
            catch (Exception ex)
            {
                list.Add(new CustomAttributeModel("<UnreadableAttribute>", ex.Message, "ERROR"));
            }
        }
        list.Sort((a, b) =>
        {
            var cmp = string.CompareOrdinal(a.AttributeType, b.AttributeType);
            return cmp != 0 ? cmp : string.CompareOrdinal(a.RawValueHash, b.RawValueHash);
        });
        return list;
    }

    public static string GetCtorDeclaringType(MetadataReader mr, EntityHandle ctor)
    {
        return ctor.Kind switch
        {
            HandleKind.MemberReference => GetEntityFullName(mr, mr.GetMemberReference((MemberReferenceHandle)ctor).Parent),
            HandleKind.MethodDefinition => GetTypeDefFullName(mr, mr.GetMethodDefinition((MethodDefinitionHandle)ctor).GetDeclaringType()),
            _ => "<unknown>"
        };
    }

    private static string TryFormatAttributePreview(MetadataReader mr, CustomAttribute ca)
    {
        if (ca.Value.IsNil) return "";
        try
        {
            var br = mr.GetBlobReader(ca.Value);
            if (br.Length < 2 || br.ReadUInt16() != 0x0001)
                return Convert.ToHexString(mr.GetBlobBytes(ca.Value));

            // Attempt reading first serialized string if present (covers TargetFramework, AssemblyInformationalVersion, ExtensionOf, etc.)
            var bytes = mr.GetBlobBytes(ca.Value);
            return $"blob:{Convert.ToHexString(bytes)}";
        }
        catch
        {
            return "<blob>";
        }
    }

    public static string StripAssemblyPrefix(string fullName)
    {
        if (fullName.StartsWith('['))
        {
            int end = fullName.IndexOf(']');
            if (end > 0 && end + 1 < fullName.Length)
                return fullName[(end + 1)..];
        }
        return fullName;
    }

    public static string? TryReadFirstAttributeString(MetadataReader mr, CustomAttributeHandleCollection handles, string targetAttrFullName)
    {
        foreach (var ah in handles)
        {
            try
            {
                var ca = mr.GetCustomAttribute(ah);
                if (StripAssemblyPrefix(GetCtorDeclaringType(mr, ca.Constructor)) != targetAttrFullName) continue;
                if (ca.Value.IsNil) continue;
                var br = mr.GetBlobReader(ca.Value);
                if (br.Length >= 4 && br.ReadUInt16() == 0x0001)
                {
                    return br.ReadSerializedString();
                }
            }
            catch
            {
                // Ignore malformed single attribute
            }
        }
        return null;
    }

    public static string ComputePublicKeyToken(byte[] publicKeyOrToken, bool isFullPublicKey)
    {
        if (publicKeyOrToken.Length == 0) return "null";
        if (!isFullPublicKey && publicKeyOrToken.Length == 8)
            return Convert.ToHexString(publicKeyOrToken).ToLowerInvariant();

        // ECMA-335 PublicKeyToken is the last 8 bytes of SHA-1 of the full public key, reversed
#pragma warning disable CA5350 // Required by ECMA-335 strong-name PublicKeyToken specification
        var hash = SHA1.HashData(publicKeyOrToken);
#pragma warning restore CA5350
        var token = new byte[8];
        for (int i = 0; i < 8; i++)
            token[i] = hash[hash.Length - 1 - i];
        return Convert.ToHexString(token).ToLowerInvariant();
    }
}
