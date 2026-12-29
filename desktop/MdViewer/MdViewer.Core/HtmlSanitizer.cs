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

        private static readonly Regex CommentsRegex = new Regex(
            @"<!--.*?-->", RegexOptions.Singleline | RegexOptions.Compiled);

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
            "width", "height", "max-width", "border", "border-radius", "opacity",
            "display", "margin", "margin-left", "margin-right", "margin-top", "margin-bottom"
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
            if (text.IndexOf('<') < 0) return text;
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

                CleanTagInto(input, i, end, sb);
                i = end + 1;
            }
            return sb.ToString();
        }

        private static bool LooksLikeTagStart(char ch)
        {
            return char.IsLetter(ch) || ch == '/' || ch == '!' || ch == '?';
        }

        private static bool IsAsciiLetter(char ch)
        {
            return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z');
        }

        private static bool IsTagNameChar(char ch)
        {
            return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z')
                || (ch >= '0' && ch <= '9') || ch == ':' || ch == '-';
        }

        private static bool IsBlockedTagName(ReadOnlySpan<char> name)
        {
            switch (name.Length)
            {
                case 4:
                    return name.Equals("link", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("base", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("meta", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("form", StringComparison.OrdinalIgnoreCase);
                case 5:
                    return name.Equals("style", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("frame", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("title", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("embed", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("input", StringComparison.OrdinalIgnoreCase);
                case 6:
                    return name.Equals("script", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("iframe", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("object", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("select", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("option", StringComparison.OrdinalIgnoreCase);
                case 8:
                    return name.Equals("frameset", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("noscript", StringComparison.OrdinalIgnoreCase)
                        || name.Equals("textarea", StringComparison.OrdinalIgnoreCase);
                default:
                    return false;
            }
        }

        private static bool IsSvgAnimTag(ReadOnlySpan<char> name)
        {
            switch (name.Length)
            {
                case 3: return name.Equals("set", StringComparison.OrdinalIgnoreCase);
                case 7: return name.Equals("animate", StringComparison.OrdinalIgnoreCase);
                case 13: return name.Equals("animatemotion", StringComparison.OrdinalIgnoreCase);
                case 16: return name.Equals("animatetransform", StringComparison.OrdinalIgnoreCase);
                default: return false;
            }
        }

        private static bool IsUrlAttrName(ReadOnlySpan<char> attrName)
        {
            switch (attrName.Length)
            {
                case 3: return attrName.Equals("src", StringComparison.OrdinalIgnoreCase);
                case 4: return attrName.Equals("href", StringComparison.OrdinalIgnoreCase);
                case 6:
                    return attrName.Equals("action", StringComparison.OrdinalIgnoreCase)
                        || attrName.Equals("poster", StringComparison.OrdinalIgnoreCase);
                case 10:
                    return attrName.Equals("xlink:href", StringComparison.OrdinalIgnoreCase)
                        || attrName.Equals("formaction", StringComparison.OrdinalIgnoreCase);
                default:
                    return false;
            }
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

        private static void CleanTagInto(string input, int start, int end, StringBuilder output)
        {
            int pos = start + 1; // 跳过 '<'
            while (pos < end && char.IsWhiteSpace(input[pos])) pos++;

            bool isClosing = false;
            if (pos < end && input[pos] == '/')
            {
                isClosing = true;
                pos++;
                while (pos < end && char.IsWhiteSpace(input[pos])) pos++;
            }

            if (pos >= end || !IsAsciiLetter(input[pos]))
            {
                output.Append(input, start, end - start + 1);
                return;
            }

            int nameStart = pos;
            pos++;
            while (pos < end && IsTagNameChar(input[pos])) pos++;
            int nameLen = pos - nameStart;
            ReadOnlySpan<char> nameSpan = input.AsSpan(nameStart, nameLen);

            if (IsBlockedTagName(nameSpan))
                return;

            // 快路径 1：合法闭标签（</p>、</li>、</td> 等），零子串零正则直接写回
            if (isClosing)
            {
                output.Append("</").Append(input, nameStart, nameLen).Append('>');
                return;
            }

            int limit = end; // 指向结尾 '>'
            bool selfClosing = false;
            if (limit > pos && input[limit - 1] == '/')
            {
                selfClosing = true;
                limit--;
            }

            // 快路径 2：无属性开标签 / 自闭合标签（<p>、<li>、<strong>、<br/> 等），零额外分配直接写回
            int scan = pos;
            while (scan < limit && (char.IsWhiteSpace(input[scan]) || input[scan] == '/')) scan++;
            if (scan >= limit)
            {
                output.Append('<').Append(input, nameStart, nameLen);
                if (selfClosing) output.Append(" /");
                output.Append('>');
                return;
            }

            bool isSvgAnim = IsSvgAnimTag(nameSpan);
            output.Append('<').Append(input, nameStart, nameLen);
            pos = scan;

            // 属性级词法扫描：严格区分属性名与引号内属性值，绝不会误伤 alt="onclick=..."
            while (pos < limit)
            {
                while (pos < limit && (char.IsWhiteSpace(input[pos]) || input[pos] == '/')) pos++;
                if (pos >= limit) break;

                int attrStart = pos;
                while (pos < limit && !char.IsWhiteSpace(input[pos]) && input[pos] != '=' && input[pos] != '/') pos++;
                int attrLen = pos - attrStart;
                if (attrLen == 0) { pos++; continue; }
                ReadOnlySpan<char> attrSpan = input.AsSpan(attrStart, attrLen);

                while (pos < limit && char.IsWhiteSpace(input[pos])) pos++;

                bool hasValue = false;
                char quoteChar = '\0';
                int valStart = pos;
                int valLen = 0;
                if (pos < limit && input[pos] == '=')
                {
                    hasValue = true;
                    pos++;
                    while (pos < limit && char.IsWhiteSpace(input[pos])) pos++;
                    if (pos < limit && (input[pos] == '"' || input[pos] == '\''))
                    {
                        quoteChar = input[pos++];
                        valStart = pos;
                        while (pos < limit && input[pos] != quoteChar) pos++;
                        valLen = pos - valStart;
                        if (pos < limit && input[pos] == quoteChar) pos++;
                    }
                    else
                    {
                        valStart = pos;
                        while (pos < limit && !char.IsWhiteSpace(input[pos]))
                        {
                            // 形如 <img src=x/onerror=alert(1)>：在无引号属性值中遇到 '/' 且后面紧跟另一属性(含 '=')时截断，
                            // 既保留合法无引号路径 src=images/a.png，又防止 '/' 粘连事件属性绕过清洗。
                            if (input[pos] == '/')
                            {
                                int look = pos + 1;
                                while (look < limit && !char.IsWhiteSpace(input[look]) && input[look] != '=' && input[look] != '/')
                                    look++;
                                if (look > pos + 1 && look < limit && input[look] == '=')
                                    break;
                            }
                            pos++;
                        }
                        valLen = pos - valStart;
                    }
                }

                // 属性名本身可能夹带 HTML 实体（如 &#104;ref、o&#110;click），先还原再判属性类型
                string nameText = DecodeNameToken(attrSpan);
                attrSpan = nameText.AsSpan();

                // 1) 事件属性 on* / srcdoc / srcset 一律剥掉
                if ((attrSpan.Length >= 3 && attrSpan.StartsWith("on", StringComparison.OrdinalIgnoreCase) && IsAsciiLetters(attrSpan.Slice(2)))
                    || attrSpan.Equals("srcdoc", StringComparison.OrdinalIgnoreCase)
                    || attrSpan.Equals("srcset", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                // 2) SVG 动画标签禁止改写 href/on* 或注入危险协议
                if (isSvgAnim)
                {
                    if (attrSpan.Equals("attributeName", StringComparison.OrdinalIgnoreCase))
                    {
                        string targetAttr = DecodeNameToken(input.AsSpan(valStart, valLen));
                        if (IsUrlAttrName(targetAttr.AsSpan())
                            || targetAttr.StartsWith("on", StringComparison.OrdinalIgnoreCase))
                            continue;
                    }
                    else if ((attrSpan.Equals("to", StringComparison.OrdinalIgnoreCase)
                              || attrSpan.Equals("from", StringComparison.OrdinalIgnoreCase)
                              || attrSpan.Equals("by", StringComparison.OrdinalIgnoreCase))
                             && IsDangerousUrlSpan(input.AsSpan(valStart, valLen)))
                    {
                        continue;
                    }
                    else if (attrSpan.Equals("values", StringComparison.OrdinalIgnoreCase)
                             && IsDangerousSvgValues(input.AsSpan(valStart, valLen)))
                    {
                        continue;
                    }
                }

                // 3) URL 类属性
                if (hasValue && IsUrlAttrName(attrSpan))
                {
                    if (IsDangerousUrlSpan(input.AsSpan(valStart, valLen)))
                    {
                        output.Append(' ').Append(nameText).Append("=\"#\"");
                    }
                    else
                    {
                        char q = quoteChar != '\0' ? quoteChar : '"';
                        output.Append(' ').Append(nameText).Append('=').Append(q)
                              .Append(input, valStart, valLen).Append(q);
                    }
                    continue;
                }

                // 4) 行内 style
                if (hasValue && attrSpan.Equals("style", StringComparison.OrdinalIgnoreCase))
                {
                    string rawStyle = input.Substring(valStart, valLen);
                    string decoded = WebUtility.HtmlDecode(rawStyle);
                    string safe = SanitizeStyle(decoded);
                    if (safe.Length > 0)
                        output.Append(" style=\"").Append(WebUtility.HtmlEncode(safe)).Append('"');
                    continue;
                }

                // 5) 其余普通属性原样保留（零子串分配直接切片写入）
                output.Append(' ').Append(nameText);
                if (hasValue)
                {
                    char q = quoteChar != '\0' ? quoteChar : '"';
                    output.Append('=').Append(q).Append(input, valStart, valLen).Append(q);
                }
            }

            if (selfClosing) output.Append(" /");
            output.Append('>');
        }

        private static bool IsAsciiLetters(ReadOnlySpan<char> text)
        {
            for (int i = 0; i < text.Length; i++)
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
            return IsDangerousUrlSpan(value.AsSpan());
        }

        private static bool IsDangerousUrlSpan(ReadOnlySpan<char> value)
        {
            if (value.IsEmpty) return false;

            // 快路径：不含 '&'（没有 HTML 实体需要解码）时直接跳过空白/控制符并检查首字母与协议前缀，零分配
            if (value.IndexOf('&') < 0)
            {
                Span<char> prefix = stackalloc char[24];
                int len = 0;
                for (int i = 0; i < value.Length && len < prefix.Length; i++)
                {
                    char ch = value[i];
                    if (ch <= 0x20 || ch == 0x7F || ch == '\u200B' || ch == '\uFEFF') continue;
                    if (ch >= 'A' && ch <= 'Z') ch = (char)(ch + ('a' - 'A'));
                    if (len == 0 && ch != 'j' && ch != 'v' && ch != 'd') return false;
                    prefix[len++] = ch;
                }
                if (len == 0) return false;
                ReadOnlySpan<char> normalized = prefix.Slice(0, len);
                for (int i = 0; i < DangerousSchemes.Length; i++)
                {
                    if (normalized.StartsWith(DangerousSchemes[i].AsSpan(), StringComparison.Ordinal)) return true;
                }
                return false;
            }

            // 含 '&'：还原数字实体（含无分号写法）与标准实体，再掐掉空白与不可见字符
            string raw = DecodeEntitiesForCheck(value);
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

        private static string DecodeEntitiesForCheck(ReadOnlySpan<char> value)
        {
            string text = value.ToString();
            if (text.IndexOf('&') >= 0)
            {
                string replaced = NumericEntity.Replace(text, match =>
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
                replaced = System.Net.WebUtility.HtmlDecode(replaced);
                text = Html5Punctuation.Replace(replaced, match =>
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
            }
            return text;
        }

        private static string DecodeNameToken(ReadOnlySpan<char> raw)
        {
            string decoded = DecodeEntitiesForCheck(raw);
            var sb = new StringBuilder(decoded.Length);
            for (int i = 0; i < decoded.Length; i++)
            {
                char ch = decoded[i];
                if (ch <= 0x20 || ch == 0x7F || ch == '\u200B' || ch == '\uFEFF') continue;
                sb.Append(ch);
            }
            return sb.ToString();
        }

        private static bool IsDangerousSvgValues(ReadOnlySpan<char> values)
        {
            if (values.IsEmpty) return false;
            // 先整体还原实体（含 &#59; / &semi; 分隔符），再按 ; 分段逐段判协议
            string decoded = DecodeEntitiesForCheck(values);
            string[] segments = decoded.Split(';');
            for (int i = 0; i < segments.Length; i++)
            {
                if (IsDangerousUrlSpan(segments[i].AsSpan())) return true;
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
