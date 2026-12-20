using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Wordprocessing;

namespace DocForge.Core.Docx
{
    /// <summary>
    /// 基于 .dotx 母版克隆生成独立 .docx 内存包，完整保留母版的 Logo 图片、页眉页脚、主题色与样式定义，
    /// 并自动替换 {{title}} / {{project}} / {{customer}} / {{author}} / {{version}} / {{date}} 等占位符。
    /// </summary>
    public static class DotxTemplateLoader
    {
        public static MemoryStream CloneToDocxStream(byte[] dotxBytes, IDictionary<string, string> tokens)
        {
            if (dotxBytes == null || dotxBytes.Length == 0)
                throw new ArgumentException("模板数据为空。", nameof(dotxBytes));

            var ms = new MemoryStream();
            ms.Write(dotxBytes, 0, dotxBytes.Length);
            ms.Position = 0;

            using (var doc = WordprocessingDocument.Open(ms, true))
            {
                if (doc.DocumentType != WordprocessingDocumentType.Document)
                    doc.ChangeDocumentType(WordprocessingDocumentType.Document);

                var mainPart = doc.MainDocumentPart;
                if (mainPart == null)
                    throw new InvalidOperationException("无效的 .dotx 模板：缺少 MainDocumentPart。");

                if (tokens != null && tokens.Count > 0)
                {
                    foreach (var hp in mainPart.HeaderParts)
                    {
                        if (hp.Header != null)
                        {
                            ReplaceTokensInRoot(hp.Header, tokens);
                            hp.Header.Save();
                        }
                    }
                    foreach (var fp in mainPart.FooterParts)
                    {
                        if (fp.Footer != null)
                        {
                            ReplaceTokensInRoot(fp.Footer, tokens);
                            fp.Footer.Save();
                        }
                    }
                    if (mainPart.Document?.Body != null)
                    {
                        ReplaceTokensInRoot(mainPart.Document.Body, tokens);
                        mainPart.Document.Save();
                    }
                }
            }

            ms.Position = 0;
            return ms;
        }

        private static void ReplaceTokensInRoot(OpenXmlElement root, IDictionary<string, string> tokens)
        {
            foreach (var paragraph in root.Descendants<Paragraph>())
            {
                // 若段落含复杂域/SimpleField（如 PAGE / NUMPAGES），仅替换单个 Text 节点内部，避免破坏域结构
                bool hasField = paragraph.Descendants<SimpleField>().Any() || paragraph.Descendants<FieldChar>().Any();
                var texts = paragraph.Descendants<Text>().ToList();
                if (texts.Count == 0) continue;

                foreach (var t in texts)
                {
                    string updated = ApplyTokens(t.Text, tokens);
                    if (!string.Equals(updated, t.Text, StringComparison.Ordinal))
                    {
                        t.Text = StyleApplier.CleanXmlText(updated);
                        t.Space = SpaceProcessingModeValues.Preserve;
                    }
                }

                if (hasField) continue;

                // 处理 Word 将 "{{title}}" 拆成多个 Run 的情形
                string combined = string.Concat(texts.Select(t => t.Text ?? string.Empty));
                string replacedCombined = ApplyTokens(combined, tokens);
                if (!string.Equals(replacedCombined, combined, StringComparison.Ordinal))
                {
                    texts[0].Text = StyleApplier.CleanXmlText(replacedCombined);
                    texts[0].Space = SpaceProcessingModeValues.Preserve;
                    for (int i = 1; i < texts.Count; i++)
                        texts[i].Text = string.Empty;
                }
            }
        }

        private static string ApplyTokens(string text, IDictionary<string, string> tokens)
        {
            if (string.IsNullOrEmpty(text) || text.IndexOf("{{", StringComparison.Ordinal) < 0)
                return text ?? string.Empty;

            string result = text;
            foreach (var kv in tokens)
            {
                string placeholder = "{{" + kv.Key + "}}";
                if (result.IndexOf(placeholder, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    result = ReplaceIgnoreCase(result, placeholder, kv.Value ?? string.Empty);
                }
            }
            return result;
        }

        private static string ReplaceIgnoreCase(string source, string oldValue, string newValue)
        {
            int idx = source.IndexOf(oldValue, StringComparison.OrdinalIgnoreCase);
            if (idx < 0) return source;

            var sb = new System.Text.StringBuilder(source.Length);
            int pos = 0;
            while (idx >= 0)
            {
                sb.Append(source, pos, idx - pos);
                sb.Append(newValue);
                pos = idx + oldValue.Length;
                idx = source.IndexOf(oldValue, pos, StringComparison.OrdinalIgnoreCase);
            }
            sb.Append(source, pos, source.Length - pos);
            return sb.ToString();
        }
    }
}
