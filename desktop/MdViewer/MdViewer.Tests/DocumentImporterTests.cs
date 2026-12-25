using System;
using System.IO;
using System.IO.Compression;
using System.Text;
using MdViewer.Core.Importers;

namespace MdViewer.Tests
{
    public class DocumentImporterTests
    {
        private static string CreateZip(string path, params (string EntryName, string Content)[] entries)
        {
            using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write))
            using (var zip = new ZipArchive(fs, ZipArchiveMode.Create))
            {
                foreach (var (name, content) in entries)
                {
                    var e = zip.CreateEntry(name);
                    using (var w = new StreamWriter(e.Open(), new UTF8Encoding(false)))
                        w.Write(content);
                }
            }
            return path;
        }

        [Fact]
        public void 原生DOCX转换支持标题加粗斜体链接列表与表格()
        {
            using (var dir = new TempDir())
            {
                string docx = Path.Combine(dir.Path, "spec.docx");
                CreateZip(docx,
                    ("word/styles.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <w:styles xmlns:w=""http://schemas.openxmlformats.org/wordprocessingml/2006/main"">
                          <w:style w:type=""paragraph"" w:styleId=""Heading1""><w:name w:val=""heading 1""/></w:style>
                          <w:style w:type=""paragraph"" w:styleId=""CN2""><w:name w:val=""标题 2""/></w:style>
                        </w:styles>"),
                    ("word/numbering.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <w:numbering xmlns:w=""http://schemas.openxmlformats.org/wordprocessingml/2006/main"">
                          <w:abstractNum w:abstractNumId=""1"">
                            <w:lvl w:ilvl=""0""><w:numFmt w:val=""decimal""/></w:lvl>
                          </w:abstractNum>
                          <w:num w:numId=""10""><w:abstractNumId w:val=""1""/></w:num>
                        </w:numbering>"),
                    ("word/_rels/document.xml.rels",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <Relationships xmlns=""http://schemas.openxmlformats.org/package/2006/relationships"">
                          <Relationship Id=""rId1"" Target=""https://example.com"" />
                        </Relationships>"),
                    ("word/document.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <w:document xmlns:w=""http://schemas.openxmlformats.org/wordprocessingml/2006/main""
                                    xmlns:r=""http://schemas.openxmlformats.org/officeDocument/2006/relationships"">
                          <w:body>
                            <w:p><w:pPr><w:pStyle w:val=""Heading1""/></w:pPr><w:r><w:t>项目总览</w:t></w:r></w:p>
                            <w:p><w:pPr><w:pStyle w:val=""CN2""/></w:pPr><w:r><w:t>核心要点</w:t></w:r></w:p>
                            <w:p>
                              <w:r><w:rPr><w:b/></w:rPr><w:t>加粗</w:t></w:r>
                              <w:r><w:t> 和 </w:t></w:r>
                              <w:r><w:rPr><w:i/></w:rPr><w:t>斜体</w:t></w:r>
                              <w:r><w:t> 以及 </w:t></w:r>
                              <w:hyperlink r:id=""rId1""><w:r><w:t>官网</w:t></w:r></w:hyperlink>
                            </w:p>
                            <w:p><w:pPr><w:numPr><w:ilvl w:val=""0""/><w:numId w:val=""10""/></w:numPr></w:pPr><w:r><w:t>第一步</w:t></w:r></w:p>
                            <w:p><w:pPr><w:numPr><w:ilvl w:val=""0""/><w:numId w:val=""10""/></w:numPr></w:pPr><w:r><w:t>第二步</w:t></w:r></w:p>
                            <w:tbl>
                              <w:tr><w:tc><w:p><w:r><w:t>列A</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>列B</w:t></w:r></w:p></w:tc></w:tr>
                              <w:tr><w:tc><w:p><w:r><w:t>a|1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>b1</w:t></w:r></w:p><w:p><w:r><w:t>b2</w:t></w:r></w:p></w:tc></w:tr>
                            </w:tbl>
                          </w:body>
                        </w:document>")
                );

                ImportResult res = DocumentImporter.Convert(docx);
                Assert.True(res.Success, res.Error);
                Assert.Equal("spec.md", res.SuggestedFileName);
                Assert.Contains("# 项目总览", res.Markdown);
                Assert.Contains("## 核心要点", res.Markdown);
                Assert.Contains("**加粗**", res.Markdown);
                Assert.Contains("*斜体*", res.Markdown);
                Assert.Contains("[官网](https://example.com)", res.Markdown);
                Assert.Contains("1. 第一步", res.Markdown);
                Assert.Contains("2. 第二步", res.Markdown);
                Assert.Contains("| 列A | 列B |", res.Markdown);
                Assert.Contains("a\\|1", res.Markdown);
                Assert.Contains("b1<br>b2", res.Markdown);
            }
        }

        [Fact]
        public void 原生XLSX转换支持共享字符串稀疏列与行数截断()
        {
            using (var dir = new TempDir())
            {
                string xlsx = Path.Combine(dir.Path, "report.xlsx");
                CreateZip(xlsx,
                    ("xl/workbook.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <workbook xmlns=""http://schemas.openxmlformats.org/spreadsheetml/2006/main""
                                  xmlns:r=""http://schemas.openxmlformats.org/officeDocument/2006/relationships"">
                          <sheets><sheet name=""汇总"" sheetId=""1"" r:id=""rId1""/></sheets>
                        </workbook>"),
                    ("xl/_rels/workbook.xml.rels",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <Relationships xmlns=""http://schemas.openxmlformats.org/package/2006/relationships"">
                          <Relationship Id=""rId1"" Target=""worksheets/sheet1.xml"" />
                        </Relationships>"),
                    ("xl/sharedStrings.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <sst xmlns=""http://schemas.openxmlformats.org/spreadsheetml/2006/main"">
                          <si><t>姓名</t></si>
                          <si><t>备注</t></si>
                          <si><t>张三</t></si>
                        </sst>"),
                    ("xl/worksheets/sheet1.xml",
                        @"<?xml version=""1.0"" encoding=""UTF-8""?>
                        <worksheet xmlns=""http://schemas.openxmlformats.org/spreadsheetml/2006/main"">
                          <sheetData>
                            <row r=""1""><c r=""A1"" t=""s""><v>0</v></c><c r=""C1"" t=""s""><v>1</v></c></row>
                            <row r=""2""><c r=""A2"" t=""s""><v>2</v></c><c r=""B2""><v>99</v></c></row>
                            <row r=""3""><c r=""A3""><v>100</v></c></row>
                          </sheetData>
                        </worksheet>")
                );

                ImportResult res = XlsxToMarkdownConverter.ConvertFile(xlsx, maxRowsPerSheet: 2);
                Assert.True(res.Success, res.Error);
                Assert.Contains("## 汇总", res.Markdown);
                Assert.Contains("| 姓名 |  | 备注 |", res.Markdown);
                Assert.Contains("| 张三 | 99 |  |", res.Markdown);
                Assert.Contains("已截断剩余 1 行", res.Markdown);
                Assert.NotEmpty(res.Warnings);
            }
        }

        [Fact]
        public void 原生PPTX转换按页排序并提取备注与表格()
        {
            using (var dir = new TempDir())
            {
                string pptx = Path.Combine(dir.Path, "deck.pptx");
                CreateZip(pptx,
                    ("ppt/slides/slide2.xml",
                        @"<p:sld xmlns:p=""http://schemas.openxmlformats.org/presentationml/2006/main""
                                 xmlns:a=""http://schemas.openxmlformats.org/drawingml/2006/main"">
                            <p:cSld><p:spTree>
                              <p:sp><p:txBody><a:p><a:r><a:t>第二页标题</a:t></a:r></a:p><a:p><a:r><a:t>要点二</a:t></a:r></a:p></p:txBody></p:sp>
                            </p:spTree></p:cSld>
                          </p:sld>"),
                    ("ppt/slides/slide1.xml",
                        @"<p:sld xmlns:p=""http://schemas.openxmlformats.org/presentationml/2006/main""
                                 xmlns:a=""http://schemas.openxmlformats.org/drawingml/2006/main"">
                            <p:cSld><p:spTree>
                              <p:sp><p:txBody><a:p><a:r><a:t>封面标题</a:t></a:r></a:p><a:p><a:r><a:t>副标题要点</a:t></a:r></a:p></p:txBody></p:sp>
                            </p:spTree></p:cSld>
                          </p:sld>"),
                    ("ppt/notesSlides/notesSlide1.xml",
                        @"<p:notes xmlns:p=""http://schemas.openxmlformats.org/presentationml/2006/main""
                                   xmlns:a=""http://schemas.openxmlformats.org/drawingml/2006/main"">
                            <p:cSld><p:spTree>
                              <p:sp><p:txBody><a:p><a:r><a:t>记得强调离线特性</a:t></a:r></a:p></p:txBody></p:sp>
                            </p:spTree></p:cSld>
                          </p:notes>")
                );

                ImportResult res = DocumentImporter.Convert(pptx);
                Assert.True(res.Success, res.Error);
                int idx1 = res.Markdown.IndexOf("## 第 1 页：封面标题", StringComparison.Ordinal);
                int idx2 = res.Markdown.IndexOf("## 第 2 页：第二页标题", StringComparison.Ordinal);
                Assert.True(idx1 >= 0 && idx2 > idx1, "幻灯片应按页号顺序排列");
                Assert.Contains("- 副标题要点", res.Markdown);
                Assert.Contains("记得强调离线特性", res.Markdown);
            }
        }

        [Fact]
        public void HTML与CF_HTML转换剥离恶意脚本并还原表格代码嵌套列表()
        {
            string cfHtml =
                "Version:0.9\r\nStartHTML:00000097\r\nEndHTML:00000999\r\n" +
                "<html><body><!--StartFragment-->" +
                "<script>alert('xss')</script><iframe src='evil'></iframe>" +
                "<h2>架构说明</h2>" +
                "<p>包含<strong>加粗</strong>、<em>斜体</em>和<a href=\"https://example.com\">链接</a>与<a href=\"javascript:evil()\">危险链接</a>。</p>" +
                "<ul><li>一级项<ul><li>二级子项</li></ul></li></ul>" +
                "<pre><code class=\"language-csharp\">var x = 1;</code></pre>" +
                "<table><tr><th>名称</th><th>值</th></tr><tr><td>A</td><td>100</td></tr></table>" +
                "<!--EndFragment--></body></html>";

            Assert.True(HtmlToMarkdownConverter.HasRichSemanticMarkup(cfHtml));
            string md = HtmlToMarkdownConverter.ConvertHtml(cfHtml);

            Assert.DoesNotContain("alert", md);
            Assert.DoesNotContain("iframe", md);
            Assert.DoesNotContain("javascript:", md);
            Assert.Contains("## 架构说明", md);
            Assert.Contains("**加粗**", md);
            Assert.Contains("*斜体*", md);
            Assert.Contains("[链接](https://example.com)", md);
            Assert.Contains("- 一级项", md);
            Assert.Contains("  - 二级子项", md);
            Assert.Contains("```csharp\nvar x = 1;\n```", md);
            Assert.Contains("| 名称 | 值 |", md);
            Assert.Contains("| A | 100 |", md);
        }

        [Fact]
        public void CSV与JSON和坏包兜底防御正常()
        {
            using (var dir = new TempDir())
            {
                string csv = dir.File("data.csv", "名称,说明\n\"A,1\",\"包含\"\"引号\"\"与\n换行\"\n");
                ImportResult csvRes = DocumentImporter.Convert(csv);
                Assert.True(csvRes.Success, csvRes.Error);
                Assert.Contains("| 名称 | 说明 |", csvRes.Markdown);
                Assert.Contains("| A,1 | 包含\"引号\"与<br>换行 |", csvRes.Markdown);

                string json = dir.File("cfg.json", "{\"name\":\"MdViewer\",\"ok\":true}");
                ImportResult jsonRes = DocumentImporter.Convert(json);
                Assert.True(jsonRes.Success, jsonRes.Error);
                Assert.Contains("```json", jsonRes.Markdown);
                Assert.Contains("\"name\": \"MdViewer\"", jsonRes.Markdown);

                string badDocx = dir.File("broken.docx", "not a zip file");
                ImportResult badRes = DocumentImporter.Convert(badDocx);
                Assert.False(badRes.Success);
                Assert.Contains("损坏", badRes.Error);

                string missingPdf = dir.File("sample.pdf", "%PDF-1.4");
                ImportResult pdfRes = MarkItDownBridge.ConvertFile(missingPdf, customExecutable: Path.Combine(dir.Path, "nonexistent-markitdown.exe"));
                if (!pdfRes.Success)
                {
                    Assert.Contains("markitdown", pdfRes.Error);
                }
            }
        }
    }
}
