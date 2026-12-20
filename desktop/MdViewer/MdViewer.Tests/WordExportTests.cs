using MdViewer.Core;

namespace MdViewer.Tests
{
    public class WordExportTests
    {
        [Fact]
        public void 包成Word兼容HTML并保留原正文()
        {
            string page =
                "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>原文</title></head>" +
                "<body><h1>标题</h1><p>正文</p></body></html>";

            string word = WordExport.Wrap(page, "导出的文档");

            Assert.Contains("xmlns:o=\"urn:schemas-microsoft-com:office:office\"", word);
            Assert.Contains("xmlns:w=\"urn:schemas-microsoft-com:office:word\"", word);
            Assert.Contains("<w:WordDocument>", word);
            Assert.Contains("@page { size: A4; margin: 2cm; }", word);
            Assert.Contains("<h1>标题</h1><p>正文</p>", word);
            Assert.Contains("<title>原文</title>", word);
        }

        [Fact]
        public void 空内容也能包成可打开的文档()
        {
            string word = WordExport.Wrap(null, null);

            Assert.Contains("<html", word);
            Assert.Contains("<body></body>", word);
            Assert.Contains("<title>文档</title>", word);
        }
    }
}
