import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { JSDOM } from 'jsdom';

const here = path.dirname(fileURLToPath(import.meta.url));
const appJs = fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'app.js'), 'utf8');
const themesJson = JSON.parse(
  fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'themes.json'), 'utf8')
);

function makePage(bodyClass, bodyHtml, extraAttrs = '', preInit = null) {
  const dom = new JSDOM(
    `<!doctype html><html data-theme="github-light" data-mode="light"><head><title>测试</title></head><body class="${bodyClass}" ${extraAttrs}>${bodyHtml}</body></html>`,
    { url: 'https://md.local/view.html', runScripts: 'outside-only', pretendToBeVisual: true }
  );
  const w = dom.window;
  w.__msgs = [];
  w.__hostListeners = [];
  w.chrome = {
    webview: {
      postMessage: (m) => w.__msgs.push(m),
      addEventListener: (ev, fn) => {
        if (ev === 'message') w.__hostListeners.push(fn);
      },
      removeEventListener: () => {}
    }
  };
  if (preInit) preInit(w);
  w.eval(appJs);
  w.document.dispatchEvent(new w.Event('DOMContentLoaded'));
  return dom;
}

function sendHostMessage(window, data) {
  for (const fn of window.__hostListeners) fn({ data });
}

function messages(window, kind) {
  return window.__msgs.filter((m) => m.kind === kind);
}

test('分屏输入会发 sourceChanged 给宿主', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"><h1 id="a">A</h1><p>正文</p></div>' +
      '<textarea id="source"># A</textarea>'
  );
  const w = dom.window;
  const box = w.document.getElementById('source');
  box.value = '# A\n\n新内容';
  box.dispatchEvent(new w.Event('input', { bubbles: true }));

  const sent = messages(w, 'sourceChanged');
  assert.equal(sent.length, 1);
  assert.match(sent[0].payload, /新内容/);
  assert.equal(w.__mdviewer.getSource(), '# A\n\n新内容');
});

test('即时渲染加载不到 Vditor 时显示源码兜底且允许继续编辑', () => {
  const dom = makePage(
    'mode-ir',
    '<div class="editor-ir"><div class="ir-tip">加载中</div><div id="vditor"></div>' +
      '<textarea id="source" class="ir-source"># 兜底</textarea></div>'
  );
  const w = dom.window;
  assert.equal(w.document.body.classList.contains('ir-failed'), true);
  const box = w.document.getElementById('source');
  assert.equal(box.classList.contains('ir-fallback-source'), true);
  assert.match(w.document.querySelector('.ir-tip').textContent, /源码/);

  box.value = '# 兜底修改';
  box.dispatchEvent(new w.Event('input', { bubbles: true }));
  assert.equal(messages(w, 'sourceChanged').length, 1);
});

test('Vditor IR 传入 linkBase 且 setTheme 传递三参数代码高亮主题', () => {
  let capturedOptions = null;
  let themeCall = null;
  let storedValue = '# 标题\n\n![图](a.png)';

  const dom = makePage(
    'mode-ir',
    '<div class="editor-ir"><div class="ir-tip"></div><div id="vditor"></div>' +
      '<textarea id="source" class="ir-source"># 标题\n\n![图](a.png)</textarea></div>',
    'data-vendor-base="https://mdviewer.tmp/vendor/" data-doc-origin="https://md1.local"',
    (w) => {
      w.Vditor = function (id, options) {
        capturedOptions = options;
        this.getValue = () => storedValue;
        this.setValue = (v) => { storedValue = v; };
        this.insertValue = (v) => { storedValue += v; };
        this.setTheme = (a, b, c) => { themeCall = [a, b, c]; };
        if (options.after) options.after();
      };
    }
  );
  const w = dom.window;
  assert.ok(capturedOptions, 'Vditor 应该被初始化');
  assert.equal(capturedOptions.preview.markdown.linkBase, 'https://md1.local');
  assert.equal(messages(w, 'ready').length >= 1, true);

  sendHostMessage(w, { kind: 'theme', payload: { id: 'github-dark', mode: 'dark' } });
  assert.deepEqual(themeCall, ['dark', 'dark', 'github-dark']);

  sendHostMessage(w, { kind: 'replaceAssetLinks', payload: { 'a.png': 'doc.assets/a.png' } });
  assert.match(storedValue, /doc\.assets\/a\.png/);
});

