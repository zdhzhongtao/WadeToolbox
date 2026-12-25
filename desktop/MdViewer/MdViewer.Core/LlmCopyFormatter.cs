using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    public sealed class LlmCopyOptions
    {
        public string RelativeOrFileName { get; set; }
        public string SectionHeading { get; set; }
        public string SelectedText { get; set; }
        public bool StripFrontMatter { get; set; } = true;
    }

    public sealed class LlmCopyResult
    {
        public string Text { get; set; } = string.Empty;
        public int EstimatedTokens { get; set; }
        public bool IsSelection { get; set; }
    }

    /// <summary>
    /// 一键「复制为 AI / LLM 上下文」格式化与中英文 Token 启发式估算。
    /// </summary>
    public static class LlmCopyFormatter
    {
        private static readonly Regex HtmlCommentRegex = new Regex(@"<!--[\s\S]*?-->", RegexOptions.Compiled);
        private static readonly Regex MultiBlankLines = new Regex(@"\n{3,}", RegexOptions.Compiled);

        public static LlmCopyResult Format(string markdown, LlmCopyOptions options = null)
        {
            options = options ?? new LlmCopyOptions();
            bool isSelection = !string.IsNullOrWhiteSpace(options.SelectedText);

            string body;
            if (isSelection)
            {
                body = options.SelectedText;
            }
            else
            {
                body = markdown ?? string.Empty;
                if (options.StripFrontMatter)
                    body = FrontMatter.Split(body, out _);
            }

            body = CleanForLlm(body);

            var sb = new StringBuilder(body.Length + 128);
            string fileLabel = string.IsNullOrWhiteSpace(options.RelativeOrFileName)
                ? "未命名文档.md"
                : options.RelativeOrFileName.Replace('\\', '/');

            sb.Append("<!-- Source: ").Append(fileLabel);
            if (isSelection && !string.IsNullOrWhiteSpace(options.SectionHeading))
                sb.Append(" | Section: ").Append(options.SectionHeading.Trim());
            sb.Append(" -->\n");
            if (isSelection && !string.IsNullOrWhiteSpace(options.SectionHeading))
                sb.Append("## ").Append(options.SectionHeading.Trim()).Append("\n\n");
            sb.Append(body);

            string final = sb.ToString().TrimEnd() + "\n";
            return new LlmCopyResult
            {
                Text = final,
                EstimatedTokens = EstimateTokens(final),
                IsSelection = isSelection
            };
        }

        private static string CleanForLlm(string text)
        {
            if (string.IsNullOrEmpty(text)) return string.Empty;
            string s = text.Replace("\r\n", "\n").Replace('\r', '\n');
            s = HtmlCommentRegex.Replace(s, string.Empty);
            s = MultiBlankLines.Replace(s, "\n\n");
            return s.Trim();
        }

        /// <summary>
        /// 中英文启发式 Token 估算（纯离线）：
        /// 中文/日韩字符约 1 字 ≈ 1.4 token，英文/代码约 4 字符 ≈ 1 token。
        /// </summary>
        public static int EstimateTokens(string text)
        {
            if (string.IsNullOrEmpty(text)) return 0;

            int cjk = 0;
            int otherNonWs = 0;
            for (int i = 0; i < text.Length; i++)
            {
                char ch = text[i];
                if (char.IsWhiteSpace(ch)) continue;
                if ((ch >= 0x4E00 && ch <= 0x9FFF)
                    || (ch >= 0x3400 && ch <= 0x4DBF)
                    || (ch >= 0x3000 && ch <= 0x303F)
                    || (ch >= 0xFF00 && ch <= 0xFFEF))
                {
                    cjk++;
                }
                else
                {
                    otherNonWs++;
                }
            }

            double estimate = cjk * 1.4 + otherNonWs / 3.8;
            return Math.Max(1, (int)Math.Ceiling(estimate));
        }
    }
}
