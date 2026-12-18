using System;
using System.Buffers;
using System.IO;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>
    /// 读 md 文本：先看 BOM，再按严格 UTF-8 解，失败退回 GB18030。
    /// 中文环境经常会碰到 GBK 保存的 md，直接按 UTF-8 读会全是问号。
    /// </summary>
    public static class TextLoader
    {
        static TextLoader()
        {
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        }

        private static readonly Encoding StrictUtf8 = new UTF8Encoding(false, true);
        private static readonly Encoding BigEndianUtf32 = new UTF32Encoding(true, false);
        private static readonly Lazy<Encoding> Gb18030 = new Lazy<Encoding>(() => Encoding.GetEncoding(54936));

        public static string ReadAllText(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) throw new ArgumentException("路径不能为空", "path");
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                FileShare.ReadWrite | FileShare.Delete))
            {
                if (stream.CanSeek)
                {
                    long len64 = stream.Length;
                    if (len64 == 0) return string.Empty;
                    if (len64 > 0 && len64 <= int.MaxValue - 64)
                    {
                        int expected = (int)len64;
                        byte[] rented = ArrayPool<byte>.Shared.Rent(expected);
                        try
                        {
                            int total = 0;
                            while (total < expected)
                            {
                                int read = stream.Read(rented, total, expected - total);
                                if (read == 0) break;
                                total += read;
                            }

                            // 极少数情况：文件在读期间被并发追加写长了，退回 MemoryStream 补读剩余字节
                            int extra = stream.ReadByte();
                            if (extra < 0)
                            {
                                return Decode(rented.AsSpan(0, total));
                            }

                            using (var memory = new MemoryStream(total + 4096))
                            {
                                memory.Write(rented, 0, total);
                                memory.WriteByte((byte)extra);
                                stream.CopyTo(memory);
                                return Decode(memory.GetBuffer().AsSpan(0, (int)memory.Length));
                            }
                        }
                        finally
                        {
                            ArrayPool<byte>.Shared.Return(rented);
                        }
                    }
                }

                using (var memory = new MemoryStream())
                {
                    stream.CopyTo(memory);
                    return Decode(memory.GetBuffer().AsSpan(0, (int)memory.Length));
                }
            }
        }

        /// <summary>没有 BOM 时猜 UTF-16：要求偶数长度且 NUL 占比显著偏高，避免偶发 NUL 误判。返回 0/1/2。</summary>
        private static int SniffBomlessUtf16(ReadOnlySpan<byte> bytes)
        {
            if ((bytes.Length & 1) != 0) return 0;
            int count = Math.Min(bytes.Length, 4096);
            if (count < 4) return 0;

            int zeroEven = 0, zeroOdd = 0;
            for (int i = 0; i < count; i++)
            {
                if (bytes[i] != 0) continue;
                if ((i & 1) == 0) zeroEven++;
                else zeroOdd++;
            }

            int totalZeros = zeroEven + zeroOdd;
            int minZeros = Math.Max(2, (count / 2) / 5);   // 至少占半数字符的 20%
            if (totalZeros < minZeros) return 0;
            if (zeroOdd >= zeroEven * 3) return 1;   // UTF-16LE
            if (zeroEven >= zeroOdd * 3) return 2;   // UTF-16BE
            return 0;
        }

        public static string Decode(byte[] bytes)
        {
            if (bytes == null || bytes.Length == 0) return string.Empty;
            return Decode(bytes.AsSpan());
        }

        public static string Decode(ReadOnlySpan<byte> bytes)
        {
            if (bytes.IsEmpty) return string.Empty;

            if (bytes.Length >= 4 && bytes[0] == 0xFF && bytes[1] == 0xFE && bytes[2] == 0x00 && bytes[3] == 0x00)
                return Encoding.UTF32.GetString(bytes.Slice(4));

            if (bytes.Length >= 4 && bytes[0] == 0x00 && bytes[1] == 0x00 && bytes[2] == 0xFE && bytes[3] == 0xFF)
                return BigEndianUtf32.GetString(bytes.Slice(4));

            if (bytes.Length >= 3 && bytes[0] == 0xEF && bytes[1] == 0xBB && bytes[2] == 0xBF)
                return Encoding.UTF8.GetString(bytes.Slice(3));

            if (bytes.Length >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE)
                return Encoding.Unicode.GetString(bytes.Slice(2));

            if (bytes.Length >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF)
                return Encoding.BigEndianUnicode.GetString(bytes.Slice(2));

            // 没有 BOM 的 UTF-16：靠 NUL 字节分布判断（ASCII/换行每隔一个字节就是 0）
            int utf16 = SniffBomlessUtf16(bytes);
            if (utf16 == 1) return Encoding.Unicode.GetString(bytes);
            if (utf16 == 2) return Encoding.BigEndianUnicode.GetString(bytes);

            try
            {
                return StrictUtf8.GetString(bytes);
            }
            catch (DecoderFallbackException)
            {
                try
                {
                    // GB18030 的代码页是 54936；18030 不是合法的 .NET 代码页
                    // （GetEncoding(18030) 必抛 NotSupportedException，之前这条兜底等于死代码）。
                    return Gb18030.Value.GetString(bytes);
                }
                catch (Exception)
                {
                    return Encoding.UTF8.GetString(bytes);
                }
            }
        }
    }
}
