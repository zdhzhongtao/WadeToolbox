using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using MdViewer.Core;

namespace MdViewer
{
    /// <summary>
    /// 阅读页右键「复制图片」：把右键点中的图片放进系统剪贴板，
    /// 可以直接 Ctrl+V 粘贴到微信 / 飞书 / Word / 画图等程序。
    /// 支持文档目录内的本地图片（含压缩包解压缓存里的图片）、data: 内联图片与 EPUB 图片。
    /// </summary>
    public partial class MainWindow
    {
        private async Task CopyImageFromPageAsync(string sourceUri)
        {
            if (string.IsNullOrWhiteSpace(sourceUri)) return;
            try
            {
                byte[] bytes = null;
                string localPath = ImageCopySource.ResolveLocalFile(sourceUri, CurrentImageHost(), CurrentImageBaseDir());
                if (!string.IsNullOrEmpty(localPath))
                {
                    string path = localPath;
                    bytes = await Task.Run(() => ReadImageBytesForClipboard(path));
                }
                else
                {
                    bytes = ImageCopySource.DecodeDataUri(sourceUri);
                }

                if (bytes == null || bytes.Length == 0)
                {
                    ShowToast("复制图片失败", "只能复制文档里的本地图片或内联图片，文件可能已不存在", null);
                    return;
                }

                BitmapSource bitmap = await Task.Run(() => DecodeImageForClipboard(bytes));
                if (bitmap == null)
                {
                    bool svg = sourceUri.IndexOf("svg", StringComparison.OrdinalIgnoreCase) >= 0
                        || (localPath != null && string.Equals(Path.GetExtension(localPath), ".svg", StringComparison.OrdinalIgnoreCase));
                    ShowToast("复制图片失败", svg ? "SVG 矢量图暂不支持复制为位图" : "图片格式无法解码", null);
                    return;
                }

                var data = new DataObject();
                data.SetImage(bitmap);
                using (var png = new MemoryStream())
                {
                    var encoder = new PngBitmapEncoder();
                    encoder.Frames.Add(BitmapFrame.Create(bitmap));
                    encoder.Save(png);
                    png.Position = 0;
                    data.SetData("PNG", png);
                    Clipboard.SetDataObject(data, true);
                }
                StatusRight.Text = "已复制图片";
                ShowToast("已复制图片");
            }
            catch (Exception ex)
            {
                Log.Error("复制图片失败", ex);
                ShowToast("复制图片失败", ex.Message, null);
            }
        }

        /// <summary>当前文档图片虚拟域名对应的根目录（与 Render 里映射给 WebView 的目录一致）。</summary>
        private string CurrentImageBaseDir()
        {
            if (_currentKind == KindEpub && _epub != null && !string.IsNullOrWhiteSpace(_epub.RootDir))
                return _epub.RootDir;
            if (_session.IsUntitled || string.IsNullOrEmpty(_currentPath))
            {
                return string.IsNullOrEmpty(_draftId) ? null : Path.Combine(ImageStore.DraftRoot, _draftId);
            }
            return Path.GetDirectoryName(_currentPath);
        }

        private string CurrentImageHost()
        {
            return _currentKind == KindEpub ? _epubHost : _docHost;
        }

        private static byte[] ReadImageBytesForClipboard(string fullPath)
        {
            try
            {
                var info = new FileInfo(fullPath);
                if (!info.Exists || info.Length <= 0 || info.Length > ImageCopySource.MaxImageBytes) return null;
                return File.ReadAllBytes(fullPath);
            }
            catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is OutOfMemoryException)
            {
                return null;
            }
        }

        private static BitmapSource DecodeImageForClipboard(byte[] bytes)
        {
            try
            {
                // 在后台线程解码：把像素拷成一份独立的 Bgra32 位图再冻结，
                // 不依赖解码器内部状态，之后在 UI 线程编码 PNG / 放剪贴板都不会再跨线程访问。
                BitmapSource source;
                using (var stream = new MemoryStream(bytes))
                {
                    BitmapDecoder decoder = BitmapDecoder.Create(stream,
                        BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
                    if (decoder.Frames == null || decoder.Frames.Count == 0) return null;
                    source = decoder.Frames[0];
                }
                var converted = new FormatConvertedBitmap(source, PixelFormats.Bgra32, null, 0);
                int width = converted.PixelWidth;
                int height = converted.PixelHeight;
                if (width <= 0 || height <= 0) return null;
                int stride = width * 4;
                var pixels = new byte[(long)stride * height > int.MaxValue ? 0 : stride * height];
                if (pixels.Length == 0) return null;
                converted.CopyPixels(pixels, stride, 0);
                BitmapSource frozen = BitmapSource.Create(width, height, 96, 96,
                    PixelFormats.Bgra32, null, pixels, stride);
                frozen.Freeze();
                return frozen;
            }
            catch (Exception)
            {
                return null;
            }
        }
    }
}
