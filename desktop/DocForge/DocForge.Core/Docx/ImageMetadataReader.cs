using System;
using System.Buffers.Binary;

namespace DocForge.Core.Docx
{
    public readonly struct ImageInfo
    {
        public ImageInfo(int widthPx, int heightPx, string contentType)
        {
            WidthPx = widthPx;
            HeightPx = heightPx;
            ContentType = contentType;
        }

        public int WidthPx { get; }
        public int HeightPx { get; }
        public string ContentType { get; }
        public bool IsValid => WidthPx > 0 && HeightPx > 0 && !string.IsNullOrEmpty(ContentType);
    }

    /// <summary>
    /// 纯 .NET 图片头尺寸解析器（PNG / JPEG / GIF / BMP），零 System.Drawing 依赖，保持 Core 跨平台。
    /// </summary>
    public static class ImageMetadataReader
    {
        public static ImageInfo Read(byte[] bytes)
        {
            if (bytes == null || bytes.Length < 16) return default;

            // PNG: 89 50 4E 47 0D 0A 1A 0A ... IHDR at offset 16 (width BE32, height BE32)
            if (bytes.Length >= 24
                && bytes[0] == 0x89 && bytes[1] == 0x50 && bytes[2] == 0x4E && bytes[3] == 0x47)
            {
                int w = BinaryPrimitives.ReadInt32BigEndian(bytes.AsSpan(16, 4));
                int h = BinaryPrimitives.ReadInt32BigEndian(bytes.AsSpan(20, 4));
                if (w > 0 && h > 0) return new ImageInfo(w, h, "image/png");
            }

            // GIF: "GIF87a" / "GIF89a"
            if (bytes.Length >= 10 && bytes[0] == (byte)'G' && bytes[1] == (byte)'I' && bytes[2] == (byte)'F')
            {
                int w = BinaryPrimitives.ReadUInt16LittleEndian(bytes.AsSpan(6, 2));
                int h = BinaryPrimitives.ReadUInt16LittleEndian(bytes.AsSpan(8, 2));
                if (w > 0 && h > 0) return new ImageInfo(w, h, "image/gif");
            }

            // BMP: "BM"
            if (bytes.Length >= 26 && bytes[0] == (byte)'B' && bytes[1] == (byte)'M')
            {
                int w = BinaryPrimitives.ReadInt32LittleEndian(bytes.AsSpan(18, 4));
                int h = Math.Abs(BinaryPrimitives.ReadInt32LittleEndian(bytes.AsSpan(22, 4)));
                if (w > 0 && h > 0) return new ImageInfo(w, h, "image/bmp");
            }

            // JPEG: FF D8 ... SOF0/SOF1/SOF2
            if (bytes[0] == 0xFF && bytes[1] == 0xD8)
            {
                int i = 2;
                while (i + 8 < bytes.Length)
                {
                    if (bytes[i] != 0xFF)
                    {
                        i++;
                        continue;
                    }
                    while (i < bytes.Length && bytes[i] == 0xFF) i++;
                    if (i >= bytes.Length) break;
                    byte marker = bytes[i++];
                    if (marker == 0xD9 || marker == 0xDA) break;
                    if (marker >= 0xD0 && marker <= 0xD7) continue;
                    if (i + 2 > bytes.Length) break;
                    int segLen = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(i, 2));
                    if (segLen < 2 || i + segLen > bytes.Length) break;

                    bool isSof = (marker >= 0xC0 && marker <= 0xC3)
                        || (marker >= 0xC5 && marker <= 0xC7)
                        || (marker >= 0xC9 && marker <= 0xCB)
                        || (marker >= 0xCD && marker <= 0xCF);
                    if (isSof && i + 7 <= bytes.Length)
                    {
                        int h = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(i + 3, 2));
                        int w = BinaryPrimitives.ReadUInt16BigEndian(bytes.AsSpan(i + 5, 2));
                        if (w > 0 && h > 0) return new ImageInfo(w, h, "image/jpeg");
                    }
                    i += segLen;
                }
            }

            return default;
        }
    }
}
