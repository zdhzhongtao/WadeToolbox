import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { JSDOM } from 'jsdom';

const here = path.dirname(fileURLToPath(import.meta.url));
const appJs = fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'app.js'), 'utf8');
const appEditorJs = fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'app-editor.js'), 'utf8');
const appExtrasJs = fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'app-extras.js'), 'utf8');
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
  if (/\bmode-(?:split|ir)\b/.test(bodyClass || '')) w.eval(appEditorJs);
  w.eval(appExtrasJs);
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

test('无 Mermaid 文档在 DOMContentLoaded 当次同步通知宿主 ready', () => {
  const dom = makePage('read', '<div class="markdown-body"><h1>快速首屏</h1><p>纯正文</p></div>');
  const w = dom.window;
  assert.equal(messages(w, 'ready').length, 1);
});

test('多代码块渐进高亮：前 4 块同步高亮，其余分帧高亮并保持行号与工具栏完整', () => {
  const rafQueue = [];
  const highlighted = [];
  const blocksHtml = Array.from({ length: 7 }, (_, i) =>
    `<pre><code class="language-js">const x${i} = ${i};\nconsole.log(x${i});</code></pre>`
  ).join('');

  const dom = makePage(
    'read',
    `<div class="markdown-body">${blocksHtml}</div>`,
    '',
    (w) => {
      w.requestAnimationFrame = (cb) => {
        rafQueue.push(cb);
        return rafQueue.length;
      };
      w.hljs = {
        highlightElement(el) {
          highlighted.push(el);
          el.classList.add('hljs');
          el.innerHTML = `<span class="hljs-keyword">const</span> x = 1;\n<span class="hljs-built_in">console</span>.log(x);`;
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;

  // 所有 7 块的工具栏必须首帧全部同步就绪
  assert.equal(d.querySelectorAll('.code-block').length, 7);
  assert.equal(d.querySelectorAll('.code-block .copy-btn').length, 7);
  assert.equal(d.querySelectorAll('.code-block .wrap-btn').length, 7);

  // 首屏仅同步高亮前 4 块，其余 3 块排队到下一帧
  assert.equal(highlighted.length, 4);
  assert.equal(d.querySelectorAll('code.hljs').length, 4);

  // 开启行号，验证后续分帧高亮也会补齐 .cl 行号包装
  sendHostMessage(w, {
    kind: 'typography',
    payload: { lineHeight: 1.75, paraSpacing: 0.9, cjkAutoSpace: false, codeLineNumbers: true }
  });

  // 逐帧清空 rAF 队列（排除 onScroll 的 rAF 回调，直到全部 7 块完成高亮）
  let guard = 0;
  while (rafQueue.length > 0 && guard++ < 20) {
    const fn = rafQueue.shift();
    fn(16 * guard);
  }

  assert.equal(highlighted.length, 7);
  assert.equal(d.querySelectorAll('code.hljs').length, 7);
  for (const code of d.querySelectorAll('.code-block pre code')) {
    assert.equal(code.classList.contains('has-lines'), true);
    assert.equal(code.querySelectorAll('.cl').length, 2);
  }
});

test('单壳页复用 swapDoc：原地换正文并触发 ready，不重复绑定任务勾选，终止旧文档延后高亮', () => {
  const rafQueue = [];
  let hlCount = 0;
  const oldBlocks = Array.from({ length: 6 }, (_, i) =>
    `<pre><code class="language-js">const old${i} = ${i};</code></pre>`
  ).join('');

  const dom = makePage(
    'read',
    `<div class="markdown-body"><h1 id="old">旧文档</h1>${oldBlocks}</div>`,
    'data-doc-id="1" data-vendor-base="https://mdviewer.tmp/vendor/"',
    (w) => {
      w.scrollTo = () => {};
      w.requestAnimationFrame = (cb) => {
        rafQueue.push(cb);
        return rafQueue.length;
      };
      w.hljs = {
        highlightElement(el) {
          hlCount++;
          el.classList.add('hljs');
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  assert.equal(messages(w, 'ready').length, 1);
  assert.equal(hlCount, 4);

  // 追加旧文档反向链接，验证 swapDoc 会清理
  sendHostMessage(w, {
    kind: 'backlinks',
    payload: '<section id="wiki-backlinks"><a class="wiki-backlink" data-path="x.md">X</a></section>'
  });
  assert.ok(d.getElementById('wiki-backlinks'));

  // 热切到第二篇文档（含待办项 + 代码块 + 表格）
  sendHostMessage(w, {
    kind: 'swapDoc',
    payload: {
      docId: '2',
      title: '第二篇.md',
      wide: true,
      bodyHtml:
        '<h1 id="new-title">新文档</h1>' +
        '<ul><li><span class="task-box todo" data-task-index="0" role="checkbox" aria-checked="false">☐</span> 待办</li></ul>' +
        '<pre><code class="language-ts">const b = 2;</code></pre>' +
        '<table><thead><tr><th>A</th></tr></thead><tbody><tr><td>2</td></tr><tr><td>1</td></tr></tbody></table>',
      needMath: false,
      needMermaid: false,
      needHighlight: true
    }
  });

  assert.equal(d.title, '第二篇.md');
  assert.equal(d.body.getAttribute('data-doc-id'), '2');
  assert.equal(d.body.classList.contains('wide'), true);
  assert.equal(d.getElementById('wiki-backlinks'), null);
  assert.equal(d.querySelectorAll('.code-block').length, 1);
  assert.equal(d.querySelectorAll('.table-wrap').length, 1);
  assert.equal(messages(w, 'ready').length, 2);

  // 跑完队列里残留的旧文档延后高亮 rAF：docGen 变化后绝不重复高亮旧块
  const hlAfterSwap = hlCount;
  assert.equal(hlAfterSwap, 5);
  let guard = 0;
  while (rafQueue.length > 0 && guard++ < 20) {
    const fn = rafQueue.shift();
    fn(16 * guard);
  }
  assert.equal(hlCount, hlAfterSwap, '旧文档残留的延后高亮必须被取消');

  // 任务复选框委托只应绑定一次，点击只发 1 条 toggleTask
  const box = d.querySelector('.task-box');
  box.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  assert.equal(messages(w, 'toggleTask').length, 1);
  assert.equal(messages(w, 'toggleTask')[0].payload.index, 0);

  // clearDoc 应清空正文且保持壳页存活
  sendHostMessage(w, { kind: 'clearDoc', payload: '' });
  assert.equal(d.querySelector('.markdown-body').innerHTML, '');
});

test('单壳页热切按需加载 KaTeX 与 highlight.js（首屏纯文本 -> 二篇含公式和代码）', async () => {
  const appendedScripts = [];
  const appendedLinks = [];

  const dom = makePage(
    'read',
    '<div class="markdown-body"><h1>纯文本</h1><p>没有公式也没有代码</p></div>',
    'data-doc-id="1" data-vendor-base="https://mdviewer.tmp/vendor/"',
    (w) => {
      w.scrollTo = () => {};
      const origAppend = w.document.head.appendChild.bind(w.document.head);
      w.document.head.appendChild = (node) => {
        const res = origAppend(node);
        if (node.tagName === 'LINK') appendedLinks.push(node.href);
        if (node.tagName === 'SCRIPT') {
          appendedScripts.push(node.src);
          queueMicrotask(() => {
            if (node.src.includes('katex')) {
              w.katex = {
                render(tex, el) {
                  el.innerHTML = `<span class="katex">${tex}</span>`;
                }
              };
            } else if (node.src.includes('highlight')) {
              w.hljs = {
                highlightElement(el) {
                  el.classList.add('hljs');
                }
              };
            }
            if (typeof node.onload === 'function') node.onload();
          });
        }
        return res;
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  assert.equal(messages(w, 'ready').length, 1);

  sendHostMessage(w, {
    kind: 'swapDoc',
    payload: {
      docId: '2',
      title: '公式与代码.md',
      wide: false,
      bodyHtml: '<p><span class="math">\\(E=mc^2\\)</span></p><pre><code class="language-js">const x = 1;</code></pre>',
      needMath: true,
      needMermaid: false,
      needHighlight: true
    }
  });

  // 等待动态脚本微任务与 Promise.all 结算
  await new Promise((r) => setTimeout(r, 20));

  assert.ok(appendedLinks.some((u) => u.endsWith('/katex.min.css')));
  assert.ok(appendedScripts.some((u) => u.endsWith('/katex.min.js')));
  assert.ok(appendedScripts.some((u) => u.endsWith('/highlight.min.js')));
  assert.ok(d.querySelector('.katex'), '动态加载 KaTeX 后应完成公式渲染');
  assert.ok(d.querySelector('code.hljs'), '动态加载 highlight.js 后应补齐代码高亮');
  assert.equal(messages(w, 'ready').length, 2, '动态加载 KaTeX 完成后应通知宿主 ready');
});

test('exportHtml 会剥离 md-doc.local 虚拟域与 _mdv 缓存版本号', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<p><img src="https://md-doc.local/img/demo.png?_mdv=7" alt="图"></p>' +
      '<p><a href="https://md-doc.local/sub/a.md">链接</a></p>' +
    '</div>'
  );
  const exported = dom.window.__mdviewer.exportHtml();
  assert.match(exported, /src="img\/demo\.png"/);
  assert.doesNotMatch(exported, /_mdv=/);
  assert.doesNotMatch(exported, /md-doc\.local/);
  assert.match(exported, /href="sub\/a\.md"/);
});

test('侧栏隐藏时迷你大纲显示并支持点击跳转，导出 HTML 时被彻底剥离', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<h1 id="sec-1">第一章</h1><p>内容一</p>' +
      '<h2 id="sec-2">第二节</h2><p>内容二</p>' +
      '<h3 id="sec-3">第三小节</h3><p>内容三</p>' +
    '</div><aside id="mini-toc" aria-label="迷你大纲" class="mini-toc-hidden"></aside>'
  );
  const w = dom.window;
  const d = w.document;
  const mini = d.getElementById('mini-toc');
  assert.ok(mini, '应存在 #mini-toc 元素');
  assert.equal(mini.querySelectorAll('.mini-toc-tick').length, 3);
  assert.equal(mini.querySelectorAll('.mini-toc-item').length, 3);

  // 侧栏展开时隐藏
  sendHostMessage(w, { kind: 'sidebarState', payload: { visible: true, miniTocEnabled: true } });
  assert.ok(mini.classList.contains('mini-toc-hidden'), '侧栏展开时迷你大纲应隐藏');

  // 侧栏收起且开启时显示
  sendHostMessage(w, { kind: 'sidebarState', payload: { visible: false, miniTocEnabled: true } });
  assert.ok(!mini.classList.contains('mini-toc-hidden'), '侧栏收起时迷你大纲应显示');

  // 点击第 2 项触发滚动
  let scrolledTarget = null;
  const h2 = d.getElementById('sec-2');
  h2.scrollIntoView = () => { scrolledTarget = 'sec-2'; };
  mini.querySelectorAll('.mini-toc-item')[1].click();
  assert.equal(scrolledTarget, 'sec-2', '点击迷你大纲项应滚动到目标标题');

  // 导出 HTML 中绝不能残留 #mini-toc
  const exported = w.__mdviewer.exportHtml();
  assert.doesNotMatch(exported, /id="mini-toc"/);
});

test('外部热重载 highlightChangedLines 精准高亮匹配块且支持跳转', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<h1 id="t" data-source-line="0">标题</h1>' +
      '<p data-source-line="2">第一段未修改</p>' +
      '<p data-source-line="5">第二段由 AI 更新</p>' +
    '</div>'
  );
  const w = dom.window;
  const d = w.document;
  sendHostMessage(w, { kind: 'highlightChangedLines', payload: [{ StartLine: 5, EndLine: 6 }] });

  const ps = d.querySelectorAll('.markdown-body p');
  assert.equal(ps[0].classList.contains('md-changed-block'), false);
  assert.equal(ps[1].classList.contains('md-changed-block'), true);

  let scrolled = false;
  ps[1].scrollIntoView = () => { scrolled = true; };
  sendHostMessage(w, { kind: 'scrollToChangedBlock', payload: '1' });
  assert.equal(scrolled, true);
});

test('分屏编辑粘贴含语义 HTML 时转发 pasteRichHtml 给宿主转 Markdown', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"></div><textarea id="source"></textarea>'
  );
  const w = dom.window;
  const box = w.document.getElementById('source');
  const pasteEv = new w.Event('paste', { bubbles: true, cancelable: true });
  pasteEv.clipboardData = {
    items: [],
    getData: (type) => type === 'text/html' ? '<h2>标题</h2><p><strong>加粗</strong></p>' : '标题\n加粗'
  };
  box.dispatchEvent(pasteEv);

  assert.equal(pasteEv.defaultPrevented, true);
  const sent = messages(w, 'pasteRichHtml');
  assert.equal(sent.length, 1);
  assert.match(sent[0].payload.html, /<strong>加粗<\/strong>/);
});

test('分屏块级 Diff Patch 修改中间段落时保留首尾未改 Mermaid DOM 引用不重算', () => {
  let mermaidRunCount = 0;
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body">' +
      '<pre data-source-line="0"><code class="language-mermaid">graph TD; A--&gt;B;</code></pre>' +
      '<p data-source-line="4">原始段落</p>' +
      '<pre data-source-line="6"><code class="language-mermaid">graph LR; C--&gt;D;</code></pre>' +
    '</div><textarea id="source"></textarea>',
    '',
    (w) => {
      w.mermaid = {
        initialize: () => {},
        run: ({ nodes }) => {
          mermaidRunCount += nodes.length;
          for (const n of nodes) {
            n.setAttribute('data-processed', 'true');
            n.innerHTML = '<svg class="mock-svg"></svg>';
          }
          return Promise.resolve();
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  const beforeMermaids = d.querySelectorAll('.markdown-body .mermaid');
  assert.equal(beforeMermaids.length, 2, '初始应渲染 2 个 Mermaid 容器');
  const firstRef = beforeMermaids[0];
  const secondRef = beforeMermaids[1];
  const initialRuns = mermaidRunCount;

  // 仅修改中间段落且让下方 Mermaid 的 data-source-line 偏移（6 -> 9）
  sendHostMessage(w, {
    kind: 'previewHtml',
    payload:
      '<pre data-source-line="0"><code class="language-mermaid">graph TD; A--&gt;B;</code></pre>' +
      '<p data-source-line="4">修改后的段落内容</p>' +
      '<p data-source-line="6">新增一行</p>' +
      '<pre data-source-line="9"><code class="language-mermaid">graph LR; C--&gt;D;</code></pre>'
  });

  const afterMermaids = d.querySelectorAll('.markdown-body .mermaid');
  assert.equal(afterMermaids.length, 2);
  assert.strictEqual(afterMermaids[0], firstRef, '首个未改 Mermaid DOM 引用必须严格复用');
  assert.strictEqual(afterMermaids[1], secondRef, '尾部未改 Mermaid DOM 引用必须严格复用');
  assert.equal(afterMermaids[1].getAttribute('data-source-line'), '9', '复用节点的行号应同步更新');
  assert.equal(mermaidRunCount, initialRuns, '未改动图表不应触发 mermaid.run 重算');
  assert.match(d.querySelector('.markdown-body').textContent, /修改后的段落内容/);
});

test('分屏编辑 / 斜杠菜单触发过滤插入与 Enter 智能续行及 2 空格 Tab 缩进', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"></div><textarea id="source"></textarea>'
  );
  const w = dom.window;
  const d = w.document;
  const box = d.getElementById('source');

  // 1. 输入 /tab 触发斜杠菜单并过滤出表格，回车插入
  box.value = '/tab';
  box.setSelectionRange(4, 4);
  box.dispatchEvent(new w.Event('input', { bubbles: true }));

  const menu = d.getElementById('slash-menu');
  assert.ok(menu && menu.style.display !== 'none', '输入 /tab 应弹出斜杠菜单');
  assert.match(menu.textContent, /表格/);

  const enterEv = new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  box.dispatchEvent(enterEv);
  assert.equal(enterEv.defaultPrevented, true);
  assert.match(box.value, /\| 列 1 \| 列 2 \| 列 3 \|/);
  assert.equal(menu.style.display, 'none', '插入后斜杠菜单应关闭');

  // 2. 有序列表智能续行（1. 条目 -> 2. ）
  box.value = '1. 第一项';
  box.setSelectionRange(box.value.length, box.value.length);
  const listEnter = new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  box.dispatchEvent(listEnter);
  assert.equal(listEnter.defaultPrevented, true);
  assert.equal(box.value, '1. 第一项\n2. ');

  // 3. 空列表项再次回车自动清除前缀
  const emptyEnter = new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
  box.dispatchEvent(emptyEnter);
  assert.equal(emptyEnter.defaultPrevented, true);
  assert.equal(box.value, '1. 第一项\n');

  // 4. 多行 Tab 2 空格缩进 + Shift+Tab 反缩进
  box.value = 'lineA\nlineB';
  box.setSelectionRange(0, box.value.length);
  box.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
  assert.equal(box.value, '  lineA\n  lineB');

  box.setSelectionRange(0, box.value.length);
  box.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
  assert.equal(box.value, 'lineA\nlineB');
});

test('点击正文 Front Matter 标签转发 filterTag 且超长文档启用 content-visibility 并在查找时暂停', () => {
  let blocks = '<div class="frontmatter"><div class="fm-tags"><span class="fm-tag">架构</span></div></div>';
  for (let i = 0; i < 160; i++) blocks += `<p>段落 ${i}</p>`;

  const dom = makePage('read', `<div class="markdown-body">${blocks}</div>`);
  const w = dom.window;
  const d = w.document;

  assert.equal(d.body.classList.contains('long-doc'), true, '超过 150 块应开启 long-doc 优化类');
  sendHostMessage(w, { kind: 'findActive', payload: '1' });
  assert.equal(d.body.classList.contains('find-active'), true, '查找开启时应挂 find-active 暂停 content-visibility');
  sendHostMessage(w, { kind: 'findActive', payload: '0' });
  assert.equal(d.body.classList.contains('find-active'), false);

  d.querySelector('.fm-tag').click();
  const sent = messages(w, 'filterTag');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].payload, '架构');
});

test('点击正文 mousedown 不抛 ReferenceError 且分屏 restore / 多次 Patch / /math / 静默 setSourceText 均正常', () => {
  // 1. 阅读态 mousedown 不抛 bubble/annotPop 未定义异常
  const readDom = makePage('read', '<div class="markdown-body"><p>hello</p></div>');
  const rw = readDom.window;
  let readErr = null;
  rw.addEventListener('error', (ev) => { readErr = ev.error || ev.message; });
  rw.document.dispatchEvent(new rw.MouseEvent('mousedown', { bubbles: true }));
  assert.equal(readErr, null, 'document mousedown 不得抛出 ReferenceError');

  // 2. 分屏 restore 不抛 syncScrollFromPage 未定义异常
  const splitDom = makePage(
    'mode-split',
    '<div class="markdown-body"><ul class="contains-task-list"><li><span class="task-box todo" data-task-index="0">☐</span> 任务</li></ul></div><textarea id="source">- [ ] 任务</textarea>'
  );
  const sw = splitDom.window;
  const sd = sw.document;
  sw.scrollTo = () => {};
  let splitErr = null;
  sw.addEventListener('error', (ev) => { splitErr = ev.error || ev.message; });
  sendHostMessage(sw, { kind: 'restore', payload: { y: 100, ratio: 0.2 } });
  assert.equal(splitErr, null, '分屏 restore 不得抛出 syncScrollFromPage 未定义错误');

  // 3. 分屏多次 previewHtml Patch 后点击任务复选框只发送 1 次 toggleTask
  for (let i = 0; i < 4; i++) {
    sendHostMessage(sw, {
      kind: 'previewHtml',
      payload: `<p>段落 ${i}</p><ul class="contains-task-list"><li><span class="task-box todo" data-task-index="0">☐</span> 任务 ${i}</li></ul>`
    });
  }
  sd.querySelector('.task-box').click();
  assert.equal(messages(sw, 'toggleTask').length, 1, '多次分屏 Patch 后任务勾选不得重复触发');

  // 4. /math 斜杠命令插入标准双美元 $$ 公式块
  const box = sd.getElementById('source');
  box.value = '/math';
  box.setSelectionRange(5, 5);
  box.dispatchEvent(new sw.Event('input', { bubbles: true }));
  box.dispatchEvent(new sw.KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  assert.match(box.value, /^\$\$\nE = mc\^2\n\$\$\n$/, '/math 必须插入双美元 $$ 公式块');

  // 5. setSourceText 传 silent:true 时只静默更新编辑区不回发 sourceChanged
  const beforeChanged = messages(sw, 'sourceChanged').length;
  sendHostMessage(sw, { kind: 'setSourceText', payload: { text: '# 磁盘最新内容', silent: true } });
  assert.equal(box.value, '# 磁盘最新内容');
  assert.equal(messages(sw, 'sourceChanged').length, beforeChanged, '静默回填源码不得触发 sourceChanged 重新标脏');
});







test('exportInlineHtmlForWechat 内联关键样式、剥离控件并把外链整理为脚注', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<h1>文章标题</h1>' +
      '<p>正文 <a href="https://example.com/a">外链</a> 和 <code>inline()</code></p>' +
      '<blockquote><p>引用内容</p></blockquote>' +
      '<div class="code-block"><div class="code-toolbar"><button class="copy-btn">复制</button></div>' +
      '<pre><code class="language-js"><span class="hljs-keyword">const</span> a = 1;</code></pre></div>' +
      '<div class="table-wrap"><table><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table></div>' +
      '<img class="zoomable" src="a.png" alt="图">' +
    '</div>'
  );
  const html = dom.window.__mdviewer.exportInlineHtmlForWechat();

  assert.match(html, /^<section style="font-family:/);
  assert.match(html, /<h1 style="[^"]*font-size:26px/);
  assert.match(html, /<blockquote style="[^"]*border-left:4px solid/);
  assert.match(html, /<pre style="[^"]*background:/);
  assert.match(html, /<code style="[^"]*font-family:/);
  assert.match(html, /<th style="[^"]*background:/);
  assert.match(html, /<td style="[^"]*border:1px solid/);
  assert.match(html, /<img[^>]*style="[^"]*max-width:100%/);
  assert.doesNotMatch(html, /code-toolbar/);
  assert.doesNotMatch(html, /copy-btn/);
  assert.doesNotMatch(html, /<style/);
  assert.doesNotMatch(html, /var\(--/);
  assert.doesNotMatch(html, /<a /);
  assert.match(html, /外链\[1\]/);
  assert.match(html, /参考链接/);
  assert.match(html, /https:\/\/example\.com\/a/);
  assert.doesNotMatch(html, /zoomable/);
});

