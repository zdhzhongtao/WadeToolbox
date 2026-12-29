using System;

namespace MdViewer.Core
{
    public enum PdfPaperSize { A4, A3, Letter, Legal }
    public enum PdfOrientationMode { Auto, Portrait, Landscape }
    public enum PdfMarginPreset { None, Compact, Normal, Wide }

    public sealed class PdfExportOptions
    {
        public PdfPaperSize PaperSize { get; set; } = PdfPaperSize.A4;
        public PdfOrientationMode Orientation { get; set; } = PdfOrientationMode.Auto;
        public PdfMarginPreset Margins { get; set; } = PdfMarginPreset.Normal;
        public bool HeaderFooter { get; set; }
        public bool KeepTheme { get; set; }
    }

    public sealed class PdfResolvedSettings
    {
        public double PageWidthInches { get; set; }
        public double PageHeightInches { get; set; }
        public double MarginInches { get; set; }
        public bool Landscape { get; set; }
        public bool ShouldPrintHeaderAndFooter { get; set; }
        public bool KeepTheme { get; set; }
    }

    /// <summary>PDF 导出参数纯计算逻辑（供 PdfExportDialog 与单测共用）。</summary>
    public static class PdfExportPlan
    {
        public static PdfResolvedSettings Resolve(PdfExportOptions options, bool wideMode)
        {
            options = options ?? new PdfExportOptions();

            double width, height;
            switch (options.PaperSize)
            {
                case PdfPaperSize.A3:
                    width = 11.69; height = 16.54; break;
                case PdfPaperSize.Letter:
                    width = 8.5; height = 11.0; break;
                case PdfPaperSize.Legal:
                    width = 8.5; height = 14.0; break;
                default:
                    width = 8.27; height = 11.69; break;
            }

            double margin;
            switch (options.Margins)
            {
                case PdfMarginPreset.None:
                    margin = 0.0; break;
                case PdfMarginPreset.Compact:
                    margin = 0.276; break; // 7mm
                case PdfMarginPreset.Wide:
                    margin = 0.787; break; // 20mm
                default:
                    margin = 0.472; break; // 12mm
            }

            bool landscape = options.Orientation == PdfOrientationMode.Landscape
                || (options.Orientation == PdfOrientationMode.Auto && wideMode);

            return new PdfResolvedSettings
            {
                PageWidthInches = width,
                PageHeightInches = height,
                MarginInches = margin,
                Landscape = landscape,
                ShouldPrintHeaderAndFooter = options.HeaderFooter,
                KeepTheme = options.KeepTheme
            };
        }
    }
}
