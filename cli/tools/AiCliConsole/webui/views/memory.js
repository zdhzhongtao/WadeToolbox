// AI CLI 控制台 · MemoryBridge 共享记忆治理台（沙箱 iframe）：
// 通过 parent.postMessage 与 WadeCliHub 交互：
//   mem-view          — 检索 / 筛选 / 统计 / 展开记忆详情
//   mem-add           — 新增记忆（默认拦截敏感值）
//   mem-edit          — 编辑记忆标题/正文/作用域/标签/状态
//   mem-approve       — 批准 draft 草稿生效
//   mem-archive       — 归档记忆
//   mem-delete        — 删除记忆
//   mem-sync          — 从 Markdown 事实源回刷 memory.db
//   mem-import-legacy — 只读导入历史记忆（draft）
//   hub-mcp-preset    — 一键预置注册 aicli-memory MCP
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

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
  .btn.danger-ghost { border-color: transparent; background: transparent; color: var(--danger); }
  .btn.danger-ghost:hover:not(:disabled) { background: var(--danger-soft); border-color: var(--danger-border); }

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
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-danger { background: var(--danger-soft); color: var(--danger); border-color: var(--danger-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }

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

  .item-list { display: flex; flex-direction: column; gap: 8px; }
  .item-card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-md);
    background: var(--bg-surface); padding: 11px 13px;
    display: flex; flex-direction: column; gap: 7px;
    transition: border-color 120ms ease, background 120ms ease;
  }
  .item-card:hover { border-color: var(--accent); background: var(--bg-hover); }
  .item-title {
    font-size: 13.5px; font-weight: 700; color: var(--text-primary);
    cursor: pointer; background: none; border: none; padding: 0; text-align: left; font-family: inherit;
  }
  .item-title:hover { color: var(--accent); }
  .item-snippet { font-size: 12.5px; color: var(--text-secondary); line-height: 1.5; word-break: break-word; }
  mark.hl { background: rgba(250, 204, 21, 0.32); color: inherit; padding: 0 2px; border-radius: 3px; font-weight: 600; }

  .empty {
    padding: 22px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }

  .detail-meta {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 6px 14px; font-size: 12px; padding: 10px 12px;
    border-radius: var(--radius-md); background: var(--bg-subtle); border: 1px solid var(--border-subtle);
  }
  .detail-meta .k { color: var(--text-muted); margin-right: 6px; }
  .pre-body {
    margin: 0; padding: 12px 14px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-family: var(--font-sans); font-size: 13px; line-height: 1.65;
    white-space: pre-wrap; word-break: break-word;
  }
