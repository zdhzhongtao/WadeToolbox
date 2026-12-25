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

    function applyPreviewHtml(html) {
        if (!editing) return;
        var markup = String(html == null ? '' : html);

        // Vditor / IR 自己渲染正文，宿主的回传只用于更新目录 / 状态
        if (vditor || irMode) return;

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

        // 首尾公共前缀 / 后缀匹配：未变化的顶层块保留原 DOM 实例（Mermaid SVG / KaTeX / 折叠态不丢失）
        var prefix = 0;
        while (prefix < oldNodes.length && prefix < newNodes.length) {
            var oldH = oldNodes[prefix].getAttribute('data-raw-hash');
            if (!oldH || oldH !== newHashes[prefix]) break;
            var newLine = newNodes[prefix].getAttribute('data-source-line');
            if (newLine !== null) oldNodes[prefix].setAttribute('data-source-line', newLine);
            else oldNodes[prefix].removeAttribute('data-source-line');
            prefix++;
        }

        var oldEnd = oldNodes.length - 1;
        var newEnd = newNodes.length - 1;
        while (oldEnd >= prefix && newEnd >= prefix) {
            var oldTailH = oldNodes[oldEnd].getAttribute('data-raw-hash');
            if (!oldTailH || oldTailH !== newHashes[newEnd]) break;
            var tailLine = newNodes[newEnd].getAttribute('data-source-line');
            if (tailLine !== null) oldNodes[oldEnd].setAttribute('data-source-line', tailLine);
            else oldNodes[oldEnd].removeAttribute('data-source-line');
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
        { id: 'code', label: '代码块', keys: 'code fence 代码', insert: '```\n\n```\n' },
        { id: 'mermaid', label: 'Mermaid 流程图', keys: 'mermaid flow chart 图表 流程', insert: '```mermaid\nflowchart TD\n    A[开始] --> B[处理] --> C[结束]\n```\n' },
        { id: 'math', label: 'KaTeX 公式块', keys: 'math katex latex 公式', insert: '$$\nE = mc^2\n$$\n' },
        { id: 'note', label: 'Callout 备注', keys: 'note callout info 备注', insert: '> [!NOTE]\n> ' },
        { id: 'tip', label: 'Callout 提示', keys: 'tip callout 提示', insert: '> [!TIP]\n> ' },
        { id: 'warning', label: 'Callout 注意', keys: 'warning callout 注意', insert: '> [!WARNING]\n> ' },
        { id: 'caution', label: 'Callout 警告', keys: 'caution danger callout 警告', insert: '> [!CAUTION]\n> ' },
        { id: 'hr', label: '分割线', keys: 'hr divider line 分割线', insert: '\n---\n' },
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
            } else if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.isComposing && splitMode) {
                if (handleSmartEnter(sourceBox)) e.preventDefault();
            }
        });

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

    function bindVditorSourceObserver() {
        var holder = document.getElementById('vditor');
        if (!holder) return;
        // 仅监听真正编辑（characterData / 键盘 / 剪切 / 粘贴 / 失焦），不再因纯点击展开节点全量序列化大文档
        holder.addEventListener('keyup', scheduleVditorSync, true);
        holder.addEventListener('cut', scheduleVditorSync, true);
        holder.addEventListener('paste', scheduleVditorSync, true);
        holder.addEventListener('blur', syncVditorSource, true);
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


    M.editor = {
        bindSourceInput: bindSourceInput,
        initIr: initIr,
        applyPreviewHtml: applyPreviewHtml,
        insertAtCursor: insertAtCursor,
        setSourceText: setSourceText,
        replaceAssetLinksInEditor: replaceAssetLinksInEditor,
        applyVditorTheme: applyVditorTheme,
        syncScrollFromPage: syncScrollFromPage,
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
