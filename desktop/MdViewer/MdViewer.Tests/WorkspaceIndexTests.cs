using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using MdViewer.Core;

namespace MdViewer.Tests
{
    public class WorkspaceIndexTests
    {
        [Fact]
        public async Task 千级文档建索引与增量刷新及检索满足性能阈值()
        {
            using (var dir = new TempDir())
            {
                const int fileCount = 1050;
                for (int i = 0; i < fileCount; i++)
                {
                    string sub = Path.Combine(dir.Path, "sec" + (i % 10));
                    Directory.CreateDirectory(sub);
                    string content = string.Format(
                        "---\ntitle: 文档标题 {0}\ntags: [batch{1}, common]\n---\n\n# 章节标题 {0}\n\n正文内容包含普通段落与编号 item-{0}。\n- [ ] 待办任务 {0}\n",
                        i, i % 5);
                    File.WriteAllText(Path.Combine(sub, "doc-" + i.ToString("D4") + ".md"), content);
                }

                string cachePath = Path.Combine(dir.Path, ".cache", "workspace-index-v1.json");
                var index = new WorkspaceIndex(cachePath);

                var swBuild = Stopwatch.StartNew();
                int scannedFirst = await index.BuildOrRefreshAsync(new[] { dir.Path });
                swBuild.Stop();

                Assert.Equal(fileCount, scannedFirst);
                Assert.Equal(fileCount, index.DocumentCount);
                Assert.True(swBuild.ElapsedMilliseconds < 4000, "首次 1050 文件建索引过慢：" + swBuild.ElapsedMilliseconds + "ms");

                // 仅修改 3 个文件，验证增量刷新跳过未改动文件
                for (int i = 0; i < 3; i++)
                {
                    string p = Path.Combine(dir.Path, "sec" + i, "doc-" + i.ToString("D4") + ".md");
                    File.AppendAllText(p, "\n增量更新关键词 DeltaNeedle" + i + "\n");
                }

                var swInc = Stopwatch.StartNew();
                int scannedInc = await index.BuildOrRefreshAsync(new[] { dir.Path });
                swInc.Stop();

                Assert.Equal(3, scannedInc);
                Assert.True(swInc.ElapsedMilliseconds < 1000, "增量刷新过慢：" + swInc.ElapsedMilliseconds + "ms");

                // 检索响应验证
                var swSearch = Stopwatch.StartNew();
                var hits = index.Search("DeltaNeedle1");
                swSearch.Stop();

                Assert.Single(hits);
                Assert.Equal("doc-0001.md", hits[0].FileName);
                Assert.True(swSearch.ElapsedMilliseconds < 200, "单次全文检索过慢：" + swSearch.ElapsedMilliseconds + "ms");

                // 解除 500 文件限制
                var listed = index.ListFiles(null, 2000);
                Assert.Equal(fileCount, listed.Count);
            }
        }

        [Fact]
        public async Task 相关性排序按文件名标题子标题标签正文加权()
        {
            using (var dir = new TempDir())
            {
                dir.File("alpha.md", "# 普通笔记\n内容");
                dir.File("note1.md", "---\ntitle: alpha\n---\n# 其他\n内容");
                dir.File("note2.md", "# 总览\n## alpha 专题\n内容");
                dir.File("note3.md", "# 杂记\n这是一篇带 #alpha 标签的文章");
                dir.File("note4.md", "# 随笔\n正文末尾提到一次 alpha 关键词");

                var index = new WorkspaceIndex();
                await index.BuildOrRefreshAsync(new[] { dir.Path });

                var hits = index.Search("alpha");
                Assert.Equal(5, hits.Count);
                Assert.Equal("alpha.md", hits[0].FileName);
                Assert.Equal("note1.md", hits[1].FileName);
                Assert.Equal("note2.md", hits[2].FileName);
                Assert.Equal("note3.md", hits[3].FileName);
                Assert.Equal("note4.md", hits[4].FileName);
            }
        }

