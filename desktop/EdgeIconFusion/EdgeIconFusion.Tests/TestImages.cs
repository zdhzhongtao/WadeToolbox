using System;
using System.Collections.Generic;
using System.IO;
using EdgeIconFusion.Core;
using SkiaSharp;

namespace EdgeIconFusion.Tests
{
    internal static class TestImages
    {
        public static byte[] MakePng(int width, int height, Action<SKCanvas> draw)
        {
            using (var bmp = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul)))
            using (var canvas = new SKCanvas(bmp))
            {
                canvas.Clear(SKColors.Transparent);
                draw?.Invoke(canvas);
                canvas.Flush();
                using (SKData data = bmp.Encode(SKEncodedImageFormat.Png, 100))
                {
                    return data.ToArray();
                }
            }
        }

        public static byte[] MakeSolidPng(int size, SKColor color)
        {
            return MakePng(size, size, c =>
            {
                using (var p = new SKPaint { Color = color, IsAntialias = false, Style = SKPaintStyle.Fill })
                {
                    c.DrawRect(new SKRect(0, 0, size, size), p);
                }
            });
        }

        public static byte[] MakePaddedPng(int size, int inset, SKColor color)
        {
            return MakePng(size, size, c =>
            {
                using (var p = new SKPaint { Color = color, IsAntialias = false, Style = SKPaintStyle.Fill })
                {
                    c.DrawRect(new SKRect(inset, inset, size - inset, size - inset), p);
                }
            });
        }

        public static byte[] MakeIco(params (int Size, SKColor Color)[] frames)
        {
            var list = new List<IcoFrame>();
            foreach (var f in frames)
            {
                using (var bmp = new SKBitmap(new SKImageInfo(f.Size, f.Size, SKColorType.Bgra8888, SKAlphaType.Premul)))
                using (var canvas = new SKCanvas(bmp))
                using (var paint = new SKPaint { Color = f.Color, Style = SKPaintStyle.Fill })
                {
                    canvas.Clear(SKColors.Transparent);
                    canvas.DrawRect(new SKRect(0, 0, f.Size, f.Size), paint);
                    list.Add(IcoWriter.CreateFrame(bmp));
                }
            }
            return IcoWriter.Write(list);
        }

        public static string MakeTempDir(string prefix)
        {
            string dir = Path.Combine(Path.GetTempPath(), prefix + "-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            return dir;
        }

        public static void SafeDelete(string dir)
        {
            try { if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir)) Directory.Delete(dir, true); } catch { }
        }

        public static int CountPixels(SKBitmap bmp, Func<SKColor, bool> predicate)
        {
            int count = 0;
            for (int y = 0; y < bmp.Height; y++)
            {
                for (int x = 0; x < bmp.Width; x++)
                {
                    if (predicate(bmp.GetPixel(x, y))) count++;
                }
            }
            return count;
        }
    }
}