test('exportInlineHtmlForWechat 关闭脚注时保留原链接', () => {
  const dom = makePage('read', '<div class="markdown-body"><p><a href="https://example.com/x">外链</a></p></div>');
  const html = dom.window.__mdviewer.exportInlineHtmlForWechat(false);
  assert.match(html, /<a href="https:\/\/example\.com\/x" style="[^"]*color:/);
  assert.doesNotMatch(html, /参考链接/);
});

test('exportHtmlForWord 把 Mermaid SVG 栅格化为内联 PNG 图片', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><div class="mermaid" data-src="graph TD; A--&gt;B;">' +
      '<svg viewBox="0 0 100 50" width="100" height="50"><text>A</text></svg></div><p>正文</p></div>',
    '',
    (w) => {
      w.Image = function () {
        const self = this;
        Object.defineProperty(self, 'src', {
          set(v) {
            self._src = v;
            setTimeout(() => { if (typeof self.onload === 'function') self.onload(); }, 0);
          }
        });
      };
      w.HTMLCanvasElement.prototype.getContext = function () {
        return { fillStyle: '', fillRect() {}, drawImage() {} };
      };
      w.HTMLCanvasElement.prototype.toDataURL = function () { return 'data:image/png;base64,AAAA'; };
    }
  );
  const html = await dom.window.__mdviewer.exportHtmlForWord(null);
  assert.match(html, /<img src="data:image\/png;base64,AAAA" alt="Mermaid 图表"/);
  assert.doesNotMatch(html, /<svg/);
  assert.match(html, /正文/);
});

