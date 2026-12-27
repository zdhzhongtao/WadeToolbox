using System;
using System.Collections.Generic;

namespace MdViewer.Core
{
    /// <summary>长图导出的一个纵向切片（CSS 像素坐标）。</summary>
    public sealed class PngExportSlice
    {
        public double Y { get; set; }
        public double Height { get; set; }
    }

    /// <summary>
    /// 长图 PNG 导出方案（纯计算，便于单测）：
    ///   · 普通长度文档保持原有「一次截整页」行为（最大边 16000px）；
    ///   · 超过 12000px 或需要明显缩小的超长文档改为按 Y 轴分片截图（每片 ≤ 8000 CSS px），
    ///     在 C# 侧拼接成一张完整高清长图，不再强行压缩到 0.25x；
    ///   · 手机版式固定 420px 窄栏 + 2x 像素密度，适合移动端阅读。
    /// </summary>
    public sealed class PngExportPlan
    {
        /// <summary>单次 CDP 截图的安全最大边（Chromium 约 16384px 上限，留余量）。</summary>
        public const double SingleMaxSide = 16000;
        /// <summary>超过这个 CSS 高度就改走分片拼接，避免整体缩放发糊。</summary>
        public const double SliceThreshold = 12000;
        /// <summary>单张切片的最大 CSS 高度。</summary>
        public const double SliceMaxHeight = 8000;
        /// <summary>拼接结果的最大像素高度（WPF RenderTargetBitmap 安全上限约 32767）。</summary>
        public const int MaxOutputHeight = 30000;
        /// <summary>拼接结果的最大总像素数（控制内存占用）。</summary>
        public const double MaxTotalPixels = 48000000;
        /// <summary>极端超长文档的缩放下限（防止算出 0 或负值）。</summary>
        public const double MinScale = 0.05;
        public const double MobileWidth = 420;
        public const double MobileScale = 2.0;

        public bool Mobile { get; set; }
        public double Width { get; set; }
        public double Height { get; set; }
        public double Scale { get; set; }
        public bool Sliced { get; set; }
        public List<PngExportSlice> Slices { get; set; } = new List<PngExportSlice>();

        public int PixelWidth
        {
            get { return Math.Max(1, (int)Math.Round(Width * Scale)); }
        }

        public int PixelHeight
        {
            get { return Math.Max(1, (int)Math.Round(Height * Scale)); }
        }

        public static PngExportPlan Compute(double width, double height, bool mobile)
        {
            width = Math.Max(320, Math.Min(8000, width));
            height = Math.Max(200, height);

            double scale = mobile ? MobileScale : 1.0;

            // 输出高度 / 总像素上限：按需缩小，避免 RenderTargetBitmap 超限或吃光内存
            if (height * scale > MaxOutputHeight) scale = MaxOutputHeight / height;
            double totalPixels = width * height * scale * scale;
            if (totalPixels > MaxTotalPixels) scale = Math.Sqrt(MaxTotalPixels / (width * height));
            if (scale < MinScale) scale = MinScale;

            var plan = new PngExportPlan
            {
                Mobile = mobile,
                Width = width,
                Height = height,
                Scale = scale
            };

            bool single = height * scale <= SingleMaxSide && height <= SliceThreshold;
            plan.Sliced = !single;

            if (single)
            {
                plan.Slices.Add(new PngExportSlice { Y = 0, Height = height });
                return plan;
            }

            double step = SliceMaxHeight;
            // 高倍率下（手机 2x）保证单片设备像素高度仍不超过单次截图上限
            if (step * scale > SingleMaxSide) step = SingleMaxSide / scale;
            if (step < 200) step = 200;

            for (double y = 0; y < height - 0.001; y += step)
            {
                double sliceHeight = Math.Min(step, height - y);
                plan.Slices.Add(new PngExportSlice { Y = y, Height = sliceHeight });
            }
            return plan;
        }
    }
}
