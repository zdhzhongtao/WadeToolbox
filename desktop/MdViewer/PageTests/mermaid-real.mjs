// 真实浏览器回归：本机 Edge headless + CDP 直接加载真实的 mermaid.min.js 与 svg-pan-zoom.min.js，
// 校验正文默认渲染（等比自适应、方向保真、错误隔离）、主题切换、懒加载与 Focus Mode（fit/缩放/干净 PNG 导出）。
// 运行：node desktop/MdViewer/PageTests/mermaid-real.mjs
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const assetsDir = path.resolve(__dirname, '..', 'MdViewer.Core', 'Assets');
const vendorDir = path.join(assetsDir, 'vendor');

function findEdge() {
  const candidates = [
    process.env.EDGE_PATH,
    'C://Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C://Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
    'C://Program Files (x86)\\Microsoft\\Edge\\Application\\msedgewebview2.exe'
  ].filter(Boolean);
  for (const p of candidates) {
    try { if (fs.existsSync(p)) return p; } catch { /* ignore */ }
  }
  return null;
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

const CASES = [
  { id: 'lr', src: 'flowchart LR\n  A[开始节点] --> B[中间处理节点]\n  B --> C[结束节点]' },
  { id: 'tb', src: 'flowchart TB\n  A[顶部节点] --> B[底部节点]' },
  { id: 'wide', src: 'flowchart LR\n  N1[需求梳理与范围确认] --> N2[技术方案设计与评审]\n  N2 --> N3[数据采集与清洗处理]\n  N3 --> N4[核心算法建模实现]\n  N4 --> N5[服务接口联调测试]\n  N5 --> N6[性能压测与容量评估]\n  N6 --> N7[灰度发布与线上观测]\n  N7 --> N8[复盘总结与文档归档]' },
  { id: 'mindmap', src: 'mindmap\n  root((知识库))\n    架构设计\n      分层模型\n    工程实践\n      单元测试\n    产品体验\n      交互反馈\n    性能指标\n      首屏耗时' },
  { id: 'sequence', src: 'sequenceDiagram\n  用户->>服务: 请求图表数据\n  服务-->>用户: 返回渲染结果' },
  { id: 'gantt', src: 'gantt\n  title 项目计划\n  dateFormat YYYY-MM-DD\n  section 设计\n  需求梳理 :a1, 2026-01-01, 5d\n  方案评审 :a2, after a1, 3d\n  section 开发\n  编码实现 :b1, after a2, 10d' },
  { id: 'bad', src: 'notADiagramType\n  A --> B' },
  { id: 'afterbad', src: 'flowchart LR\n  X[错误隔离后仍应渲染] --> Y[成功]' }
];

function buildHtml() {
  const blocks = CASES.map((c) => `<div data-case="${c.id}"><pre data-source-line="3"><code class="language-mermaid">${esc(c.src)}</code></pre></div>`).join('\n');
  return `<!DOCTYPE html>
<html data-theme="github-light" data-mode="light">
<head>
<meta charset="utf-8">
<link rel="stylesheet" href="/style.css">
<style>
  body { margin: 0; padding: 16px; }
  .markdown-body { max-width: 860px; margin: 0 auto; }
  .mermaid-wrap { margin: 20px 0; }
</style>
</head>
<body data-vendor-base="/vendor" data-need-mermaid="1">
<div class="markdown-body">
${blocks}
</div>
<script>
window.__posted = [];
window.chrome = {
  webview: {
    postMessage: function (m) { window.__posted.push({ kind: m.kind, payload: m.payload }); },
    addEventListener: function (type, fn) { if (type === 'message') window.__hostListener = fn; }
  }
};
window.__sendHost = function (kind, payload) {
  if (window.__hostListener) window.__hostListener({ data: { kind: kind, payload: payload } });
};
</script>
<script src="/app.js"></script>
</body>
</html>`;
}

function startServer() {
  const mime = { '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.html': 'text/html; charset=utf-8' };
  const html = buildHtml();
  const server = http.createServer((req, res) => {
    try {
      const urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
      if (urlPath === '/' || urlPath === '/index.html') {
        res.writeHead(200, { 'Content-Type': mime['.html'] });
        res.end(html);
        return;
      }
      if (urlPath === '/style.css') {
        res.writeHead(200, { 'Content-Type': mime['.css'] });
        res.end(fs.readFileSync(path.join(assetsDir, 'style.css')));
        return;
      }
      if (urlPath === '/app.js') {
        res.writeHead(200, { 'Content-Type': mime['.js'] });
        res.end(fs.readFileSync(path.join(assetsDir, 'app.js')));
        return;
      }
      if (urlPath === '/app-extras.js') {
        res.writeHead(200, { 'Content-Type': mime['.js'] });
        res.end(fs.readFileSync(path.join(assetsDir, 'app-extras.js')));
        return;
      }
      if (urlPath.startsWith('/vendor/')) {
        const rel = urlPath.slice('/vendor/'.length);
        const target = path.resolve(vendorDir, rel);
        if (!target.startsWith(path.resolve(vendorDir)) || !fs.existsSync(target)) {
          res.writeHead(404); res.end('not found'); return;
        }
        const ext = path.extname(target).toLowerCase();
        res.writeHead(200, { 'Content-Type': mime[ext] || 'application/octet-stream' });
        res.end(fs.readFileSync(target));
        return;
      }
      res.writeHead(404); res.end('not found');
    } catch (e) {
      res.writeHead(500); res.end(String(e));
    }
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port })));
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const s = http.createServer();
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port;
      s.close(() => resolve(p));
    });
    s.on('error', reject);
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForHttp(url, timeoutMs = 20000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return await res.json();
    } catch { /* retry */ }
    await sleep(200);
  }
  throw new Error('timeout waiting for ' + url);
}

