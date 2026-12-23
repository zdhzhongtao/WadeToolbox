using System;
using System.Collections.Generic;
using System.IO;
using EdgeIconFusion.Core;
using SkiaSharp;

namespace EdgeIconFusion.Tests
{
    public class IcoWriterTests
    {
        private static SKBitmap MakeBitmap(int size, SKColor color)
        {
            var bmp = new SKBitmap(new SKImageInfo(size, size, SKColorType.Bgra8888, SKAlphaType.Premul));
            using (var canvas = new SKCanvas(bmp))
            using (var paint = new SKPaint { Color = color, Style = SKPaintStyle.Fill })
            {
                canvas.Clear(SKColors.Transparent);
                canvas.DrawRect(new SKRect(0, 0, size, size), paint);
                canvas.Flush();
            }
            return bmp;
        }

        [Fact]
        public void Write_ProducesValidIcoHeaderDirectoryAndFrames()
        {
            int[] sizes = { 16, 32, 48, 256 };
            var frames = new List<IcoFrame>();
            foreach (int s in sizes)
            {
                using (SKBitmap bmp = MakeBitmap(s, SKColors.Red))
                    frames.Add(IcoWriter.CreateFrame(bmp));
            }
            byte[] ico = IcoWriter.Write(frames);

            Assert.Equal(0, ico[0]);
            Assert.Equal(0, ico[1]);
            Assert.Equal(1, ico[2]);
            Assert.Equal(0, ico[3]);
            Assert.Equal(4, ico[4]);
            Assert.Equal(0, ico[5]);

            for (int i = 0; i < sizes.Length; i++)
            {
                int off = 6 + i * 16;
                byte expectedDim = sizes[i] >= 256 ? (byte)0 : (byte)sizes[i];
                Assert.Equal(expectedDim, ico[off]);
                Assert.Equal(expectedDim, ico[off + 1]);
                Assert.Equal(1, ico[off + 4] | (ico[off + 5] << 8));
                Assert.Equal(32, ico[off + 6] | (ico[off + 7] << 8));
                int dataSize = BitConverter.ToInt32(ico, off + 8);
                int dataOffset = BitConverter.ToInt32(ico, off + 12);
                Assert.True(dataOffset >= 6 + 16 * sizes.Length);
                Assert.True(dataOffset + dataSize <= ico.Length);

                if (sizes[i] == 256)
                {
                    Assert.Equal(new byte[] { 0x89, 0x50, 0x4E, 0x47 }, new[] { ico[dataOffset], ico[dataOffset + 1], ico[dataOffset + 2], ico[dataOffset + 3] });
                }
                else
                {
                    Assert.Equal(40, BitConverter.ToInt32(ico, dataOffset));
                    Assert.Equal(sizes[i], BitConverter.ToInt32(ico, dataOffset + 4));
                    Assert.Equal(sizes[i] * 2, BitConverter.ToInt32(ico, dataOffset + 8));
                    Assert.Equal(32, BitConverter.ToInt16(ico, dataOffset + 14));
                    int maskStride = ((sizes[i] + 31) / 32) * 4;
                    int expectedFrameSize = 40 + sizes[i] * sizes[i] * 4 + maskStride * sizes[i];
                    Assert.Equal(expectedFrameSize, dataSize);
                }
            }
        }

        [Fact]
        public void Write_RejectsDuplicateSizes()
        {
            using (SKBitmap a = MakeBitmap(16, SKColors.Red))
            using (SKBitmap b = MakeBitmap(16, SKColors.Blue))
            {
                var frames = new List<IcoFrame> { IcoWriter.CreateFrame(a), IcoWriter.CreateFrame(b) };
                Assert.Throws<ArgumentException>(() => IcoWriter.Write(frames));
            }
        }

        [Fact]
        public void Write_RejectsEmptyFrames()
        {
            Assert.Throws<ArgumentException>(() => IcoWriter.Write(new List<IcoFrame>()));
        }

        [Fact]
        public void Ico_RoundTripsThroughSkiaDecoder()
        {
            byte[] ico = TestImages.MakeIco((16, SKColors.Red), (48, SKColors.Blue));
            using (SKBitmap decoded = SKBitmap.Decode(ico))
            {
                Assert.NotNull(decoded);
                Assert.Equal(48, decoded.Width);
                SKColor c = decoded.GetPixel(24, 24);
                Assert.Equal(255, c.Alpha);
                Assert.Equal(255, c.Blue);
                Assert.Equal(0, c.Red);
            }
        }

        [Fact]
        public void EncodeDib_WritesStraightAlphaAndAndMask()
        {
            using (var bmp = new SKBitmap(new SKImageInfo(2, 2, SKColorType.Bgra8888, SKAlphaType.Premul)))
            {
                using (var canvas = new SKCanvas(bmp))
                using (var red = new SKPaint { Color = SKColors.Red, Style = SKPaintStyle.Fill })
                using (var green = new SKPaint { Color = SKColors.Lime, Style = SKPaintStyle.Fill })
                {
                    canvas.Clear(SKColors.Transparent);
                    canvas.DrawRect(new SKRect(0, 0, 1, 1), red);
                    canvas.DrawRect(new SKRect(0, 1, 1, 2), green);
                    canvas.Flush();
                }
                byte[] dib = IcoWriter.EncodeDib(bmp);
                int xorOffset = 40;
                // 自下而上：第一行是 y=1（绿 + 透明），第二行是 y=0（红 + 透明）
                Assert.Equal(0, dib[xorOffset]);
                Assert.Equal(255, dib[xorOffset + 1]);
                Assert.Equal(0, dib[xorOffset + 2]);
                Assert.Equal(255, dib[xorOffset + 3]);
                Assert.Equal(0, dib[xorOffset + 7]);
                int row2 = xorOffset + 8;
                Assert.Equal(0, dib[row2]);
                Assert.Equal(0, dib[row2 + 1]);
                Assert.Equal(255, dib[row2 + 2]);
                Assert.Equal(255, dib[row2 + 3]);
                Assert.Equal(0, dib[row2 + 7]);
                int maskOffset = xorOffset + 16;
                Assert.Equal(0x40, dib[maskOffset]);
                Assert.Equal(0x40, dib[maskOffset + 4]);
            }
        }

        [Fact]
        public void CreateFrame_LargeUsesPng_SmallUsesDib()
        {
            using (SKBitmap small = MakeBitmap(48, SKColors.Red))
            using (SKBitmap large = MakeBitmap(256, SKColors.Red))
            {
                IcoFrame f1 = IcoWriter.CreateFrame(small);
                IcoFrame f2 = IcoWriter.CreateFrame(large);
                Assert.False(f1.IsPng);
                Assert.True(f2.IsPng);
                Assert.Equal(0x89, f2.Data[0]);
                Assert.Equal(40, BitConverter.ToInt32(f1.Data, 0));
            }
        }
    }
}
