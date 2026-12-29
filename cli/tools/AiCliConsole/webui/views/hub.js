// AI CLI 控制台 · AgentConfigHub 资产管家视图（沙箱 iframe）：
// 通过 parent.postMessage 与 WadeCliHub 交互：
//   hub-view            — 读取状态矩阵、MCP、Skills、Rules 与备份
//   hub-init            — 幂等初始化 Hub 事实源目录
//   hub-discover-import — 扫描本机 CLI 并收纳缺失资产（敏感值转占位符）
//   hub-sync            — 按目标/类型/Profile 预演 diff 并安全同步
//   hub-mcp-add / hub-mcp-toggle / hub-mcp-remove
//   hub-skills-link     — 调整 Skill 分发并可选立即同步
//   hub-restore         — 按目标端备份精准回滚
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

  .select {
    height: 28px; padding: 0 8px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12px; cursor: pointer;
  }
  .select:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); outline: none; }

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
  .strip {
    display: flex; align-items: center; justify-content: space-between;
    gap: 10px 14px; flex-wrap: wrap;
    padding: 10px 14px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-size: 12px;
  }

  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-danger { background: var(--danger-soft); color: var(--danger); border-color: var(--danger-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }

  .table-wrap { overflow-x: auto; border: 1px solid var(--border-subtle); border-radius: var(--radius-md); background: var(--bg-surface); }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { padding: 9px 11px; border-bottom: 1px solid var(--border-subtle); text-align: left; vertical-align: middle; white-space: nowrap; }
  th { background: var(--bg-subtle); color: var(--text-secondary); font-weight: 600; font-size: 11.5px; }
  td.wrap-cell { white-space: normal; max-width: 300px; }
  td.actions, th.actions { text-align: right; width: 1%; white-space: nowrap; }
  tr:last-child td { border-bottom: none; }
  tbody tr:hover { background: var(--bg-subtle); }
  th.sortable-th { cursor: pointer; user-select: none; }
  th.sortable-th:hover { color: var(--text-primary); background: var(--bg-hover); }
  th.sortable-th:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
  .row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 4px; }

  .empty {
    padding: 22px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }

  .pre-box {
    margin: 0; padding: 11px 13px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-family: var(--font-mono); font-size: 12px; line-height: 1.55;
    white-space: pre-wrap; word-break: break-word; overflow-x: auto;
  }

  .grid-targets {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 310px), 1fr));
    gap: 12px;
  }
  .target-card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 13px 14px;
    display: flex; flex-direction: column; gap: 8px;
  }
