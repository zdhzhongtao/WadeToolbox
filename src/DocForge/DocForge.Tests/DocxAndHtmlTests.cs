using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using DocForge.Core.Config;
using DocForge.Core.Docx;
using DocForge.Core.Html;
using DocForge.Core.Markdown;
using DocForge.Core.Pipeline;
using DocForge.Core.Scanning;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Validation;

namespace DocForge.Tests
{
    public sealed class DocxAndHtmlTests
    {
        private const string RichMarkdown = @"---
title: '接口集成架构交付文档'
subtitle: '基于脱敏模拟数据的端到端方案说明'
project: 'CIP-Demo'
customer: 'AlphaCorp'
author: '测试架构师'
version: '1.2'
date: '2026-12-19'
tags: [架构, 接口, 交付]
---

# 1. 系统概览

本文说明 **核心流程**、*异步通知*、`inline_code` 与 [官方文档](https://example.com/docs)。

> [!NOTE] 设计原则
> 所有外发文档在导出前均需经过离线脱敏网关校验。

> [!WARNING] 注意事项
> 截图内敏感信息需人工复核。

## 2. 接口清单

| 编号 | 接口名称 | 方法 | 鉴权方式 | 超时(ms) | 备注 |
| --- | --- | --- | --- | --- | --- |
| API-01 | 创建预提单 | POST | OAuth2 | 5000 | 幂等键必填 |
| API-02 | 查询状态 | GET | OAuth2 | 3000 | 分页返回 |
| API-03 | 取消申请 | POST | OAuth2 | 4000 | 状态机校验 |

## 3. 核心载荷示例

```json
{
  ""requestId"": ""REQ-001"",
  ""amount"": 1234.56
}
```

## 4. 流程图

```mermaid
flowchart TD
    A[开始] --> B[敏感扫描]
    B --> C[生成Word]
```

## 5. 任务清单与图片

- [x] 完成规则单测
- [ ] 人工确认截图

1. 第一步
2. 第二步

![架构示意图](diagram.png)

<script>alert('xss')</script>
";

        [Fact]
        public void DefaultDotxTemplatePassesOpenXmlValidation()
        {
            byte[] dotx = DefaultTemplateBuilder.BuildDefaultDotx();
            Assert.NotEmpty(dotx);

            using (var ms = new MemoryStream(dotx))
            using (var doc = WordprocessingDocument.Open(ms, false))
            {
                var validator = new OpenXmlValidator();
                var errors = validator.Validate(doc).ToList();
                Assert.Empty(errors);
            }
        }

        [Fact]
        public async Task ComposedDocxWithMockMermaidAndImagePassesOpenXmlValidation()
        {
            string tempDir = Path.Combine(Path.GetTempPath(), "docforge-docx-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tempDir);
            try
            {
                byte[] tinyPng = TestAssets.CreateTinyPng(120, 60);
                File.WriteAllBytes(Path.Combine(tempDir, "diagram.png"), tinyPng);

                var composer = new OoxmlComposer();
                var composed = await composer.ComposeAsync(
                    RichMarkdown,
                    TemplateStore.CreateBuiltInDefault(),
                    new ComposeOptions
                    {
                        SourceDirectory = tempDir,
                        IncludeCover = true,
                        IncludeToc = true,
                        RenderMermaid = true,
                        MermaidRenderer = new FakeMermaidRenderer(tinyPng)
                    });

                Assert.NotEmpty(composed.DocxBytes);
                Assert.Equal(1, composed.EmbeddedImageCount);
                Assert.Equal(1, composed.MermaidTotalCount);
                Assert.Equal(1, composed.MermaidRenderedCount);
                Assert.Equal(0, composed.MermaidFallbackCount);

                using (var ms = new MemoryStream(composed.DocxBytes))
                using (var doc = WordprocessingDocument.Open(ms, false))
                {
                    var validator = new OpenXmlValidator();
                    var errors = validator.Validate(doc).Select(e => $"{e.Id}: {e.Description} @ {e.Path?.XPath}").ToList();
                    Assert.True(errors.Count == 0, "OpenXML 校验失败:\n" + string.Join("\n", errors));

                    string bodyXml = doc.MainDocumentPart.Document.Body.InnerText;
                    Assert.Contains("接口集成架构交付文档", bodyXml);
                    Assert.Contains("CIP-Demo", bodyXml);
                    Assert.Contains("AlphaCorp", bodyXml);
                    Assert.Contains("TOC", doc.MainDocumentPart.Document.Body.OuterXml);
                    Assert.Equal(2, doc.MainDocumentPart.ImageParts.Count());

                    string headerText = string.Concat(doc.MainDocumentPart.HeaderParts.Select(h => h.Header.InnerText));
                    Assert.Contains("接口集成架构交付文档", headerText);
                }
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, true);
            }
        }

        [Fact]
        public async Task MermaidFailureDegradesGracefullyToCodeBlockWithWarning()
        {
            var composer = new OoxmlComposer();
            var composed = await composer.ComposeAsync(
                RichMarkdown,
                TemplateStore.CreateBuiltInDefault(),
                new ComposeOptions
                {
                    RenderMermaid = true,
                    MermaidRenderer = new NullMermaidRenderer("模拟 WebView2 不可用")
                });

            Assert.Equal(1, composed.MermaidTotalCount);
            Assert.Equal(0, composed.MermaidRenderedCount);
            Assert.Equal(1, composed.MermaidFallbackCount);
            Assert.Contains(composed.Warnings, w => w.Contains("降级保留代码块"));

            using (var ms = new MemoryStream(composed.DocxBytes))
            using (var doc = WordprocessingDocument.Open(ms, false))
            {
                var validator = new OpenXmlValidator();
                Assert.Empty(validator.Validate(doc));
                Assert.Contains("flowchart TD", doc.MainDocumentPart.Document.Body.InnerText);
            }
        }

        [Fact]
        public void HtmlExportIsScriptFreeAndEmbedsCspAndMermaidImage()
        {
            byte[] tinyPng = TestAssets.CreateTinyPng(40, 20);
            var ast = MdAstBuilder.Parse(RichMarkdown, out _);
            var mm = MdAstBuilder.ExtractMermaidBlocks(ast);
            var cache = new Dictionary<string, MermaidRenderResult>
            {
                { mm[0].Key, MermaidRenderResult.Ok(tinyPng, 40, 20) }
            };

            string html = HtmlExporter.Export(RichMarkdown, new TemplateManifest(), cache);

            Assert.DoesNotContain("<script", html, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("Content-Security-Policy", html);
            Assert.Contains("default-src 'none'", html);
            Assert.Contains("data:image/png;base64,", html);
            Assert.Contains("&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;", html);
            Assert.Contains("接口集成架构交付文档", html);
        }

        [Fact]
        public async Task PipelineGateBlocksSecretsSanitizesAndStillBlocksCrossCustomer()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-gate-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);

            try
            {
                string mdFile = Path.Combine(srcDir, "delivery.md");
                File.WriteAllText(mdFile,
                    "---\ntitle: Demo\n---\n\n# Overview\n\nclientSecret: \"RealSecretToken123456\"\nemail: bob@corp-demo.cn\n");

                var pipeline = new DeliveryPipeline();

                // 1. 未脱敏且未豁免 → 拦截
                var blocked = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = mdFile,
                    OutputDir = outDir,
                    MapsDir = mapsDir,
                    RenderMermaid = false
                });
                Assert.True(blocked.BlockedByGate);
                Assert.False(blocked.Success);
                Assert.False(Directory.Exists(outDir) && Directory.GetFiles(outDir, "*.docx").Length > 0);

