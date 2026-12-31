// DeskDrop · WadeCliHub 沙箱 iframe 视图
// 功能：大号矢量 SVG 二维码、PIN 码、共享/接收列表、内存剪贴板互发、实时日志与启停控制
// 安全约定：纯 DOM 与 SVG createElementNS 构建（无 raw HTML 注入 / 零外部网络引用）。

const SVG_NS = "http://www.w3.org/2000/svg";
const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  * { box-sizing: border-box; }
  body { font-family: var(--font-sans); font-size: 13px; line-height: 1.5; color: var(--text-primary); }
  .page { display: flex; flex-direction: column; gap: 14px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .grow { flex: 1 1 0; min-width: 0; }
  .mono { font-family: var(--font-mono); font-size: 12px; }
  .muted { color: var(--text-muted); }
  .small { font-size: 11.5px; }

  .page-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
    padding-bottom: 11px; border-bottom: 1px solid var(--border-subtle);
  }
  .page-title { font-size: 16px; font-weight: 700; margin: 0; }
  .page-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }

  .card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 14px 16px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .hero-grid {
    display: grid; grid-template-columns: 248px minmax(0, 1fr); gap: 16px; align-items: start;
  }
  @media (max-width: 720px) {
    .hero-grid { grid-template-columns: 1fr; }
  }
  .qr-box {
    background: #ffffff; border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    padding: 12px; display: flex; flex-direction: column; align-items: center; gap: 8px;
  }
  .qr-box svg { width: 220px; height: 220px; display: block; }
  .pin-display {
    font-family: var(--font-mono); font-size: 28px; font-weight: 700; letter-spacing: 0.25em;
    color: var(--text-primary); background: var(--bg-subtle); border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md); padding: 6px 14px; display: inline-flex; align-items: center; gap: 8px;
  }

  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 5px;
    height: 31px; padding: 0 12px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px; font-weight: 500;
    cursor: pointer; white-space: nowrap;
  }
  .btn:hover:not(:disabled) { background: var(--bg-hover); }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn.sm { height: 27px; padding: 0 10px; font-size: 12px; }
  .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn.primary:hover:not(:disabled) { background: var(--accent-hover); }
  .btn.danger { background: var(--danger-soft); border-color: var(--danger-border); color: var(--danger); }

  .input, .select, .textarea {
    height: 32px; padding: 0 10px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px; outline: none; min-width: 0;
  }
  .textarea { height: auto; min-height: 68px; padding: 8px 10px; resize: vertical; width: 100%; }
  .input:focus, .select:focus, .textarea:focus { border-color: var(--accent); }

  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }

  .list { display: flex; flex-direction: column; gap: 6px; }
  .item-row {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 8px 11px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle); font-size: 12px;
  }
  .log-box {
    margin: 0; padding: 10px 12px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-family: var(--font-mono); font-size: 11.5px; line-height: 1.5;
    max-height: 220px; overflow: auto; white-space: pre-wrap; word-break: break-all;
  }
  .hint-box {
    padding: 9px 12px; border-radius: var(--radius-md);
    border: 1px solid var(--warn-border); background: var(--warn-soft);
    color: var(--warn); font-size: 12px;
  }
  .chip {
    display: inline-flex; align-items: center; gap: 5px; font-size: 12px; cursor: pointer;
    padding: 3px 8px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
  }
`;
document.head.appendChild(styleEl);

let currentData = null;
let clipDraft = "";
let launchForm = {
  path: "",
  bind: "",
  port: 8790,
  pin_len: "4",
  idle_timeout: 30,
  watch: false,
  once: false,
  send_only: false,
};

function h(tag, attrs, children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = String(v);
    else if (k === "style") el.style.cssText = String(v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) el.setAttribute(k, "");
    else el.setAttribute(k, String(v));
  }
  for (const c of Array.isArray(children) ? children : [children]) {
    if (c === undefined || c === null || c === false) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

function buildQrSvg(matrix) {
  const n = Array.isArray(matrix) ? matrix.length : 0;
  const pad = 4;
  const total = n + pad * 2;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${total} ${total}`);
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "DeskDrop 扫码二维码");

  const bg = document.createElementNS(SVG_NS, "rect");
  bg.setAttribute("width", String(total));
  bg.setAttribute("height", String(total));
  bg.setAttribute("fill", "#ffffff");
  svg.appendChild(bg);

  const parts = [];
  for (let r = 0; r < n; r += 1) {
    const row = matrix[r] || [];
    let c = 0;
    while (c < n) {
      if (row[c]) {
        const start = c;
        while (c < n && row[c]) c += 1;
        parts.push(`M${start + pad},${r + pad}h${c - start}v1h-${c - start}z`);
      } else {
        c += 1;
      }
    }
  }
  const path = document.createElementNS(SVG_NS, "path");
  path.setAttribute("d", parts.join(""));
  path.setAttribute("fill", "#111827");
  svg.appendChild(path);
  return svg;
}