test('导出 HTML 去掉脚本和编辑器 DOM，且保留 CSP file: 与清除朗读高亮', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><h1 id="a">标题</h1><p class="tts-active">正文</p>' +
      '<div class="code-block"><div class="code-toolbar"><button class="copy-btn">复制</button></div><pre><code>x = 1</code></pre></div>' +
      '<script>window.bad = 1</script></div>'
  );
  const w = dom.window;
  const html = w.__mdviewer.exportHtml(null);
  assert.match(html, /标题/);
  assert.doesNotMatch(html, /<script/i);
  assert.doesNotMatch(html, /window\.bad/);
  assert.doesNotMatch(html, /tts-active/);
  assert.doesNotMatch(html, /code-toolbar/);
  assert.match(html, /img-src[^"]*file:/i);
});

test('IR 模式下导出 HTML 保留 .vditor-ir__preview 预览块', () => {
  const dom = makePage(
    'mode-ir',
    '<div class="editor-ir"><div id="vditor"><div class="vditor-ir"><div class="vditor-reset">' +
      '<p>公式前</p><div class="vditor-ir__preview"><span class="katex">E=mc^2</span></div>' +
      '</div></div></div><textarea id="source" class="ir-source"></textarea></div>'
  );
  const html = dom.window.__mdviewer.exportHtml(null);
  assert.match(html, /E=mc\^2/);
});

test('applyFonts 传 null 时清空自定义 CSS 字体变量', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>内容</p></div>');
  const w = dom.window;
  sendHostMessage(w, { kind: 'fonts', payload: { body: '"Georgia", serif', code: null, heading: null } });
  assert.equal(w.document.body.style.getPropertyValue('--font-body'), '"Georgia", serif');

  sendHostMessage(w, { kind: 'fonts', payload: { body: null, code: null, heading: null } });
  assert.equal(w.document.body.style.getPropertyValue('--font-body'), '');
});

test('代码块工具栏包含复制和自动换行按钮且可切换', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><pre><code class="language-js">const a = 1;</code></pre></div>'
  );
  const w = dom.window;
  const block = w.document.querySelector('.code-block');
  const wrapBtn = w.document.querySelector('.wrap-btn');
  const copyBtn = w.document.querySelector('.copy-btn');
  assert.ok(block && wrapBtn && copyBtn);
  assert.equal(block.classList.contains('wrapped'), false);

  wrapBtn.click();
  assert.equal(block.classList.contains('wrapped'), true);
  wrapBtn.click();
  assert.equal(block.classList.contains('wrapped'), false);
});

test('copyRichHtml 剥离工具栏并返回带内联样式的纯净正文 HTML', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><h1>文章标题</h1><blockquote><p>引用内容</p></blockquote>' +
      '<pre><code>let x = 1;</code></pre></div>'
  );
  const html = dom.window.__mdviewer.copyRichHtml();
  assert.match(html, /文章标题/);
  assert.match(html, /引用内容/);
  assert.doesNotMatch(html, /copy-btn/);
  assert.doesNotMatch(html, /wrap-btn/);
});

test('快捷键忽略 AltGr(Ctrl+Alt) 并支持 Ctrl+N / Ctrl+W / Ctrl+Tab', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>内容</p></div>');
  const w = dom.window;

  // AltGr 组合键（ctrlKey + altKey）不应触发应用快捷键
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'n', ctrlKey: true, altKey: true, bubbles: true }));
  assert.equal(messages(w, 'shortcut').length, 0);

  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'n', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'w', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Tab', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Tab', ctrlKey: true, shiftKey: true, bubbles: true }));

  const actions = messages(w, 'shortcut').map((m) => m.payload);
  assert.deepEqual(actions, ['newDoc', 'closeTab', 'nextTab', 'prevTab']);
});

