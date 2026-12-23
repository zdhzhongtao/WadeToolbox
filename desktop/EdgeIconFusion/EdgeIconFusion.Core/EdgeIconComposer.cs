using System;
using System.Collections.Generic;
using System.IO;
using SkiaSharp;

namespace EdgeIconFusion.Core
{
    /// <summary>合成选项。</summary>
    public sealed class IconRenderOptions
    {
        /// <summary>角标是否使用白色圆角底板（默认开启，深色/透明/花哨图标都清晰）。</summary>
        public bool UsePlate { get; set; } = true;
        /// <summary>是否自动裁掉源图标四周的透明边距。</summary>
        public bool TrimTransparent { get; set; } = true;
        /// <summary>角标边长占画布边长的比例（默认 0.5，即原脚本的「主图一半宽度」）。</summary>
        public double BadgeScale { get; set; } = 0.5;

        public double EffectiveScale
        {
            get
            {
                if (double.IsNaN(BadgeScale) || double.IsInfinity(BadgeScale)) return 0.5;
                return Math.Max(0.25, Math.Min(0.75, BadgeScale));
            }
        }

        public IconRenderOptions Clone()
        {
            return new IconRenderOptions { UsePlate = UsePlate, TrimTransparent = TrimTransparent, BadgeScale = BadgeScale };
        }
    }

    /// <summary>
    /// Edge 图标合成器：以内嵌 Edge 徽标为主图，把用户图标以角标形式融合到左下角。
    /// 每个尺寸独立按矢量/高分辨率源绘制，保证 16–256 都清晰。
    /// </summary>
    public static class EdgeIconComposer
    {
        /// <summary>与 Edge 自带 Edge Profile.ico 一致的 8 个尺寸。</summary>
        public static readonly int[] DefaultSizes = { 16, 20, 24, 32, 40, 48, 64, 256 };

        private const string LogoResourceName = "EdgeIconFusion.Core.Assets.edge-logo.png";
        private static readonly object LogoGate = new object();
        private static byte[] _logoPng;
        private static SKBitmap _logoBitmap;
        private static SKImage _logoImage;

        public static byte[] EdgeLogoPng
        {
            get
            {
                if (_logoPng != null) return _logoPng;
                lock (LogoGate)
                {
                    if (_logoPng == null)
                    {
                        using (Stream stream = typeof(EdgeIconComposer).Assembly.GetManifestResourceStream(LogoResourceName))
                        {
                            if (stream == null) throw new InvalidOperationException("内嵌 Edge 徽标资源缺失：" + LogoResourceName);
                            using (var ms = new MemoryStream())
                            {
                                stream.CopyTo(ms);
                                _logoPng = ms.ToArray();
                            }
                        }
                    }
                    return _logoPng;
                }
            }
        }

        /// <summary>返回已解码到光栅内存并缓存的不可变 Edge 徽标 SKImage，避免每次 Compose 重复 PNG 解码。</summary>
        private static SKImage GetCachedLogoImage()
        {
            SKImage existing = _logoImage;
            if (existing != null) return existing;
            lock (LogoGate)
            {
                if (_logoImage == null)
                {
                    SKBitmap bmp = SKBitmap.Decode(EdgeLogoPng);
                    if (bmp == null) throw new InvalidOperationException("无法解码内嵌 Edge 徽标。");
                    bmp.SetImmutable();
                    SKImage img = SKImage.FromBitmap(bmp);
                    if (img == null)
                    {
                        bmp.Dispose();
                        throw new InvalidOperationException("无法创建内嵌 Edge 徽标图像。");
                    }
                    _logoBitmap = bmp;
                    _logoImage = img;
                }
                return _logoImage;
            }
        }