`;
document.head.appendChild(styleEl);

let currentData = null;
let currentCommand = "mem-view";
let formState = {
  query: "",
  scope: "",
  kind: "",
  status: "all",
  cwd: "",
  sort: "updated_desc",
  limit: 50,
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

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function navigateCommand(command, params) {
  parent.postMessage({ type: "navigate", command, params: params || {} }, "*");
}

function triggerView(overrides) {
  const merged = { ...formState, ...(overrides || {}) };
  const params = {};
  for (const [k, v] of Object.entries(merged)) {
    if (v === undefined || v === null || v === "") continue;
    params[k] = v;
  }
  runCommand(currentCommand, params);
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

function statusBadge(status) {
  if (status === "active") return h("span", { class: "badge badge-ok", text: "已生效" });
  if (status === "draft") return h("span", { class: "badge badge-warn", text: "草稿待审" });
  if (status === "archived") return h("span", { class: "badge", text: "已归档" });
  if (status === "superseded") return h("span", { class: "badge badge-info", text: "已替代" });
  return h("span", { class: "badge", text: status || "-" });
}

function scopeBadge(scope) {
  const s = String(scope || "global");
  if (s === "global") return h("span", { class: "badge badge-info", text: "global" });
  if (s.startsWith("client:")) return h("span", { class: "badge badge-warn", text: s });
  return h("span", { class: "badge", text: s });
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

function renderHeader(data) {
  const draftCount = Number(((data.stats || {}).by_status || {}).draft || 0);
  return h("div", { class: "page-head" }, [
    h("div", {}, [
      h("div", { class: "row", style: "gap:8px" }, [
        h("h2", { class: "page-title", text: "共享记忆（MemoryBridge）" }),
        data.mcp_registered
          ? h("span", { class: "badge badge-ok", text: "MCP 已预置" })
          : h("span", { class: "badge badge-warn", text: "MCP 未预置" }),
      ]),
      h("div", { class: "page-sub mono", text: data.memory_md_dir || "" }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm primary", text: "+ 新增记忆", onclick: () => navigateCommand("mem-add", {}) }),
      draftCount > 0
        ? h("button", {
            class: "btn sm",
            text: `批量批准草稿 (${draftCount})`,
            onclick: () => runCommand("mem-approve-all", formState.scope ? { scope: formState.scope } : {}),
          })
        : null,
      h("button", { class: "btn sm", text: "回刷索引", onclick: () => runCommand("mem-sync", {}) }),
      h("button", { class: "btn sm", text: "导入历史草稿", onclick: () => runCommand("mem-import-legacy", {}) }),
      !data.mcp_registered
        ? h("button", {
            class: "btn sm",
            text: "预置 aicli-memory MCP",
            onclick: () => runCommand("hub-mcp-preset", { name: "aicli-memory" }),
          })
        : null,
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => triggerView({ id: "" }) }),
    ]),
  ]);
}

function renderDuplicatesPanel(data) {
  const pairs = Array.isArray(data.duplicate_pairs) ? data.duplicate_pairs : [];
  if (!pairs.length) return null;
  return h("details", {
    class: "card",
    style: "border-color:var(--warn-border);background:var(--warn-soft);padding:10px 14px",
    ontoggle: () => reportHeight(),
  }, [
    h("summary", {
      style: "cursor:pointer;font-weight:600;color:var(--warn);font-size:12.5px",
      text: `发现 ${pairs.length} 组相似/重复记忆（点击展开一键融合）`,
    }),
    h("div", { style: "display:flex;flex-direction:column;gap:8px;margin-top:10px" }, pairs.map((p) => {
      const pct = Math.round(Number(p.similarity || 0) * 100);
      return h("div", {
        class: "card",
        style: "padding:9px 12px;display:flex;flex-direction:column;gap:6px",
      }, [
        h("div", { class: "row-between" }, [
          h("div", { class: "row", style: "gap:6px" }, [
            h("span", { class: "badge badge-warn", text: `相似度 ${pct}%` }),
            scopeBadge(p.scope),
          ]),
          h("div", { class: "row", style: "gap:5px" }, [
            h("button", {
              class: "btn xs primary",
              text: "保留 A 融合 B",
              onclick: () => runCommand("mem-merge", { keep_id: p.a.id, drop_id: p.b.id }),
            }),
            h("button", {
              class: "btn xs",
              text: "保留 B 融合 A",
              onclick: () => runCommand("mem-merge", { keep_id: p.b.id, drop_id: p.a.id }),
            }),
          ]),
        ]),
        h("div", { class: "small" }, [
          h("span", { class: "badge", text: "A" }),
          " ",
          h("button", { class: "item-title", style: "font-size:12.5px", text: p.a.title || p.a.id, onclick: () => triggerView({ id: p.a.id }) }),
          " ",
          h("span", { class: "muted mono", text: `(${p.a.id})` }),
        ]),
        h("div", { class: "small" }, [
          h("span", { class: "badge", text: "B" }),
          " ",
          h("button", { class: "item-title", style: "font-size:12.5px", text: p.b.title || p.b.id, onclick: () => triggerView({ id: p.b.id }) }),
          " ",
          h("span", { class: "muted mono", text: `(${p.b.id})` }),
        ]),
      ]);
    })),
  ]);
}

function renderStats(data) {
  const st = data.stats || {};
  const bySt = st.by_status || {};
  const scopeCount = Array.isArray(st.scopes) ? st.scopes.length : 0;
  return h("div", { class: "stats-strip" }, [
    h("div", { class: "row", style: "gap:12px" }, [
      h("span", {}, ["总计 ", h("strong", { text: String(st.total || 0) })]),
      h("span", {}, ["生效 ", h("strong", { text: String(bySt.active || 0) })]),
      h("span", {}, ["草稿 ", h("strong", { text: String(bySt.draft || 0) })]),
      h("span", {}, ["归档 ", h("strong", { text: String(bySt.archived || 0) })]),
      h("span", {}, ["作用域 ", h("strong", { text: String(scopeCount) })]),
    ]),
    h("span", { class: "small muted", text: st.last_synced_at ? `上次同步：${st.last_synced_at}` : "独立 memory.db · 保留 UUID/GUID · 默认拦截密钥" }),
  ]);
}

function renderFilterBar(data) {
  const scopes = ((data.stats || {}).scopes || []).map((s) => s.scope);
  const kinds = Array.isArray(data.valid_kinds) ? data.valid_kinds : ["fact", "pref", "pitfall", "decision", "workflow"];

  const qInput = h("input", {
    class: "input",
    type: "search",
    value: formState.query,
    placeholder: "搜索共享记忆标题/正文/标签…（支持中文与英文子词，按 Enter 检索）",
    oninput: (e) => { formState.query = e.target.value; },
    onkeydown: (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        triggerView({ id: "" });
      }
    },
  });

  const scopeSel = h("select", {
    class: "select sm",
    "aria-label": "作用域筛选",
    onchange: (e) => { formState.scope = e.target.value; triggerView({ id: "" }); },
  }, [
    h("option", { value: "", text: "全部作用域", selected: formState.scope === "" }),
    ...scopes.map((sc) => h("option", { value: sc, text: sc, selected: formState.scope === sc })),
  ]);

  const kindSel = h("select", {
    class: "select sm",
    "aria-label": "类型筛选",
    onchange: (e) => { formState.kind = e.target.value; triggerView({ id: "" }); },
  }, [
    h("option", { value: "", text: "全部类型", selected: formState.kind === "" }),
    ...kinds.map((k) => h("option", { value: k, text: k, selected: formState.kind === k })),
  ]);

  const byStatus = (data.stats && data.stats.by_status) || {};
  const statusOptions = [
    { id: "all", label: "全部" },
    { id: "active", label: "已生效" },
    { id: "draft", label: "草稿" },
    { id: "archived", label: "归档" },
  ];
  if (Number(byStatus.superseded || 0) > 0 || formState.status === "superseded") {
    statusOptions.push({ id: "superseded", label: "已替代" });
  }
  const sortSel = h("select", {
    class: "select sm",
    "aria-label": "排序方式",
    onchange: (e) => { formState.sort = e.target.value; triggerView({ id: "" }); },
  }, [
    h("option", { value: "updated_desc", text: "最近更新优先", selected: formState.sort === "updated_desc" }),
    h("option", { value: "updated_asc", text: "最早更新优先", selected: formState.sort === "updated_asc" }),
    h("option", { value: "title", text: "按标题排序", selected: formState.sort === "title" }),
    h("option", { value: "scope", text: "按作用域排序", selected: formState.sort === "scope" }),
  ]);

  const statusSeg = h("div", { class: "seg" }, statusOptions.map((s) => h("button", {
    class: `seg-btn${formState.status === s.id ? " active" : ""}`,
    text: s.label,
    onclick: () => { formState.status = s.id; triggerView({ id: "" }); },
  })));

  return h("div", { class: "card filter-bar" }, [
    h("div", { class: "search-row" }, [
      qInput,
      h("button", { class: "btn primary", text: "检索", onclick: () => triggerView({ id: "" }) }),
      h("button", {
        class: "btn ghost",
        text: "清空",
        onclick: () => {
          formState = { query: "", scope: "", kind: "", status: "all", cwd: "", sort: "updated_desc", limit: 50 };
          triggerView({ id: "" });
        },
      }),
    ]),
    h("div", { class: "filter-row" }, [
      statusSeg,
      sortSel,
      scopeSel,
      kindSel,
      h("input", {
        class: "input sm",
        type: "text",
        value: formState.cwd,
        placeholder: "按 cwd 防火墙预览（可选）",
        style: "width:210px",
        oninput: (e) => { formState.cwd = e.target.value; },
        onkeydown: (e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            triggerView({ id: "" });
          }
        },
      }),
    ]),
  ]);
}

function renderDetail(detail) {
  if (!detail || !detail.ok) {
    return h("div", { class: "card" }, [
      h("div", { class: "row-between" }, [
        h("span", { text: (detail && detail.error) || "读取记忆详情失败" }),
        h("button", { class: "btn sm", text: "← 返回列表", onclick: () => triggerView({ id: "" }) }),
      ]),
    ]);
  }
  const it = detail.item || {};
  return h("div", { class: "card", style: "display:flex;flex-direction:column;gap:12px" }, [
    h("div", { class: "row-between" }, [
      h("div", { class: "row", style: "gap:6px" }, [
        h("button", { class: "btn sm", text: "← 返回列表", onclick: () => triggerView({ id: "" }) }),
        it.status === "draft"
          ? h("button", { class: "btn sm primary", text: "批准生效", onclick: () => runCommand("mem-approve", { id: it.id }) })
          : null,
        h("button", {
          class: "btn sm",
          text: "编辑",
          onclick: () => navigateCommand("mem-edit", {
            id: it.id,
            title: it.title || "",
            content: it.content || "",
            scope: it.scope || "global",
            kind: it.kind || "fact",
            tags: (it.tags || []).join(", "),
            status: it.status || "active",
          }),
        }),
        it.status !== "archived"
          ? h("button", { class: "btn sm", text: "归档", onclick: () => runCommand("mem-archive", { id: it.id }) })
          : null,
        h("button", { class: "btn sm danger-ghost", text: "删除", onclick: () => runCommand("mem-delete", { id: it.id }) }),
      ]),
      statusBadge(it.status),
    ]),
    h("h3", { style: "margin:0;font-size:15px", text: it.title || it.id }),
    h("div", { class: "detail-meta" }, [
      h("div", {}, [h("span", { class: "k", text: "ID" }), h("span", { class: "mono", text: it.id })]),
      h("div", {}, [h("span", { class: "k", text: "作用域" }), scopeBadge(it.scope)]),
      h("div", {}, [h("span", { class: "k", text: "类型" }), h("span", { class: "badge", text: it.kind || "-" })]),
      h("div", {}, [h("span", { class: "k", text: "来源" }), h("span", { class: "mono small", text: it.source || "-" })]),
      h("div", {}, [h("span", { class: "k", text: "标签" }), h("span", { text: (it.tags || []).join(", ") || "-" })]),
      h("div", {}, [h("span", { class: "k", text: "更新时间" }), h("span", { text: it.updated || "-" })]),
      h("div", { style: "grid-column:1 / -1" }, [h("span", { class: "k", text: "事实源" }), h("span", { class: "mono small", text: it.file_path || "-" })]),
    ]),
    h("pre", { class: "pre-body", text: it.content || "" }),
  ]);
}

function renderList(data) {
  const items = Array.isArray(data.items) ? data.items : [];
  const terms = Array.isArray(data.highlight_terms) ? data.highlight_terms : [];
  if (!items.length) {
    return h("div", { class: "empty" }, [
      h("div", { text: data.indexed ? "当前筛选条件下暂无匹配记忆。" : "尚未建立共享记忆索引（memory.db）。" }),
      h("div", { class: "row" }, [
        h("button", { class: "btn sm primary", text: "+ 新增第一条记忆", onclick: () => navigateCommand("mem-add", {}) }),
        h("button", { class: "btn sm", text: "从历史记忆导入草稿", onclick: () => runCommand("mem-import-legacy", {}) }),
      ]),
    ]);
  }

  const countLabel = data.mode === "search"
    ? `匹配 ${items.length} 条`
    : `共 ${items.length} 条`;
  const capNote = items.length >= Number(formState.limit || 50) ? `（已达上限 ${formState.limit}，可输入关键词缩小范围）` : "";

  const listWrap = h("div", { class: "item-list" }, [
    h("div", { class: "small muted", text: `${countLabel}${capNote}` }),
    ...items.map((it) => {
    const snip = h("div", { class: "item-snippet" });
    snip.appendChild(renderHighlighted(it.snippet || "", terms));
    return h("div", { class: "item-card" }, [
      h("div", { class: "row-between" }, [
        h("button", {
          class: "item-title",
          type: "button",
          text: it.title || it.id,
          onclick: () => triggerView({ id: it.id }),
        }),
        h("div", { class: "row", style: "gap:5px" }, [
          it.status === "draft"
            ? h("button", { class: "btn xs primary", text: "批准", onclick: () => runCommand("mem-approve", { id: it.id }) })
            : null,
          h("button", {
            class: "btn xs",
            text: "编辑",
            onclick: () => navigateCommand("mem-edit", {
              id: it.id,
              title: it.title || "",
              scope: it.scope || "global",
              kind: it.kind || "fact",
              tags: (it.tags || []).join(", "),
              status: it.status || "active",
            }),
          }),
          it.status !== "archived"
            ? h("button", { class: "btn xs ghost", text: "归档", onclick: () => runCommand("mem-archive", { id: it.id }) })
            : null,
          h("button", { class: "btn xs danger-ghost", text: "删除", onclick: () => runCommand("mem-delete", { id: it.id }) }),
        ]),
      ]),
      h("div", { class: "row", style: "gap:6px" }, [
        statusBadge(it.status),
        scopeBadge(it.scope),
        h("span", { class: "badge", text: it.kind || "fact" }),
        ...(it.tags || []).slice(0, 4).map((t) => h("span", { class: "badge", text: `#${t}` })),
        h("span", { class: "small muted mono", text: it.updated || "" }),
      ]),
      it.snippet ? snip : null,
    ]);
  })]);
  return listWrap;
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);

  const page = h("div", { class: "page" });
  page.appendChild(renderHeader(currentData));
  page.appendChild(renderStats(currentData));
  page.appendChild(renderFilterBar(currentData));

  if (currentData.scope_context && currentData.scope_context.cwd) {
    const allowed = Array.isArray(currentData.allowed_scopes) ? currentData.allowed_scopes : [];
    page.appendChild(h("div", {
      class: "stats-strip",
      style: "border-color:var(--info-border);background:var(--info-soft);color:var(--info)",
    }, [
      h("span", {}, [
        "防火墙生效 · 允许作用域：",
        h("strong", { class: "mono", text: allowed.join(", ") || "-" }),
      ]),
      h("span", { class: "small mono", text: currentData.scope_context.cwd }),
    ]));
  }

  if (currentData.detail) {
    page.appendChild(renderDetail(currentData.detail));
  } else {
    const dupPanel = renderDuplicatesPanel(currentData);
    if (dupPanel) page.appendChild(dupPanel);
    page.appendChild(renderList(currentData));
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
      scope: f.scope || "",
      kind: f.kind || "",
      status: f.status || "all",
      cwd: f.cwd || "",
      sort: f.sort || "updated_desc",
      limit: Number(f.limit || 50),
    };
  }
  draw();
});

window.addEventListener("resize", reportHeight);