test('themes.json 所有 20 套主题变量完整且 monochrome 圆角带单位', () => {
  assert.equal(themesJson.length, 20);
  const mono = themesJson.find((t) => t.id === 'monochrome');
  assert.ok(mono);
  assert.equal(mono.vars['--radius'], '0px');

  const newsprint = themesJson.find((t) => t.id === 'newsprint');
  assert.ok(newsprint);
  assert.match(newsprint.vars['--font-body'] || '', /Georgia|serif/i);
});

test('typography 消息实时更新行高段距中英留白与代码块行号', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p>中English混排</p><pre><code class="language-js">const a = 1;\nconst b = 2;</code></pre></div>'
  );
  const w = dom.window;
  sendHostMessage(w, {
    kind: 'typography',
    payload: { lineHeight: 1.95, paraSpacing: 1.4, cjkAutoSpace: true, codeLineNumbers: true }
  });
  assert.equal(w.document.body.style.getPropertyValue('--line-height'), '1.95');
  assert.equal(w.document.body.style.getPropertyValue('--para-spacing'), '1.40em');
  assert.equal(w.document.body.classList.contains('cjk-autospace'), true);
  assert.equal(w.document.body.classList.contains('code-line-numbers'), true);
  const lines = w.document.querySelectorAll('.code-block pre code.has-lines .cl');
  assert.equal(lines.length, 2);
});

test('超长代码块自动提供折叠按钮且任务列表可点击勾选', () => {
  const longCode = Array.from({ length: 35 }, (_, i) => `line ${i + 1}`).join('\n');
  const dom = makePage(
    'read',
    `<div class="markdown-body"><ul><li class="task-list-item"><span class="task-box todo" data-task-index="0" role="checkbox" aria-checked="false">☐</span>待办</li></ul>` +
      `<pre><code class="language-text">${longCode}</code></pre></div>`
  );
  const w = dom.window;
  const foldBtn = w.document.querySelector('.fold-btn');
  const block = w.document.querySelector('.code-block');
  assert.ok(foldBtn && block);
  foldBtn.click();
  assert.equal(block.classList.contains('folded'), true);

  const box = w.document.querySelector('.task-box[data-task-index="0"]');
  box.click();
  assert.equal(box.classList.contains('done'), true);
  assert.equal(box.getAttribute('aria-checked'), 'true');
  const toggles = messages(w, 'toggleTask');
  assert.equal(toggles.length, 1);
  assert.equal(toggles[0].payload.index, 0);
});

test('Ctrl+G 转发 gotoLine 并打开行号浮层，回车后关闭', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"><h1 id="a">A</h1><p data-source-line="0">第一行</p>' +
      '<p data-source-line="3">第四行</p></div><textarea id="source"># A\n\n第一行\n第四行</textarea>'
  );
  const w = dom.window;
  w.scrollTo = () => {};

  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'g', ctrlKey: true, bubbles: true }));
  assert.deepEqual(messages(w, 'shortcut').map((m) => m.payload), ['gotoLine']);

  sendHostMessage(w, { kind: 'gotoLine', payload: '' });
  const panel = w.document.getElementById('goto-panel');
  assert.ok(panel);
  assert.equal(panel.hidden, false);

  const input = w.document.getElementById('goto-input');
  input.value = '4';
  input.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  assert.equal(panel.hidden, true);

  const box = w.document.getElementById('source');
  assert.equal(box.selectionStart, box.value.indexOf('第四行'));
});

test('专注段落消息切换 body 类，关闭后复原', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>一段正文</p><p>另一段</p></div>');
  const w = dom.window;

  sendHostMessage(w, { kind: 'focusReading', payload: '1' });
  assert.equal(w.document.body.classList.contains('focus-reading'), true);

  sendHostMessage(w, { kind: 'focusReading', payload: '0' });
  assert.equal(w.document.body.classList.contains('focus-reading'), false);
});

