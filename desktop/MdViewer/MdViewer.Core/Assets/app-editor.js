// MdViewer 编辑模块（仅在 split / ir 编辑态加载）
//   · 分屏块级 Diff 局部 DOM Patch（保留未改 Mermaid/KaTeX 节点引用）
//   · / 斜杠快捷块菜单、Enter 智能续行、2 空格 Tab 缩进/反缩进
//   · Vditor IR 桥接、分屏行级双向滚动同步、图片与富文本智能粘贴
(function () {
    'use strict';
    var M = window.__mdvInternal;
    if (!M) return;

    var post = M.post;
    var escapeHtml = M.escapeHtml;
    var root = M.root;
    var sourceBox = M.sourceBox;
    var splitMode = M.splitMode;
    var irMode = M.irMode;
    var editing = M.editing;
    var sourceInputBound = false;
    var vendorBaseUrl = M.vendorBaseUrl;
    var loadVendorCss = M.loadVendorCss;
    var loadVendorScript = M.loadVendorScript;
    var notifyReady = M.notifyReady;

    // ───────────────────────── 编辑共用 ─────────────────────────

    // 光标处插字符串：优先用 execCommand('insertText') 保留原生 Ctrl+Z 撤销栈。
    function insertAtCursor(text, box) {
        var value = String(text == null ? '' : text);
        if (!box && vditor && vditorReady && typeof vditor.insertValue === 'function') {
            try {
                if (typeof vditor.focus === 'function') vditor.focus();
                vditor.insertValue(value);
                syncVditorSource();
                return;
            } catch (e) {
                // Vditor 未聚焦或抛错时降级追加到末尾并重新同步
                try {
                    var cur = vditor.getValue();
                    vditor.setValue((cur || '') + '\n' + value);
                    syncVditorSource();
                    return;
                } catch (e2) { }
            }
        }
        var target = box || sourceBox;
        if (!target) return;
        target.focus();
        var inserted = false;
        try {
            if (typeof document.execCommand === 'function') {
                inserted = document.execCommand('insertText', false, value);
            }
        } catch (e) { inserted = false; }
        if (!inserted) {
            var start = target.selectionStart;
            var end = target.selectionEnd;
            if (start === null || end === null) start = end = target.value.length;
            target.value = target.value.substring(0, start) + value + target.value.substring(end);
            var caret = start + value.length;
            try { target.setSelectionRange(caret, caret); } catch (e) { }
            target.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    // 整篇替换源码：查找替换和「一键规范化」共用；silent=true 时（如采纳磁盘版本）不回发 sourceChanged 避免重新标脏。
    function setSourceText(payload) {
        var silent = false;
        var raw = payload;
        if (payload && typeof payload === 'object') {
            silent = !!payload.silent;
            raw = payload.text;
        }
        var value = String(raw == null ? '' : raw);
        if (vditor && vditorReady && typeof vditor.setValue === 'function') {
            try {
                if (silent) {
                    lastVditorSource = value;
                    if (sourceBox) sourceBox.value = value;
                    vditor.setValue(value, true);
                } else {
                    vditor.setValue(value);
                    syncVditorSource();
                }
                return;
            } catch (e) { }
        }
        if (sourceBox) {
            sourceBox.value = value;
            try { sourceBox.setSelectionRange(value.length, value.length); } catch (e) { }
            if (!silent) sourceBox.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    // 多行 Tab / Shift+Tab 缩进与反缩进
    function handleTextareaTab(target, shiftKey) {
        var val = target.value;
        var start = target.selectionStart || 0;
        var end = target.selectionEnd || 0;
        if (start === end && !shiftKey) {
            insertAtCursor('  ', target);
            return;
        }
        var lineStart = val.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        var lineEnd = val.indexOf('\n', end);
        if (lineEnd < 0) lineEnd = val.length;
        var block = val.substring(lineStart, lineEnd);
        var lines = block.split('\n');
        var nextLines = [];
        for (var i = 0; i < lines.length; i++) {
            if (shiftKey) {
                nextLines.push(lines[i].replace(/^(?:  |\t| )/, ''));
            } else {
                nextLines.push('  ' + lines[i]);
            }
        }
        var replaced = nextLines.join('\n');
        target.setSelectionRange(lineStart, lineEnd);
        insertAtCursor(replaced, target);
        try { target.setSelectionRange(lineStart, lineStart + replaced.length); } catch (e) { }
    }

    // 宿主常规保存把草稿图片搬迁到 <文档>.assets/ 后，把映射表同步回编辑区，避免下次保存覆盖坏链接
    function replaceAssetLinksInEditor(map) {
        if (!map || typeof map !== 'object') return;
        var keys = Object.keys(map);
        if (keys.length === 0) return;

        function applyMap(text) {
            var out = String(text || '');
            for (var i = 0; i < keys.length; i++) {
                var k = keys[i];
                var v = map[k];
                if (!k || !v) continue;
                out = out.split(k).join(v);
            }
            return out;
        }

        if (sourceBox) {
            var prevStart = sourceBox.selectionStart;
            var prevEnd = sourceBox.selectionEnd;
            var updated = applyMap(sourceBox.value);
            if (updated !== sourceBox.value) {
                sourceBox.value = updated;
                try { sourceBox.setSelectionRange(prevStart, prevEnd); } catch (e) { }
            }
        }
        if (vditor && vditorReady && typeof vditor.getValue === 'function' && typeof vditor.setValue === 'function') {
            try {
                var cur = vditor.getValue();
                var next = applyMap(cur);
                if (next !== cur) {
                    lastVditorSource = next;
                    if (sourceBox) sourceBox.value = next;
                    vditor.setValue(next, true);
                }
            } catch (e) { }
        }
    }

    function imageExtOf(file) {
        var type = ((file && file.type) || '').toLowerCase();
        if (type === 'image/png') return 'png';
        if (type === 'image/jpeg' || type === 'image/jpg') return 'jpg';
        if (type === 'image/gif') return 'gif';
        if (type === 'image/bmp') return 'bmp';
        if (type === 'image/webp') return 'webp';

        // 有些截图工具不填 MIME，只能看名字；svg 一直拒绝（脚本注入风险）
        var name = ((file && file.name) || '').toLowerCase();
        var match = /\.([a-z0-9]+)$/.exec(name);
        if (!match) return null;
        var ext = match[1];
        if (ext === 'jpg' || ext === 'jpeg' || ext === 'png' || ext === 'gif' ||
            ext === 'bmp' || ext === 'webp') return ext === 'jpeg' ? 'jpg' : ext;
        return null;
    }

    // 图片一律交给宿主落盘，页面不碰本地路径；回执是宿主发回来的 insertText
    function sendImageFile(file) {
        var ext = imageExtOf(file);
        if (!ext) {
            post('notice', '只支持 png、jpg、jpeg、gif、bmp、webp 图片');
            return;
        }
        var reader = new FileReader();
        reader.onload = function () {
            var raw = String(reader.result || '');
            var comma = raw.indexOf(',');
            if (comma < 0) { post('notice', '这张图片读不出来，换一张试试'); return; }
            post('pasteImage', { base64: raw.substring(comma + 1), ext: ext });
        };
        reader.onerror = function () { post('notice', '这张图片读不出来，换一张试试'); };
        reader.readAsDataURL(file);
    }

    function onSourcePaste(e) {
        var cd = e.clipboardData;
        if (!cd) return;
        var items = cd.items;
        var images = [];
        if (items) {
            for (var i = 0; i < items.length; i++) {
                var item = items[i];
                if (!item || item.kind !== 'file') continue;
                var file = item.getAsFile ? item.getAsFile() : null;
                if (!file) continue;
                if (!imageExtOf(file)) continue;
                images.push(file);
            }
        }
        if (images.length > 0) {
            e.preventDefault();   // 优先拦截图片并落盘
            for (var j = 0; j < images.length; j++) sendImageFile(images[j]);
            return;
        }

        // P1-2 富文本智能粘贴：剪贴板有 HTML 且包含语义标签时交给宿主转标准 Markdown
        if (typeof cd.getData === 'function') {
            var html = cd.getData('text/html') || '';
            var plain = cd.getData('text/plain') || '';
            if (html && /<(?:h[1-6]|strong|b|em|i|del|s|code|pre|blockquote|ul|ol|li|table|a\s+href|img\s+src|hr)\b/i.test(html)) {
                e.preventDefault();
                post('pasteRichHtml', { html: html, plain: plain });
            }
        }
    }

    function onSourceDrop(e) {
        var files = e.dataTransfer && e.dataTransfer.files;
        if (!files || !files.length) return;
        var images = [];
        var rejected = 0;
        for (var i = 0; i < files.length; i++) {
            if (imageExtOf(files[i])) images.push(files[i]);
            else rejected++;
        }
        if (images.length > 0) {
            e.preventDefault();
            for (var j = 0; j < images.length; j++) sendImageFile(images[j]);
        } else if (rejected > 0) {
            e.preventDefault();
            post('notice', '只支持拖入 png、jpg、jpeg、gif、bmp、webp 图片');
        }
    }

    // ───────────────────────── 分屏行级双向滚动同步 ─────────────────────────
    // 优先用 Markdig 注入的 data-source-line 块级锚点插值对齐；没有行号时退回百分比映射。
    var scrollSyncing = false;
    var scrollSyncTimer = null;

    function sourceLineMetrics() {
        var text = sourceBox ? sourceBox.value : '';
        var totalLines = 1;
        for (var i = 0; i < text.length; i++) if (text.charCodeAt(i) === 10) totalLines++;
        var maxSource = Math.max(0, sourceBox.scrollHeight - sourceBox.clientHeight);
        var ratio = maxSource > 0 ? sourceBox.scrollTop / maxSource : 0;
        var topLine = ratio * Math.max(1, totalLines - 1);
        return { totalLines: totalLines, maxSource: maxSource, ratio: ratio, topLine: topLine };
    }

    function previewLineAnchors() {
        var nodes = root.querySelectorAll('[data-source-line]');
        var list = [];
        for (var i = 0; i < nodes.length; i++) {
            var line = parseInt(nodes[i].getAttribute('data-source-line'), 10);
            if (!isFinite(line)) continue;
            var top = nodes[i].getBoundingClientRect().top + window.scrollY;
            list.push({ line: line, top: top });
        }
        return list;
    }

    function syncScrollFromSource() {
        if (!splitMode || scrollSyncing) return;
        var m = sourceLineMetrics();
        if (m.maxSource <= 0) return;
        var maxPage = Math.max(0, (document.documentElement.scrollHeight || 0) - window.innerHeight);
        if (maxPage <= 0) return;

        var targetY = m.ratio * maxPage;
        var anchors = previewLineAnchors();
        if (anchors.length >= 2) {
            var prev = anchors[0];
            var next = anchors[anchors.length - 1];
            for (var i = 0; i < anchors.length; i++) {
                if (anchors[i].line <= m.topLine) prev = anchors[i];
                if (anchors[i].line >= m.topLine) { next = anchors[i]; break; }
            }
            if (next.line > prev.line) {
                var frac = (m.topLine - prev.line) / (next.line - prev.line);
                targetY = prev.top + frac * (next.top - prev.top);
            } else {
                targetY = prev.top;
            }
            targetY = Math.max(0, Math.min(maxPage, targetY));
        }

        scrollSyncing = true;
        window.scrollTo(0, targetY);
        clearTimeout(scrollSyncTimer);
        scrollSyncTimer = setTimeout(function () { scrollSyncing = false; }, 90);
    }

    function syncScrollFromPage() {
        if (!splitMode || scrollSyncing) return;
        var maxPage = Math.max(0, (document.documentElement.scrollHeight || 0) - window.innerHeight);
        if (maxPage <= 0) return;
        var m = sourceLineMetrics();
        if (m.maxSource <= 0) return;

        var targetTop = (window.scrollY / maxPage) * m.maxSource;
        var anchors = previewLineAnchors();
        if (anchors.length >= 2) {
            var curY = window.scrollY + 24;
            var prev = anchors[0];
            var next = anchors[anchors.length - 1];
            for (var i = 0; i < anchors.length; i++) {
                if (anchors[i].top <= curY) prev = anchors[i];
                if (anchors[i].top >= curY) { next = anchors[i]; break; }
            }
            var estLine = prev.line;
            if (next.top > prev.top && next.line > prev.line) {
                var frac = (curY - prev.top) / (next.top - prev.top);
                estLine = prev.line + frac * (next.line - prev.line);
            }
            targetTop = (estLine / Math.max(1, m.totalLines - 1)) * m.maxSource;
            targetTop = Math.max(0, Math.min(m.maxSource, targetTop));
        }

        scrollSyncing = true;
        sourceBox.scrollTop = targetTop;
        clearTimeout(scrollSyncTimer);
        scrollSyncTimer = setTimeout(function () { scrollSyncing = false; }, 90);
    }

    // ───────────────────────── P2-1 分屏预览块级 Diff 局部 DOM Patch ─────────────────────────

    function computeRawHash(el) {
        var html = (el && el.outerHTML) ? el.outerHTML : '';
        // 忽略 data-source-line 行号属性，避免上方增删行导致下方未改动的 Mermaid/KaTeX/代码块重算
        var normalized = html.replace(/\sdata-source-line="\d+"/g, '');
        var h = 2166136261;
        for (var i = 0; i < normalized.length; i++) {
            h ^= normalized.charCodeAt(i);
            h = (h + (h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24)) >>> 0;
        }
        return h.toString(16);
    }

    function stampRawHashes(container) {
        if (!container) return;
        var children = container.children;
        for (var i = 0; i < children.length; i++) {
            if (!children[i].getAttribute('data-raw-hash')) {
                children[i].setAttribute('data-raw-hash', computeRawHash(children[i]));
            }
        }
    }

    function enhanceInsertedNodes(nodes) {
        if (!nodes || nodes.length === 0) return;
        var needMath = false;
        var needMermaid = false;
        var needHljs = false;

        for (var i = 0; i < nodes.length; i++) {
            var n = nodes[i];
            if (!window.katex && (n.classList && n.classList.contains('math') || (n.querySelector && n.querySelector('.math')))) needMath = true;
            if (!window.mermaid && n.querySelector && n.querySelector('pre > code.language-mermaid, pre > code.lang-mermaid')) needMermaid = true;
            if (!window.hljs && n.querySelector && n.querySelector('pre > code[class*="language-"]')) needHljs = true;
        }

        if (needMath) {
            loadVendorCss(['vditor', 'dist', 'js', 'katex', 'katex.min.css'].join('/'));
            loadVendorScript(['vditor', 'dist', 'js', 'katex', 'katex' + '.min.js'].join('/')).then(function () {
                for (var j = 0; j < nodes.length; j++) if (nodes[j].isConnected) M.renderMath(nodes[j]);
            });
        } else {
            for (var m = 0; m < nodes.length; m++) M.renderMath(nodes[m]);
        }

        if (needHljs) {
            loadVendorScript(['vditor', 'dist', 'js', 'highlight.js', 'highlight' + '.min.js'].join('/')).then(function () {
                for (var j = 0; j < nodes.length; j++) if (nodes[j].isConnected) M.setupCodeBlocks(nodes[j]);
            });
        } else {
            for (var c = 0; c < nodes.length; c++) M.setupCodeBlocks(nodes[c]);
        }

        if (needMermaid) {
            loadVendorScript(['mermaid', 'mermaid' + '.min.js'].join('/')).then(function () {
                for (var j = 0; j < nodes.length; j++) if (nodes[j].isConnected) M.renderMermaid(nodes[j]);
            });
        } else {
            for (var d = 0; d < nodes.length; d++) M.renderMermaid(nodes[d]);
        }

        for (var t = 0; t < nodes.length; t++) {
            M.wrapTables(nodes[t]);
            M.markFailedImages(nodes[t]);
            M.setupLightbox(nodes[t]);
            M.setupHeadingAnchors(nodes[t]);
        }
    }

    function applyPreviewHtml(payload) {
        if (!editing) return;
        var forceFull = false;
        var html = payload;
        if (payload && typeof payload === 'object') {
            forceFull = !!payload.force;
            html = payload.html;
        }
        var markup = String(html == null ? '' : html);

        // Vditor / IR 自己渲染正文，宿主的回传只用于更新目录 / 状态
        if (vditor || irMode) return;

        if (forceFull) {
            var keepScrollY = window.scrollY || 0;
            hideImageOverlay();
            M.invalidateAnchors();
            root.innerHTML = markup;
            stampRawHashes(root);
            enhanceInsertedNodes(Array.prototype.slice.call(root.children));
            updateSplitFocusBlock();
            if (typeof window.scrollTo === 'function' && window.scrollY !== keepScrollY) {
                scrollSyncing = true;
                window.scrollTo(0, keepScrollY);
                clearTimeout(scrollSyncTimer);
                scrollSyncTimer = setTimeout(function () { scrollSyncing = false; }, 90);
            }
            return;
        }

        var tmp = document.createElement('div');
        tmp.innerHTML = markup;
        var newNodes = Array.prototype.slice.call(tmp.children);
        var newHashes = [];
        for (var i = 0; i < newNodes.length; i++) {
            var hash = computeRawHash(newNodes[i]);
            newNodes[i].setAttribute('data-raw-hash', hash);
            newHashes.push(hash);
        }

        var oldNodes = Array.prototype.slice.call(root.children);

        function syncSourceLine(el, newLine) {
            if (!el) return;
            if (newLine !== null) el.setAttribute('data-source-line', newLine);
            else el.removeAttribute('data-source-line');
            if (el.classList && el.classList.contains('mermaid-wrap')) {
                var inner = el.querySelector('.mermaid');
                if (inner) {
                    if (newLine !== null) inner.setAttribute('data-source-line', newLine);
                    else inner.removeAttribute('data-source-line');
                }
            }
        }

        // 首尾公共前缀 / 后缀匹配：未变化的顶层块保留原 DOM 实例（Mermaid SVG / KaTeX / 折叠态不丢失）
        var prefix = 0;
        while (prefix < oldNodes.length && prefix < newNodes.length) {
            var oldH = oldNodes[prefix].getAttribute('data-raw-hash');
            if (!oldH || oldH !== newHashes[prefix]) break;
            syncSourceLine(oldNodes[prefix], newNodes[prefix].getAttribute('data-source-line'));
            prefix++;
        }

        var oldEnd = oldNodes.length - 1;
        var newEnd = newNodes.length - 1;
        while (oldEnd >= prefix && newEnd >= prefix) {
            var oldTailH = oldNodes[oldEnd].getAttribute('data-raw-hash');
            if (!oldTailH || oldTailH !== newHashes[newEnd]) break;
            syncSourceLine(oldNodes[oldEnd], newNodes[newEnd].getAttribute('data-source-line'));
            oldEnd--;
            newEnd--;
        }

        var changedCount = Math.max(oldEnd - prefix + 1, newEnd - prefix + 1);
        var fallbackFull = newNodes.length > 800 && changedCount > newNodes.length * 0.5;

        M.invalidateAnchors();

        if (fallbackFull) {
            root.innerHTML = markup;
            stampRawHashes(root);
            enhanceInsertedNodes(Array.prototype.slice.call(root.children));
            return;
        }

        // 移除已变化的中间旧节点
        for (var r = prefix; r <= oldEnd; r++) {
            if (oldNodes[r].parentNode === root) root.removeChild(oldNodes[r]);
        }

        // 插入新增/变动的新节点到后缀锚点之前
        var anchorNode = (oldEnd + 1 < oldNodes.length) ? oldNodes[oldEnd + 1] : null;
        var inserted = [];
        for (var ins = prefix; ins <= newEnd; ins++) {
            var node = newNodes[ins];
            root.insertBefore(node, anchorNode);
            inserted.push(node);
        }

        if (inserted.length > 0) enhanceInsertedNodes(inserted);
    }

    // ───────────────────────── P2-3 分屏编辑 / 斜杠菜单与智能续行 ─────────────────────────

    var SLASH_COMMANDS = [
        { id: 'h1', label: '一级标题', keys: 'h1 title heading 标题 一级', insert: '# ' },
        { id: 'h2', label: '二级标题', keys: 'h2 heading 标题 二级', insert: '## ' },
        { id: 'h3', label: '三级标题', keys: 'h3 heading 标题 三级', insert: '### ' },
        { id: 'todo', label: '任务列表', keys: 'todo task check 待办 任务', insert: '- [ ] ' },
        { id: 'table', label: '3×3 表格', keys: 'table tab grid 表格', insert: '| 列 1 | 列 2 | 列 3 |\n| --- | --- | --- |\n| 内容 | 内容 | 内容 |\n| 内容 | 内容 | 内容 |\n' },
        { id: 'table-picker', label: '表格行列选择器…', keys: 'table picker grid 表格 选择', custom: 'tablePicker' },
        { id: 'code', label: '代码块', keys: 'code fence 代码', insert: '```\n\n```\n' },
        { id: 'mermaid', label: 'Mermaid 流程图', keys: 'mermaid flow chart 图表 流程', insert: '```mermaid\nflowchart TD\n    A[开始] --> B[处理] --> C[结束]\n```\n' },
        { id: 'plantuml', label: 'PlantUML 时序图', keys: 'plantuml puml uml 时序', insert: '```plantuml\n@startuml\nAlice -> Bob: Hello\n@enduml\n```\n' },
        { id: 'vega', label: 'Vega-Lite 图表', keys: 'vega chart 图表', insert: '```vega-lite\n{\n  "mark": "bar",\n  "data": { "values": [{ "a": "A", "b": 28 }, { "a": "B", "b": 55 }] },\n  "encoding": { "x": { "field": "a", "type": "nominal" }, "y": { "field": "b", "type": "quantitative" } }\n}\n```\n' },
        { id: 'math', label: 'KaTeX 公式块', keys: 'math katex latex 公式', insert: '$$\nE = mc^2\n$$\n' },
        { id: 'note', label: 'Callout 备注', keys: 'note callout info 备注', insert: '> [!NOTE]\n> ' },
        { id: 'tip', label: 'Callout 提示', keys: 'tip callout 提示', insert: '> [!TIP]\n> ' },
        { id: 'warning', label: 'Callout 注意', keys: 'warning callout 注意', insert: '> [!WARNING]\n> ' },
        { id: 'caution', label: 'Callout 警告', keys: 'caution danger callout 警告', insert: '> [!CAUTION]\n> ' },
        { id: 'hr', label: '分割线', keys: 'hr divider line 分割线', insert: '\n---\n' },
        { id: 'turn-p', label: '转为普通段落', keys: 'turn paragraph 段落 普通', custom: 'cmd:paragraph' },
        { id: 'turn-quote', label: '转为引用块', keys: 'turn quote 引用', custom: 'cmd:quote' },
        { id: 'turn-dup', label: '复制当前行', keys: 'duplicate copy line 复制行', custom: 'cmd:duplicateLine' },
        { id: 'turn-del', label: '删除当前行', keys: 'delete line 删行 删除行', custom: 'cmd:deleteLine' },
        { id: 'date', label: '当前日期时间', keys: 'date time now 日期 时间', dynamic: function () {
            var d = new Date();
            var pad = function (n) { return n < 10 ? '0' + n : String(n); };
            return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
        } },
        { id: 'toc', label: '插入静态目录', keys: 'toc outline 目录', hostAction: 'insertStaticToc' },
        { id: 'image', label: '插入图片…', keys: 'image img pic 图片', hostAction: 'insertImageDialog' }
    ];

    var slashMenuEl = null;
    var slashItems = [];
    var slashIndex = 0;
    var slashStartPos = -1;

    function closeSlashMenu() {
        if (slashMenuEl) slashMenuEl.style.display = 'none';
        slashStartPos = -1;
        slashItems = [];
        slashIndex = 0;
    }

    function ensureSlashMenu() {
        if (slashMenuEl) return slashMenuEl;
        slashMenuEl = document.createElement('div');
        slashMenuEl.id = 'slash-menu';
        slashMenuEl.className = 'slash-menu';
        slashMenuEl.setAttribute('role', 'listbox');
        slashMenuEl.style.display = 'none';
        slashMenuEl.addEventListener('mousedown', function (e) {
            e.preventDefault(); // 保持 textarea 焦点不丢失
            var btn = e.target && e.target.closest ? e.target.closest('.slash-item') : null;
            if (!btn) return;
            var idx = parseInt(btn.getAttribute('data-idx'), 10);
            if (isFinite(idx) && slashItems[idx]) applySlashCommand(slashItems[idx]);
        });
        document.body.appendChild(slashMenuEl);
        return slashMenuEl;
    }

    function renderSlashMenu() {
        var el = ensureSlashMenu();
        if (slashItems.length === 0) {
            el.style.display = 'none';
            return;
        }
        var html = [];
        for (var i = 0; i < slashItems.length; i++) {
            var cmd = slashItems[i];
            var cls = i === slashIndex ? 'slash-item active' : 'slash-item';
            html.push('<button type="button" class="' + cls + '" data-idx="' + i + '">'
                + '<span class="slash-label">' + escapeHtml(cmd.label) + '</span>'
                + '<span class="slash-id">/' + escapeHtml(cmd.id) + '</span>'
                + '</button>');
        }
        el.innerHTML = html.join('');

        // 定位在编辑框左侧上方安全可视区域
        if (sourceBox && typeof sourceBox.getBoundingClientRect === 'function') {
            var rect = sourceBox.getBoundingClientRect();
            var val = sourceBox.value.substring(0, sourceBox.selectionStart || 0);
            var lineCount = val.split('\n').length;
            var estTop = rect.top + Math.min(rect.height - 180, Math.max(24, lineCount * 22 - (sourceBox.scrollTop || 0)));
            el.style.left = Math.max(12, Math.round(rect.left + 20)) + 'px';
            el.style.top = Math.max(12, Math.round(estTop)) + 'px';
        }
        el.style.display = 'block';
    }

    function updateSlashMenuFromCaret() {
        if (!sourceBox || !splitMode) return;
        var pos = sourceBox.selectionStart;
        var end = sourceBox.selectionEnd;
        if (pos === null || pos !== end) { closeSlashMenu(); return; }

        var val = sourceBox.value;
        var lineStart = val.lastIndexOf('\n', Math.max(0, pos - 1)) + 1;
        var beforeCaret = val.substring(lineStart, pos);
        var match = /(?:^|\s)\/([a-zA-Z0-9_\u4e00-\u9fa5-]{0,20})$/.exec(beforeCaret);
        if (!match) { closeSlashMenu(); return; }

        var query = (match[1] || '').toLowerCase();
        slashStartPos = pos - query.length - 1; // 指向 '/' 字符位置
        slashItems = [];
        for (var i = 0; i < SLASH_COMMANDS.length; i++) {
            var cmd = SLASH_COMMANDS[i];
            if (!query || cmd.id.indexOf(query) >= 0 || cmd.label.toLowerCase().indexOf(query) >= 0 || cmd.keys.indexOf(query) >= 0) {
                slashItems.push(cmd);
            }
        }
        slashIndex = 0;
        renderSlashMenu();
    }

    function applySlashCommand(cmd) {
        if (!sourceBox || !cmd) return;
        var pos = sourceBox.selectionStart || 0;
        var start = slashStartPos >= 0 ? slashStartPos : pos;
        closeSlashMenu();

        // 删掉触发的 /keyword
        try { sourceBox.setSelectionRange(start, pos); } catch (e) { }
        var textToInsert = '';
        if (cmd.hostAction) {
            insertAtCursor('', sourceBox);
            post(cmd.hostAction, '1');
            return;
        }
        if (cmd.custom === 'tablePicker') {
            insertAtCursor('', sourceBox);
            openTablePicker();
            return;
        }
        if (cmd.custom && cmd.custom.indexOf('cmd:') === 0) {
            insertAtCursor('', sourceBox);
            execEditCommand(cmd.custom.substring(4));
            return;
        }
        textToInsert = typeof cmd.dynamic === 'function' ? cmd.dynamic() : (cmd.insert || '');
        insertAtCursor(textToInsert, sourceBox);
    }

    function handleSmartEnter(target) {
        var val = target.value;
        var start = target.selectionStart;
        var end = target.selectionEnd;
        if (start === null || start !== end) return false;

        var lineStart = val.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        var lineBefore = val.substring(lineStart, start);

        // 任务列表：- [ ] / - [x]
        var mTask = /^(\s*)([-*+])\s+\[[ xX]\]\s+(.*)$/.exec(lineBefore);
        if (mTask) {
            if (!mTask[3]) {
                target.setSelectionRange(lineStart, start);
                insertAtCursor('', target);
                return true;
            }
            insertAtCursor('\n' + mTask[1] + mTask[2] + ' [ ] ', target);
            return true;
        }

        // 无序列表：- / * / +
        var mUl = /^(\s*)([-*+])\s+(.*)$/.exec(lineBefore);
        if (mUl) {
            if (!mUl[3]) {
                target.setSelectionRange(lineStart, start);
                insertAtCursor('', target);
                return true;
            }
            insertAtCursor('\n' + mUl[1] + mUl[2] + ' ', target);
            return true;
        }

        // 有序列表：1. → 2.
        var mOl = /^(\s*)(\d+)\.\s+(.*)$/.exec(lineBefore);
        if (mOl) {
            if (!mOl[3]) {
                target.setSelectionRange(lineStart, start);
                insertAtCursor('', target);
                return true;
            }
            var nextNum = parseInt(mOl[2], 10) + 1;
            insertAtCursor('\n' + mOl[1] + nextNum + '. ', target);
            return true;
        }

        // 引用块：>
        var mQuote = /^(\s*(?:>\s*)+)(.*)$/.exec(lineBefore);
        if (mQuote) {
            if (!mQuote[2]) {
                target.setSelectionRange(lineStart, start);
                insertAtCursor('', target);
                return true;
            }
            insertAtCursor('\n' + mQuote[1], target);
            return true;
        }

        return false;
    }

    function bindSourceInput(force) {
        if (sourceInputBound || !sourceBox) return;
        if (!splitMode && !force) return;
        sourceInputBound = true;

        sourceBox.addEventListener('input', function () {
            post('sourceChanged', sourceBox.value);
            if (splitMode) updateSlashMenuFromCaret();
        });
        sourceBox.addEventListener('blur', function () {
            setTimeout(closeSlashMenu, 120);
        });
        if (splitMode) {
            sourceBox.addEventListener('scroll', syncScrollFromSource, { passive: true });
        }
        sourceBox.addEventListener('paste', onSourcePaste);
        sourceBox.addEventListener('drop', onSourceDrop);
        sourceBox.addEventListener('dragover', function (e) {
            var files = e.dataTransfer && e.dataTransfer.files;
            if (files && files.length) e.preventDefault();
        });
        sourceBox.addEventListener('keydown', function (e) {
            if (slashMenuEl && slashMenuEl.style.display !== 'none' && slashItems.length > 0) {
                if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    slashIndex = (slashIndex + 1) % slashItems.length;
                    renderSlashMenu();
                    return;
                }
                if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    slashIndex = (slashIndex - 1 + slashItems.length) % slashItems.length;
                    renderSlashMenu();
                    return;
                }
                if (e.key === 'Enter' || e.key === 'Tab') {
                    e.preventDefault();
                    applySlashCommand(slashItems[slashIndex]);
                    return;
                }
                if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    closeSlashMenu();
                    return;
                }
            }
            if (e.key === 'Tab') {
                e.preventDefault();
                handleTextareaTab(sourceBox, e.shiftKey);
            } else if (handleEditorShortcutKeydown(e, sourceBox)) {
                return;
            } else if (handleAutoPairKeydown(sourceBox, e)) {
                return;
            } else if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.isComposing && splitMode) {
                if (handleSmartEnter(sourceBox)) e.preventDefault();
            }
        });
        sourceBox.addEventListener('mouseup', function () {
            setTimeout(function () {
                updateFormatOverlay();
                updateTableToolbarFromSource();
                updateSplitFocusBlock();
                if (typewriterMode) centerSourceCaret();
            }, 0);
        });
        sourceBox.addEventListener('keyup', function () {
            updateFormatOverlay();
            updateTableToolbarFromSource();
            updateSplitFocusBlock();
            if (typewriterMode) centerSourceCaret();
        });
        sourceBox.addEventListener('scroll', function () {
            hideFormatOverlay();
            hideTableToolbar();
        }, { passive: true });

        var grip = document.getElementById('split-grip');
        if (grip) {
            var lastRatio = 0.5;
            grip.addEventListener('mousedown', function (e) {
                e.preventDefault();
                function move(ev) {
                    lastRatio = Math.max(0.2, Math.min(0.8, ev.clientX / Math.max(1, window.innerWidth)));
                    document.body.style.setProperty('--split-ratio', (lastRatio * 100).toFixed(2) + '%');
                }
                function up() {
                    window.removeEventListener('mousemove', move);
                    window.removeEventListener('mouseup', up);
                    // 统一发 0.2~0.8 浮点，和宿主 Settings.SplitRatio 单位一致
                    post('splitRatio', lastRatio.toFixed(4));
                }
                window.addEventListener('mousemove', move);
                window.addEventListener('mouseup', up);
            });
        }
    }

    // ───────────────────────── IR（只有 Vditor 一套） ─────────────────────────
    // Vditor 脚本加载失败时，把隐藏的 source 文本框显示出来并绑定输入监听，确保可编辑可保存。
    function showIrFallback() {
        if (!sourceBox) return;
        sourceBox.classList.remove('ir-source');
        sourceBox.classList.add('ir-fallback-source');
        var tip = document.querySelector('.ir-tip');
        if (tip) tip.textContent = '编辑器加载失败，已显示 Markdown 源码；Ctrl+S 仍然可以保存。';
        document.body.classList.add('ir-failed');
        bindSourceInput(true);
        notifyReady();
    }

    // ───────────────────────── Vditor IR（Typora 式直接编辑） ─────────────────────────
    var vditor = null;
    var vditorReady = false;
    var vditorFallbackTimer = null;
    var lastVditorSource = null;
    var vditorSyncTimer = null;
    var vditorObserver = null;
    var annotationsForVditor = [];

    // 幂等同步：input 回调、失焦、以及保存前 getSource() 统一走这里。
    // 不再在编辑态插入/清除标注 DOM，彻底避免光标跳动和 IME 冲突。
    function syncVditorSource() {
        if (!vditor || !vditorReady || typeof vditor.getValue !== 'function') return;
        var value;
        try { value = vditor.getValue(); } catch (e) { return; }
        if (value === null || value === undefined || value === lastVditorSource) return;
        lastVditorSource = value;
        sourceBox.value = value;
        post('sourceChanged', value);
    }

    // ───────────────────────── Vditor IR 原地预览（图片 / 图表 / 公式） ─────────────────────────
    var editInlinePreviewEnabled = true;
    var inlinePreviewEl = null;
    var inlinePreviewBody = null;
    var inlinePreviewTitle = null;
    var inlinePreviewActions = null;
    var inlinePreviewMermaidTimer = null;
    var inlinePreviewSeq = 0;

    function setInlinePreviewEnabled(on) {
        editInlinePreviewEnabled = !(on === false || on === 0 || on === '0' || on === 'false');
        if (!editInlinePreviewEnabled) hideInlinePreview();
    }

    function hideInlinePreview() {
        clearTimeout(inlinePreviewMermaidTimer);
        if (inlinePreviewEl) inlinePreviewEl.classList.remove('on');
    }

    function ensureInlinePreview() {
        if (inlinePreviewEl) return inlinePreviewEl;
        inlinePreviewEl = document.createElement('div');
        inlinePreviewEl.id = 'ir-inline-preview';
        inlinePreviewEl.setAttribute('role', 'region');
        inlinePreviewEl.setAttribute('aria-label', '原地预览');

        var head = document.createElement('div');
        head.className = 'ir-ip-head';
        inlinePreviewTitle = document.createElement('span');
        inlinePreviewActions = document.createElement('div');
        inlinePreviewActions.className = 'ir-ip-actions';
        head.appendChild(inlinePreviewTitle);
        head.appendChild(inlinePreviewActions);

        inlinePreviewBody = document.createElement('div');
        inlinePreviewEl.appendChild(head);
        inlinePreviewEl.appendChild(inlinePreviewBody);
        inlinePreviewEl.addEventListener('mousedown', function (e) { e.stopPropagation(); });
        document.body.appendChild(inlinePreviewEl);
        return inlinePreviewEl;
    }

    function positionInlinePreview(anchorEl) {
        var el = ensureInlinePreview();
        el.classList.add('on');
        var rect = anchorEl && anchorEl.getBoundingClientRect ? anchorEl.getBoundingClientRect() : { left: 24, bottom: 80, top: 40 };
        var top = rect.bottom + 8;
        if (top + 240 > window.innerHeight && rect.top > 240) top = Math.max(12, rect.top - 220);
        var left = Math.max(12, Math.min(rect.left, window.innerWidth - 520));
        el.style.top = Math.round(top) + 'px';
        el.style.left = Math.round(left) + 'px';
    }

    function resolveIrImageUrl(rawSrc) {
        var s = String(rawSrc || '').trim();
        if (s.charAt(0) === '<' && s.charAt(s.length - 1) === '>') s = s.slice(1, -1).trim();
        if (!s || /^(?:https?:|data:|file:)/i.test(s)) return s;
        var origin = (document.body && document.body.getAttribute('data-doc-origin') || '').replace(/\/+$/, '');
        if (!origin) return s;
        return origin + '/' + s.replace(/^\.\//, '').replace(/\\/g, '/');
    }

    function fixIrAngleBracketImages() {
        var holder = document.querySelector('#vditor .vditor-reset');
        if (!holder) return;
        var imgs = holder.querySelectorAll('img[src]');
        for (var i = 0; i < imgs.length; i++) {
            var src = imgs[i].getAttribute('src') || '';
            if (src.indexOf('%3C') >= 0 || src.indexOf('%3E') >= 0 || (src.charAt(0) === '<' && src.charAt(src.length - 1) === '>')) {
                var clean = decodeURIComponent(src).replace(/^<|>$/g, '');
                imgs[i].setAttribute('src', resolveIrImageUrl(clean));
            }
        }
    }

    function renderInlineImagePreview(anchorEl, imgSrc, altText) {
        var url = resolveIrImageUrl(imgSrc);
        if (!url) { hideInlinePreview(); return; }
        ensureInlinePreview();
        inlinePreviewTitle.textContent = '图片预览' + (altText ? ' · ' + altText : '');
        inlinePreviewActions.innerHTML = '';
        inlinePreviewBody.innerHTML = '';

        var img = document.createElement('img');
        img.src = url;
        img.alt = altText || '';
        img.addEventListener('load', function () {
            if (inlinePreviewTitle && img.naturalWidth > 0) {
                inlinePreviewTitle.textContent = '图片预览 · ' + img.naturalWidth + '×' + img.naturalHeight + (altText ? ' · ' + altText : '');
            }
        });
        img.addEventListener('error', function () {
            inlinePreviewBody.innerHTML = '<div class="ir-ip-err">图片暂无法加载：' + escapeHtml(imgSrc) + '</div>';
        });
        img.addEventListener('click', function () {
            var lb = M.getLightboxApi ? M.getLightboxApi() : null;
            if (lb && lb.openImage) lb.openImage(img);
        });
        inlinePreviewBody.appendChild(img);
        positionInlinePreview(anchorEl);
    }

    function renderInlineMathPreview(anchorEl, tex, displayMode) {
        var trimmed = String(tex || '').trim();
        if (!trimmed) { hideInlinePreview(); return; }
        ensureInlinePreview();
        inlinePreviewTitle.textContent = displayMode ? '公式块预览 (KaTeX)' : '行内公式预览 (KaTeX)';
        inlinePreviewActions.innerHTML = '';
        inlinePreviewBody.innerHTML = '<div class="ir-ip-math"></div>';
        var host = inlinePreviewBody.querySelector('.ir-ip-math');
        positionInlinePreview(anchorEl);

        var seq = ++inlinePreviewSeq;
        function draw() {
            if (seq !== inlinePreviewSeq || !host.isConnected) return;
            if (!window.katex) {
                host.innerHTML = '<div class="ir-ip-err">KaTeX 未就绪</div>';
                return;
            }
            try {
                window.katex.render(trimmed, host, { displayMode: !!displayMode, throwOnError: false, trust: false });
            } catch (e) {
                host.innerHTML = '<div class="ir-ip-err">公式语法不完整</div>';
            }
        }
        if (window.katex) draw();
        else {
            loadVendorCss(['vditor', 'dist', 'js', 'katex', 'katex.min.css'].join('/'));
            loadVendorScript(['vditor', 'dist', 'js', 'katex', 'katex' + '.min.js'].join('/')).then(draw);
        }
    }

    function renderInlineMermaidPreview(anchorEl, src) {
        var code = String(src || '').trim();
        if (!code) { hideInlinePreview(); return; }
        ensureInlinePreview();
        inlinePreviewTitle.textContent = 'Mermaid 图表原地预览';
        inlinePreviewActions.innerHTML = '';
        var focusBtn = document.createElement('button');
        focusBtn.type = 'button';
        focusBtn.className = 'ir-ip-btn';
        focusBtn.textContent = '专注查看';
        focusBtn.addEventListener('click', function () {
            var svg = inlinePreviewBody ? inlinePreviewBody.querySelector('svg') : null;
            var lb = M.getLightboxApi ? M.getLightboxApi() : null;
            if (svg && lb && lb.openSvg) lb.openSvg(svg, null);
        });
        inlinePreviewActions.appendChild(focusBtn);
        inlinePreviewBody.innerHTML = '<div class="ir-ip-err">正在渲染图表…</div>';
        positionInlinePreview(anchorEl);

        clearTimeout(inlinePreviewMermaidTimer);
        var seq = ++inlinePreviewSeq;
        inlinePreviewMermaidTimer = setTimeout(function () {
            if (seq !== inlinePreviewSeq) return;
            if (M.isMindmapSource && M.isMindmapSource(code) && M.buildMultiColumnMindmapSvg) {
                var mmSvg = M.buildMultiColumnMindmapSvg(code, 540, M.mermaidTheme ? M.mermaidTheme() : {});
                if (mmSvg && inlinePreviewBody) {
                    inlinePreviewBody.innerHTML = '';
                    inlinePreviewBody.appendChild(mmSvg);
                    mmSvg.addEventListener('click', function () {
                        var lb = M.getLightboxApi ? M.getLightboxApi() : null;
                        if (lb && lb.openSvg) lb.openSvg(mmSvg, null);
                    });
                    return;
                }
            }
            function draw() {
                if (seq !== inlinePreviewSeq || !inlinePreviewBody) return;
                if (!window.mermaid) {
                    inlinePreviewBody.innerHTML = '<div class="ir-ip-err">Mermaid 库未就绪</div>';
                    return;
                }
                var holder = document.createElement('div');
                holder.className = 'mermaid';
                holder.textContent = code;
                inlinePreviewBody.innerHTML = '';
                inlinePreviewBody.appendChild(holder);
                try {
                    window.mermaid.initialize({
                        startOnLoad: false,
                        securityLevel: 'strict',
                        theme: 'base',
                        darkMode: M.isDark(),
                        useMaxWidth: false,
                        themeVariables: M.mermaidTheme ? M.mermaidTheme() : {}
                    });
                    Promise.resolve(window.mermaid.run({ nodes: [holder], suppressErrors: true })).then(function () {
                        var svg = holder.querySelector('svg');
                        if (svg) {
                            svg.addEventListener('click', function () {
                                var lb = M.getLightboxApi ? M.getLightboxApi() : null;
                                if (lb && lb.openSvg) lb.openSvg(svg, null);
                            });
                        }
                    }).catch(function () {
                        inlinePreviewBody.innerHTML = '<div class="ir-ip-err">图表语法待完善…</div>';
                    });
                } catch (e) {
                    inlinePreviewBody.innerHTML = '<div class="ir-ip-err">图表语法待完善…</div>';
                }
            }
            if (window.mermaid) draw();
            else loadVendorScript(['mermaid', 'mermaid' + '.min.js'].join('/')).then(draw);
        }, 350);
    }

    function updateIrInlinePreview() {
        if (!irMode || !editInlinePreviewEnabled || !window.getSelection) {
            hideInlinePreview();
            return;
        }
        fixIrAngleBracketImages();
        var sel = window.getSelection();
        if (!sel || sel.rangeCount === 0) { hideInlinePreview(); return; }
        var node = sel.anchorNode;
        var el = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
        if (!el || !el.closest) { hideInlinePreview(); return; }

        // 1. Vditor 展开的 IR 行内/块级节点
        var expanded = el.closest('.vditor-ir__node--expand, [data-type="math-block"], [data-type="math-inline"], [data-type="code-block"]');
        if (expanded) {
            var dtype = (expanded.getAttribute('data-type') || '').toLowerCase();
            var raw = expanded.textContent || '';
            if (dtype === 'math-block' || dtype === 'math-inline') {
                var cleanTex = raw.replace(/^\s*\$\$?|\$\$?\s*$/g, '').trim();
                renderInlineMathPreview(expanded, cleanTex, dtype === 'math-block');
                return;
            }
            if (dtype === 'code-block') {
                var langCode = expanded.querySelector('code.language-mermaid, code.lang-mermaid');
                if (langCode) {
                    renderInlineMermaidPreview(expanded, langCode.textContent || '');
                    return;
                }
                if (/^\s*```mermaid\b/i.test(raw)) {
                    var body = raw.replace(/^\s*```mermaid[^\n]*\n?/i, '').replace(/\n?\s*```\s*$/, '');
                    renderInlineMermaidPreview(expanded, body);
                    return;
                }
            }
            // 图片语法 ![alt](src) 或 ![alt](<src>)
            var imgMatch = /!\[([^\]]*)\]\(\s*(?:<([^>\r\n]+)>|([^)\s\r\n]+))(?:\s+"[^"]*")?\s*\)/.exec(raw);
            if (imgMatch) {
                renderInlineImagePreview(expanded, imgMatch[2] || imgMatch[3], imgMatch[1] || '');
                return;
            }
            var htmlImg = expanded.querySelector('img[src]');
            if (htmlImg) {
                renderInlineImagePreview(expanded, htmlImg.getAttribute('src'), htmlImg.getAttribute('alt') || '');
                return;
            }
        }

        // 2. 光标所在普通段落里的 $$...$$ 或 ![...](...)
        var block = el.closest('p, pre, div');
        if (block && block.closest && block.closest('#vditor .vditor-reset')) {
            var bText = block.textContent || '';
            var bImg = /!\[([^\]]*)\]\(\s*(?:<([^>\r\n]+)>|([^)\s\r\n]+))/.exec(bText);
            if (bImg) {
                renderInlineImagePreview(block, bImg[2] || bImg[3], bImg[1] || '');
                return;
            }
            var bMath = /\$\$([\s\S]+?)\$\$/.exec(bText);
            if (bMath) {
                renderInlineMathPreview(block, bMath[1], true);
                return;
            }
            var bMermaid = /^\s*```mermaid[^\n]*\n([\s\S]+?)(?:\n```|$)/i.exec(bText);
            if (bMermaid) {
                renderInlineMermaidPreview(block, bMermaid[1]);
                return;
            }
        }

        hideInlinePreview();
    }

    function bindVditorSourceObserver() {
        var holder = document.getElementById('vditor');
        if (!holder) return;
        // 仅监听真正编辑（characterData / 键盘 / 剪切 / 粘贴 / 失焦），不再因纯点击展开节点全量序列化大文档
        holder.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') hideInlinePreview();
            handleEditorShortcutKeydown(e, null);
        }, true);
        holder.addEventListener('keyup', function () {
            scheduleVditorSync();
            updateFormatOverlay();
            updateIrFocusBlock();
            updateIrInlinePreview();
            if (typewriterMode) centerIrCaret();
        }, true);
        holder.addEventListener('mouseup', function () {
            setTimeout(function () {
                updateFormatOverlay();
                updateIrFocusBlock();
                updateIrInlinePreview();
                if (typewriterMode) centerIrCaret();
            }, 0);
        }, true);
        holder.addEventListener('cut', scheduleVditorSync, true);
        holder.addEventListener('paste', scheduleVditorSync, true);
        holder.addEventListener('blur', function () {
            syncVditorSource();
            setTimeout(hideFormatOverlay, 120);
            setTimeout(hideInlinePreview, 200);
        }, true);
        if (typeof MutationObserver !== 'undefined') {
            vditorObserver = new MutationObserver(function (mutations) {
                for (var i = 0; i < mutations.length; i++) {
                    if (mutations[i].type === 'characterData') {
                        scheduleVditorSync();
                        return;
                    }
                }
            });
            vditorObserver.observe(holder, { characterData: true, subtree: true });
        }
    }

    function scheduleVditorSync() {
        clearTimeout(vditorSyncTimer);
        vditorSyncTimer = setTimeout(syncVditorSource, 120);
    }

    // Vditor 异步渲染完正文后刷新目录锚点缓存（不再往 contenteditable 注入表格排序或 mark 标注，防止误改源码/打断输入）。
    function enhanceVditorBody() {
        if (!vditor || !vditorReady) return;
        M.invalidateAnchors();
    }

    function initVditor() {
        if (!irMode || typeof window.Vditor === 'undefined') return false;
        var holder = document.getElementById('vditor');
        if (!holder) return false;
        var base = vendorBaseUrl();
        if (!base) return false;
        // Vditor 4 的 cdn 指包根目录，它自己会按 dist/js/... 拼出 lute 与图表脚本路径
        var cdn = base + '/vditor';
        // 关键：把文档所在虚拟域（https://mdN.local/）传给 linkBase，相对路径图片与粘贴图片才能正确加载并通过 CSP
        var docOrigin = (document.body.getAttribute('data-doc-origin') || '').trim();
        var dark = M.isDark();

        try {
            var mdPreviewOpts = { sanitize: true };
            if (docOrigin) mdPreviewOpts.linkBase = docOrigin;

            vditor = new window.Vditor(holder, {
                mode: 'ir',
                cdn: cdn,
                value: sourceBox.value,
                theme: dark ? 'dark' : 'classic',
                lang: 'zh_CN',
                cache: { enable: false },
                toolbarConfig: { hide: true },
                preview: {
                    theme: { current: dark ? 'dark' : 'light' },
                    math: { engine: 'KaTeX' },
                    hljs: { enable: true, style: dark ? 'github-dark' : 'github' },
                    markdown: mdPreviewOpts
                },
                image: { isPreview: true },
                upload: {
                    handler: function (files) {
                        for (var i = 0; i < files.length; i++) sendImageFile(files[i]);
                    }
                },
                input: syncVditorSource,
                after: function () {
                    vditorReady = true;
                    clearTimeout(vditorFallbackTimer);
                    try { lastVditorSource = vditor.getValue(); } catch (e) { lastVditorSource = sourceBox.value; }
                    bindVditorSourceObserver();
                    enhanceVditorBody();
                    notifyReady();
                }
            });
            // Vditor 的 Lute 是异步加载的；如果 8 秒还没就绪，不再让用户面对空白页。
            vditorFallbackTimer = setTimeout(function () {
                if (!vditorReady) showIrFallback();
            }, 8000);
        } catch (e) {
            vditor = null;
            return false;
        }
        return true;
    }

    function applyVditorTheme() {
        if (!vditor || !vditorReady) return;
        var dark = M.isDark();
        try {
            if (typeof vditor.setTheme === 'function') {
                // 必须同时传第 2、3 参数，否则 Vditor 的 #vditorHljsStyle 代码高亮配色停在初始明暗态
                vditor.setTheme(dark ? 'dark' : 'classic', dark ? 'dark' : 'light', dark ? 'github-dark' : 'github');
            } else if (vditor.vditor && vditor.vditor.element) {
                vditor.vditor.element.classList.toggle('vditor--dark', dark);
            }
        } catch (e) { }
    }

    function initIr() {
        if (!irMode) return;
        if (!initVditor()) showIrFallback();
    }

    // ───────────────────────── 1.3 通用 Markdown 编辑快捷键与命令引擎 ─────────────────────────

    var typewriterMode = false;
    var formatBarEl = null;
    var tablePickerEl = null;
    var tableToolbarEl = null;
    var imgOverlayEl = null;
    var activeEditImage = null;

    function getCurrentLineBounds(val, pos) {
        var start = val.lastIndexOf('\n', Math.max(0, pos - 1)) + 1;
        var end = val.indexOf('\n', pos);
        if (end < 0) end = val.length;
        return { start: start, end: end };
    }

    function wrapSelection(target, left, right, placeholder) {
        if (target) {
            var val = target.value;
            var start = target.selectionStart || 0;
            var end = target.selectionEnd || 0;
            var sel = val.substring(start, end);
            if (sel && sel.length >= left.length + right.length &&
                sel.substring(0, left.length) === left &&
                sel.substring(sel.length - right.length) === right) {
                var unwrapped = sel.substring(left.length, sel.length - right.length);
                insertAtCursor(unwrapped, target);
                try { target.setSelectionRange(start, start + unwrapped.length); } catch (e) { }
                return;
            }
            var body = sel || placeholder || '';
            var wrapped = left + body + right;
            insertAtCursor(wrapped, target);
            try {
                target.setSelectionRange(start + left.length, start + left.length + body.length);
            } catch (e) { }
            return;
        }
        if (vditor && vditorReady) {
            var vSel = '';
            try { vSel = typeof vditor.getSelection === 'function' ? (vditor.getSelection() || '') : ''; } catch (e) { }
            if (vSel && vSel.length >= left.length + right.length &&
                vSel.substring(0, left.length) === left &&
                vSel.substring(vSel.length - right.length) === right) {
                insertAtCursor(vSel.substring(left.length, vSel.length - right.length), null);
            } else {
                insertAtCursor(left + (vSel || placeholder || '') + right, null);
            }
        }
    }

    function clearInlineFormat(text) {
        return String(text || '')
            .replace(/\*\*\*([\s\S]+?)\*\*\*/g, '$1')
            .replace(/\*\*([\s\S]+?)\*\*/g, '$1')
            .replace(/__([\s\S]+?)__/g, '$1')
            .replace(/\*([^*\n]+)\*/g, '$1')
            .replace(/~~([\s\S]+?)~~/g, '$1')
            .replace(/==([\s\S]+?)==/g, '$1')
            .replace(/`([^`\n]+)`/g, '$1');
    }

    function setLinePrefix(target, prefix, stripHeadingFirst) {
        if (!target) {
            insertAtCursor(prefix, null);
            return;
        }
        var val = target.value;
        var start = target.selectionStart || 0;
        var end = target.selectionEnd || 0;
        var ls = val.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
        var le = val.indexOf('\n', end);
        if (le < 0) le = val.length;
        var lines = val.substring(ls, le).split('\n');
        var next = [];
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i];
            if (stripHeadingFirst) {
                line = line.replace(/^\s{0,3}#{1,6}\s+/, '');
                next.push(prefix ? prefix + line : line);
            } else if (prefix && line.indexOf(prefix) === 0) {
                next.push(line.substring(prefix.length));
            } else {
                next.push(prefix + line);
            }
        }
        var out = next.join('\n');
        target.setSelectionRange(ls, le);
        insertAtCursor(out, target);
        try { target.setSelectionRange(ls, ls + out.length); } catch (e) { }
    }

    function moveOrCopyLines(target, dir, duplicate) {
        if (!target) return;
        var val = target.value;
        var start = target.selectionStart || 0;
        var end = target.selectionEnd || 0;
        var allLines = val.split('\n');
        var startLine = val.substring(0, start).split('\n').length - 1;
        var endLine = val.substring(0, end).split('\n').length - 1;

        if (duplicate) {
            var slice = allLines.slice(startLine, endLine + 1);
            allLines.splice(endLine + 1, 0, slice.join('\n'));
            setSourceText(allLines.join('\n'));
            var insertedLen = slice.join('\n').length + 1;
            try { target.setSelectionRange(start + insertedLen, end + insertedLen); } catch (e) { }
            return;
        }
        if (dir < 0 && startLine > 0) {
            var above = allLines[startLine - 1];
            allLines.splice(startLine - 1, 1);
            allLines.splice(endLine, 0, above);
            setSourceText(allLines.join('\n'));
            var deltaUp = above.length + 1;
            try { target.setSelectionRange(Math.max(0, start - deltaUp), Math.max(0, end - deltaUp)); } catch (e) { }
        } else if (dir > 0 && endLine < allLines.length - 1) {
            var below = allLines[endLine + 1];
            allLines.splice(endLine + 1, 1);
            allLines.splice(startLine, 0, below);
            setSourceText(allLines.join('\n'));
            var deltaDown = below.length + 1;
            try { target.setSelectionRange(start + deltaDown, end + deltaDown); } catch (e) { }
        }
    }

    function deleteCurrentLine(target) {
        if (!target) return;
        var val = target.value;
        var pos = target.selectionStart || 0;
        var b = getCurrentLineBounds(val, pos);
        var delStart = b.start;
        var delEnd = b.end < val.length ? b.end + 1 : b.end;
        if (delEnd === val.length && delStart > 0) delStart--;
        target.setSelectionRange(delStart, delEnd);
        insertAtCursor('', target);
    }

    function toggleTaskLine(target) {
        if (!target) { insertAtCursor('- [ ] ', null); return; }
        var val = target.value;
        var pos = target.selectionStart || 0;
        var b = getCurrentLineBounds(val, pos);
        var line = val.substring(b.start, b.end);
        var next;
        if (/^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[) (\]\s*.*)/.test(line)) {
            next = line.replace(/^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[) (\]\s*.*)/, '$1x$2');
        } else if (/^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)[xX](\]\s*.*)/.test(line)) {
            next = line.replace(/^(\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[)[xX](\]\s*.*)/, '$1 $2');
        } else {
            next = '- [ ] ' + line;
        }
        target.setSelectionRange(b.start, b.end);
        insertAtCursor(next, target);
    }

    function execEditCommand(cmd, arg) {
        var target = (splitMode || !vditor) ? sourceBox : null;
        if (cmd === 'bold') wrapSelection(target, '**', '**', '加粗文本');
        else if (cmd === 'italic') wrapSelection(target, '*', '*', '斜体文本');
        else if (cmd === 'strike') wrapSelection(target, '~~', '~~', '删除线文本');
        else if (cmd === 'inlineCode') wrapSelection(target, '`', '`', 'code');
        else if (cmd === 'highlight') wrapSelection(target, '==', '==', '高亮文本');
        else if (cmd === 'link') wrapSelection(target, '[', '](https://example.com)', '链接文本');
        else if (cmd === 'image') post('shortcut', 'insertImageDialog');
        else if (cmd === 'clearFormat') {
            if (target) {
                var s = target.selectionStart || 0;
                var e = target.selectionEnd || 0;
                if (e > s) {
                    var cleaned = clearInlineFormat(target.value.substring(s, e));
                    insertAtCursor(cleaned, target);
                    try { target.setSelectionRange(s, s + cleaned.length); } catch (err) { }
                }
            } else if (vditor && typeof vditor.getSelection === 'function') {
                var vSel = vditor.getSelection() || '';
                if (vSel) insertAtCursor(clearInlineFormat(vSel), null);
            }
        }
        else if (cmd === 'heading') {
            var lv = Math.max(1, Math.min(6, parseInt(arg, 10) || 1));
            setLinePrefix(target, new Array(lv + 1).join('#') + ' ', true);
        }
        else if (cmd === 'paragraph') setLinePrefix(target, '', true);
        else if (cmd === 'quote') setLinePrefix(target, '> ', false);
        else if (cmd === 'ul') setLinePrefix(target, '- ', false);
        else if (cmd === 'ol') setLinePrefix(target, '1. ', false);
        else if (cmd === 'task') setLinePrefix(target, '- [ ] ', false);
        else if (cmd === 'toggleTask') toggleTaskLine(target);
        else if (cmd === 'codeBlock') insertAtCursor('\n```\n\n```\n', target);
        else if (cmd === 'table') openTablePicker();
        else if (cmd === 'math') insertAtCursor('\n$$\nE = mc^2\n$$\n', target);
        else if (cmd === 'hr') insertAtCursor('\n---\n', target);
        else if (cmd === 'moveUp') moveOrCopyLines(target, -1, false);
        else if (cmd === 'moveDown') moveOrCopyLines(target, 1, false);
        else if (cmd === 'duplicateLine') moveOrCopyLines(target, 0, true);
        else if (cmd === 'deleteLine') deleteCurrentLine(target);
        else if (cmd === 'insertParagraphAfter' && target) {
            var b = getCurrentLineBounds(target.value, target.selectionEnd || 0);
            target.setSelectionRange(b.end, b.end);
            insertAtCursor('\n\n', target);
        }
        hideFormatOverlay();
    }

    function isCtrlKLinkEnabled() {
        return !document.body || document.body.getAttribute('data-edit-ctrlk-link') !== '0';
    }

    function handleEditorShortcutKeydown(e, target) {
        if (!editing || e.isComposing) return false;
        var ctrl = e.ctrlKey || e.metaKey;
        var shift = e.shiftKey;
        var alt = e.altKey;
        var key = e.key || '';
        var lower = key.toLowerCase();

        // Alt+↑ / Alt+↓ / Alt+Shift+↓
        if (alt && !ctrl && !shift && key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); execEditCommand('moveUp'); return true; }
        if (alt && !ctrl && !shift && key === 'ArrowDown') { e.preventDefault(); e.stopPropagation(); execEditCommand('moveDown'); return true; }
        if (alt && !ctrl && shift && key === 'ArrowDown') { e.preventDefault(); e.stopPropagation(); execEditCommand('duplicateLine'); return true; }
        if (alt && !ctrl && shift && key === '5') { e.preventDefault(); e.stopPropagation(); execEditCommand('strike'); return true; }

        // Ctrl+Alt+0 / X / T / M
        if (ctrl && alt && !shift) {
            if (lower === '0') { e.preventDefault(); e.stopPropagation(); execEditCommand('paragraph'); return true; }
            if (lower === 'x') { e.preventDefault(); e.stopPropagation(); execEditCommand('task'); return true; }
            if (lower === 't') { e.preventDefault(); e.stopPropagation(); execEditCommand('table'); return true; }
            if (lower === 'm') { e.preventDefault(); e.stopPropagation(); execEditCommand('math'); return true; }
            return false;
        }

        // Ctrl+Shift+...
        if (ctrl && shift && !alt) {
            if (lower === 'x') { e.preventDefault(); e.stopPropagation(); execEditCommand('strike'); return true; }
            if (lower === 'h') { e.preventDefault(); e.stopPropagation(); execEditCommand('highlight'); return true; }
            if (lower === 'i') { e.preventDefault(); e.stopPropagation(); execEditCommand('image'); return true; }
            if (lower === 'q') { e.preventDefault(); e.stopPropagation(); execEditCommand('quote'); return true; }
            if (lower === 'u') { e.preventDefault(); e.stopPropagation(); execEditCommand('ul'); return true; }
            if (lower === 'o') { e.preventDefault(); e.stopPropagation(); execEditCommand('ol'); return true; }
            if (lower === 'k') { e.preventDefault(); e.stopPropagation(); execEditCommand('codeBlock'); return true; }
            if (key === '-' || key === '_') { e.preventDefault(); e.stopPropagation(); execEditCommand('hr'); return true; }
            if (key === 'Backspace') { e.preventDefault(); e.stopPropagation(); execEditCommand('deleteLine'); return true; }
            return false;
        }

        // Ctrl+...
        if (ctrl && !shift && !alt) {
            if (lower === 'b') { e.preventDefault(); e.stopPropagation(); execEditCommand('bold'); return true; }
            if (lower === 'i') { e.preventDefault(); e.stopPropagation(); execEditCommand('italic'); return true; }
            if (key === '`') { e.preventDefault(); e.stopPropagation(); execEditCommand('inlineCode'); return true; }
            if (key === '\\') { e.preventDefault(); e.stopPropagation(); execEditCommand('clearFormat'); return true; }
            if (lower === 'k' && isCtrlKLinkEnabled()) { e.preventDefault(); e.stopPropagation(); execEditCommand('link'); return true; }
            if (key === 'Enter') { e.preventDefault(); e.stopPropagation(); execEditCommand('toggleTask'); return true; }
            if (key >= '1' && key <= '6') { e.preventDefault(); e.stopPropagation(); execEditCommand('heading', key); return true; }
        }
        return false;
    }

    // ───────────────────────── 1.8 括号 / 引号上下文自动配对 ─────────────────────────

    var AUTO_PAIRS = {
        '(': ')', '[': ']', '{': '}', '"': '"', "'": "'", '`': '`',
        '（': '）', '【': '】', '《': '》', '“': '”'
    };
    var AUTO_CLOSES = { ')': '(', ']': '[', '}': '{', '"': '"', "'": "'", '`': '`', '）': '（', '】': '【', '》': '《', '”': '“' };

    function isInsideFenceOrMath(val, pos) {
        var before = val.substring(0, pos);
        var lines = before.split('\n');
        var inFence = false;
        var fenceChar = '';
        var fenceLen = 0;
        var mathCount = 0;
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i];
            var fm = /^\s{0,3}(`{3,}|~{3,})(.*)$/.exec(line);
            if (fm) {
                if (!inFence) {
                    if (fm[1][0] !== '`' || fm[2].indexOf('`') < 0) {
                        inFence = true; fenceChar = fm[1][0]; fenceLen = fm[1].length;
                    }
                } else if (fm[1][0] === fenceChar && fm[1].length >= fenceLen && /^\s*$/.test(fm[2])) {
                    inFence = false;
                }
            }
            if (!inFence && /^\s*\$\$\s*$/.test(line)) mathCount++;
        }
        if (inFence || (mathCount % 2 === 1)) return true;
        return false;
    }

    function isInsideInlineCode(val, pos) {
        var lineStart = val.lastIndexOf('\n', Math.max(0, pos - 1)) + 1;
        var beforeCaret = val.substring(lineStart, pos);
        var ticks = 0;
        for (var i = 0; i < beforeCaret.length; i++) {
            if (beforeCaret[i] === '`' && (i === 0 || beforeCaret[i - 1] !== '\\')) ticks++;
        }
        return (ticks % 2) === 1;
    }

    function handleAutoPairKeydown(target, e) {
        if (!target || e.isComposing || e.ctrlKey || e.altKey || e.metaKey) return false;
        var val = target.value;
        var start = target.selectionStart;
        var end = target.selectionEnd;
        if (start === null || end === null) return false;

        if (e.key === 'Backspace' && start === end && start > 0 && end < val.length) {
            var prev = val[start - 1];
            var next = val[end];
            if (AUTO_PAIRS[prev] === next) {
                e.preventDefault();
                target.setSelectionRange(start - 1, end + 1);
                insertAtCursor('', target);
                return true;
            }
            return false;
        }

        var ch = e.key;
        if (!ch || ch.length !== 1) return false;
        if (start > 0 && val[start - 1] === '\\') return false;

        // 已有选区时直接用成对符号包裹
        if (end > start && AUTO_PAIRS[ch]) {
            e.preventDefault();
            var sel = val.substring(start, end);
            insertAtCursor(ch + sel + AUTO_PAIRS[ch], target);
            try { target.setSelectionRange(start + 1, start + 1 + sel.length); } catch (err) { }
            return true;
        }

        // 光标右侧已是同一闭合符则直接跳过
        if (start === end && AUTO_CLOSES[ch] && val[end] === ch) {
            e.preventDefault();
            try { target.setSelectionRange(end + 1, end + 1); } catch (err) { }
            return true;
        }

        if (!AUTO_PAIRS[ch]) return false;
        if (isInsideFenceOrMath(val, start)) return false;
        if (ch !== '`' && isInsideInlineCode(val, start)) return false;

        e.preventDefault();
        insertAtCursor(ch + AUTO_PAIRS[ch], target);
        try { target.setSelectionRange(start + 1, start + 1); } catch (err) { }
        return true;
    }

    // ───────────────────────── 1.4 编辑态选区格式浮层 ─────────────────────────

    function hideFormatOverlay() {
        if (formatBarEl) formatBarEl.classList.remove('on');
    }

    function ensureFormatOverlay() {
        if (formatBarEl) return formatBarEl;
        formatBarEl = document.createElement('div');
        formatBarEl.className = 'edit-format-bar';
        formatBarEl.setAttribute('role', 'toolbar');
        formatBarEl.setAttribute('aria-label', '编辑格式');
        formatBarEl.innerHTML =
            '<button type="button" data-ecmd="bold" title="加粗 (Ctrl+B)"><b>B</b></button>' +
            '<button type="button" data-ecmd="italic" title="斜体 (Ctrl+I)"><i>I</i></button>' +
            '<button type="button" data-ecmd="strike" title="删除线 (Alt+Shift+5)"><s>S</s></button>' +
            '<button type="button" data-ecmd="inlineCode" title="行内代码 (Ctrl+`)">&lt;/&gt;</button>' +
            '<button type="button" data-ecmd="highlight" title="高亮 (Ctrl+Shift+H)">高亮</button>' +
            '<button type="button" data-ecmd="link" title="链接 (Ctrl+K)">链接</button>' +
            '<button type="button" data-ecmd="clearFormat" title="清除格式 (Ctrl+\\)">清格式</button>';
        formatBarEl.addEventListener('mousedown', function (e) { e.preventDefault(); });
        formatBarEl.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('button[data-ecmd]') : null;
            if (!btn) return;
            execEditCommand(btn.getAttribute('data-ecmd'));
        });
        document.body.appendChild(formatBarEl);
        return formatBarEl;
    }

    function updateFormatOverlay() {
        if (!editing) { hideFormatOverlay(); return; }
        var show = false;
        var top = 16;
        var left = 24;

        if (splitMode && sourceBox && document.activeElement === sourceBox) {
            var s = sourceBox.selectionStart || 0;
            var e = sourceBox.selectionEnd || 0;
            if (e > s && sourceBox.value.substring(s, e).trim().length > 0) {
                var rect = sourceBox.getBoundingClientRect();
                var beforeLines = sourceBox.value.substring(0, s).split('\n').length;
                top = rect.top + Math.max(8, Math.min(rect.height - 48, beforeLines * 22 - (sourceBox.scrollTop || 0) - 38));
                left = rect.left + 20;
                show = true;
            }
        } else if (irMode && window.getSelection) {
            var sel = window.getSelection();
            if (sel && !sel.isCollapsed && sel.rangeCount > 0 && String(sel.toString() || '').trim().length > 0) {
                var range = sel.getRangeAt(0);
                var r = range.getBoundingClientRect ? range.getBoundingClientRect() : null;
                if (r && (r.width > 0 || r.height > 0)) {
                    top = r.top - 40;
                    if (top < 8) top = r.bottom + 8;
                    left = r.left + r.width / 2 - 140;
                    show = true;
                }
            }
        }

        if (!show) { hideFormatOverlay(); return; }
        var bar = ensureFormatOverlay();
        bar.classList.add('on');
        top = Math.max(8, Math.min(top, window.innerHeight - 44));
        left = Math.max(8, Math.min(left, window.innerWidth - 320));
        bar.style.top = Math.round(top) + 'px';
        bar.style.left = Math.round(left) + 'px';
    }

    // ───────────────────────── 1.6 表格结构工具与行列选择器 ─────────────────────────

    function buildPipeTable(rows, cols) {
        var r = Math.max(2, Math.min(12, rows || 3));
        var c = Math.max(2, Math.min(10, cols || 3));
        var head = [];
        var sep = [];
        var body = [];
        for (var j = 0; j < c; j++) { head.push('列 ' + (j + 1)); sep.push('---'); body.push('内容'); }
        var lines = ['| ' + head.join(' | ') + ' |', '| ' + sep.join(' | ') + ' |'];
        for (var i = 0; i < r - 1; i++) lines.push('| ' + body.join(' | ') + ' |');
        return '\n' + lines.join('\n') + '\n';
    }

    function closeTablePicker() {
        if (tablePickerEl) tablePickerEl.classList.remove('on');
    }

    function openTablePicker() {
        if (!editing) return;
        if (!tablePickerEl) {
            tablePickerEl = document.createElement('div');
            tablePickerEl.className = 'table-picker';
            var html = '<div class="tp-title">插入表格（选择行列）</div><div class="tp-grid">';
            for (var r = 2; r <= 6; r++) {
                for (var c = 2; c <= 6; c++) {
                    html += '<button type="button" class="tp-cell" data-r="' + r + '" data-c="' + c + '">' + r + '×' + c + '</button>';
                }
            }
            html += '</div>';
            tablePickerEl.innerHTML = html;
            tablePickerEl.addEventListener('mousedown', function (e) { e.preventDefault(); });
            tablePickerEl.addEventListener('click', function (e) {
                var btn = e.target && e.target.closest ? e.target.closest('.tp-cell') : null;
                if (!btn) return;
                var rr = parseInt(btn.getAttribute('data-r'), 10);
                var cc = parseInt(btn.getAttribute('data-c'), 10);
                closeTablePicker();
                insertAtCursor(buildPipeTable(rr, cc), (splitMode || !vditor) ? sourceBox : null);
            });
            document.body.appendChild(tablePickerEl);
        }
        tablePickerEl.style.left = '24px';
        tablePickerEl.style.top = '56px';
        tablePickerEl.classList.add('on');
    }

    function parsePipeCells(line) {
        var trimmed = line.trim();
        if (trimmed.charAt(0) === '|') trimmed = trimmed.substring(1);
        if (trimmed.charAt(trimmed.length - 1) === '|') trimmed = trimmed.substring(0, trimmed.length - 1);
        return trimmed.split('|').map(function (c) { return c.trim(); });
    }

    function findTableBlockAtCaret(val, pos) {
        var lines = val.split('\n');
        var lineIdx = val.substring(0, pos).split('\n').length - 1;
        if (lineIdx < 0 || lineIdx >= lines.length || lines[lineIdx].indexOf('|') < 0) return null;
        var start = lineIdx;
        while (start > 0 && lines[start - 1].indexOf('|') >= 0 && lines[start - 1].trim().length > 0) start--;
        var end = lineIdx;
        while (end < lines.length - 1 && lines[end + 1].indexOf('|') >= 0 && lines[end + 1].trim().length > 0) end++;
        if (end - start < 1) return null;
        if (!/^[\s|:\-]+$/.test(lines[start + 1])) return null;
        var beforeInLine = lines[lineIdx].substring(0, pos - lines.slice(0, lineIdx).join('\n').length - (lineIdx > 0 ? 1 : 0));
        var colIdx = Math.max(0, (beforeInLine.replace(/^\s*\|/, '').match(/\|/g) || []).length);
        return { lines: lines, start: start, end: end, rowIdx: lineIdx - start, colIdx: colIdx };
    }

    function operateSourceTable(op, arg) {
        if (!sourceBox) return;
        var info = findTableBlockAtCaret(sourceBox.value, sourceBox.selectionStart || 0);
        if (!info) return;
        var grid = [];
        for (var i = info.start; i <= info.end; i++) grid.push(parsePipeCells(info.lines[i]));
        var cols = grid[0].length;
        var c = Math.max(0, Math.min(cols - 1, info.colIdx));
        var r = info.rowIdx;

        if (op === 'rowAbove') grid.splice(Math.max(2, r), 0, new Array(cols).fill(''));
        else if (op === 'rowBelow') grid.splice(Math.max(2, r + 1), 0, new Array(cols).fill(''));
        else if (op === 'delRow' && r >= 2 && grid.length > 3) grid.splice(r, 1);
        else if (op === 'colLeft') { for (var a = 0; a < grid.length; a++) grid[a].splice(c, 0, a === 1 ? '---' : ''); cols++; }
        else if (op === 'colRight') { for (var b = 0; b < grid.length; b++) grid[b].splice(c + 1, 0, b === 1 ? '---' : ''); cols++; }
        else if (op === 'delCol' && cols > 2) { for (var d = 0; d < grid.length; d++) grid[d].splice(c, 1); cols--; }
        else if (op === 'align') {
            grid[1][c] = arg === 'center' ? ':---:' : (arg === 'right' ? '---:' : ':---');
        } else if (op === 'moveColLeft' && c > 0) {
            for (var ml = 0; ml < grid.length; ml++) { var tmpL = grid[ml][c - 1]; grid[ml][c - 1] = grid[ml][c]; grid[ml][c] = tmpL; }
        } else if (op === 'moveColRight' && c < cols - 1) {
            for (var mr = 0; mr < grid.length; mr++) { var tmpR = grid[mr][c + 1]; grid[mr][c + 1] = grid[mr][c]; grid[mr][c] = tmpR; }
        }

        // 格式化对齐：统一竖线和列宽
        var widths = new Array(cols).fill(3);
        for (var rr = 0; rr < grid.length; rr++) {
            for (var cc = 0; cc < cols; cc++) {
                var cellText = String(grid[rr][cc] == null ? '' : grid[rr][cc]);
                grid[rr][cc] = cellText;
                if (rr !== 1 && cellText.length > widths[cc]) widths[cc] = cellText.length;
            }
        }
        var formatted = grid.map(function (row, ri) {
            return '| ' + row.map(function (cell, ci) {
                if (ri === 1) {
                    var leftColon = cell.charAt(0) === ':';
                    var rightColon = cell.charAt(cell.length - 1) === ':';
                    var dashes = new Array(Math.max(3, widths[ci] - (leftColon ? 1 : 0) - (rightColon ? 1 : 0)) + 1).join('-');
                    return (leftColon ? ':' : '') + dashes + (rightColon ? ':' : '');
                }
                return cell + new Array(Math.max(0, widths[ci] - cell.length) + 1).join(' ');
            }).join(' | ') + ' |';
        });

        info.lines.splice.apply(info.lines, [info.start, info.end - info.start + 1].concat(formatted));
        setSourceText(info.lines.join('\n'));
    }

    function hideTableToolbar() {
        if (tableToolbarEl) tableToolbarEl.classList.remove('on');
    }

    function updateTableToolbarFromSource() {
        if (!splitMode || !sourceBox) { hideTableToolbar(); return; }
        var info = findTableBlockAtCaret(sourceBox.value, sourceBox.selectionStart || 0);
        if (!info) { hideTableToolbar(); return; }
        if (!tableToolbarEl) {
            tableToolbarEl = document.createElement('div');
            tableToolbarEl.className = 'table-edit-toolbar';
            tableToolbarEl.innerHTML =
                '<button type="button" data-top="rowAbove">+上行</button>' +
                '<button type="button" data-top="rowBelow">+下行</button>' +
                '<button type="button" data-top="delRow">删行</button>' +
                '<button type="button" data-top="colLeft">+左列</button>' +
                '<button type="button" data-top="colRight">+右列</button>' +
                '<button type="button" data-top="delCol">删列</button>' +
                '<button type="button" data-top="align" data-arg="left">左</button>' +
                '<button type="button" data-top="align" data-arg="center">中</button>' +
                '<button type="button" data-top="align" data-arg="right">右</button>' +
                '<button type="button" data-top="moveColLeft">←列</button>' +
                '<button type="button" data-top="moveColRight">列→</button>' +
                '<button type="button" data-top="format">对齐</button>';
            tableToolbarEl.addEventListener('mousedown', function (e) { e.preventDefault(); });
            tableToolbarEl.addEventListener('click', function (e) {
                var btn = e.target && e.target.closest ? e.target.closest('button[data-top]') : null;
                if (!btn) return;
                operateSourceTable(btn.getAttribute('data-top'), btn.getAttribute('data-arg'));
            });
            document.body.appendChild(tableToolbarEl);
        }
        var rect = sourceBox.getBoundingClientRect();
        tableToolbarEl.style.left = Math.max(12, Math.round(rect.left + 12)) + 'px';
        tableToolbarEl.style.top = Math.max(8, Math.round(rect.top + 8)) + 'px';
        tableToolbarEl.classList.add('on');
    }

    // ───────────────────────── 1.7 编辑态打字机 / 专注行 ─────────────────────────

    function setTypewriterMode(on) {
        typewriterMode = on === true || on === 1 || on === '1' || on === 'true';
        document.body.classList.toggle('typewriter-mode', typewriterMode);
        if (typewriterMode) {
            if (splitMode) centerSourceCaret();
            else if (irMode) centerIrCaret();
        }
    }

    function centerSourceCaret() {
        if (!sourceBox || !typewriterMode) return;
        var pos = sourceBox.selectionStart || 0;
        var line = sourceBox.value.substring(0, pos).split('\n').length;
        var lineHeight = parseFloat(getComputedStyle(sourceBox).lineHeight) || 24;
        sourceBox.scrollTop = Math.max(0, line * lineHeight - sourceBox.clientHeight / 2);
    }

    function centerIrCaret() {
        if (!irMode || !typewriterMode || !window.getSelection) return;
        var sel = window.getSelection();
        if (!sel || sel.rangeCount === 0) return;
        var node = sel.anchorNode;
        var el = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
        if (el && el.scrollIntoView) {
            try { el.scrollIntoView({ block: 'center', behavior: 'auto' }); } catch (e) { }
        }
    }

    function updateIrFocusBlock() {
        if (!irMode) return;
        var holder = document.querySelector('#vditor .vditor-reset');
        if (!holder) return;
        var old = holder.querySelectorAll('.md-focus-active');
        for (var i = 0; i < old.length; i++) old[i].classList.remove('md-focus-active');
        var sel = window.getSelection ? window.getSelection() : null;
        if (!sel || sel.rangeCount === 0) return;
        var node = sel.anchorNode;
        while (node && node.parentNode && node.parentNode !== holder) node = node.parentNode;
        if (node && node.nodeType === 1) node.classList.add('md-focus-active');
    }

    function updateSplitFocusBlock() {
        if (!splitMode || !sourceBox || !root) return;
        var old = root.querySelectorAll('.md-focus-active');
        for (var i = 0; i < old.length; i++) old[i].classList.remove('md-focus-active');
        var line = sourceBox.value.substring(0, sourceBox.selectionStart || 0).split('\n').length - 1;
        var nodes = root.querySelectorAll('[data-source-line]');
        var best = null;
        for (var j = 0; j < nodes.length; j++) {
            var ln = parseInt(nodes[j].getAttribute('data-source-line'), 10);
            if (isFinite(ln) && ln <= line) best = nodes[j];
        }
        if (best) best.classList.add('md-focus-active');
    }

    // ───────────────────────── 1.9 图片尺寸拖柄与对齐 ─────────────────────────

    function hideImageOverlay() {
        if (imgOverlayEl) imgOverlayEl.classList.remove('on');
        activeEditImage = null;
    }

    function rewriteImageTagInSource(srcHint, widthPx, align) {
        if (!srcHint) return;
        var rawSrc = srcHint.replace(/^https:\/\/md(?:\d+|-doc)\.local\//i, '').replace(/[?&]_mdv=[^&#]*/i, '');
        try { rawSrc = decodeURIComponent(rawSrc); } catch (e) { }
        var cur = M.editor.getSource ? M.editor.getSource() : (sourceBox ? sourceBox.value : '');
        var alignStyle = align === 'center' ? 'display:block;margin:12px auto;'
            : align === 'right' ? 'display:block;margin:12px 0 12px auto;'
            : 'display:block;margin:12px auto 12px 0;';
        var newTag = '<img src="' + rawSrc + '" width="' + Math.round(widthPx) + '" style="max-width:100%;' + alignStyle + '" />';
        var escaped = rawSrc.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        var mdRe = new RegExp('!\\[[^\\]]*\\]\\(<?' + escaped + '>?\\)', 'i');
        var htmlRe = new RegExp('<img\\b[^>]*src=["\']' + escaped + '["\'][^>]*>', 'i');
        var updated = cur;
        if (mdRe.test(cur)) updated = cur.replace(mdRe, newTag);
        else if (htmlRe.test(cur)) updated = cur.replace(htmlRe, newTag);
        if (updated !== cur) setSourceText(updated);
    }

    function showImageOverlay(img) {
        if (!editing || !img) return;
        activeEditImage = img;
        if (!imgOverlayEl) {
            imgOverlayEl = document.createElement('div');
            imgOverlayEl.className = 'img-resize-overlay';
            imgOverlayEl.innerHTML =
                '<div class="img-resize-bar">' +
                '<button type="button" data-isize="25">25%</button>' +
                '<button type="button" data-isize="50">50%</button>' +
                '<button type="button" data-isize="75">75%</button>' +
                '<button type="button" data-isize="100">100%</button>' +
                '<button type="button" data-ialign="left">左</button>' +
                '<button type="button" data-ialign="center">中</button>' +
                '<button type="button" data-ialign="right">右</button>' +
                '<button type="button" data-iact="close">×</button>' +
                '</div>' +
                '<div class="img-resize-handle" title="拖动调整宽度"></div>';
            imgOverlayEl.addEventListener('click', function (e) {
                var btn = e.target && e.target.closest ? e.target.closest('button') : null;
                if (!btn || !activeEditImage) return;
                if (btn.getAttribute('data-iact') === 'close') { hideImageOverlay(); return; }
                var sz = btn.getAttribute('data-isize');
                var al = btn.getAttribute('data-ialign');
                var baseW = (activeEditImage.parentElement && activeEditImage.parentElement.clientWidth) || 720;
                var w = sz ? Math.max(80, Math.round(baseW * parseInt(sz, 10) / 100)) : (activeEditImage.getBoundingClientRect().width || 400);
                rewriteImageTagInSource(activeEditImage.getAttribute('src') || activeEditImage.src, w, al || 'center');
                hideImageOverlay();
            });
            var handle = imgOverlayEl.querySelector('.img-resize-handle');
            handle.addEventListener('mousedown', function (e) {
                if (!activeEditImage) return;
                e.preventDefault();
                var startX = e.clientX;
                var startW = activeEditImage.getBoundingClientRect().width || 300;
                function onMove(ev) {
                    var nw = Math.max(80, Math.min(1400, startW + (ev.clientX - startX)));
                    activeEditImage.style.width = Math.round(nw) + 'px';
                }
                function onUp(ev) {
                    window.removeEventListener('mousemove', onMove);
                    window.removeEventListener('mouseup', onUp);
                    var finalW = Math.max(80, Math.min(1400, startW + (ev.clientX - startX)));
                    rewriteImageTagInSource(activeEditImage.getAttribute('src') || activeEditImage.src, finalW, 'center');
                    hideImageOverlay();
                }
                window.addEventListener('mousemove', onMove);
                window.addEventListener('mouseup', onUp);
            });
            document.body.appendChild(imgOverlayEl);
        }
        var r = img.getBoundingClientRect();
        imgOverlayEl.style.left = Math.max(8, Math.round(r.left)) + 'px';
        imgOverlayEl.style.top = Math.max(8, Math.round(r.top)) + 'px';
        imgOverlayEl.style.width = Math.max(120, Math.round(r.width)) + 'px';
        imgOverlayEl.style.height = Math.max(40, Math.round(r.height)) + 'px';
        imgOverlayEl.classList.add('on');
    }

    if (editing && root) {
        root.addEventListener('click', function (e) {
            var img = e.target && e.target.closest ? e.target.closest('img') : null;
            if (img) showImageOverlay(img);
            else hideImageOverlay();
        });
    }


    M.editor = {
        bindSourceInput: bindSourceInput,
        initIr: initIr,
        applyPreviewHtml: applyPreviewHtml,
        insertAtCursor: insertAtCursor,
        setSourceText: setSourceText,
        replaceAssetLinksInEditor: replaceAssetLinksInEditor,
        applyVditorTheme: applyVditorTheme,
        syncScrollFromPage: syncScrollFromPage,
        execEditCommand: execEditCommand,
        setTypewriterMode: setTypewriterMode,
        setInlinePreviewEnabled: setInlinePreviewEnabled,
        updateIrInlinePreview: updateIrInlinePreview,
        stampInitialHashes: function () { if (splitMode) stampRawHashes(root); },
        getSource: function () {
            if (vditor && vditorReady && typeof vditor.getValue === 'function') {
                try {
                    var fresh = vditor.getValue();
                    if (fresh !== null && fresh !== undefined) {
                        lastVditorSource = fresh;
                        if (sourceBox) sourceBox.value = fresh;
                        return fresh;
                    }
                } catch (e) { }
            }
            return sourceBox ? sourceBox.value : '';
        },
        hasVditor: function () { return !!vditor; },
        disconnectVditor: function () {
            if (vditorObserver) {
                try { vditorObserver.disconnect(); } catch (e) { }
                vditorObserver = null;
            }
        },
        setAnnotationsForVditor: function (list) { annotationsForVditor = list || []; }
    };
})();