test('Mermaid 灯箱工具条含保存 SVG / 复制 SVG / 保存 PNG / 重置比例并可导出 PNG', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><pre><code class="language-mermaid">graph TD; A--&gt;B;</code></pre></div>',
    '',
    (w) => {
      w.mermaid = {
        initialize() {},
        run({ nodes }) {
          for (const n of nodes) n.innerHTML = '<svg viewBox="0 0 100 50" width="100" height="50"><text>A</text></svg>';
          return Promise.resolve();
        }
      };
      w.Image = function () {
        const self = this;
        Object.defineProperty(self, 'src', {
          set(v) {
            self._src = v;
            setTimeout(() => { if (typeof self.onload === 'function') self.onload(); }, 0);
          }
        });
      };
      w.HTMLCanvasElement.prototype.getContext = function () {
        return { fillStyle: '', fillRect() {}, drawImage() {} };
      };
      w.HTMLCanvasElement.prototype.toDataURL = function () { return 'data:image/png;base64,AAAA'; };
    }
  );
  const w = dom.window;
  await new Promise((resolve) => setTimeout(resolve, 20));

  const box = w.document.querySelector('.mermaid');
  assert.ok(box, '应渲染出 Mermaid 容器');
  box.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));

  const overlay = w.document.querySelector('.lightbox');
  assert.ok(overlay && overlay.classList.contains('on'), '点击 Mermaid 应打开灯箱');
  const labels = Array.from(overlay.querySelectorAll('.lightbox-btn')).map((b) => b.textContent);
  assert.ok(labels.includes('保存 SVG'));
  assert.ok(labels.includes('复制 SVG'));
  assert.ok(labels.includes('保存 PNG'));
  assert.ok(labels.includes('重置比例'));

  const pngBtn = Array.from(overlay.querySelectorAll('.lightbox-btn')).find((b) => b.textContent === '保存 PNG');
  pngBtn.click();
  await new Promise((resolve) => setTimeout(resolve, 20));
  const sent = messages(w, 'exportPng');
  assert.equal(sent.length, 1);
  assert.equal(sent[0].payload, 'AAAA');

  // 切换主题时灯箱自动关闭（避免残留旧主题配色的克隆图）
  sendHostMessage(w, { kind: 'theme', payload: { id: 'github-dark', mode: 'dark' } });
  assert.equal(overlay.classList.contains('on'), false);
  await new Promise((resolve) => setTimeout(resolve, 10));
});