class CDP {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.id = 0;
    this.pending = new Map();
  }
  connect() {
    return new Promise((resolve, reject) => {
      this.ws = new WebSocket(this.wsUrl);
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (e) => reject(new Error('CDP websocket error')));
      this.ws.addEventListener('message', (ev) => {
        let msg;
        try { msg = JSON.parse(String(ev.data)); } catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve: res, reject: rej } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) rej(new Error(msg.error.message || JSON.stringify(msg.error)));
          else res(msg.result);
        }
      });
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression, awaitPromise = true) {
    const res = await this.send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true });
    if (res.exceptionDetails) {
      throw new Error('evaluate failed: ' + (res.exceptionDetails.exception && res.exceptionDetails.exception.description || res.exceptionDetails.text));
    }
    return res.result ? res.result.value : undefined;
  }
  close() { try { this.ws && this.ws.close(); } catch { /* ignore */ } }
}

const results = [];
function check(name, cond, detail) {
  const dt = detail === undefined ? '' : String(detail);
  results.push({ name, ok: !!cond, detail: dt.length > 600 ? dt.slice(0, 600) + '…' : dt });
  console.log((cond ? '  PASS  ' : '  FAIL  ') + name + (detail && !cond ? '  → ' + dt.slice(0, 600) : ''));
}

function parsePngSize(b64) {
  try {
    const buf = Buffer.from(b64, 'base64');
    if (buf.length < 24) return null;
    const sig = buf.subarray(0, 8).toString('hex');
    if (sig !== '89504e470d0a1a0a') return null;
    return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20), bytes: buf.length };
  } catch { return null; }
}

