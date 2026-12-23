using System;
using EdgeIconFusion.Core;
using SkiaSharp;

namespace EdgeIconFusion.Tests
{
    public class EdgeIconComposerTests
    {
        [Fact]
        public void EdgeLogoAsset_IsEmbeddedPng()
        {
            byte[] png = EdgeIconComposer.EdgeLogoPng;
            Assert.True(png.Length > 1000);
            Assert.Equal(new byte[] { 0x89, 0x50, 0x4E, 0x47 }, new[] { png[0], png[1], png[2], png[3] });
        }

        [Fact]
        public void Compose_DefaultPlate_ContainsLogoWhitePlateAndIcon()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(64, SKColors.Red), "red.png"))
            using (SKBitmap result = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions()))
            {
                Assert.Equal(256, result.Width);
                Assert.Equal(256, result.Height);

                SKColor corner = result.GetPixel(0, 0);
                Assert.Equal(0, corner.Alpha);

                SKColor logoPixel = result.GetPixel(128, 50);
                Assert.True(logoPixel.Alpha > 200);
                Assert.False(logoPixel.Red > 200 && logoPixel.Green < 60 && logoPixel.Blue < 60);

                SKColor platePixel = result.GetPixel(60, 128);
                Assert.Equal(255, platePixel.Alpha);
                Assert.True(platePixel.Red > 240 && platePixel.Green > 240 && platePixel.Blue > 240);

                SKColor iconPixel = result.GetPixel(60, 180);
                Assert.Equal(255, iconPixel.Alpha);
                Assert.True(iconPixel.Red > 200 && iconPixel.Green < 40 && iconPixel.Blue < 40);
            }
        }

        [Fact]
        public void Compose_WithoutPlate_PlacesIconBottomLeftAndKeepsTransparentCorner()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(64, SKColors.Red), "red.png"))
            using (SKBitmap result = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { UsePlate = false }))
            {
                SKColor bottomLeft = result.GetPixel(2, 250);
                Assert.Equal(255, bottomLeft.Alpha);
                Assert.True(bottomLeft.Red > 200 && bottomLeft.Green < 40);

                SKColor upperLeft = result.GetPixel(2, 60);
                Assert.Equal(0, upperLeft.Alpha);
            }
        }

        [Fact]
        public void Compose_BadgeScale_ChangesBadgeArea()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(64, SKColors.Red), "red.png"))
            using (SKBitmap small = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { BadgeScale = 0.35 }))
            using (SKBitmap large = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { BadgeScale = 0.65 }))
            {
                int smallRed = TestImages.CountPixels(small, c => c.Alpha > 200 && c.Red > 200 && c.Green < 60 && c.Blue < 60);
                int largeRed = TestImages.CountPixels(large, c => c.Alpha > 200 && c.Red > 200 && c.Green < 60 && c.Blue < 60);
                Assert.True(largeRed > smallRed * 2, $"large={largeRed}, small={smallRed}");
            }
        }

        [Fact]
        public void Compose_TrimTransparent_MakesIconContentLarger()
        {
            byte[] padded = TestImages.MakePaddedPng(128, 32, SKColors.Red);
            using (LoadedIcon icon = IconImageLoader.LoadBytes(padded, "padded.png"))
            using (SKBitmap trimmed = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { TrimTransparent = true }))
            using (SKBitmap untrimmed = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { TrimTransparent = false }))
            {
                int trimmedRed = TestImages.CountPixels(trimmed, c => c.Alpha > 200 && c.Red > 200 && c.Green < 60 && c.Blue < 60);
                int untrimmedRed = TestImages.CountPixels(untrimmed, c => c.Alpha > 200 && c.Red > 200 && c.Green < 60 && c.Blue < 60);
                Assert.True(trimmedRed > untrimmedRed * 3, $"trimmed={trimmedRed}, untrimmed={untrimmedRed}");
            }
        }

        [Fact]
        public void Compose_NonSquareIcon_PreservesAspectInsideBadge()
        {
            byte[] wide = TestImages.MakePng(120, 40, c =>
            {
                using (var p = new SKPaint { Color = SKColors.Red, Style = SKPaintStyle.Fill })
                    c.DrawRect(new SKRect(0, 0, 120, 40), p);
            });
            using (LoadedIcon icon = IconImageLoader.LoadBytes(wide, "wide.png"))
            using (SKBitmap result = EdgeIconComposer.Compose(icon, 256, new IconRenderOptions { UsePlate = false }))
            {
                // 宽 128，高约 42.7，位于左下角
                SKColor left = result.GetPixel(4, 256 - 21);
                SKColor topOfIcon = result.GetPixel(64, 256 - 22);
                SKColor aboveIcon = result.GetPixel(64, 256 - 60);
                Assert.True(left.Red > 200 && left.Alpha > 200);
                Assert.True(topOfIcon.Red > 200 && topOfIcon.Alpha > 200);
                Assert.False(aboveIcon.Red > 200 && aboveIcon.Alpha > 200 && aboveIcon.Green < 60);
            }
        }

        [Fact]
        public void RenderPng_ReturnsPngBytes()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(32, SKColors.Blue), "blue.png"))
            {
                byte[] png = EdgeIconComposer.RenderPng(icon, 48, new IconRenderOptions());
                Assert.Equal(new byte[] { 0x89, 0x50, 0x4E, 0x47 }, new[] { png[0], png[1], png[2], png[3] });
            }
        }

        [Fact]
        public void BuildIco_ContainsEightEdgeStandardFrames()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(64, SKColors.Red), "red.png"))
            {
                byte[] ico = EdgeIconComposer.BuildIco(icon, new IconRenderOptions());
                Assert.Equal(0, ico[0]);
                Assert.Equal(0, ico[1]);
                Assert.Equal(1, ico[2]);
                Assert.Equal(0, ico[3]);
                int count = ico[4] | (ico[5] << 8);
                Assert.Equal(8, count);
                int[] expected = { 16, 20, 24, 32, 40, 48, 64, 256 };
                for (int i = 0; i < expected.Length; i++)
                {
                    int off = 6 + i * 16;
                    int w = ico[off] == 0 ? 256 : ico[off];
                    Assert.Equal(expected[i], w);
                }
                using (SKBitmap decoded = SKBitmap.Decode(ico))
                {
                    Assert.NotNull(decoded);
                    Assert.Equal(256, decoded.Width);
                }
            }
        }

        [Fact]
        public void NormalizeSizes_SortsDedupesAndRejectsInvalid()
        {
            Assert.Equal(new[] { 16, 32, 256 }, EdgeIconComposer.NormalizeSizes(new[] { 256, 16, 32, 16 }));
            Assert.Throws<ArgumentException>(() => EdgeIconComposer.NormalizeSizes(new int[0]));
            Assert.Throws<ArgumentOutOfRangeException>(() => EdgeIconComposer.NormalizeSizes(new[] { 512 }));
        }

        [Fact]
        public void EffectiveScale_ClampsOutOfRange()
        {
            Assert.Equal(0.25, new IconRenderOptions { BadgeScale = 0.05 }.EffectiveScale);
            Assert.Equal(0.75, new IconRenderOptions { BadgeScale = 2.0 }.EffectiveScale);
            Assert.Equal(0.5, new IconRenderOptions { BadgeScale = double.NaN }.EffectiveScale);
        }

        [Fact]
        public void Compose_ConcurrentCallsOnSameLoadedIcon_Succeed()
        {
            using (LoadedIcon icon = IconImageLoader.LoadBytes(TestImages.MakeSolidPng(128, SKColors.Purple), "purple.png"))
            {
                int[] sizes = EdgeIconComposer.DefaultSizes;
                System.Threading.Tasks.Parallel.For(0, sizes.Length * 4, i =>
                {
                    int size = sizes[i % sizes.Length];
                    using (SKBitmap bmp = EdgeIconComposer.Compose(icon, size, new IconRenderOptions()))
                    {
                        Assert.Equal(size, bmp.Width);
                        Assert.Equal(size, bmp.Height);
                    }
                });
            }
        }
    }
}
