using System;
using System.Buffers;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using SkiaSharp;

namespace EdgeIconFusion.Core
{
    /// <summary>单个 ICO 帧。Data 为 DIB（size &lt; 256）或 PNG（size = 256）字节。</summary>
    public sealed class IcoFrame
    {
        public int Size { get; set; }
        public byte[] Data { get; set; }
        public bool IsPng { get; set; }
    }

    /// <summary>
    /// 标准多尺寸 ICO 写入器：小尺寸使用 32bpp BGRA DIB（含 AND 掩码），256 使用 PNG 压缩，
    /// 与 Edge 自带 Edge Profile.ico 的帧结构保持一致。
    /// </summary>
    public static class IcoWriter
    {
        public const int PngFrameThreshold = 256;
        public const int MaxFrames = 32;

        public static IcoFrame CreateFrame(SKBitmap bitmap)
        {
            if (bitmap == null) throw new ArgumentNullException(nameof(bitmap));
            if (bitmap.Width != bitmap.Height)
                throw new ArgumentException("ICO 帧必须是正方形位图。", nameof(bitmap));
            int size = bitmap.Width;
            if (size < 1 || size > 256)
                throw new ArgumentOutOfRangeException(nameof(bitmap), "ICO 帧尺寸必须在 1–256 之间。");

            if (size >= PngFrameThreshold)
            {
                return new IcoFrame { Size = size, Data = EncodePng(bitmap), IsPng = true };
            }
            return new IcoFrame { Size = size, Data = EncodeDib(bitmap), IsPng = false };
        }

        public static byte[] Write(IReadOnlyList<IcoFrame> frames)
        {
            if (frames == null || frames.Count == 0)
                throw new ArgumentException("ICO 至少需要一帧。", nameof(frames));
            if (frames.Count > MaxFrames)
                throw new ArgumentException("ICO 帧数量过多（上限 " + MaxFrames + "）。", nameof(frames));

            var seenSizes = new HashSet<int>();
            int totalDataBytes = 0;
            for (int i = 0; i < frames.Count; i++)
            {
                IcoFrame frame = frames[i];
                if (frame == null || frame.Data == null || frame.Data.Length == 0)
                    throw new ArgumentException("ICO 第 " + (i + 1) + " 帧数据为空。", nameof(frames));
                if (frame.Size < 1 || frame.Size > 256)
                    throw new ArgumentException("ICO 第 " + (i + 1) + " 帧尺寸超出 1–256。", nameof(frames));
                if (!seenSizes.Add(frame.Size))
                    throw new ArgumentException("ICO 帧尺寸重复：" + frame.Size, nameof(frames));
                totalDataBytes += frame.Data.Length;
            }

            int headerBytes = 6 + 16 * frames.Count;
            byte[] result = new byte[headerBytes + totalDataBytes];
            Span<byte> span = result.AsSpan();

            // ICONDIR
            BinaryPrimitives.WriteUInt16LittleEndian(span.Slice(0, 2), 0); // reserved
            BinaryPrimitives.WriteUInt16LittleEndian(span.Slice(2, 2), 1); // type = icon
            BinaryPrimitives.WriteUInt16LittleEndian(span.Slice(4, 2), (ushort)frames.Count);

            int offset = headerBytes;
            for (int i = 0; i < frames.Count; i++)
            {
                IcoFrame frame = frames[i];
                int entryOff = 6 + i * 16;
                byte dim = frame.Size >= 256 ? (byte)0 : (byte)frame.Size;
                result[entryOff] = dim;     // width
                result[entryOff + 1] = dim; // height
                result[entryOff + 2] = 0;   // color count
                result[entryOff + 3] = 0;   // reserved
                BinaryPrimitives.WriteUInt16LittleEndian(span.Slice(entryOff + 4, 2), 1);  // planes
                BinaryPrimitives.WriteUInt16LittleEndian(span.Slice(entryOff + 6, 2), 32); // bit count
                BinaryPrimitives.WriteUInt32LittleEndian(span.Slice(entryOff + 8, 4), (uint)frame.Data.Length);
                BinaryPrimitives.WriteUInt32LittleEndian(span.Slice(entryOff + 12, 4), (uint)offset);

                Buffer.BlockCopy(frame.Data, 0, result, offset, frame.Data.Length);
                offset += frame.Data.Length;
            }

            return result;
        }

