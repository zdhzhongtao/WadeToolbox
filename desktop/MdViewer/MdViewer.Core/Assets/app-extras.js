// MdViewer 扩展交互模块（阅读态首帧后懒加载，不阻塞首屏解析）
//   · 划词多色标注与批注气泡、TTS 朗读、专注段落、自动滚动、幻灯片放映、Ctrl+G 跳转行
(function () {
    'use strict';
    var M = window.__mdvInternal;
    if (!M) return;

    var post = M.post;
    var escapeHtml = M.escapeHtml;
    var root = M.root;
    var exporting = M.exporting;
    var sourceBox = M.sourceBox;
    var splitMode = M.splitMode;
    var irMode = M.irMode;
    var editing = M.editing;
    var fallbackCopy = M.fallbackCopy;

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
                if (parent.closest && parent.closest('.code-toolbar, .copy-btn, .wrap-btn, .fold-btn, .code-lang, .heading-anchor, .annot-pop, #back-top, .katex-mathml, .mermaid-wrap, .mermaid, .mermaid-toolbar, .mermaid-error, svg')) {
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
        if (M.editor) M.editor.setAnnotationsForVditor(annotations);   // Vditor 重渲染后要靠它重新套用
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
        var colorNames = { yellow: '黄色高亮', green: '绿色高亮', blue: '蓝色高亮', pink: '粉色高亮', underline: '下划线标注' };
        var swatches = '';
        for (var i = 0; i < colors.length; i++) {
            var c = colors[i];
            var activeCls = c === curColor ? ' active' : '';
            var label = c === 'underline' ? 'U' : '';
            var colorName = colorNames[c] || '高亮';
            swatches += '<button type="button" class="swatch' + activeCls + '" data-act="color" data-color="' + c + '" title="切换高亮色：' + colorName + '" aria-label="切换为' + colorName + '" aria-pressed="' + (c === curColor ? 'true' : 'false') + '">' + label + '</button>';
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
            '<button type="button" class="swatch" data-act="highlight" data-color="yellow" title="黄色高亮" aria-label="黄色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="green" title="绿色高亮" aria-label="绿色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="blue" title="蓝色高亮" aria-label="蓝色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="pink" title="粉色高亮" aria-label="粉色高亮"></button>' +
            '<button type="button" class="swatch" data-act="highlight" data-color="underline" title="下划线标注" aria-label="下划线标注">U</button>' +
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


    // ───────────────────────── 专注段落 ─────────────────────────

    function setFocusReading(on) {
        var enabled = on === true || on === 1 || on === '1' || on === 'true';
        document.body.classList.toggle('focus-reading', enabled);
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
        if (payload && typeof payload === 'object' && isFinite(Number(payload.line)) && Number(payload.line) > 0) {
            gotoTotalLines = isFinite(Number(payload.totalLines)) ? Number(payload.totalLines) : 0;
            jumpToLine(Number(payload.line));
            return;
        }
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


    M.extras = {
        applyAnnotations: applyAnnotations,
        measureAnnotations: measureAnnotations,
        handleSpeak: handleSpeak,
        resetSpeech: resetSpeech,
        setFocusReading: setFocusReading,
        setAutoScroll: setAutoScroll,
        stopAutoScroll: stopAutoScroll,
        startSlideshow: startSlideshow,
        closeSlideshow: closeSlideshow,
        handleSlideshowKey: handleSlideshowKey,
        openGotoPanel: openGotoPanel,
        closeGotoPanel: closeGotoPanel,
        hideBubble: hideBubble,
        hideAnnotPop: hideAnnotPop,
        selectionInfo: selectionInfo,
        showBubble: showBubble,
        showAnnotPop: showAnnotPop,
        bubbleContains: function (t) { return !!(bubble && bubble.contains(t)); },
        annotPopContains: function (t) { return !!(annotPop && annotPop.contains(t)); },
        clearAnnotationsState: function () { annotations = []; }
    };

    if (typeof M.onExtrasLoaded === 'function') M.onExtrasLoaded();
})();
