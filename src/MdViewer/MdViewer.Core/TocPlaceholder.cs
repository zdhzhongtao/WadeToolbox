using System;
using System.Collections.Generic;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 正文里的 <c>[TOC]</c> / <c>[[toc]]</c> 占位符。
    /// 只匹配独立成段的占位符，代码块里的示例文本（&lt;pre&gt;&lt;code&gt;）不会被误伤。
    /// </summary>
    public static class TocPlaceholder
    {
        private static readonly Regex Placeholder = new Regex(
            @"<p\b[^>]*>\s*(?:\[TOC\]|\[\[toc\]\])\s*</p>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        public static string Render(string html, IReadOnlyList<TocItem> toc)
        {
            if (string.IsNullOrEmpty(html)) return html;
            if (html.IndexOf("[TOC]", StringComparison.OrdinalIgnoreCase) < 0 &&
                html.IndexOf("[[toc]]", StringComparison.OrdinalIgnoreCase) < 0)
                return html;

            return Placeholder.Replace(html, _ => Build(toc));
        }

        /// <summary>把目录项渲染成静态 nav；没有标题时给一条明确的空状态。</summary>
        public static string Build(IReadOnlyList<TocItem> toc)
        {
            var sb = new StringBuilder(128);
            sb.Append("<nav class=\"md-toc\" aria-label=\"目录\"><div class=\"md-toc-title\">目录</div>");

            if (toc == null || toc.Count == 0)
            {
                sb.Append("<div class=\"md-toc-empty\">当前文档还没有可生成目录的标题。</div></nav>");
                return sb.ToString();
            }

            sb.Append("<ol class=\"md-toc-list\">");
            foreach (var item in toc)
            {
                int level = item.Level < 1 ? 1 : (item.Level > 6 ? 6 : item.Level);
                sb.Append("<li class=\"md-toc-item md-toc-level-").Append(level).Append("\"><a href=\"#")
                  .Append(WebUtility.HtmlEncode(item.Id ?? string.Empty)).Append("\">")
                  .Append(WebUtility.HtmlEncode(item.Text ?? string.Empty)).Append("</a></li>");
            }
            sb.Append("</ol></nav>");
            return sb.ToString();
        }
    }
}