        public static byte[] EncodePng(SKBitmap bitmap)
        {
            if (bitmap == null) throw new ArgumentNullException(nameof(bitmap));
            using (SKData data = bitmap.Encode(SKEncodedImageFormat.Png, 100))
            {
                if (data == null) throw new InvalidOperationException("ICO PNG 帧编码失败。");
                return data.ToArray();
            }
        }

        public static byte[] EncodeDib(SKBitmap bitmap)
        {
            if (bitmap == null) throw new ArgumentNullException(nameof(bitmap));
            int w = bitmap.Width;
            int h = bitmap.Height;
            if (w < 1 || h < 1 || w > 256 || h > 256)
                throw new ArgumentOutOfRangeException(nameof(bitmap), "DIB 帧尺寸必须在 1–256 之间。");

            int rowBytes = w * 4;
            int xorBytes = rowBytes * h;
            int maskStride = ((w + 31) / 32) * 4;
            int maskBytes = maskStride * h;

            byte[] result = new byte[40 + xorBytes + maskBytes];
            Span<byte> header = result.AsSpan(0, 40);

            // BITMAPINFOHEADER
            BinaryPrimitives.WriteInt32LittleEndian(header.Slice(0, 4), 40);                      // biSize
            BinaryPrimitives.WriteInt32LittleEndian(header.Slice(4, 4), w);                       // biWidth
            BinaryPrimitives.WriteInt32LittleEndian(header.Slice(8, 4), h * 2);                   // biHeight（XOR + AND）
            BinaryPrimitives.WriteUInt16LittleEndian(header.Slice(12, 2), 1);                     // biPlanes
            BinaryPrimitives.WriteUInt16LittleEndian(header.Slice(14, 2), 32);                    // biBitCount
            BinaryPrimitives.WriteInt32LittleEndian(header.Slice(16, 4), 0);                      // biCompression = BI_RGB
            BinaryPrimitives.WriteUInt32LittleEndian(header.Slice(20, 4), (uint)(xorBytes + maskBytes)); // biSizeImage
            // bytes 24..39 remain 0 (biXPelsPerMeter, biYPelsPerMeter, biClrUsed, biClrImportant)

            int maskBase = 40 + xorBytes;
            byte[] straight = ArrayPool<byte>.Shared.Rent(xorBytes);
            try
            {
                bool readOk = false;
                var dstInfo = new SKImageInfo(w, h, SKColorType.Bgra8888, SKAlphaType.Unpremul);
                GCHandle handle = GCHandle.Alloc(straight, GCHandleType.Pinned);
                try
                {
                    using (SKPixmap pixmap = bitmap.PeekPixels())
                    {
                        if (pixmap != null)
                        {
                            readOk = pixmap.ReadPixels(dstInfo, handle.AddrOfPinnedObject(), rowBytes, 0, 0);
                        }
                    }
                }
                finally
                {
                    handle.Free();
                }

                if (readOk)
                {
                    // XOR 位图（自下而上，直通 alpha BGRA）+ AND 掩码（1 表示透明，按 4 字节对齐）
                    for (int y = 0; y < h; y++)
                    {
                        int srcRow = y * rowBytes;
                        int flippedY = h - 1 - y;
                        int dstRow = 40 + flippedY * rowBytes;
                        Buffer.BlockCopy(straight, srcRow, result, dstRow, rowBytes);

                        int maskRow = maskBase + flippedY * maskStride;
                        for (int x = 0; x < w; x++)
                        {
                            if (straight[srcRow + (x << 2) + 3] == 0)
                                result[maskRow + (x >> 3)] |= (byte)(0x80 >> (x & 7));
                        }
                    }
                }
                else
                {
                    // 兜底路径：通过 bitmap.Pixels 逐像素写入
                    SKColor[] pixels = bitmap.Pixels;
                    for (int y = 0; y < h; y++)
                    {
                        int srcRow = y * w;
                        int flippedY = h - 1 - y;
                        int dstRow = 40 + flippedY * rowBytes;
                        int maskRow = maskBase + flippedY * maskStride;
                        for (int x = 0; x < w; x++)
                        {
                            SKColor c = pixels[srcRow + x];
                            int p = dstRow + (x << 2);
                            result[p] = c.Blue;
                            result[p + 1] = c.Green;
                            result[p + 2] = c.Red;
                            result[p + 3] = c.Alpha;
                            if (c.Alpha == 0)
                                result[maskRow + (x >> 3)] |= (byte)(0x80 >> (x & 7));
                        }
                    }
                }
            }
            finally
            {
                ArrayPool<byte>.Shared.Return(straight);
            }

            return result;
        }
    }
}
