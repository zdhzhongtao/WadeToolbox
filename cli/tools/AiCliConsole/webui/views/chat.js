// AI CLI 控制台 · 会话检索视图（沙箱 iframe）：
// 通过 `parent.postMessage({ type: "run", command, params }, "*")` 与 WadeCliHub 交互：
//   chat-view   — 搜索 / 筛选 / 排序 / 展开会话与轮次详情
//   chat-index  — 增量更新 / 全量重建独立 chat.db
//   chat-export — 导出当前会话为 Markdown（reports\*.md）
//   chat-open   — 调用对应 CLI 恢复会话或回退打开源文件/目录
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  :root {
    --chat-claude: #d97706;
    --chat-codex: #059669;
    --chat-kimi: #7c3aed;
    --chat-hl-bg: rgba(250, 204, 21, 0.35);
    --chat-hl-text: inherit;
    --chat-user-bg: rgba(59, 130, 246, 0.08);
    --chat-user-border: rgba(59, 130, 246, 0.25);
    --chat-assistant-bg: var(--bg-subtle);
    --chat-assistant-border: var(--border-subtle);
  }
  :root[data-theme="dark"] {
    --chat-hl-bg: rgba(250, 204, 21, 0.28);
    --chat-user-bg: rgba(96, 165, 250, 0.12);
    --chat-user-border: rgba(96, 165, 250, 0.32);
  }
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
    padding-bottom: 12px; border-bottom: 1px solid var(--border-subtle);
  }
  .page-title { font-size: 16px; font-weight: 700; margin: 0; letter-spacing: -0.01em; }
  .page-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }

  .btn {
    display: inline-flex; align-items: center; justify-content: center; gap: 5px;
    height: 30px; padding: 0 12px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px; font-weight: 500;
    cursor: pointer; white-space: nowrap;
    transition: background 130ms ease, border-color 130ms ease, opacity 130ms ease;
  }
  .btn:hover:not(:disabled) { background: var(--bg-hover); }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn.sm { height: 28px; padding: 0 10px; font-size: 12px; }
  .btn.xs { height: 25px; padding: 0 8px; font-size: 11.5px; }
  .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  .btn.primary:hover:not(:disabled) { background: var(--accent-hover); border-color: var(--accent-hover); }
  .btn.ghost { border-color: transparent; background: transparent; color: var(--text-secondary); }
  .btn.ghost:hover:not(:disabled) { background: var(--bg-subtle); color: var(--text-primary); }

  .input, .select {
    height: 30px; padding: 0 9px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px;
    outline: none; min-width: 0;
  }
  .input:focus, .select:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
  .input.sm, .select.sm { height: 28px; font-size: 12px; padding: 0 8px; }
  .select { cursor: pointer; }

  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-claude { color: var(--chat-claude); border-color: rgba(217, 119, 6, 0.35); background: rgba(217, 119, 6, 0.1); }
  .badge-codex { color: var(--chat-codex); border-color: rgba(5, 150, 105, 0.35); background: rgba(5, 150, 105, 0.1); }
  .badge-kimi { color: var(--chat-kimi); border-color: rgba(124, 58, 237, 0.35); background: rgba(124, 58, 237, 0.1); }

  .seg {
    display: inline-flex; padding: 2px; border-radius: var(--radius-md);
    background: var(--bg-subtle); border: 1px solid var(--border-subtle); gap: 2px; flex-wrap: wrap;
  }
  .seg-btn {
    border: none; background: transparent; color: var(--text-secondary);
    padding: 4px 10px; border-radius: var(--radius-sm); font: inherit; font-size: 12px;
    cursor: pointer; white-space: nowrap;
  }
  .seg-btn:hover { color: var(--text-primary); }
  .seg-btn.active {
    background: var(--bg-surface); color: var(--text-primary);
    font-weight: 600; box-shadow: var(--shadow-sm);
  }

  .card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 14px 16px;
  }
  .stats-strip {
    display: flex; align-items: center; justify-content: space-between;
    gap: 10px 14px; flex-wrap: wrap;
    padding: 10px 14px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-size: 12px; color: var(--text-secondary);
  }
  .stats-strip strong { color: var(--text-primary); font-variant-numeric: tabular-nums; }

  .filter-bar { display: flex; flex-direction: column; gap: 9px; }
  .search-row { display: flex; gap: 8px; align-items: center; }
  .search-row .input { flex: 1 1 0; height: 34px; font-size: 13px; }
  .filter-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }

  .result-list { display: flex; flex-direction: column; gap: 8px; }
  .result-item {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-md);
    background: var(--bg-surface); padding: 11px 13px;
    display: flex; flex-direction: column; gap: 6px;
    cursor: pointer; text-align: left; width: 100%; font: inherit; color: inherit;
    transition: border-color 120ms ease, background 120ms ease, box-shadow 120ms ease;
  }
  .result-item:hover {
    border-color: var(--accent); background: var(--bg-hover); box-shadow: var(--shadow-sm);
  }
  .result-meta { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; font-size: 11.5px; color: var(--text-muted); }
  .result-snippet { font-size: 12.5px; color: var(--text-primary); line-height: 1.55; word-break: break-word; }
  mark.hl {
    background: var(--chat-hl-bg); color: var(--chat-hl-text);
    padding: 0 2px; border-radius: 3px; font-weight: 600;
  }

  .empty {
    padding: 22px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }

  details.panel { border: 1px solid var(--border-subtle); border-radius: var(--radius-md); background: var(--bg-surface); overflow: hidden; }
  details.panel > summary {
    padding: 7px 12px; cursor: pointer; font-weight: 600; font-size: 12px;
    color: var(--warn); background: var(--warn-soft); list-style: none;
    display: flex; align-items: center; justify-content: space-between;
  }
  details.panel > summary::-webkit-details-marker { display: none; }
  details.panel > summary::after { content: "展开"; font-size: 11px; opacity: 0.8; }
  details.panel[open] > summary::after { content: "收起"; }
  details.panel > .panel-body { padding: 8px 12px; font-size: 12px; display: flex; flex-direction: column; gap: 5px; }
  .fail-row { display: flex; gap: 8px; flex-wrap: wrap; border-bottom: 1px solid var(--border-subtle); padding-bottom: 4px; }
  .fail-row:last-child { border-bottom: none; padding-bottom: 0; }

  .detail-meta {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 6px 14px; font-size: 12px; padding: 10px 12px;
    border-radius: var(--radius-md); background: var(--bg-subtle); border: 1px solid var(--border-subtle);
  }
  .detail-meta .k { color: var(--text-muted); margin-right: 6px; }
  .turn-block { display: flex; flex-direction: column; gap: 8px; padding-top: 4px; }
  .turn-title {
    font-size: 12px; font-weight: 700; color: var(--text-secondary);
    border-bottom: 1px solid var(--border-subtle); padding-bottom: 3px;
  }
  .msg-card {
    border-radius: var(--radius-md); padding: 10px 12px;
    border: 1px solid var(--chat-assistant-border); background: var(--chat-assistant-bg);
    display: flex; flex-direction: column; gap: 5px;
  }
  .msg-card.role-user {
    border-color: var(--chat-user-border); background: var(--chat-user-bg);
  }
  .msg-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 11.5px; }
  .msg-role { font-weight: 700; color: var(--text-primary); }
  .msg-body {
    margin: 0; white-space: pre-wrap; word-break: break-word;
    font-family: var(--font-sans); font-size: 12.5px; line-height: 1.6; color: var(--text-primary);
  }
