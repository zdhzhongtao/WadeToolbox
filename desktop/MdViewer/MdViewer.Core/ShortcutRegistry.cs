using System;
using System.Collections.Generic;
using System.Linq;

namespace MdViewer.Core
{
    /// <summary>快捷键作用域分层：明确区分软件内、Markdown 编辑区与可选系统全局快捷键。</summary>
    public enum ShortcutScope
    {
        /// <summary>软件激活态（主窗口前台时生效，弹窗与输入法组合态不抢键）。</summary>
        App = 0,

        /// <summary>Markdown 编辑态（分屏或即时渲染编辑区聚焦时生效）。</summary>
        Editor = 1,

        /// <summary>系统全局热键（默认关闭；走 Win32 RegisterHotKey，不用低级键盘钩子）。</summary>
        Global = 2
    }

    /// <summary>一条快捷键元数据，作为设置页、Ctrl+/ 速查浮层、帮助文档与低级钩子的单一数据源。</summary>
    public sealed class ShortcutDefinition
    {
        public string Id { get; set; }
        public string Action { get; set; }
        public string Gesture { get; set; }
        public string Category { get; set; }
        public string Title { get; set; }
        public string Description { get; set; }
        public ShortcutScope Scope { get; set; }
        public string Note { get; set; }

        // 可选 Win32 VK 匹配元数据（供 WebViewKeyboardHook 使用，0 表示不由低级钩子转发）
        public int VkCode { get; set; }
        public int AltVkCode { get; set; }
        public bool Ctrl { get; set; }
        public bool Shift { get; set; }
        public bool Alt { get; set; }
        public bool YieldWhenEditing { get; set; }
        public bool YieldInIr { get; set; }

        public string ScopeLabel
        {
            get
            {
                switch (Scope)
                {
                    case ShortcutScope.Editor: return "编辑态";
                    case ShortcutScope.Global: return "系统全局";
                    default: return "软件内";
                }
            }
        }
    }

    /// <summary>解析后的全局热键组合。</summary>
    public readonly struct HotkeySpec
    {
        public bool Ctrl { get; }
        public bool Shift { get; }
        public bool Alt { get; }
        public int VkCode { get; }
        public string Normalized { get; }

        public HotkeySpec(bool ctrl, bool shift, bool alt, int vkCode, string normalized)
        {
            Ctrl = ctrl;
            Shift = shift;
            Alt = alt;
            VkCode = vkCode;
            Normalized = normalized;
        }
    }

    /// <summary>
    /// 统一快捷键元数据注册表（纯 net10.0，无 WPF 依赖）。
    /// 所有展示界面与 WebView2 前台按键拦截共用这一份定义，杜绝多处漂移。
    /// </summary>
    public static class ShortcutRegistry
    {
        private const int VK_TAB = 0x09;
        private const int VK_LEFT = 0x25;
        private const int VK_RIGHT = 0x27;
        private const int VK_0 = 0x30;
        private const int VK_B = 0x42;
        private const int VK_C = 0x43;
        private const int VK_D = 0x44;
        private const int VK_E = 0x45;
        private const int VK_F = 0x46;
        private const int VK_G = 0x47;
        private const int VK_H = 0x48;
        private const int VK_K = 0x4B;
        private const int VK_M = 0x4D;
        private const int VK_N = 0x4E;
        private const int VK_O = 0x4F;
        private const int VK_P = 0x50;
        private const int VK_R = 0x52;
        private const int VK_S = 0x53;
        private const int VK_T = 0x54;
        private const int VK_W = 0x57;
        private const int VK_F5 = 0x74;
        private const int VK_F11 = 0x7A;
        private const int VK_OEM_PLUS = 0xBB;
        private const int VK_OEM_COMMA = 0xBC;
        private const int VK_OEM_MINUS = 0xBD;
        private const int VK_OEM_2 = 0xBF;
        private const int VK_ADD = 0x6B;
        private const int VK_SUBTRACT = 0x6D;
        private const int VK_NUMPAD0 = 0x60;

        public const string DefaultGlobalHotkey = "Ctrl+Shift+Alt+M";

