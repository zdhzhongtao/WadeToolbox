using System;
using System.IO;
using System.Text;
using SkiaSharp;
using Svg.Skia;

namespace EdgeIconFusion.Core
{
    /// <summary>解码并规范化后的源图标。Bitmap 始终为 Bgra8888/Premul 且最长边不超过 1024。</summary>
    public sealed class LoadedIcon : IDisposable
    {
        private bool _disposed;

        public SKBitmap Bitmap { get; }
        /// <summary>缓存的不可变 SKImage（与不可变 Bitmap 共享像素缓冲区，零拷贝、支持多线程并发绘制）。</summary>
        internal SKImage CachedImage { get; }
        /// <summary>去掉透明边距后的内容包围盒（像素坐标，右/下为开区间）。</summary>
        public SKRectI ContentBounds { get; }
        public string FormatLabel { get; }
        public int OriginalWidth { get; }
        public int OriginalHeight { get; }
        public int Width => Bitmap.Width;
        public int Height => Bitmap.Height;

        public LoadedIcon(SKBitmap bitmap, SKRectI contentBounds, string formatLabel, int originalWidth, int originalHeight)
        {
            Bitmap = bitmap ?? throw new ArgumentNullException(nameof(bitmap));
            Bitmap.SetImmutable();
            CachedImage = SKImage.FromBitmap(Bitmap);
            ContentBounds = contentBounds;
            FormatLabel = formatLabel ?? string.Empty;
            OriginalWidth = originalWidth;
            OriginalHeight = originalHeight;
        }

        public byte[] EncodePng()
        {
            if (_disposed) throw new ObjectDisposedException(nameof(LoadedIcon));
            using (SKData data = CachedImage != null
                ? CachedImage.Encode(SKEncodedImageFormat.Png, 100)
                : Bitmap.Encode(SKEncodedImageFormat.Png, 100))
            {
                if (data == null) throw new IconFusionException("PNG 编码失败。");
                return data.ToArray();
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            CachedImage?.Dispose();
            Bitmap?.Dispose();
        }
    }

    /// <summary>
    /// 读取任意来源图标：SVG（Svg.Skia 矢量渲染）、ICO（自动取最大帧）、PNG / JPG / BMP / GIF / WebP（SkiaSharp）。
    /// 自动应用 EXIF 方向、限制超大图尺寸并计算透明边距包围盒。
    /// </summary>
    public static class IconImageLoader
    {
        public const int MaxInputDimension = 1024;
        public const long MaxFileBytes = 64L * 1024 * 1024;
        private const long MaxVectorPixels = 4L * 1024 * 1024;

        public const string FileDialogFilter =
            "图标文件 (*.svg;*.ico;*.png;*.jpg;*.jpeg;*.bmp;*.gif;*.webp)|*.svg;*.ico;*.png;*.jpg;*.jpeg;*.bmp;*.gif;*.webp|所有文件 (*.*)|*.*";

        public static LoadedIcon Load(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) throw new IconFusionException("请选择图标文件。");
            string fullPath;
            try { fullPath = Path.GetFullPath(path); }
            catch (Exception ex) { throw new IconFusionException("图标文件路径无效：" + ex.Message, ex); }
            if (!File.Exists(fullPath)) throw new IconFusionException("找不到图标文件：" + fullPath);

            var info = new FileInfo(fullPath);
            if (info.Length <= 0) throw new IconFusionException("图标文件为空。");
            if (info.Length > MaxFileBytes) throw new IconFusionException("图标文件过大（超过 64 MB），请先缩小后再试。");

            byte[] bytes;
            try { bytes = File.ReadAllBytes(fullPath); }
            catch (Exception ex) { throw new IconFusionException("读取图标文件失败：" + ex.Message, ex); }
            return LoadBytes(bytes, fullPath);
        }

        public static LoadedIcon LoadBytes(byte[] data, string fileNameHint = null)
        {
            if (data == null || data.Length == 0) throw new IconFusionException("图标内容为空。");
            if (LooksLikeSvg(data, fileNameHint)) return LoadSvg(data);
            return LoadRaster(data);
        }