test('自动滚动消息切换状态类，停止后复原', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>长文</p></div>');
  const w = dom.window;
  w.requestAnimationFrame = () => 1;
  w.cancelAnimationFrame = () => {};

  sendHostMessage(w, { kind: 'autoScroll', payload: '2' });
  assert.equal(w.document.body.classList.contains('auto-scrolling'), true);
  assert.deepEqual(messages(w, 'autoScrollState').map((m) => m.payload), ['2']);

  sendHostMessage(w, { kind: 'autoScroll', payload: '0' });
  assert.equal(w.document.body.classList.contains('auto-scrolling'), false);
  assert.equal(messages(w, 'autoScrollState').at(-1).payload, '0');
});

test('幻灯片按标题分页、方向键翻页、Esc 退出', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><h1 id="a">第一页</h1><p>内容一</p>' +
      '<h1 id="b">第二页</h1><p>内容二</p><h2 id="c">第三页</h2><p>内容三</p></div>'
  );
  const w = dom.window;

  sendHostMessage(w, { kind: 'slideshow', payload: 'start' });
  const overlay = w.document.getElementById('slideshow');
  assert.ok(overlay);
  assert.equal(overlay.querySelector('.slideshow-count').textContent, '1 / 3');

  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  assert.equal(overlay.querySelector('.slideshow-count').textContent, '2 / 3');

  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  assert.equal(w.document.getElementById('slideshow'), null);
  assert.equal(messages(w, 'slideshowClosed').length, 1);
});

test('setSourceText 整篇替换源码并通知宿主', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"><p>正文</p></div><textarea id="source">旧内容</textarea>'
  );
  const w = dom.window;

  sendHostMessage(w, { kind: 'setSourceText', payload: '新内容\n第二行' });
  assert.equal(w.document.getElementById('source').value, '新内容\n第二行');
  assert.equal(messages(w, 'sourceChanged').length, 1);
});

test('点击 Wiki 双链与反向链接会通知宿主打开目标', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p><a class="wiki-link" href="#" data-wiki="目标">目标</a></p></div>'
  );
  const w = dom.window;

  const wiki = w.document.querySelector('a.wiki-link');
  wiki.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  assert.deepEqual(messages(w, 'openWiki').map((m) => m.payload), ['目标']);

  sendHostMessage(w, {
    kind: 'backlinks',
    payload:
      '<section id="wiki-backlinks"><a class="wiki-backlink" href="#" data-path="C:/docs/a.md">A</a></section>'
  });
  const backlink = w.document.querySelector('a.wiki-backlink');
  assert.ok(backlink);
  backlink.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  assert.deepEqual(messages(w, 'openBacklink').map((m) => m.payload), ['C:/docs/a.md']);
});

test('多色标注正确渲染配色类且 v0.7.0 新增快捷键全部转发', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>这是一段用于高亮测试的正文内容</p></div>');
  const w = dom.window;
  sendHostMessage(w, {
    kind: 'annotations',
    payload: [{ id: 'n1', start: 2, end: 6, quote: '一段用于', kind: 'highlight', note: '', color: 'green' }]
  });
  const mark = w.document.querySelector('mark.annot');
  assert.ok(mark);
  assert.equal(mark.classList.contains('annot-c-green'), true);

  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'h', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'p', ctrlKey: true, shiftKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 't', ctrlKey: true, shiftKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: '/', ctrlKey: true, bubbles: true }));
  w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'p', altKey: true, bubbles: true }));

  const actions = messages(w, 'shortcut').map((m) => m.payload);
  assert.deepEqual(actions, ['quickSwitch', 'findReplace', 'commandPalette', 'reopenTab', 'shortcutsHelp', 'pinWindow']);
});