test('金句卡片生成主题容器并可移除，导出 HTML 时不残留', () => {
  const dom = makePage('read', '<div class="markdown-body"><p>正文</p></div>');
  const w = dom.window;
  const rectRaw = w.__mdviewer.buildQuoteCard('金句一句', '文档标题');
  assert.ok(rectRaw && rectRaw !== '');
  const rect = JSON.parse(rectRaw);
  assert.ok(typeof rect.width === 'number' && typeof rect.height === 'number');

  const stage = w.document.getElementById('quote-card-stage');
  assert.ok(stage, '应创建金句卡片容器');
  assert.match(stage.textContent, /金句一句/);
  assert.match(stage.textContent, /— 文档标题/);
  assert.match(stage.getAttribute('style'), /width:750px/);

  const html = w.__mdviewer.exportHtml(null);
  assert.doesNotMatch(html, /quote-card-stage/);

  w.__mdviewer.removeQuoteCard();
  assert.equal(w.document.getElementById('quote-card-stage'), null);
  assert.equal(w.__mdviewer.buildQuoteCard('   ', '标题'), '');
});

test('复制富文本与公众号格式会把虚拟域名还原为相对路径', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p><img src="https://md1.local/img/demo.png?_mdv=7" alt="图"></p>' +
      '<p><a href="https://md1.local/sub/other.md">站内链接</a></p></div>'
  );
  const w = dom.window;

  const rich = w.__mdviewer.copyRichHtml();
  assert.match(rich, /src="img\/demo\.png"/);
  assert.doesNotMatch(rich, /md1\.local/);

  const wechat = w.__mdviewer.exportInlineHtmlForWechat();
  assert.match(wechat, /src="img\/demo\.png"/);
  assert.doesNotMatch(wechat, /md1\.local/);
  assert.doesNotMatch(wechat, /参考链接/, '站内相对链接不应被当成外链脚注');
  assert.match(wechat, /<a href="sub\/other\.md" style=/);
});

