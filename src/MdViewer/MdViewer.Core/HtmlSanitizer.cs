using System;
using System.Collections.Generic;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace MdViewer.Core
{
    /// <summary>
    /// 清洗 md / EPUB 里带进来的内联 HTML。
    ///
    /// 只做「明显有害」的几种：脚本、外来框架、事件属性、伪协议、能盖住界面的行内样式。
    /// 实现分两步：
    ///   1) 先成对删掉 script / style / iframe 这类整块元素（未闭合的开标签在第二步丢弃）；
    ///   2) 逐标签扫描，**只改标签内部**，正文文本原样保留。
    ///
    /// 为什么不用一条大正则跑全文：0.5.x 的写法会把正文/代码里的 `onerror="…"` 当成属性删掉
    /// （实测 `<p>把 onclick= 去掉</p>` 会变成 `<p>把>`），而且漏掉 `src="x"onerror=…` 这种
    /// 属性值后没空格的写法。逐标签处理既不会误伤正文，也不依赖「属性前必须有空格」。
    /// </summary>
    public static class HtmlSanitizer
    {
        /// <summary>整块删掉（连同内容）的元素。</summary>
        private static readonly string[] BlockElements =
        {
            "script", "style", "iframe", "object", "frame", "frameset", "title", "noscript"
        };

        /// <summary>只删标签本身的元素（没有闭合标签，或由浏览器自己配对）。</summary>
        private static readonly HashSet<string> VoidBlocked = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "link", "base", "meta", "embed"
        };

        /// <summary>连同内容一起丢弃的标签（表单控件是钓鱼页的入口，也不属于 Markdown 语法）。</summary>
        private static readonly HashSet<string> FormBlocked = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "form", "input", "textarea", "select", "option"
        };

        /// <summary>即使没配成对（自闭合 / 未闭合），标签本身也必须丢掉。</summary>
        private static readonly HashSet<string> TagBlocked = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "script", "style", "iframe", "object", "frame", "frameset", "title", "noscript", "embed", "link", "base", "meta"
        };

        private static readonly Regex CommentsRegex = new Regex(
            @"<!--.*?-->", RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex TagName = new Regex(@"^<\s*(/?)\s*([a-zA-Z][a-zA-Z0-9:-]*)", RegexOptions.Compiled);

        private static readonly HashSet<string> UrlAttrNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "href", "src", "xlink:href", "action", "formaction", "poster"
        };

        private static readonly HashSet<string> SvgAnimTags = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "set", "animate", "animatetransform", "animatemotion"
        };

        private static readonly string[] DangerousSchemes =
        {
            "javascript:", "vbscript:", "data:text/html", "data:application/xhtml",
            "data:image/svg", "data:text/xml", "data:application/xml"
        };

        /// <summary>允许出现在 style="" 里的属性。刻意不含 position / inset / z-index / overflow / transform。</summary>
        private static readonly HashSet<string> SafeStyleProperties = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "text-align", "font-weight", "font-style", "font-size", "font-family",
            "text-decoration", "text-indent", "line-height", "vertical-align",
            "color", "background-color", "white-space", "word-break", "overflow-wrap",
            "width", "height", "max-width", "border", "border-radius", "opacity"
        };

        public static string Clean(string html)
        {
            if (string.IsNullOrEmpty(html)) return string.Empty;

            string text = RemoveComments(html);
            text = RemoveBlockElements(text);
            return ScanTags(text);
        }

        // ───────────────────────── 第一步：整块元素 ─────────────────────────

        private static string RemoveComments(string text)
        {
            if (text.IndexOf("<!--", StringComparison.Ordinal) < 0) return text;
            // 成对注释整段删；未闭合的 `<!--` 也要删掉 —— 否则浏览器会把后面整篇当注释，
            // 表现为「后半篇文档凭空消失」。
            text = CommentsRegex.Replace(text, string.Empty);
            return text.Replace("<!--", string.Empty);
        }

        private static string RemoveBlockElements(string text)
        {
            foreach (string name in BlockElements)
                text = RemoveElement(text, name);
            return text;
        }

        /// <summary>
        /// 线性删掉一个元素：找到开标签，再找对应闭标签；没有闭合就只删开标签。
        /// 先做 IndexOf 短路，命中才分配 StringBuilder（避免每章 8 次整篇 LOH 拷贝）。
        /// </summary>
        private static string RemoveElement(string text, string name)
        {
            string open = "<" + name;
            if (text.IndexOf(open, StringComparison.OrdinalIgnoreCase) < 0) return text;

            var sb = new StringBuilder(text.Length);
            int pos = 0;

            while (pos < text.Length)
            {
                int start = text.IndexOf(open, pos, StringComparison.OrdinalIgnoreCase);
                if (start < 0)
                {
                    sb.Append(text, pos, text.Length - pos);
                    break;
                }

                int after = start + open.Length;
                bool boundary = after >= text.Length || char.IsWhiteSpace(text[after]) || text[after] == '>' || text[after] == '/';
                if (!boundary)
                {
                    sb.Append(text, pos, after - pos);
                    pos = after;
                    continue;
                }

                // 引号感知找开标签结束 `>`，避免 `<style data-x="/>">` 被误判成自闭合
                int openEnd = FindOpenTagEnd(text, after);
                if (openEnd < 0)
                {
                    sb.Append(text, pos, start - pos);
                    pos = text.Length;
                    break;
                }

                sb.Append(text, pos, start - pos);

                // 自闭合 <style ... />（只在引号外判断 '/'）
                if (openEnd > after && text[openEnd - 1] == '/')
                {
                    pos = openEnd + 1;
                    continue;
                }

                string close = "</" + name;
                int closeStart = FindCloseTagStart(text, close, openEnd + 1);
                if (closeStart < 0)
                {
                    // 未闭合：只删开标签，内容留给逐标签清洗（不会静默吞掉正文）
                    pos = openEnd + 1;
                    continue;
                }

                int closeEnd = text.IndexOf('>', closeStart);
                pos = closeEnd < 0 ? text.Length : closeEnd + 1;
            }

            return sb.ToString();
        }

        private static int FindOpenTagEnd(string text, int start)
        {
            char quote = '\0';
            for (int i = start; i < text.Length; i++)
            {
                char ch = text[i];
                if (quote != '\0')
                {
                    if (ch == quote) quote = '\0';
                    continue;
                }
                if (ch == '"' || ch == '\'') { quote = ch; continue; }
                if (ch == '>') return i;
            }
            return -1;
        }

        private static int FindCloseTagStart(string text, string close, int from)
        {
            int pos = from;
            while (pos < text.Length)
            {
                int idx = text.IndexOf(close, pos, StringComparison.OrdinalIgnoreCase);
                if (idx < 0) return -1;
                int after = idx + close.Length;
                if (after >= text.Length || char.IsWhiteSpace(text[after]) || text[after] == '>')
                    return idx;
                pos = after;
            }
            return -1;
        }

        // ───────────────────────── 第二步：逐标签 ─────────────────────────

        private static string ScanTags(string input)
        {
            int firstLt = input.IndexOf('<');
            if (firstLt < 0) return input;

            var sb = new StringBuilder(input.Length);
            int i = 0;
            while (i < input.Length)
            {
                int lt = input.IndexOf('<', i);
                if (lt < 0)
                {
                    sb.Append(input, i, input.Length - i);
                    break;
                }
                if (lt > i)
                {
                    sb.Append(input, i, lt - i);
                    i = lt;
                }

                int end = FindTagEnd(input, i);
                if (end < 0)
                {
                    // 遇到未闭合或嵌套 `<`（如畸形 EPUB `<div class="x"<p>正文</p>`）：
                    // 不能直接 break 截断整篇正文；看起来像标签起始就转义 `<`，否则原样输出。
                    if (i + 1 < input.Length && LooksLikeTagStart(input[i + 1]))
                    {
                        // 如果后面已经再无 `>`（文档尾部的截断标签），直接丢弃尾部；否则只转义这个 `<` 继续扫描
                        if (input.IndexOf('>', i + 1) < 0) break;
                        sb.Append("&lt;");
                    }
                    else
                    {
                        sb.Append('<');
                    }
                    i++;
                    continue;
                }

                string tag = input.Substring(i, end - i + 1);
                sb.Append(CleanTag(tag));
                i = end + 1;
            }
            return sb.ToString();
        }

        private static bool LooksLikeTagStart(char ch)
        {
            return char.IsLetter(ch) || ch == '/' || ch == '!' || ch == '?';
        }

        /// <summary>找标签的 `>`，跳过引号里的内容。遇到嵌套的 `&lt;` 认为标签不合法。</summary>
        private static int FindTagEnd(string text, int start)
        {
            char quote = '\0';
            for (int i = start + 1; i < text.Length; i++)
            {
                char ch = text[i];
                if (quote != '\0')
                {
                    if (ch == quote) quote = '\0';
                    continue;
                }
                if (ch == '"' || ch == '\'')
                {
                    quote = ch;
                    continue;
                }
                if (ch == '>') return i;
                if (ch == '<') return -1;
            }
            return -1;
        }

        private static string CleanTag(string tag)
        {
            Match nameMatch = TagName.Match(tag);
            if (!nameMatch.Success) return tag;

            bool isClosing = nameMatch.Groups[1].Value == "/";
            string name = nameMatch.Groups[2].Value;
            if (TagBlocked.Contains(name) || VoidBlocked.Contains(name) || FormBlocked.Contains(name))
                return string.Empty;
            if (isClosing) return "</" + name + ">";

            int pos = nameMatch.Length;
            int limit = tag.Length - 1; // 跳过结尾 '>'
            bool selfClosing = false;
            if (limit > pos && tag[limit - 1] == '/')
            {
                selfClosing = true;
                limit--;
            }

            bool isSvgAnim = SvgAnimTags.Contains(name);
            var sb = new StringBuilder(tag.Length);
            sb.Append('<').Append(name);

            // 属性级词法扫描：严格区分属性名与引号内属性值，绝不会误伤 alt="onclick=..."
            while (pos < limit)
            {
                while (pos < limit && (char.IsWhiteSpace(tag[pos]) || tag[pos] == '/')) pos++;
                if (pos >= limit) break;

                int nameStart = pos;
                while (pos < limit && !char.IsWhiteSpace(tag[pos]) && tag[pos] != '=' && tag[pos] != '/') pos++;
                string attrName = tag.Substring(nameStart, pos - nameStart);
                if (attrName.Length == 0) { pos++; continue; }

                while (pos < limit && char.IsWhiteSpace(tag[pos])) pos++;

                bool hasValue = false;
                char quoteChar = '\0';
                string rawValue = string.Empty;
                if (pos < limit && tag[pos] == '=')
                {
                    hasValue = true;
                    pos++;
                    while (pos < limit && char.IsWhiteSpace(tag[pos])) pos++;
                    if (pos < limit && (tag[pos] == '"' || tag[pos] == '\''))
                    {
                        quoteChar = tag[pos++];
                        int valStart = pos;
                        while (pos < limit && tag[pos] != quoteChar) pos++;
                        rawValue = tag.Substring(valStart, pos - valStart);
                        if (pos < limit && tag[pos] == quoteChar) pos++;
                    }
                    else
                    {
                        int valStart = pos;
                        while (pos < limit && !char.IsWhiteSpace(tag[pos]))
                        {
                            // 形如 <img src=x/onerror=alert(1)>：在无引号属性值中遇到 '/' 且后面紧跟另一属性(含 '=')时截断，
                            // 既保留合法无引号路径 src=images/a.png，又防止 '/' 粘连事件属性绕过清洗。
                            if (tag[pos] == '/')
                            {
                                int look = pos + 1;
                                while (look < limit && !char.IsWhiteSpace(tag[look]) && tag[look] != '=' && tag[look] != '/')
                                    look++;
                                if (look > pos + 1 && look < limit && tag[look] == '=')
                                    break;
                            }
                            pos++;
                        }
                        rawValue = tag.Substring(valStart, pos - valStart);
                    }
                }

                // 1) 事件属性 on* / srcdoc / srcset 一律剥掉
                if ((attrName.Length >= 3 && attrName.StartsWith("on", StringComparison.OrdinalIgnoreCase) && IsAsciiLetters(attrName, 2))
                    || string.Equals(attrName, "srcdoc", StringComparison.OrdinalIgnoreCase)
                    || string.Equals(attrName, "srcset", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                // 2) SVG 动画标签禁止改写 href/on* 或注入危险协议
                if (isSvgAnim)
                {
                    if (string.Equals(attrName, "attributeName", StringComparison.OrdinalIgnoreCase))
                    {
                        string targetAttr = rawValue.Trim();
                        if (UrlAttrNames.Contains(targetAttr) || targetAttr.StartsWith("on", StringComparison.OrdinalIgnoreCase))
                            continue;
                    }
                    else if ((string.Equals(attrName, "to", StringComparison.OrdinalIgnoreCase)
                              || string.Equals(attrName, "from", StringComparison.OrdinalIgnoreCase)
                              || string.Equals(attrName, "values", StringComparison.OrdinalIgnoreCase))
                             && IsDangerousUrl(rawValue))
                    {
                        continue;
                    }
                }

                // 3) URL 类属性
                if (hasValue && UrlAttrNames.Contains(attrName))
                {
                    if (IsDangerousUrl(rawValue))
                    {
                        sb.Append(' ').Append(attrName).Append("=\"#\"");
                    }
                    else
                    {
                        char q = quoteChar != '\0' ? quoteChar : '"';
                        sb.Append(' ').Append(attrName).Append('=').Append(q).Append(rawValue).Append(q);
                    }
                    continue;
                }

                // 4) 行内 style
                if (hasValue && string.Equals(attrName, "style", StringComparison.OrdinalIgnoreCase))
                {
                    string decoded = WebUtility.HtmlDecode(rawValue);
                    string safe = SanitizeStyle(decoded);
                    if (safe.Length > 0)
                        sb.Append(" style=\"").Append(WebUtility.HtmlEncode(safe)).Append('"');
                    continue;
                }

                // 5) 其余普通属性原样保留
                sb.Append(' ').Append(attrName);
                if (hasValue)
                {
                    char q = quoteChar != '\0' ? quoteChar : '"';
                    sb.Append('=').Append(q).Append(rawValue).Append(q);
                }
            }

            if (selfClosing) sb.Append(" /");
            sb.Append('>');
            return sb.ToString();
        }

        private static bool IsAsciiLetters(string text, int start)
        {
            for (int i = start; i < text.Length; i++)
            {
                char ch = text[i];
                if (!((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z'))) return false;
            }
            return true;
        }

        /// <summary>只保留排版类属性，去掉能整页覆盖/定位或夹带属性注入的值。</summary>
        public static string SanitizeStyle(string style)
        {
            if (string.IsNullOrWhiteSpace(style)) return string.Empty;

            var kept = new List<string>();
            foreach (string part in style.Split(';'))
            {
                int colon = part.IndexOf(':');
                if (colon <= 0) continue;

                string property = part.Substring(0, colon).Trim();
                string value = part.Substring(colon + 1).Trim();
                if (property.Length == 0 || value.Length == 0) continue;
                if (!SafeStyleProperties.Contains(property)) continue;
                if (value.IndexOf("url(", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                if (value.IndexOf("expression", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                if (value.IndexOf('=') >= 0 || value.IndexOf('<') >= 0 || value.IndexOf('>') >= 0) continue;

                kept.Add(property + ": " + value);
            }
            return string.Join("; ", kept.ToArray());
        }

        /// <summary>
        /// .NET 的 HtmlDecode 只认 HTML4 带分号实体；HTML5 命名标点与不带分号的数字实体
        /// 浏览器照样会解码（如 javascript&amp;#58alert(1)），这里统一还原再检协议。
        /// </summary>
        private static readonly Regex Html5Punctuation = new Regex(
            @"&(colon|tab|newline|sol|bsol|semi|comma|period|excl|quest|num);?",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        private static readonly Regex NumericEntity = new Regex(
            @"&#(?:x([0-9a-fA-F]{1,6})|([0-9]{1,7}));?",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        /// <summary>这个 URL 是不是会被当成脚本执行。</summary>
        public static bool IsDangerousUrl(string value)
        {
            if (string.IsNullOrWhiteSpace(value)) return false;

            // 先还原数字实体（含无分号写法）与标准实体，再掐掉空白与不可见字符
            string raw = NumericEntity.Replace(value, match =>
            {
                try
                {
                    int code = match.Groups[1].Success
                        ? Convert.ToInt32(match.Groups[1].Value, 16)
                        : Convert.ToInt32(match.Groups[2].Value, 10);
                    if (code > 0 && code <= 0x10FFFF && (code < 0xD800 || code > 0xDFFF))
                        return char.ConvertFromUtf32(code);
                }
                catch (Exception) { }
                return string.Empty;
            });
            raw = System.Net.WebUtility.HtmlDecode(raw);
            raw = Html5Punctuation.Replace(raw, match =>
            {
                switch (match.Groups[1].Value.ToLowerInvariant())
                {
                    case "colon": return ":";
                    case "tab": return "\t";
                    case "newline": return "\n";
                    case "sol": return "/";
                    case "bsol": return "\\";
                    case "semi": return ";";
                    case "comma": return ",";
                    case "period": return ".";
                    case "excl": return "!";
                    case "quest": return "?";
                    case "num": return "#";
                    default: return match.Value;
                }
            });
            var sb = new StringBuilder(raw.Length);
            for (int i = 0; i < raw.Length; i++)
            {
                char ch = raw[i];
                if (ch <= 0x20 || ch == 0x7F || ch == '\u200B' || ch == '\uFEFF') continue;
                sb.Append(ch);
            }

            string text = sb.ToString().ToLowerInvariant();
            for (int i = 0; i < DangerousSchemes.Length; i++)
            {
                if (text.StartsWith(DangerousSchemes[i], StringComparison.Ordinal)) return true;
            }
            return false;
        }

        /// <summary>把 HTML 里的实体还原成纯文本（目录、标题用）。线性扫描，避免大量 `&lt;` 触发回溯。</summary>
        public static string ToPlainText(string html)
        {
            if (string.IsNullOrEmpty(html)) return string.Empty;

            var sb = new StringBuilder(html.Length);
            int i = 0;
            while (i < html.Length)
            {
                int lt = html.IndexOf('<', i);
                if (lt < 0)
                {
                    sb.Append(html, i, html.Length - i);
                    break;
                }
                if (lt > i)
                {
                    sb.Append(html, i, lt - i);
                    i = lt;
                }

                int end = FindTagEnd(html, i);
                if (end < 0)
                {
                    if (i + 1 < html.Length && LooksLikeTagStart(html[i + 1]) && html.IndexOf('>', i + 1) < 0)
                        break;
                    sb.Append('<');
                    i++;
                    continue;
                }
                i = end + 1;   // 跳过标签，保留正文
            }
            return System.Net.WebUtility.HtmlDecode(sb.ToString()).Trim();
        }
    }
}