async function main() {
  const edgePath = findEdge();
  if (!edgePath) {
    console.error('未找到 Microsoft Edge，可通过 EDGE_PATH 环境变量指定 msedge.exe 路径');
    process.exit(2);
  }
  const { server, port: httpPort } = await startServer();
  const debugPort = await getFreePort();
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'mdviewer-mermaid-real-'));
  const url = `http://127.0.0.1:${httpPort}/index.html`;
  const edge = spawn(edgePath, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--hide-scrollbars',
    '--window-size=1280,900',
    '--remote-debugging-port=' + debugPort,
    '--user-data-dir=' + userDir,
    'about:blank'
  ], { stdio: 'ignore' });

  let cdp = null;
  try {
    await waitForHttp(`http://127.0.0.1:${debugPort}/json/version`, 30000);
    const created = await waitForHttp(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(url)}`, 15000).catch(async () => {
      const r = await fetch(`http://127.0.0.1:${debugPort}/json/new?${encodeURIComponent(url)}`, { method: 'PUT' });
      return await r.json();
    });
    cdp = new CDP(created.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send('Runtime.enable');

    await (async () => {
      const start = Date.now();
      while (Date.now() - start < 20000) {
        const st = await cdp.evaluate(`(function(){return JSON.stringify({rs:document.readyState, hasMd:!!(window.__mdviewer), total:document.querySelectorAll('.mermaid[data-src]').length});})()`).catch(() => '{}');
        const o = JSON.parse(st || '{}');
        if (o.rs === 'complete' && o.hasMd && o.total >= CASES.length) return;
        await sleep(150);
      }
      throw new Error('page init timeout');
    })();

    // 1) 首屏解耦 + 懒加载：纯文本 ready 先于图表，离屏图表开始时仍是 pending
    const initState = JSON.parse(await cdp.evaluate(`(function(){
      var posted = window.__posted;
      var kinds = posted.map(function(m){return m.kind;});
      var readyIdx = kinds.indexOf('ready');
      var perfReadyIdx = -1, perfDiagIdx = -1;
      posted.forEach(function(m, i){ if(m.kind==='perf' && m.payload==='ready') perfReadyIdx=i; if(m.kind==='perf' && m.payload==='diagramsReady') perfDiagIdx=i; });
      return JSON.stringify({
        hasReady: readyIdx >= 0,
        total: document.querySelectorAll('.mermaid[data-src]').length,
        pending: document.querySelectorAll('.mermaid[data-mermaid-state="pending"]').length,
        done: document.querySelectorAll('.mermaid[data-mermaid-state="done"]').length,
        perfReadyIdx: perfReadyIdx, perfDiagIdx: perfDiagIdx
      });
    })()`));
    check('页面注入真实 Mermaid 占位容器', initState.total === CASES.length, initState.total);
    check('纯文本 ready 不等待 Mermaid 渲染', initState.hasReady === true, JSON.stringify(initState));
    check('离屏图表初始保持懒加载 pending', initState.pending > 0, 'pending=' + initState.pending + ', done=' + initState.done);

    // 2) 强制渲染全部图表（导出/打印同款入口），并等待图表批次完成
    await cdp.evaluate(`window.__mdviewer.ensureAllMermaidRendered().then(function(){ return true; })`);
    for (let i = 0; i < 120; i++) {
      const pending = await cdp.evaluate(`document.querySelectorAll('.mermaid[data-mermaid-state="pending"], .mermaid[data-mermaid-state="rendering"]').length`);
      if (pending === 0) break;
      await sleep(100);
    }
    await sleep(300);

    const layout = JSON.parse(await cdp.evaluate(`(function(){
      var rows = [];
      document.querySelectorAll('.markdown-body > [data-case]').forEach(function(sec){
        var box = sec.querySelector('.mermaid');
        var svg = box ? box.querySelector('svg') : null;
        var wrap = sec.querySelector('.mermaid-wrap');
        var r = svg ? svg.getBoundingClientRect() : null;
        var boxR = box ? box.getBoundingClientRect() : null;
        var wrapR = wrap ? wrap.getBoundingClientRect() : null;
        var vb = svg && svg.viewBox && svg.viewBox.baseVal ? svg.viewBox.baseVal : null;
        rows.push({
          id: sec.getAttribute('data-case'),
          state: box ? box.getAttribute('data-mermaid-state') : null,
          hasSvg: !!svg,
          svgW: r ? Math.round(r.width) : 0,
          svgH: r ? Math.round(r.height) : 0,
          wrapW: wrapR ? Math.round(wrapR.width) : 0,
          boxScrollW: box ? box.scrollWidth : 0,
          boxClientW: box ? box.clientWidth : 0,
          naturalW: vb ? vb.width : (svg ? parseFloat(svg.getAttribute('width')) : 0),
          naturalH: vb ? vb.height : (svg ? parseFloat(svg.getAttribute('height')) : 0),
          hasError: !!sec.querySelector('.mermaid-error'),
          errText: (sec.querySelector('.mermaid-error-msg') || {}).textContent || ''
        });
      });
      return JSON.stringify({
        docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        pageWarns: window.__posted.filter(function(m){return m.kind==='pageWarn';}).map(function(m){return m.payload;}),
        diagramsReady: window.__posted.some(function(m){return m.kind==='perf' && m.payload==='diagramsReady';}),
        rows: rows
      });
    })()`));

    const rowById = Object.fromEntries(layout.rows.map((r) => [r.id, r]));
    check('图表批次完成发送 perf diagramsReady', layout.diagramsReady === true);
    check('页面无横向滚动条', layout.docOverflow <= 1, 'overflow=' + layout.docOverflow);
    for (const id of ['lr', 'tb', 'wide', 'mindmap', 'sequence', 'gantt', 'afterbad']) {
      const r = rowById[id];
      check(`[${id}] 真实渲染出 SVG`, r && r.state === 'done' && r.hasSvg, JSON.stringify(r));
      if (r && r.hasSvg) {
        check(`[${id}] 正文内等比自适应不超容器宽`, r.svgW <= r.wrapW + 2 && r.boxScrollW <= r.boxClientW + 2, `svgW=${r.svgW}, wrapW=${r.wrapW}`);
      }
    }
    const bad = rowById['bad'];
    check('单图错误改为 .mermaid-error 卡片并带首行信息', bad && bad.state === 'error' && bad.hasError && bad.errText.length > 0, JSON.stringify(bad));
    check('单图错误不波及后续合法图（错误隔离）', rowById['afterbad'] && rowById['afterbad'].state === 'done', JSON.stringify(rowById['afterbad']));
    check('渲染失败向宿主上报 pageWarn', layout.pageWarns.length >= 1, JSON.stringify(layout.pageWarns));

    // 3) 方向保真：LR 左右展开，TB 上下展开
    const dir = JSON.parse(await cdp.evaluate(`(function(){
      function centers(caseId, n){
        var sec = document.querySelector('[data-case="' + caseId + '"]');
        var nodes = Array.prototype.slice.call(sec.querySelectorAll('svg .node')).slice(0, n || 2);
        return nodes.map(function(el){ var r = el.getBoundingClientRect(); return { x: r.left + r.width/2, y: r.top + r.height/2 }; });
      }
      var lr = centers('lr', 2), tb = centers('tb', 2);
      return JSON.stringify({
        lrDx: lr.length===2 ? Math.abs(lr[1].x - lr[0].x) : 0,
        lrDy: lr.length===2 ? Math.abs(lr[1].y - lr[0].y) : 0,
        tbDx: tb.length===2 ? Math.abs(tb[1].x - tb[0].x) : 0,
        tbDy: tb.length===2 ? Math.abs(tb[1].y - tb[0].y) : 0
      });
    })()`));
    check('flowchart LR 保持左右方向', dir.lrDx > dir.lrDy, JSON.stringify(dir));
    check('flowchart TB 保持上下方向', dir.tbDy > dir.tbDx, JSON.stringify(dir));

    // 4) 主题切换：深色重渲染成功，再切回浅色
    const lightHash = await cdp.evaluate(`(function(){
      var s = document.querySelector('[data-case="lr"] svg');
      return s ? s.outerHTML.length + ':' + (s.outerHTML.match(/style="[^"]*"/) || [''])[0].length : '0';
    })()`);
    const lightHtml = await cdp.evaluate(`document.querySelector('[data-case="lr"] svg').outerHTML`);
    await cdp.evaluate(`window.__sendHost('theme', { id: 'github-dark', mode: 'dark' })`);
    for (let i = 0; i < 100; i++) {
      const st = JSON.parse(await cdp.evaluate(`(function(){return JSON.stringify({pending:document.querySelectorAll('.mermaid[data-mermaid-state="pending"], .mermaid[data-mermaid-state="rendering"]').length, done:document.querySelectorAll('.mermaid[data-mermaid-state="done"]').length, mode:document.documentElement.getAttribute('data-mode')});})()`));
      if (st.mode === 'dark' && st.pending === 0 && st.done >= 7) { break; }
      await sleep(100);
    }
    const darkState = JSON.parse(await cdp.evaluate(`(function(){
      var lr = document.querySelector('[data-case="lr"] svg');
      var body = getComputedStyle(document.body);
      return JSON.stringify({ mode: document.documentElement.getAttribute('data-mode'), hasSvg: !!lr, htmlLen: lr ? lr.outerHTML.length : 0, bg: body.backgroundColor });
    })()`));
    const darkHtml = await cdp.evaluate(`(document.querySelector('[data-case="lr"] svg')||{outerHTML:''}).outerHTML`);
    check('切换深色主题后图表按主题重渲染', darkState.mode === 'dark' && darkState.hasSvg && darkHtml !== lightHtml, JSON.stringify(darkState));
    await cdp.evaluate(`window.__sendHost('theme', { id: 'github-light', mode: 'light' })`);
    await sleep(600);

    // 5) Focus Mode：svg-pan-zoom 生效、打开即完整居中、缩放、导出与缩放状态无关、关闭释放 DOM
    const focus = JSON.parse(await cdp.evaluate(`(async function(){
      var sec = document.querySelector('[data-case="wide"]');
      var btn = sec.querySelector('.mermaid-toolbar .mermaid-tb-btn');
      if (!btn) return JSON.stringify({ error: 'no toolbar button' });
      btn.click();
      await new Promise(function(r){ setTimeout(r, 500); });
      var overlay = document.querySelector('.lightbox.on');
      if (!overlay) return JSON.stringify({ error: 'lightbox not open' });
      var stage = overlay.querySelector('.lightbox-svg-stage');
      var svg = stage.querySelector('svg');
      var vp = stage.querySelector('.svg-pan-zoom_viewport') || svg;
      var sr = stage.getBoundingClientRect();
      var vr = vp.getBoundingClientRect();
      var lb = window.__mdvInternal.getLightboxApi();
      var fitText = overlay.querySelector('.lightbox-zoom-pct').textContent;
      lb.setScale(0.05);
      var minScale = lb.getScale();
      lb.setScale(2);
      var z2 = lb.getScale();
      var z2Text = overlay.querySelector('.lightbox-zoom-pct').textContent;
      var pngBtn = Array.prototype.slice.call(overlay.querySelectorAll('.lightbox-btn')).filter(function(b){return b.textContent==='保存 PNG';})[0];
      function countPng(){ return window.__posted.filter(function(m){return m.kind==='exportPng';}).length; }
      var base = countPng();
      pngBtn.click();
      for (var i=0;i<120 && countPng()===base;i++) await new Promise(function(r){ setTimeout(r, 50); });
      var pngZoom2 = (window.__posted.filter(function(m){return m.kind==='exportPng';}).pop()||{}).payload||'';
      lb.setScale(4);
      var z4 = lb.getScale();
      var z4Text = overlay.querySelector('.lightbox-zoom-pct').textContent;
      pngBtn.click();
      for (var j=0;j<120 && countPng()===base+1;j++) await new Promise(function(r){ setTimeout(r, 50); });
      var pngZoom4 = (window.__posted.filter(function(m){return m.kind==='exportPng';}).pop()||{}).payload||'';
      function pngDims(b64){
        try {
          var raw = atob(b64.slice(0, 32));
          if (raw.charCodeAt(0) !== 137 || raw.charCodeAt(1) !== 80) return null;
          var w = ((raw.charCodeAt(16)<<24) | (raw.charCodeAt(17)<<16) | (raw.charCodeAt(18)<<8) | raw.charCodeAt(19)) >>> 0;
          var h = ((raw.charCodeAt(20)<<24) | (raw.charCodeAt(21)<<16) | (raw.charCodeAt(22)<<8) | raw.charCodeAt(23)) >>> 0;
          return { width: w, height: h };
        } catch (e) { return null; }
      }
      var dims2 = pngDims(pngZoom2);
      var dims4 = pngDims(pngZoom4);
      var vb = sec.querySelector('.mermaid svg').viewBox.baseVal;
      var searchCount = lb.searchNodes('核心算法');
      var matches = lb.getMatchCount();
      var searchText = overlay.querySelector('.lightbox-search-count').textContent;
      var panzoomViewport = !!stage.querySelector('.svg-pan-zoom_viewport');
      lb.close();
      return JSON.stringify({
        opened: true,
        panzoomViewport: panzoomViewport,
        vpW: Math.round(vr.width), vpLeft: Math.round(vr.left), vpRight: Math.round(vr.right),
        vpTop: Math.round(vr.top), vpBottom: Math.round(vr.bottom),
        stageLeft: Math.round(sr.left), stageRight: Math.round(sr.right), stageTop: Math.round(sr.top), stageBottom: Math.round(sr.bottom),
        fitText: fitText, minScale: minScale, z2: z2, z2Text: z2Text, z4: z4, z4Text: z4Text,
        pngLen2: pngZoom2.length, pngLen4: pngZoom4.length, pngSame: pngZoom2 === pngZoom4 && pngZoom2.length > 0,
        dims2: dims2, dims4: dims4, naturalW: Math.round(vb.width), naturalH: Math.round(vb.height),
        searchCount: searchCount, matches: matches, searchText: searchText,
        closed: !overlay.classList.contains('on'),
        stageEmpty: stage.innerHTML === ''
      });
    })()`));

    check('大图查看器打开（svg-pan-zoom 已接管）', focus.opened && focus.panzoomViewport, JSON.stringify(focus));
    check('打开即完整居中适配视口', focus.stageLeft !== undefined && focus.vpLeft >= focus.stageLeft - 3 && focus.vpRight <= focus.stageRight + 3 && focus.vpTop >= focus.stageTop - 3 && focus.vpBottom <= focus.stageBottom + 3, JSON.stringify(focus));
    check('缩放范围钳制 25%-400%', Math.abs(focus.minScale - 0.25) < 0.02 && focus.z2Text === '200%' && Math.abs(focus.z4 - 4) < 0.02 && focus.z4Text === '400%', JSON.stringify(focus));
    check('PNG 导出成功且为 2x 自然尺寸', !!focus.dims2 && focus.dims2.width === focus.naturalW * 2 && focus.dims2.height === focus.naturalH * 2,
      `exported=${JSON.stringify(focus.dims2)}, natural=${focus.naturalW}x${focus.naturalH}`);
    check('PNG 导出不受缩放状态影响（干净 SVG）', focus.pngSame === true, `lenA=${focus.pngLen2}, lenB=${focus.pngLen4}`);
    check('大图内节点搜索可用', focus.matches >= 1 && focus.searchText === '1/' + focus.matches, focus.searchText);
    check('关闭后释放舞台 DOM', focus.closed && focus.stageEmpty, JSON.stringify({ closed: focus.closed, empty: focus.stageEmpty }));
  } finally {
    if (cdp) cdp.close();
    try { server.close(); } catch { /* ignore */ }
    try {
      if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(edge.pid), '/T', '/F'], { stdio: 'ignore' });
      else edge.kill('SIGKILL');
    } catch { /* ignore */ }
    await sleep(300);
    try { fs.rmSync(userDir, { recursive: true, force: true }); } catch { /* ignore */ }
  }

  const failed = results.filter((r) => !r.ok);
  console.log(`\n真实浏览器回归：${results.length - failed.length}/${results.length} 通过`);
  if (failed.length > 0) {
    for (const f of failed) console.error('  FAIL: ' + f.name + (f.detail ? ' → ' + f.detail : ''));
    process.exit(1);
  }
}

main().catch((err) => {
  console.error(err && err.stack || err);
  process.exit(1);
});