test('EPUB 虚拟域名还原、公众号五色批注内联与纯视图标题折叠', () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<h1 id="s1">章节一</h1>' +
      '<p><img src="https://epub3.local/OEBPS/cover.jpg" alt="封面">' +
      '<mark class="annot annot-c-green" data-color="green">绿高亮</mark>' +
      '<mark class="annot annot-c-underline" data-color="underline">下划线</mark></p>' +
      '<h2 id="s2">子节</h2><p>内容</p>' +
      '</div>'
  );
  const w = dom.window;
  const wechat = w.__mdviewer.exportInlineHtmlForWechat(true);
  assert.match(wechat, /src="OEBPS\/cover\.jpg"/);
  assert.doesNotMatch(wechat, /epub3\.local/);
  assert.match(wechat, /border-bottom:2px solid/);

  const foldBtn = w.document.querySelector('#s1 .heading-fold-btn');
  assert.ok(foldBtn, '标题应带折叠按钮');
  assert.ok(foldBtn.querySelector('svg'), '折叠按钮应使用 SVG 箭头而非原生字符');
  assert.equal(foldBtn.textContent, '', '折叠按钮不应向标题 textContent 混入字符');
  foldBtn.click();
  assert.equal(w.document.querySelector('#s2').classList.contains('heading-folded-hidden'), true);
  // 导出 HTML 与复制富文本时折叠按钮与隐藏状态会被清除
  const exported = w.__mdviewer.exportHtml();
  assert.doesNotMatch(exported, /heading-fold-btn/);
  assert.doesNotMatch(exported, /heading-folded-hidden/);
  const rich = w.__mdviewer.copyRichHtml();
  assert.doesNotMatch(rich, /heading-fold-btn/);
});

test('分屏编辑快捷键、自动配对与离线图表卡片可用', () => {
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body"><p>预览</p></div><textarea id="source">hello</textarea>'
  );
  const w = dom.window;
  const box = w.document.getElementById('source');
  box.focus();
  box.setSelectionRange(0, 5);
  box.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'b', ctrlKey: true, bubbles: true, cancelable: true }));
  assert.equal(box.value, '**hello**');

  // Ctrl+Shift+T 不应被编辑态劫持为建表，仍保持软件内恢复标签
  box.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'T', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true }));
  assert.ok(messages(w, 'shortcut').some((m) => m.payload === 'reopenTab'));

  // 自动配对括号
  box.value = '';
  box.setSelectionRange(0, 0);
  box.dispatchEvent(new w.KeyboardEvent('keydown', { key: '(', bubbles: true, cancelable: true }));
  assert.equal(box.value, '()');

  // PlantUML 离线未装扩展时降级卡片展示
  const dom2 = makePage(
    'read',
    '<div class="markdown-body"><pre><code class="language-plantuml">@startuml\n@enduml</code></pre></div>'
  );
  assert.ok(dom2.window.document.querySelector('.diagram-ext-fallback'), 'PlantUML 应渲染为离线降级卡片');
});