        /// <summary>从已解码的 SKBitmap 创建规范化的 LoadedIcon（会接管或克隆 source；不会修改原图）。</summary>
        public static LoadedIcon LoadFromBitmap(SKBitmap source, string formatLabel = "剪贴板")
        {
            if (source == null) throw new IconFusionException("图标内容为空。");
            if (source.Width <= 0 || source.Height <= 0) throw new IconFusionException("图片尺寸无效。");
            if ((long)source.Width * source.Height > 64L * 1024 * 1024)
                throw new IconFusionException("图片尺寸过大，无法处理。");

            int originalWidth = source.Width;
            int originalHeight = source.Height;

            SKBitmap normalized = null;
            try
            {
                int maxEdge = Math.Max(originalWidth, originalHeight);
                int targetW = originalWidth;
                int targetH = originalHeight;
                if (maxEdge > MaxInputDimension)
                {
                    double scale = (double)MaxInputDimension / maxEdge;
                    targetW = Math.Max(1, (int)Math.Round(originalWidth * scale));
                    targetH = Math.Max(1, (int)Math.Round(originalHeight * scale));
                }

                normalized = new SKBitmap(new SKImageInfo(targetW, targetH, SKColorType.Bgra8888, SKAlphaType.Premul));
                using (var canvas = new SKCanvas(normalized))
                {
                    canvas.Clear(SKColors.Transparent);
                    canvas.DrawBitmap(source, new SKRect(0, 0, originalWidth, originalHeight), new SKRect(0, 0, targetW, targetH),
                        new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear), null);
                    canvas.Flush();
                }

                SKRectI bounds = ComputeContentBounds(normalized);
                if (bounds.Width <= 0 || bounds.Height <= 0)
                    throw new IconFusionException("图标内容完全透明，无法生成。");

                return new LoadedIcon(normalized, bounds, string.IsNullOrWhiteSpace(formatLabel) ? "图片" : formatLabel, originalWidth, originalHeight);
            }
            catch
            {
                normalized?.Dispose();
                throw;
            }
        }

        private static bool LooksLikeSvg(byte[] data, string hint)
        {
            if (!string.IsNullOrEmpty(hint) && hint.EndsWith(".svg", StringComparison.OrdinalIgnoreCase)) return true;
            int start = 0;
            if (data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF) start = 3;
            int len = Math.Min(data.Length - start, 1024);
            if (len <= 0) return false;
            string head = Encoding.UTF8.GetString(data, start, len).TrimStart();
            if (head.StartsWith("<svg", StringComparison.OrdinalIgnoreCase)) return true;
            if (head.StartsWith("<?xml", StringComparison.OrdinalIgnoreCase) || head.StartsWith("<!DOCTYPE svg", StringComparison.OrdinalIgnoreCase))
                return head.IndexOf("<svg", StringComparison.OrdinalIgnoreCase) >= 0;
            return false;
        }

        private static LoadedIcon LoadSvg(byte[] bytes)
        {
            try
            {
                using (var svg = new SKSvg())
                {
                    using (var stream = new MemoryStream(bytes))
                    {
                        SKPicture picture = svg.Load(stream);
                        if (picture == null) throw new IconFusionException("SVG 解析失败：未生成图形内容。");
                        SKRect cull = picture.CullRect;
                        if (!(cull.Width > 0f) || !(cull.Height > 0f) || float.IsNaN(cull.Width) || float.IsNaN(cull.Height) || float.IsInfinity(cull.Width) || float.IsInfinity(cull.Height))
                            throw new IconFusionException("SVG 尺寸无效（宽或高为 0）。");

                        int origW = Math.Max(1, (int)Math.Round(cull.Width));
                        int origH = Math.Max(1, (int)Math.Round(cull.Height));

                        double maxEdge = Math.Max(cull.Width, cull.Height);
                        double scale = MaxInputDimension / maxEdge;
                        double wd = cull.Width * scale;
                        double hd = cull.Height * scale;
                        double pixels = wd * hd;
                        if (pixels > MaxVectorPixels)
                        {
                            double k = Math.Sqrt(MaxVectorPixels / pixels);
                            wd *= k;
                            hd *= k;
                            scale *= k;
                        }
                        int w = Math.Max(1, (int)Math.Round(wd));
                        int h = Math.Max(1, (int)Math.Round(hd));

                        var bitmap = new SKBitmap(new SKImageInfo(w, h, SKColorType.Bgra8888, SKAlphaType.Premul));
                        try
                        {
                            using (var canvas = new SKCanvas(bitmap))
                            {
                                canvas.Clear(SKColors.Transparent);
                                canvas.Translate((float)(-cull.Left * scale), (float)(-cull.Top * scale));
                                canvas.Scale((float)scale);
                                using (var paint = new SKPaint { IsAntialias = true })
                                {
                                    canvas.DrawPicture(picture, paint);
                                }
                                canvas.Flush();
                            }
                            SKRectI bounds = ComputeContentBounds(bitmap);
                            if (bounds.Width <= 0 || bounds.Height <= 0)
                                throw new IconFusionException("SVG 内容完全透明，无法生成图标。");
                            return new LoadedIcon(bitmap, bounds, "SVG", origW, origH);
                        }
                        catch
                        {
                            bitmap.Dispose();
                            throw;
                        }
                    }
                }
            }
            catch (IconFusionException) { throw; }
            catch (Exception ex)
            {
                throw new IconFusionException("SVG 解析失败：" + ex.Message, ex);
            }
        }

