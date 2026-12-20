using System;
using System.Collections.Generic;

namespace MdViewer.Core
{
    /// <summary>新建文档时可选的模板。</summary>
    public sealed class DocumentTemplate
    {
        public string Id { get; set; }
        public string Name { get; set; }
        public string Description { get; set; }
        public string Content { get; set; }
    }

    /// <summary>
    /// 内置文档模板。全部是纯文本，不依赖文件系统，新建草稿时直接塞进编辑区；
    /// 用户保存时才落盘，和 Ctrl+N 的空白草稿走同一条链路。
    /// </summary>
    public static class DocumentTemplates
    {
        public static IReadOnlyList<DocumentTemplate> All { get; } = new List<DocumentTemplate>
        {
            new DocumentTemplate
            {
                Id = "blank",
                Name = "空白文档",
                Description = "只带一个标题，适合从零开始写。",
                Content = "# 未命名文档\n\n"
            },
            new DocumentTemplate
            {
                Id = "meeting",
                Name = "会议纪要",
                Description = "时间、参会人、议题、结论与待办。",
                Content =
                    "# 会议纪要\n\n" +
                    "- 时间：\n" +
                    "- 地点：\n" +
                    "- 参会人：\n" +
                    "- 记录人：\n\n" +
                    "## 议题\n\n" +
                    "1. \n\n" +
                    "## 结论\n\n" +
                    "- \n\n" +
                    "## 待办\n\n" +
                    "- [ ] \n"
            },
            new DocumentTemplate
            {
                Id = "rfc",
                Name = "技术方案 RFC",
                Description = "背景、目标、方案、风险与结论。",
                Content =
                    "# 技术方案：\n\n" +
                    "> 状态：草稿 · 作者： · 日期：\n\n" +
                    "## 背景\n\n" +
                    "## 目标\n\n" +
                    "- \n\n" +
                    "## 方案\n\n" +
                    "### 总体设计\n\n" +
                    "### 关键取舍\n\n" +
                    "## 风险与缓解\n\n" +
                    "| 风险 | 影响 | 缓解 |\n" +
                    "| --- | --- | --- |\n" +
                    "|  |  |  |\n\n" +
                    "## 结论\n"
            },
            new DocumentTemplate
            {
                Id = "reading",
                Name = "读书笔记",
                Description = "一句话总结、核心观点、摘录与思考。",
                Content =
                    "# 读书笔记：《》\n\n" +
                    "- 作者：\n" +
                    "- 读完日期：\n\n" +
                    "## 一句话总结\n\n" +
                    "## 核心观点\n\n" +
                    "1. \n\n" +
                    "## 摘录\n\n" +
                    "> \n\n" +
                    "## 我的思考\n"
            },
            new DocumentTemplate
            {
                Id = "weekly",
                Name = "工作周报",
                Description = "本周完成、进行中、风险与下周计划。",
                Content =
                    "# 工作周报（yyyy-MM-dd）\n\n" +
                    "## 本周完成\n\n" +
                    "- [ ] \n\n" +
                    "## 进行中\n\n" +
                    "- \n\n" +
                    "## 风险与求助\n\n" +
                    "- \n\n" +
                    "## 下周计划\n\n" +
                    "1. \n"
            }
        };

        public static DocumentTemplate Find(string id)
        {
            if (string.IsNullOrEmpty(id)) return null;
            foreach (var template in All)
                if (string.Equals(template.Id, id, StringComparison.Ordinal))
                    return template;
            return null;
        }
    }
}
