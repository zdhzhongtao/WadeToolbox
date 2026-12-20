using System;
using System.Collections.Generic;
using MdViewer.Core;

namespace MdViewer.Tests
{
    /// <summary>0.7.0 新增核心能力单测：任务勾选回写、Obsidian Callouts、排版配置、多色标注导出与统计。</summary>
    public class V070FeatureTests
    {
        // ───────────────────────── TaskListToggler ─────────────────────────

        [Fact]
        public void 任务列表按顺序切换并跳过代码块里的假复选框()
        {
            string md = "# 清单\n"
                + "- [ ] 第一项\n"
                + "```md\n"
                + "- [ ] 代码块里的假任务\n"
                + "```\n"
                + "- [x] 第二项\n"
                + "1. [ ] 第三项\n";

            string step1 = TaskListToggler.Toggle(md, 0, out bool c1, out bool chk1);
            Assert.True(c1);
            Assert.True(chk1);
            Assert.Contains("- [x] 第一项", step1);
            Assert.Contains("- [ ] 代码块里的假任务", step1);

            string step2 = TaskListToggler.Toggle(step1, 1, out bool c2, out bool chk2);
            Assert.True(c2);
            Assert.False(chk2);
            Assert.Contains("- [ ] 第二项", step2);

            string step3 = TaskListToggler.Toggle(step2, 2, out bool c3, out bool chk3);
            Assert.True(c3);
            Assert.True(chk3);
            Assert.Contains("1. [x] 第三项", step3);
        }

        [Fact]
        public void 任务列表切换保留原有CRLF换行与越界保护()
        {
            string md = "- [ ] A\r\n- [ ] B\r\n";
            string toggled = TaskListToggler.Toggle(md, 1, out bool changed, out bool chk);
            Assert.True(changed);
            Assert.True(chk);
            Assert.Equal("- [ ] A\r\n- [x] B\r\n", toggled);

            string unchanged = TaskListToggler.Toggle(md, 99, out bool c2, out _);
            Assert.False(c2);
            Assert.Equal(md, unchanged);
        }

        [Fact]
        public void 渲染任务列表输出顺序索引属性()
        {
            string html = MarkdownRenderer.RenderBody("- [ ] A\n- [x] B");
            Assert.Contains("data-task-index=\"0\"", html);
            Assert.Contains("data-task-index=\"1\"", html);
            Assert.Contains("aria-checked=\"false\"", html);
            Assert.Contains("aria-checked=\"true\"", html);
        }

        // ───────────────────────── Obsidian Callouts ─────────────────────────

        [Fact]
        public void Obsidian扩展Callout支持自定义标题与折叠块()
        {
            string md = "> [!TIP] 性能建议\n> 尽量减少主线程阻塞。\n\n"
                + "> [!NOTE]- 默认折叠详情\n> 隐藏的细节。\n\n"
                + "> [!BUG]+ 默认展开缺陷\n> 已知问题。\n\n"
                + "> [!QUOTE] 名言\n> 简洁即力量。";

            string html = MarkdownRenderer.RenderBody(md);
            Assert.Contains("md-alert-tip", html);
            Assert.Contains("性能建议", html);
            Assert.Contains("<details class=\"md-alert md-alert-note md-alert-collapsible\">", html);
            Assert.Contains("默认折叠详情", html);
            Assert.Contains("<details class=\"md-alert md-alert-caution md-alert-collapsible\" open>", html);
            Assert.Contains("默认展开缺陷", html);
            Assert.Contains("md-alert-quote", html);
        }

        // ───────────────────────── 大纲深度与排版变量 ─────────────────────────

        [Fact]
        public void 大纲提取支持自定义H1到H4与H6层级()
        {
            string md = "# 一\n\n## 二\n\n### 三\n\n#### 四\n\n##### 五\n\n###### 六";
            var toc4 = MarkdownRenderer.Render(md, false, 4).Toc;
            Assert.Equal(4, toc4.Count);
            Assert.Equal(4, toc4[3].Level);

            var toc6 = MarkdownRenderer.Render(md, false, 6).Toc;
            Assert.Equal(6, toc6.Count);
            Assert.Equal(6, toc6[5].Level);
        }

