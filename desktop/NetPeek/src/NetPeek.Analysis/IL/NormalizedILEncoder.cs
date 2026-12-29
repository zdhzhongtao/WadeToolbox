using System.Buffers.Binary;
using System.Globalization;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Security.Cryptography;
using System.Text;
using NetPeek.Analysis.Metadata;
using NetPeek.Core.Models;

namespace NetPeek.Analysis.IL;

public sealed record NormalizedILResult(
    string? NormalizedHash,
    AnalysisConfidence Confidence,
    string? Diagnostic);

/// <summary>
/// ECMA-335 Normalized IL encoder:
/// - Resolves every Metadata Token (MethodDef/MethodSpec/TypeDef/TypeRef/TypeSpec/MemberRef/FieldDef/StandaloneSignature/UserString)
/// - Normalizes short/long opcodes, branch targets to instruction indices (never raw byte offsets),
///   IEEE-754 float/double exact bit patterns, local variable signatures, InitLocals, and Exception Regions.
/// - Memoizes resolved tokens per module for high throughput.
/// </summary>
public static class NormalizedILEncoder
{
    public const int MaxIlBytes = 16 * 1024 * 1024;
    public const int MaxExceptionRegions = 10_000;

    private enum OperandKind : byte
    {
        None,
        I1, U1, I2, U2, I4, I8, R4, R8,
        BrS, Br, Switch,
        Token, String, Sig
    }

    private readonly record struct DecodedInstruction(
        int Offset,
        ushort OpCode,
        string? DirectOperand,
        int[]? BranchTargets);

