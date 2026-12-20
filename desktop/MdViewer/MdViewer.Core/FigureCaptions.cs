using System;
using System.Net;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 给独立成段的图片补图注：alt 是描述性文字时包成
    /// <c>&lt;figure&gt;&lt;img&gt;&lt;figcaption&gt;</c>。
    /// 文件名式 alt、粘贴占位名、行内小图都不处理。
    /// </summary>
    public static class FigureCaptions
    {
        private static readonly Regex StandaloneImage = new Regex(
            @"<p(?<attrs>[^>]*)>\s*(?<body>(?:(?:<a\b[^>]*>\s*)?<img\b[^>]*\balt=""(?<alt>[^""]*)""[^>]*>(?:\s*</a>)?))\s*</p>",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex FileNameLike = new Regex(
            @"^[\w\-. ]+\.(png|jpe?g|gif|bmp|webp|svg)$",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        /// <summary>只处理独立成段的图片；行内图片、已带 figure 的结构原样返回。</summary>
        public static string Wrap(string html)
        {
            if (string.IsNullOrEmpty(html) || html.IndexOf("<img", StringComparison.OrdinalIgnoreCase) < 0)
                return html;

            return StandaloneImage.Replace(html, match =>
            {
                string alt = WebUtility.HtmlDecode(match.Groups["alt"].Value ?? string.Empty).Trim();
                if (!IsDescriptiveAlt(alt)) return match.Value;

                // 保留 <p> 上的 data-source-line 等属性，分屏滚动同步不会因为包图注而丢锚点。
                return "<figure class=\"md-figure\"" + match.Groups["attrs"].Value + ">" +
                       match.Groups["body"].Value +
                       "<figcaption class=\"md-figcaption\">" + WebUtility.HtmlEncode(alt) +
                       "</figcaption></figure>";
            });
        }

        private static bool IsDescriptiveAlt(string alt)
        {
            if (string.IsNullOrEmpty(alt) || alt.Length < 2) return false;
            if (alt.StartsWith("paste-", StringComparison.OrdinalIgnoreCase) ||
                alt.StartsWith("paste_", StringComparison.OrdinalIgnoreCase))
                return false;
            if (FileNameLike.IsMatch(alt)) return false;
            return true;
        }
    }
}