`;
document.head.appendChild(styleEl);

let currentData = null;
let currentCommand = "chat-view";
let formState = {
  query: "",
  tool: "",
  project: "",
  role: "",
  date_from: "",
  date_to: "",
  path_substr: "",
  sort: "relevance",
  limit: 30,
};

function h(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = String(v);
    else if (k === "style") node.style.cssText = String(v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  for (const child of (Array.isArray(children) ? children : [children])) {
    if (child === undefined || child === null || child === false) continue;
    node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function fmtBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

function toolLabel(tool) {
  if (tool === "claude") return "Claude";
  if (tool === "codex") return "Codex";
  if (tool === "kimi") return "Kimi";
  return tool || "-";
}

function roleLabel(role) {
  if (role === "user") return "提问";
  if (role === "assistant") return "回复";
  if (role === "thinking") return "思考";
  return role || "-";
}

function escapeRegExp(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function renderHighlighted(text, terms) {
  const frag = document.createDocumentFragment();
  const str = String(text || "");
  const cleanTerms = Array.from(new Set((terms || []).map((t) => String(t || "").trim()).filter(Boolean)))
    .sort((a, b) => b.length - a.length);
  if (!cleanTerms.length) {
    frag.appendChild(document.createTextNode(str));
    return frag;
  }
  const re = new RegExp(`(${cleanTerms.map(escapeRegExp).join("|")})`, "gi");
  let last = 0;
  let m;
  while ((m = re.exec(str)) !== null) {
    if (m.index > last) frag.appendChild(document.createTextNode(str.slice(last, m.index)));
    frag.appendChild(h("mark", { class: "hl", text: m[0] }));
    last = re.lastIndex;
    if (m[0].length === 0) re.lastIndex += 1;
  }
  if (last < str.length) frag.appendChild(document.createTextNode(str.slice(last)));
  return frag;
}

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function navigateCommand(command, params) {
  parent.postMessage({ type: "navigate", command, params: params || {} }, "*");
}

function buildViewParams(overrides) {
  const merged = { ...formState, ...(overrides || {}) };
  const out = {};
  for (const [k, v] of Object.entries(merged)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    out[k] = v;
  }
  return out;
}

function triggerView(overrides) {
  runCommand(currentCommand, buildViewParams(overrides));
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

function renderHeader(data) {
  return h("div", { class: "page-head" }, [
    h("div", {}, [
      h("div", { class: "row", style: "gap:8px" }, [
        h("h2", { class: "page-title", text: "会话检索" }),
        h("span", { class: "badge badge-info", text: "仅本机 chat.db · 与 usage.db 分库" }),
      ]),
      h("div", { class: "page-sub", text: data.privacy_notice || "仅按需读取会话正文并脱敏展示（保留普通 UUID/GUID）" }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm primary", text: "增量更新索引", onclick: () => runCommand("chat-index", {}) }),
      h("button", { class: "btn sm", text: "全量重建索引", onclick: () => runCommand("chat-index", { full: true }) }),
    ]),
  ]);
}

function renderStatsStrip(data) {
  const st = data.stats || {};
  const byTool = st.by_tool || {};
  const items = [
    h("span", {}, ["会话 ", h("strong", { text: String(st.session_count || 0) })]),
    h("span", {}, ["消息 ", h("strong", { text: String(st.message_count || 0) })]),
    h("span", {}, [
      "Claude ", h("strong", { text: String(byTool.claude || 0) }),
      " · Codex ", h("strong", { text: String(byTool.codex || 0) }),
      " · Kimi ", h("strong", { text: String(byTool.kimi || 0) }),
    ]),
    h("span", {}, ["体积 ", h("strong", { text: fmtBytes(st.db_size_bytes || 0) })]),
  ];
  const right = [];
  if (st.last_indexed_at) {
    right.push(h("span", { text: `上次索引：${st.last_indexed_at}（${st.last_duration_ms || 0} ms）` }));
  }
  const failCount = Number(st.failure_count || 0);
  if (failCount > 0) {
    right.push(h("span", { class: "badge badge-warn", text: `失败/跳过 ${failCount}` }));
  }
  const strip = h("div", { class: "stats-strip" }, [
    h("div", { class: "row", style: "gap:12px" }, items),
    h("div", { class: "row", style: "gap:8px" }, right),
  ]);
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:8px" }, [strip]);
  const failures = Array.isArray(data.failures) ? data.failures : [];
  if (failures.length > 0) {
    wrap.appendChild(h("details", { class: "panel", ontoggle: () => reportHeight() }, [
      h("summary", { text: `查看失败 / 跳过明细（${failures.length} 条）` }),
      h("div", { class: "panel-body" }, failures.map((f) => h("div", { class: "fail-row" }, [
        h("span", { class: "badge badge-warn", text: f.reason || "-" }),
        h("span", { class: "mono small muted", text: f.path || "-" }),
      ]))),
    ]));
  }
  return wrap;
}

function renderFilterBar(data) {
  const qInput = h("input", {
    class: "input",
    type: "search",
    value: formState.query,
    placeholder: "搜索报错关键词、命令、字段名…（支持多词 AND、\"短语\"、-排除词，按 Enter 搜索）",
    oninput: (e) => { formState.query = e.target.value; },
    onkeydown: (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        triggerView({ session: "", turn: "" });
      }
    },
  });

  const projects = Array.isArray(data.projects) ? data.projects : [];
  const projSel = h("select", {
    class: "select sm",
    "aria-label": "按项目筛选",
    onchange: (e) => { formState.project = e.target.value; triggerView({ session: "", turn: "" }); },
  }, [
    h("option", { value: "", text: "全部项目" }),
    ...projects.map((p) => h("option", { value: p, text: p, selected: formState.project === p })),
  ]);

  const roleSel = h("select", {
    class: "select sm",
    "aria-label": "按角色筛选",
    onchange: (e) => { formState.role = e.target.value; triggerView({ session: "", turn: "" }); },
  }, [
    h("option", { value: "", text: "全部角色", selected: formState.role === "" }),
    h("option", { value: "user", text: "用户提问", selected: formState.role === "user" }),
    h("option", { value: "assistant", text: "助手回复", selected: formState.role === "assistant" }),
  ]);

  const fromInput = h("input", {
    class: "input sm",
    type: "date",
    value: formState.date_from,
    title: "起始日期",
    onchange: (e) => { formState.date_from = e.target.value; triggerView({ session: "", turn: "" }); },
  });
  const toInput = h("input", {
    class: "input sm",
    type: "date",
    value: formState.date_to,
    title: "结束日期",
    onchange: (e) => { formState.date_to = e.target.value; triggerView({ session: "", turn: "" }); },
  });
  const pathInput = h("input", {
    class: "input sm",
    type: "text",
    value: formState.path_substr,
    placeholder: "工作目录/路径包含…",
    style: "width:165px",
    oninput: (e) => { formState.path_substr = e.target.value; },
    onkeydown: (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        triggerView({ session: "", turn: "" });
      }
    },
  });
  const sortSel = h("select", {
    class: "select sm",
    "aria-label": "排序方式",
    onchange: (e) => { formState.sort = e.target.value; triggerView({ session: "", turn: "" }); },
  }, [
    h("option", { value: "relevance", text: "按相关度", selected: formState.sort === "relevance" }),
    h("option", { value: "recent", text: "按最近时间", selected: formState.sort === "recent" }),
    h("option", { value: "oldest", text: "按最早时间", selected: formState.sort === "oldest" }),
    h("option", { value: "agent", text: "按 Agent 分组", selected: formState.sort === "agent" }),
    h("option", { value: "project", text: "按项目分组", selected: formState.sort === "project" }),
  ]);

  const toolSeg = h("div", { class: "seg" }, [
    { id: "", label: "全部" },
    { id: "claude", label: "Claude" },
    { id: "codex", label: "Codex" },
    { id: "kimi", label: "Kimi" },
  ].map((item) => h("button", {
    class: `seg-btn${formState.tool === item.id ? " active" : ""}`,
    text: item.label,
    onclick: () => {
      formState.tool = item.id;
      triggerView({ session: "", turn: "" });
    },
  })));

  return h("div", { class: "card filter-bar" }, [
    h("div", { class: "search-row" }, [
      qInput,
      h("button", { class: "btn primary", text: "搜索", onclick: () => triggerView({ session: "", turn: "" }) }),
      h("button", {
        class: "btn ghost", text: "清空筛选",
        onclick: () => {
          formState = { query: "", tool: "", project: "", role: "", date_from: "", date_to: "", path_substr: "", sort: "relevance", limit: 30 };
          triggerView({ session: "", turn: "" });
        },
      }),
    ]),
    h("div", { class: "filter-row" }, [
      toolSeg,
      projSel,
      roleSel,
      fromInput,
      h("span", { class: "small muted", text: "至" }),
      toInput,
      pathInput,
      sortSel,
    ]),
  ]);
}

function renderDetailPanel(detail) {
  if (!detail.ok) {
    return h("div", { class: "card" }, [
      h("div", { class: "row-between" }, [
        h("span", { text: detail.error || "加载会话详情失败" }),
        h("button", { class: "btn sm", text: "← 返回列表", onclick: () => triggerView({ session: "", turn: "", full: false }) }),
      ]),
    ]);
  }
  const sess = detail.session || {};
  const turns = Array.isArray(detail.turns) ? detail.turns : [];
  const isFull = Boolean(detail.full);
  const selectedTurn = detail.selected_turn;

  const actions = [
    h("button", {
      class: "btn sm",
      text: "← 返回列表",
      onclick: () => triggerView({ session: "", turn: "", full: false }),
    }),
    selectedTurn !== null && selectedTurn !== undefined
      ? h("button", {
          class: "btn sm",
          text: "查看全部轮次",
          onclick: () => triggerView({ session: sess.session_id, turn: "", full: isFull }),
        })
      : null,
    detail.has_truncated || isFull
      ? h("button", {
          class: "btn sm",
          text: isFull ? "收起截断" : "显示全文",
          onclick: () => triggerView({
            session: sess.session_id,
            turn: selectedTurn !== null && selectedTurn !== undefined ? selectedTurn : "",
            full: !isFull,
          }),
        })
      : null,
    h("button", {
      class: "btn sm",
      text: "提炼为共享记忆",
      onclick: () => {
        let firstUser = "";
        let lastAssistant = "";
        for (const t of turns) {
          for (const m of (t.messages || [])) {
            if (m.role === "user" && !firstUser && m.text) firstUser = String(m.text).trim();
            if (m.role === "assistant" && m.text) lastAssistant = String(m.text).trim();
          }
        }
        const rawTitle = (firstUser.split(/\r?\n/)[0] || `会话 ${String(sess.session_id || "").slice(0, 12)}`).trim();
        const title = rawTitle.length > 60 ? `${rawTitle.slice(0, 59)}…` : rawTitle;
        const parts = [];
        if (firstUser) parts.push(`【问题】\n${firstUser.slice(0, 400)}`);
        if (lastAssistant) parts.push(`【结论】\n${lastAssistant.slice(0, 1000)}`);
        const content = parts.join("\n\n").slice(0, 1500) || `来源会话：${sess.session_id}`;
        const tags = ["from-chat", sess.tool, sess.project].filter(Boolean).join(",");
        navigateCommand("mem-add", {
          title,
          content,
          scope: detail.suggested_scope || "global",
          kind: "fact",
          tags,
          status: "draft",
        });
      },
    }),
    h("button", {
      class: "btn sm",
      text: "导出 Markdown",
      onclick: () => runCommand("chat-export", { session: sess.session_id }),
    }),
    h("button", {
      class: "btn sm primary",
      text: "在终端恢复会话",
      onclick: () => runCommand("chat-open", { target: sess.session_id }),
    }),
  ];

  const meta = h("div", { class: "detail-meta" }, [
    h("div", {}, [h("span", { class: "k", text: "工具" }), h("span", { class: `badge badge-${sess.tool}`, text: toolLabel(sess.tool) })]),
    h("div", {}, [h("span", { class: "k", text: "项目" }), h("strong", { text: sess.project || "其他" })]),
    h("div", {}, [h("span", { class: "k", text: "会话 ID" }), h("span", { class: "mono", text: sess.session_id || "-" })]),
    h("div", {}, [h("span", { class: "k", text: "轮次" }), h("span", { text: String(sess.turn_count || 0) })]),
    h("div", {}, [h("span", { class: "k", text: "模型" }), h("span", { class: "mono", text: sess.model || "-" })]),
    h("div", {}, [h("span", { class: "k", text: "更新时间" }), h("span", { text: sess.updated_at || "-" })]),
    h("div", { style: "grid-column:1 / -1" }, [h("span", { class: "k", text: "工作目录" }), h("span", { class: "mono", text: sess.cwd || "-" })]),
  ]);

  const turnNodes = turns.map((turn) => h("div", { class: "turn-block" }, [
    h("div", { class: "turn-title", text: `Turn ${turn.turn_index}` }),
    ...(turn.messages || []).map((m) => h("div", { class: `msg-card role-${m.role}` }, [
      h("div", { class: "msg-head" }, [
        h("span", { class: "msg-role", text: roleLabel(m.role) }),
        h("span", { class: "muted", text: `${m.time || ""}${m.char_count ? ` · ${m.char_count} 字符` : ""}` }),
      ]),
      h("pre", { class: "msg-body", text: m.text || "" }),
    ])),
  ]));

  return h("div", { class: "card", style: "display:flex;flex-direction:column;gap:12px" }, [
    h("div", { class: "row-between" }, [
      h("div", { class: "row", style: "gap:6px" }, actions),
      selectedTurn !== null && selectedTurn !== undefined
        ? h("span", { class: "badge badge-info", text: `当前定位：Turn ${selectedTurn}` })
        : null,
    ]),
    meta,
    turnNodes.length > 0 ? h("div", { style: "display:flex;flex-direction:column;gap:12px" }, turnNodes) : h("div", { class: "empty", text: "该会话暂无可显示消息。" }),
  ]);
}

function renderResults(data) {
  const results = Array.isArray(data.results) ? data.results : [];
  const terms = Array.isArray(data.highlight_terms) ? data.highlight_terms : [];
  if (results.length === 0) {
    return h("div", { class: "empty", text: `未找到与「${data.filters?.query || ""}」匹配的对话记录，可尝试减少关键词或清空筛选条件。` });
  }
  const head = h("div", { class: "small muted", text: `检索命中 ${results.length} 条（点击任意条目展开该轮完整问答）` });
  const list = h("div", { class: "result-list" }, results.map((r) => {
    const snippetEl = h("div", { class: "result-snippet" });
    snippetEl.appendChild(renderHighlighted(r.snippet || "", terms));
    return h("button", {
      class: "result-item",
      type: "button",
      onclick: () => triggerView({ session: r.session_id, turn: r.turn_index, full: false }),
    }, [
      h("div", { class: "result-meta" }, [
        h("span", { class: "badge", text: `#${r.index}` }),
        h("span", { class: `badge badge-${r.tool}`, text: toolLabel(r.tool) }),
        h("span", { class: "badge", text: r.project || "其他" }),
        h("span", { class: "badge", text: `${roleLabel(r.role)} · Turn ${r.turn_index}` }),
        h("span", { text: r.time || "-" }),
        h("span", { class: "mono", text: String(r.session_id || "").slice(0, 12) }),
      ]),
      snippetEl,
    ]);
  }));
  return h("div", { style: "display:flex;flex-direction:column;gap:8px" }, [head, list]);
}

