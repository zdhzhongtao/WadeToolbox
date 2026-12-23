using System;
using System.IO;
using System.Text;
using EdgeIconFusion.Core;
using SkiaSharp;

namespace EdgeIconFusion.Tests
{
    public class IconImageLoaderTests
    {
        [Fact]
        public void LoadPng_ComputesTrimmedContentBounds()
        {
            byte[] png = TestImages.MakePaddedPng(80, 20, SKColors.Red);
            using (LoadedIcon icon = IconImageLoader.LoadBytes(png, "sample.png"))
            {
                Assert.Equal("PNG", icon.FormatLabel);
                Assert.Equal(80, icon.OriginalWidth);
                Assert.Equal(80, icon.OriginalHeight);
                Assert.Equal(new SKRectI(20, 20, 60, 60), icon.ContentBounds);
                Assert.Equal(80, icon.Width);
            }
        }

        [Fact]
        public void LoadPng_NonSquareKeepsDimensions()
        {
            byte[] png = TestImages.MakePng(60, 30, c =>
            {
                using (var p = new SKPaint { Color = SKColors.Green, Style = SKPaintStyle.Fill })
                    c.DrawRect(new SKRect(0, 0, 60, 30), p);
            });
            using (LoadedIcon icon = IconImageLoader.LoadBytes(png, "wide.png"))
            {
                Assert.Equal(60, icon.Width);
                Assert.Equal(30, icon.Height);
                Assert.Equal(60, icon.OriginalWidth);
                Assert.Equal(30, icon.OriginalHeight);
            }
        }

        [Fact]
        public void LoadSvg_RendersContentWithAlpha()
        {
            string svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 20'>" +
                         "<rect width='40' height='20' fill='#123456'/></svg>";
            using (LoadedIcon icon = IconImageLoader.LoadBytes(Encoding.UTF8.GetBytes(svg), "logo.svg"))
            {
                Assert.Equal("SVG", icon.FormatLabel);
                Assert.Equal(40, icon.OriginalWidth);
                Assert.Equal(20, icon.OriginalHeight);
                Assert.True(icon.Width > 100);
                Assert.Equal((double)(icon.Width / 2), (double)icon.Height, 1);
                SKColor center = icon.Bitmap.GetPixel(icon.Width / 2, icon.Height / 2);
                Assert.Equal(255, center.Alpha);
                Assert.Equal(0x12, center.Red);
                Assert.Equal(0x34, center.Green);
                Assert.Equal(0x56, center.Blue);
            }
        }

        [Fact]
        public void LoadSvg_DetectsByContentEvenWithoutExtension()
        {
            string svg = "<svg xmlns='http://www.w3.org/2000/svg' width='20' height='20'><circle cx='10' cy='10' r='8' fill='red'/></svg>";
            using (LoadedIcon icon = IconImageLoader.LoadBytes(Encoding.UTF8.GetBytes(svg), "noext"))
            {
                Assert.Equal("SVG", icon.FormatLabel);
                Assert.True(icon.ContentBounds.Width > 0);
            }
        }

        [Fact]
        public void LoadIco_PicksLargestFrame()
        {
            byte[] ico = TestImages.MakeIco((16, SKColors.Red), (48, SKColors.Blue));
            using (LoadedIcon icon = IconImageLoader.LoadBytes(ico, "multi.ico"))
            {
                Assert.Equal(48, icon.Width);
                Assert.Equal(48, icon.Height);
                SKColor c = icon.Bitmap.GetPixel(24, 24);
                Assert.Equal(255, c.Blue);
                Assert.Equal(255, c.Alpha);
            }
        }

        [Fact]
        public void LoadIco_With256PngFrame_PicksLargestFrame()
        {
            byte[] ico = TestImages.MakeIco((16, SKColors.Red), (48, SKColors.Lime), (256, SKColors.Blue));
            using (LoadedIcon icon = IconImageLoader.LoadBytes(ico, "multi256.ico"))
            {
                Assert.Equal(256, icon.Width);
                Assert.Equal(256, icon.Height);
                SKColor c = icon.Bitmap.GetPixel(128, 128);
                Assert.Equal(255, c.Blue);
                Assert.Equal(255, c.Alpha);
            }
        }