        [Fact]
        public async Task 标签提取忽略代码块行内代码URL锚点与十六进制颜色()
        {
            using (var dir = new TempDir())
            {
                dir.File("tags.md",
                    "---\n" +
                    "title: 标签测试\n" +
                    "tags: [架构, backend]\n" +
                    "---\n\n" +
                    "# 一级标题 #not-a-heading-tag\n\n" +
                    "正文里包含 #前端 与 #项目/一期 标签。\n" +
                    "颜色 #fff 和 #1e293b 不应提取。\n" +
                    "链接 https://example.com/page#anchor 和 [文档](guide.md#section) 不应提取。\n" +
                    "行内代码 `#inlineTag` 不应提取。\n\n" +
                    "```c\n" +
                    "#define MACRO 1\n" +
                    "#codeTag\n" +
                    "```\n");

                var index = new WorkspaceIndex();
                await index.BuildOrRefreshAsync(new[] { dir.Path });

                var allTags = index.GetAllTags().Select(t => t.Tag).ToList();
                Assert.Contains("架构", allTags);
                Assert.Contains("backend", allTags);
                Assert.Contains("前端", allTags);
                Assert.Contains("项目/一期", allTags);
                Assert.DoesNotContain("fff", allTags);
                Assert.DoesNotContain("1e293b", allTags);
                Assert.DoesNotContain("anchor", allTags);
                Assert.DoesNotContain("section", allTags);
                Assert.DoesNotContain("inlineTag", allTags);
                Assert.DoesNotContain("define", allTags);
                Assert.DoesNotContain("codeTag", allTags);

                var byTag = index.GetDocumentsByTag("前端");
                Assert.Single(byTag);
                Assert.Equal("tags.md", byTag[0].FileName);
            }
        }

        [Fact]
        public async Task 待办聚合反链查询与单文件增量更新正常同步()
        {
            using (var dir = new TempDir())
            {
                string targetPath = dir.File("target.md", "# 目标文档\n\n- [ ] 写单测\n- [x] 建框架\n");
                string refPath = dir.File("ref.md", "# 引用方\n\n请参考 [[target]] 的设计说明。\n- [ ] 审阅 [[target]]\n");

                var index = new WorkspaceIndex();
                await index.BuildOrRefreshAsync(new[] { dir.Path });

                var openTasks = index.GetAllTasks(new WorkspaceTaskFilter { Status = "open" });
                Assert.Equal(2, openTasks.Count);
                Assert.Contains(openTasks, t => t.Text == "写单测" && t.FileName == "target.md" && t.Line == 3);
                Assert.Contains(openTasks, t => t.Text.Contains("审阅") && t.FileName == "ref.md");

                var doneTasks = index.GetAllTasks(new WorkspaceTaskFilter { Status = "done" });
                Assert.Single(doneTasks);
                Assert.Equal("建框架", doneTasks[0].Text);

                var backlinks = index.GetBacklinks(targetPath);
                Assert.Single(backlinks);
                Assert.Equal(Path.GetFullPath(refPath), backlinks[0].Path);

                // 单文件增量更新
                File.WriteAllText(targetPath, "# 目标文档\n\n- [x] 写单测\n- [x] 建框架\n");
                Assert.True(index.UpsertFile(targetPath, dir.Path));

                var openAfter = index.GetAllTasks(new WorkspaceTaskFilter { Status = "open" });
                Assert.Single(openAfter);
                Assert.Equal("ref.md", openAfter[0].FileName);

                // 删除文件后反链同步消失
                index.RemoveFile(refPath);
                Assert.Empty(index.GetBacklinks(targetPath));
            }
        }

        [Fact]
        public async Task 持久化缓存重启后可恢复元数据并支持正文按需检索()
        {
            using (var dir = new TempDir())
            {
                string cacheFile = Path.Combine(dir.Path, "idx", "workspace-index-v1.json");
                string docsDir = Path.Combine(dir.Path, "docs");
                Directory.CreateDirectory(docsDir);
                File.WriteAllText(Path.Combine(docsDir, "guide.md"), "# 指南\n\n这里藏着一个非常独特的词 ZephyrToken。\n");

                var idx1 = new WorkspaceIndex(cacheFile);
                await idx1.BuildOrRefreshAsync(new[] { docsDir });
                Assert.True(File.Exists(cacheFile));

                // 模拟新进程重新加载持久化缓存
                var idx2 = new WorkspaceIndex(cacheFile);
                int rescanned = await idx2.BuildOrRefreshAsync(new[] { docsDir });
                Assert.Equal(0, rescanned);
                Assert.Equal(1, idx2.DocumentCount);

                // SearchableText 未落盘，检索时按需回读
                var hits = idx2.Search("ZephyrToken");
                Assert.Single(hits);
                Assert.Equal("guide.md", hits[0].FileName);
            }
        }
    }
}
