using System.Buffers.Binary;

namespace NetPeek.Analysis.IL;

/// <summary>
/// ECMA-335 instruction operand encodings shared across IL normalization,
/// static reference indexing, and Dataverse static usage extraction.
/// </summary>
public enum IlOperandKind : byte
{
    None,
    I1,
    U1,
    I2,
    U2,
    I4,
    I8,
    R4,
    R8,
    BrS,
    Br,
    Switch,
    Token,
    String,
    Sig
}

/// <summary>
/// Shared ECMA-335 Partition III opcode operand lookup table.
/// Includes two-byte prefix opcodes such as <c>0xFE19</c> (<c>no.</c>, 1-byte U1)
/// while keeping <c>0xFE1D</c> (<c>refanytype</c>) as 0-byte <see cref="IlOperandKind.None"/>,
/// <c>0x00C2</c> (<c>refanyval</c>) and <c>0x00C6</c> (<c>mkrefany</c>) as 4-byte tokens.
/// </summary>
public static class Ecma335OpCodeTable
{
    public static IlOperandKind GetOperandKind(ushort op) => op switch
    {
        0x0E or 0x0F or 0x10 or 0x11 or 0x12 or 0x13 => IlOperandKind.U1,
        0x1F => IlOperandKind.I1,
        0x20 => IlOperandKind.I4,
        0x21 => IlOperandKind.I8,
        0x22 => IlOperandKind.R4,
        0x23 => IlOperandKind.R8,
        0x27 or 0x28 or 0x6F or 0x70 or 0x71 or 0x73 or 0x74 or 0x75 or 0x79
            or 0x7B or 0x7C or 0x7D or 0x7E or 0x7F or 0x80 or 0x81 or 0x8C
            or 0x8D or 0x8F or 0xA3 or 0xA4 or 0xA5 or 0xC2 or 0xC6 or 0xD0 => IlOperandKind.Token,
        0x29 => IlOperandKind.Sig,
        >= 0x2B and <= 0x37 or 0xDE => IlOperandKind.BrS,
        >= 0x38 and <= 0x44 or 0xDD => IlOperandKind.Br,
        0x45 => IlOperandKind.Switch,
        0x72 => IlOperandKind.String,
        0xFE06 or 0xFE07 or 0xFE15 or 0xFE16 or 0xFE1C => IlOperandKind.Token,
        0xFE09 or 0xFE0A or 0xFE0B or 0xFE0C or 0xFE0D or 0xFE0E => IlOperandKind.U2,
        0xFE12 or 0xFE19 => IlOperandKind.U1, // unaligned., no.
        _ => IlOperandKind.None
    };

    /// <summary>
    /// Computes the byte length of the operand at <paramref name="pos"/> for opcode <paramref name="op"/>.
    /// Returns <c>-1</c> if a <c>switch</c> operand header is truncated.
    /// </summary>
    public static int GetOperandSize(ushort op, byte[] il, int pos) => GetOperandKind(op) switch
    {
        IlOperandKind.I1 or IlOperandKind.U1 or IlOperandKind.BrS => 1,
        IlOperandKind.I2 or IlOperandKind.U2 => 2,
        IlOperandKind.I4 or IlOperandKind.R4 or IlOperandKind.Br or IlOperandKind.Token or IlOperandKind.String or IlOperandKind.Sig => 4,
        IlOperandKind.I8 or IlOperandKind.R8 => 8,
        IlOperandKind.Switch => pos + 4 <= il.Length
            ? 4 + (int)Math.Min(BinaryPrimitives.ReadUInt32LittleEndian(il.AsSpan(pos, 4)), 1_000_000u) * 4
            : -1,
        _ => 0
    };
}
