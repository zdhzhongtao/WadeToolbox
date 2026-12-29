using System;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>编辑扩展后，整页 html 的各模式骨架。</summary>
    public class EditPageTests
    {
        private static PageOptions Options(string mode)
        {
            return new PageOptions
            {
                Title = "编辑测试",
                ThemeId = "github-light",
                ContentOrigin = "https://md1.local",
                Mode = mode
            };
        }

        private static string Page(string mode, string source = null)
        {
            var options = Options(mode);
            options.SourceText = source;
            return MarkdownRenderer.BuildPage(
                MarkdownRenderer.Render("# 标题\n\n正文"), options);
        }

        private static string PageWithVendor(string mode, string source = null)
        {
            var options = Options(mode);
            options.SourceText = source;
            options.VendorBase = "https://mdviewer.tmp/vendor/";
            return MarkdownRenderer.BuildPage(
                MarkdownRenderer.Render("# 标题\n\n正文"), options);
        }

        [Fact]
        public void 阅读态还是原来的单栏正文()
        {
            string page = Page("read");

            Assert.Contains("<div class=\"markdown-body\">", page);
            Assert.DoesNotContain("<div class=\"editor-split\">", page);
            Assert.DoesNotContain("<textarea id=\"source\"", page);
            Assert.DoesNotContain("class=\"mode-split\"", page);
            Assert.Contains("<h1 id=", page);
        }

        [Fact]
        public void 默认选项等价于阅读态()
        {
            var options = new PageOptions { Title = "编辑测试", ThemeId = "github-light" };
            string page = MarkdownRenderer.BuildPage(MarkdownRenderer.Render("# 标题"), options);

            Assert.Null(options.Mode);
            Assert.False(options.Editable);
            Assert.Null(options.SourceText);
            Assert.Contains("<div class=\"markdown-body\">", page);
            Assert.DoesNotContain("<div class=\"editor-split\">", page);
        }

        [Fact]
        public void 分屏态左边是源码右边是渲染结果()
        {
            string page = Page("split", "# 标题\n\n正文");

            Assert.Contains("class=\"mode-split\"", page);
            Assert.Contains("data-editable=\"1\"", page);
            Assert.Contains("<textarea id=\"source\"", page);
            Assert.Contains("# 标题", page);
            Assert.Contains("<div class=\"markdown-body\">", page);
            Assert.Contains("<h1 id=", page);
            Assert.Contains("id=\"split-grip\"", page);
        }

        [Fact]
        public void 源码里的尖括号被转义不会被当标签执行()
        {
            string page = Page("split", "</textarea><script>alert(1)</script>");

            Assert.DoesNotContain("</textarea><script>", page);
            Assert.Contains("&lt;/textarea&gt;", page);
            Assert.Contains("&lt;script&gt;", page);
        }

        [Fact]
        public void 分屏和阅读态都保留CSP与主题变量()
        {
            foreach (string mode in new[] { "read", "split", "ir" })
            {
                string page = Page(mode);
                Assert.Contains("Content-Security-Policy", page);
                Assert.Contains("script-src 'nonce-", page);
                Assert.Contains("data-theme=\"github-light\"", page);
                Assert.Contains("--md-font-size:", page);
                Assert.Contains("--font-code:", page);
            }
        }

        [Fact]
        public void 即时渲染态是单栏正文加隐藏源码镜像()
        {
            string page = Page("ir", "# 标题\n\n正文");

            Assert.Contains("class=\"mode-ir\"", page);
            Assert.Contains("data-editable=\"1\"", page);
            Assert.Contains("class=\"editor-ir\"", page);
            Assert.Contains("class=\"ir-tip\"", page);
            Assert.Contains("<textarea id=\"source\" class=\"ir-source\"", page);
            Assert.Contains("# 标题", page);
            Assert.Contains("<h1 id=", page);
            Assert.DoesNotContain("<div class=\"editor-split\">", page);
        }

        [Fact]
        public void 即时渲染态源码里的尖括号同样被转义()
        {
            string page = Page("ir", "</textarea><script>alert(1)</script>");

            Assert.DoesNotContain("</textarea><script>", page);
            Assert.Contains("&lt;/textarea&gt;", page);
            Assert.Contains("&lt;script&gt;", page);
        }

        [Fact]
        public void 即时渲染提示说明直接编辑()
        {
            string page = Page("ir");

            Assert.Contains("直接编辑", page);
            Assert.Contains("即时渲染", page);
            Assert.Contains("Ctrl+S 保存", page);
        }

        [Fact]
        public void Vditor就绪时即时渲染正文由编辑器接管()
        {
            string page = PageWithVendor("ir", "# 标题\n\n正文");

            Assert.Contains("<div id=\"vditor\"", page);
            Assert.Contains("data-vendor-base=", page);
            Assert.Contains("vditor/dist/index.min.js", page);
            Assert.Contains("vditor/dist/index.css", page);
            // 正文交给 Vditor 的 Lute 引擎，不再由 Markdig 预渲染一份
            Assert.DoesNotContain("<h1 id=", page);
            Assert.Contains("<textarea id=\"source\" class=\"ir-source\"", page);
        }

        [Fact]
        public void Vendor缺席时即时渲染退回原正文加隐藏源码镜像()
        {
            string page = Page("ir", "# 标题\n\n正文");

            Assert.Contains("<div class=\"markdown-body ir-body\">", page);
            Assert.Contains("<h1 id=", page);
            Assert.DoesNotContain("vditor/dist/index.min.js", page);
            Assert.Contains("<textarea id=\"source\" class=\"ir-source\"", page);
        }

        [Fact]
        public void 即时渲染脚本支持Typora式直接编辑()
        {
            string js = Assets.AppEditorJs;

            Assert.Contains("initVditor", js);                // Vditor 接管编辑面
            Assert.Contains("mode: 'ir'", js);                // 即时渲染模式
            Assert.Contains("vditor.insertValue", js);        // 宿主图片回执落到当前光标
            Assert.Contains("post('sourceChanged', value)", js); // 源码回传宿主
            Assert.Contains("!vditorReady", js);                // 初始化完成前不回传
            Assert.Contains("lastVditorSource = vditor.getValue()", js); // 以 Vditor 规范化后的值为基准，避免一进 IR 就标脏
            Assert.Contains("showIrFallback", js);              // Vditor 加载失败时显示源码兜底
            Assert.DoesNotContain("refreshOtherIrBlocks", js);   // 旧块编辑路径已经删除
            Assert.DoesNotContain("moveIrEdit", js);
        }

        [Fact]
        public void Vditor渲染后补挂目录锚点表格排序与标注()
        {
            string js = Assets.AppJs + "\n" + Assets.AppEditorJs;

            Assert.Contains("enhanceVditorBody", js);          // Vditor 渲染完成后的补挂入口
            Assert.Contains("anchorHeadings = null", js);      // 目录锚点缓存刷新
            Assert.Contains("linkBase", js);                   // Vditor IR 传入文档源，打通相对图片路径
            Assert.Contains("replaceAssetLinksInEditor", js);  // 保存搬迁草稿图片后同步回编辑区
            Assert.Contains("data-sort-ready", js);            // 阅读态表格排序幂等，避免重复挂事件
        }

        [Fact]
        public void 普通保存不重建页面避免闪烁()
        {
            string src = System.IO.File.ReadAllText(
                System.IO.Path.Combine(System.AppContext.BaseDirectory, "..", "..", "..", "..", "MainWindow.Edit.cs"));

            // 保存后只在另存为（换路径）时才重新加载；普通保存保留当前页面，不再 Render 重建。
            Assert.DoesNotContain("else Render();", src);
            Assert.Contains("if (pathChanged)", src);
        }

        [Fact]
        public void 分屏保存会强制刷新右侧预览渲染()
        {
            string src = System.IO.File.ReadAllText(
                System.IO.Path.Combine(System.AppContext.BaseDirectory, "..", "..", "..", "..", "MainWindow.Edit.cs"));
            string js = Assets.AppEditorJs;

            Assert.Contains("RefreshPreviewAsync(text, forceFull: true)", src);
            Assert.Contains("refreshSplitOnly", src);
            Assert.Contains("new { html = body, force = true }", src);
            Assert.Contains("forceFull = !!payload.force", js);
            Assert.Contains("if (forceFull)", js);
        }

        [Fact]
        public void 即时渲染只有Vditor一套编辑面()
        {
            string css = Assets.StyleCss;

            Assert.Contains("body.mode-ir .vditor-reset", css);
            Assert.Contains("body.mode-ir #source.ir-fallback-source", css);
            Assert.DoesNotContain("textarea.ir-block-editor", css);
            Assert.DoesNotContain("textarea.ir-full-editor", css);
        }

        [Fact]
        public void Vditor编辑区颜色跟随主题变量()
        {
            string css = Assets.StyleCss;

            Assert.Contains("body.mode-ir .vditor-reset", css);
            Assert.Contains("color: var(--fg) !important", css);
            Assert.Contains("background: var(--bg) !important", css);
            Assert.Contains(".vditor-ir__marker", css);
            // Vditor 默认把表格设成 display:block，列宽会退回内容宽度；这里要恢复全宽表格。
            Assert.Contains("display: table !important", css);
            Assert.Contains("body.mode-ir .vditor-reset table", css);
        }
    }
}