test('跨多个文本节点的选区能算出偏移并弹出划词菜单', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p><strong>第一段加粗</strong>普通文字</p><p>第二段结尾</p></div>'
  );
  const w = dom.window;
  const d = w.document;
  const range = d.createRange();
  range.setStart(d.querySelector('strong').firstChild, 1);
  range.setEnd(d.querySelectorAll('p')[1].firstChild, 2);
  range.getBoundingClientRect = () => ({ top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 });
  const sel = { isCollapsed: false, rangeCount: 1, getRangeAt: () => range, removeAllRanges() {} };
  w.getSelection = () => sel;

  // 等页面初始 onScroll 的 requestAnimationFrame 先跑完（它会收起气泡）
  await new Promise((resolve) => setTimeout(resolve, 60));
  w.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise((resolve) => setTimeout(resolve, 60));
  const bubble = d.querySelector('.bubble');
  assert.ok(bubble && bubble.classList.contains('on'), '跨节点选区应弹出划词菜单');

  bubble.querySelector('button[data-act="highlight"][data-color="green"]')
    .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  const sent = messages(w, 'annotate');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].payload.text, '一段加粗普通文字第二');
  assert.equal(sent[0].payload.start, 1);
  assert.equal(sent[0].payload.end, 11);
  dom.window.close();
});

test('边界落在元素节点上的选区（三击选段）也能弹出划词菜单', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p><strong>第一段加粗</strong>普通文字</p><p>第二段结尾</p></div>'
  );
  const w = dom.window;
  const d = w.document;
  const p = d.querySelector('p');
  const range = d.createRange();
  range.setStart(p, 0);
  range.setEnd(p, p.childNodes.length);
  range.getBoundingClientRect = () => ({ top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 });
  const sel = { isCollapsed: false, rangeCount: 1, getRangeAt: () => range, removeAllRanges() {} };
  w.getSelection = () => sel;

  // 等页面初始 onScroll 的 requestAnimationFrame 先跑完（它会收起气泡）
  await new Promise((resolve) => setTimeout(resolve, 60));
  w.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise((resolve) => setTimeout(resolve, 60));
  const bubble = d.querySelector('.bubble');
  assert.ok(bubble && bubble.classList.contains('on'), '元素边界选区应弹出划词菜单');

  bubble.querySelector('button[data-act="copy"]').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  dom.window.close();
});

test('从文本节点选到元素边界时只截取选区内的文字', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p><strong>第一段加粗</strong>普通文字</p><p>第二段结尾</p></div>'
  );
  const w = dom.window;
  const d = w.document;
  const p = d.querySelector('p');
  const range = d.createRange();
  range.setStart(p.querySelector('strong').firstChild, 2);
  range.setEnd(p, p.childNodes.length);
  range.getBoundingClientRect = () => ({ top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 });
  const sel = { isCollapsed: false, rangeCount: 1, getRangeAt: () => range, removeAllRanges() {} };
  w.getSelection = () => sel;

  // 等页面初始 onScroll 的 requestAnimationFrame 先跑完（它会收起气泡）
  await new Promise((resolve) => setTimeout(resolve, 60));
  w.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
  await new Promise((resolve) => setTimeout(resolve, 60));
  const bubble = d.querySelector('.bubble');
  assert.ok(bubble && bubble.classList.contains('on'));

  bubble.querySelector('button[data-act="highlight"][data-color="blue"]')
    .dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  const sent = messages(w, 'annotate');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].payload.text, '段加粗普通文字');
  assert.equal(sent[0].payload.start, 2);
  assert.equal(sent[0].payload.end, 9);
  dom.window.close();
});

test('点击已有标注弹出操作菜单并可删除', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>这是一段用于点击菜单测试的正文</p></div>');
  const w = dom.window;
  const d = w.document;
  sendHostMessage(w, {
    kind: 'annotations',
    payload: [{ id: 'n1', start: 2, end: 8, quote: '一段用于点击', kind: 'highlight', note: '', color: 'pink' }]
  });
  const mark = d.querySelector('mark.annot');
  assert.ok(mark);

  mark.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  const pop = d.querySelector('.annot-pop');
  assert.ok(pop && pop.classList.contains('on'), '点击标注应弹出操作菜单');

  pop.querySelector('button[data-act="delete"]').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  const deleted = messages(w, 'editAnnot');
  assert.equal(deleted.length, 1);
  assert.equal(deleted[0].payload.act, 'delete');
  assert.equal(deleted[0].payload.id, 'n1');
});