    public static NormalizedILResult EncodeAndHash(
        MetadataReader mr,
        MethodBodyBlock body,
        Dictionary<int, string> tokenCache)
    {
        try
        {
            var il = body.GetILBytes();
            if (il is null)
                return new NormalizedILResult(null, AnalysisConfidence.Unknown, "MethodBody returned null IL byte array.");
            if (il.Length > MaxIlBytes)
                return new NormalizedILResult(null, AnalysisConfidence.Unknown, $"IL size {il.Length} exceeds safety limit {MaxIlBytes}.");
            if (body.ExceptionRegions.Length > MaxExceptionRegions)
                return new NormalizedILResult(null, AnalysisConfidence.Unknown, $"Exception region count {body.ExceptionRegions.Length} exceeds safety limit.");

            var sb = new StringBuilder(Math.Min(Math.Max(256, il.Length * 4), 65536));
            sb.Append("INITLOCALS=").Append(body.LocalVariablesInitialized ? '1' : '0').Append(';');

            if (!body.LocalSignature.IsNil)
            {
                int localTok = MetadataTokens.GetToken(body.LocalSignature);
                if (!tokenCache.TryGetValue(localTok, out var localStr))
                {
                    var ss = mr.GetStandaloneSignature(body.LocalSignature);
                    var locals = ss.DecodeLocalSignature(CanonicalTypeProvider.Instance, 0);
                    localStr = string.Join(",", locals);
                    tokenCache[localTok] = localStr;
                }
                sb.Append("LOCALS=[").Append(localStr).Append("];");
            }

            var instructions = new List<DecodedInstruction>(il.Length / 2 + 4);
            var offsetToIndex = new Dictionary<int, int>(il.Length / 2 + 4);
            bool hasUnmappedBranch = false;

            int pos = 0;
            while (pos < il.Length)
            {
                int start = pos;
                ushort op = il[pos++];
                if (op == 0xFE)
                {
                    if (pos >= il.Length)
                        return new NormalizedILResult(null, AnalysisConfidence.Unknown, $"Truncated 0xFE opcode at IL offset 0x{start:X4}.");
                    op = (ushort)(0xFE00 | il[pos++]);
                }

                var kind = GetOperandKind(op);
                string? operandText = null;
                int[]? targets = null;

                switch (kind)
                {
                    case OperandKind.None:
                        (op, operandText) = CanonicalizeZeroArgMacro(op);
                        break;
                    case OperandKind.I1:
                        EnsureRemaining(il, pos, 1, start);
                        operandText = ((sbyte)il[pos]).ToString(CultureInfo.InvariantCulture);
                        pos += 1;
                        op = CanonicalizeShortOperandOp(op);
                        break;
                    case OperandKind.U1:
                        EnsureRemaining(il, pos, 1, start);
                        operandText = il[pos].ToString(CultureInfo.InvariantCulture);
                        pos += 1;
                        op = CanonicalizeShortOperandOp(op);
                        break;
                    case OperandKind.I2:
                        EnsureRemaining(il, pos, 2, start);
                        operandText = BinaryPrimitives.ReadInt16LittleEndian(il.AsSpan(pos, 2)).ToString(CultureInfo.InvariantCulture);
                        pos += 2;
                        break;
                    case OperandKind.U2:
                        EnsureRemaining(il, pos, 2, start);
                        operandText = BinaryPrimitives.ReadUInt16LittleEndian(il.AsSpan(pos, 2)).ToString(CultureInfo.InvariantCulture);
                        pos += 2;
                        break;
                    case OperandKind.I4:
                        EnsureRemaining(il, pos, 4, start);
                        operandText = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4)).ToString(CultureInfo.InvariantCulture);
                        pos += 4;
                        break;
                    case OperandKind.I8:
                        EnsureRemaining(il, pos, 8, start);
                        operandText = BinaryPrimitives.ReadInt64LittleEndian(il.AsSpan(pos, 8)).ToString(CultureInfo.InvariantCulture);
                        pos += 8;
                        break;
                    case OperandKind.R4:
                        EnsureRemaining(il, pos, 4, start);
                        operandText = $"r4:0x{BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4)):X8}";
                        pos += 4;
                        break;
                    case OperandKind.R8:
                        EnsureRemaining(il, pos, 8, start);
                        operandText = $"r8:0x{BinaryPrimitives.ReadUInt64LittleEndian(il.AsSpan(pos, 8)):X16}";
                        pos += 8;
                        break;
                    case OperandKind.BrS:
                        EnsureRemaining(il, pos, 1, start);
                        int deltaS = (sbyte)il[pos];
                        pos += 1;
                        targets = [pos + deltaS];
                        op = CanonicalizeShortBranch(op);
                        break;
                    case OperandKind.Br:
                        EnsureRemaining(il, pos, 4, start);
                        int deltaL = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        pos += 4;
                        targets = [pos + deltaL];
                        break;
                    case OperandKind.Switch:
                        EnsureRemaining(il, pos, 4, start);
                        uint count = BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4));
                        pos += 4;
                        if (count > 1_000_000 || pos + (long)count * 4 > il.Length)
                            return new NormalizedILResult(null, AnalysisConfidence.Unknown, $"Invalid switch target count {count} at IL offset 0x{start:X4}.");
                        int baseOffset = pos + (int)count * 4;
                        targets = new int[count];
                        for (int i = 0; i < count; i++)
                        {
                            int d = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                            pos += 4;
                            targets[i] = baseOffset + d;
                        }
                        break;
                    case OperandKind.String:
                        EnsureRemaining(il, pos, 4, start);
                        int strToken = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        pos += 4;
                        var usHandle = MetadataTokens.UserStringHandle(strToken & 0x00FFFFFF);
                        var literal = mr.GetUserString(usHandle);
                        operandText = $"str({literal.Length}):{literal}";
                        break;
                    case OperandKind.Token:
                    case OperandKind.Sig:
                        EnsureRemaining(il, pos, 4, start);
                        int token = BinaryPrimitives.ReadInt32LittleEndian(il.AsSpan(pos, 4));
                        pos += 4;
                        if (!tokenCache.TryGetValue(token, out operandText))
                        {
                            var handle = MetadataTokens.EntityHandle(token);
                            operandText = MetadataNameHelper.GetEntityFullName(mr, handle);
                            tokenCache[token] = operandText;
                        }
                        break;
                }

                offsetToIndex[start] = instructions.Count;
                instructions.Add(new DecodedInstruction(start, op, operandText, targets));
            }
            // Also map exact end-of-IL offset for EH end bounds
            offsetToIndex[il.Length] = instructions.Count;

            for (int i = 0; i < instructions.Count; i++)
            {
                var inst = instructions[i];
                sb.Append(inst.OpCode.ToString("X4", CultureInfo.InvariantCulture)).Append(':');
                if (inst.BranchTargets is not null)
                {
                    for (int t = 0; t < inst.BranchTargets.Length; t++)
                    {
                        if (t > 0) sb.Append(',');
                        int targetOff = inst.BranchTargets[t];
                        if (offsetToIndex.TryGetValue(targetOff, out var idx))
                            sb.Append('I').Append(idx);
                        else
                        {
                            hasUnmappedBranch = true;
                            sb.Append("BAD").Append(targetOff);
                        }
                    }
                }
                else if (inst.DirectOperand is not null)
                {
                    sb.Append(inst.DirectOperand);
                }
                sb.Append('\n');
            }

            foreach (var eh in body.ExceptionRegions)
            {
                sb.Append("EH:")
                  .Append(eh.Kind).Append(':')
                  .Append(MapEhOffset(offsetToIndex, eh.TryOffset, ref hasUnmappedBranch)).Append("..")
                  .Append(MapEhOffset(offsetToIndex, eh.TryOffset + eh.TryLength, ref hasUnmappedBranch)).Append('|')
                  .Append(MapEhOffset(offsetToIndex, eh.HandlerOffset, ref hasUnmappedBranch)).Append("..")
                  .Append(MapEhOffset(offsetToIndex, eh.HandlerOffset + eh.HandlerLength, ref hasUnmappedBranch));

                if (eh.Kind == ExceptionRegionKind.Catch)
                {
                    int catchTok = MetadataTokens.GetToken(eh.CatchType);
                    if (!tokenCache.TryGetValue(catchTok, out var catchName))
                    {
                        catchName = MetadataNameHelper.GetEntityFullName(mr, eh.CatchType);
                        tokenCache[catchTok] = catchName;
                    }
                    sb.Append('|').Append(catchName);
                }
                else if (eh.Kind == ExceptionRegionKind.Filter)
                {
                    sb.Append("|F:").Append(MapEhOffset(offsetToIndex, eh.FilterOffset, ref hasUnmappedBranch));
                }
                sb.Append('\n');
            }

            if (hasUnmappedBranch)
                return new NormalizedILResult(null, AnalysisConfidence.Unknown, "IL contains branch or exception handler target not aligned to instruction boundary.");

            var hash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(sb.ToString())));
            return new NormalizedILResult(hash, AnalysisConfidence.Normalized, null);
        }
        catch (Exception ex)
        {
            return new NormalizedILResult(null, AnalysisConfidence.Unknown, $"{ex.GetType().Name}: {ex.Message}");
        }
    }

    private static string MapEhOffset(Dictionary<int, int> map, int offset, ref bool hasUnmapped)
    {
        if (map.TryGetValue(offset, out var idx)) return $"I{idx}";
        hasUnmapped = true;
        return $"BAD{offset}";
    }

    private static void EnsureRemaining(byte[] il, int pos, int needed, int start)
    {
        if (pos + needed > il.Length)
            throw new BadImageFormatException($"Truncated IL operand at offset 0x{start:X4}.");
    }

    /// <summary>
    /// Canonicalize zero-operand macro encodings (ldarg.0..3, ldloc.0..3, stloc.0..3, ldc.i4.m1..8)
    /// to their full canonical opcode + literal so minor slot/constant encoding shifts produce zero noise.
    /// </summary>
    private static (ushort Op, string? Operand) CanonicalizeZeroArgMacro(ushort op) => op switch
    {
        0x02 => (0xFE09, "0"), // ldarg.0 -> ldarg 0
        0x03 => (0xFE09, "1"),
        0x04 => (0xFE09, "2"),
        0x05 => (0xFE09, "3"),
        0x06 => (0xFE0C, "0"), // ldloc.0 -> ldloc 0
        0x07 => (0xFE0C, "1"),
        0x08 => (0xFE0C, "2"),
        0x09 => (0xFE0C, "3"),
        0x0A => (0xFE0E, "0"), // stloc.0 -> stloc 0
        0x0B => (0xFE0E, "1"),
        0x0C => (0xFE0E, "2"),
        0x0D => (0xFE0E, "3"),
        0x15 => (0x20, "-1"),  // ldc.i4.m1 -> ldc.i4 -1
        0x16 => (0x20, "0"),
        0x17 => (0x20, "1"),
        0x18 => (0x20, "2"),
        0x19 => (0x20, "3"),
        0x1A => (0x20, "4"),
        0x1B => (0x20, "5"),
        0x1C => (0x20, "6"),
        0x1D => (0x20, "7"),
        0x1E => (0x20, "8"),
        _ => (op, null)
    };

    private static ushort CanonicalizeShortOperandOp(ushort op) => op switch
    {
        0x0E => 0xFE09, // ldarg.s -> ldarg
        0x0F => 0xFE0A, // ldarga.s -> ldarga
        0x10 => 0xFE0B, // starg.s -> starg
        0x11 => 0xFE0C, // ldloc.s -> ldloc
        0x12 => 0xFE0D, // ldloca.s -> ldloca
        0x13 => 0xFE0E, // stloc.s -> stloc
        0x1F => 0x20,   // ldc.i4.s -> ldc.i4
        _ => op
    };

    private static ushort CanonicalizeShortBranch(ushort op) => op switch
    {
        0x2B => 0x38,
        0x2C => 0x39,
        0x2D => 0x3A,
        0x2E => 0x3B,
        0x2F => 0x3C,
        0x30 => 0x3D,
        0x31 => 0x3E,
        0x32 => 0x3F,
        0x33 => 0x40,
        0x34 => 0x41,
        0x35 => 0x42,
        0x36 => 0x43,
        0x37 => 0x44,
        0xDE => 0xDD,
        _ => op
    };

    private static OperandKind GetOperandKind(ushort op) => op switch
    {
        0x0E or 0x0F or 0x10 or 0x11 or 0x12 or 0x13 => OperandKind.U1,
        0x1F => OperandKind.I1,
        0x20 => OperandKind.I4,
        0x21 => OperandKind.I8,
        0x22 => OperandKind.R4,
        0x23 => OperandKind.R8,
        0x27 or 0x28 or 0x6F or 0x70 or 0x71 or 0x73 or 0x74 or 0x75 or 0x79
            or 0x7B or 0x7C or 0x7D or 0x7E or 0x7F or 0x80 or 0x81 or 0x8C
            or 0x8D or 0x8F or 0xA3 or 0xA4 or 0xA5 or 0xC2 or 0xC6 or 0xD0 => OperandKind.Token,
        0x29 => OperandKind.Sig,
        >= 0x2B and <= 0x37 or 0xDE => OperandKind.BrS,
        >= 0x38 and <= 0x44 or 0xDD => OperandKind.Br,
        0x45 => OperandKind.Switch,
        0x72 => OperandKind.String,
        0xFE06 or 0xFE07 or 0xFE15 or 0xFE16 or 0xFE1C => OperandKind.Token,
        0xFE09 or 0xFE0A or 0xFE0B or 0xFE0C or 0xFE0D or 0xFE0E => OperandKind.U2,
        0xFE12 => OperandKind.U1,
        _ => OperandKind.None
    };
}