        private static readonly ShortcutDefinition[] Items =
        {
            // ── 软件内：导航与标签 ──
            new ShortcutDefinition { Id = "app.newDoc", Action = "newDoc", Gesture = "Ctrl+N", Category = "导航与标签", Title = "新建文档", Description = "创建空白 Markdown 草稿并进入分屏编辑", Scope = ShortcutScope.App, VkCode = VK_N, Ctrl = true },
            new ShortcutDefinition { Id = "app.open", Action = "open", Gesture = "Ctrl+O", Category = "导航与标签", Title = "打开或导入文档", Description = "支持 .md / .epub / Office / HTML / PDF 等", Scope = ShortcutScope.App, VkCode = VK_O, Ctrl = true },
            new ShortcutDefinition { Id = "app.quickSwitch", Action = "quickSwitch", Gesture = "Ctrl+K", Category = "导航与标签", Title = "工作区文档快切", Description = "秒搜已打开标签、最近与书库文档", Scope = ShortcutScope.App, Note = "编辑态可切换为插入链接", VkCode = VK_K, Ctrl = true },
            new ShortcutDefinition { Id = "app.commandPalette", Action = "commandPalette", Gesture = "Ctrl+Shift+P", Category = "导航与标签", Title = "命令面板", Description = "搜索全部命令、主题与快捷键入口", Scope = ShortcutScope.App, VkCode = VK_P, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.recent", Action = "recent", Gesture = "Ctrl+E", Category = "导航与标签", Title = "最近打开", Description = "打开最近阅读列表", Scope = ShortcutScope.App, VkCode = VK_E, Ctrl = true, YieldInIr = true },
            new ShortcutDefinition { Id = "app.closeTab", Action = "closeTab", Gesture = "Ctrl+W", Category = "导航与标签", Title = "关闭当前标签", Description = "若含未保存改动会先提示保存", Scope = ShortcutScope.App, VkCode = VK_W, Ctrl = true },
            new ShortcutDefinition { Id = "app.reopenTab", Action = "reopenTab", Gesture = "Ctrl+Shift+T", Category = "导航与标签", Title = "恢复刚关闭的标签", Description = "按关闭顺序重新打开标签页", Scope = ShortcutScope.App, VkCode = VK_T, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.nextTab", Action = "nextTab", Gesture = "Ctrl+Tab", Category = "导航与标签", Title = "切换到下一个标签", Description = "循环切换到右侧标签页", Scope = ShortcutScope.App, VkCode = VK_TAB, Ctrl = true },
            new ShortcutDefinition { Id = "app.prevTab", Action = "prevTab", Gesture = "Ctrl+Shift+Tab", Category = "导航与标签", Title = "切换到上一个标签", Description = "循环切换到左侧标签页", Scope = ShortcutScope.App, VkCode = VK_TAB, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.tabIndex", Action = "tab:*", Gesture = "Ctrl+1~9 / Alt+1~9", Category = "导航与标签", Title = "直达指定标签", Description = "阅读态支持 Ctrl+1~9；全模式支持 Alt+1~9", Scope = ShortcutScope.App, Note = "编辑态 Ctrl+1~6 用于设置标题级别" },
            new ShortcutDefinition { Id = "app.back", Action = "back", Gesture = "Alt+←", Category = "导航与标签", Title = "上一份文档", Description = "后退到浏览历史上一份", Scope = ShortcutScope.App, VkCode = VK_LEFT, Alt = true },
            new ShortcutDefinition { Id = "app.forward", Action = "forward", Gesture = "Alt+→", Category = "导航与标签", Title = "下一份文档", Description = "前进到浏览历史下一份", Scope = ShortcutScope.App, VkCode = VK_RIGHT, Alt = true },

            // ── 软件内：查找、保存与导出 ──
            new ShortcutDefinition { Id = "app.save", Action = "save", Gesture = "Ctrl+S", Category = "查找与导出", Title = "保存改动", Description = "原子写回磁盘并自动记录历史快照", Scope = ShortcutScope.App, VkCode = VK_S, Ctrl = true },
            new ShortcutDefinition { Id = "app.find", Action = "find", Gesture = "Ctrl+F", Category = "查找与导出", Title = "页内查找", Description = "高亮全部匹配并支持区分大小写", Scope = ShortcutScope.App, VkCode = VK_F, Ctrl = true },
            new ShortcutDefinition { Id = "app.findReplace", Action = "findReplace", Gesture = "Ctrl+H", Category = "查找与导出", Title = "查找与替换", Description = "支持逐个替换与全部替换", Scope = ShortcutScope.App, VkCode = VK_H, Ctrl = true },
            new ShortcutDefinition { Id = "app.gotoLine", Action = "gotoLine", Gesture = "Ctrl+G", Category = "查找与导出", Title = "跳转到指定行", Description = "快速定位到文档指定行号", Scope = ShortcutScope.App, VkCode = VK_G, Ctrl = true },
            new ShortcutDefinition { Id = "app.exportPdf", Action = "exportPdf", Gesture = "Ctrl+P", Category = "查找与导出", Title = "导出 PDF", Description = "可选纸张、方向、边距、页眉页脚与主题", Scope = ShortcutScope.App, VkCode = VK_P, Ctrl = true },
            new ShortcutDefinition { Id = "app.exportPng", Action = "exportPng", Gesture = "Ctrl+Shift+S", Category = "查找与导出", Title = "导出长图（PNG）", Description = "支持桌面版式或手机 420px 2x 分片拼接", Scope = ShortcutScope.App, VkCode = VK_S, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.copyRich", Action = "copyRich", Gesture = "Ctrl+Shift+C", Category = "查找与导出", Title = "复制为富文本", Description = "内联样式与本地图，可直接贴到 Word/飞书/邮件", Scope = ShortcutScope.App, VkCode = VK_C, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.pastePlain", Action = "pastePlain", Gesture = "Ctrl+Shift+V", Category = "查找与导出", Title = "粘贴为纯文本", Description = "跳过富文本自动转 Markdown", Scope = ShortcutScope.App },
            new ShortcutDefinition { Id = "app.editor", Action = "editor", Gesture = "Ctrl+Shift+E", Category = "查找与导出", Title = "用外部程序编辑", Description = "使用 VS Code / Typora / 自定义编辑器打开", Scope = ShortcutScope.App, VkCode = VK_E, Ctrl = true, Shift = true },

            // ── 软件内：视图与辅助 ──
            new ShortcutDefinition { Id = "app.mode", Action = "mode", Gesture = "Ctrl+Shift+M", Category = "视图与辅助", Title = "切换阅读 / 分屏 / 即时渲染", Description = "打开模式切换菜单", Scope = ShortcutScope.App, VkCode = VK_M, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.toc", Action = "toc", Gesture = "Ctrl+T", Category = "视图与辅助", Title = "显示 / 隐藏侧栏", Description = "切换左侧大纲/书库/笔记侧栏", Scope = ShortcutScope.App, VkCode = VK_T, Ctrl = true },
            new ShortcutDefinition { Id = "app.wide", Action = "wide", Gesture = "Ctrl+Shift+W", Category = "视图与辅助", Title = "宽屏模式开关", Description = "正文铺满窗口，宽表横向滚动", Scope = ShortcutScope.App, VkCode = VK_W, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.theme", Action = "theme", Gesture = "Ctrl+Shift+D", Category = "视图与辅助", Title = "浅色 / 深色主题快切", Description = "在当前主题配对的明暗版本间切换", Scope = ShortcutScope.App, VkCode = VK_D, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.fontUp", Action = "fontUp", Gesture = "Ctrl++", Category = "视图与辅助", Title = "增大字号", Description = "字号范围 12~32 px", Scope = ShortcutScope.App, VkCode = VK_OEM_PLUS, AltVkCode = VK_ADD, Ctrl = true },
            new ShortcutDefinition { Id = "app.fontDown", Action = "fontDown", Gesture = "Ctrl+-", Category = "视图与辅助", Title = "减小字号", Description = "字号范围 12~32 px", Scope = ShortcutScope.App, VkCode = VK_OEM_MINUS, AltVkCode = VK_SUBTRACT, Ctrl = true },
            new ShortcutDefinition { Id = "app.fontReset", Action = "fontReset", Gesture = "Ctrl+0", Category = "视图与辅助", Title = "重置字号", Description = "恢复默认 16 px", Scope = ShortcutScope.App, VkCode = VK_0, AltVkCode = VK_NUMPAD0, Ctrl = true },
            new ShortcutDefinition { Id = "app.zen", Action = "zen", Gesture = "F11", Category = "视图与辅助", Title = "无干扰全屏", Description = "隐藏标题栏与状态栏，Esc 退出", Scope = ShortcutScope.App, VkCode = VK_F11 },
            new ShortcutDefinition { Id = "app.slideshow", Action = "slideshow", Gesture = "Shift+F5", Category = "视图与辅助", Title = "幻灯片演示", Description = "按分割线或标题分页放映", Scope = ShortcutScope.App },
            new ShortcutDefinition { Id = "app.reload", Action = "reload", Gesture = "F5", Category = "视图与辅助", Title = "重新读取文档", Description = "从磁盘重新载入当前文件", Scope = ShortcutScope.App, VkCode = VK_F5 },
            new ShortcutDefinition { Id = "app.pinWindow", Action = "pinWindow", Gesture = "Alt+P", Category = "视图与辅助", Title = "窗口置顶开关", Description = "让阅读窗口始终保持在最前", Scope = ShortcutScope.App, VkCode = VK_P, Alt = true },
            new ShortcutDefinition { Id = "app.speak", Action = "speak", Gesture = "Ctrl+Shift+R", Category = "视图与辅助", Title = "朗读 / 暂停", Description = "按段落调用系统语音朗读", Scope = ShortcutScope.App, VkCode = VK_R, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.bookmark", Action = "bookmark", Gesture = "Ctrl+Shift+B", Category = "视图与辅助", Title = "添加书签", Description = "记录当前滚动位置为书签", Scope = ShortcutScope.App, VkCode = VK_B, Ctrl = true, Shift = true },
            new ShortcutDefinition { Id = "app.settings", Action = "settings", Gesture = "Ctrl+,", Category = "视图与辅助", Title = "打开设置", Description = "外观、排版、快捷键、更新与维护", Scope = ShortcutScope.App, VkCode = VK_OEM_COMMA, Ctrl = true },
            new ShortcutDefinition { Id = "app.shortcutsHelp", Action = "shortcutsHelp", Gesture = "Ctrl+/", Category = "视图与辅助", Title = "快捷键速查表", Description = "打开可搜索的快捷键分组面板", Scope = ShortcutScope.App, VkCode = VK_OEM_2, Ctrl = true },

            // ── Markdown 编辑：行内格式 ──
            new ShortcutDefinition { Id = "edit.bold", Action = "edit:bold", Gesture = "Ctrl+B", Category = "行内格式", Title = "加粗", Description = "包裹或取消 **文本**", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.italic", Action = "edit:italic", Gesture = "Ctrl+I", Category = "行内格式", Title = "斜体", Description = "包裹或取消 *文本*", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.strike", Action = "edit:strike", Gesture = "Alt+Shift+5 / Ctrl+Shift+X", Category = "行内格式", Title = "删除线", Description = "包裹或取消 ~~文本~~", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.inlineCode", Action = "edit:inlineCode", Gesture = "Ctrl+`", Category = "行内格式", Title = "行内代码", Description = "包裹或取消 `代码`", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.highlight", Action = "edit:highlight", Gesture = "Ctrl+Shift+H", Category = "行内格式", Title = "高亮标记", Description = "包裹或取消 ==文本==", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.link", Action = "edit:link", Gesture = "Ctrl+K", Category = "行内格式", Title = "插入超链接", Description = "将选区包裹为 [文本](url)", Scope = ShortcutScope.Editor, Note = "可在设置 → 快捷键中切换回文档快切" },
            new ShortcutDefinition { Id = "edit.image", Action = "edit:image", Gesture = "Ctrl+Shift+I", Category = "行内格式", Title = "插入图片", Description = "选择本地图片并落盘到文档 .assets 目录", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.clearFormat", Action = "edit:clearFormat", Gesture = "Ctrl+\\", Category = "行内格式", Title = "清除行内格式", Description = "移除选中文字的加粗/斜体/删除线/代码/高亮", Scope = ShortcutScope.Editor },

            // ── Markdown 编辑：标题与块级 ──
            new ShortcutDefinition { Id = "edit.heading", Action = "edit:heading", Gesture = "Ctrl+1 ~ Ctrl+6", Category = "标题与块级", Title = "设为 1～6 级标题", Description = "快速切换当前行 ATX 标题级别", Scope = ShortcutScope.Editor, Note = "编辑态下切标签改用 Ctrl+Tab / Alt+1~9" },
            new ShortcutDefinition { Id = "edit.paragraph", Action = "edit:paragraph", Gesture = "Ctrl+Alt+0", Category = "标题与块级", Title = "还原普通段落", Description = "移除当前行标题前缀（避开 Ctrl+0 字号重置）", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.quote", Action = "edit:quote", Gesture = "Ctrl+Shift+Q", Category = "标题与块级", Title = "引用块", Description = "切换 > 引用前缀", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.ul", Action = "edit:ul", Gesture = "Ctrl+Shift+U", Category = "标题与块级", Title = "无序列表", Description = "切换 - 列表前缀", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.ol", Action = "edit:ol", Gesture = "Ctrl+Shift+O", Category = "标题与块级", Title = "有序列表", Description = "切换 1. 有序列表前缀", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.task", Action = "edit:task", Gesture = "Ctrl+Alt+X", Category = "标题与块级", Title = "插入任务列表", Description = "切换 - [ ] 待办前缀", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.toggleTask", Action = "edit:toggleTask", Gesture = "Ctrl+Enter", Category = "标题与块级", Title = "切换待办完成状态", Description = "当前行 - [ ] 与 - [x] 互转", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.codeBlock", Action = "edit:codeBlock", Gesture = "Ctrl+Shift+K", Category = "标题与块级", Title = "围栏代码块", Description = "插入 ``` 代码块模板", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.table", Action = "edit:table", Gesture = "Ctrl+Alt+T", Category = "标题与块级", Title = "插入表格", Description = "弹出行列选择器插入 GFM 表格（避开 Ctrl+Shift+T）", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.math", Action = "edit:math", Gesture = "Ctrl+Alt+M", Category = "标题与块级", Title = "数学公式块", Description = "插入 $$ KaTeX 公式块", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.hr", Action = "edit:hr", Gesture = "Ctrl+Shift+-", Category = "标题与块级", Title = "分割线", Description = "插入 --- 水平分割线", Scope = ShortcutScope.Editor },

            // ── Markdown 编辑：行编辑与效率 ──
            new ShortcutDefinition { Id = "edit.moveUp", Action = "edit:moveUp", Gesture = "Alt+↑", Category = "行编辑与效率", Title = "上移当前行", Description = "将当前行或选区整体上移一行", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.moveDown", Action = "edit:moveDown", Gesture = "Alt+↓", Category = "行编辑与效率", Title = "下移当前行", Description = "将当前行或选区整体下移一行", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.duplicateLine", Action = "edit:duplicateLine", Gesture = "Alt+Shift+↓", Category = "行编辑与效率", Title = "复制当前行", Description = "在下方复制当前行或选区（避开 Ctrl+Shift+D）", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.deleteLine", Action = "edit:deleteLine", Gesture = "Ctrl+Shift+Backspace", Category = "行编辑与效率", Title = "删除当前行", Description = "删除光标所在行", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.indent", Action = "edit:indent", Gesture = "Tab / Shift+Tab", Category = "行编辑与效率", Title = "缩进 / 反缩进", Description = "多行统一增减 2 个空格缩进", Scope = ShortcutScope.Editor },
            new ShortcutDefinition { Id = "edit.slash", Action = "edit:slash", Gesture = "/", Category = "行编辑与效率", Title = "快捷块菜单", Description = "段首或空白后输入 / 插入标题、表格、Mermaid 等", Scope = ShortcutScope.Editor },

            // ── 系统全局（默认关闭） ──
            new ShortcutDefinition { Id = "global.activate", Action = "globalActivate", Gesture = DefaultGlobalHotkey, Category = "系统全局（默认关闭）", Title = "全局唤起 / 切换主窗口", Description = "后台任意软件下按此热键还原并激活 MdViewer（RegisterHotKey）", Scope = ShortcutScope.Global, Note = "需在设置 → 快捷键中手动开启" }
        };

        public static IReadOnlyList<ShortcutDefinition> All => Items;

        public static List<ShortcutDefinition> Search(string query, ShortcutScope? scopeFilter = null)
        {
            string q = (query ?? string.Empty).Trim();
            var list = new List<ShortcutDefinition>(Items.Length);
            foreach (var item in Items)
            {
                if (scopeFilter.HasValue && item.Scope != scopeFilter.Value) continue;
                if (q.Length > 0)
                {
                    bool hit = (item.Title ?? string.Empty).IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0
                        || (item.Gesture ?? string.Empty).IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0
                        || (item.Description ?? string.Empty).IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0
                        || (item.Category ?? string.Empty).IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0
                        || item.ScopeLabel.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0;
                    if (!hit) continue;
                }
                list.Add(item);
            }
            return list;
        }

        /// <summary>
        /// 低级键盘钩子匹配入口：只在主窗口前台时调用；编辑态主动放行编辑专用键位。
        /// </summary>
        public static string TryMatchApp(int vk, bool ctrl, bool shift, bool alt, bool isEditing, bool isIr, bool editCtrlKInsertsLink = true)
        {
            // 必须放行 AltGr（Ctrl+Alt）组合键
            if (ctrl && alt) return null;

            // 全模式支持 Alt+1~9 切标签
            if (alt && !ctrl && !shift && vk >= 0x31 && vk <= 0x39)
                return "tab:" + (vk - 0x31);

            // 编辑态下 Ctrl+K 让给编辑器插入链接（当设置开启时）
            if (isEditing && editCtrlKInsertsLink && ctrl && !shift && !alt && vk == VK_K)
                return null;

            // 阅读态支持 Ctrl+1~9 切标签；编辑态 Ctrl+1~6 留给标题级别
            if (!isEditing && ctrl && !shift && !alt && vk >= 0x31 && vk <= 0x39)
                return "tab:" + (vk - 0x31);

            foreach (var item in Items)
            {
                if (item.Scope != ShortcutScope.App || item.VkCode == 0) continue;
                if (item.Ctrl != ctrl || item.Shift != shift || item.Alt != alt) continue;
                if (item.YieldWhenEditing && isEditing) continue;
                if (item.YieldInIr && isIr) continue;
                if (vk == item.VkCode || (item.AltVkCode != 0 && vk == item.AltVkCode))
                    return item.Action;
            }
            return null;
        }

        /// <summary>解析形如 "Ctrl+Shift+Alt+M" 的热键字符串为 Win32 VK 与修饰键。</summary>
        public static bool TryParseHotkey(string gesture, out HotkeySpec spec)
        {
            spec = default;
            if (string.IsNullOrWhiteSpace(gesture)) return false;

            bool ctrl = false, shift = false, alt = false;
            int vk = 0;
            string keyLabel = null;

            string[] parts = gesture.Split(new[] { '+' }, StringSplitOptions.RemoveEmptyEntries);
            foreach (string raw in parts)
            {
                string token = raw.Trim();
                if (token.Equals("Ctrl", StringComparison.OrdinalIgnoreCase)
                    || token.Equals("Control", StringComparison.OrdinalIgnoreCase))
                    ctrl = true;
                else if (token.Equals("Shift", StringComparison.OrdinalIgnoreCase))
                    shift = true;
                else if (token.Equals("Alt", StringComparison.OrdinalIgnoreCase))
                    alt = true;
                else
                {
                    if (vk != 0) return false;
                    if (!TryParseKeyToken(token, out vk, out keyLabel)) return false;
                }
            }

            if (vk == 0 || (!ctrl && !alt)) return false; // 全局热键至少含 Ctrl 或 Alt，避免误劫持单键
            var normalizedParts = new List<string>(4);
            if (ctrl) normalizedParts.Add("Ctrl");
            if (shift) normalizedParts.Add("Shift");
            if (alt) normalizedParts.Add("Alt");
            normalizedParts.Add(keyLabel);
            spec = new HotkeySpec(ctrl, shift, alt, vk, string.Join("+", normalizedParts));
            return true;
        }

        private static bool TryParseKeyToken(string token, out int vk, out string label)
        {
            vk = 0;
            label = null;
            if (string.IsNullOrWhiteSpace(token)) return false;
            string t = token.Trim().ToUpperInvariant();

            if (t.Length == 1 && t[0] >= 'A' && t[0] <= 'Z')
            {
                vk = t[0];
                label = t;
                return true;
            }
            if (t.Length == 1 && t[0] >= '0' && t[0] <= '9')
            {
                vk = t[0];
                label = t;
                return true;
            }
            if (t == "SPACE")
            {
                vk = 0x20;
                label = "Space";
                return true;
            }
            if (t.StartsWith("F", StringComparison.Ordinal) && int.TryParse(t.Substring(1), out int fNum) && fNum >= 1 && fNum <= 12)
            {
                vk = 0x70 + (fNum - 1);
                label = "F" + fNum;
                return true;
            }
            return false;
        }
    }
}