test('滚动后挂载 is-scrolled 过渡阴影且 readbar 位于底部不干扰融合标签', async () => {
  const styleCss = fs.readFileSync(path.join(here, '..', 'MdViewer.Core', 'Assets', 'style.css'), 'utf8');
  const rbMatch = /#readbar\s*\{([^}]*)\}/.exec(styleCss);
  assert.ok(rbMatch, 'style.css 应定义 #readbar');
  assert.match(rbMatch[1], /bottom:\s*0/);
  assert.doesNotMatch(rbMatch[1], /(?<![a-z-])top:\s*0\s*;/);

  const dom = makePage('read', '<div class="markdown-body"><p>内容</p></div>');
  const w = dom.window;
  Object.defineProperty(w, 'scrollY', { value: 120, configurable: true });
  w.dispatchEvent(new w.Event('scroll'));
  await new Promise((r) => w.requestAnimationFrame(() => r()));
  assert.equal(w.document.body.classList.contains('is-scrolled'), true);

  const exported = w.__mdviewer.exportHtml(null);
  assert.doesNotMatch(exported, /class="[^"]*\bis-scrolled\b/);
});

test('分屏强制刷新 previewHtml(force:true) 重建右侧 DOM 与 Mermaid，且后续增量 Patch 仍复用哈希', async () => {
  let mermaidRunCount = 0;
  const dom = makePage(
    'mode-split',
    '<div class="markdown-body">' +
      '<pre data-source-line="0"><code class="language-mermaid">graph TD; A--&gt;B;</code></pre>' +
      '<p data-source-line="4"><img src="https://md1.local/pic.png?_mdv=1-1" alt="图"></p>' +
    '</div><textarea id="source"># 原文\n\n保持选区</textarea>',
    '',
    (w) => {
      w.scrollTo = () => {};
      w.mermaid = {
        initialize: () => {},
        run: ({ nodes }) => {
          mermaidRunCount += nodes.length;
          for (const n of nodes) {
            n.setAttribute('data-processed', 'true');
            n.innerHTML = '<svg class="mock-svg"></svg>';
          }
          return Promise.resolve();
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  const box = d.getElementById('source');
  box.setSelectionRange(2, 4);

  await new Promise((resolve) => setTimeout(resolve, 20));
  const beforeMermaid = d.querySelector('.markdown-body .mermaid');
  assert.ok(beforeMermaid, '初始应渲染 Mermaid 容器');
  const initialRuns = mermaidRunCount;
  assert.equal(initialRuns, 1, '初始应执行 1 次 mermaid.run');

  // 即使 Mermaid 块哈希未变，force: true 也必须重建右侧 DOM 并重跑 mermaid.run，同时刷新图片 _mdv 参数
  sendHostMessage(w, {
    kind: 'previewHtml',
    payload: {
      force: true,
      html:
        '<pre data-source-line="0"><code class="language-mermaid">graph TD; A--&gt;B;</code></pre>' +
        '<p data-source-line="4"><img src="https://md1.local/pic.png?_mdv=1-2" alt="图"></p>'
    }
  });
  await new Promise((resolve) => setTimeout(resolve, 20));

  const afterMermaid = d.querySelector('.markdown-body .mermaid');
  assert.ok(afterMermaid, '强制刷新后应存在 Mermaid 容器');
  assert.notStrictEqual(afterMermaid, beforeMermaid, 'force: true 应重建右侧 DOM');
  assert.ok(mermaidRunCount > initialRuns, 'force: true 应重新执行 mermaid.run');
  assert.equal(d.querySelector('.markdown-body img').getAttribute('src'), 'https://md1.local/pic.png?_mdv=1-2');
  assert.equal(box.value, '# 原文\n\n保持选区', '左侧源码不应被修改');
  assert.equal(box.selectionStart, 2, '左侧光标选区起点应保留');
  assert.equal(box.selectionEnd, 4, '左侧光标选区终点应保留');

  // 强制刷新后应已补打 data-raw-hash，后续普通字符串增量 Patch 仍能复用未改 Mermaid 节点
  const runsAfterForce = mermaidRunCount;
  sendHostMessage(w, {
    kind: 'previewHtml',
    payload:
      '<pre data-source-line="0"><code class="language-mermaid">graph TD; A--&gt;B;</code></pre>' +
      '<p data-source-line="4"><img src="https://md1.local/pic.png?_mdv=1-2" alt="图"></p>' +
      '<p data-source-line="6">追加段落</p>'
  });
  await new Promise((resolve) => setTimeout(resolve, 20));

  assert.strictEqual(d.querySelector('.markdown-body .mermaid'), afterMermaid, '后续增量 Patch 应继续复用未改 Mermaid 节点');
  assert.equal(mermaidRunCount, runsAfterForce, '后续增量 Patch 不应重跑未改 Mermaid');
  assert.match(d.querySelector('.markdown-body').textContent, /追加段落/);
});

test('Mermaid 默认渲染遵循官方布局：不改写 LR 方向、不生成多列自研 SVG，保留 wikilink 与跳源码行', async () => {
  const src = ['flowchart LR', '  A["[[架构设计|架构]]"] --> B[工程实践]'].join('\n');
  const escaped = src.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  let ranSrc = '';
  const dom = makePage(
    'read',
    `<div class="markdown-body"><pre data-source-line="10"><code class="language-mermaid">${escaped}</code></pre></div>`,
    '',
    (w) => {
      w.mermaid = {
        initialize() {},
        run: async ({ nodes }) => {
          ranSrc = nodes[0].textContent;
          nodes[0].innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1800 300" width="1800" height="300">' +
            '<g class="node"><text>[[架构设计|架构]]</text></g>' +
            '<g class="node"><text>工程实践</text></g></svg>';
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  await new Promise((r) => setTimeout(r, 40));

  assert.match(ranSrc, /flowchart LR/, '渲染必须使用用户原始源码方向，不静默改写 LR -> TD');
  const box = d.querySelector('.mermaid');
  assert.ok(box, '应生成 Mermaid 容器');
  assert.equal(box.getAttribute('data-layout-mode'), null, '不再使用自研 layout 模式');
  assert.equal(d.querySelector('.mdv-multicolumn-svg'), null, '不再生成自研多列 mindmap SVG');
  const svg = box.querySelector('svg');
  assert.ok(svg, '应挂载 SVG');
  assert.notEqual(svg.style.maxWidth, 'none', '不得写内联 max-width:none 破坏等比自适应');

  const tbButtons = Array.from(d.querySelectorAll('.mermaid-toolbar .mermaid-tb-btn')).map((b) => b.textContent);
  assert.deepEqual(tbButtons, ['专注查看'], '工具条仅保留专注查看');

  const wikiEl = svg.querySelector('.mermaid-wiki-link');
  assert.ok(wikiEl, '图内 [[架构设计|架构]] 应转换为可点击链接');
  wikiEl.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  assert.deepEqual(messages(w, 'openWiki').map((m) => m.payload), ['架构设计']);

  const firstNode = svg.querySelector('.node');
  firstNode.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true, ctrlKey: true }));
  const jumps = messages(w, 'jumpToSourceLine');
  assert.equal(jumps.length, 1);
  assert.ok(jumps[0].payload.line >= 11, 'Ctrl+点击应发送 1-based 文档源码行号');
});

test('Diagram Focus Mode 支持 25%-400% 缩放钳制、克隆 ID 前缀隔离、节点搜索、干净矢量导出与舞台挂载', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body"><pre><code class="language-mermaid">flowchart TD; A[AlphaNode]--&gt;B[BetaNode];</code></pre></div>',
    '',
    (w) => {
      w.mermaid = {
        initialize() {},
        run: async ({ nodes }) => {
          for (const n of nodes) {
            n.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400" width="800" height="400">' +
              '<style>#live-node { fill: red; }</style>' +
              '<g id="live-node" class="node"><text>AlphaNode</text></g>' +
              '<g class="node"><text>BetaNode</text></g></svg>';
          }
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  await new Promise((r) => setTimeout(r, 40));

  const focusBtn = d.querySelector('.mermaid-toolbar .mermaid-tb-btn:last-child');
  assert.ok(focusBtn, '应有专注查看按钮');
  focusBtn.click();

  const overlay = d.querySelector('.lightbox.on');
  assert.ok(overlay, '点击专注查看应打开 Focus Mode');
  // 克隆体 id 与内部 <style> 选择器必须加 lb- 前缀，正文 SVG 保持原 id 不受污染
  const stageSvg = overlay.querySelector('.lightbox-svg-stage svg');
  assert.ok(stageSvg && stageSvg.querySelector('#lb-live-node'), '克隆 SVG 的 id 应加 lb- 前缀');
  const liveSvg = d.querySelector('.markdown-body svg');
  assert.ok(liveSvg.querySelector('#live-node'), '正文 SVG 保留原始 id');
  assert.equal(liveSvg.querySelector('#lb-live-node'), null, '正文 SVG 不应混入 lb- 克隆体 id');
  assert.match(stageSvg.querySelector('style').textContent, /#lb-live-node/);

  const lb = w.__mdvInternal.getLightboxApi();
  lb.setScale(0.05);
  assert.equal(lb.getScale(), 0.25, 'SVG 最小缩放应钳制到 25%');
  lb.setScale(9.9);
  assert.equal(lb.getScale(), 4.0, 'SVG 最大缩放应钳制到 400%');
  assert.equal(overlay.querySelector('.lightbox-zoom-pct').textContent, '400%');

  assert.equal(overlay.querySelector('.lightbox-minimap'), null, '已移除小地图 DOM，副本数由 3 降为 2');

  const matchCount = lb.searchNodes('Alpha');
  assert.equal(lb.getMatchCount(), 1, '节点搜索应命中 AlphaNode');
  assert.equal(overlay.querySelector('.lightbox-search-count').textContent, '1/1');

  const pdfBtn = Array.from(overlay.querySelectorAll('.lightbox-btn')).find((b) => b.textContent === '保存 PDF');
  assert.ok(pdfBtn, '应有保存 PDF 按钮');
  pdfBtn.click();
  const pdfMsgs = messages(w, 'exportDiagramPdf');
  assert.equal(pdfMsgs.length, 1);
  assert.ok(!/lb-/.test(pdfMsgs[0].payload.svgXml), '导出 PDF 走干净 SVG XML，不含灯箱克隆 id 前缀');

  // 关闭时释放大图 DOM 与 XML 缓存
  lb.close();
  assert.equal(overlay.classList.contains('on'), false);
  assert.equal(overlay.querySelector('.lightbox-svg-stage').innerHTML, '', '关闭后清空舞台副本');

  assert.equal(w.__mdviewer.mountDiagramPdfStage('<svg width="400" height="200"></svg>', 400, 200), true);
  assert.equal(d.documentElement.getAttribute('data-diagram-pdf'), '1');
  assert.ok(d.getElementById('diagram-pdf-stage'));
  assert.equal(w.__mdviewer.unmountDiagramPdfStage(), true);
  assert.equal(d.documentElement.getAttribute('data-diagram-pdf'), null);
});

test('swapDoc 带 preserveScroll 时不归零滚动，且 getScroll 返回 sourceLine 锚点', () => {
  const scrollCalls = [];
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<p data-source-line="0">顶部段落</p>' +
      '<p data-source-line="8">阅读目标段落</p>' +
    '</div>',
    'data-doc-id="1"',
    (w) => {
      w.scrollTo = (x, y) => scrollCalls.push({ x, y });
    }
  );
  const w = dom.window;
  const d = w.document;
  const ps = d.querySelectorAll('p');
  ps[0].getBoundingClientRect = () => ({ top: -120, bottom: -80 });
  ps[1].getBoundingClientRect = () => ({ top: 12, bottom: 48 });

  const snap = JSON.parse(w.__mdviewer.getScroll());
  assert.equal(snap.sourceLine, 8);
  assert.equal(snap.sourceLineOffset, 12);

  scrollCalls.length = 0;
  Object.defineProperty(d.documentElement, 'scrollHeight', { value: 2000, configurable: true });
  sendHostMessage(w, {
    kind: 'swapDoc',
    payload: {
      docId: '2',
      title: 'reloaded.md',
      bodyHtml: '<p data-source-line="0">新顶部</p><p data-source-line="10">目标新行</p>',
      preserveScroll: true,
      scrollY: 320,
      scrollRatio: 0.4,
      scrollSourceLine: -1,
      scrollSourceLineOffset: 0
    }
  });
  assert.ok(scrollCalls.some((c) => c.y === 320), 'preserveScroll 应恢复到指定 scrollY 而不是归零');
});

test('Vditor IR 原地预览浮层对图片与公式生效，且导出 HTML 与复制富文本时彻底剥离', async () => {
  const dom = makePage(
    'mode-ir',
    '<div class="editor-ir"><div id="vditor"><div class="vditor-ir"><div class="vditor-reset">' +
      '<div class="vditor-ir__node--expand" data-type="math-block">$$E=mc^2$$</div>' +
    '</div></div></div><textarea id="source" class="ir-source">$$E=mc^2$$</textarea></div>',
    'data-doc-origin="https://md1.local"',
    (w) => {
      w.katex = { render(tex, el) { el.innerHTML = `<span class="katex">${tex}</span>`; } };
      w.Vditor = function (id, options) {
        this.getValue = () => '$$E=mc^2$$';
        this.setValue = () => {};
        this.insertValue = () => {};
        if (options.after) options.after();
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  const mathNode = d.querySelector('[data-type="math-block"]');
  w.getSelection = () => ({ rangeCount: 1, anchorNode: mathNode, isCollapsed: true });

  w.__mdvInternal.editor.updateIrInlinePreview();
  const preview = d.getElementById('ir-inline-preview');
  assert.ok(preview && preview.classList.contains('on'), '光标位于公式块时应弹出原地预览');
  assert.match(preview.innerHTML, /E=mc\^2/);

  const exported = w.__mdviewer.exportHtml();
  assert.doesNotMatch(exported, /id="ir-inline-preview"/);
  const rich = w.__mdviewer.copyRichHtml();
  assert.doesNotMatch(rich, /id="ir-inline-preview"/);
});

test('Mermaid 单图错误隔离：错误卡片展示首行与可折叠源码，pageWarn 上报，其他图继续渲染', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<pre><code class="language-mermaid">flowchart LR; OK1--&gt;OK2;</code></pre>' +
      '<pre><code class="language-mermaid">BROKEN SYNTAX;</code></pre>' +
      '<pre><code class="language-mermaid">flowchart TD; OK3--&gt;OK4;</code></pre>' +
    '</div>',
    '',
    (w) => {
      w.mermaid = {
        initialize() {},
        run: async ({ nodes }) => {
          for (const n of nodes) {
            if (/BROKEN/.test(n.textContent)) throw new Error('Parse error on line 2: BROKEN SYNTAX');
            n.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50"><g class="node"><text>ok</text></g></svg>';
          }
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  await new Promise((r) => setTimeout(r, 60));

  const boxes = Array.from(d.querySelectorAll('.mermaid[data-src]'));
  assert.equal(boxes.length, 3);
  assert.equal(boxes[0].getAttribute('data-mermaid-state'), 'done');
  assert.equal(boxes[1].getAttribute('data-mermaid-state'), 'error');
  assert.equal(boxes[2].getAttribute('data-mermaid-state'), 'done', '错误图不影响后续合法图');
  const errCard = boxes[1].querySelector('.mermaid-error');
  assert.ok(errCard, '应渲染 .mermaid-error 卡片');
  assert.match(errCard.querySelector('.mermaid-error-msg').textContent, /Parse error on line 2/);
  assert.match(errCard.querySelector('details pre').textContent, /BROKEN SYNTAX/);
  const warns = messages(w, 'pageWarn');
  assert.ok(warns.length >= 1 && /Mermaid 渲染失败/.test(warns[0].payload));
});

test('swapDoc 不等待 Mermaid 渲染即发 ready（首屏解耦）', async () => {
  let resolveRun = null;
  const dom = makePage(
    'read',
    '<div class="markdown-body"><p>纯文本</p></div>',
    '',
    (w) => {
      w.mermaid = {
        initialize() {},
        run: ({ nodes }) => new Promise((resolve) => {
          resolveRun = () => {
            for (const n of nodes) n.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text>x</text></svg>';
            resolve();
          };
        })
      };
    }
  );
  const w = dom.window;
  assert.equal(messages(w, 'ready').length, 1);

  sendHostMessage(w, {
    kind: 'swapDoc',
    payload: {
      docId: '2',
      title: 't.md',
      bodyHtml: '<pre><code class="language-mermaid">flowchart LR; A--&gt;B;</code></pre>'
    }
  });
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(messages(w, 'ready').length, 2, '图表未完成渲染时纯文本 ready 仍应先到达宿主');
  assert.equal(w.document.querySelector('.mermaid').getAttribute('data-mermaid-state'), 'rendering');

  resolveRun();
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(w.document.querySelector('.mermaid').getAttribute('data-mermaid-state'), 'done');
  assert.ok(messages(w, 'perf').some((m) => m.payload === 'diagramsReady'), '批次完成应发 perf diagramsReady');
});

test('ensureAllMermaidRendered 强制渲染懒加载 pending 图表（导出/打印前入口）', async () => {
  const dom = makePage(
    'read',
    '<div class="markdown-body">' +
      '<pre><code class="language-mermaid">flowchart LR; A--&gt;B;</code></pre>' +
      '<pre><code class="language-mermaid">flowchart TD; C--&gt;D;</code></pre>' +
    '</div>',
    '',
    (w) => {
      const observed = [];
      w.IntersectionObserver = function () {
        this.observe = (el) => observed.push(el);
        this.unobserve = () => {};
        this.disconnect = () => {};
      };
      w.mermaid = {
        initialize() {},
        run: async ({ nodes }) => {
          for (const n of nodes) n.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50"><text>x</text></svg>';
        }
      };
    }
  );
  const w = dom.window;
  const d = w.document;
  await new Promise((r) => setTimeout(r, 20));
  const boxes = Array.from(d.querySelectorAll('.mermaid[data-src]'));
  assert.equal(boxes.length, 2);
  assert.ok(boxes.every((b) => b.getAttribute('data-mermaid-state') === 'pending'), '未进入视口前保持 pending 不阻塞读取');

  const p = w.__mdviewer.ensureAllMermaidRendered();
  await p;
  assert.ok(boxes.every((b) => b.getAttribute('data-mermaid-state') === 'done'), '导出前应强制渲染全部图表');
  assert.ok(messages(w, 'perf').some((m) => m.payload === 'diagramsReady'));
});