function fmtBytes(n) {
  const b = Number(n || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1024 * 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(2)} MB`;
  return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function copyText(text, btn) {
  const done = () => {
    if (!btn) return;
    const prev = btn.textContent;
    btn.textContent = "已复制";
    setTimeout(() => { btn.textContent = prev; }, 1400);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
    return;
  }
  fallbackCopy(text, done);
}

function fallbackCopy(text, done) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  try {
    document.execCommand("copy");
    done();
  } catch (_e) {
    // ignore in sandbox if blocked
  }
  document.body.removeChild(ta);
}

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

let lastHeight = 0;
function reportHeight() {
  requestAnimationFrame(() => {
    const height = Math.ceil(root.getBoundingClientRect().height + 24);
    if (Math.abs(height - lastHeight) < 2) return;
    lastHeight = height;
    parent.postMessage({ type: "resize", height }, "*");
  });
}
if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(() => reportHeight()).observe(root);
}

function renderActive(data) {
  const modeMap = { both: "双向互传", "send-only": "仅发送", "recv-only": "仅接收" };
  const idleText = data.idle_remaining_sec == null
    ? "不自动超时"
    : `空闲倒计时 ${Math.floor(data.idle_remaining_sec / 60)}m ${data.idle_remaining_sec % 60}s`;

  const head = h("div", { class: "page-head" }, [
    h("div", {}, [
      h("div", { class: "row" }, [
        h("h2", { class: "page-title", text: "DeskDrop · 会话运行中" }),
        h("span", { class: "badge badge-ok", text: modeMap[data.mode] || data.mode }),
        data.watch ? h("span", { class: "badge badge-info", text: "热更监听中" }) : null,
        data.once ? h("span", { class: "badge badge-warn", text: "一次即退" }) : null,
      ]),
      h("div", { class: "page-sub mono", text: `${data.url || ""} · ${idleText}` }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm", text: "刷新状态", onclick: () => runCommand("session-view", {}) }),
      h("button", { class: "btn sm danger", text: "停止会话", onclick: () => runCommand("stop", {}) }),
    ]),
  ]);

  const qrCard = h("div", { class: "qr-box" }, [
    buildQrSvg(data.qr_matrix || []),
    h("div", { class: "small", style: "color:#374151;font-weight:600;", text: "手机相机/浏览器扫码直达（一次性 token）" }),
  ]);

  const copyUrlBtn = h("button", { class: "btn sm", text: "复制地址" });
  copyUrlBtn.addEventListener("click", () => copyText(data.url || "", copyUrlBtn));

  const infoCard = h("div", { class: "card", style: "gap:12px;" }, [
    h("div", { class: "row-between" }, [
      h("div", {}, [
        h("div", { class: "small muted", text: "手动访问 PIN 码（连续错 5 次锁定 60 秒）" }),
        h("div", { class: "pin-display", text: data.pin || "----" }),
      ]),
      h("div", { class: "row" }, [copyUrlBtn]),
    ]),
    h("div", { class: "mono muted", text: `接收目录：${data.recv_dir || ""}` }),
    h("div", { class: "hint-box", text: "若手机无法打开页面：请确认同处一个 Wi-Fi / 专有网络，并检查 Windows 防火墙是否放行当前 python.exe 入站（本工具不会自动修改系统防火墙）。" }),
  ]);

  const hero = h("div", { class: "hero-grid" }, [qrCard, infoCard]);

  const shared = Array.isArray(data.shared_files) ? data.shared_files : [];
  const sharedCard = h("div", { class: "card" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: `共享发送项（${shared.length}）` }),
      h("span", { class: "small muted", text: "手机端仅见不透明 file_id，零本地路径暴露" }),
    ]),
    shared.length
      ? h("div", { class: "list" }, shared.map((f) => h("div", { class: "item-row" }, [
          h("div", { class: "grow" }, [
            h("div", { class: "row" }, [
              h("strong", { text: f.name }),
              f.is_apk ? h("span", { class: "badge badge-ok", text: `APK v${f.version_seq || 1}` }) : null,
              f.is_dir ? h("span", { class: "badge badge-info", text: `流式 ZIP · ${f.file_count || 0} 文件` }) : null,
            ]),
            h("div", { class: "mono muted", text: `${fmtBytes(f.size)}${f.sha256 ? " · sha256=" + f.sha256.slice(0, 12) + "…" : ""} · 已下载 ${f.download_count || 0} 次` }),
          ]),
        ])))
      : h("div", { class: "small muted", text: "当前为仅接收模式或未指定发送文件。" }),
  ]);

  const recv = Array.isArray(data.received_files) ? data.received_files : [];
  const recvCard = h("div", { class: "card" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: `已接收文件（${recv.length}）` }),
      h("span", { class: "small muted mono", text: data.recv_dir || "" }),
    ]),
    recv.length
      ? h("div", { class: "list" }, recv.map((r) => h("div", { class: "item-row" }, [
          h("div", { class: "grow" }, [
            h("strong", { text: r.name }),
            h("div", { class: "mono muted", text: `${fmtBytes(r.size)} · ${r.client_ip || ""} · ${r.received_at || ""}` }),
          ]),
          h("span", { class: "mono small muted", text: r.sha256 ? r.sha256.slice(0, 10) + "…" : "" }),
        ])))
      : h("div", { class: "small muted", text: "尚未收到手机上传的文件。" }),
  ]);

  const clipInput = h("textarea", {
    class: "textarea",
    placeholder: "输入要发送到手机的文字或链接（纯内存会话级，退出即销毁）...",
    oninput: (e) => { clipDraft = e.target.value; },
  });
  clipInput.value = clipDraft;

  const clips = Array.isArray(data.clipboard) ? data.clipboard : [];
  const clipCard = h("div", { class: "card" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: `双向内存剪贴板（${clips.length}）` }),
      h("button", { class: "btn sm", text: "清空剪贴板", onclick: () => runCommand("clip", { clear: true }) }),
    ]),
    clipInput,
    h("div", { class: "row" }, [
      h("button", {
        class: "btn primary sm",
        text: "发送到手机",
        onclick: () => {
          const val = (clipDraft || "").trim();
          if (!val) return;
          clipDraft = "";
          runCommand("clip", { text: val });
        },
      }),
    ]),
    clips.length
      ? h("div", { class: "list" }, clips.map((c) => {
          const btn = h("button", { class: "btn sm", text: "复制" });
          btn.addEventListener("click", () => copyText(c.text || "", btn));
          return h("div", { class: "item-row" }, [
            h("div", { class: "grow" }, [
              h("div", { class: "row" }, [
                h("span", { class: "badge", text: c.source === "pc" ? "PC → 手机" : "手机 → PC" }),
                h("span", { class: "small muted", text: c.created_at || "" }),
              ]),
              h("div", { class: "mono", style: "white-space:pre-wrap;word-break:break-word;margin-top:4px;", text: c.text || "" }),
            ]),
            btn,
          ]);
        }))
      : h("div", { class: "small muted", text: "暂无剪贴板消息。" }),
  ]);

  const events = Array.isArray(data.recent_events) ? data.recent_events : [];
  const logLines = events.map((e) => `${e.time || ""} | ${e.event || ""} | ip=${e.ip || "-"} | file=${e.file || "-"} | bytes=${e.bytes == null ? "-" : e.bytes} | ${e.detail || ""}`);
  const logCard = h("div", { class: "card" }, [
    h("strong", { text: "实时会话事件（脱敏，不含剪贴板正文与 PIN/token）" }),
    h("pre", { class: "log-box", text: logLines.length ? logLines.join("\n") : "暂无事件" }),
  ]);

  return [head, hero, sharedCard, recvCard, clipCard, logCard];
}

function renderIdle(data) {
  const ifaces = Array.isArray(data.interfaces) ? data.interfaces : [];
  if (!launchForm.bind && ifaces.length) {
    launchForm.bind = ifaces[0].ip;
  }

  const head = h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "DeskDrop · 局域网扫码双向无损快传" }),
      h("div", { class: "page-sub", text: "当前无运行中会话 · 启动后生成大号矢量 SVG 二维码，手机免装 App 扫码直连" }),
    ]),
    h("button", { class: "btn sm", text: "刷新网卡", onclick: () => runCommand("session-view", {}) }),
  ]);

  const bindSelect = h("select", {
    class: "select",
    onchange: (e) => { launchForm.bind = e.target.value; },
  }, [
    ...ifaces.map((i) => h("option", { value: i.ip, text: `${i.ip} [${i.kind}] ${i.name}`, selected: launchForm.bind === i.ip })),
    h("option", { value: "127.0.0.1", text: "127.0.0.1 (仅本机测试)", selected: launchForm.bind === "127.0.0.1" }),
  ]);

  const pathInput = h("input", {
    class: "input mono grow",
    type: "text",
    value: launchForm.path,
    placeholder: "可选：输入要分享的文件/目录或 .apk 路径（留空可直接启动仅接收）",
    oninput: (e) => { launchForm.path = e.target.value; },
  });

  const portInput = h("input", {
    class: "input mono",
    type: "number",
    style: "width:96px;",
    value: String(launchForm.port || data.default_port || 8790),
    oninput: (e) => { launchForm.port = Number(e.target.value || 8790); },
  });

  const pinSelect = h("select", {
    class: "select",
    onchange: (e) => { launchForm.pin_len = e.target.value; },
  }, [
    h("option", { value: "4", text: "4 位 PIN", selected: launchForm.pin_len === "4" }),
    h("option", { value: "6", text: "6 位 PIN", selected: launchForm.pin_len === "6" }),
  ]);

  const launchCard = h("div", { class: "card" }, [
    h("strong", { text: "快速启动会话" }),
    h("div", { class: "row" }, [
      h("span", { class: "small muted", text: "监听网卡" }),
      bindSelect,
      h("span", { class: "small muted", text: "端口" }),
      portInput,
      pinSelect,
    ]),
    h("div", { class: "row" }, [pathInput]),
    h("div", { class: "row" }, [
      h("label", { class: "chip" }, [
        h("input", { type: "checkbox", checked: launchForm.watch, onchange: (e) => { launchForm.watch = e.target.checked; } }),
        h("span", { text: "监听热更 (--watch)" }),
      ]),
      h("label", { class: "chip" }, [
        h("input", { type: "checkbox", checked: launchForm.once, onchange: (e) => { launchForm.once = e.target.checked; } }),
        h("span", { text: "一次即退 (--once)" }),
      ]),
      h("label", { class: "chip" }, [
        h("input", { type: "checkbox", checked: launchForm.send_only, onchange: (e) => { launchForm.send_only = e.target.checked; } }),
        h("span", { text: "仅发送 (--send-only)" }),
      ]),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn primary",
        text: "分享并启动快传",
        onclick: () => {
          const p = (launchForm.path || "").trim();
          if (!p) return;
          const params = {
            paths: p,
            pin_len: launchForm.pin_len,
            idle_timeout: launchForm.idle_timeout,
          };
          if (launchForm.bind) params.bind = launchForm.bind;
          if (launchForm.port) params.port = launchForm.port;
          if (launchForm.watch) params.watch = true;
          if (launchForm.once) params.once = true;
          if (launchForm.send_only) params.send_only = true;
          runCommand("send", params);
        },
      }),
      h("button", {
        class: "btn",
        text: "仅接收模式启动",
        onclick: () => {
          const params = {
            pin_len: launchForm.pin_len,
            idle_timeout: launchForm.idle_timeout,
          };
          if (launchForm.bind) params.bind = launchForm.bind;
          if (launchForm.port) params.port = launchForm.port;
          if (launchForm.once) params.once = true;
          runCommand("recv", params);
        },
      }),
    ]),
    h("div", { class: "small muted mono", text: `默认接收目录：${data.recv_dir || ""}` }),
  ]);

  const logs = Array.isArray(data.recent_log) ? data.recent_log : [];
  const logCard = h("div", { class: "card" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: "近期审计日志（已脱敏）" }),
      h("span", { class: "small muted mono", text: data.log_path || "" }),
    ]),
    h("pre", { class: "log-box", text: logs.length ? logs.join("\n") : "暂无历史日志" }),
  ]);

  return [head, launchCard, logCard];
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);
  const page = h("div", { class: "page" });
  const nodes = currentData.active ? renderActive(currentData) : renderIdle(currentData);
  nodes.forEach((n) => page.appendChild(n));
  root.appendChild(page);
  reportHeight();
}

window.addEventListener("message", (evt) => {
  const msg = evt.data;
  if (!msg) return;
  if (msg.type === "theme" && (msg.theme === "dark" || msg.theme === "light")) {
    document.documentElement.setAttribute("data-theme", msg.theme);
    return;
  }
  if (msg.type !== "render") return;
  if (msg.theme === "dark" || msg.theme === "light") {
    document.documentElement.setAttribute("data-theme", msg.theme);
  }
  if (msg.data) {
    currentData = msg.data;
    if (currentData.default_port && !launchForm.port) {
      launchForm.port = currentData.default_port;
    }
    draw();
  }
});

window.addEventListener("resize", reportHeight);