        public static SKBitmap Compose(LoadedIcon icon, int size, IconRenderOptions options = null)
        {
            if (icon == null) throw new ArgumentNullException(nameof(icon));
            if (size < 1 || size > 1024) throw new ArgumentOutOfRangeException(nameof(size), "输出尺寸必须在 1–1024 之间。");
            IconRenderOptions opt = options ?? new IconRenderOptions();

            var bitmap = new SKBitmap(new SKImageInfo(size, size, SKColorType.Bgra8888, SKAlphaType.Premul));
            try
            {
                using (var canvas = new SKCanvas(bitmap))
                {
                    canvas.Clear(SKColors.Transparent);
                    var sampling = new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear);

                    SKImage logo = GetCachedLogoImage();
                    canvas.DrawImage(logo, new SKRect(0, 0, logo.Width, logo.Height), new SKRect(0, 0, size, size), sampling, null);

                    SKImage cached = icon.CachedImage;
                    SKImage tempImage = null;
                    try
                    {
                        SKImage iconImage = cached ?? (tempImage = SKImage.FromBitmap(icon.Bitmap));
                        SKRectI cb = icon.ContentBounds;
                        SKRect srcRect = opt.TrimTransparent
                            ? new SKRect(cb.Left, cb.Top, cb.Right, cb.Bottom)
                            : new SKRect(0, 0, icon.Bitmap.Width, icon.Bitmap.Height);
                        if (srcRect.Width <= 0 || srcRect.Height <= 0)
                            throw new IconFusionException("图标没有可见内容，无法合成。");

                        float box = Math.Max(1f, size * (float)opt.EffectiveScale);
                        if (opt.UsePlate)
                        {
                            float margin = size * 0.012f;
                            if (box > size - margin * 2f) box = size - margin * 2f;
                            float bx = margin;
                            float by = size - box - margin;
                            float radius = box * 0.22f;
                            using (var platePaint = new SKPaint { Color = SKColors.White, IsAntialias = true, Style = SKPaintStyle.Fill })
                            {
                                canvas.DrawRoundRect(new SKRect(bx, by, bx + box, by + box), radius, radius, platePaint);
                            }

                            float pad = Math.Max(1f, box * 0.07f);
                            float inner = Math.Max(1f, box - 2f * pad);
                            float ix = bx + pad;
                            float iy = by + pad;
                            float innerRadius = Math.Max(1f, inner * 0.18f);
                            canvas.Save();
                            using (var clipRoundRect = new SKRoundRect(new SKRect(ix, iy, ix + inner, iy + inner), innerRadius, innerRadius))
                            {
                                canvas.ClipRoundRect(clipRoundRect, SKClipOperation.Intersect, true);
                            }
                            DrawFittedCentered(canvas, iconImage, srcRect, ix, iy, inner, sampling);
                            canvas.Restore();
                        }
                        else
                        {
                            DrawFittedBottomLeft(canvas, iconImage, srcRect, box, size, sampling);
                        }
                    }
                    finally
                    {
                        tempImage?.Dispose();
                    }
                    canvas.Flush();
                }
                return bitmap;
            }
            catch
            {
                bitmap.Dispose();
                throw;
            }
        }

        private static void DrawFittedCentered(SKCanvas canvas, SKImage image, SKRect src, float x, float y, float box, SKSamplingOptions sampling)
        {
            float scale = Math.Min(box / src.Width, box / src.Height);
            float dw = src.Width * scale;
            float dh = src.Height * scale;
            float dx = x + (box - dw) / 2f;
            float dy = y + (box - dh) / 2f;
            canvas.DrawImage(image, src, new SKRect(dx, dy, dx + dw, dy + dh), sampling, null);
        }

        private static void DrawFittedBottomLeft(SKCanvas canvas, SKImage image, SKRect src, float box, int canvasSize, SKSamplingOptions sampling)
        {
            float scale = Math.Min(box / src.Width, box / src.Height);
            float dw = src.Width * scale;
            float dh = src.Height * scale;
            float dx = 0f;
            float dy = canvasSize - dh;
            canvas.DrawImage(image, src, new SKRect(dx, dy, dx + dw, dy + dh), sampling, null);
        }

        public static byte[] RenderPng(LoadedIcon icon, int size, IconRenderOptions options = null)
        {
            using (SKBitmap bitmap = Compose(icon, size, options))
            {
                return IcoWriter.EncodePng(bitmap);
            }
        }

        /// <summary>生成多尺寸 ICO 字节。sizes 为空时使用与 Edge 原生图标一致的 8 个尺寸。</summary>
        public static byte[] BuildIco(LoadedIcon icon, IconRenderOptions options = null, int[] sizes = null)
        {
            int[] targetSizes = NormalizeSizes(sizes ?? DefaultSizes);
            var frames = new List<IcoFrame>(targetSizes.Length);
            for (int i = 0; i < targetSizes.Length; i++)
            {
                using (SKBitmap bitmap = Compose(icon, targetSizes[i], options))
                {
                    frames.Add(IcoWriter.CreateFrame(bitmap));
                }
            }
            return IcoWriter.Write(frames);
        }

        public static int[] NormalizeSizes(int[] sizes)
        {
            if (sizes == null || sizes.Length == 0) throw new ArgumentException("至少需要一个输出尺寸。", nameof(sizes));
            var list = new List<int>();
            var seen = new HashSet<int>();
            foreach (int s in sizes)
            {
                if (s < 1 || s > 256) throw new ArgumentOutOfRangeException(nameof(sizes), "输出尺寸必须在 1–256 之间。");
                if (seen.Add(s)) list.Add(s);
            }
            list.Sort();
            return list.ToArray();
        }
    }
}