                // 2. 开启流水线脱敏 → 成功导出，映射表不入输出目录
                var built = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = mdFile,
                    OutputDir = outDir,
                    MapsDir = mapsDir,
                    SanitizeBeforeExport = true,
                    ExportHtml = true,
                    RenderMermaid = false,
                    EncryptMapsWithDpapi = false
                });
                Assert.True(built.Success);
                Assert.True(built.SanitizedInPipeline);
                Assert.True(File.Exists(built.OutputDocxPath));
                Assert.True(File.Exists(built.OutputHtmlPath));
                Assert.Empty(Directory.GetFiles(outDir, "map-*", SearchOption.AllDirectories));
                Assert.DoesNotContain("RealSecretToken123456", File.ReadAllText(built.OutputHtmlPath));
                Assert.Contains("user_01@example.com", File.ReadAllText(built.OutputHtmlPath));

                // 3. 含 S-05 串客户名即使开启自动脱敏仍拦截
                string crossFile = Path.Combine(srcDir, "cross.md");
                File.WriteAllText(crossFile, "# Doc\n\n残留 BetaIndustries 名称\nclientSecret: \"RealSecretToken123456\"\n");
                var rules = new CustomRulesConfig
                {
                    CustomerProfiles = new List<CustomerProfile>
                    {
                        new CustomerProfile { Id = "alpha", Name = "AlphaCorp" },
                        new CustomerProfile { Id = "beta", Name = "BetaIndustries" }
                    }
                };
                var blockedCross = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = crossFile,
                    OutputDir = outDir,
                    MapsDir = mapsDir,
                    SanitizeBeforeExport = true,
                    RenderMermaid = false,
                    ScanOptions = new ScanOptions { TargetCustomerProfile = "alpha", CustomRules = rules }
                });
                Assert.True(blockedCross.BlockedByGate);
                Assert.False(blockedCross.Success);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        [Fact]
        public async Task PipelineSanitizesWarningOnlyPiiWhenSanitizeBeforeExportIsTrue()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-warn-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            string mapsDir = Path.Combine(root, "maps");
            Directory.CreateDirectory(srcDir);

            try
            {
                string mdFile = Path.Combine(srcDir, "warn.md");
                File.WriteAllText(mdFile, "# 交付说明\n\n联系人：bob@corp-demo.cn\n");

                var pipeline = new DeliveryPipeline();
                var built = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = mdFile,
                    OutputDir = outDir,
                    MapsDir = mapsDir,
                    SanitizeBeforeExport = true,
                    ExportHtml = true,
                    RenderMermaid = false,
                    EncryptMapsWithDpapi = false
                });

                Assert.True(built.Success);
                Assert.True(built.SanitizedInPipeline);
                string html = File.ReadAllText(built.OutputHtmlPath);
                Assert.DoesNotContain("bob@corp-demo.cn", html);
                Assert.Contains("user_01@example.com", html);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        private sealed class FakeMermaidRenderer : IMermaidRenderer
        {
            private readonly byte[] _png;
            public FakeMermaidRenderer(byte[] png) { _png = png; }
            public Task<MermaidRenderResult> RenderAsync(string mermaidCode, MermaidRenderOptions options, CancellationToken ct)
                => Task.FromResult(MermaidRenderResult.Ok(_png, 120, 60));
        }
        [Fact]
        public static async Task BuildScansReferencedImagesAndRejectsImagesOutsideSourceDirectory()
        {
            string root = Path.Combine(Path.GetTempPath(), "docforge-img-" + Guid.NewGuid().ToString("N"));
            string srcDir = Path.Combine(root, "src");
            string outDir = Path.Combine(root, "out");
            Directory.CreateDirectory(srcDir);
            try
            {
                string outsidePng = Path.Combine(root, "outside.png");
                File.WriteAllBytes(outsidePng, MinimalPng());

                string svg = Path.Combine(srcDir, "diagram.svg");
                File.WriteAllText(svg, "<svg xmlns=\"http://www.w3.org/2000/svg\"><!-- owner alice@corp-demo.cn sk-proj1234567890abcdefghijklmnop --></svg>");

                string md = Path.Combine(srcDir, "doc.md");
                File.WriteAllText(md, "# 标题\n\n![越界](../outside.png)\n\n![图](diagram.svg)\n");

                var pipeline = new DeliveryPipeline();
                var result = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = md,
                    OutputDir = outDir,
                    Template = DocForge.Core.Config.TemplateStore.CreateBuiltInDefault(),
                    RenderMermaid = false,
                    MermaidRenderer = new NullMermaidRenderer("test")
                });

                Assert.True(result.BlockedByGate);
                Assert.Contains(result.ScanResult.Findings, f =>
                    f.RuleId == "S-01-API-PREFIX" && f.RelativePath == "diagram.svg");
                Assert.Contains(result.ScanResult.Findings, f => f.RuleId == "S-03-EMAIL" && f.RelativePath == "diagram.svg");

                string md2 = Path.Combine(srcDir, "doc2.md");
                File.WriteAllText(md2, "# 标题\n\n![越界](../outside.png)\n");
                var result2 = await pipeline.BuildAsync(new BuildRequest
                {
                    InputMarkdownPath = md2,
                    OutputDir = Path.Combine(root, "out2"),
                    Template = DocForge.Core.Config.TemplateStore.CreateBuiltInDefault(),
                    RenderMermaid = false,
                    MermaidRenderer = new NullMermaidRenderer("test")
                });
                Assert.True(result2.Success);
                Assert.Equal(0, result2.EmbeddedImageCount);
                Assert.Contains(result2.Warnings, w => w.Contains("源目录之外"));
                Assert.Contains(result2.ScanResult.Findings, f => f.RuleId == "S-04-IMAGE-OUTSIDE-SOURCE");

                string html = DocForge.Core.Html.HtmlExporter.Export(
                    "![越界](../outside.png)", DocForge.Core.Config.TemplateStore.CreateBuiltInDefault().Manifest,
                    new Dictionary<string, MermaidRenderResult>(), srcDir, "doc2", string.Empty, false, false);
                Assert.DoesNotContain("data:image/png;base64", html);
            }
            finally
            {
                if (Directory.Exists(root)) Directory.Delete(root, true);
            }
        }

        private static byte[] MinimalPng()
        {
            return Convert.FromBase64String("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==");
        }
    }

    internal static class TestAssets
    {
        // 生成有效最小 PNG（含真实宽高 IHDR，满足 OpenXML 与 ImageMetadataReader 校验）
        public static byte[] CreateTinyPng(int width, int height)
        {
            using (var ms = new MemoryStream())
            {
                byte[] sig = { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A };
                ms.Write(sig, 0, sig.Length);
                WriteChunk(ms, "IHDR", BuildIhdr(width, height));
                // 最小合法 zlib 流（全透明像素，无滤镜）
                var raw = new List<byte>();
                for (int y = 0; y < height; y++)
                {
                    raw.Add(0);
                    for (int x = 0; x < width * 4; x++) raw.Add(0);
                }
                using (var z = new MemoryStream())
                {
                    using (var def = new System.IO.Compression.ZLibStream(z, System.IO.Compression.CompressionLevel.Fastest, leaveOpen: true))
                        def.Write(raw.ToArray(), 0, raw.Count);
                    WriteChunk(ms, "IDAT", z.ToArray());
                }
                WriteChunk(ms, "IEND", Array.Empty<byte>());
                return ms.ToArray();
            }
        }

        private static byte[] BuildIhdr(int w, int h)
        {
            var data = new byte[13];
            System.Buffers.Binary.BinaryPrimitives.WriteInt32BigEndian(data.AsSpan(0, 4), w);
            System.Buffers.Binary.BinaryPrimitives.WriteInt32BigEndian(data.AsSpan(4, 4), h);
            data[8] = 8; // bit depth
            data[9] = 6; // RGBA
            return data;
        }

        private static void WriteChunk(Stream ms, string type, byte[] data)
        {
            Span<byte> len = stackalloc byte[4];
            System.Buffers.Binary.BinaryPrimitives.WriteInt32BigEndian(len, data.Length);
            ms.Write(len);
            byte[] typeBytes = System.Text.Encoding.ASCII.GetBytes(type);
            ms.Write(typeBytes, 0, 4);
            if (data.Length > 0) ms.Write(data, 0, data.Length);
            uint crc = ComputeCrc32(typeBytes, data);
            Span<byte> crcBytes = stackalloc byte[4];
            System.Buffers.Binary.BinaryPrimitives.WriteUInt32BigEndian(crcBytes, crc);
            ms.Write(crcBytes);
        }

        private static uint ComputeCrc32(byte[] a, byte[] b)
        {
            uint crc = 0xFFFFFFFFu;
            foreach (byte x in a) crc = UpdateCrc(crc, x);
            foreach (byte x in b) crc = UpdateCrc(crc, x);
            return ~crc;
        }

        private static uint UpdateCrc(uint crc, byte b)
        {
            crc ^= b;
            for (int i = 0; i < 8; i++)
                crc = (crc & 1) != 0 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
            return crc;
        }

    }
}