        private static LoadedIcon LoadRaster(byte[] bytes)
        {
            SKBitmap decoded = null;
            SKEncodedOrigin origin;
            string formatLabel;
            int originalWidth;
            int originalHeight;

            try
            {
                using (var stream = new MemoryStream(bytes, writable: false))
                using (SKCodec codec = SKCodec.Create(stream))
                {
                    if (codec == null)
                        throw new IconFusionException("无法识别的图标格式（支持 SVG / ICO / PNG / JPG / BMP / GIF / WebP）。");

                    SKImageInfo info = codec.Info;
                    origin = codec.EncodedOrigin;
                    SKEncodedImageFormat encodedFormat = codec.EncodedFormat;
                    formatLabel = FormatLabel(encodedFormat);

                    if (info.Width <= 0 || info.Height <= 0)
                        throw new IconFusionException("图片尺寸无效。");
                    if ((long)info.Width * info.Height > 64L * 1024 * 1024)
                        throw new IconFusionException("图片尺寸过大，无法处理。");

                    bool swapDims = origin == SKEncodedOrigin.LeftTop || origin == SKEncodedOrigin.RightTop
                        || origin == SKEncodedOrigin.RightBottom || origin == SKEncodedOrigin.LeftBottom;
                    originalWidth = swapDims ? info.Height : info.Width;
                    originalHeight = swapDims ? info.Width : info.Height;

                    // 优先用同一 SKCodec 单次直接解码为 Bgra8888/Premul，避免二次解码与格式转换拷贝
                    int decodeW = info.Width;
                    int decodeH = info.Height;
                    int maxEdge = Math.Max(decodeW, decodeH);
                    if (encodedFormat != SKEncodedImageFormat.Ico && maxEdge > MaxInputDimension)
                    {
                        SKSizeI scaled = codec.GetScaledDimensions((float)MaxInputDimension / maxEdge);
                        if (scaled.Width > 0 && scaled.Height > 0 && Math.Max(scaled.Width, scaled.Height) >= MaxInputDimension)
                        {
                            decodeW = scaled.Width;
                            decodeH = scaled.Height;
                        }
                    }

                    var targetInfo = new SKImageInfo(decodeW, decodeH, SKColorType.Bgra8888, SKAlphaType.Premul);
                    var candidate = new SKBitmap(targetInfo);
                    SKCodecResult codecResult = codec.GetPixels(targetInfo, candidate.GetPixels());
                    if (codecResult == SKCodecResult.Success || codecResult == SKCodecResult.IncompleteInput)
                    {
                        decoded = candidate;
                    }
                    else
                    {
                        candidate.Dispose();
                        // 回退到完整尺寸单次解码
                        if (decodeW != info.Width || decodeH != info.Height)
                        {
                            var fullInfo = new SKImageInfo(info.Width, info.Height, SKColorType.Bgra8888, SKAlphaType.Premul);
                            var fullCandidate = new SKBitmap(fullInfo);
                            SKCodecResult fullRes = codec.GetPixels(fullInfo, fullCandidate.GetPixels());
                            if (fullRes == SKCodecResult.Success || fullRes == SKCodecResult.IncompleteInput)
                            {
                                decoded = fullCandidate;
                            }
                            else
                            {
                                fullCandidate.Dispose();
                            }
                        }
                    }
                }
            }
            catch (IconFusionException) { throw; }
            catch (Exception ex)
            {
                throw new IconFusionException("无法识别的图标格式（支持 SVG / ICO / PNG / JPG / BMP / GIF / WebP）。", ex);
            }

            if (decoded == null)
            {
                try { decoded = SKBitmap.Decode(bytes); }
                catch (Exception ex) { throw new IconFusionException("图片解码失败：" + ex.Message, ex); }
                if (decoded == null) throw new IconFusionException("图片解码失败，文件可能已损坏。");
            }

            try
            {
                decoded = ApplyOrientationAndDownscale(decoded, origin, MaxInputDimension);
                decoded = EnsureNormalized(decoded);

                SKRectI bounds = ComputeContentBounds(decoded);
                if (bounds.Width <= 0 || bounds.Height <= 0)
                    throw new IconFusionException("图标内容完全透明，无法生成。");
                return new LoadedIcon(decoded, bounds, formatLabel, originalWidth, originalHeight);
            }
            catch
            {
                decoded?.Dispose();
                throw;
            }
        }

