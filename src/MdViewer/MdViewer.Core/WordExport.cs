using System;
using System.Net;
using System.Text;

namespace MdViewer.Core
{
    /// <summary>
    /// 把已经渲染好的 HTML 快照包成 Word 兼容 HTML，供 .docx 的 altChunk 导入。
    /// 不引入 OpenXML SDK：Word 能直接导入带 Office 命名空间的 HTML，公式/代码高亮按原样保留。
    /// </summary>
    public static class WordExport
    {
        public static string Wrap(string html, string title)
        {
            string page = string.IsNullOrWhiteSpace(html)
                ? "<!DOCTYPE html><html><head></head><body></body></html>"
                : html;

            string safeTitle = WebUtility.HtmlEncode(string.IsNullOrWhiteSpace(title) ? "文档" : title);
            string injection =
                "<meta http-equiv=\"Content-Type\" content=\"text/html; charset=utf-8\">" +
                "<!--[if gte mso 9]><xml><w:WordDocument><w:View>Print</w:View><w:Zoom>100</w:Zoom></w:WordDocument></xml><![endif]-->" +
                "<style>@page { size: A4; margin: 2cm; } body { font-family: \"Microsoft YaHei UI\", \"Microsoft YaHei\", sans-serif; }</style>";

            int htmlTag = page.IndexOf("<html", StringComparison.OrdinalIgnoreCase);
            if (htmlTag >= 0)
            {
                int htmlEnd = page.IndexOf('>', htmlTag);
                if (htmlEnd > htmlTag)
                {
                    string attrs = " xmlns:o=\"urn:schemas-microsoft-com:office:office\"" +
                                   " xmlns:w=\"urn:schemas-microsoft-com:office:word\"" +
                                   " xmlns=\"http://www.w3.org/TR/REC-html40\"";
                    page = page.Substring(0, htmlEnd) + attrs + page.Substring(htmlEnd);
                }
            }
            else
            {
                page = "<!DOCTYPE html><html" +
                       " xmlns:o=\"urn:schemas-microsoft-com:office:office\"" +
                       " xmlns:w=\"urn:schemas-microsoft-com:office:word\"" +
                       " xmlns=\"http://www.w3.org/TR/REC-html40\"><head></head><body>" +
                       page + "</body></html>";
            }

            int headEnd = page.IndexOf("</head>", StringComparison.OrdinalIgnoreCase);
            if (headEnd >= 0)
            {
                page = page.Substring(0, headEnd) + injection + page.Substring(headEnd);
            }
            else
            {
                int htmlEnd = page.IndexOf('>', page.IndexOf("<html", StringComparison.OrdinalIgnoreCase));
                if (htmlEnd > 0)
                    page = page.Substring(0, htmlEnd + 1) + "<head>" + injection + "</head>" + page.Substring(htmlEnd + 1);
            }

            if (page.IndexOf("<title", StringComparison.OrdinalIgnoreCase) < 0)
            {
                int headStart = page.IndexOf("<head>", StringComparison.OrdinalIgnoreCase);
                if (headStart >= 0)
                {
                    int at = headStart + "<head>".Length;
                    page = page.Substring(0, at) + "<title>" + safeTitle + "</title>" + page.Substring(at);
                }
            }

            return page;
        }
    }
}
