using System.IO;
using System.IO.Compression;
using System.Text;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class DocxExportTests
    {
        private static string ReadEntry(byte[] bytes, string name)
        {
            using (var memory = new MemoryStream(bytes))
            using (var zip = new ZipArchive(memory, ZipArchiveMode.Read))
            {
                var entry = zip.GetEntry(name);
                Assert.NotNull(entry);
                using (var stream = entry.Open())
                using (var reader = new StreamReader(stream, Encoding.UTF8))
                    return reader.ReadToEnd();
            }
        }

        [Fact]
        public void 生成真正OOXML包并包含altChunk正文()
        {
            string page =
                "<!DOCTYPE html><html><head><meta charset=\"utf-8\"><style>body{font-family:sans-serif}</style></head>" +
                "<body><h1>标题</h1><p>正文内容</p></body></html>";

            byte[] docx = DocxExport.Build(page, "导出的文档");

            Assert.True(docx.Length > 200);
            Assert.Equal(0x50, docx[0]);
            Assert.Equal(0x4B, docx[1]);

            string contentTypes = ReadEntry(docx, "[Content_Types].xml");
            Assert.Contains("wordprocessingml.document.main+xml", contentTypes);
            Assert.Contains("Extension=\"html\"", contentTypes);

            string rels = ReadEntry(docx, "_rels/.rels");
            Assert.Contains("word/document.xml", rels);

            string document = ReadEntry(docx, "word/document.xml");
            Assert.Contains("<w:altChunk r:id=\"htmlChunk\"/>", document);

            string chunk = ReadEntry(docx, "word/afchunk.html");
            Assert.Contains("<h1>标题</h1>", chunk);
            Assert.Contains("正文内容", chunk);
            Assert.Contains("xmlns:w=", chunk);

            string core = ReadEntry(docx, "docProps/core.xml");
            Assert.Contains("<dc:title>导出的文档</dc:title>", core);
        }

        [Fact]
        public void 标题里的XML特殊字符会被转义()
        {
            byte[] docx = DocxExport.Build("<p>x</p>", "A & B <C>");
            string core = ReadEntry(docx, "docProps/core.xml");
            Assert.Contains("A &amp; B &lt;C&gt;", core);
        }
    }
}