        private static string FormatLabel(SKEncodedImageFormat format)
        {
            switch (format)
            {
                case SKEncodedImageFormat.Jpeg: return "JPG";
                case SKEncodedImageFormat.Png: return "PNG";
                case SKEncodedImageFormat.Ico: return "ICO";
                case SKEncodedImageFormat.Gif: return "GIF";
                case SKEncodedImageFormat.Bmp: return "BMP";
                case SKEncodedImageFormat.Webp: return "WEBP";
                default: return format.ToString().ToUpperInvariant();
            }
        }

        /// <summary>合并 EXIF 旋转校正与超大图缩放为单次绘制，减少大位图中间分配。</summary>
        private static SKBitmap ApplyOrientationAndDownscale(SKBitmap source, SKEncodedOrigin origin, int maxDimension)
        {
            if (source == null) return null;
            if (origin == SKEncodedOrigin.TopLeft)
                return DownscaleIfNeeded(source, maxDimension);

            int sw = source.Width;
            int sh = source.Height;
            bool swap = origin == SKEncodedOrigin.LeftTop || origin == SKEncodedOrigin.RightTop
                || origin == SKEncodedOrigin.RightBottom || origin == SKEncodedOrigin.LeftBottom;
            int orientedW = swap ? sh : sw;
            int orientedH = swap ? sw : sh;

            int maxEdge = Math.Max(orientedW, orientedH);
            double scale = maxEdge > maxDimension ? (double)maxDimension / maxEdge : 1.0;
            int dw = Math.Max(1, (int)Math.Round(orientedW * scale));
            int dh = Math.Max(1, (int)Math.Round(orientedH * scale));

            SKMatrix orientMatrix;
            switch (origin)
            {
                case SKEncodedOrigin.TopRight:
                    orientMatrix = new SKMatrix(-1f, 0f, sw, 0f, 1f, 0f, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.BottomRight:
                    orientMatrix = new SKMatrix(-1f, 0f, sw, 0f, -1f, sh, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.BottomLeft:
                    orientMatrix = new SKMatrix(1f, 0f, 0f, 0f, -1f, sh, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.LeftTop:
                    orientMatrix = new SKMatrix(0f, 1f, 0f, 1f, 0f, 0f, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.RightTop:
                    orientMatrix = new SKMatrix(0f, -1f, sh, 1f, 0f, 0f, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.RightBottom:
                    orientMatrix = new SKMatrix(0f, -1f, sh, -1f, 0f, sw, 0f, 0f, 1f);
                    break;
                case SKEncodedOrigin.LeftBottom:
                    orientMatrix = new SKMatrix(0f, 1f, 0f, -1f, 0f, sw, 0f, 0f, 1f);
                    break;
                default:
                    return DownscaleIfNeeded(source, maxDimension);
            }

            var dst = new SKBitmap(new SKImageInfo(dw, dh, SKColorType.Bgra8888, SKAlphaType.Premul));
            try
            {
                using (var canvas = new SKCanvas(dst))
                {
                    canvas.Clear(SKColors.Transparent);
                    if (scale < 1.0)
                    {
                        float sx = (float)dw / orientedW;
                        float sy = (float)dh / orientedH;
                        canvas.Scale(sx, sy);
                    }
                    canvas.Concat(in orientMatrix);
                    canvas.DrawBitmap(source, 0, 0, new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear), null);
                    canvas.Flush();
                }
                source.Dispose();
                return dst;
            }
            catch
            {
                dst.Dispose();
                return DownscaleIfNeeded(source, maxDimension);
            }
        }

        private static SKBitmap EnsureNormalized(SKBitmap source)
        {
            if (source == null) return null;
            if (source.ColorType == SKColorType.Bgra8888 && source.AlphaType == SKAlphaType.Premul) return source;

            var dst = new SKBitmap(new SKImageInfo(source.Width, source.Height, SKColorType.Bgra8888, SKAlphaType.Premul));
            try
            {
                using (var canvas = new SKCanvas(dst))
                {
                    canvas.Clear(SKColors.Transparent);
                    canvas.DrawBitmap(source, 0, 0, new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear), null);
                    canvas.Flush();
                }
                source.Dispose();
                return dst;
            }
            catch
            {
                dst.Dispose();
                return source;
            }
        }

        private static SKBitmap DownscaleIfNeeded(SKBitmap source, int maxDimension)
        {
            int maxEdge = Math.Max(source.Width, source.Height);
            if (maxEdge <= maxDimension) return source;
            double scale = (double)maxDimension / maxEdge;
            int nw = Math.Max(1, (int)Math.Round(source.Width * scale));
            int nh = Math.Max(1, (int)Math.Round(source.Height * scale));
            SKBitmap resized = null;
            try
            {
                resized = source.Resize(
                    new SKImageInfo(nw, nh, SKColorType.Bgra8888, SKAlphaType.Premul),
                    new SKSamplingOptions(SKFilterMode.Linear, SKMipmapMode.Linear));
            }
            catch
            {
                resized = null;
            }
            if (resized == null) return source;
            source.Dispose();
            return resized;
        }

        /// <summary>计算 alpha &gt; threshold 的最小包围盒；完全透明返回 SKRectI.Empty。零分配直读像素缓冲区。</summary>
        public static SKRectI ComputeContentBounds(SKBitmap bitmap, byte alphaThreshold = 8)
        {
            if (bitmap == null) return SKRectI.Empty;
            int w = bitmap.Width;
            int h = bitmap.Height;
            if (w <= 0 || h <= 0) return SKRectI.Empty;
            if (bitmap.AlphaType == SKAlphaType.Opaque) return new SKRectI(0, 0, w, h);

            int minX = w, minY = h, maxX = -1, maxY = -1;
            if (bitmap.ColorType == SKColorType.Bgra8888 || bitmap.ColorType == SKColorType.Rgba8888)
            {
                ReadOnlySpan<byte> span = bitmap.GetPixelSpan();
                int rowBytes = bitmap.RowBytes;
                if (span.Length >= rowBytes * (h - 1) + w * 4)
                {
                    for (int y = 0; y < h; y++)
                    {
                        int rowStart = y * rowBytes;
                        int rowMinX = -1;
                        int rowMaxX = -1;
                        // 先从左找首个可见像素
                        for (int x = 0; x < w; x++)
                        {
                            if (span[rowStart + (x << 2) + 3] > alphaThreshold)
                            {
                                rowMinX = x;
                                break;
                            }
                        }
                        if (rowMinX < 0) continue;
                        // 再从右找末个可见像素（避免扫描行内已确定在包围盒中间的像素）
                        for (int x = w - 1; x >= rowMinX; x--)
                        {
                            if (span[rowStart + (x << 2) + 3] > alphaThreshold)
                            {
                                rowMaxX = x;
                                break;
                            }
                        }
                        if (rowMinX < minX) minX = rowMinX;
                        if (rowMaxX > maxX) maxX = rowMaxX;
                        if (y < minY) minY = y;
                        maxY = y;
                    }
                    if (maxX < minX) return SKRectI.Empty;
                    return new SKRectI(minX, minY, maxX + 1, maxY + 1);
                }
            }

            SKColor[] pixels = bitmap.Pixels;
            for (int y = 0; y < h; y++)
            {
                int row = y * w;
                for (int x = 0; x < w; x++)
                {
                    if (pixels[row + x].Alpha > alphaThreshold)
                    {
                        if (x < minX) minX = x;
                        if (x > maxX) maxX = x;
                        if (y < minY) minY = y;
                        if (y > maxY) maxY = y;
                    }
                }
            }
            if (maxX < minX) return SKRectI.Empty;
            return new SKRectI(minX, minY, maxX + 1, maxY + 1);
        }
    }
}