`;
document.head.appendChild(styleEl);

let currentData = null;
let currentCommand = "hub-view";
let activeTab = "matrix"; // "matrix" | "mcp" | "skills" | "rules" | "targets"
let selectedProfile = "default";
let rulesTarget = "claude";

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

function statusBadge(status, title) {
  const s = String(status || "-");
  const tip = title ? String(title) : undefined;
  if (s === "synced" || s === "unchanged") return h("span", { class: "badge badge-ok", title: tip, text: "已同步" });
  if (s === "drifted") return h("span", { class: "badge badge-warn", title: tip, text: "待同步" });
  if (s === "conflict") return h("span", { class: "badge badge-danger", title: tip, text: "冲突/外部修改" });
  if (s === "missing") return h("span", { class: "badge badge-info", title: tip, text: "文件缺失" });
  if (s === "unsupported") return h("span", { class: "badge", title: tip, text: "不支持" });
  if (s === "error") return h("span", { class: "badge badge-danger", title: tip, text: "错误" });
  if (s.startsWith("unmanaged")) return h("span", { class: "badge badge-info", title: tip, text: s });
  return h("span", { class: "badge", title: tip, text: s });
}

function summarizeStatusTooltip(statusItems, target, kind) {
  const matched = (statusItems || []).filter((it) => it.target === target && it.kind === kind);
  if (!matched.length) return "";
  const notable = matched.filter((it) => it.status === "conflict" || it.status === "error" || it.status === "drifted");
  const source = notable.length ? notable : matched;
  return source
    .map((it) => `${it.item ? `[${it.item}] ` : ""}${it.summary || it.status}`)
    .join("；");
}

const _sortMemory = new Map();

function _readSortState(storageKey, fallback) {
  if (storageKey) {
    try {
      const raw = window.sessionStorage.getItem("aicli:sort:" + storageKey);
      if (raw) {
        const p = JSON.parse(raw);
        if (p && typeof p.key === "string" && (p.dir === "asc" || p.dir === "desc")) return { key: p.key, dir: p.dir };
      }
    } catch (_) { /* sandboxed iframe without storage access */ }
    if (_sortMemory.has(storageKey)) return { ..._sortMemory.get(storageKey) };
  }
  return fallback ? { ...fallback } : null;
}

function _writeSortState(storageKey, state) {
  if (!storageKey || !state) return;
  _sortMemory.set(storageKey, { ...state });
  try { window.sessionStorage.setItem("aicli:sort:" + storageKey, JSON.stringify(state)); } catch (_) {}
}

function _compareSortVals(a, b, dir = "asc") {
  const ea = a === undefined || a === null || a === "";
  const eb = b === undefined || b === null || b === "";
  if (ea && eb) return 0;
  if (ea) return 1;
  if (eb) return -1;
  let cmp;
  if (typeof a === "number" && typeof b === "number") cmp = a === b ? 0 : (a < b ? -1 : 1);
  else if (typeof a === "boolean" && typeof b === "boolean") cmp = a === b ? 0 : (a ? 1 : -1);
  else cmp = String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: "base" });
  return dir === "desc" ? -cmp : cmp;
}

function buildHubTable(columns, rows, options = {}) {
  const secondary = Array.isArray(options.secondarySort) ? options.secondarySort : [];
  let state = _readSortState(options.storageKey || "hub-default", options.defaultSort || null);
  const theadRow = h("tr");
  const thead = h("thead", {}, theadRow);
  const tbody = h("tbody");
  const isSortable = (c) => c.sortable !== false && c.key !== "actions";

  const colByKey = (k) => columns.find((c) => (c.key || "") === k);

  function sortRows() {
    const list = rows.map((r, idx) => ({ r, idx }));
    list.sort((a, b) => {
      if (state && state.key) {
        const col = colByKey(state.key);
        if (col && isSortable(col)) {
          const av = col.sortValue ? col.sortValue(a.r) : a.r[col.key];
          const bv = col.sortValue ? col.sortValue(b.r) : b.r[col.key];
          const base = _compareSortVals(av, bv, state.dir);
          if (base !== 0) return base;
        }
      }
      for (const sec of secondary) {
        const col = colByKey(sec.key);
        if (!col) continue;
        const av = col.sortValue ? col.sortValue(a.r) : a.r[col.key];
        const bv = col.sortValue ? col.sortValue(b.r) : b.r[col.key];
        const base = _compareSortVals(av, bv, sec.dir);
        if (base !== 0) return base;
      }
      return a.idx - b.idx;
    });
    return list.map((x) => x.r);
  }

  function renderHead() {
    while (theadRow.firstChild) theadRow.removeChild(theadRow.firstChild);
    columns.forEach((c) => {
      const sortable = isSortable(c);
      const active = sortable && state && state.key === (c.key || "");
      const attrs = {
        class: `${c.cls || ""}${sortable ? " sortable-th" : ""}`.trim(),
        "aria-sort": sortable ? (active ? (state.dir === "asc" ? "ascending" : "descending") : "none") : undefined,
        scope: "col",
        tabindex: sortable ? "0" : undefined,
      };
      const arrow = active ? (state.dir === "asc" ? "▲" : "▼") : (sortable ? "↕" : "");
      const th = h("th", attrs, [
        h("span", { text: c.label }),
        sortable ? h("span", { class: active ? "" : "muted", style: active ? "margin-left:4px;font-size:10px" : "margin-left:4px;font-size:10px;opacity:0.45", text: arrow }) : null,
      ]);
      if (sortable) {
        const toggleSort = () => {
          if (state && state.key === c.key) {
            state.dir = state.dir === "asc" ? "desc" : "asc";
          } else {
            state = { key: c.key, dir: c.defaultSortDir || "asc" };
          }
          _writeSortState(options.storageKey || "hub-default", state);
          renderHead();
          renderBody();
          reportHeight();
        };
        th.addEventListener("click", toggleSort);
        th.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            toggleSort();
          }
        });
      }
      theadRow.appendChild(th);
    });
  }

  function renderBody() {
    while (tbody.firstChild) tbody.removeChild(tbody.firstChild);
    for (const r of sortRows()) {
      tbody.appendChild(h("tr", { class: r._rowClass || "" }, columns.map((c) => {
        const val = c.render ? c.render(r) : r[c.key];
        const tdCls = c.cls || (c.mono ? "mono" : "");
        return h("td", { class: tdCls }, val);
      })));
    }
  }

  renderHead();
  renderBody();
  return h("div", { class: "table-wrap" }, h("table", {}, [thead, tbody]));
}

function renderMatrixTab(data) {
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const matrix = Array.isArray(data.matrix) ? data.matrix : [];
  const statusItems = Array.isArray(data.status_items) ? data.status_items : [];
  if (!matrix.length) {
    wrap.appendChild(h("div", { class: "empty", text: "暂无目标端状态数据。" }));
    return wrap;
  }
  wrap.appendChild(buildHubTable([
    {
      key: "target", label: "目标端", sortValue: (r) => r.display_name || r.target,
      render: (row) => h("div", {}, [
        h("strong", { text: row.display_name || row.target }),
        h("div", { class: "small muted mono", text: row.target }),
      ]),
    },
    { key: "mcp", label: "MCP", sortValue: (r) => r.mcp || "", render: (row) => statusBadge(row.mcp, summarizeStatusTooltip(statusItems, row.target, "mcp")) },
    { key: "skills", label: "Skills", sortValue: (r) => r.skills || "", render: (row) => statusBadge(row.skills, summarizeStatusTooltip(statusItems, row.target, "skills")) },
    { key: "rules", label: "Rules", sortValue: (r) => r.rules || "", render: (row) => statusBadge(row.rules, summarizeStatusTooltip(statusItems, row.target, "rules")) },
    {
      key: "actions", label: "操作", cls: "actions", sortable: false,
      render: (row) => h("div", { class: "row-actions" }, [
        h("button", {
          class: "btn xs primary",
          text: "同步此端",
          onclick: () => runCommand("hub-sync", { target: row.target, profile: selectedProfile }),
        }),
        h("button", {
          class: "btn xs ghost",
          text: "回滚",
          onclick: () => navigateCommand("hub-restore", { target: row.target }),
        }),
      ]),
    },
  ], matrix, { storageKey: "hub-matrix", defaultSort: { key: "target", dir: "asc" } }));

  const issues = statusItems.filter((it) => it.status === "conflict" || it.status === "error");
  if (issues.length > 0) {
    wrap.appendChild(h("div", {
      class: "card",
      style: "border-color:var(--danger-border);background:var(--danger-soft);display:flex;flex-direction:column;gap:6px",
    }, [
      h("strong", { style: "color:var(--danger);font-size:12.5px", text: `需处理冲突/错误（${issues.length} 项）` }),
      ...issues.map((it) => h("div", { class: "small", style: "color:var(--danger)" }, [
        h("span", { class: "mono", style: "font-weight:600", text: `${it.target}/${it.kind}${it.item ? `/${it.item}` : ""}` }),
        `：${it.summary || it.status}`,
      ])),
    ]));
  }
  return wrap;
}

function renderMcpTab(data) {
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const servers = Array.isArray(data.mcp_servers) ? data.mcp_servers : [];
  const envCheck = data.env_check || null;
  wrap.appendChild(h("div", { class: "row-between" }, [
    h("span", { class: "small muted", text: `fact-source: mcp.toml（共 ${servers.length} 项；敏感 env 仅允许 \${env:VAR} 占位符）` }),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm", text: "+ 预置 aicli-memory", onclick: () => runCommand("hub-mcp-preset", { name: "aicli-memory" }) }),
      h("button", { class: "btn sm primary", text: "+ 新增 MCP", onclick: () => navigateCommand("hub-mcp-add", {}) }),
    ]),
  ]));
  if (envCheck && envCheck.total > 0) {
    if (envCheck.missing_count > 0) {
      const missingItems = (envCheck.vars || []).filter((v) => !v.present);
      wrap.appendChild(h("div", {
        class: "card",
        style: "border-color:var(--warn-border);background:var(--warn-soft);display:flex;flex-direction:column;gap:5px;padding:10px 13px",
      }, [
        h("strong", { style: "color:var(--warn);font-size:12.5px", text: `缺失 ${envCheck.missing_count}/${envCheck.total} 个 \${env:VAR} 环境变量（不会读取值，请在系统环境中配置）` }),
        ...missingItems.map((v) => h("div", { class: "small", style: "color:var(--warn)" }, [
          h("span", { class: "mono", style: "font-weight:600", text: v.name }),
          `（关联 MCP：${(v.servers || []).join(", ")}）`,
        ])),
      ]));
    } else {
      wrap.appendChild(h("div", { class: "row" }, [
        h("span", { class: "badge badge-ok", text: `\${env:VAR} 环境变量已就绪 (${envCheck.total}/${envCheck.total})` }),
      ]));
    }
  }
  if (!servers.length) {
    wrap.appendChild(h("div", { class: "empty" }, [
      h("span", { text: "Hub 尚未定义任何 MCP Server。" }),
      h("button", { class: "btn sm", text: "从本机扫描并收纳", onclick: () => runCommand("hub-discover-import", { kind: "mcp" }) }),
    ]));
    return wrap;
  }
  wrap.appendChild(buildHubTable([
    {
      key: "name", label: "名称 / 协议", sortValue: (s) => s.name || "",
      render: (s) => h("div", {}, [
        h("span", { class: "mono", style: "font-weight:600", text: s.name }),
        h("div", { class: "small muted", text: `${s.transport}${s.read_only ? " · 只读" : ""}` }),
      ]),
    },
    { key: "enabled", label: "状态", sortValue: (s) => (s.enabled ? 0 : 1), render: (s) => (s.enabled ? h("span", { class: "badge badge-ok", text: "启用" }) : h("span", { class: "badge", text: "停用" })) },
    { key: "targets", label: "目标端", sortValue: (s) => (s.targets || []).join(", "), render: (s) => (s.targets || []).length ? s.targets.join(", ") : "全部支持端" },
    { key: "profiles", label: "Profile", cls: "mono small", sortValue: (s) => (s.profiles || ["default"]).join(", "), render: (s) => (s.profiles || ["default"]).join(", ") },
    { key: "entry", label: "入口", cls: "wrap-cell mono small", sortValue: (s) => s.command || s.url || "", render: (s) => s.command || s.url || "-" },
    {
      key: "actions", label: "操作", cls: "actions", sortable: false,
      render: (s) => h("div", { class: "row-actions" }, [
        h("button", {
          class: "btn xs",
          text: s.enabled ? "停用" : "启用",
          onclick: () => runCommand("hub-mcp-toggle", s.enabled ? { name: s.name, disable: true } : { name: s.name, enable: true }),
        }),
        h("button", {
          class: "btn xs danger-ghost",
          text: "移除",
          onclick: () => runCommand("hub-mcp-remove", { name: s.name }),
        }),
      ]),
    },
  ], servers, { storageKey: "hub-mcp", defaultSort: { key: "name", dir: "asc" }, secondarySort: [{ key: "enabled", dir: "asc" }] }));
  return wrap;
}

function renderSkillsTab(data) {
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const skills = Array.isArray(data.skills) ? data.skills : [];
  wrap.appendChild(h("div", { class: "row-between" }, [
    h("span", { class: "small muted", text: `同步模式：${data.skill_sync_mode || "junction"}（优先 Junction，跨卷自动回退哈希校验镜像）` }),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm", text: "扫描收纳 Skills", onclick: () => runCommand("hub-discover-import", { kind: "skills" }) }),
      h("button", { class: "btn sm primary", text: "同步全部 Skills", onclick: () => runCommand("hub-sync", { kind: "skills", profile: selectedProfile }) }),
    ]),
  ]));
  if (!skills.length) {
    wrap.appendChild(h("div", { class: "empty", text: "Hub skills 目录暂无 Skill。点击「扫描收纳 Skills」从本机目录导入。" }));
    return wrap;
  }
  wrap.appendChild(buildHubTable([
    {
      key: "name", label: "Skill", sortValue: (sk) => sk.name || "",
      render: (sk) => h("div", {}, [
        h("span", { class: "mono", style: "font-weight:600", text: sk.name }),
        h("div", { class: "small muted wrap-cell", text: sk.description || "-" }),
        !sk.valid && (sk.issues || []).length
          ? h("div", { class: "small wrap-cell", style: "color:var(--warn)", text: sk.issues.join("；") })
          : null,
      ]),
    },
    { key: "valid", label: "规范校验", sortValue: (sk) => (sk.valid ? 0 : 1), render: (sk) => (sk.valid
      ? h("span", { class: "badge badge-ok", text: "通过" })
      : h("span", { class: "badge badge-warn", title: (sk.issues || []).join("；"), text: `${(sk.issues || []).length} 项提示` })) },
    { key: "targets", label: "目标端", sortValue: (sk) => (sk.targets || []).join(", "), render: (sk) => ((sk.targets || []).length ? sk.targets.join(", ") : "全部支持端") },
    { key: "enabled", label: "状态", sortValue: (sk) => (sk.enabled ? 0 : 1), render: (sk) => (sk.enabled ? h("span", { class: "badge badge-ok", text: "启用" }) : h("span", { class: "badge", text: "停用" })) },
    { key: "file_count", label: "文件 / 哈希", cls: "small mono", sortValue: (sk) => Number(sk.file_count || 0), render: (sk) => `${sk.file_count || 0} 文件 · ${String(sk.content_hash || "").slice(0, 8)}` },
    {
      key: "actions", label: "操作", cls: "actions", sortable: false,
      render: (sk) => h("div", { class: "row-actions" }, [
        h("button", {
          class: "btn xs",
          text: "配置分发",
          onclick: () => navigateCommand("hub-skills-link", {
            name: sk.name,
            apply: true,
            ...((sk.targets || []).length ? { target: sk.targets } : {}),
          }),
        }),
      ]),
    },
  ], skills, { storageKey: "hub-skills", defaultSort: { key: "name", dir: "asc" }, secondarySort: [{ key: "valid", dir: "asc" }] }));
  return wrap;
}

function renderRulesTab(data) {
  const wrap = h("div", { style: "display:flex;flex-direction:column;gap:12px" });
  const frags = Array.isArray(data.rule_fragments) ? data.rule_fragments : [];
  const ruleTargets = (data.capabilities || []).filter((c) => c.supports_rules);
  if (ruleTargets.length && !ruleTargets.some((t) => t.id === rulesTarget)) {
    rulesTarget = ruleTargets[0].id;
  }
  const previewsMap = (data.rules_previews && typeof data.rules_previews === "object") ? data.rules_previews : {};
  const preview = previewsMap[rulesTarget] || data.rules_preview || {};

  const sel = h("select", {
    class: "select",
    onchange: (e) => {
      rulesTarget = e.target.value;
      if (previewsMap[rulesTarget]) {
        draw();
      } else {
        runCommand(currentCommand, { profile: selectedProfile, target: rulesTarget });
      }
    },
  }, ruleTargets.map((t) => h("option", { value: t.id, text: `${t.display_name} (${t.id})`, selected: t.id === (preview.target || rulesTarget) })));

  wrap.appendChild(h("div", { class: "row-between" }, [
    h("div", { class: "row" }, [
      h("span", { class: "small muted", text: "预览目标端：" }),
      sel,
      h("button", { class: "btn sm primary", text: "同步全部 Rules", onclick: () => runCommand("hub-sync", { kind: "rules", profile: selectedProfile }) }),
    ]),
    h("span", { class: "small muted", text: `片段数：${frags.length}` }),
  ]));

  const sources = Array.isArray(preview.sources) ? preview.sources : [];
  if (sources.length) {
    wrap.appendChild(h("div", { class: "row" }, sources.map((s) => h("span", {
      class: `badge${s.skipped_empty ? "" : " badge-info"}`,
      text: s.skipped_empty ? `${s.fragment} (空/跳过)` : `${s.fragment} L${s.start_line}-${s.end_line}`,
    }))));
  }
  wrap.appendChild(preview.has_content
    ? h("pre", { class: "pre-box", text: preview.wrapped_block || "" })
    : h("div", { class: "empty", text: "当前 Hub 规则片段为空或仅含注释，同步时不会向目标文件写入空区块。" }));
  return wrap;
}

function renderTargetsTab(data) {
  const caps = Array.isArray(data.capabilities) ? data.capabilities : [];
  const backups = data.backups || {};
  return h("div", { class: "grid-targets" }, caps.map((c) => {
    const bList = Array.isArray(backups[c.id]) ? backups[c.id] : [];
    return h("div", { class: "target-card" }, [
      h("div", { class: "row-between" }, [
        h("strong", { text: c.display_name }),
        h("span", { class: "badge", text: c.id }),
      ]),
      h("div", { class: "row", style: "gap:5px" }, [
        h("span", { class: `badge${c.supports_mcp ? " badge-ok" : ""}`, text: c.supports_mcp ? `MCP (${c.mcp_format})` : "MCP 不支持" }),
        h("span", { class: `badge${c.supports_skills ? " badge-ok" : ""}`, text: c.supports_skills ? "Skills" : "Skills 不支持" }),
        h("span", { class: `badge${c.supports_rules ? " badge-ok" : ""}`, text: c.supports_rules ? "Rules" : "Rules 不支持" }),
      ]),
      h("div", { class: "small muted", text: c.notes || "-" }),
      h("div", { class: "row-between", style: "margin-top:auto;padding-top:6px;border-top:1px solid var(--border-subtle)" }, [
        h("span", { class: "small muted", text: `备份数：${bList.length}` }),
        bList.length
          ? h("button", {
              class: "btn xs",
              text: "选择备份回滚",
              onclick: () => navigateCommand("hub-restore", { target: c.id }),
            })
          : h("span", { class: "small muted", text: "暂无备份" }),
      ]),
    ]);
  }));
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);

  const page = h("div", { class: "page" });
  const profiles = Array.isArray(currentData.profiles) && currentData.profiles.length ? currentData.profiles : ["default"];
  selectedProfile = currentData.profile || selectedProfile || "default";

  const profSel = h("select", {
    class: "select",
    "aria-label": "Profile",
    onchange: (e) => {
      selectedProfile = e.target.value;
      runCommand(currentCommand, { profile: selectedProfile });
    },
  }, profiles.map((p) => h("option", { value: p, text: p, selected: p === selectedProfile })));

  page.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("div", { class: "row", style: "gap:8px" }, [
        h("h2", { class: "page-title", text: "资产管家（AgentConfigHub）" }),
        currentData.hub_initialized
          ? h("span", { class: "badge badge-ok", text: "已初始化" })
          : h("span", { class: "badge badge-warn", text: "未初始化" }),
        (currentData.env_check && currentData.env_check.missing_count > 0)
          ? h("span", { class: "badge badge-warn", text: `缺失 ${currentData.env_check.missing_count} 个环境变量` })
          : null,
      ]),
      h("div", { class: "page-sub mono", text: currentData.hub_dir || "" }),
    ]),
    h("div", { class: "row" }, [
      !currentData.hub_initialized
        ? h("button", { class: "btn sm", text: "初始化 Hub", onclick: () => runCommand("hub-init", {}) })
        : null,
      h("button", { class: "btn sm", text: "扫描并收纳", onclick: () => runCommand("hub-discover-import", {}) }),
      h("button", { class: "btn sm primary", text: "预览并同步全部", onclick: () => runCommand("hub-sync", { profile: selectedProfile }) }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, { profile: selectedProfile }) }),
    ]),
  ]));

  const tabs = [
    { id: "matrix", label: "同步矩阵" },
    { id: "mcp", label: `MCP 管理 (${(currentData.mcp_servers || []).length})` },
    { id: "skills", label: `Skills 管理 (${(currentData.skills || []).length})` },
    { id: "rules", label: `Rules 预览 (${(currentData.rule_fragments || []).length})` },
    { id: "targets", label: `目标端与备份 (${(currentData.capabilities || []).length})` },
  ];

  page.appendChild(h("div", { class: "strip" }, [
    h("div", { class: "seg" }, tabs.map((t) => h("button", {
      class: `seg-btn${activeTab === t.id ? " active" : ""}`,
      text: t.label,
      onclick: () => { activeTab = t.id; draw(); },
    }))),
    h("div", { class: "row" }, [
      h("span", { class: "small muted", text: "Profile：" }),
      profSel,
    ]),
  ]));

  if (activeTab === "mcp") page.appendChild(renderMcpTab(currentData));
  else if (activeTab === "skills") page.appendChild(renderSkillsTab(currentData));
  else if (activeTab === "rules") page.appendChild(renderRulesTab(currentData));
  else if (activeTab === "targets") page.appendChild(renderTargetsTab(currentData));
  else page.appendChild(renderMatrixTab(currentData));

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
  if (currentData?.rules_preview?.target && currentData.rules_preview.target !== "all") {
    rulesTarget = currentData.rules_preview.target;
  }
  draw();
});

window.addEventListener("resize", reportHeight);
