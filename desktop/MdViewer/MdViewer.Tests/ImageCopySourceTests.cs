using System;
using System.IO;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class ImageCopySourceTests
    {
        [Fact]
        public void 虚拟域名地址能还原成文档目录内的本地图片()
        {
            using (var dir = new TempDir())
            {
                string imagePath = dir.File(@"img\a b.webp", new byte[] { 1, 2, 3, 4 });

                string uri = "https://md-doc.local/img/a%20b.webp?_mdv=1";
                Assert.Equal(Path.GetFullPath(imagePath), ImageCopySource.ResolveLocalFile(uri, "md-doc.local", dir.Path));

                // 别的虚拟域名、空域名、不同主机都不认
                Assert.Null(ImageCopySource.ResolveLocalFile(uri, "md1.local", dir.Path));
                Assert.Null(ImageCopySource.ResolveLocalFile(uri, null, dir.Path));
                Assert.Null(ImageCopySource.ResolveLocalFile("https://example.com/img/a%20b.webp", "md-doc.local", dir.Path));
            }
        }

        [Fact]
        public void 相对地址不能跳出文档目录()
        {
            using (var dir = new TempDir())
            {
                string outsideName = "outside-" + Guid.NewGuid().ToString("N") + ".png";
                string outside = Path.Combine(Path.GetDirectoryName(dir.Path), outsideName);
                File.WriteAllBytes(outside, new byte[] { 9, 9 });
                try
                {
                    string uri = "https://md-doc.local/%2e%2e/" + outsideName;
                    Assert.Null(ImageCopySource.ResolveLocalFile(uri, "md-doc.local", dir.Path));
                }
                finally
                {
                    try { File.Delete(outside); } catch { }
                }
            }
        }

        [Fact]
        public void data内联图片能解码为原始字节()
        {
            byte[] payload = { 0x89, 0x50, 0x4E, 0x47, 1, 2, 3 };
            string uri = "data:image/png;base64," + Convert.ToBase64String(payload);

            Assert.Equal(payload, ImageCopySource.DecodeDataUri(uri));
            Assert.Null(ImageCopySource.DecodeDataUri("https://md-doc.local/a.png"));
            Assert.Null(ImageCopySource.DecodeDataUri("data:image/png;base64,@@@"));
            Assert.Null(ImageCopySource.DecodeDataUri(""));
        }

        [Fact]
        public void file协议地址与普通远程地址的处理()
        {
            using (var dir = new TempDir())
            {
                string imagePath = dir.File("pic.png", new byte[] { 1, 2 });
                string fileUri = new Uri(imagePath).AbsoluteUri;

                Assert.Equal(Path.GetFullPath(imagePath), ImageCopySource.ResolveLocalFile(fileUri, null, dir.Path));
                Assert.Null(ImageCopySource.ResolveLocalFile("https://example.com/pic.png", "md-doc.local", dir.Path));
                Assert.Null(ImageCopySource.ResolveLocalFile("https://md-doc.local/missing.png", "md-doc.local", dir.Path));
            }
        }
    }
}