        [Fact]
        public void BuildPage注入行高段距中英留白与代码行号标记()
        {
            var doc = MarkdownRenderer.Render("# 标题\n\n正文");
            string page = MarkdownRenderer.BuildPage(doc, new PageOptions
            {
                FontSize = 26,
                LineHeight = 1.9,
                ParagraphSpacing = 1.4,
                CjkAutoSpace = true,
                CodeLineNumbers = true
            });

            Assert.Contains("--md-font-size:26px;", page);
            Assert.Contains("--line-height:1.90;", page);
            Assert.Contains("--para-spacing:1.40em;", page);
            Assert.Contains("cjk-autospace", page);
            Assert.Contains("code-line-numbers", page);
        }

        // ───────────────────────── AppSettings v5 ─────────────────────────

        [Fact]
        public void 配置v5收敛字号12到32与行高段距大纲层级()
        {
            var s = new AppSettings
            {
                FontSize = 28,
                LineHeight = 0,          // 模拟老配置未填
                ParagraphSpacing = 9.9,  // 越界
                TocMaxLevel = 1          // 越界
            };
            SettingsStore.Normalize(s);

            Assert.Equal(28, s.FontSize);
            Assert.Equal(1.72, s.LineHeight, 2);
            Assert.Equal(1.0, s.ParagraphSpacing, 2);
            Assert.Equal(4, s.TocMaxLevel);
            Assert.Equal(SettingsStore.CurrentVersion, s.Version);

            s.FontSize = 11;
            SettingsStore.Normalize(s);
            Assert.Equal(16, s.FontSize);
        }

        // ───────────────────────── NoteStore 多色标注与导出 ─────────────────────────

        [Fact]
        public void 多色标注更新与导出Markdown支持单篇和全库汇总()
        {
            var book = new NoteBook();
            var a1 = new Annotation
            {
                Id = "a1",
                Path = @"C:\docs\alpha.md",
                Start = 0,
                End = 5,
                Quote = "核心结论",
                Kind = "highlight",
                Color = "green"
            };
            var a2 = new Annotation
            {
                Id = "a2",
                Path = @"C:\docs\beta.md",
                Start = 10,
                End = 20,
                Quote = "第二篇摘录",
                Kind = "note",
                Note = "值得复读",
                Color = "blue"
            };
            book.Annotations.Add(a1);
            book.Annotations.Add(a2);
            book.Bookmarks.Add(new Bookmark
            {
                Id = "b1",
                Path = @"C:\docs\alpha.md",
                Label = "第一章",
                ScrollRatio = 0.25
            });

            Assert.True(NoteStore.UpdateAnnotation(book, "a1", "补充批注", "pink"));
            Assert.Equal("note", a1.Kind);
            Assert.Equal("补充批注", a1.Note);
            Assert.Equal("pink", a1.Color);

            string json = NoteStore.ToPageJson(new[] { a1 });
            Assert.Contains("\"color\": \"pink\"", json);

            string singleMd = NoteStore.ExportToMarkdown(book, @"C:\docs\alpha.md");
            Assert.Contains("alpha.md", singleMd);
            Assert.Contains("> 核心结论", singleMd);
            Assert.Contains("**批注**：补充批注", singleMd);
            Assert.Contains("第一章", singleMd);
            Assert.DoesNotContain("beta.md", singleMd);

            string allMd = NoteStore.ExportToMarkdown(book, null);
            Assert.Contains("# 阅读笔记与摘录汇总", allMd);
            Assert.Contains("alpha.md", allMd);
            Assert.Contains("beta.md", allMd);
        }

        // ───────────────────────── ReadingStats 详细维度 ─────────────────────────

        [Fact]
        public void ReadingStats统计中英词数行数段落与代码块数量()
        {
            string md = "第一段 Hello World\n\n第二段中文\n\n```csharp\nvar x = 1;\n```\n";
            var stats = ReadingStats.Analyze(md);

            Assert.Equal(8, stats.CjkChars);
            Assert.True(stats.LatinWords >= 4);
            Assert.Equal(2, stats.Paragraphs);
            Assert.Equal(1, stats.CodeBlocks);
            Assert.True(stats.Lines >= 7);
        }
    }
}