function renderSessions(data) {
  const sessions = Array.isArray(data.sessions) ? data.sessions : [];
  if (sessions.length === 0) {
    return h("div", { class: "empty", text: "当前筛选条件下暂无已索引会话。" });
  }
  const head = h("div", { class: "small muted", text: `最近会话 ${sessions.length} 个（点击查看完整问答）` });
  const list = h("div", { class: "result-list" }, sessions.map((s) => h("button", {
    class: "result-item",
    type: "button",
    onclick: () => triggerView({ session: s.session_id, turn: "", full: false }),
  }, [
    h("div", { class: "result-meta" }, [
      h("span", { class: `badge badge-${s.tool}`, text: toolLabel(s.tool) }),
      h("span", { class: "badge", text: s.project || "其他" }),
      h("span", { class: "badge", text: `${s.turn_count || 0} 轮` }),
      h("span", { text: s.updated_at || "-" }),
      h("span", { class: "mono", text: String(s.session_id || "").slice(0, 12) }),
    ]),
    h("div", { class: "result-snippet", text: s.summary || "（无首句摘要）" }),
  ])));
  return h("div", { style: "display:flex;flex-direction:column;gap:8px" }, [head, list]);
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);

  const page = h("div", { class: "page" });
  page.appendChild(renderHeader(currentData));

  if (!currentData.indexed) {
    page.appendChild(h("div", { class: "empty" }, [
      h("div", { style: "font-size:14px;font-weight:700;color:var(--text-primary)", text: "尚未建立本地会话索引（chat.db）" }),
      h("div", { text: "默认不主动读取任何对话正文。点击下方按钮按需扫描 Claude Code / Codex / Kimi Code 本地会话日志并建立 FTS5 全文索引。" }),
      h("button", {
        class: "btn primary",
        text: "立即建立会话索引",
        onclick: () => runCommand("chat-index", {}),
      }),
    ]));
    root.appendChild(page);
    reportHeight();
    return;
  }

  page.appendChild(renderStatsStrip(currentData));
  page.appendChild(renderFilterBar(currentData));

  if (currentData.detail) {
    page.appendChild(renderDetailPanel(currentData.detail));
  } else if (currentData.mode === "search") {
    page.appendChild(renderResults(currentData));
  } else {
    page.appendChild(renderSessions(currentData));
  }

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
  if (msg.command) currentCommand = String(msg.command);
  currentData = msg.data || null;
  if (currentData && currentData.filters) {
    const f = currentData.filters;
    formState = {
      query: f.query || "",
      tool: f.tool || "",
      project: f.project || "",
      role: f.role || "",
      date_from: f.date_from || "",
      date_to: f.date_to || "",
      path_substr: f.path_substr || "",
      sort: f.sort || "relevance",
      limit: Number(f.limit || 30),
    };
  }
  draw();
});

window.addEventListener("resize", reportHeight);