        [Fact]
        public void LoadLargePng_DownscalesToMaxInputDimension()
        {
            byte[] big = TestImages.MakePng(1500, 750, c =>
            {
                using (var p = new SKPaint { Color = SKColors.Teal, Style = SKPaintStyle.Fill })
                    c.DrawRect(new SKRect(0, 0, 1500, 750), p);
            });
            using (LoadedIcon icon = IconImageLoader.LoadBytes(big, "big.png"))
            {
                Assert.Equal(1500, icon.OriginalWidth);
                Assert.Equal(750, icon.OriginalHeight);
                Assert.Equal(1024, icon.Width);
                Assert.Equal(512, icon.Height);
            }
        }

        [Fact]
        public void LoadFromBitmap_NormalizesAndDownscales()
        {
            using (var src = new SKBitmap(new SKImageInfo(1200, 600, SKColorType.Bgra8888, SKAlphaType.Premul)))
            {
                using (var canvas = new SKCanvas(src))
                using (var paint = new SKPaint { Color = SKColors.Orange, Style = SKPaintStyle.Fill })
                {
                    canvas.Clear(SKColors.Transparent);
                    canvas.DrawRect(new SKRect(100, 100, 1100, 500), paint);
                }

                using (LoadedIcon icon = IconImageLoader.LoadFromBitmap(src, "剪贴板"))
                {
                    Assert.Equal("剪贴板", icon.FormatLabel);
                    Assert.Equal(1200, icon.OriginalWidth);
                    Assert.Equal(600, icon.OriginalHeight);
                    Assert.Equal(1024, icon.Width);
                    Assert.Equal(512, icon.Height);
                    Assert.True(icon.ContentBounds.Left > 0);
                    Assert.True(icon.ContentBounds.Width < icon.Width);
                }
            }
        }

        [Fact]
        public void LoadFullyTransparentImage_ThrowsFriendlyError()
        {
            byte[] png = TestImages.MakePng(32, 32, null);
            IconFusionException ex = Assert.Throws<IconFusionException>(() => IconImageLoader.LoadBytes(png, "empty.png"));
            Assert.Contains("透明", ex.Message);
        }

        [Fact]
        public void LoadCorruptBytes_ThrowsFriendlyError()
        {
            byte[] bad = { 1, 2, 3, 4, 5, 6, 7, 8, 9 };
            IconFusionException ex = Assert.Throws<IconFusionException>(() => IconImageLoader.LoadBytes(bad, "bad.bin"));
            Assert.Contains("无法识别", ex.Message);
        }

        [Fact]
        public void LoadMissingFile_ThrowsFriendlyError()
        {
            string missing = Path.Combine(Path.GetTempPath(), "eif-missing-" + Guid.NewGuid().ToString("N") + ".png");
            IconFusionException ex = Assert.Throws<IconFusionException>(() => IconImageLoader.Load(missing));
            Assert.Contains("找不到", ex.Message);
        }

        [Fact]
        public void LoadFromFile_ReadsPng()
        {
            string dir = TestImages.MakeTempDir("eif-load");
            try
            {
                string path = Path.Combine(dir, "icon.png");
                File.WriteAllBytes(path, TestImages.MakeSolidPng(40, SKColors.Orange));
                using (LoadedIcon icon = IconImageLoader.Load(path))
                {
                    Assert.Equal(40, icon.Width);
                    Assert.Equal(new SKRectI(0, 0, 40, 40), icon.ContentBounds);
                    byte[] png = icon.EncodePng();
                    Assert.Equal(new byte[] { 0x89, 0x50, 0x4E, 0x47 }, new[] { png[0], png[1], png[2], png[3] });
                }
            }
            finally
            {
                TestImages.SafeDelete(dir);
            }
        }
    }
}
