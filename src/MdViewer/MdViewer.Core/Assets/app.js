// MdViewer 页面脚本。
//   · 数学公式（KaTeX）、Mermaid 图表、代码高亮（highlight.js）—— 库都是按需加载的
//   · 图片点击放大、表格表头吸附与点击排序
//   · 标注高亮 / 书签定位 / 朗读
//   · 阅读进度条、滚动时回报当前章节
//   · 接收宿主的主题 / 字号 / 字体 / 宽度 / 滚动位置 / 跳转指令
// 只用 postMessage 通道，不 eval 任何来自文档的内容。
(function () {
    'use strict';

    // ───────────────────────── 基础 ─────────────────────────

    function post(kind, payload) {
        try {
            if (window.chrome && window.chrome.webview) {
                window.chrome.webview.postMessage({ kind: kind, payload: payload });
            }
        } catch (e) { /* 宿主没准备好就算了 */ }
    }

    function escapeHtml(text) {
        return String(text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    var root = document.querySelector('.markdown-body') || document.body;
    var exporting = !!(document.body && document.body.classList.contains('for-export'));

    // 编辑态：脚本在 body 末尾执行，这时 #source 已经在 DOM 里了
    // 分屏里它可见；IR 里它是隐藏的源码镜像，两种模式共用宿主读写通道。
    var sourceBox = document.getElementById('source');
    var splitMode = !!sourceBox && document.body.classList.contains('mode-split');
    var irMode = !!sourceBox && document.body.classList.contains('mode-ir');
    var editing = splitMode || irMode;
    var sourceInputBound = false;
    var readySent = false;
    var docGen = 0;

    // 首屏打点（自导航开始计，单位 ms）：通过 perf/perfReport 消息写进宿主 app.log 的「启动耗时」诊断。
    function perfNow() {
        return (window.performance && typeof window.performance.now === 'function')
            ? Math.round(window.performance.now()) : 0;
    }
    var perfReport = { script: perfNow() };
    var perfReported = false;
    function perfCollectResources() {
        try {
            if (!window.performance) return;
            if (typeof window.performance.getEntriesByType === 'function') {
                var nav = window.performance.getEntriesByType('navigation')[0];
                if (nav) {
                    perfReport.nav = {
                        resp: Math.round(nav.responseStart || 0),
                        domInteractive: Math.round(nav.domInteractive || 0),
                        dclStart: Math.round(nav.domContentLoadedEventStart || 0),
                        loadEnd: Math.round(nav.loadEventEnd || 0),
                        html: Math.round(nav.decodedBodySize || 0)
                    };
                }
                var res = window.performance.getEntriesByType('resource');
                var items = [];
                for (var i = 0; i < res.length && i < 8; i++) {
                    var nm = String(res[i].name || '').split('/').pop().split('?')[0];
                    items.push({
                        n: nm,
                        s: Math.round(res[i].startTime || 0),
                        d: Math.round(res[i].duration || 0),
                        rs: Math.round(res[i].responseStart || 0),
                        sz: Math.round(res[i].decodedBodySize || 0)
                    });
                }
                perfReport.res = items;
            }
        } catch (e) { }
    }
    function perfSendReport() {
        if (perfReported) return;
        perfReported = true;
        perfCollectResources();
        post('perfReport', JSON.stringify(perfReport));
    }
    post('perf', 'script');

    // ───────────────────────── 动态按需加载 vendor（分屏新增公式/图表/代码用） ─────────────────────────

    var loadedVendorScripts = {};
    var loadedVendorCss = {};

    function vendorBaseUrl() {
        return (document.body && document.body.getAttribute('data-vendor-base') || '').replace(/\/+$/, '');
    }

    function loadVendorCss(relPath) {
        var base = vendorBaseUrl();
        if (!base || loadedVendorCss[relPath]) return;
        loadedVendorCss[relPath] = true;
        var link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = base + '/' + relPath;
        document.head.appendChild(link);
    }

    function loadVendorScript(relPath) {
        var base = vendorBaseUrl();
        if (!base) return Promise.resolve(false);
        if (loadedVendorScripts[relPath]) return loadedVendorScripts[relPath];
        loadedVendorScripts[relPath] = new Promise(function (resolve) {
            var s = document.createElement('script');
            s.src = base + '/' + relPath;
            s.onload = function () { resolve(true); };
            s.onerror = function () { resolve(false); };
            document.head.appendChild(s);
        });
        return loadedVendorScripts[relPath];
    }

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

    // 整篇替换源码：查找替换和「一键规范化」共用。IR 走 Vditor，分屏走 textarea。
    function setSourceText(text) {
        var value = String(text == null ? '' : text);
        if (vditor && vditorReady && typeof vditor.setValue === 'function') {
            try {
                vditor.setValue(value);
                syncVditorSource();
                return;
            } catch (e) { }
        }
        if (sourceBox) {
            sourceBox.value = value;
            try { sourceBox.setSelectionRange(value.length, value.length); } catch (e) { }
            sourceBox.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }

    // 多行 Tab / Shift+Tab 缩进与反缩进
    function handleTextareaTab(target, shiftKey) {
        var val = target.value;
        var start = target.selectionStart || 0;
        var end = target.selectionEnd || 0;
        if (start === end && !shiftKey) {
            insertAtCursor('    ', target);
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
                nextLines.push(lines[i].replace(/^(?:    |\t| {1,3})/, ''));
            } else {
                nextLines.push('    ' + lines[i]);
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
        var items = e.clipboardData && e.clipboardData.items;
        if (!items) return;
        var images = [];
        for (var i = 0; i < items.length; i++) {
            var item = items[i];
            if (!item || item.kind !== 'file') continue;
            var file = item.getAsFile ? item.getAsFile() : null;
            if (!file) continue;
            if (!imageExtOf(file)) continue;
            images.push(file);
        }
        if (images.length === 0) return;
        e.preventDefault();   // 只拦图片，普通文字粘贴照旧；支持一次粘多张
        for (var j = 0; j < images.length; j++) sendImageFile(images[j]);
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

    // 宿主 400ms 防抖后把新正文发回来；只换 markdown-body，不重载整页，光标才不会被吞
    function applyPreviewHtml(html) {
        if (!editing) return;
        var markup = String(html == null ? '' : html);

        // Vditor / IR 自己渲染正文，宿主的回传只用于更新目录 / 状态
        if (vditor || irMode) return;

        root.innerHTML = markup;
        anchorSections = null;
        anchorHeadings = null;

        // 动态按需加载：起初是纯文本的文档在分屏里新敲入公式 / 图表 / 代码块也能渲染
        var needMath = !window.katex && !!root.querySelector('.math');
        var needMermaid = !window.mermaid && !!root.querySelector('pre > code.language-mermaid, pre > code.lang-mermaid');
        var needHljs = !window.hljs && !!root.querySelector('pre > code[class*="language-"]');

        if (needMath) {
            loadVendorCss(['vditor', 'dist', 'js', 'katex', 'katex.min.css'].join('/'));
            loadVendorScript(['vditor', 'dist', 'js', 'katex', 'katex' + '.min.js'].join('/')).then(function () { renderMath(); });
        } else {
            renderMath();
        }

        if (needHljs) {
            loadVendorScript(['vditor', 'dist', 'js', 'highlight.js', 'highlight' + '.min.js'].join('/')).then(function () { setupCodeBlocks(); });
        } else {
            setupCodeBlocks();
        }

        if (needMermaid) {
            loadVendorScript(['mermaid', 'mermaid' + '.min.js'].join('/')).then(function () { renderMermaid(); });
        } else {
            renderMermaid();
        }

        wrapTables();
        markFailedImages();
        setupLightbox();
    }

    function bindSourceInput(force) {
        if (sourceInputBound || !sourceBox) return;
        if (!splitMode && !force) return;
        sourceInputBound = true;

        sourceBox.addEventListener('input', function () {
            post('sourceChanged', sourceBox.value);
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
            if (e.key === 'Tab') { e.preventDefault(); handleTextareaTab(sourceBox, e.shiftKey); }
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
        anchorSections = null;
        anchorHeadings = null;
    }

    function vditorIsDark() {
        return document.documentElement.getAttribute('data-mode') === 'dark';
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
        var dark = vditorIsDark();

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
        var dark = vditorIsDark();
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

    // ───────────────────────── 数学公式 ─────────────────────────

    // Markdig 的数学扩展输出 <span class="math">\(…\)</span> 和 <div class="math">\[…\]</div>，
    // 内容里已经带了定界符，KaTeX 认这个格式（delimiters 参数）。
    function renderMath() {
        if (!window.katex) return;
        var nodes = root.querySelectorAll('.math');
        for (var i = 0; i < nodes.length; i++) {
            var el = nodes[i];
            var tex = stripMathDelimiters((el.textContent || '').trim());
            if (!tex) continue;
            var display = el.tagName === 'DIV';
            try {
                var tmp = document.createElement(display ? 'div' : 'span');
                window.katex.render(tex, tmp, {
                    displayMode: display,
                    throwOnError: false,
                    trust: false
                });
                el.innerHTML = '';
                while (tmp.firstChild) el.appendChild(tmp.firstChild);
                if (display) el.classList.add('math-display');
            } catch (e) {
                // 渲染失败保留原始 TeX 文本，不先清空破坏原内容
            }
        }
    }

    // Markdig 的 UseMathematics 会把公式包成 \( ... \) / \[ ... \]，
    // 但 katex.render 要的是裸 TeX —— 带着定界符传进去会被当成非法命令，整块标红。
    function stripMathDelimiters(tex) {
        if (!tex) return tex;

        var pairs = [['\\(', '\\)'], ['\\[', '\\]'], ['$$', '$$'], ['$', '$']];
        for (var i = 0; i < pairs.length; i++) {
            var left = pairs[i][0], right = pairs[i][1];
            if (tex.length > left.length + right.length &&
                tex.substring(0, left.length) === left &&
                tex.substring(tex.length - right.length) === right) {
                return tex.substring(left.length, tex.length - right.length).trim();
            }
        }
        return tex;
    }

    // ───────────────────────── Mermaid ─────────────────────────

    function renderMermaid() {
        var blocks = root.querySelectorAll('pre > code.language-mermaid, pre > code.lang-mermaid');
        if (blocks.length === 0) return null;
        var containers = [];
        for (var i = 0; i < blocks.length; i++) {
            var code = blocks[i];
            var pre = code.parentNode;
            var div = document.createElement('div');
            div.className = 'mermaid';
            div.setAttribute('data-src', code.textContent || '');
            div.textContent = code.textContent || '';
            pre.parentNode.replaceChild(div, pre);
            containers.push(div);
        }
        return runMermaid(containers);
    }

    // 切主题时重画：容器已经存在，按 data-src 恢复源码再跑一遍
    function rerenderMermaid() {
        var nodes = root.querySelectorAll('div.mermaid[data-src]');
        if (nodes.length === 0) return Promise.resolve();
        for (var i = 0; i < nodes.length; i++) {
            // mermaid 会在渲染过的节点上打 data-processed；不清掉它会直接跳过，图就停在源码状态
            nodes[i].removeAttribute('data-processed');
            nodes[i].textContent = nodes[i].getAttribute('data-src') || '';
        }
        return runMermaid(Array.prototype.slice.call(nodes));
    }

    var mermaidChain = Promise.resolve();

    function runMermaid(containers) {
        if (!containers || containers.length === 0) return Promise.resolve();
        for (var p = 0; p < containers.length; p++) containers[p].removeAttribute('data-processed');

        if (!window.mermaid) {
            for (var j = 0; j < containers.length; j++) {
                var box = containers[j];
                var pre2 = document.createElement('pre');
                pre2.className = 'mermaid-failed';
                pre2.textContent = box.textContent;
                box.parentNode.replaceChild(pre2, box);
            }
            return Promise.resolve();
        }

        // 串行队列：快速连续切换主题时避免多次 mermaid.run 并发踩同一个容器
        mermaidChain = mermaidChain.then(function () {
            try {
                window.mermaid.initialize({
                    startOnLoad: false,
                    securityLevel: 'strict',
                    theme: 'base',
                    darkMode: vditorIsDark(),
                    useMaxWidth: false,
                    fontFamily: getComputedStyle(document.body).fontFamily,
                    themeVariables: mermaidTheme()
                });
                return Promise.resolve(window.mermaid.run({ nodes: containers, suppressErrors: true }))
                    .then(function () { bindMermaidLightbox(containers); })
                    .catch(function () { /* 单张图画不出来不影响别的 */ });
            } catch (e) {
                return Promise.resolve();
            }
        });
        return mermaidChain;
    }

    function bindMermaidLightbox(containers) {
        for (var i = 0; i < containers.length; i++) {
            var box = containers[i];
            if (!box || box.getAttribute('data-lb') === '1') continue;
            box.setAttribute('data-lb', '1');
            box.title = '点击放大查看图表 / 导出 SVG';
            (function (el) {
                el.addEventListener('click', function () {
                    var svg = el.querySelector('svg');
                    if (svg && lightboxApi) lightboxApi.openSvg(svg);
                });
            })(box);
        }
    }

    // 把当前主题的 CSS 变量翻译成 mermaid 的 themeVariables，图表才跟正文一个色系
    function mermaidTheme() {
        var s = getComputedStyle(document.documentElement);
        function v(name, fallback) {
            var value = (s.getPropertyValue(name) || '').trim();
            return value || fallback;
        }
        return {
            darkMode: vditorIsDark(),
            background: v('--bg', '#ffffff'),
            primaryColor: v('--card', '#f6f8fa'),
            primaryTextColor: v('--fg', '#1f2328'),
            primaryBorderColor: v('--line', '#d8dee4'),
            secondaryColor: v('--quote-bg', '#f6f8fa'),
            tertiaryColor: v('--bg', '#ffffff'),
            lineColor: v('--fg-muted', '#8b949e'),
            textColor: v('--fg', '#1f2328'),
            mainBkg: v('--card', '#f6f8fa'),
            nodeBorder: v('--line', '#d8dee4'),
            clusterBkg: v('--bg', '#ffffff'),
            clusterBorder: v('--line', '#d8dee4'),
            titleColor: v('--fg', '#1f2328'),
            edgeLabelBackground: v('--bg', '#ffffff')
        };
    }

    // ───────────────────────── 代码块 ─────────────────────────

    function langOf(codeEl) {
        if (!codeEl || !codeEl.className) return '';
        var m = /language-([\w+#.-]+)/.exec(codeEl.className) || /lang-([\w+#.-]+)/.exec(codeEl.className);
        return m ? m[1].toLowerCase() : '';
    }

    function scheduleDeferredHighlight(queue) {
        if (!queue || queue.length === 0) return;
        var idx = 0;
        var gen = docGen;
        var schedule = typeof window.requestAnimationFrame === 'function'
            ? window.requestAnimationFrame
            : function (fn) { return setTimeout(fn, 0); };

        function step() {
            if (gen !== docGen) return;
            var end = Math.min(idx + 4, queue.length);
            for (; idx < end; idx++) {
                var item = queue[idx];
                if (!item.el || !item.el.isConnected) continue;
                item.el.removeAttribute('data-hl-pending');
                if (item.el.classList.contains('has-lines')) {
                    item.el.textContent = readCodeText(item.el);
                    item.el.classList.remove('has-lines');
                }
                highlightBlock(item.el, item.lang);
                if (document.body && document.body.classList.contains('code-line-numbers')) {
                    applyCodeLineNumbers(item.el);
                }
            }
            if (idx < queue.length && gen === docGen) schedule(step);
        }
        schedule(step);
    }

    function needsSyntaxHighlight(codeEl, lang) {
        if (!window.hljs || !codeEl || !lang) return false;
        if (codeEl.getAttribute('data-hl') === '1') return false;
        if (lang === 'text' || lang === 'txt' || lang === 'plain' || lang === 'plaintext') return false;
        return true;
    }

    function setupCodeBlocks() {
        var blocks = root.querySelectorAll('pre');
        var syncHighlightBudget = 4;
        var deferredHighlights = [];

        for (var i = 0; i < blocks.length; i++) {
            var pre = blocks[i];
            if (pre.classList.contains('plain-fallback') || pre.classList.contains('mermaid-failed')) continue;
            if (pre.parentNode && pre.parentNode.classList && pre.parentNode.classList.contains('code-block')) {
                var existingCode = pre.querySelector('code');
                var existingLang = langOf(existingCode);
                if (needsSyntaxHighlight(existingCode, existingLang)) {
                    if (syncHighlightBudget > 0) {
                        syncHighlightBudget--;
                        if (existingCode.classList.contains('has-lines')) {
                            existingCode.textContent = readCodeText(existingCode);
                            existingCode.classList.remove('has-lines');
                        }
                        highlightBlock(existingCode, existingLang);
                        if (document.body && document.body.classList.contains('code-line-numbers')) {
                            applyCodeLineNumbers(existingCode);
                        }
                    } else {
                        existingCode.setAttribute('data-hl-pending', '1');
                        deferredHighlights.push({ el: existingCode, lang: existingLang });
                    }
                }
                continue;
            }
            var codeEl = pre.querySelector('code');
            var lang = langOf(codeEl);

            // mermaid 的代码块交给 renderMermaid，别给它挂复制按钮和语言标签
            if (lang === 'mermaid') continue;

            var wrapper = document.createElement('div');
            wrapper.className = 'code-block';
            pre.parentNode.insertBefore(wrapper, pre);
            wrapper.appendChild(pre);

            var toolbar = document.createElement('div');
            toolbar.className = 'code-toolbar';

            if (lang) {
                var label = document.createElement('span');
                label.className = 'code-lang';
                label.setAttribute('data-lang', lang);
                toolbar.appendChild(label);
            }

            if (needsSyntaxHighlight(codeEl, lang)) {
                if (syncHighlightBudget > 0) {
                    syncHighlightBudget--;
                    highlightBlock(codeEl, lang);
                    if (document.body && document.body.classList.contains('code-line-numbers')) {
                        applyCodeLineNumbers(codeEl);
                    }
                } else {
                    codeEl.setAttribute('data-hl-pending', '1');
                    deferredHighlights.push({ el: codeEl, lang: lang });
                }
            } else {
                highlightBlock(codeEl, lang);
                if (document.body && document.body.classList.contains('code-line-numbers')) {
                    applyCodeLineNumbers(codeEl);
                }
            }

            // 超长代码块（> 30 行）提供一键折叠/展开按钮，长文档扫读更清爽（零数组分配计数）
            var rawText = (codeEl ? codeEl.textContent : pre.textContent) || '';
            if (hasMoreThanLines(rawText, 30)) {
                var foldBtn = document.createElement('button');
                foldBtn.className = 'fold-btn';
                foldBtn.type = 'button';
                foldBtn.setAttribute('aria-label', '折叠或展开长代码块');
                foldBtn.setAttribute('aria-pressed', 'false');
                toolbar.appendChild(foldBtn);
            }

            var wrapBtn = document.createElement('button');
            wrapBtn.className = 'wrap-btn';
            wrapBtn.type = 'button';
            wrapBtn.setAttribute('aria-label', '切换代码自动换行');
            wrapBtn.setAttribute('aria-pressed', 'false');
            toolbar.appendChild(wrapBtn);

            var btn = document.createElement('button');
            btn.className = 'copy-btn';
            btn.type = 'button';
            btn.setAttribute('aria-label', '复制代码');
            toolbar.appendChild(btn);

            wrapper.appendChild(toolbar);
        }

        if (deferredHighlights.length > 0) {
            scheduleDeferredHighlight(deferredHighlights);
        }
    }

    function hasMoreThanLines(text, threshold) {
        var lines = 1;
        for (var i = 0; i < text.length; i++) {
            if (text.charCodeAt(i) === 10) {
                lines++;
                if (lines > threshold) return true;
            }
        }
        return false;
    }

    function readCodeText(codeEl) {
        if (!codeEl) return '';
        if (codeEl.classList && codeEl.classList.contains('has-lines')) {
            var spans = codeEl.querySelectorAll(':scope > .cl');
            if (spans.length > 0) {
                var out = [];
                for (var i = 0; i < spans.length; i++) out.push(spans[i].textContent || '');
                return out.join('\n');
            }
        }
        return codeEl.textContent || '';
    }

    // 平衡多行高亮 span 后逐行包裹 .cl，支持 CSS 计数器行号（上限 2000 行保证性能）
    function applyCodeLineNumbers(codeEl) {
        if (!codeEl || codeEl.classList.contains('has-lines')) return;
        var html = codeEl.innerHTML || '';
        if (!html) return;
        if (html.endsWith('\n')) html = html.slice(0, -1);
        var lines = html.split('\n');
        if (lines.length > 2000) return;

        var openTags = [];
        var out = [];
        var tagRe = /<\/?([a-zA-Z0-9-]+)(?:\s[^>]*)?>/g;
        for (var i = 0; i < lines.length; i++) {
            var prefix = openTags.join('');
            var line = lines[i];
            tagRe.lastIndex = 0;
            var m;
            while ((m = tagRe.exec(line)) !== null) {
                var full = m[0];
                if (full.charAt(1) === '/') {
                    if (openTags.length > 0) openTags.pop();
                } else if (!/\/>$/.test(full)) {
                    openTags.push(full);
                }
            }
            var suffix = '';
            for (var k = openTags.length - 1; k >= 0; k--) {
                var nameMatch = /^<([a-zA-Z0-9-]+)/.exec(openTags[k]);
                if (nameMatch) suffix += '</' + nameMatch[1] + '>';
            }
            out.push('<span class="cl">' + prefix + (line.length ? line : ' ') + suffix + '</span>');
        }
        codeEl.innerHTML = out.join('');
        codeEl.classList.add('has-lines');
    }

    function ensureAllCodeLineNumbers() {
        var codes = root.querySelectorAll('.code-block pre > code');
        for (var i = 0; i < codes.length; i++) applyCodeLineNumbers(codes[i]);
    }

    // 标题悬停 # 锚点复制（阅读态，点击由 root 统一事件委托处理，避免每标题一个闭包）
    function setupHeadingAnchors() {
        if (exporting || irMode) return;
        var headings = root.querySelectorAll('h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]');
        for (var i = 0; i < headings.length; i++) {
            var h = headings[i];
            if (h.querySelector('.heading-anchor')) continue;
            var btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'heading-anchor';
            btn.setAttribute('aria-hidden', 'true');
            btn.setAttribute('tabindex', '-1');
            btn.setAttribute('data-anchor', h.id);
            btn.title = '复制章节锚点';
            btn.textContent = '#';
            h.appendChild(btn);
        }
    }

    // 阅读态点击 GFM 任务框直接勾选并回写源文件
    function setupTaskCheckboxes() {
        if (exporting || irMode || (document.body && document.body.classList.contains('epub-body'))) return;
        root.addEventListener('click', function (e) {
            var target = e.target && e.target.closest ? e.target.closest('.task-box[data-task-index]') : null;
            if (!target) return;
            var idx = parseInt(target.getAttribute('data-task-index'), 10);
            if (!isFinite(idx) || idx < 0) return;
            e.preventDefault();
            e.stopPropagation();
            var wasDone = target.classList.contains('done');
            target.classList.toggle('done', !wasDone);
            target.classList.toggle('todo', wasDone);
            target.textContent = wasDone ? '\u2610' : '\u2611';
            target.setAttribute('aria-checked', wasDone ? 'false' : 'true');
            post('toggleTask', { index: idx });
        });
    }

    // 右下角「回到顶部」悬浮按钮
    var backTopBtn = null;
    function makeBackTop() {
        if (exporting || splitMode || backTopBtn) return;
        backTopBtn = document.createElement('button');
        backTopBtn.id = 'back-top';
        backTopBtn.type = 'button';
        backTopBtn.title = '回到顶部';
        backTopBtn.setAttribute('aria-label', '回到顶部');
        backTopBtn.innerHTML = '<svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.5 7.5L8 3l4.5 4.5"/></svg>';
        backTopBtn.addEventListener('click', function () {
            window.scrollTo({ top: 0, behavior: 'smooth' });
        });
        document.body.appendChild(backTopBtn);
    }

    function fallbackCopy(text, done) {
        var area = document.createElement('textarea');
        area.value = text;
        area.style.position = 'fixed';
        area.style.left = '-9999px';
        document.body.appendChild(area);
        area.select();
        var ok = false;
        try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
        document.body.removeChild(area);
        done(ok);
    }

    // highlight.js 认 class="language-xxx"；加载不出来就什么都不做（保留纯文本）
    function highlightBlock(codeEl, lang) {
        if (!codeEl || !lang) return;
        if (codeEl.getAttribute('data-hl') === '1') return;
        var raw = codeEl.textContent || '';
        if (raw.length === 0 || raw.length > 200000) return;
        if (lang === 'text' || lang === 'txt' || lang === 'plain' || lang === 'plaintext') return;

        if (window.hljs) {
            try {
                codeEl.setAttribute('data-hl', '1');
                codeEl.classList.add('hljs');
                window.hljs.highlightElement(codeEl);
                return;
            } catch (e) {
                // 掉下去，用纯文本显示
            }
            codeEl.setAttribute('data-hl', '1');
        }
    }

    // ───────────────────────── 表格 ─────────────────────────

    // 数一张表的列数（前几行取最大值，处理表头有 colspan 的情况）
    function countColumns(table) {
        var rows = table.rows;
        var most = 0;
        var limit = Math.min(rows.length, 4);
        for (var r = 0; r < limit; r++) {
            var cells = rows[r].cells;
            var total = 0;
            for (var c = 0; c < cells.length; c++) total += cells[c].colSpan || 1;
            if (total > most) most = total;
        }
        return most;
    }

    // 表格外面套一层壳方便统计列数 / 加紧凑样式；滚动交给整页，
    // 不再给行数多的表单独加滚动区（见 style.css 里表格段的说明）。
    function wrapTables() {
        var tables = root.querySelectorAll('table');
        for (var i = 0; i < tables.length; i++) {
            var table = tables[i];
            var wrap = (table.parentNode && table.parentNode.classList &&
                        table.parentNode.classList.contains('table-wrap'))
                ? table.parentNode : null;
            if (!wrap) {
                wrap = document.createElement('div');
                wrap.className = 'table-wrap';
                table.parentNode.insertBefore(wrap, table);
                wrap.appendChild(table);
            }

            var cols = countColumns(table);
            if (cols > 0) {
                wrap.setAttribute('data-cols', cols);
                if (cols >= 8) wrap.classList.add('table-compact');
            }

            setupTableSort(table);
        }
    }

    // 点表头排序。数值列按数值排，其余按本地化字符串排；第三次点击恢复原始顺序。
    // 表头可能有多行（colspan/rowspan 分组），所以按「逻辑列号」而不是 cellIndex 取列。
    // 排序点击与键盘事件统一委托给 root，彻底消除每张表、每个表头的重复闭包分配。
    var tableSortMeta = typeof WeakMap === 'function' ? new WeakMap() : null;

    function tableCellText(row, column) {
        var index = 0;
        for (var i = 0; i < row.cells.length; i++) {
            var cell = row.cells[i];
            var span = Math.max(1, cell.colSpan || 1);
            if (column >= index && column < index + span) return (cell.textContent || '').trim();
            index += span;
        }
        return '';
    }

    function tableCurrencyOf(text) {
        var m = /[￥$€£]/.exec(text || '');
        return m ? m[0] : '';
    }

    function tableParseNumber(text) {
        if (!text) return null;
        var cleaned = text.replace(/[,，\s￥$€£%]/g, '');
        if (!/^-?\d+(\.\d+)?$/.test(cleaned)) return null;
        var value = parseFloat(cleaned);
        return isNaN(value) ? null : value;
    }

    function tableCompareCells(a, b) {
        if (a === b) return 0;
        var na = tableParseNumber(a);
        var nb = tableParseNumber(b);
        // 百分数与普通数、不同货币不放在一起比大小
        if (na !== null && nb !== null
            && (a.indexOf('%') >= 0) === (b.indexOf('%') >= 0)
            && tableCurrencyOf(a) === tableCurrencyOf(b)) {
            return na < nb ? -1 : 1;
        }
        return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
    }

    function sortTableByHeader(th) {
        var table = th.closest ? th.closest('table') : null;
        if (!table) return;
        var meta = tableSortMeta ? tableSortMeta.get(table) : table.__mdvSortMeta;
        if (!meta) return;
        var column = parseInt(th.getAttribute('data-sort-col'), 10);
        if (!isFinite(column) || column < 0) return;

        var tbody = meta.body;
        if (!meta.original) {
            meta.original = [];
            for (var i = 0; i < tbody.rows.length; i++) meta.original.push(tbody.rows[i]);
        }

        var step = th.getAttribute('data-sort');
        var next = step === 'asc' ? 'desc' : (step === 'desc' ? 'none' : 'asc');

        var all = Array.prototype.slice.call(tbody.rows);
        if (next === 'none') {
            for (var r = 0; r < meta.original.length; r++) tbody.appendChild(meta.original[r]);
        } else {
            var sign = next === 'asc' ? 1 : -1;
            var decorated = all.map(function (row, index) { return { row: row, index: index, key: tableCellText(row, column) }; });
            decorated.sort(function (a, b) {
                var result = sign * tableCompareCells(a.key, b.key);
                return result !== 0 ? result : a.index - b.index;   // 稳定排序
            });
            for (var k = 0; k < decorated.length; k++) tbody.appendChild(decorated[k].row);
        }

        for (var t = 0; t < meta.headers.length; t++) {
            meta.headers[t].removeAttribute('data-sort');
            meta.headers[t].setAttribute('aria-sort', 'none');
        }
        if (next !== 'none') {
            th.setAttribute('data-sort', next);
            th.setAttribute('aria-sort', next === 'asc' ? 'ascending' : 'descending');
        }

        // 排序把行搬走了，标注的字符偏移随之变化；重新量一遍交给宿主存回去
        var moved = measureAnnotations();
        if (moved.length > 0) post('annotationsMoved', moved);
    }

    function setupTableSort(table) {
        if (table.getAttribute('data-sort-ready') === '1') return;
        var head = table.tHead;
        if (!head || !head.rows.length) return;
        var body = table.tBodies && table.tBodies.length ? table.tBodies[0] : null;
        if (!body || body.rows.length < 2) return;
        table.setAttribute('data-sort-ready', '1');

        var headers = [];
        var colMap = [];
        var occupied = [];
        for (var r = 0; r < head.rows.length; r++) {
            occupied[r] = occupied[r] || [];
            var cells = head.rows[r].cells;
            var col = 0;
            for (var c = 0; c < cells.length; c++) {
                while (occupied[r][col]) col++;
                var cell = cells[c];
                var cs = Math.max(1, cell.colSpan || 1);
                var rs = Math.max(1, cell.rowSpan || 1);
                for (var dr = 0; dr < rs; dr++) {
                    occupied[r + dr] = occupied[r + dr] || [];
                    for (var dc = 0; dc < cs; dc++) occupied[r + dr][col + dc] = true;
                }
                headers.push(cell);
                colMap.push(col);
                col += cs;
            }
        }
        if (headers.length === 0) return;

        for (var h = 0; h < headers.length; h++) {
            var th = headers[h];
            th.classList.add('sortable');
            th.setAttribute('data-sort-col', String(colMap[h]));
            th.setAttribute('tabindex', '0');
            th.setAttribute('aria-sort', 'none');
            th.title = '点击排序';
        }

        var meta = { body: body, headers: headers, original: null };
        if (tableSortMeta) tableSortMeta.set(table, meta);
        else table.__mdvSortMeta = meta;
    }

    // ───────────────────────── 图片 ─────────────────────────

    function markBroken(img) {
        if (img.classList.contains('img-failed')) return;
        img.classList.add('img-failed');
        img.alt = (img.getAttribute('alt') || '图片') + '（加载失败）';
    }

    function markFailedImages() {
        var images = root.querySelectorAll('img');
        for (var i = 0; i < images.length; i++) {
            var img = images[i];
            if (!exporting && i >= 2) {
                if (!img.getAttribute('loading')) img.setAttribute('loading', 'lazy');
                if (!img.getAttribute('decoding')) img.setAttribute('decoding', 'async');
            }
            // 有些图在 DOMContentLoaded 之前就已经失败了，error 事件不会再触发一次；
            // 运行期的图片失败统一由 root 捕获阶段 error 委托处理。
            if (img.complete && img.naturalWidth === 0) markBroken(img);
        }
    }

    // 单例灯箱：分屏每 400ms 刷新正文时不重复创建 .lightbox 和 window 监听器；同时支持图片与 Mermaid SVG 放大/导出。
    var lightboxApi = null;

    function ensureLightboxSingleton() {
        if (lightboxApi) return lightboxApi;

        var overlay = null, imgStage = null, svgStage = null, svgActions = null;
        var currentSvgXml = '', scale = 1, dragging = false, moved = false;
        var startX = 0, startY = 0, originX = 0, originY = 0, offsetX = 0, offsetY = 0;

        function ensureDom() {
            if (overlay) return;
            overlay = document.createElement('div');
            overlay.className = 'lightbox';
            overlay.setAttribute('role', 'dialog');
            overlay.setAttribute('aria-modal', 'true');
            overlay.setAttribute('aria-label', '放大预览');

            var actions = document.createElement('div');
            actions.className = 'lightbox-actions';

            svgActions = document.createElement('span');
            svgActions.style.display = 'none';
            svgActions.style.gap = '8px';

            var saveSvgBtn = document.createElement('button');
            saveSvgBtn.type = 'button';
            saveSvgBtn.className = 'lightbox-btn';
            saveSvgBtn.textContent = '保存 SVG';
            saveSvgBtn.addEventListener('click', function (e) {
                e.stopPropagation();
                if (currentSvgXml) post('exportSvg', currentSvgXml);
            });

            var copySvgBtn = document.createElement('button');
            copySvgBtn.type = 'button';
            copySvgBtn.className = 'lightbox-btn';
            copySvgBtn.textContent = '复制 SVG';
            copySvgBtn.addEventListener('click', function (e) {
                e.stopPropagation();
                if (!currentSvgXml) return;
                var done = function () {
                    copySvgBtn.textContent = '已复制';
                    setTimeout(function () { copySvgBtn.textContent = '复制 SVG'; }, 1200);
                };
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(currentSvgXml).then(done, function () { fallbackCopy(currentSvgXml, done); });
                } else {
                    fallbackCopy(currentSvgXml, done);
                }
            });

            svgActions.appendChild(saveSvgBtn);
            svgActions.appendChild(copySvgBtn);

            var closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = 'lightbox-btn';
            closeBtn.textContent = '关闭 (Esc)';
            closeBtn.addEventListener('click', function (e) { e.stopPropagation(); close(); });

            actions.appendChild(svgActions);
            actions.appendChild(closeBtn);
            overlay.appendChild(actions);

            imgStage = document.createElement('img');
            imgStage.className = 'lightbox-img';
            overlay.appendChild(imgStage);

            svgStage = document.createElement('div');
            svgStage.className = 'lightbox-svg-stage';
            svgStage.style.display = 'none';
            overlay.appendChild(svgStage);

            var hint = document.createElement('div');
            hint.className = 'lightbox-hint';
            hint.textContent = '滚轮缩放 · 拖动平移 · 双击还原 · Esc 关闭';
            overlay.appendChild(hint);
            document.body.appendChild(overlay);

            overlay.addEventListener('click', function (e) {
                if (moved) { moved = false; return; }
                if (e.target === overlay) close();
            });
            overlay.addEventListener('wheel', function (e) {
                e.preventDefault();
                e.stopPropagation();
                zoom(e.deltaY < 0 ? 1.12 : 1 / 1.12);
            }, { passive: false });
            overlay.addEventListener('dblclick', function () { reset(); });
            overlay.addEventListener('mousedown', function (e) {
                if (e.target && e.target.closest && e.target.closest('.lightbox-actions')) return;
                dragging = true;
                moved = false;
                startX = e.clientX; startY = e.clientY;
                originX = offsetX; originY = offsetY;
                overlay.classList.add('dragging');
            });
            window.addEventListener('mousemove', function (e) {
                if (!dragging) return;
                var dx = e.clientX - startX;
                var dy = e.clientY - startY;
                if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true;
                offsetX = originX + dx;
                offsetY = originY + dy;
                applyTransform();
            });
            window.addEventListener('mouseup', function () {
                dragging = false;
                if (overlay) overlay.classList.remove('dragging');
            });
            overlay.addEventListener('dragstart', function (e) { e.preventDefault(); });
        }

        function activeStage() {
            return svgStage && svgStage.style.display !== 'none' ? svgStage : imgStage;
        }

        function applyTransform() {
            var target = activeStage();
            if (target) target.style.transform = 'translate(' + offsetX + 'px,' + offsetY + 'px) scale(' + scale + ')';
        }

        function zoom(factor) {
            scale = Math.max(0.2, Math.min(8, scale * factor));
            applyTransform();
        }

        function reset() {
            scale = 1; offsetX = 0; offsetY = 0;
            applyTransform();
        }

        function openImage(img) {
            ensureDom();
            currentSvgXml = '';
            svgStage.style.display = 'none';
            svgStage.innerHTML = '';
            svgActions.style.display = 'none';
            imgStage.style.display = '';
            imgStage.src = img.currentSrc || img.src;
            imgStage.alt = img.alt || '';
            reset();
            overlay.classList.add('on');
        }

        function openSvg(svgEl) {
            ensureDom();
            var clone = svgEl.cloneNode(true);
            var svgNs = svgEl.namespaceURI || ('http' + '://www.w3.org/2000/svg');
            if (!clone.getAttribute('xmlns')) clone.setAttribute('xmlns', svgNs);
            currentSvgXml = new XMLSerializer().serializeToString(clone);
            imgStage.style.display = 'none';
            imgStage.removeAttribute('src');
            svgStage.innerHTML = '';
            svgStage.appendChild(clone);
            svgStage.style.display = '';
            svgActions.style.display = 'inline-flex';
            reset();
            overlay.classList.add('on');
        }

        function isOpen() {
            return !!(overlay && overlay.classList.contains('on'));
        }

        function close() {
            if (!overlay) return;
            overlay.classList.remove('on');
            imgStage.removeAttribute('src');
            imgStage.alt = '';
            svgStage.innerHTML = '';
            currentSvgXml = '';
        }

        lightboxApi = { openImage: openImage, openSvg: openSvg, close: close, isOpen: isOpen };
        window.__mdviewerLightboxClose = close;
        return lightboxApi;
    }

    function setupLightbox() {
        ensureLightboxSingleton();
        var images = root.querySelectorAll('img');
        for (var i = 0; i < images.length; i++) {
            var img = images[i];
            if (img.getAttribute('data-lb') === '1') continue;
            // 被 <a> 包着的图片（如 README 徽章链接）保留链接跳转，不强抢灯箱
            if (img.closest && img.closest('a[href]')) continue;
            img.setAttribute('data-lb', '1');
            img.classList.add('zoomable');
        }
    }

    // ───────────────────────── 标注 / 书签 ─────────────────────────

    // 文本偏移 → DOM Range 的映射：跳过脚本、样式、工具栏按钮、KaTeX MathML 与 SVG 文本节点。
    function textNodes() {
        var list = [];
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
            acceptNode: function (node) {
                var parent = node.parentNode;
                if (!parent) return NodeFilter.FILTER_REJECT;
                var tag = parent.nodeName;
                if (tag === 'SCRIPT' || tag === 'STYLE') return NodeFilter.FILTER_REJECT;
                if (parent.closest && parent.closest('.code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .heading-anchor, .annot-pop, #back-top, .katex-mathml, svg')) {
                    return NodeFilter.FILTER_REJECT;
                }
                return NodeFilter.FILTER_ACCEPT;
            }
        });
        var node;
        while ((node = walker.nextNode())) list.push(node);
        return list;
    }

    // 把 [start,end) 换算成一批 {node, from, to}
    function segments(nodes, start, end) {
        var result = [];
        var pos = 0;
        for (var i = 0; i < nodes.length; i++) {
            var len = nodes[i].nodeValue.length;
            var nodeStart = pos;
            var nodeEnd = pos + len;
            pos = nodeEnd;
            if (nodeEnd <= start) continue;
            if (nodeStart >= end) break;
            var from = Math.max(start, nodeStart) - nodeStart;
            var to = Math.min(end, nodeEnd) - nodeStart;
            if (to > from) result.push({ node: nodes[i], from: from, to: to });
        }
        return result;
    }

    function wrapSegments(list, id, kind, note, color) {
        var colorName = color || 'yellow';
        for (var i = 0; i < list.length; i++) {
            var seg = list[i];
            var node = seg.node;
            if (!node.parentNode) continue;
            try {
                var target = node;
                if (seg.to < target.nodeValue.length) target.splitText(seg.to);
                if (seg.from > 0) target = target.splitText(seg.from);

                var mark = document.createElement('mark');
                mark.className = 'annot annot-c-' + colorName + (kind === 'note' ? ' annot-note' : '');
                mark.setAttribute('data-annot', id);
                mark.setAttribute('data-color', colorName);
                if (note) mark.setAttribute('title', note);
                target.parentNode.insertBefore(mark, target);
                mark.appendChild(target);
            } catch (e) {
                // 单个节点包不上就算了，别影响其它段
            }
        }
    }

    function clearAnnotations() {
        var marks = root.querySelectorAll('mark.annot');
        if (marks.length === 0) return;
        var dirtyParents = [];
        for (var i = 0; i < marks.length; i++) {
            var mark = marks[i];
            var parent = mark.parentNode;
            if (!parent) continue;
            while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
            parent.removeChild(mark);
            if (dirtyParents.indexOf(parent) < 0) dirtyParents.push(parent);
        }
        for (var p = 0; p < dirtyParents.length; p++) {
            dirtyParents[p].normalize();
        }
    }

    var annotations = [];

    // 把一条标注的 [start,end) 重新对齐到当前 DOM。
    // 文档改过之后偏移会漂移：先用记录位置附近的同文匹配，而不是全文第一次出现。
    function nearestIndex(text, quote, hint) {
        if (!quote) return -1;
        var best = -1;
        var bestDistance = Infinity;
        var at = 0;
        while (true) {
            at = text.indexOf(quote, at);
            if (at < 0) break;
            var distance = Math.abs(at - hint);
            if (distance < bestDistance) {
                bestDistance = distance;
                best = at;
            }
            at += Math.max(1, quote.length);
        }
        return best;
    }

    function wholeText(nodes) {
        var text = '';
        for (var i = 0; i < nodes.length; i++) text += nodes[i].nodeValue;
        return text;
    }

    function applyAnnotations(items) {
        clearAnnotations();
        annotations = items || [];
        annotationsForVditor = annotations;   // Vditor 重渲染后要靠它重新套用
        if (annotations.length === 0) return;

        var nodes = textNodes();
        if (nodes.length === 0) return;
        var whole = wholeText(nodes);

        var ranges = [];
        for (var i = 0; i < annotations.length; i++) {
            var item = annotations[i];
            var start = item.start | 0;
            var end = item.end | 0;
            if (end <= start) continue;

            if (item.quote) {
                var got = whole.substring(start, end);
                if (got !== item.quote) {
                    var at = nearestIndex(whole, item.quote, start);
                    if (at < 0) continue;       // 原文找不到了就跳过，别错位到别处
                    start = at;
                    end = at + item.quote.length;
                }
            }

            if (start < 0 || end > whole.length || end <= start) continue;
            ranges.push({
                start: start,
                end: end,
                id: item.id || String(ranges.length),
                kind: item.kind,
                note: item.note,
                color: item.color || 'yellow'
            });
        }

        // 重叠的标注只保留前一条：包成嵌套 mark 会让 measureAnnotations 读错。
        // 宁可少画一条，也不画到别的词上。
        ranges.sort(function (a, b) { return a.start - b.start || b.end - a.end; });
        var accepted = [];
        var lastEnd = 0;
        for (var r = 0; r < ranges.length; r++) {
            if (ranges[r].start < lastEnd) continue;
            accepted.push(ranges[r]);
            lastEnd = ranges[r].end;
        }

        // 从后往前包：splitText 只影响后面的节点，前面区间的偏移仍然有效。
        for (var k = accepted.length - 1; k >= 0; k--) {
            var range = accepted[k];
            wrapSegments(segments(nodes, range.start, range.end), range.id, range.kind, range.note, range.color);
        }
    }

    // 加一次标注后 DOM 变了，偏移会失效。重新从 DOM 里量一遍所有 mark 的位置。
    function measureAnnotations() {
        var marks = root.querySelectorAll('mark.annot');
        if (marks.length === 0) return [];

        var nodes = textNodes();
        var result = [];
        var map = {};
        var pos = 0;

        for (var i = 0; i < nodes.length; i++) {
            var node = nodes[i];
            var len = node.nodeValue.length;
            var mark = node.parentNode && node.parentNode.closest ? node.parentNode.closest('mark.annot') : null;
            if (mark) {
                var id = mark.getAttribute('data-annot');
                if (!map[id]) {
                    map[id] = { id: id, start: pos, end: pos, quote: '', kind: 'highlight', note: mark.getAttribute('title') || '' };
                    result.push(map[id]);
                }
                map[id].end = pos + len;
                map[id].quote += node.nodeValue;
            }
            pos += len;
        }
        return result;
    }

    // 选中文字后浮出来的小工具条：高亮 / 批注 / 朗读
    var bubble = null;

    // 精确按 Range 边界换算字符区间（正确处理跨文本节点与 Element 节点上的 startOffset / endOffset，例如三击选段）
    //
    // 注意 compareBoundaryPoints 的常量语义（按 this range 相对 nodeRange 的位置返回 -1/0/1）：
    //   START_TO_START → this.start vs node.start
    //   START_TO_END   → this.end   vs node.start
    //   END_TO_END     → this.end   vs node.end
    //   END_TO_START   → this.start vs node.end
    // 跨多个文本节点选区（跨加粗 / 链接 / 段落）和边界落在元素上的选区（三击选段）
    // 都要靠这四个比较逐个文本节点求交集，只按容器相等判断会漏算成空选区。
    function selectionInfo() {
        if (irMode) return null;
        var sel = window.getSelection();
        if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;

        var range = sel.getRangeAt(0);
        if (!root.contains(range.commonAncestorContainer)) return null;

        var nodes = textNodes();
        if (nodes.length === 0) return null;

        var start = -1;
        var end = -1;
        var pos = 0;
        var nodeRange = document.createRange();

        for (var i = 0; i < nodes.length; i++) {
            var n = nodes[i];
            var len = n.nodeValue.length;
            var nStart = pos;
            var nEnd = pos + len;
            pos = nEnd;
            if (len === 0) continue;

            if (start < 0) {
                if (n === range.startContainer) {
                    start = nStart + range.startOffset;
                } else {
                    nodeRange.selectNodeContents(n);
                    // 节点与选区有交集，且选区起点不在节点内部：起点就从节点开头算起
                    if (range.compareBoundaryPoints(Range.END_TO_START, nodeRange) < 0 &&
                        range.compareBoundaryPoints(Range.START_TO_END, nodeRange) > 0) {
                        start = nStart;
                    }
                }
            }

            if (n === range.endContainer) {
                end = nStart + range.endOffset;
                break;
            }

            nodeRange.selectNodeContents(n);
            if (range.compareBoundaryPoints(Range.START_TO_END, nodeRange) <= 0) {
                // 选区终点在节点开头或之前（node.start >= range.end）
                if (end < 0) end = nStart;
                break;
            }
            if (range.compareBoundaryPoints(Range.END_TO_END, nodeRange) >= 0) {
                // 整个节点都在选区内（node.end <= range.end）
                end = nEnd;
            }
        }
        if (start < 0 || end < 0 || end <= start) return null;

        var whole = wholeText(nodes);
        var text = whole.substring(start, end);
        if (!text || !text.trim()) return null;
        if (text.length > 4000) return null;

        return { text: text, start: start, end: end, rect: range.getBoundingClientRect() };
    }
    function hideBubble() {
        if (bubble) bubble.classList.remove('on');
    }

    var annotPop = null;
    var activeAnnotId = null;

    function hideAnnotPop() {
        if (annotPop) annotPop.classList.remove('on');
        activeAnnotId = null;
    }

    function findAnnotationById(id) {
        if (!id || !annotations) return null;
        for (var i = 0; i < annotations.length; i++) {
            if (annotations[i] && annotations[i].id === id) return annotations[i];
        }
        return null;
    }

    function ensureAnnotPop() {
        if (annotPop) return annotPop;
        annotPop = document.createElement('div');
        annotPop.className = 'annot-pop';
        annotPop.setAttribute('role', 'dialog');
        annotPop.setAttribute('aria-label', '标注操作');
        document.body.appendChild(annotPop);
        annotPop.addEventListener('mousedown', function (e) { e.stopPropagation(); });
        annotPop.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('button') : null;
            if (!btn || !activeAnnotId) return;
            var act = btn.getAttribute('data-act');
            var color = btn.getAttribute('data-color');
            var cur = findAnnotationById(activeAnnotId);
            if (act === 'color' && color) {
                post('editAnnot', { act: 'color', id: activeAnnotId, color: color });
                hideAnnotPop();
            } else if (act === 'edit') {
                post('editAnnot', { act: 'edit', id: activeAnnotId });
                hideAnnotPop();
            } else if (act === 'copy') {
                var txt = cur ? (cur.note ? cur.quote + '\n批注：' + cur.note : cur.quote) : '';
                if (txt) {
                    var done = function () { post('toast', '已复制标注引文'); };
                    if (navigator.clipboard && navigator.clipboard.writeText) {
                        navigator.clipboard.writeText(txt).then(done, function () { fallbackCopy(txt, done); });
                    } else {
                        fallbackCopy(txt, done);
                    }
                }
                hideAnnotPop();
            } else if (act === 'delete') {
                post('editAnnot', { act: 'delete', id: activeAnnotId });
                hideAnnotPop();
            }
        });
        return annotPop;
    }

    function showAnnotPop(markEl) {
        var id = markEl.getAttribute('data-annot');
        if (!id) return;
        var item = findAnnotationById(id) || {
            id: id,
            quote: markEl.textContent || '',
            note: markEl.getAttribute('title') || '',
            color: markEl.getAttribute('data-color') || 'yellow'
        };
        activeAnnotId = id;
        var pop = ensureAnnotPop();
        var curColor = item.color || 'yellow';
        var colors = ['yellow', 'green', 'blue', 'pink', 'underline'];
        var swatches = '';
        for (var i = 0; i < colors.length; i++) {
            var c = colors[i];
            var activeCls = c === curColor ? ' active' : '';
            var label = c === 'underline' ? 'U' : '';
            swatches += '<button type="button" class="swatch' + activeCls + '" data-act="color" data-color="' + c + '" title="切换高亮色">' + label + '</button>';
        }
        var noteHtml = item.note ? '<div class="annot-pop-note">' + escapeHtml(item.note) + '</div>' : '';
        pop.innerHTML = noteHtml +
            '<div class="annot-pop-bar">' + swatches +
            '<span class="bubble-sep"></span>' +
            '<button type="button" class="annot-pop-btn" data-act="edit">' + (item.note ? '编辑批注' : '添加批注') + '</button>' +
            '<button type="button" class="annot-pop-btn" data-act="copy">复制</button>' +
            '<button type="button" class="annot-pop-btn danger" data-act="delete">删除</button>' +
            '</div>';

        pop.classList.add('on');
        var rect = markEl.getBoundingClientRect();
        var top = rect.bottom + 8;
        if (top + pop.offsetHeight > window.innerHeight - 10) top = rect.top - pop.offsetHeight - 8;
        top = Math.max(8, Math.min(top, window.innerHeight - pop.offsetHeight - 8));
        var left = rect.left + rect.width / 2 - pop.offsetWidth / 2;
        left = Math.max(8, Math.min(left, window.innerWidth - pop.offsetWidth - 8));
        pop.style.top = top + 'px';
        pop.style.left = left + 'px';
    }

    function ensureBubble() {
        if (bubble) return bubble;
        bubble = document.createElement('div');
        bubble.className = 'bubble';
        bubble.setAttribute('role', 'toolbar');
        bubble.setAttribute('aria-label', '划词操作');
        bubble.innerHTML =
            '<button type="button" class="swatch" data-act="highlight" data-color="yellow" title="黄色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="green" title="绿色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="blue" title="蓝色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="pink" title="粉色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="underline" title="下划线标注">U</button>' +
            '<span class="bubble-sep"></span>' +
            '<button type="button" data-act="note">批注</button>' +
            '<button type="button" data-act="copy">复制</button>' +
            '<button type="button" data-act="speak">朗读</button>';
        document.body.appendChild(bubble);

        bubble.addEventListener('mousedown', function (e) { e.preventDefault(); });
        bubble.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('button') : e.target;
            var act = btn && btn.getAttribute && btn.getAttribute('data-act');
            if (!act) return;
            var color = (btn && btn.getAttribute && btn.getAttribute('data-color')) || 'yellow';
            var info = selectionInfo();
            if (!info) { hideBubble(); return; }
            if (act === 'speak') {
                speakText(info.text);
            } else if (act === 'copy') {
                var done = function () { post('toast', '已复制选中文本'); };
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(info.text).then(done, function () { fallbackCopy(info.text, done); });
                } else {
                    fallbackCopy(info.text, done);
                }
            } else {
                post('annotate', { act: act, color: color, text: info.text, start: info.start, end: info.end });
            }
            hideBubble();
            var sel = window.getSelection();
            if (sel) sel.removeAllRanges();
        });
        return bubble;
    }

    function showBubble(rect) {
        var el = ensureBubble();
        el.classList.add('on');
        var top = rect.top - el.offsetHeight - 8;
        if (top < 8) top = rect.bottom + 8;
        // 选区跨整屏时钳制到视口内，避免气泡掉到屏幕外
        top = Math.max(8, Math.min(top, window.innerHeight - el.offsetHeight - 8));
        var left = rect.left + rect.width / 2 - el.offsetWidth / 2;
        left = Math.max(8, Math.min(left, window.innerWidth - el.offsetWidth - 8));
        el.style.top = top + 'px';
        el.style.left = left + 'px';
    }

    // ───────────────────────── 朗读 ─────────────────────────

    // pause()/resume() 在 WebView2（Chromium + Windows SAPI）上不可靠：界面已经显示
    // 「已暂停」，声音还在往下读。所以暂停的做法是取消当前 utterance，自己记住读到
    // 第几段第几个字，继续时从那里重新开口 —— 代价只是那一句会重读一遍，换来的是
    // 「按下去就一定停」。
    var speech = {
        parts: [],
        index: 0,        // 正在读第几段
        offset: 0,       // 这一段已经读到第几个字
        rate: 1,
        active: false,   // 会话还在（朗读中或暂停中）
        paused: false,
        current: null,   // 高亮着的那个元素
        seq: 0,          // 每次取消自增，用来丢弃旧 utterance 的回调
        guard: null,     // 看门狗定时器
        delayTimer: null // delayedSpeak 定时器（防 30ms 内 Stop 竞态）
    };

    // 只取「属于这个块自己」的文本：跳过子块、KaTeX MathML 与 Vditor IR 标记。
    function directText(el) {
        var out = '';
        for (var node = el.firstChild; node; node = node.nextSibling) {
            if (node.nodeType === 3) {
                out += node.nodeValue;
            } else if (node.nodeType === 1) {
                var tag = node.tagName;
                if (tag === 'UL' || tag === 'OL' || tag === 'LI' || tag === 'P' || tag === 'PRE' ||
                    tag === 'TABLE' || tag === 'BLOCKQUOTE' || tag === 'DIV' || tag === 'SECTION' || tag === 'SVG') continue;
                if (node.classList && (node.classList.contains('katex-mathml') ||
                    node.classList.contains('vditor-ir__marker') ||
                    node.classList.contains('code-toolbar'))) continue;
                out += directText(node);
            }
        }
        return out.replace(/\s+/g, ' ').trim();
    }

    function collectReadableBlocks() {
        var blocks = [];
        var nodes = root.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,th,td');
        for (var i = 0; i < nodes.length; i++) {
            var el = nodes[i];
            if (el.parentNode && el.parentNode.closest && el.parentNode.closest('pre, .mermaid')) continue;

            var text = directText(el);
            if (!text) continue;
            // 保留单字汉字标题/单元格，只跳过单个标点或数字页码
            if (text.length < 2 && !/[\u4e00-\u9fa5]/.test(text)) continue;
            blocks.push({ el: el, text: text });
        }
        return blocks;
    }

    function clearHighlight() {
        if (speech.current && speech.current.classList) speech.current.classList.remove('tts-active');
        speech.current = null;
    }

    function stopGuard() {
        if (speech.guard) {
            clearInterval(speech.guard);
            speech.guard = null;
        }
    }

    // 只清内部状态、不回报：切换文档或从头再读时用，免得状态栏闪一下「朗读结束」
    function resetSpeech() {
        stopGuard();
        if (speech.delayTimer) {
            clearTimeout(speech.delayTimer);
            speech.delayTimer = null;
        }
        speech.seq++;
        if (window.speechSynthesis) {
            try { window.speechSynthesis.cancel(); } catch (e) { }
        }
        clearHighlight();
        speech.active = false;
        speech.paused = false;
        speech.index = 0;
        speech.offset = 0;
        speech.parts = [];
    }

    function stopSpeak() {
        resetSpeech();
        post('speakState', 'stopped');
    }

    // onend 偶尔不回调（语音包坏了、引擎静默丢掉 utterance），没有兜底的话按钮会
    // 永远停在「朗读中」。每秒问一次引擎还在不在说话，连续 5 秒没动静就当读完了。
    function startGuard() {
        stopGuard();
        var idle = 0;
        speech.guard = setInterval(function () {
            if (!speech.active || speech.paused) { idle = 0; return; }
            if (window.speechSynthesis.speaking || window.speechSynthesis.pending) { idle = 0; return; }
            if (++idle >= 5) stopSpeak();
        }, 1000);
    }

    function speakFrom(index, offset) {
        if (!window.speechSynthesis) {
            post('speakState', 'unsupported');
            return;
        }
        if (!speech.parts.length) speech.parts = collectReadableBlocks();

        // 这一段已经读到尾了（或者本来就是空的），顺延到下一段
        while (index < speech.parts.length && offset >= speech.parts[index].text.length) {
            index++;
            offset = 0;
        }
        if (index >= speech.parts.length) { stopSpeak(); return; }

        var part = speech.parts[index];
        var rest = part.text.slice(offset);

        clearHighlight();
        if (part.el && part.el.classList) {
            speech.current = part.el;
            part.el.classList.add('tts-active');

            // 滚到正在读的段落，但不要打断用户自己翻页 —— 只在它离开视口时才动
            var rect = part.el.getBoundingClientRect();
            if (rect.top < 0 || rect.bottom > window.innerHeight) {
                part.el.scrollIntoView({ block: 'center', behavior: 'smooth' });
            }
        }

        var seq = speech.seq;
        var utter = new SpeechSynthesisUtterance(rest);
        utter.lang = /[\u4e00-\u9fa5]/.test(rest) ? 'zh-CN' : 'en-US';
        utter.rate = speech.rate;

        // 读到哪个字了，暂停后就从这个位置接着读。有些语音不给 boundary 事件，
        // 那就退回「整段重读」，总比从头读全文强。
        utter.onboundary = function (e) {
            if (seq !== speech.seq || speech.paused) return;
            if (e && typeof e.charIndex === 'number' && e.charIndex >= 0) {
                speech.offset = offset + e.charIndex;
            }
        };
        utter.onend = function () {
            if (seq !== speech.seq) return;                            // 被暂停或停止取消掉的旧语句
            if (!speech.active || speech.paused) return;
            speakFrom(index + 1, 0);
        };
        utter.onerror = function (e) {
            if (seq !== speech.seq) return;
            if (!speech.active || speech.paused) return;
            var why = e && e.error;
            if (why === 'canceled' || why === 'interrupted') return;    // 自己取消的，不算错
            speakFrom(index + 1, 0);                                   // 这句读不出来，跳过去别卡住
        };

        speech.index = index;
        speech.offset = offset;
        speech.active = true;
        speech.paused = false;
        try { window.speechSynthesis.speak(utter); } catch (e) { stopSpeak(); return; }
        startGuard();
        post('speakState', 'playing');
    }

    // 划词朗读：只读选中的那段，读完就结束
    function speakText(text) {
        if (!window.speechSynthesis) { post('speakState', 'unsupported'); return; }
        if (!text) return;
        resetSpeech();
        speech.parts = [{ el: null, text: text }];
        speakFrom(0, 0);
    }

    function handleSpeak(payload) {
        var action = payload && payload.action ? payload.action : 'play';
        if (payload && typeof payload.rate === 'number' && payload.rate >= 0.5 && payload.rate <= 2) {
            speech.rate = payload.rate;
        }

        if (!window.speechSynthesis) { post('speakState', 'unsupported'); return; }

        if (action === 'stop') { stopSpeak(); return; }

        if (action === 'pause') {
            if (!speech.active) { post('speakState', 'stopped'); return; }
            // 先立暂停标记再取消：cancel 之后 offset 就不会再被 boundary 更新了
            speech.paused = true;
            speech.seq++;
            stopGuard();
            try { window.speechSynthesis.cancel(); } catch (e) { }
            post('speakState', 'paused');
            return;
        }

        if (action === 'resume') {
            if (!speech.active) { delayedSpeak(0, 0); return; }
            speech.paused = false;
            delayedSpeak(speech.index, speech.offset);
            return;
        }

        // play：从头读，段落列表重新收集（改过字号、切过主题后位置会变）
        resetSpeech();
        delayedSpeak(0, 0);
    }

    // cancel() 之后马上 speak()，Chromium 有概率把新语句吞掉；隔一个 tick 再开口。
    function delayedSpeak(index, offset) {
        if (speech.delayTimer) clearTimeout(speech.delayTimer);
        var seq = speech.seq;
        speech.delayTimer = setTimeout(function () {
            speech.delayTimer = null;
            if (seq !== speech.seq || speech.paused) return;
            speakFrom(index, offset);
        }, 30);
    }

    // ───────────────────────── 进度条 + 章节回报 ─────────────────────────

    var bar = null;
    var barFill = null;
    var ticking = false;

    function makeBar() {
        bar = document.createElement('div');
        bar.id = 'readbar';
        barFill = document.createElement('i');
        bar.appendChild(barFill);
        document.body.appendChild(bar);
    }

    function scrollRatio() {
        var doc = document.documentElement;
        var max = Math.max(0, (doc.scrollHeight || 0) - window.innerHeight);
        if (max <= 0) return 0;
        return Math.min(1, Math.max(0, window.scrollY / max));
    }

    var anchorSections = null;
    var anchorHeadings = null;

    // 二分查找当前滚过阈值的最后一个标题/章节，避免长文档每帧 O(H) 强制布局读取
    function lastPassedIndex(list, threshold) {
        var lo = 0, hi = list.length - 1, ans = 0;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            if (list[mid].getBoundingClientRect().top <= threshold) {
                ans = mid;
                lo = mid + 1;
            } else {
                hi = mid - 1;
            }
        }
        return ans;
    }

    function normalizeAnchorId(id) {
        if (!id) return '';
        // Vditor Lute IR 会给标题加 ir- 前缀，剥掉以便和宿主侧栏目录对齐
        return irMode && id.indexOf('ir-') === 0 ? id.substring(3) : id;
    }

    function currentAnchor() {
        if (!anchorSections) anchorSections = document.querySelectorAll('section.epub-chapter[id]');
        var sections = anchorSections;
        if (sections.length > 0) {
            return sections[lastPassedIndex(sections, 96)].id;
        }

        if (!anchorHeadings) anchorHeadings = document.querySelectorAll('h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]');
        var headings = anchorHeadings;
        if (headings.length === 0) return '';
        return normalizeAnchorId(headings[lastPassedIndex(headings, 80)].id);
    }

    var lastRatioPost = 0;
    var lastRatioValue = -1;
    var lastAnchor = null;
    var ratioFlushTimer = null;

    function postScrollRatio(ratio) {
        lastRatioPost = Date.now();
        lastRatioValue = ratio;
        var docId = (document.body && document.body.getAttribute('data-doc-id')) || '';
        post('scrollRatio', docId + '|' + ratio.toFixed(4));
    }

    function onScroll() {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(function () {
            var ratio = scrollRatio();
            if (barFill) {
                barFill.style.width = (ratio * 100).toFixed(2) + '%';
                if (bar) bar.classList.toggle('on', ratio > 0.005);
            }
            if (backTopBtn) {
                backTopBtn.classList.toggle('on', (window.scrollY || 0) > Math.max(480, window.innerHeight * 1.4));
            }
            hideBubble();   // 选区气泡是 fixed 定位，滚动后必须收掉
            hideAnnotPop();

            var anchor = currentAnchor();
            if (anchor !== lastAnchor) {
                lastAnchor = anchor;
                post('heading', anchor);
            }

            // 宿主关窗时要用「最后一次读到的位置」同步落盘：前缘节流 + 尾缘补发
            var now = Date.now();
            if (Math.abs(ratio - lastRatioValue) > 0.002) {
                if (now - lastRatioPost > 700) {
                    clearTimeout(ratioFlushTimer);
                    ratioFlushTimer = null;
                    postScrollRatio(ratio);
                } else if (!ratioFlushTimer) {
                    ratioFlushTimer = setTimeout(function () {
                        ratioFlushTimer = null;
                        postScrollRatio(scrollRatio());
                    }, 720);
                }
            }
            if (splitMode) syncScrollFromPage();
            ticking = false;
        });
    }

    // ───────────────────────── 宿主指令 ─────────────────────────

    function applyTheme(payload) {
        // 新协议：{ id: 'nord', mode: 'dark' }；旧协议：直接给 'dark' / 'light'
        var id = null;
        var mode = null;

        if (typeof payload === 'string') {
            mode = payload.toLowerCase() === 'dark' ? 'dark' : 'light';
            id = mode === 'dark' ? 'github-dark' : 'github-light';
        } else if (payload && typeof payload === 'object') {
            id = payload.id;
            mode = payload.mode;
        }
        if (!id) return;
        if (mode !== 'dark' && mode !== 'light') mode = 'light';

        // 主题变量写在 <html> 上（body 继承），data-mode 决定 color-scheme。
        // 两个元素都设一份，方便以后给 body 单独做差异化。
        var el = document.documentElement;
        el.setAttribute('data-theme', String(id));
        el.setAttribute('data-mode', mode);

        if (document.body) {
            document.body.setAttribute('data-theme', String(id));
            document.body.setAttribute('data-mode', mode);
        }
        applyVditorTheme();

        // 图表是按主题配色画出来的 SVG，换主题要按 data-src 重画一遍。
        // 注意不能只找 `pre > code`：第一次渲染后代码块已经被换成 div.mermaid 了。
        if (root.querySelector('div.mermaid[data-src]')) {
            rerenderMermaid();
        }
    }

    function applyFonts(payload) {
        if (!payload) return;
        var body = document.body;
        if (!body) return;
        set('--font-body', payload.body);
        set('--font-code', payload.code);
        set('--font-heading', payload.heading);

        function set(name, value) {
            if (value === undefined) return;
            // 宿主清空字体时发 null 或 ""，都应立即移除内联变量让主题字体生效
            if (value === null || String(value).length === 0) body.style.removeProperty(name);
            else body.style.setProperty(name, String(value));
        }
    }

    function scrollToAnchor(id, smooth) {
        if (!id) return;
        var key = String(id);
        var target = document.getElementById(key) || (irMode ? document.getElementById('ir-' + key) : null);
        if (!target) return;
        var distance = Math.abs(target.getBoundingClientRect().top);
        // 长距离跳转用 smooth 要等好几秒，直接瞬移更符合直觉
        var behavior = (smooth && distance < window.innerHeight * 3) ? 'smooth' : 'auto';
        target.scrollIntoView({ behavior: behavior, block: 'start' });
    }

    // 恢复阅读位置：图片陆续加载会让 scrollHeight 变化，隔一小会儿再校一次。
    // 但用户一旦自己滚了（滚轮 / 触摸 / 键盘 / 拖滚动条），后面的校正必须放弃，
    // 否则会出现「我往下滚，它又把我拽回去」。
    var restoreTimers = [];
    var restoreDetach = null;

    function cancelRestore() {
        for (var i = 0; i < restoreTimers.length; i++) clearTimeout(restoreTimers[i]);
        restoreTimers = [];
        if (restoreDetach) {
            var detach = restoreDetach;
            restoreDetach = null;
            detach();
        }
    }

    function restoreScroll(y, ratio) {
        cancelRestore();

        var expectedTop = -1;
        var apply = function () {
            var doc = document.documentElement;
            var max = Math.max(0, (doc.scrollHeight || 0) - window.innerHeight);
            var top = 0;
            if (y > 0) top = y;
            else if (ratio > 0) top = ratio * max;
            expectedTop = Math.min(top, max);
            window.scrollTo(0, expectedTop);
            if (editing) syncScrollFromPage();
        };

        apply();
        restoreTimers.push(setTimeout(apply, 260));
        restoreTimers.push(setTimeout(function () {
            apply();
            // 最后一次校正结束后主动卸载 5 个临时监听器，不再永久挂在 window 上
            if (restoreDetach) {
                var d = restoreDetach;
                restoreDetach = null;
                d();
            }
        }, 900));

        var stop = function () {
            for (var i = 0; i < restoreTimers.length; i++) clearTimeout(restoreTimers[i]);
            restoreTimers = [];
            var detach = restoreDetach;
            restoreDetach = null;
            if (detach) detach();
        };
        var detach = function () {
            window.removeEventListener('wheel', stop);
            window.removeEventListener('touchstart', stop);
            window.removeEventListener('keydown', stop);
            window.removeEventListener('mousedown', stop);
            window.removeEventListener('scroll', onScrollCheck);
        };
        // 用户拖滚动条 / 用脚本滚走时不会触发 wheel，只能看滚动位置有没有偏离我们设的目标
        var onScrollCheck = function () {
            if (expectedTop >= 0 && Math.abs(window.scrollY - expectedTop) > 8) stop();
        };
        restoreDetach = detach;

        window.addEventListener('wheel', stop, { passive: true });
        window.addEventListener('touchstart', stop, { passive: true });
        window.addEventListener('keydown', stop);
        window.addEventListener('mousedown', stop);
        window.addEventListener('scroll', onScrollCheck, { passive: true });
    }

    // 正文栏宽度：>0 = 限制在这么多 px（阅读舒适），0 = 铺满窗口（宽屏，给多列表格用）。
    function setContentWidth(width) {
        var body = document.body;
        if (!body) return;
        body.style.setProperty('--content-width', width > 0 ? width + 'px' : 'none');
        if (width > 0) {
            if (body.classList.contains('wide')) body.classList.remove('wide');
        } else if (!body.classList.contains('wide')) {
            body.classList.add('wide');
        }
    }

    // 无干扰模式：宿主把工具栏和状态栏藏起来后，正文两侧留白可以再收一点。
    // 宿主发的是字符串 "1"/"0"，不能直接 !!on —— "0" 是真值。
    function setZen(on) {
        var enabled = on === true || on === 1 || on === '1' || on === 'true';
        document.body.classList.toggle('zen', enabled);
    }

    // ───────────────────────── 专注段落 ─────────────────────────

    function setFocusReading(on) {
        var enabled = on === true || on === 1 || on === '1' || on === 'true';
        document.body.classList.toggle('focus-reading', enabled && !splitMode && !irMode);
    }

    // 反向链接固定追加在正文末尾；重渲染/换文档时由新页面自然替换。
    function applyBacklinks(html) {
        var old = document.getElementById('wiki-backlinks');
        if (old && old.parentNode) old.parentNode.removeChild(old);
        if (!html || irMode) return;

        var holder = document.createElement('div');
        holder.innerHTML = String(html);
        var section = holder.querySelector('#wiki-backlinks') || holder.firstElementChild;
        if (section) root.appendChild(section);
    }

    // ───────────────────────── 自动滚动 ─────────────────────────

    var autoScrollSpeed = 0;
    var autoScrollRaf = 0;
    var autoScrollLast = 0;

    function stopAutoScroll(notify) {
        autoScrollSpeed = 0;
        if (autoScrollRaf) {
            try { cancelAnimationFrame(autoScrollRaf); } catch (e) { }
        }
        autoScrollRaf = 0;
        autoScrollLast = 0;
        document.body.classList.remove('auto-scrolling');
        if (notify) post('autoScrollEnded', 'stopped');
    }

    function autoScrollTick(ts) {
        if (!autoScrollSpeed) return;
        if (!autoScrollLast) autoScrollLast = ts;
        var dt = Math.min(80, Math.max(0, ts - autoScrollLast));
        autoScrollLast = ts;

        var maxY = Math.max(0, (document.documentElement.scrollHeight || 0) - window.innerHeight);
        var next = (window.scrollY || 0) + autoScrollSpeed * 28 * dt / 1000;
        if (next >= maxY - 1) {
            window.scrollTo(0, maxY);
            stopAutoScroll(true);
            return;
        }
        window.scrollTo(0, next);
        autoScrollRaf = requestAnimationFrame(autoScrollTick);
    }

    function setAutoScroll(speed) {
        var value = parseInt(speed, 10);
        if (!isFinite(value) || value < 0 || value > 3) value = 0;

        if (autoScrollRaf) {
            try { cancelAnimationFrame(autoScrollRaf); } catch (e) { }
        }
        autoScrollRaf = 0;
        autoScrollLast = 0;
        autoScrollSpeed = value;
        document.body.classList.toggle('auto-scrolling', value > 0);
        if (value > 0) autoScrollRaf = requestAnimationFrame(autoScrollTick);
        post('autoScrollState', String(value));
    }

    // 用户自己滚动/按键时立即让位，不要和读者的手抢滚动条。
    window.addEventListener('wheel', function () {
        if (autoScrollSpeed > 0) stopAutoScroll(true);
    }, { passive: true });
    window.addEventListener('touchstart', function () {
        if (autoScrollSpeed > 0) stopAutoScroll(true);
    }, { passive: true });
    window.addEventListener('keydown', function (e) {
        if (autoScrollSpeed > 0 && e.key !== 'F11') stopAutoScroll(true);
    }, true);

    // ───────────────────────── 幻灯片演示 ─────────────────────────

    var slideshowEl = null;
    var slideshowStage = null;
    var slideshowCounter = null;
    var slideshowGroups = [];
    var slideIndex = 0;
    var slideshowOpen = false;

    function splitSlideNodes() {
        var children = Array.prototype.slice.call(root.children);
        var explicit = false;
        for (var i = 0; i < children.length; i++) {
            if (children[i].tagName === 'HR') { explicit = true; break; }
        }

        var groups = [];
        var current = [];
        function flush() {
            if (current.length > 0) {
                var hasContent = false;
                for (var k = 0; k < current.length; k++) {
                    var el = current[k];
                    if (el.tagName === 'HR') continue;
                    if ((el.textContent || '').trim().length > 0 ||
                        (el.querySelector && el.querySelector('img, table, pre, svg'))) {
                        hasContent = true;
                        break;
                    }
                }
                if (hasContent) groups.push(current);
            }
            current = [];
        }

        for (var n = 0; n < children.length; n++) {
            var node = children[n];
            if (explicit && node.tagName === 'HR') { flush(); continue; }
            if (!explicit && /^H[12]$/.test(node.tagName) && current.length > 0) flush();
            current.push(node);
        }
        flush();
        return groups;
    }

    function renderSlide() {
        if (!slideshowStage) return;
        slideshowStage.innerHTML = '';
        var group = slideshowGroups[slideIndex] || [];
        for (var i = 0; i < group.length; i++) {
            slideshowStage.appendChild(group[i].cloneNode(true));
        }
        if (slideshowCounter) {
            slideshowCounter.textContent = (slideIndex + 1) + ' / ' + slideshowGroups.length;
        }
    }

    function nextSlide() {
        if (!slideshowOpen || slideIndex >= slideshowGroups.length - 1) return;
        slideIndex++;
        renderSlide();
    }

    function prevSlide() {
        if (!slideshowOpen || slideIndex <= 0) return;
        slideIndex--;
        renderSlide();
    }

    function closeSlideshow(silent) {
        if (!slideshowOpen) return;
        slideshowOpen = false;
        document.body.classList.remove('slideshow-open');
        if (slideshowEl && slideshowEl.parentNode) slideshowEl.parentNode.removeChild(slideshowEl);
        slideshowEl = null;
        slideshowStage = null;
        slideshowCounter = null;
        slideshowGroups = [];
        if (!silent) post('slideshowClosed', '');
    }

    function startSlideshow() {
        if (slideshowOpen) return;
        var groups = splitSlideNodes();
        if (groups.length === 0) {
            post('notice', '当前文档没有可放映的内容');
            post('slideshowClosed', '');
            return;
        }

        slideshowGroups = groups;
        slideIndex = 0;
        slideshowEl = document.createElement('div');
        slideshowEl.id = 'slideshow';
        slideshowEl.className = 'mdv-no-export';
        slideshowEl.innerHTML =
            '<div class="slideshow-stage"></div>' +
            '<div class="slideshow-bar">' +
            '<button type="button" class="slideshow-prev" aria-label="上一页">‹</button>' +
            '<span class="slideshow-count"></span>' +
            '<button type="button" class="slideshow-next" aria-label="下一页">›</button>' +
            '<button type="button" class="slideshow-close">退出 Esc</button>' +
            '</div>';
        slideshowStage = slideshowEl.querySelector('.slideshow-stage');
        slideshowCounter = slideshowEl.querySelector('.slideshow-count');
        slideshowEl.querySelector('.slideshow-prev').addEventListener('click', prevSlide);
        slideshowEl.querySelector('.slideshow-next').addEventListener('click', nextSlide);
        slideshowEl.querySelector('.slideshow-close').addEventListener('click', closeSlideshow);
        document.body.appendChild(slideshowEl);
        slideshowOpen = true;
        document.body.classList.add('slideshow-open');
        renderSlide();
        post('slideshowState', 'open');
    }

    function handleSlideshowKey(e) {
        if (!slideshowOpen) return false;
        var key = e.key;
        if (key === 'Escape') { closeSlideshow(); e.preventDefault(); return true; }
        if (key === 'ArrowRight' || key === ' ' || key === 'PageDown') { nextSlide(); e.preventDefault(); return true; }
        if (key === 'ArrowLeft' || key === 'PageUp') { prevSlide(); e.preventDefault(); return true; }
        if (key === 'Home') { slideIndex = 0; renderSlide(); e.preventDefault(); return true; }
        if (key === 'End') { slideIndex = slideshowGroups.length - 1; renderSlide(); e.preventDefault(); return true; }
        return true; // 放映期间吞掉其它快捷键，避免误触
    }

    // ───────────────────────── 跳转到行（Ctrl+G） ─────────────────────────

    var gotoPanel = null;
    var gotoInput = null;
    var gotoTotalLines = 0;

    function makeGotoPanel() {
        if (exporting || gotoPanel) return;
        gotoPanel = document.createElement('div');
        gotoPanel.id = 'goto-panel';
        gotoPanel.hidden = true;
        gotoPanel.innerHTML =
            '<label for="goto-input">跳转到行</label>' +
            '<input id="goto-input" type="text" inputmode="numeric" autocomplete="off" spellcheck="false" placeholder="行号">' +
            '<button type="button" class="primary" id="goto-go">跳转</button>' +
            '<button type="button" id="goto-cancel">取消</button>';
        gotoInput = gotoPanel.querySelector('#goto-input');
        gotoPanel.querySelector('#goto-go').addEventListener('click', function () {
            jumpToLine(gotoInput.value);
        });
        gotoPanel.querySelector('#goto-cancel').addEventListener('click', closeGotoPanel);
        gotoInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                e.stopPropagation();
                jumpToLine(gotoInput.value);
            } else if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                closeGotoPanel();
            }
        });
        document.addEventListener('mousedown', function (e) {
            if (gotoPanel && !gotoPanel.hidden && !gotoPanel.contains(e.target)) closeGotoPanel();
        });
        document.body.appendChild(gotoPanel);
    }

    function openGotoPanel(payload) {
        if (exporting) return;
        makeGotoPanel();
        if (!gotoPanel) return;

        var total = payload && typeof payload === 'object'
            ? parseInt(payload.totalLines, 10)
            : NaN;
        gotoTotalLines = isFinite(total) && total > 0 ? total : 0;

        var line = 1;
        if (sourceBox) {
            var pos = sourceBox.selectionStart || 0;
            line = 1;
            for (var i = 0; i < pos && i < sourceBox.value.length; i++) {
                if (sourceBox.value.charCodeAt(i) === 10) line++;
            }
        }
        gotoPanel.hidden = false;
        gotoInput.value = String(line);
        setTimeout(function () {
            try { gotoInput.focus(); gotoInput.select(); } catch (e) { }
        }, 0);
    }

    function closeGotoPanel() {
        if (gotoPanel) gotoPanel.hidden = true;
    }

    // 阅读态：找源码行号不大于目标行的最后一个块，滚过去并闪一下。
    function scrollPreviewToLine(oneBasedLine) {
        var targetLine = Math.max(0, oneBasedLine - 1);
        var nodes = root.querySelectorAll('[data-source-line]');
        var best = null;
        var bestLine = -1;
        for (var i = 0; i < nodes.length; i++) {
            var line = parseInt(nodes[i].getAttribute('data-source-line'), 10);
            if (!isFinite(line) || line > targetLine) continue;
            if (line >= bestLine) { best = nodes[i]; bestLine = line; }
        }
        if (!best) return false;

        var top = best.getBoundingClientRect().top + (window.scrollY || 0) - 24;
        window.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
        best.classList.remove('mdv-goto-flash');
        void best.offsetWidth;
        best.classList.add('mdv-goto-flash');
        setTimeout(function () { best.classList.remove('mdv-goto-flash'); }, 1200);
        return true;
    }

    function jumpToLine(raw) {
        var line = parseInt(String(raw == null ? '' : raw).replace(/[^0-9]/g, ''), 10);
        if (!isFinite(line) || line < 1) {
            post('notice', '请输入有效的行号');
            return;
        }

        if (splitMode && sourceBox) {
            var text = sourceBox.value || '';
            var current = 1;
            var pos = 0;
            for (var i = 0; i < text.length && current < line; i++) {
                if (text.charCodeAt(i) === 10) { current++; pos = i + 1; }
            }
            if (current < line) pos = text.length;
            try {
                sourceBox.focus();
                sourceBox.setSelectionRange(pos, pos);
            } catch (e) { }
            var lineHeight = parseFloat(window.getComputedStyle(sourceBox).lineHeight) || 21;
            sourceBox.scrollTop = Math.max(0, (line - 1) * lineHeight - sourceBox.clientHeight / 3);
            scrollPreviewToLine(line);
        } else if (!scrollPreviewToLine(line)) {
            // 阅读态没有 data-source-line：按总行数把目标行折算成滚动比例，仍可大致直达。
            if (gotoTotalLines > 1) {
                var ratio = Math.max(0, Math.min(1, (line - 1) / (gotoTotalLines - 1)));
                var maxY = Math.max(0, (document.documentElement.scrollHeight || 0) - window.innerHeight);
                window.scrollTo({ top: ratio * maxY, behavior: 'smooth' });
            } else {
                post('notice', '当前模式没有行号锚点：请切到分屏编辑后再跳转');
            }
        }

        closeGotoPanel();
    }

    // ───────────────────────── 单壳页复用（热切文档不重新 Navigate） ─────────────────────────

    function resetTransientDocState() {
        docGen++;
        cancelRestore();
        stopAutoScroll(false);
        closeSlideshow(true);
        resetSpeech();
        hideBubble();
        hideAnnotPop();
        closeGotoPanel();
        if (lightboxApi && lightboxApi.isOpen()) lightboxApi.close();
        if (ratioFlushTimer) {
            clearTimeout(ratioFlushTimer);
            ratioFlushTimer = null;
        }
        anchorSections = null;
        anchorHeadings = null;
        lastAnchor = null;
        lastRatioValue = -1;
        lastRatioPost = 0;
        readySent = false;
        annotations = [];
        annotationsForVditor = [];
        var oldBacklinks = document.getElementById('wiki-backlinks');
        if (oldBacklinks && oldBacklinks.parentNode) oldBacklinks.parentNode.removeChild(oldBacklinks);
    }

    function clearDocument() {
        if (editing || exporting) return;
        resetTransientDocState();
        root.innerHTML = '';
        window.scrollTo(0, 0);
        if (barFill) barFill.style.width = '0%';
        if (bar) bar.classList.remove('on');
        if (backTopBtn) backTopBtn.classList.remove('on');
    }

    function swapDocument(payload) {
        if (editing || exporting) return;
        var data = payload || {};
        if (typeof data === 'string') {
            try { data = JSON.parse(data) || {}; } catch (err) { data = {}; }
        }

        resetTransientDocState();
        var gen = docGen;

        if (data.title != null) document.title = String(data.title || 'Markdown');
        if (document.body) {
            document.body.setAttribute('data-doc-id', String(data.docId == null ? '' : data.docId));
            if (typeof data.wide === 'boolean') {
                document.body.classList.toggle('wide', data.wide);
            }
        }

        root.innerHTML = String(data.bodyHtml == null ? '' : data.bodyHtml);
        window.scrollTo(0, 0);
        if (barFill) barFill.style.width = '0%';
        if (bar) bar.classList.remove('on');
        if (backTopBtn) backTopBtn.classList.remove('on');

        var hasVendor = !!vendorBaseUrl();
        var needMath = hasVendor && !window.katex && (!!data.needMath || !!root.querySelector('.math'));
        var needMermaid = hasVendor && !window.mermaid && (!!data.needMermaid || !!root.querySelector('pre > code.language-mermaid, pre > code.lang-mermaid'));
        var needHljs = hasVendor && !window.hljs && (!!data.needHighlight || !!root.querySelector('pre > code[class*="language-"], pre > code[class*="lang-"]'));
        var pending = [];

        if (needMath) {
            loadVendorCss(['vditor', 'dist', 'js', 'katex', 'katex.min.css'].join('/'));
            pending.push(
                loadVendorScript(['vditor', 'dist', 'js', 'katex', 'katex' + '.min.js'].join('/')).then(function () {
                    if (gen === docGen) renderMath();
                })
            );
        } else {
            renderMath();
        }

        setupCodeBlocks();
        if (needHljs) {
            loadVendorScript(['vditor', 'dist', 'js', 'highlight.js', 'highlight' + '.min.js'].join('/')).then(function (ok) {
                if (ok && gen === docGen) setupCodeBlocks();
            });
        }

        setupHeadingAnchors();

        if (needMermaid) {
            pending.push(
                loadVendorScript(['mermaid', 'mermaid' + '.min.js'].join('/')).then(function () {
                    if (gen === docGen) return renderMermaid();
                })
            );
        } else {
            var mermaidReady = renderMermaid();
            if (mermaidReady && typeof mermaidReady.then === 'function') pending.push(mermaidReady);
        }

        wrapTables();
        markFailedImages();
        setupLightbox();
        onScroll();

        if (pending.length > 0) {
            Promise.all(pending).then(
                function () { if (gen === docGen) notifyReady(); },
                function () { if (gen === docGen) notifyReady(); }
            );
        } else {
            notifyReady();
        }
    }

    function listenHost() {
        if (!window.chrome || !window.chrome.webview) return;
        window.chrome.webview.addEventListener('message', function (e) {
            var msg = e.data || {};
            var payload = msg.payload;
            if (msg.kind === 'swapDoc') {
                swapDocument(payload);
            } else if (msg.kind === 'clearDoc') {
                clearDocument();
            } else if (msg.kind === 'fontSize') {
                var size = parseInt(payload, 10);
                if (size >= 12 && size <= 32) {
                    document.documentElement.style.setProperty('--md-font-size', size + 'px');
                    document.body.style.setProperty('--md-font-size', size + 'px');
                }
            } else if (msg.kind === 'theme') {
                // 切主题只换 html 上的 data-theme，不重新渲染整页，滚动位置才不会跳回顶部
                applyTheme(payload);
            } else if (msg.kind === 'fonts') {
                applyFonts(payload);
            } else if (msg.kind === 'typography') {
                var tp = payload || {};
                if (typeof tp === 'string') {
                    try { tp = JSON.parse(tp) || {}; } catch (err) { tp = {}; }
                }
                if (document.body) {
                    if (isFinite(Number(tp.lineHeight)) && Number(tp.lineHeight) >= 1.3 && Number(tp.lineHeight) <= 2.2) {
                        document.body.style.setProperty('--line-height', Number(tp.lineHeight).toFixed(2));
                    }
                    if (isFinite(Number(tp.paraSpacing)) && Number(tp.paraSpacing) >= 0.5 && Number(tp.paraSpacing) <= 2.0) {
                        document.body.style.setProperty('--para-spacing', Number(tp.paraSpacing).toFixed(2) + 'em');
                    }
                    if (typeof tp.cjkAutoSpace === 'boolean') {
                        document.body.classList.toggle('cjk-autospace', tp.cjkAutoSpace);
                    }
                    if (typeof tp.codeLineNumbers === 'boolean') {
                        document.body.classList.toggle('code-line-numbers', tp.codeLineNumbers);
                        if (tp.codeLineNumbers) ensureAllCodeLineNumbers();
                    }
                }
            } else if (msg.kind === 'width') {
                var width = parseInt(payload, 10);
                if (width >= 0) setContentWidth(width);
            } else if (msg.kind === 'scrollTo') {
                scrollToAnchor(payload, true);
            } else if (msg.kind === 'scrollTop') {
                window.scrollTo({ top: 0, behavior: 'smooth' });
            } else if (msg.kind === 'restore') {
                var data = payload || {};
                // 兼容旧协议：payload 被二次序列化成字符串时，先解一层
                if (typeof data === 'string') {
                    try { data = JSON.parse(data) || {}; } catch (e) { data = {}; }
                }
                restoreScroll(Number(data.y) || 0, Number(data.ratio) || 0);
            } else if (msg.kind === 'zen') {
                setZen(payload);
            } else if (msg.kind === 'focusReading') {
                setFocusReading(payload);
            } else if (msg.kind === 'autoScroll') {
                setAutoScroll(payload);
            } else if (msg.kind === 'slideshow') {
                if (String(payload || '') === 'stop') closeSlideshow();
                else startSlideshow();
            } else if (msg.kind === 'setSourceText') {
                setSourceText(payload);
            } else if (msg.kind === 'gotoLine') {
                openGotoPanel(payload);
            } else if (msg.kind === 'backlinks') {
                applyBacklinks(payload);
            } else if (msg.kind === 'annotations') {
                annotationsForVditor = payload || [];
                // 编辑态（IR）不向 contenteditable 注入 <mark>，防止打断输入与污染源码
                if (!irMode) applyAnnotations(annotationsForVditor);
            } else if (msg.kind === 'speak') {
                handleSpeak(payload);
            } else if (msg.kind === 'scrollY') {
                window.scrollTo({ top: Number(payload) || 0, behavior: 'auto' });
            } else if (msg.kind === 'insertText') {
                insertAtCursor(payload);
            } else if (msg.kind === 'replaceAssetLinks') {
                replaceAssetLinksInEditor(payload);
            } else if (msg.kind === 'previewHtml') {
                applyPreviewHtml(payload);
            } else if (msg.kind === 'splitRatio') {
                var text = String(payload || '');
                var ratio = text.indexOf('%') >= 0 ? parseFloat(text) / 100 : Number(text);
                if (isFinite(ratio) && ratio >= 0.2 && ratio <= 0.8) {
                    document.body.style.setProperty('--split-ratio', (ratio * 100).toFixed(2) + '%');
                }
            }
        });
    }

    // 宿主通过 ExecuteScriptAsync 调这里
    window.__mdviewer = {
        getScroll: function () {
            return JSON.stringify({
                y: window.scrollY || 0,
                ratio: scrollRatio(),
                height: (document.documentElement || {}).scrollHeight || 0,
                anchor: currentAnchor()
            });
        },
        // 编辑态：IR 模式保存/切换前实时从 Vditor 读取最新源码，不丢最后 120ms 防抖内的输入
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
        // 复制为富文本（带内联核心排版样式），可直接贴到 Word / 飞书 / 邮件 / 公众号
        copyRichHtml: function () {
            var sourceEl = document.querySelector('#vditor .vditor-reset') || root;
            if (!sourceEl) return '';
            var clone = sourceEl.cloneNode(true);
            var junk = clone.querySelectorAll(
                'script, .code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .heading-anchor, .annot-pop, #back-top, .bubble, .vditor-ir__marker, .vditor-toolbar, .vditor-counter, .vditor-resize, .vditor-panel, .vditor-tip, .vditor-devtools, .katex-mathml');
            for (var i = 0; i < junk.length; i++) {
                if (junk[i].parentNode) junk[i].parentNode.removeChild(junk[i]);
            }
            var s = getComputedStyle(document.documentElement);
            var fg = (s.getPropertyValue('--fg') || '#1F2328').trim();
            var accent = (s.getPropertyValue('--accent') || '#0969DA').trim();
            var codeBg = (s.getPropertyValue('--code-bg') || '#F6F8FA').trim();
            var line = (s.getPropertyValue('--line') || '#D8DEE4').trim();
            var quoteBg = (s.getPropertyValue('--quote-bg') || '#F6F8FA').trim();

            var pres = clone.querySelectorAll('pre');
            for (var p = 0; p < pres.length; p++) {
                pres[p].setAttribute('style', 'background:' + codeBg + ';border:1px solid ' + line + ';border-radius:6px;padding:12px 14px;overflow-x:auto;font-family:Consolas,monospace;font-size:13px;line-height:1.55;');
            }
            var bqs = clone.querySelectorAll('blockquote');
            for (var b = 0; b < bqs.length; b++) {
                bqs[b].setAttribute('style', 'margin:12px 0;padding:10px 14px;border-left:4px solid ' + accent + ';background:' + quoteBg + ';color:' + fg + ';');
            }
            var tables = clone.querySelectorAll('table');
            for (var t = 0; t < tables.length; t++) {
                tables[t].setAttribute('style', 'border-collapse:collapse;width:100%;margin:12px 0;font-size:14px;');
            }
            var cells = clone.querySelectorAll('th, td');
            for (var c = 0; c < cells.length; c++) {
                cells[c].setAttribute('style', 'border:1px solid ' + line + ';padding:6px 10px;text-align:left;');
            }
            return '<div style="font-family:\'Microsoft YaHei UI\',sans-serif;font-size:15px;line-height:1.72;color:' + fg + ';">'
                + clone.innerHTML + '</div>';
        },
        // 导出 HTML：直接快照当前已经渲染好的 DOM —— 公式是 KaTeX 生成的节点、
        // 图表是内联 SVG、代码是 hljs 着色后的 span，不再依赖任何外部脚本。
        exportHtml: function (epubRoot) {
            var clone = document.documentElement.cloneNode(true);

            // IR：去掉编辑态壳与 Markdown 源码标记，保留 .vditor-ir__preview（代码块/公式/Mermaid 的渲染结果）
            var vditorClone = clone.querySelector('#vditor');
            if (vditorClone) {
                var content = vditorClone.querySelector('.vditor-reset') || vditorClone;
                var clean = content.cloneNode(true);
                var editorOnly = clean.querySelectorAll(
                    '.vditor-ir__marker, .vditor-toolbar, .vditor-counter, .vditor-resize, .vditor-panel, .vditor-tip, .vditor-devtools');
                for (var j = 0; j < editorOnly.length; j++) {
                    if (editorOnly[j].parentNode) editorOnly[j].parentNode.removeChild(editorOnly[j]);
                }
                var editables = clean.querySelectorAll('[contenteditable]');
                for (var k = 0; k < editables.length; k++) editables[k].removeAttribute('contenteditable');
                vditorClone.className = 'markdown-body';
                vditorClone.innerHTML = clean.innerHTML;
            }

            var junk = clone.querySelectorAll(
                'script, link[rel="stylesheet"], .bubble, .annot-pop, #readbar, #back-top, #goto-panel, #slideshow, #wiki-backlinks, .heading-anchor, .code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .lightbox, .source-pane, #split-grip, .ir-tip, #source.ir-source, #source.ir-fallback-source');
            for (var i = 0; i < junk.length; i++) {
                if (junk[i].parentNode) junk[i].parentNode.removeChild(junk[i]);
            }

            // 清理朗读态高亮与只在交互环境里有效的鼠标样式/提示
            var ttsNodes = clone.querySelectorAll('.tts-active');
            for (var t = 0; t < ttsNodes.length; t++) ttsNodes[t].classList.remove('tts-active');
            var zoomables = clone.querySelectorAll('img.zoomable');
            for (var z = 0; z < zoomables.length; z++) zoomables[z].classList.remove('zoomable');
            var sortables = clone.querySelectorAll('th.sortable');
            for (var s = 0; s < sortables.length; s++) {
                sortables[s].classList.remove('sortable');
                sortables[s].removeAttribute('data-sort');
                sortables[s].removeAttribute('title');
                sortables[s].removeAttribute('tabindex');
                sortables[s].removeAttribute('aria-sort');
            }

            // 导出页要能离线打开，但不能再把事件处理/脚本带回来。
            // 保留最小 CSP：img-src 必须显式放行 file:，否则本地相对图片和 EPUB 图片在浏览器直接打开会被挡。
            var csp = clone.querySelector('meta[http-equiv="Content-Security-Policy"]');
            if (!csp) {
                csp = document.createElement('meta');
                csp.setAttribute('http-equiv', 'Content-Security-Policy');
                var head = clone.querySelector('head');
                if (head) head.insertBefore(csp, head.firstChild);
            }
            if (csp) {
                csp.setAttribute('content',
                    "default-src 'none'; img-src * data: file:; style-src 'unsafe-inline'; font-src data: https: file:; script-src 'none'");
            }

            var nonced = clone.querySelectorAll('[nonce]');
            for (var n = 0; n < nonced.length; n++) nonced[n].removeAttribute('nonce');

            var mdHost = /^https:\/\/md(?:\d+|-doc)\.local\//i;
            var epubHost = /^https:\/\/epub\d+\.local\//i;
            var elements = clone.querySelectorAll('[src], [href]');
            for (var e = 0; e < elements.length; e++) {
                var el = elements[e];
                for (var a = 0; a < 2; a++) {
                    var attr = a === 0 ? 'src' : 'href';
                    var value = el.getAttribute(attr);
                    if (!value) continue;
                    try {
                        if (mdHost.test(value)) {
                            var rel = value.replace(mdHost, '')
                                .replace(/\?_mdv=[^&#]*(?=&)/i, '?')
                                .replace(/[?&]_mdv=[^&#]*/i, '');
                            el.setAttribute(attr, decodeURIComponent(rel));
                        } else if (epubRoot && epubHost.test(value)) {
                            el.setAttribute(attr, epubRoot + decodeURIComponent(value.replace(epubHost, '')));
                        }
                    } catch (err) {
                        // 路径里有过奇怪的 % 就保持原样
                    }
                }
            }

            var body = clone.querySelector('body');
            if (body) {
                body.classList.remove('zen', 'capturing', 'tts-active', 'mode-split', 'mode-ir', 'focus-reading', 'slideshow-open');
                body.classList.add('for-export');
            }

            return '<!DOCTYPE html>\n' + clone.outerHTML;
        }
    };

    // 把页面里的按键翻译成宿主命令。注意：必须校验 !alt 防止误劫持欧洲/国际键盘的 AltGr（Ctrl+Alt）。
    function shortcutAction(e) {
        if (e.isComposing) return null;
        var ctrl = e.ctrlKey || e.metaKey;
        var shift = e.shiftKey;
        var alt = e.altKey;
        var key = e.key;

        // IR 编辑里 Ctrl+Enter 留给编辑器；Esc 在灯箱或无干扰开启时仍允许退出
        if (vditor && key === 'Enter' && ctrl && !alt) return null;
        if (vditor && key === 'Escape') {
            var lbOpen = lightboxApi && lightboxApi.isOpen();
            var zenOn = document.body && document.body.classList.contains('zen');
            if (!lbOpen && !zenOn) return null;
        }

        if (ctrl && !alt) {
            if (shift && (key === 'p' || key === 'P')) return 'commandPalette';
            if (shift && (key === 't' || key === 'T')) return 'reopenTab';
            if (shift && (key === 'e' || key === 'E')) return 'editor';
            if (shift && (key === 'd' || key === 'D')) return 'theme';
            if (shift && (key === 'w' || key === 'W')) return 'wide';
            if (shift && (key === 'r' || key === 'R')) return 'speak';
            if (shift && (key === 'b' || key === 'B')) return 'bookmark';
            if (shift && (key === 's' || key === 'S')) return 'exportPng';
            if (shift && (key === 'm' || key === 'M')) return 'mode';
            if (shift && (key === 'c' || key === 'C')) return 'copyRich';
            if (shift && key === 'Tab') return 'prevTab';

            if (!shift && key === 'Tab') return 'nextTab';
            if (!shift && (key === 'k' || key === 'K')) return 'quickSwitch';
            if (!shift && key === '/') return 'shortcutsHelp';
            if (!shift && (key === 'n' || key === 'N')) return 'newDoc';
            if (!shift && (key === 'w' || key === 'W')) return 'closeTab';
            if (!shift && (key === 's' || key === 'S')) return 'save';
            if (!shift && (key === 'o' || key === 'O')) return 'open';
            if (!shift && (key === 'f' || key === 'F')) return 'find';
            if (!shift && (key === 'h' || key === 'H')) return 'findReplace';
            if (!shift && (key === 'g' || key === 'G')) return 'gotoLine';
            if (!shift && (key === 'p' || key === 'P')) return 'exportPdf';
            if (!shift && !vditor && (key === 'e' || key === 'E')) return 'recent';
            if (key === ',' || key === '，') return 'settings';
            if (!shift && (key === 't' || key === 'T')) return 'toc';
            if (key === '=' || key === '+') return 'fontUp';
            if (key === '-' || key === '_') return 'fontDown';
            if (key === '0') return 'fontReset';
        }

        if (shift && !ctrl && !alt && key === 'F5') return 'slideshow';
        if (key === 'F11') return 'zen';
        if (key === 'F5') return 'reload';
        if (alt && !ctrl && (key === 'p' || key === 'P')) return 'pinWindow';
        if (alt && !ctrl && key === 'ArrowLeft') return 'back';
        if (alt && !ctrl && key === 'ArrowRight') return 'forward';
        if (key === 'Escape') return 'escape';
        return null;
    }

    function forwardShortcut(e) {
        if (handleSlideshowKey(e)) return;
        var action = shortcutAction(e);
        if (!action) return;
        if (action !== 'escape') e.preventDefault();
        post('shortcut', action);
    }

    function forwardWheel(e) {
        if (!e.ctrlKey) return;
        if (lightboxApi && lightboxApi.isOpen()) return;
        e.preventDefault();
        post('shortcut', e.deltaY < 0 ? 'fontUp' : 'fontDown');
    }

    var firstPaintSent = false;
    function notifyFirstPaint() {
        if (firstPaintSent) return;
        firstPaintSent = true;
        post('firstPaint', document.body ? (document.body.getAttribute('data-doc-id') || '') : '');
    }

    function scheduleFirstPaint() {
        if (exporting || firstPaintSent) return;
        var done = false;
        var fire = function () {
            if (done) return;
            done = true;
            perfReport.raf = perfNow();
            perfSendReport();
            post('perf', 'raf');
            notifyFirstPaint();
        };
        // 双 rAF 确保 Chromium 合成器已把第 1 帧提交到 DirectComposition，
        // 宿主此时解除 DWMWA_CLOAK，窗口呈现的第一帧即是完整的最终正文，零闪烁零白屏。
        if (typeof window.requestAnimationFrame === 'function') {
            window.requestAnimationFrame(function () {
                window.requestAnimationFrame(fire);
            });
        }
        setTimeout(fire, 180);
    }

    function notifyReady() {
        if (readySent) return;
        readySent = true;
        if (!perfReported) {
            perfReport.ready = perfNow();
            perfSendReport();
            post('perf', 'ready');
        }
        notifyFirstPaint();
        post('ready', {
            title: document.title,
            headings: document.querySelectorAll('h1[id], h2[id], h3[id]').length,
            chapters: document.querySelectorAll('section.epub-chapter').length
        });
    }

    var rootDelegationBound = false;
    function bindRootDelegation() {
        if (rootDelegationBound || !root) return;
        rootDelegationBound = true;

        // 捕获阶段统一监听图片加载失败，替代每张图单独绑定 error 闭包
        root.addEventListener('error', function (e) {
            if (e.target && e.target.tagName === 'IMG') markBroken(e.target);
        }, true);

        // 容器级统一点击委托：代码块工具栏、标题锚点复制、表头排序、图片灯箱
        root.addEventListener('click', function (e) {
            var t = e.target;
            if (!t) return;

            var codeBtn = t.closest ? t.closest('.fold-btn, .wrap-btn, .copy-btn') : null;
            if (codeBtn) {
                var container = codeBtn.closest('.code-block');
                if (!container) return;
                if (codeBtn.classList.contains('fold-btn')) {
                    var folded = container.classList.toggle('folded');
                    codeBtn.classList.toggle('on', folded);
                    codeBtn.setAttribute('aria-pressed', folded ? 'true' : 'false');
                } else if (codeBtn.classList.contains('wrap-btn')) {
                    var wrapped = container.classList.toggle('wrapped');
                    codeBtn.classList.toggle('on', wrapped);
                    codeBtn.setAttribute('aria-pressed', wrapped ? 'true' : 'false');
                } else if (codeBtn.classList.contains('copy-btn')) {
                    var codeTarget = container.querySelector('code') || container.querySelector('pre');
                    var codeText = readCodeText(codeTarget);
                    var doneCopy = function (ok) {
                        codeBtn.classList.toggle('done', ok !== false);
                        codeBtn.setAttribute('aria-label', ok !== false ? '已复制' : '复制代码');
                        setTimeout(function () {
                            codeBtn.classList.remove('done');
                            codeBtn.setAttribute('aria-label', '复制代码');
                        }, 1200);
                    };
                    if (navigator.clipboard && navigator.clipboard.writeText) {
                        navigator.clipboard.writeText(codeText)
                            .then(function () { doneCopy(true); })
                            .catch(function () { fallbackCopy(codeText, doneCopy); });
                    } else {
                        fallbackCopy(codeText, doneCopy);
                    }
                }
                return;
            }

            var anchorBtn = t.closest ? t.closest('.heading-anchor') : null;
            if (anchorBtn) {
                e.preventDefault();
                e.stopPropagation();
                var anchorId = anchorBtn.getAttribute('data-anchor') || (anchorBtn.parentNode && anchorBtn.parentNode.id) || '';
                if (!anchorId) return;
                var hashText = '#' + anchorId;
                var doneAnchor = function () {
                    anchorBtn.textContent = '✓';
                    anchorBtn.classList.add('copied');
                    post('notice', '已复制章节锚点：' + hashText);
                    setTimeout(function () {
                        anchorBtn.textContent = '#';
                        anchorBtn.classList.remove('copied');
                    }, 1200);
                };
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(hashText).then(doneAnchor, function () { fallbackCopy(hashText, doneAnchor); });
                } else {
                    fallbackCopy(hashText, doneAnchor);
                }
                return;
            }

            var sortTh = t.closest ? t.closest('th.sortable[data-sort-col]') : null;
            if (sortTh) {
                if (t.closest && t.closest('a')) return;
                sortTableByHeader(sortTh);
                return;
            }

            if (t.tagName === 'IMG' && t.classList.contains('zoomable')) {
                if (t.classList.contains('img-failed')) return;
                if (t.closest && t.closest('a[href]')) return;
                e.preventDefault();
                ensureLightboxSingleton().openImage(t);
            }
        });

        root.addEventListener('keydown', function (e) {
            if (e.key !== 'Enter' && e.key !== ' ') return;
            var sortTh = e.target && e.target.closest ? e.target.closest('th.sortable[data-sort-col]') : null;
            if (!sortTh) return;
            e.preventDefault();
            sortTableByHeader(sortTh);
        });
    }

    // ───────────────────────── 初始化 ─────────────────────────

    document.addEventListener('DOMContentLoaded', function () {
        var initGen = docGen;
        perfReport.dcl = perfNow();
        post('perf', 'dcl');
        bindRootDelegation();
        if (!exporting) {
            makeBar();
            makeBackTop();
        }
        listenHost();
        bindSourceInput(false);

        var body = document.body;
        var hasVendor = !!vendorBaseUrl();
        var lazyMath = hasVendor && !window.katex && body && body.getAttribute('data-need-math') === '1';
        var lazyMermaid = hasVendor && !window.mermaid && body && body.getAttribute('data-need-mermaid') === '1';
        var lazyHljs = hasVendor && !window.hljs && body && body.getAttribute('data-need-hljs') === '1';
        var pending = [];

        if (!lazyMath) renderMath();
        setupCodeBlocks();
        setupHeadingAnchors();
        setupTaskCheckboxes();
        // mermaid 要在 setupCodeBlocks 之后（它会把 mermaid 代码块整个换掉）。
        if (!lazyMermaid) {
            var mermaidReady = renderMermaid();
            if (mermaidReady && typeof mermaidReady.then === 'function') pending.push(mermaidReady);
        }
        wrapTables();
        markFailedImages();
        setupLightbox();
        initIr();
        perfReport.init = perfNow();
        post('perf', 'init');

        // 标注 / 朗读 / 气泡只在阅读器里启用（导出的 HTML 没有宿主，用不上）
        if (!exporting) {
            window.addEventListener('mouseup', function (e) {
                if (irMode) return;
                if (bubble && bubble.contains(e.target)) return;
                if (annotPop && annotPop.contains(e.target)) return;
                setTimeout(function () {
                    var info = selectionInfo();
                    if (info) {
                        hideAnnotPop();
                        showBubble(info.rect);
                    } else {
                        hideBubble();
                    }
                }, 10);
            });
            root.addEventListener('click', function (e) {
                var wikiLink = e.target && e.target.closest ? e.target.closest('a.wiki-link') : null;
                if (wikiLink) {
                    e.preventDefault();
                    e.stopPropagation();
                    post('openWiki', wikiLink.getAttribute('data-wiki') || '');
                    return;
                }

                var backlink = e.target && e.target.closest ? e.target.closest('a.wiki-backlink') : null;
                if (backlink) {
                    e.preventDefault();
                    e.stopPropagation();
                    post('openBacklink', backlink.getAttribute('data-path') || '');
                    return;
                }

                if (irMode) return;
                var sel = window.getSelection();
                if (sel && !sel.isCollapsed) return;
                var mark = e.target && e.target.closest ? e.target.closest('mark.annot') : null;
                if (mark) {
                    e.stopPropagation();
                    hideBubble();
                    showAnnotPop(mark);
                }
            });
            window.addEventListener('keydown', function (e) {
                if (e.key === 'Escape') {
                    hideBubble();
                    hideAnnotPop();
                    if (window.__mdviewerLightboxClose) window.__mdviewerLightboxClose();
                }
            });
            document.addEventListener('keydown', forwardShortcut, true);
            window.addEventListener('wheel', forwardWheel, { passive: false });
            document.addEventListener('mousedown', function (e) {
                if (bubble && !bubble.contains(e.target)) hideBubble();
                if (annotPop && !annotPop.contains(e.target) && !(e.target && e.target.closest && e.target.closest('mark.annot'))) hideAnnotPop();
            });
            window.addEventListener('pagehide', function () {
                resetSpeech();
                if (vditorObserver) {
                    try { vditorObserver.disconnect(); } catch (e) { }
                    vditorObserver = null;
                }
            });
        }

        // 若宿主带了初始阅读进度，在首帧提交前同步滚到位，避免切显 WebView2 后从顶部跳到文末
        if (body && !irMode) {
            var initScrollRaw = body.getAttribute('data-initial-scroll');
            if (initScrollRaw) {
                var initRatio = parseFloat(initScrollRaw);
                if (isFinite(initRatio) && initRatio > 0.001 && initRatio <= 1) {
                    var maxY = Math.max(0, (document.documentElement.scrollHeight || 0) - window.innerHeight);
                    if (maxY > 0) window.scrollTo({ top: Math.round(maxY * initRatio), behavior: 'auto' });
                }
            }
        }

        window.addEventListener('scroll', onScroll, { passive: true });
        onScroll();

        // 首帧尽快切显 WebView2，不等待 1MB~2.5MB 的语法高亮或 Mermaid 脚本加载完成
        if (!irMode) scheduleFirstPaint();

        if (lazyMath) {
            pending.push(
                loadVendorScript(['vditor', 'dist', 'js', 'katex', 'katex' + '.min.js'].join('/')).then(function () {
                    if (initGen === docGen) renderMath();
                })
            );
        }
        if (lazyMermaid) {
            pending.push(
                loadVendorScript(['mermaid', 'mermaid' + '.min.js'].join('/')).then(function () {
                    if (initGen === docGen) return renderMermaid();
                })
            );
        }
        if (lazyHljs) {
            // 代码高亮不改变文本偏移也不阻塞正文可读性，首帧之后后台异步着色
            setTimeout(function () {
                if (initGen !== docGen) return;
                loadVendorScript(['vditor', 'dist', 'js', 'highlight.js', 'highlight' + '.min.js'].join('/')).then(function (ok) {
                    if (ok && initGen === docGen) setupCodeBlocks();
                });
            }, 0);
        }

        // IR 模式由 Vditor after 回调（或兜底分支）发 ready，确保滚位恢复时 DOM 已撑开
        if (!irMode) {
            if (pending.length > 0) {
                Promise.all(pending).then(
                    function () { if (initGen === docGen) notifyReady(); },
                    function () { if (initGen === docGen) notifyReady(); }
                );
            } else {
                notifyReady();
            }
        }
    });
})();
