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


    function isDark() {
        return document.documentElement.getAttribute('data-mode') === 'dark';
    }

    function hasVditor() {
        return !!(M.editor && M.editor.hasVditor && M.editor.hasVditor());
    }

    function updateLongDocOptimization() {
        if (!document.body || !root) return;
        var isLong = !exporting && !editing && root.children && root.children.length > 150;
        document.body.classList.toggle('long-doc', !!isLong);
    }

    var extrasLoadPromise = null;
    var pendingExtrasQueue = [];

    function loadExtrasScript() {
        if (M.extras) return Promise.resolve(true);
        if (extrasLoadPromise) return extrasLoadPromise;
        var assetsBase = (document.body && document.body.getAttribute('data-assets-base') || '').replace(/\/+$/, '');
        if (!assetsBase) return Promise.resolve(false);
        var ver = (document.body && document.body.getAttribute('data-assets-version') || '').trim();
        var query = ver ? ('?v=' + encodeURIComponent(ver)) : '';
        extrasLoadPromise = new Promise(function (resolve) {
            var s = document.createElement('script');
            s.src = assetsBase + '/app-extras.js' + query;
            s.onload = function () { resolve(true); };
            s.onerror = function () { resolve(false); };
            document.head.appendChild(s);
        });
        return extrasLoadPromise;
    }

    function applyExtrasCommand(kind, payload) {
        if (!M.extras) return;
        if (kind === 'focusReading') M.extras.setFocusReading(payload);
        else if (kind === 'autoScroll') M.extras.setAutoScroll(payload);
        else if (kind === 'slideshow') {
            if (String(payload || '') === 'stop') M.extras.closeSlideshow();
            else M.extras.startSlideshow();
        }
        else if (kind === 'gotoLine') M.extras.openGotoPanel(payload);
        else if (kind === 'annotations') M.extras.applyAnnotations(payload || []);
        else if (kind === 'speak') M.extras.handleSpeak(payload);
    }

    function dispatchExtras(kind, payload) {
        if (M.extras) {
            applyExtrasCommand(kind, payload);
            return;
        }
        pendingExtrasQueue.push({ kind: kind, payload: payload });
        loadExtrasScript();
    }

    var M = window.__mdvInternal = {
        post: post,
        escapeHtml: escapeHtml,
        root: root,
        exporting: exporting,
        sourceBox: sourceBox,
        splitMode: splitMode,
        irMode: irMode,
        editing: editing,
        vendorBaseUrl: vendorBaseUrl,
        loadVendorCss: loadVendorCss,
        loadVendorScript: loadVendorScript,
        isDark: isDark,
        invalidateAnchors: function () { anchorSections = null; anchorHeadings = null; },
        getLightboxApi: function () { return lightboxApi; },
        renderMath: function (s) { return renderMath(s); },
        renderMermaid: function (s) { return renderMermaid(s); },
        setupCodeBlocks: function (s) { return setupCodeBlocks(s); },
        setupHeadingAnchors: function (s) { return setupHeadingAnchors(s); },
        setupTaskCheckboxes: function (s) { return setupTaskCheckboxes(s); },
        wrapTables: function (s) { return wrapTables(s); },
        markFailedImages: function (s) { return markFailedImages(s); },
        setupLightbox: function (s) { return setupLightbox(s); },
        fallbackCopy: function (t, cb) { return fallbackCopy(t, cb); },
        notifyReady: function () { return notifyReady(); },
        editor: null,
        extras: null,
        onExtrasLoaded: function () {
            if (pendingExtrasQueue.length === 0) return;
            var q = pendingExtrasQueue.slice();
            pendingExtrasQueue = [];
            for (var i = 0; i < q.length; i++) applyExtrasCommand(q[i].kind, q[i].payload);
        }
    };

    // ───────────────────────── 数学公式 ─────────────────────────

    // Markdig 的数学扩展输出 <span class="math">\(…\)</span> 和 <div class="math">\[…\]</div>，
    // 内容里已经带了定界符，KaTeX 认这个格式（delimiters 参数）。
    function queryScoped(scope, selector) {
        var container = scope || root;
        if (!container) return [];
        var list = Array.prototype.slice.call(container.querySelectorAll(selector));
        if (scope && scope !== root && scope.matches && scope.matches(selector)) list.unshift(scope);
        return list;
    }

    function renderMath(scope) {
        if (!window.katex) return;
        var nodes = queryScoped(scope, '.math');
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

    function renderOptionalDiagrams(scope) {
        var blocks = queryScoped(scope, 'pre > code.language-plantuml, pre > code.language-puml, pre > code.language-vega-lite, pre > code.language-vega');
        for (var i = 0; i < blocks.length; i++) {
            var code = blocks[i];
            var pre = code.parentNode;
            if (!pre || (pre.parentNode && pre.parentNode.classList && pre.parentNode.classList.contains('diagram-ext-fallback'))) continue;
            var cls = code.className || '';
            var isPuml = /language-(?:plantuml|puml)/i.test(cls);
            var kind = isPuml ? 'PlantUML' : 'Vega-Lite';
            var wrap = document.createElement('div');
            wrap.className = 'diagram-ext-fallback';
            var head = document.createElement('div');
            head.className = 'diagram-ext-head';
            head.innerHTML = '<span>' + kind + ' 图表（离线扩展未安装，已展示源码）</span>';
            wrap.appendChild(head);
            pre.parentNode.insertBefore(wrap, pre);
            wrap.appendChild(pre);

            if (!isPuml && window.vegaEmbed) {
                try {
                    var spec = JSON.parse(code.textContent || '{}');
                    var target = document.createElement('div');
                    wrap.appendChild(target);
                    pre.style.display = 'none';
                    window.vegaEmbed(target, spec, { actions: false });
                } catch (e) { }
            }
        }
    }

    function renderMermaid(scope) {
        renderOptionalDiagrams(scope);
        var blocks = queryScoped(scope, 'pre > code.language-mermaid, pre > code.lang-mermaid');
        if (blocks.length === 0) return null;
        var containers = [];
        for (var i = 0; i < blocks.length; i++) {
            var code = blocks[i];
            var pre = code.parentNode;
            var div = document.createElement('div');
            div.className = 'mermaid';
            var rawHash = pre.getAttribute('data-raw-hash');
            if (rawHash) div.setAttribute('data-raw-hash', rawHash);
            var srcLine = pre.getAttribute('data-source-line');
            if (srcLine !== null) div.setAttribute('data-source-line', srcLine);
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
                    darkMode: isDark(),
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
            darkMode: isDark(),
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

    function setupCodeBlocks(scope) {
        var blocks = queryScoped(scope, 'pre');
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
            var rawHash = pre.getAttribute('data-raw-hash');
            if (rawHash) { wrapper.setAttribute('data-raw-hash', rawHash); pre.removeAttribute('data-raw-hash'); }
            var srcLine = pre.getAttribute('data-source-line');
            if (srcLine !== null) wrapper.setAttribute('data-source-line', srcLine);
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

    // 标题悬停 # 锚点复制与纯视图标题折叠（阅读态与分屏预览态，点击由 root 统一事件委托处理）
    function setupHeadingAnchors(scope) {
        if (exporting || irMode) return;
        var headings = queryScoped(scope, 'h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]');
        for (var i = 0; i < headings.length; i++) {
            var h = headings[i];
            if (!h.querySelector('.heading-fold-btn')) {
                var fbtn = document.createElement('button');
                fbtn.type = 'button';
                fbtn.className = 'heading-fold-btn';
                fbtn.setAttribute('aria-expanded', 'true');
                fbtn.setAttribute('aria-label', '折叠/展开此节');
                fbtn.setAttribute('title', '折叠/展开此节');
                fbtn.innerHTML = '<svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">'
                    + '<path d="M3 4.5L6 7.5L9 4.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
                    + '</svg>';
                h.insertBefore(fbtn, h.firstChild);
            }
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

    function toggleHeadingFold(headingEl, forceExpand) {
        if (!headingEl || !root) return;
        var lv = parseInt((headingEl.tagName || 'H6').substring(1), 10) || 6;
        var folded = forceExpand === true ? false : !headingEl.classList.contains('heading-folded');
        headingEl.classList.toggle('heading-folded', folded);
        var fbtn = headingEl.querySelector('.heading-fold-btn');
        if (fbtn) {
            fbtn.setAttribute('aria-expanded', folded ? 'false' : 'true');
        }
        var cur = headingEl.nextElementSibling;
        while (cur) {
            if (/^H[1-6]$/.test(cur.tagName)) {
                var nextLv = parseInt(cur.tagName.substring(1), 10);
                if (nextLv <= lv) break;
            }
            cur.classList.toggle('heading-folded-hidden', folded);
            if (!folded && cur.classList.contains('heading-folded')) {
                cur.classList.remove('heading-folded');
                var innerBtn = cur.querySelector('.heading-fold-btn');
                if (innerBtn) { innerBtn.setAttribute('aria-expanded', 'true'); }
            }
            cur = cur.nextElementSibling;
        }
    }

    function expandAncestorsFor(targetEl) {
        if (!targetEl || !root) return;
        var cur = targetEl.previousElementSibling;
        while (cur) {
            if (/^H[1-6]$/.test(cur.tagName) && cur.classList.contains('heading-folded')) {
                toggleHeadingFold(cur, true);
            }
            cur = cur.previousElementSibling;
        }
    }

    if (!exporting && root) {
        root.addEventListener('click', function (e) {
            var fb = e.target && e.target.closest ? e.target.closest('.heading-fold-btn') : null;
            if (!fb) return;
            e.preventDefault();
            e.stopPropagation();
            var h = fb.closest ? fb.closest('h1,h2,h3,h4,h5,h6') : null;
            if (h) toggleHeadingFold(h);
        });
    }

    // 阅读态点击 GFM 任务框直接勾选并回写源文件（容器级事件委托，只绑定一次）
    var taskCheckboxesBound = false;
    function setupTaskCheckboxes() {
        if (taskCheckboxesBound || exporting || irMode || (document.body && document.body.classList.contains('epub-body'))) return;
        taskCheckboxesBound = true;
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
    function wrapTables(scope) {
        var tables = queryScoped(scope, 'table');
        for (var i = 0; i < tables.length; i++) {
            var table = tables[i];
            var wrap = (table.parentNode && table.parentNode.classList &&
                        table.parentNode.classList.contains('table-wrap'))
                ? table.parentNode : null;
            if (!wrap) {
                wrap = document.createElement('div');
                wrap.className = 'table-wrap';
                var rawHash = table.getAttribute('data-raw-hash');
                if (rawHash) { wrap.setAttribute('data-raw-hash', rawHash); table.removeAttribute('data-raw-hash'); }
                var srcLine = table.getAttribute('data-source-line');
                if (srcLine !== null) wrap.setAttribute('data-source-line', srcLine);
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
        var moved = (M.extras && M.extras.measureAnnotations) ? M.extras.measureAnnotations() : [];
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

    function markFailedImages(scope) {
        var images = queryScoped(scope, 'img');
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

            var savePngBtn = document.createElement('button');
            savePngBtn.type = 'button';
            savePngBtn.className = 'lightbox-btn';
            savePngBtn.textContent = '保存 PNG';
            savePngBtn.addEventListener('click', function (e) {
                e.stopPropagation();
                var svg = svgStage ? svgStage.querySelector('svg') : null;
                if (!svg) return;
                savePngBtn.disabled = true;
                savePngBtn.textContent = '生成中…';
                svgToPngDataUrl(svg, 2, cssVar('--bg', '#FFFFFF')).then(function (dataUrl) {
                    savePngBtn.disabled = false;
                    savePngBtn.textContent = '保存 PNG';
                    var comma = dataUrl ? dataUrl.indexOf(',') : -1;
                    if (comma > 0) post('exportPng', dataUrl.slice(comma + 1));
                    else post('notice', 'PNG 生成失败，请改用「保存 SVG」');
                });
            });

            svgActions.appendChild(saveSvgBtn);
            svgActions.appendChild(copySvgBtn);
            svgActions.appendChild(savePngBtn);

            var resetBtn = document.createElement('button');
            resetBtn.type = 'button';
            resetBtn.className = 'lightbox-btn';
            resetBtn.textContent = '重置比例';
            resetBtn.addEventListener('click', function (e) { e.stopPropagation(); reset(); });

            var closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = 'lightbox-btn';
            closeBtn.textContent = '关闭 (Esc)';
            closeBtn.addEventListener('click', function (e) { e.stopPropagation(); close(); });

            actions.appendChild(svgActions);
            actions.appendChild(resetBtn);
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
            hint.textContent = '滚轮缩放 · 拖动平移 · 双击或「重置比例」还原 · Esc 关闭';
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

    function setupLightbox(scope) {
        ensureLightboxSingleton();
        var images = queryScoped(scope, 'img');
        for (var i = 0; i < images.length; i++) {
            var img = images[i];
            if (img.getAttribute('data-lb') === '1') continue;
            // 被 <a> 包着的图片（如 README 徽章链接）保留链接跳转，不强抢灯箱
            if (img.closest && img.closest('a[href]')) continue;
            img.setAttribute('data-lb', '1');
            img.classList.add('zoomable');
        }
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
            if (document.body) {
                document.body.classList.toggle('is-scrolled', (window.scrollY || 0) > 4);
            }
            if (barFill) {
                barFill.style.width = (ratio * 100).toFixed(2) + '%';
                if (bar) bar.classList.toggle('on', ratio > 0.005);
            }
            if (backTopBtn) {
                backTopBtn.classList.toggle('on', (window.scrollY || 0) > Math.max(480, window.innerHeight * 1.4));
            }
            if (M.extras) M.extras.hideBubble();   // 选区气泡是 fixed 定位，滚动后必须收掉
            if (M.extras) M.extras.hideAnnotPop();

            var anchor = currentAnchor();
            if (anchor !== lastAnchor) {
                lastAnchor = anchor;
                post('heading', anchor);
                highlightMiniToc(anchor);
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
            if (splitMode && M.editor) M.editor.syncScrollFromPage();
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
        if (M.editor) M.editor.applyVditorTheme();

        // 灯箱里展示的是旧主题配色的克隆图，换主题时直接关掉，避免图表和正文配色不一致
        if (lightboxApi && lightboxApi.isOpen()) lightboxApi.close();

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
        if (target.classList && target.classList.contains('heading-folded-hidden')) {
            expandAncestorsFor(target);
        }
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
            if (splitMode && M.editor && M.editor.syncScrollFromPage) M.editor.syncScrollFromPage();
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

    // ───────────────────────── 单壳页复用（热切文档不重新 Navigate） ─────────────────────────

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

    function resetTransientDocState() {
        docGen++;
        cancelRestore();
        if (M.extras) M.extras.stopAutoScroll(false);
        if (M.extras) M.extras.closeSlideshow(true);
        if (M.extras) M.extras.resetSpeech();
        if (M.extras) M.extras.hideBubble();
        if (M.extras) M.extras.hideAnnotPop();
        if (M.extras) M.extras.closeGotoPanel();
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
        if (M.extras) M.extras.clearAnnotationsState(); if (M.editor) M.editor.setAnnotationsForVditor([]);
        var oldBacklinks = document.getElementById('wiki-backlinks');
        if (oldBacklinks && oldBacklinks.parentNode) oldBacklinks.parentNode.removeChild(oldBacklinks);
    }

    function clearDocument() {
        if (editing || exporting) return;
        resetTransientDocState();
        root.innerHTML = '';
        window.scrollTo(0, 0);
        if (document.body) document.body.classList.remove('is-scrolled');
        if (barFill) barFill.style.width = '0%';
        if (bar) bar.classList.remove('on');
        if (backTopBtn) backTopBtn.classList.remove('on');
        refreshMiniToc();
    }

    // ───────────────────────── 右侧悬浮迷你大纲 ─────────────────────────

    var miniTocSidebarVisible = true;
    var miniTocEnabled = true;

    function ensureMiniTocEl() {
        var el = document.getElementById('mini-toc');
        if (!el && !exporting && !editing && document.body) {
            el = document.createElement('aside');
            el.id = 'mini-toc';
            el.setAttribute('aria-label', '迷你大纲');
            el.className = 'mini-toc-hidden';
            document.body.appendChild(el);
        }
        return el;
    }

    function updateMiniTocVisibility() {
        var el = document.getElementById('mini-toc');
        if (!el) return;
        var count = el.getAttribute('data-count') ? parseInt(el.getAttribute('data-count'), 10) : 0;
        var show = !exporting && !editing && !miniTocSidebarVisible && miniTocEnabled && count >= 2;
        el.classList.toggle('mini-toc-hidden', !show);
    }

    function refreshMiniToc() {
        var el = ensureMiniTocEl();
        if (!el) return;
        if (exporting || editing) {
            el.innerHTML = '';
            el.setAttribute('data-count', '0');
            el.classList.add('mini-toc-hidden');
            return;
        }
        var headings = root ? root.querySelectorAll('h1[id], h2[id], h3[id], h4[id]') : [];
        el.setAttribute('data-count', String(headings.length));
        if (headings.length < 2) {
            el.innerHTML = '';
            el.classList.add('mini-toc-hidden');
            return;
        }

        var ticksHtml = ['<div class="mini-toc-ticks">'];
        var panelHtml = ['<div class="mini-toc-panel" role="navigation" aria-label="快速大纲">'];
        for (var i = 0; i < headings.length && i < 80; i++) {
            var h = headings[i];
            var id = h.id || '';
            if (!id) continue;
            var tag = (h.tagName || 'H2').toUpperCase();
            var cls = tag === 'H1' ? 'l1' : (tag === 'H2' ? 'l2' : 'l3');
            var label = (h.textContent || '').replace(/^\s*#\s*/, '').replace(/\s*#\s*$/, '').trim();
            ticksHtml.push('<span class="mini-toc-tick ' + cls + '" data-target="' + escapeHtml(id) + '" title="' + escapeHtml(label) + '"></span>');
            panelHtml.push('<button type="button" class="mini-toc-item ' + cls + '" data-target="' + escapeHtml(id) + '">' + escapeHtml(label) + '</button>');
        }
        ticksHtml.push('</div>');
        panelHtml.push('</div>');
        el.innerHTML = ticksHtml.join('') + panelHtml.join('');

        if (!el.getAttribute('data-bound')) {
            el.setAttribute('data-bound', '1');
            el.addEventListener('click', function (ev) {
                var btn = ev.target && ev.target.closest ? ev.target.closest('[data-target]') : null;
                if (!btn) return;
                var targetId = btn.getAttribute('data-target');
                if (targetId) scrollToAnchor(targetId, true);
            });
        }

        updateMiniTocVisibility();
        highlightMiniToc(lastAnchor || currentAnchor());
    }

    function highlightMiniToc(anchorId) {
        var el = document.getElementById('mini-toc');
        if (!el || el.classList.contains('mini-toc-hidden')) return;
        var norm = anchorId || '';
        var nodes = el.querySelectorAll('[data-target]');
        for (var i = 0; i < nodes.length; i++) {
            var match = norm && nodes[i].getAttribute('data-target') === norm;
            nodes[i].classList.toggle('active', !!match);
        }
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
        if (document.body) document.body.classList.remove('is-scrolled');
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
        updateLongDocOptimization();
        refreshMiniToc();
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
                dispatchExtras('focusReading', payload);
            } else if (msg.kind === 'typewriterMode') {
                if (M.editor && M.editor.setTypewriterMode) M.editor.setTypewriterMode(payload);
            } else if (msg.kind === 'editCtrlKLink') {
                if (document.body) {
                    var onCtrlK = !(payload === false || payload === 0 || payload === '0' || payload === 'false');
                    document.body.setAttribute('data-edit-ctrlk-link', onCtrlK ? '1' : '0');
                }
            } else if (msg.kind === 'autoScroll') {
                dispatchExtras('autoScroll', payload);
            } else if (msg.kind === 'slideshow') {
                dispatchExtras('slideshow', payload);
            } else if (msg.kind === 'setSourceText') {
                if (M.editor) M.editor.setSourceText(payload);
            } else if (msg.kind === 'gotoLine') {
                dispatchExtras('gotoLine', payload);
            } else if (msg.kind === 'backlinks') {
                applyBacklinks(payload);
            } else if (msg.kind === 'annotations') {
                if (M.editor) M.editor.setAnnotationsForVditor(payload || []); if (!irMode) dispatchExtras('annotations', payload || []);
            } else if (msg.kind === 'speak') {
                dispatchExtras('speak', payload);
            } else if (msg.kind === 'scrollY') {
                window.scrollTo({ top: Number(payload) || 0, behavior: 'auto' });
            } else if (msg.kind === 'insertText') {
                if (M.editor) M.editor.insertAtCursor(payload);
            } else if (msg.kind === 'replaceAssetLinks') {
                if (M.editor) M.editor.replaceAssetLinksInEditor(payload);
            } else if (msg.kind === 'previewHtml') {
                if (M.editor) M.editor.applyPreviewHtml(payload);
            } else if (msg.kind === 'splitRatio') {
                var text = String(payload || '');
                var ratio = text.indexOf('%') >= 0 ? parseFloat(text) / 100 : Number(text);
                if (isFinite(ratio) && ratio >= 0.2 && ratio <= 0.8) {
                    document.body.style.setProperty('--split-ratio', (ratio * 100).toFixed(2) + '%');
                }
            } else if (msg.kind === 'sidebarState') {
                var st = payload || {};
                if (typeof st === 'string') {
                    try { st = JSON.parse(st) || {}; } catch (err) { st = {}; }
                }
                if (typeof st.visible === 'boolean') miniTocSidebarVisible = st.visible;
                if (typeof st.miniTocEnabled === 'boolean') miniTocEnabled = st.miniTocEnabled;
                updateMiniTocVisibility();
                highlightMiniToc(lastAnchor || currentAnchor());
            } else if (msg.kind === 'highlightChangedLines') {
                highlightChangedBlocks(payload);
            } else if (msg.kind === 'scrollToChangedBlock') {
                scrollToFirstChangedBlock();
            } else if (msg.kind === 'findActive') {
                var on = payload === true || payload === 1 || payload === '1' || payload === 'true';
                if (document.body) document.body.classList.toggle('find-active', on);
            }
        });
    }

    // ───────────────────────── P1-3 外部修改变更段落高亮 ─────────────────────────
    var lastChangedTarget = null;
    var changedClearTimer = null;
    var changedFadeTimer = null;

    function highlightChangedBlocks(ranges) {
        if (!root || !Array.isArray(ranges) || ranges.length === 0) return;
        var blocks = root.querySelectorAll('[data-source-line]');
        if (!blocks || blocks.length === 0) return;

        var old = root.querySelectorAll('.md-changed-block');
        for (var c = 0; c < old.length; c++) {
            old[c].classList.remove('md-changed-block', 'md-changed-fading');
        }
        clearTimeout(changedClearTimer);
        clearTimeout(changedFadeTimer);
        lastChangedTarget = null;

        var lineStarts = [];
        for (var i = 0; i < blocks.length; i++) {
            var ln = parseInt(blocks[i].getAttribute('data-source-line'), 10);
            lineStarts.push(isFinite(ln) ? ln : -1);
        }

        var matched = [];
        for (var b = 0; b < blocks.length; b++) {
            var start = lineStarts[b];
            if (start < 0) continue;
            var end = (b + 1 < lineStarts.length && lineStarts[b + 1] > start) ? (lineStarts[b + 1] - 1) : (start + 10000);
            for (var r = 0; r < ranges.length; r++) {
                var rg = ranges[r];
                var rs = Number(rg.StartLine != null ? rg.StartLine : rg.startLine);
                var re = Number(rg.EndLine != null ? rg.EndLine : rg.endLine);
                if (!isFinite(rs) || !isFinite(re)) continue;
                if (rs <= end && re >= start) {
                    matched.push(blocks[b]);
                    break;
                }
            }
        }

        for (var m = 0; m < matched.length; m++) {
            matched[m].classList.add('md-changed-block');
        }
        if (matched.length > 0) lastChangedTarget = matched[0];

        changedClearTimer = setTimeout(function () {
            for (var k = 0; k < matched.length; k++) matched[k].classList.add('md-changed-fading');
            changedFadeTimer = setTimeout(function () {
                for (var k = 0; k < matched.length; k++) matched[k].classList.remove('md-changed-block', 'md-changed-fading');
            }, 850);
        }, 3000);
    }

    function scrollToFirstChangedBlock() {
        var el = lastChangedTarget || (root && root.querySelector('.md-changed-block'));
        if (el && typeof el.scrollIntoView === 'function') {
            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
    }

    // ───────────────────────── 导出增强：SVG 栅格化 / 公众号内联 / 金句卡片 ─────────────────────────

    function cssVar(name, fallback) {
        try {
            var value = (getComputedStyle(document.documentElement).getPropertyValue(name) || '').trim();
            return value || fallback;
        } catch (err) {
            return fallback;
        }
    }

    // 把 WebView2 虚拟域名（https://md1.local/... 或 https://epub1.local/...）还原成文档相对路径，复制/导出到外部编辑器才能用
    function stripVirtualHostUrls(container) {
        if (!container) return;
        var mdHost = /^https:\/\/(?:md(?:\d+|-doc)|epub\d+)\.local\//i;
        var els = container.querySelectorAll('[src], [href]');
        for (var i = 0; i < els.length; i++) {
            for (var a = 0; a < 2; a++) {
                var attr = a === 0 ? 'src' : 'href';
                var value = els[i].getAttribute(attr);
                if (!value || !mdHost.test(value)) continue;
                try {
                    var rel = value.replace(mdHost, '')
                        .replace(/\?_mdv=[^&#]*(?=&)/i, '?')
                        .replace(/[?&]_mdv=[^&#]*/i, '');
                    els[i].setAttribute(attr, decodeURIComponent(rel));
                } catch (err) {
                    // 路径里有过奇怪的 % 就保持原样
                }
            }
        }
    }

    function escapeHtmlText(text) {
        return String(text == null ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function svgNsUri() {
        return 'http' + '://www.w3.org/2000/svg';
    }

    // 把 Mermaid SVG 离屏栅格化成 PNG data URI（供 Word 导出 / 单图保存 PNG 共用）
    function svgToPngDataUrl(svgEl, scale, bgColor) {
        return new Promise(function (resolve) {
            try {
                if (!svgEl) { resolve(''); return; }
                var clone = svgEl.cloneNode(true);
                var vb = svgEl.viewBox && svgEl.viewBox.baseVal;
                var rect = svgEl.getBoundingClientRect ? svgEl.getBoundingClientRect() : { width: 0, height: 0 };
                var w = (vb && vb.width) || rect.width || parseFloat(svgEl.getAttribute('width')) || 800;
                var h = (vb && vb.height) || rect.height || parseFloat(svgEl.getAttribute('height')) || 600;
                w = Math.max(1, Math.ceil(w));
                h = Math.max(1, Math.ceil(h));
                if (!clone.getAttribute('xmlns')) clone.setAttribute('xmlns', svgNsUri());
                clone.setAttribute('width', String(w));
                clone.setAttribute('height', String(h));
                if (clone.style) clone.style.maxWidth = 'none';
                var xml = new XMLSerializer().serializeToString(clone);
                var img = new Image();
                img.onload = function () {
                    try {
                        var canvas = document.createElement('canvas');
                        var s = scale || 1;
                        canvas.width = Math.max(1, Math.round(w * s));
                        canvas.height = Math.max(1, Math.round(h * s));
                        var ctx = canvas.getContext ? canvas.getContext('2d') : null;
                        if (!ctx) { resolve(''); return; }
                        if (bgColor) {
                            ctx.fillStyle = bgColor;
                            ctx.fillRect(0, 0, canvas.width, canvas.height);
                        }
                        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
                        resolve(canvas.toDataURL('image/png'));
                    } catch (err) {
                        resolve('');
                    }
                };
                img.onerror = function () { resolve(''); };
                img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(xml);
            } catch (err) {
                resolve('');
            }
        });
    }

    // 微信公众号 / 知乎 / 掘金：把关键排版样式内联到每个节点（这些编辑器会剥离 <style> 与 CSS 变量）。
    // 全程只操作 cloneNode 克隆体，绝不改动活文档 DOM。
    function buildWechatInlineHtml(withLinkFootnotes) {
        var sourceEl = document.querySelector('#vditor .vditor-reset') || root;
        if (!sourceEl) return '';
        var clone = sourceEl.cloneNode(true);

        // 先建立「克隆节点 → 活节点」映射，用于读取 hljs 等真实计算色
        var liveAll = sourceEl.querySelectorAll('*');
        var cloneAll = clone.querySelectorAll('*');
        var liveOf = typeof WeakMap === 'function' ? new WeakMap() : null;
        if (liveOf) {
            for (var li = 0; li < cloneAll.length && li < liveAll.length; li++) liveOf.set(cloneAll[li], liveAll[li]);
        }

        var junkSel = 'script, style, .code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .heading-anchor, .heading-fold-btn, .annot-pop, #back-top, .bubble, .vditor-ir__marker, .vditor-toolbar, .vditor-counter, .vditor-resize, .vditor-panel, .vditor-tip, .vditor-devtools, .katex-mathml, .lightbox, #readbar, #mini-toc, #goto-panel, #slash-menu, #slideshow, #wiki-backlinks, .source-pane, #split-grip, .ir-tip, #quote-card-stage, .edit-format-bar, .table-picker, .table-edit-toolbar, .img-resize-overlay';
        var junk = clone.querySelectorAll(junkSel);
        for (var j = 0; j < junk.length; j++) {
            if (junk[j].parentNode) junk[j].parentNode.removeChild(junk[j]);
        }

        // 先还原虚拟域名，再做外链脚注判断（站内相对链接不应被当成外链）
        stripVirtualHostUrls(clone);

        var transient = clone.querySelectorAll('.md-changed-block, .md-changed-fading, .zoomable, .sortable, .tts-active');
        for (var t = 0; t < transient.length; t++) {
            transient[t].classList.remove('md-changed-block', 'md-changed-fading', 'zoomable', 'sortable', 'tts-active');
            if (transient[t].tagName === 'TH') {
                transient[t].removeAttribute('data-sort');
                transient[t].removeAttribute('title');
                transient[t].removeAttribute('tabindex');
                transient[t].removeAttribute('aria-sort');
            }
        }

        var fg = cssVar('--fg', '#1F2328');
        var fgSoft = cssVar('--fg-soft', fg);
        var fgMuted = cssVar('--fg-muted-aa', cssVar('--fg-muted', '#6E7781'));
        var accent = cssVar('--accent-text', cssVar('--accent', '#0969DA'));
        var codeBg = cssVar('--code-bg', '#F6F8FA');
        var codeFg = cssVar('--code-fg', fg);
        var line = cssVar('--line', '#D8DEE4');
        var lineSoft = cssVar('--line-soft', line);
        var quoteBg = cssVar('--quote-bg', '#F6F8FA');
        var tableHead = cssVar('--table-head', '#F6F8FA');
        var markBg = cssVar('--mark', '#FFF8C5');
        var fontBody = cssVar('--font-body', "'Microsoft YaHei UI', 'Microsoft YaHei', sans-serif");
        var fontCode = cssVar('--font-code', "Consolas, 'Cascadia Mono', monospace");
        var fontHeading = cssVar('--font-heading', fontBody);

        function computedColor(el, fallback) {
            if (!el || !liveOf) return fallback;
            var live = liveOf.get(el);
            if (!live) return fallback;
            try {
                var cs = getComputedStyle(live);
                var color = cs && cs.color ? String(cs.color).trim() : '';
                if (!color || !/^(rgb|#)/i.test(color)) return fallback;
                if (color === 'rgba(0, 0, 0, 0)' || color === 'transparent') return fallback;
                return color;
            } catch (err) {
                return fallback;
            }
        }

        // 外链脚注：公众号正文不支持直接点击跳转外链
        var footnotes = [];
        var links = clone.querySelectorAll('a[href]');
        for (var a = 0; a < links.length; a++) {
            var link = links[a];
            var href = link.getAttribute('href') || '';
            if (withLinkFootnotes === false || !/^https?:\/\//i.test(href)) {
                link.setAttribute('style', 'color:' + accent + ';text-decoration:none;border-bottom:1px solid ' + accent + ';');
                continue;
            }
            var idx = -1;
            for (var f = 0; f < footnotes.length; f++) {
                if (footnotes[f].href === href) { idx = f; break; }
            }
            if (idx < 0) {
                footnotes.push({ href: href, text: (link.textContent || '').trim() });
                idx = footnotes.length - 1;
            }
            var span = document.createElement('span');
            span.setAttribute('style', 'color:' + accent + ';');
            span.textContent = (link.textContent || href) + '[' + (idx + 1) + ']';
            if (link.parentNode) link.parentNode.replaceChild(span, link);
        }

        var headings = clone.querySelectorAll('h1, h2, h3, h4, h5, h6');
        var headingSizes = { H1: '26px', H2: '22px', H3: '18px', H4: '16px', H5: '15px', H6: '15px' };
        for (var hi = 0; hi < headings.length; hi++) {
            var heading = headings[hi];
            var tag = heading.tagName;
            var hStyle = 'margin:1.5em 0 .7em;font-weight:600;line-height:1.35;font-family:' + fontHeading + ';color:' + fg + ';font-size:' + (headingSizes[tag] || '16px') + ';';
            if (tag === 'H1') hStyle += 'padding-bottom:10px;border-bottom:1px solid ' + line + ';';
            else if (tag === 'H2') hStyle += 'padding-bottom:6px;border-bottom:1px solid ' + lineSoft + ';';
            else if (tag === 'H4') hStyle += 'color:' + fgSoft + ';';
            else if (tag === 'H5' || tag === 'H6') hStyle += 'color:' + fgMuted + ';';
            heading.setAttribute('style', hStyle);
        }

        var quotes = clone.querySelectorAll('blockquote');
        for (var b = 0; b < quotes.length; b++) {
            quotes[b].setAttribute('style', 'margin:1.2em 0;padding:10px 16px;border-left:4px solid ' + accent + ';background:' + quoteBg + ';color:' + fgSoft + ';border-radius:0 6px 6px 0;');
        }

        var paragraphs = clone.querySelectorAll('p');
        for (var pi = 0; pi < paragraphs.length; pi++) {
            var p = paragraphs[pi];
            var inQuote = p.closest ? p.closest('blockquote') : null;
            var inLi = p.closest ? p.closest('li') : null;
            var pStyle = 'margin:0 0 ' + (inQuote || inLi ? '8px' : '16px') + ';line-height:1.75;';
            if (!inQuote) pStyle += 'color:' + fg + ';';
            p.setAttribute('style', pStyle);
        }

        var inlineCodes = clone.querySelectorAll('code');
        for (var ci = 0; ci < inlineCodes.length; ci++) {
            var code = inlineCodes[ci];
            if (code.closest && code.closest('pre')) continue;
            code.setAttribute('style', 'font-family:' + fontCode + ';font-size:.9em;background:' + codeBg + ';color:' + codeFg + ';padding:2px 6px;border-radius:4px;border:1px solid ' + lineSoft + ';word-break:break-word;');
        }

        var pres = clone.querySelectorAll('pre');
        for (var pr = 0; pr < pres.length; pr++) {
            var pre = pres[pr];
            pre.setAttribute('style', 'margin:0 0 16px;background:' + codeBg + ';border:1px solid ' + line + ';border-radius:6px;padding:14px 16px;overflow-x:auto;font-family:' + fontCode + ';font-size:13px;line-height:1.6;color:' + codeFg + ';white-space:pre-wrap;word-break:break-word;');
            var preCodes = pre.querySelectorAll('code');
            for (var pc = 0; pc < preCodes.length; pc++) {
                preCodes[pc].setAttribute('style', 'font-family:' + fontCode + ';font-size:13px;line-height:1.6;color:' + codeFg + ';background:transparent;border:0;padding:0;white-space:pre-wrap;word-break:break-word;');
            }
            var tokens = pre.querySelectorAll('span[class*="hljs-"], span.cl');
            for (var tk = 0; tk < tokens.length; tk++) {
                var token = tokens[tk];
                if (token.classList.contains('cl')) {
                    token.setAttribute('style', 'display:block;');
                    continue;
                }
                var tokenColor = computedColor(token, '');
                if (tokenColor) token.setAttribute('style', 'color:' + tokenColor + ';');
            }
        }

        var lists = clone.querySelectorAll('ul, ol');
        for (var ul = 0; ul < lists.length; ul++) {
            lists[ul].setAttribute('style', 'margin:0 0 16px;padding-left:24px;color:' + fg + ';');
        }
        var items = clone.querySelectorAll('li');
        for (var il = 0; il < items.length; il++) {
            var isTask = items[il].classList && items[il].classList.contains('task-list-item');
            items[il].setAttribute('style', 'margin:4px 0;line-height:1.75;color:' + fg + ';' + (isTask ? 'list-style:none;margin-left:-20px;' : ''));
        }

        var tableWraps = clone.querySelectorAll('.table-wrap');
        for (var tw = 0; tw < tableWraps.length; tw++) {
            tableWraps[tw].setAttribute('style', 'margin:0 0 16px;overflow-x:auto;');
        }
        var tables = clone.querySelectorAll('table');
        for (var tb = 0; tb < tables.length; tb++) {
            var wrapped = tables[tb].closest ? tables[tb].closest('.table-wrap') : null;
            tables[tb].setAttribute('style', 'border-collapse:collapse;width:100%;' + (wrapped ? 'margin:0;' : 'margin:0 0 16px;') + 'font-size:14px;');
        }
        var cells = clone.querySelectorAll('th, td');
        for (var ce = 0; ce < cells.length; ce++) {
            var isTh = cells[ce].tagName === 'TH';
            cells[ce].setAttribute('style', 'border:1px solid ' + line + ';padding:7px 10px;text-align:left;vertical-align:top;color:' + fg + ';' + (isTh ? 'background:' + tableHead + ';font-weight:600;' : ''));
        }

        var hrs = clone.querySelectorAll('hr');
        for (var hr = 0; hr < hrs.length; hr++) {
            hrs[hr].setAttribute('style', 'border:0;border-top:1px solid ' + line + ';margin:24px 0;');
        }

        var images = clone.querySelectorAll('img');
        for (var im = 0; im < images.length; im++) {
            var img = images[im];
            var solo = img.parentNode && img.parentNode.tagName === 'P' && img.parentNode.children.length === 1;
            img.setAttribute('style', 'max-width:100%;height:auto;border-radius:4px;' + (solo ? 'display:block;margin:16px auto;' : 'vertical-align:middle;'));
        }

        var marks = clone.querySelectorAll('mark');
        var annotColors = {
            yellow: cssVar('--annot-yellow-bg', markBg),
            green: cssVar('--annot-green-bg', '#D1FAE5'),
            blue: cssVar('--annot-blue-bg', '#DBEAFE'),
            pink: cssVar('--annot-pink-bg', '#FCE7F3')
        };
        var annotUnderline = cssVar('--annot-underline', accent);
        for (var mk = 0; mk < marks.length; mk++) {
            var mEl = marks[mk];
            var mColor = mEl.getAttribute('data-color') || '';
            if (!mColor && mEl.className) {
                var cm = /annot-c-(yellow|green|blue|pink|underline)/.exec(mEl.className);
                if (cm) mColor = cm[1];
            }
            if (mColor === 'underline') {
                mEl.setAttribute('style', 'background:transparent;color:' + fg + ';border-bottom:2px solid ' + annotUnderline + ';padding:0 1px;');
            } else {
                var bgFill = annotColors[mColor] || markBg;
                mEl.setAttribute('style', 'background:' + bgFill + ';color:' + fg + ';padding:0 2px;border-radius:3px;');
            }
        }
        var strongs = clone.querySelectorAll('strong, b');
        for (var st = 0; st < strongs.length; st++) strongs[st].setAttribute('style', 'font-weight:600;color:' + fg + ';');
        var dels = clone.querySelectorAll('del, s');
        for (var dl = 0; dl < dels.length; dl++) dels[dl].setAttribute('style', 'color:' + fgMuted + ';');

        var footHtml = '';
        if (footnotes.length > 0) {
            footHtml += '<p style="margin:24px 0 8px;font-size:13px;font-weight:600;line-height:1.6;color:' + fgMuted + ';">参考链接</p>';
            for (var fn = 0; fn < footnotes.length; fn++) {
                var item = footnotes[fn];
                var label = item.text && item.text !== item.href ? item.text + '：' : '';
                footHtml += '<p style="margin:0 0 4px;font-size:12px;line-height:1.6;color:' + fgMuted + ';word-break:break-all;">[' + (fn + 1) + '] ' + escapeHtmlText(label + item.href) + '</p>';
            }
        }

        return '<section style="font-family:' + fontBody + ';font-size:15px;line-height:1.75;color:' + fg + ';word-break:break-word;">'
            + clone.innerHTML + footHtml + '</section>';
    }

    // 金句卡片：把选中文本套进当前主题的卡片容器，返回用于 CDP 截图的区域坐标（JSON 字符串）
    function renderQuoteCard(text, title) {
        removeQuoteCard();
        var quote = String(text == null ? '' : text).replace(/\r\n/g, '\n').trim();
        if (!quote) return '';
        if (quote.length > 600) quote = quote.slice(0, 600).trim() + '…';

        var fg = cssVar('--fg', '#1F2328');
        var fgMuted = cssVar('--fg-muted-aa', cssVar('--fg-muted', '#6E7781'));
        var accent = cssVar('--accent-text', cssVar('--accent', '#0969DA'));
        var line = cssVar('--line', '#D8DEE4');
        var bg = cssVar('--bg', '#FFFFFF');
        var card = cssVar('--card', '#F6F8FA');
        var fontBody = cssVar('--font-body', "'Microsoft YaHei UI', sans-serif");
        var fontHeading = cssVar('--font-heading', fontBody);

        var stage = document.createElement('div');
        stage.id = 'quote-card-stage';
        stage.setAttribute('style', 'position:absolute;left:0;top:0;z-index:9999;width:750px;padding:40px;background:' + bg + ';box-sizing:border-box;');
        var box = document.createElement('div');
        box.setAttribute('style', 'width:670px;box-sizing:border-box;padding:52px 56px 44px;background:' + card + ';border:1px solid ' + line + ';border-radius:18px;font-family:' + fontBody + ';color:' + fg + ';');
        var mark = document.createElement('div');
        mark.textContent = '\u201C';
        mark.setAttribute('style', 'font-family:Georgia,serif;font-size:72px;line-height:52px;height:52px;color:' + accent + ';');
        box.appendChild(mark);
        var body = document.createElement('div');
        body.textContent = quote;
        body.setAttribute('style', 'margin-top:18px;font-family:' + fontHeading + ';font-size:30px;line-height:1.65;font-weight:600;color:' + fg + ';white-space:pre-wrap;word-break:break-word;');
        box.appendChild(body);
        if (title) {
            var foot = document.createElement('div');
            foot.textContent = '\u2014 ' + title;
            foot.setAttribute('style', 'margin-top:32px;padding-top:18px;border-top:1px solid ' + line + ';font-family:' + fontBody + ';font-size:16px;color:' + fgMuted + ';text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;');
            box.appendChild(foot);
        }
        stage.appendChild(box);
        document.body.appendChild(stage);
        var rect = stage.getBoundingClientRect();
        return JSON.stringify({
            x: rect.left + (window.scrollX || 0),
            y: rect.top + (window.scrollY || 0),
            width: Math.ceil(rect.width),
            height: Math.ceil(rect.height)
        });
    }

    function removeQuoteCard() {
        var old = document.getElementById('quote-card-stage');
        if (old && old.parentNode) old.parentNode.removeChild(old);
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
            if (M.editor && M.editor.getSource) return M.editor.getSource();
            return sourceBox ? sourceBox.value : '';
        },
        getSelectionContext: function () {
            var sel = window.getSelection ? window.getSelection() : null;
            var text = sel ? String(sel.toString() || '').trim() : '';
            var heading = '';
            if (sel && sel.rangeCount > 0 && root) {
                var node = sel.getRangeAt(0).startContainer;
                var el = node && node.nodeType === 1 ? node : (node ? node.parentNode : null);
                var headings = root.querySelectorAll('h1, h2, h3, h4');
                for (var i = headings.length - 1; i >= 0; i--) {
                    if (el && (headings[i].compareDocumentPosition(el) & 4)) {
                        heading = (headings[i].textContent || '').replace(/^\s*#\s*/, '').replace(/\s*#\s*$/, '').trim();
                        break;
                    }
                }
            }
            return JSON.stringify({ text: text, heading: heading });
        },
        // 复制为富文本（带内联核心排版样式），可直接贴到 Word / 飞书 / 邮件 / 公众号
        copyRichHtml: function () {
            var sourceEl = document.querySelector('#vditor .vditor-reset') || root;
            if (!sourceEl) return '';
            var clone = sourceEl.cloneNode(true);
            var junk = clone.querySelectorAll(
                'script, .code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .heading-anchor, .heading-fold-btn, .annot-pop, #back-top, .bubble, .vditor-ir__marker, .vditor-toolbar, .vditor-counter, .vditor-resize, .vditor-panel, .vditor-tip, .vditor-devtools, .katex-mathml');
            for (var i = 0; i < junk.length; i++) {
                if (junk[i].parentNode) junk[i].parentNode.removeChild(junk[i]);
            }
            stripVirtualHostUrls(clone);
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
        // 复制为公众号 / 知乎 / 掘金兼容的内联样式 HTML（不含 <style> 与 CSS 变量）
        exportInlineHtmlForWechat: function (withLinkFootnotes) {
            return buildWechatInlineHtml(withLinkFootnotes);
        },
        // 金句卡片：返回卡片区域坐标 JSON（宿主随后用 CDP 截取 2x PNG）
        buildQuoteCard: function (text, title) {
            return renderQuoteCard(text, title);
        },
        removeQuoteCard: function () {
            removeQuoteCard();
        },
        // 导出 HTML：直接快照当前已经渲染好的 DOM —— 公式是 KaTeX 生成的节点、
        // 图表是内联 SVG、代码是 hljs 着色后的 span，不再依赖任何外部脚本。
        exportHtml: function (epubRoot) {
            var clone = window.__mdviewer.buildExportHtmlClone(epubRoot);
            return '<!DOCTYPE html>\n' + clone.outerHTML;
        },
        // Word 导出：在导出快照副本上把 Mermaid SVG 栅格化为 2x PNG data URI，确保 Word/WPS 打开不丢图
        exportHtmlForWord: function (epubRoot) {
            var clone = window.__mdviewer.buildExportHtmlClone(epubRoot);
            var sourceEl = document.querySelector('#vditor .vditor-reset') || root;
            var bg = cssVar('--bg', '#FFFFFF');
            var jobs = [];

            if (sourceEl) {
                var liveBoxes = sourceEl.querySelectorAll('div.mermaid');
                var cloneBoxes = clone.querySelectorAll('div.mermaid');
                for (var i = 0; i < cloneBoxes.length && i < liveBoxes.length; i++) {
                    (function (cloneBox, liveBox) {
                        var svg = liveBox.querySelector('svg');
                        if (!svg) return;
                        jobs.push(svgToPngDataUrl(svg, 2, bg).then(function (dataUrl) {
                            if (dataUrl) {
                                cloneBox.innerHTML = '<img src="' + dataUrl + '" alt="Mermaid 图表" style="max-width:100%;height:auto;display:block;margin:12px auto;">';
                            }
                        }));
                    })(cloneBoxes[i], liveBoxes[i]);
                }

                // Vditor 即时渲染自带渲染的图表：.vditor-ir__preview 内的 svg
                var liveSvgs = sourceEl.querySelectorAll('.vditor-ir__preview svg');
                var cloneSvgs = clone.querySelectorAll('.vditor-ir__preview svg');
                for (var j = 0; j < cloneSvgs.length && j < liveSvgs.length; j++) {
                    (function (cloneSvg, liveSvg) {
                        jobs.push(svgToPngDataUrl(liveSvg, 2, bg).then(function (dataUrl) {
                            if (!dataUrl || !cloneSvg.parentNode) return;
                            var img = document.createElement('img');
                            img.setAttribute('src', dataUrl);
                            img.setAttribute('alt', 'Mermaid 图表');
                            img.setAttribute('style', 'max-width:100%;height:auto;display:block;margin:12px auto;');
                            cloneSvg.parentNode.replaceChild(img, cloneSvg);
                        }));
                    })(cloneSvgs[j], liveSvgs[j]);
                }
            }

            return Promise.all(jobs).then(function () {
                return '<!DOCTYPE html>\n' + clone.outerHTML;
            });
        },
        buildExportHtmlClone: function (epubRoot) {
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
                'script, link[rel="stylesheet"], .bubble, .annot-pop, #readbar, #back-top, #goto-panel, #mini-toc, #slash-menu, #slideshow, #wiki-backlinks, .heading-anchor, .heading-fold-btn, .code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .lightbox, .source-pane, #split-grip, .ir-tip, #source.ir-source, #source.ir-fallback-source, #quote-card-stage, .edit-format-bar, .table-picker, .table-edit-toolbar, .img-resize-overlay');
            for (var i = 0; i < junk.length; i++) {
                if (junk[i].parentNode) junk[i].parentNode.removeChild(junk[i]);
            }
            var foldedHidden = clone.querySelectorAll('.heading-folded-hidden');
            for (var fh = 0; fh < foldedHidden.length; fh++) foldedHidden[fh].classList.remove('heading-folded-hidden');
            var foldedHeads = clone.querySelectorAll('.heading-folded');
            for (var fd = 0; fd < foldedHeads.length; fd++) foldedHeads[fd].classList.remove('heading-folded');

            // 清理朗读态高亮、外部变更闪亮与只在交互环境里有效的鼠标样式/提示
            var ttsNodes = clone.querySelectorAll('.tts-active');
            for (var t = 0; t < ttsNodes.length; t++) ttsNodes[t].classList.remove('tts-active');
            var changedNodes = clone.querySelectorAll('.md-changed-block');
            for (var ch = 0; ch < changedNodes.length; ch++) changedNodes[ch].classList.remove('md-changed-block', 'md-changed-fading');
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
                body.classList.remove('zen', 'capturing', 'capturing-mobile', 'tts-active', 'mode-split', 'mode-ir', 'focus-reading', 'slideshow-open', 'is-scrolled');
                body.classList.add('for-export');
            }

            return clone;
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
        if (hasVditor() && key === 'Enter' && ctrl && !alt) return null;
        if (hasVditor() && key === 'Escape') {
            var lbOpen = lightboxApi && lightboxApi.isOpen();
            var zenOn = document.body && document.body.classList.contains('zen');
            if (!lbOpen && !zenOn) return null;
        }

        // 编辑态下 Ctrl+K 让给编辑器插入链接（当开启 data-edit-ctrlk-link），Ctrl+1~6 让给标题级别；Alt+1~9 切标签
        var ctrlKLink = !document.body || document.body.getAttribute('data-edit-ctrlk-link') !== '0';
        if (editing && ctrl && !shift && !alt && (key === 'k' || key === 'K') && ctrlKLink) return null;
        if (editing && ctrl && !shift && !alt && key >= '1' && key <= '6') return null;
        if (alt && !ctrl && !shift && key >= '1' && key <= '9') return 'tab:' + (parseInt(key, 10) - 1);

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
            if (shift && editing && (key === 'v' || key === 'V')) return 'pastePlain';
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
            if (!shift && !hasVditor() && (key === 'e' || key === 'E')) return 'recent';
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
        if (M.extras && M.extras.handleSlideshowKey(e)) return;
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
        if (M.editor) M.editor.bindSourceInput(false);

        var body = document.body;
        var hasVendor = !!vendorBaseUrl();
        var lazyMath = hasVendor && !window.katex && body && body.getAttribute('data-need-math') === '1';
        var lazyMermaid = hasVendor && !window.mermaid && body && body.getAttribute('data-need-mermaid') === '1';
        var lazyHljs = hasVendor && !window.hljs && body && body.getAttribute('data-need-hljs') === '1';
        var pending = [];

        if (M.editor) M.editor.stampInitialHashes();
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
        updateLongDocOptimization();
        refreshMiniToc();
        if (M.editor) M.editor.initIr();
        perfReport.init = perfNow();
        post('perf', 'init');

        // 标注 / 朗读 / 气泡只在阅读器里启用（导出的 HTML 没有宿主，用不上）
        if (!exporting) {
            window.addEventListener('mouseup', function (e) {
                if (irMode) return;
                if (M.extras && M.extras.bubbleContains(e.target)) return;
                if (M.extras && M.extras.annotPopContains(e.target)) return;
                setTimeout(function () {
                    if (!M.extras) { loadExtrasScript(); return; }
                    var info = M.extras.selectionInfo();
                    if (info) {
                        M.extras.hideAnnotPop();
                        M.extras.showBubble(info.rect);
                    } else {
                        M.extras.hideBubble();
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

                var fmTag = e.target && e.target.closest ? e.target.closest('.fm-tag') : null;
                if (fmTag) {
                    e.preventDefault();
                    e.stopPropagation();
                    var tagText = (fmTag.textContent || '').trim();
                    if (tagText) post('filterTag', tagText);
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
                    if (M.extras) M.extras.hideBubble();
                    if (M.extras) M.extras.showAnnotPop(mark);
                }
            });
            window.addEventListener('keydown', function (e) {
                if (e.key === 'Escape') {
                    if (M.extras) M.extras.hideBubble();
                    if (M.extras) M.extras.hideAnnotPop();
                    if (window.__mdviewerLightboxClose) window.__mdviewerLightboxClose();
                }
            });
            document.addEventListener('keydown', forwardShortcut, true);
            window.addEventListener('wheel', forwardWheel, { passive: false });
            document.addEventListener('mousedown', function (e) {
                if (!M.extras) return;
                if (!M.extras.bubbleContains(e.target)) M.extras.hideBubble();
                if (!M.extras.annotPopContains(e.target) && !(e.target && e.target.closest && e.target.closest('mark.annot'))) {
                    M.extras.hideAnnotPop();
                }
            });
            window.addEventListener('pagehide', function () {
                if (M.extras) M.extras.resetSpeech();
                if (M.editor) M.editor.disconnectVditor();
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
        if (!exporting && !editing && !M.extras) {
            setTimeout(loadExtrasScript, 60);
        }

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
