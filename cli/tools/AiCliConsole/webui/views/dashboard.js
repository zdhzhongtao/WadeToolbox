// AI CLI 控制台页面视图（沙箱 iframe）：
// 根据宿主传入的 msg.view 渲染单个聚焦页面：
//   "agents" — Agent 工作台（默认首页：卡片快切 + 基准同步 + 默认账号重置）
//   "keys"   — Key 档案列表页（经典 List → 跳转 新增/编辑 表单 + 行内切换/启停/删除）
//   "models" — 模型管理列表页（按 Agent 筛选 + 跳转添加/移除 + 自动同步 + 切换使用）
//   "usage"  — 用量与报表页（KPI + 每日柱状图 + 构成分析 + HTML/CSV 报表 + 配置单价）
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  :root {
    --viz-total: #257de0;
    --viz-input: #3b82f6;
    --viz-cache-read: #10b981;
    --viz-cache-write: #f59e0b;
    --viz-output: #8b5cf6;
    --viz-avg: #94a3b8;
    --viz-grid: #e2e8f0;
    --viz-axis: #64748b;
    --viz-tooltip-bg: #0f172a;
    --viz-tooltip-text: #f8fafc;
  }
  :root[data-theme="dark"] {
    --viz-total: #3898ff;
    --viz-input: #60a5fa;
    --viz-cache-read: #34d399;
    --viz-cache-write: #fbbf24;
    --viz-output: #a78bfa;
    --viz-avg: #64748b;
    --viz-grid: #243247;
    --viz-axis: #94a3b8;
    --viz-tooltip-bg: #1e293b;
    --viz-tooltip-text: #f1f5f9;
  }
  * { box-sizing: border-box; }
  body { font-family: var(--font-sans); font-size: 13px; line-height: 1.5; color: var(--text-primary); }
  .page { display: flex; flex-direction: column; gap: 14px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .grow { flex: 1 1 0; min-width: 0; }

  /* Buttons & Inputs */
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
  .select { cursor: pointer; }
  .input.sm, .select.sm { height: 28px; font-size: 12px; padding: 0 8px; }
  .mono { font-family: var(--font-mono); font-size: 12px; }
  .muted { color: var(--text-muted); }
  .small { font-size: 11.5px; }

  .seg {
    display: inline-flex; padding: 2px; border-radius: var(--radius-md);
    background: var(--bg-subtle); border: 1px solid var(--border-subtle); gap: 2px; flex-wrap: wrap;
  }
  .seg-btn {
    border: none; background: transparent; color: var(--text-secondary);
    padding: 4px 10px; border-radius: var(--radius-sm); font: inherit; font-size: 12px;
    cursor: pointer; white-space: nowrap;
    transition: background 120ms ease, color 120ms ease;
  }
  .seg-btn:hover { color: var(--text-primary); }
  .seg-btn.active {
    background: var(--bg-surface); color: var(--text-primary);
    font-weight: 600; box-shadow: var(--shadow-sm);
  }

  /* Surfaces & Headers */
  .page-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
    padding-bottom: 12px; border-bottom: 1px solid var(--border-subtle);
  }
  .page-title { font-size: 16px; font-weight: 700; margin: 0; letter-spacing: -0.01em; }
  .page-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; }

  .card {
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 14px 16px;
  }
  .sync-strip {
    display: flex; align-items: center; justify-content: space-between;
    gap: 10px 14px; flex-wrap: wrap;
    padding: 10px 14px; border-radius: var(--radius-lg);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
  }
  .sync-label { font-size: 12.5px; font-weight: 700; color: var(--text-primary); white-space: nowrap; }
  .sync-check { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--text-secondary); cursor: pointer; white-space: nowrap; }

  .alert-banner {
    border: 1px solid var(--warn-border); background: var(--warn-soft); color: var(--warn);
    border-radius: var(--radius-md); overflow: hidden;
  }
  .alert-banner.is-danger { border-color: var(--danger-border); background: var(--danger-soft); color: var(--danger); }
  .alert-banner summary {
    padding: 8px 12px; cursor: pointer; font-weight: 600; font-size: 12.5px;
    list-style: none; display: flex; align-items: center; justify-content: space-between;
  }
  .alert-banner summary::-webkit-details-marker { display: none; }
  .alert-banner summary::after { content: "查看详情"; font-size: 11.5px; font-weight: 500; opacity: 0.85; }
  .alert-banner[open] summary::after { content: "收起"; }
  .alert-list { margin: 0; padding: 0 16px 10px 30px; font-size: 12px; display: flex; flex-direction: column; gap: 3px; }

  /* Agent Cards Grid */
  .agents-grid {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr));
    gap: 14px;
  }
  .agent-card {
    position: relative; overflow: hidden;
    border: 1px solid var(--border-subtle); border-radius: var(--radius-lg);
    background: var(--bg-surface); padding: 15px 16px 12px;
    display: flex; flex-direction: column; gap: 11px;
    transition: border-color 140ms ease, box-shadow 140ms ease;
  }
  .agent-card:hover { border-color: var(--border-strong); box-shadow: var(--shadow-sm); }
  .agent-card.has-issue { border-color: var(--danger-border); }
  .agent-accent { position: absolute; top: 0; left: 0; right: 0; height: 3px; background: var(--agent-color, var(--accent)); }
  .agent-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .agent-identity { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .agent-dot { width: 9px; height: 9px; border-radius: 50%; flex-shrink: 0; display: inline-block; background: var(--agent-color, var(--accent)); }
  .agent-name { font-size: 14.5px; font-weight: 700; letter-spacing: -0.01em; white-space: nowrap; }
  .agent-fmt {
    font-family: var(--font-mono); font-size: 10.5px; padding: 1px 6px;
    border-radius: 4px; background: var(--bg-subtle); color: var(--text-muted);
    border: 1px solid var(--border-subtle); text-transform: uppercase;
  }
  .agent-summary {
    display: grid; grid-template-columns: auto 1fr; gap: 3px 10px;
    font-size: 12px; padding: 8px 10px; border-radius: var(--radius-md); background: var(--bg-subtle);
  }
  .agent-summary .k { color: var(--text-muted); white-space: nowrap; }
  .agent-summary .v { color: var(--text-primary); text-align: right; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .agent-control { display: flex; flex-direction: column; gap: 4px; }
  .agent-control-label { font-size: 11.5px; font-weight: 600; color: var(--text-secondary); }
  .agent-control-row { display: flex; align-items: center; gap: 6px; }
  .agent-control-row .select { flex: 1 1 0; width: 100%; }
  .agent-foot {
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    padding-top: 8px; border-top: 1px solid var(--border-subtle); flex-wrap: wrap;
  }
  .agent-err {
    font-size: 11.5px; padding: 6px 8px; border-radius: var(--radius-sm);
    background: var(--danger-soft); color: var(--danger);
    border: 1px solid var(--danger-border); word-break: break-word;
  }

  /* Badges */
  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-danger { background: var(--danger-soft); color: var(--danger); border-color: var(--danger-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }

  .empty {
    padding: 20px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
  }

  /* Lists & Tables */
  .table-wrap { overflow-x: auto; border: 1px solid var(--border-subtle); border-radius: var(--radius-md); background: var(--bg-surface); }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { padding: 9px 11px; border-bottom: 1px solid var(--border-subtle); text-align: left; vertical-align: middle; white-space: nowrap; }
  th { background: var(--bg-subtle); color: var(--text-secondary); font-weight: 600; font-size: 11.5px; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  td.actions, th.actions { text-align: right; width: 1%; white-space: nowrap; }
  td.wrap-cell { white-space: normal; max-width: 280px; }
  tr:last-child td { border-bottom: none; }
  tbody tr:hover { background: var(--bg-subtle); }
  tbody tr.is-active-row { background: var(--ok-soft); }
  .row-actions { display: inline-flex; align-items: center; justify-content: flex-end; gap: 4px; }
  .primary-cell { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .primary-title { font-weight: 600; color: var(--text-primary); }
  .primary-sub { font-size: 11.5px; color: var(--text-muted); }

  /* Collapsible details */
  details.panel { border: 1px solid var(--border-subtle); border-radius: var(--radius-lg); background: var(--bg-surface); overflow: hidden; }
  details.panel > summary {
    padding: 10px 14px; cursor: pointer; font-weight: 600; font-size: 12.5px;
    color: var(--text-secondary); background: var(--bg-subtle); list-style: none;
    display: flex; align-items: center; justify-content: space-between;
  }
  details.panel > summary::-webkit-details-marker { display: none; }
  details.panel > summary::after { content: "展开"; font-size: 11.5px; color: var(--text-muted); font-weight: 500; }
  details.panel[open] > summary::after { content: "收起"; }
  details.panel > .panel-body { padding: 14px; }

  /* Usage & Charts */
  .grid-kpi { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
  .kpi-card { display: flex; flex-direction: column; gap: 3px; }
  .kpi-label { font-size: 12px; color: var(--text-muted); display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .kpi-value { font-size: 22px; font-weight: 700; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; }
  .kpi-sub { font-size: 11.5px; color: var(--text-muted); font-variant-numeric: tabular-nums; }
  .section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
  .section-title { font-weight: 700; font-size: 14px; margin: 0; }

  .chart-wrap { position: relative; width: 100%; }
  .chart-svg { display: block; width: 100%; height: auto; }
  .chart-svg text { fill: var(--viz-axis); font-family: var(--font-sans); font-size: 11px; }
  .chart-svg .grid { stroke: var(--viz-grid); stroke-width: 1; shape-rendering: crispEdges; }
  .chart-svg .avg-line { stroke: var(--viz-avg); stroke-width: 1.2; stroke-dasharray: 4 4; }
  .chart-svg .avg-lbl { fill: var(--viz-axis); font-size: 10.5px; }
  .chart-svg .lbl { fill: var(--text-secondary); font-weight: 600; }
  .chart-svg .bar { transition: opacity 120ms ease; }
  .chart-svg .bar-total { fill: var(--viz-total); }
  .chart-svg .bar-input { fill: var(--viz-input); }
  .chart-svg .bar-cache-read { fill: var(--viz-cache-read); }
  .chart-svg .bar-cache-write { fill: var(--viz-cache-write); }
  .chart-svg .bar-output { fill: var(--viz-output); }
  .chart-svg .bar.is-hover { opacity: 0.76; }
  .chart-svg .today-dot { fill: var(--accent); }
  .chart-svg .hit { fill: transparent; cursor: pointer; outline: none; }
  .chart-svg .hit:focus-visible { stroke: var(--accent); stroke-width: 1.5; }
  .legend { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 11.5px; color: var(--text-secondary); margin-bottom: 6px; }
  .legend-item { display: inline-flex; align-items: center; gap: 5px; }
  .legend-swatch { width: 10px; height: 10px; border-radius: 2px; display: inline-block; }

  .viz-tooltip {
    position: absolute; z-index: 10; pointer-events: none; min-width: 196px;
    padding: 8px 11px; border-radius: var(--radius-md);
    background: var(--viz-tooltip-bg); color: var(--viz-tooltip-text);
    box-shadow: var(--shadow-md); font-size: 12px; line-height: 1.55;
  }
  .viz-tooltip .t-title { font-weight: 700; margin-bottom: 3px; border-bottom: 1px solid rgba(255,255,255,0.12); padding-bottom: 2px; }
  .viz-tooltip .t-row { display: flex; justify-content: space-between; gap: 14px; font-variant-numeric: tabular-nums; }
  .viz-tooltip .t-row .t-k { opacity: 0.78; }

  .share-cell { display: flex; align-items: center; gap: 6px; justify-content: flex-end; }
  .share-track { width: 48px; height: 6px; border-radius: 999px; background: var(--bg-subtle); overflow: hidden; flex-shrink: 0; }
  .share-fill { height: 100%; background: var(--viz-total); border-radius: 999px; }
`;
document.head.appendChild(styleEl);

// View state
let currentData = null;
let currentView = "agents"; // "agents" | "keys" | "models" | "usage"
let currentCommand = "overview";
let currentRange = 14;
let chartMode = "total";
let breakdownDim = "tool";
let keyToolFilter = "all";
let keySearch = "";
let modelToolFilter = "claude";
let modelSearch = "";
let syncSourceTool = "claude";
let syncIncludeUnconfigured = false;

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

function fmtInt(n) { return Number(n || 0).toLocaleString("en-US"); }
function fmtCompact(n) {
  const v = Number(n || 0);
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(1)}K`;
  return String(Math.round(v));
}
function fmtPct(rate) { return `${(Number(rate || 0) * 100).toFixed(1)}%`; }

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function navigateCommand(command, params) {
  parent.postMessage({ type: "navigate", command, params: params || {} }, "*");
}

let lastReportedHeight = 0;
function reportHeight() {
  requestAnimationFrame(() => {
    const height = Math.ceil(root.getBoundingClientRect().height + 24);
    if (Math.abs(height - lastReportedHeight) < 2) return;
    lastReportedHeight = height;
    parent.postMessage({ type: "resize", height }, "*");
  });
}
if (typeof ResizeObserver !== "undefined") {
  new ResizeObserver(() => reportHeight()).observe(root);
}

function getAgentSpecs(data) {
  if (Array.isArray(data?.agents) && data.agents.length > 0) return data.agents;
  return (data?.tools || []).map((t) => ({
    id: t.tool, display_name: t.tool, short_name: t.tool,
    config_format: "conf", color: "#6366f1", supports_usage: true,
  }));
}

function getAgentSpec(agents, toolId) {
  return agents.find((a) => a.id === toolId) || { id: toolId, display_name: toolId, short_name: toolId, config_format: "conf", color: "#6366f1" };
}

function buildGroupedPresetOptions(presets) {
  const byProv = new Map();
  for (const ps of presets || []) {
    const key = ps.provider_name || ps.provider || "其他";
    if (!byProv.has(key)) byProv.set(key, []);
    byProv.get(key).push(ps);
  }
  const nodes = [];
  for (const [provLabel, list] of byProv.entries()) {
    nodes.push(h("optgroup", { label: provLabel }, list.map((ps) =>
      h("option", { value: ps.name, text: `${ps.name}${ps.model && ps.model !== ps.name ? ` · ${ps.model}` : ""}` })
    )));
  }
  return nodes;
}

function buildTable(columns, rows) {
  const thead = h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.cls || (c.num ? "num" : ""), text: c.label }))));
  const tbody = h("tbody", {}, rows.map((r) => h("tr", { class: r._rowClass || "" }, columns.map((c) => {
    if (c.render) return h("td", { class: c.cls || (c.num ? "num" : "") }, c.render(r));
    const val = r[c.key];
    return h("td", { class: c.cls || (c.num ? "num" : (c.mono ? "mono" : "")), text: val === undefined || val === null ? "-" : String(val) });
  }))));
  return h("div", { class: "table-wrap" }, h("table", {}, [thead, tbody]));
}

// =========================================================================
// Page 1: Agent 工作台 ("agents")
// =========================================================================
function renderAgentCard(toolStatus, spec, data, profilesForTool, presetsForTool) {
  const guardErrs = toolStatus.guardrail_errors || [];
  const hasIssue = (toolStatus.exists && !toolStatus.parseable) || guardErrs.length > 0;
  let badgeCls = "badge-info", badgeTxt = "未配置";
  if (toolStatus.exists) {
    if (!toolStatus.parseable) { badgeCls = "badge-danger"; badgeTxt = "解析失败"; }
    else if (guardErrs.length > 0) { badgeCls = "badge-danger"; badgeTxt = "护栏告警"; }
    else { badgeCls = "badge-ok"; badgeTxt = "就绪"; }
  }
  const activeProfile = profilesForTool.find((p) => p.is_active) || null;
  const keyText = activeProfile
    ? `${activeProfile.alias} · ${activeProfile.secret_masked}`
    : (toolStatus.secret_masked && toolStatus.secret_masked !== "未设置" ? `未归档 · ${toolStatus.secret_masked}` : "未配置密钥");

  const card = h("div", {
    class: `agent-card${hasIssue ? " has-issue" : ""}`,
    style: `--agent-color:${spec.color || "#6366f1"}`,
  }, [
    h("div", { class: "agent-accent" }),
    h("div", { class: "agent-head" }, [
      h("div", { class: "agent-identity" }, [
        h("span", { class: "agent-dot" }),
        h("span", { class: "agent-name", text: spec.display_name }),
        h("span", { class: "agent-fmt", text: spec.config_format }),
      ]),
      h("span", { class: `badge ${badgeCls}`, text: badgeTxt }),
    ]),
    h("div", { class: "agent-summary" }, [
      h("span", { class: "k", text: "提供方" }),
      h("span", { class: "v", title: toolStatus.provider || "-", text: toolStatus.provider || "-" }),
      h("span", { class: "k", text: "当前模型" }),
      h("span", { class: "v mono", title: toolStatus.primary_model || "-", text: toolStatus.primary_model || "-" }),
      h("span", { class: "k", text: "当前 Key" }),
      h("span", { class: "v", title: keyText, text: keyText }),
    ]),
  ]);
  if (toolStatus.error) card.appendChild(h("div", { class: "agent-err", text: toolStatus.error }));
  for (const ge of guardErrs) card.appendChild(h("div", { class: "agent-err", text: ge }));

  // In-card Model Switcher
  const modelSel = h("select", { class: "select sm", "aria-label": `${spec.display_name} 模型预设` });
  if (presetsForTool.length === 0) {
    modelSel.appendChild(h("option", { value: "", text: "暂无模型预设" }));
  } else {
    if (!toolStatus.matched_preset) modelSel.appendChild(h("option", { value: "", text: "选择预设以切换…" }));
    for (const grp of buildGroupedPresetOptions(presetsForTool)) modelSel.appendChild(grp);
    if (toolStatus.matched_preset) modelSel.value = toolStatus.matched_preset;
  }
  card.appendChild(h("div", { class: "agent-control" }, [
    h("div", { class: "agent-control-label", text: "模型快切" }),
    h("div", { class: "agent-control-row" }, [
      modelSel,
      h("button", {
        class: "btn sm primary", text: "切换", disabled: presetsForTool.length === 0,
        onclick: () => { if (modelSel.value) runCommand("use", { tool: spec.id, preset: modelSel.value }); },
      }),
    ]),
  ]));

  // In-card Key Switcher
  const usableKeys = profilesForTool.filter((p) => p.has_secret);
  if (usableKeys.length > 0) {
    const keySel = h("select", { class: "select sm", "aria-label": `${spec.display_name} Key 档案` }, usableKeys.map((p) =>
      h("option", { value: p.id, text: `${p.alias} · ${p.secret_masked}${p.is_active ? " (当前)" : ""}`, selected: p.is_active })
    ));
    card.appendChild(h("div", { class: "agent-control" }, [
      h("div", { class: "agent-control-label", text: `Key 快切（${usableKeys.length} 个可用）` }),
      h("div", { class: "agent-control-row" }, [
        keySel,
        h("button", {
          class: "btn sm", text: "切换",
          onclick: () => { if (keySel.value) runCommand("keys-use", { profile_id: keySel.value }); },
        }),
      ]),
    ]));
  } else {
    card.appendChild(h("div", { class: "agent-control" }, [
      h("div", { class: "agent-control-label", text: "Key 档案" }),
      h("div", { class: "agent-control-row" }, [
        h("span", { class: "small muted grow", text: "暂无 Key 档案" }),
        h("button", { class: "btn sm", text: "+ 新增 Key", onclick: () => navigateCommand("keys-add", { tool: spec.id }) }),
      ]),
    ]));
  }

  // Footer concise actions
  const backups = (data.backups && data.backups[spec.id]) || [];
  card.appendChild(h("div", { class: "agent-foot" }, [
    h("div", { class: "row", style: "gap:4px" }, [
      toolStatus.exists && toolStatus.parseable
        ? h("button", {
            class: "btn xs ghost", text: "以此同步",
            title: `以 ${spec.display_name} 当前提供方/模型/Key 为准，覆盖其他支持的 Agent`,
            onclick: () => {
              syncSourceTool = spec.id;
              const params = { source: spec.id };
              if (syncIncludeUnconfigured) params.include_unconfigured = true;
              runCommand("sync-from", params);
            },
          })
        : null,
      h("button", {
        class: "btn xs ghost", text: "默认账号",
        style: toolStatus.exists ? "" : "display:none",
        title: `重置 ${spec.display_name} 回官方默认登录账号`,
        onclick: () => runCommand("reset-official", { tool: spec.id }),
      }),
    ]),
    backups.length > 0
      ? h("button", {
          class: "btn xs ghost", text: `回滚 (${backups.length})`,
          title: `跳转到 ${spec.display_name} 备份回滚页`,
          onclick: () => navigateCommand("restore", { tool: spec.id }),
        })
      : h("span", { class: "small muted", text: "无备份" }),
  ]));
  return card;
}

function renderAgentsPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const tools = data.tools || [];
  const profiles = data.keys?.profiles || [];
  const presetsMap = data.catalog?.presets || {};

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "Agent 工作台" }),
      h("div", { class: "page-sub", text: `已配置 ${tools.filter((t) => t.exists).length} / ${tools.length} 个 Agent · 共 ${profiles.length} 个 Key 档案` }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm", text: "全部重置默认账号", onclick: () => runCommand("reset-official", { all: true }) }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));

  // Mirror sync strip
  const validSourceIds = agents.map((a) => a.id);
  if (!validSourceIds.includes(syncSourceTool)) syncSourceTool = validSourceIds[0] || "claude";
  const srcSelect = h("select", {
    class: "select sm", "aria-label": "选择基准 Agent",
    onchange: (e) => { syncSourceTool = e.target.value; },
  }, agents.map((a) => h("option", { value: a.id, text: a.display_name, selected: a.id === syncSourceTool })));
  const incChk = h("input", {
    type: "checkbox", checked: syncIncludeUnconfigured,
    onchange: (e) => { syncIncludeUnconfigured = Boolean(e.target.checked); },
  });
  wrap.appendChild(h("div", { class: "sync-strip" }, [
    h("div", { class: "row", style: "gap:8px" }, [
      h("span", { class: "sync-label", text: "基准配置同步" }),
      h("span", { class: "small muted", text: "以" }),
      srcSelect,
      h("span", { class: "small muted", text: "为准" }),
      h("button", {
        class: "btn sm primary", text: "同步到其他 Agent",
        onclick: () => {
          const params = { source: syncSourceTool };
          if (syncIncludeUnconfigured) params.include_unconfigured = true;
          runCommand("sync-from", params);
        },
      }),
      h("label", { class: "sync-check" }, [incChk, h("span", { text: "含未配置工具" })]),
    ]),
    h("span", { class: "small muted", text: "先预览差异，确认后备份写入" }),
  ]));

  // Alerts (only shown when present)
  const creds = data.creds || {};
  const credAlerts = creds.alerts || [];
  const guardAlerts = tools.flatMap((t) => (t.guardrail_errors || []).map((g) => `[${getAgentSpec(agents, t.tool).display_name}] ${g}`));
  const allAlerts = [...credAlerts, ...guardAlerts];
  if (allAlerts.length > 0) {
    const hasHard = (creds.expired || []).length > 0 || (creds.invalid || []).length > 0 || Boolean(creds.error) || guardAlerts.length > 0;
    wrap.appendChild(h("details", { class: `alert-banner${hasHard ? " is-danger" : ""}`, ontoggle: () => reportHeight() }, [
      h("summary", { text: `需关注告警（${allAlerts.length} 项）` }),
      h("ul", { class: "alert-list" }, allAlerts.map((msg) => h("li", { text: msg }))),
    ]));
  }

  const configured = [], unconfigured = [];
  for (const t of tools) {
    const pList = profiles.filter((p) => p.tool === t.tool);
    if (t.exists || pList.length > 0) configured.push({ t, pList });
    else unconfigured.push({ t, pList });
  }

  if (configured.length > 0) {
    wrap.appendChild(h("div", { class: "agents-grid" }, configured.map(({ t, pList }) =>
      renderAgentCard(t, getAgentSpec(agents, t.tool), data, pList, presetsMap[t.tool] || [])
    )));
  } else {
    wrap.appendChild(h("div", { class: "empty", text: "暂未检测到已配置的 Agent。可前往左侧「Key 档案」新增或自动发现 Key。" }));
  }

  if (unconfigured.length > 0) {
    wrap.appendChild(h("details", { class: "panel", ontoggle: () => reportHeight() }, [
      h("summary", { text: `未配置的 Agent（${unconfigured.length} 个：${unconfigured.map((x) => getAgentSpec(agents, x.t.tool).display_name).join("、")}）` }),
      h("div", { class: "panel-body" }, h("div", { class: "agents-grid" }, unconfigured.map(({ t, pList }) =>
        renderAgentCard(t, getAgentSpec(agents, t.tool), data, pList, presetsMap[t.tool] || [])
      ))),
    ]));
  }
  return wrap;
}

// =========================================================================
// Page 2: Key 档案 ("keys") — 经典列表 → 跳转 新增/编辑 表单
// =========================================================================
function renderKeysPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const profiles = data.keys?.profiles || [];

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "Key 档案" }),
      h("div", { class: "page-sub", text: `共 ${profiles.length} 个档案 · 已录入密钥 ${profiles.filter((p) => p.has_secret).length} 个 · 点击「新增」或行内「编辑」进入表单页` }),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm primary", text: "+ 新增 Key",
        onclick: () => navigateCommand("keys-add", keyToolFilter !== "all" ? { tool: keyToolFilter } : {}),
      }),
      h("button", { class: "btn sm", text: "自动发现导入", onclick: () => runCommand("keys-discover", {}) }),
      h("button", { class: "btn sm", text: "健康探测自动切", onclick: () => runCommand("keys-auto-switch", {}) }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));

  const listHost = h("div");
  const drawList = () => {
    while (listHost.firstChild) listHost.removeChild(listHost.firstChild);
    const q = keySearch.trim().toLowerCase();
    const filtered = profiles.filter((p) => {
      if (keyToolFilter !== "all" && p.tool !== keyToolFilter) return false;
      if (!q) return true;
      return `${p.alias} ${p.id} ${p.provider} ${p.provider_name} ${p.preset} ${p.notes || ""}`.toLowerCase().includes(q);
    });
    if (filtered.length === 0) {
      listHost.appendChild(h("div", {
        class: "empty",
        text: profiles.length === 0
          ? "暂无 Key 档案。点击右上角「+ 新增 Key」或「自动发现导入」创建。"
          : "没有符合当前筛选条件的 Key 档案。",
      }));
      reportHeight();
      return;
    }
    const rows = filtered.map((p) => {
      const spec = getAgentSpec(agents, p.tool);
      let statusCls = "";
      if (p.is_active && !p.enabled) statusCls = "badge-warn";
      else if (p.is_active) statusCls = "badge-ok";
      else if (!p.has_secret) statusCls = "badge-warn";
      else if (p.enabled) statusCls = "badge-info";
      return { ...p, _spec: spec, _statusCls: statusCls, _rowClass: p.is_active ? "is-active-row" : "" };
    });
    listHost.appendChild(buildTable([
      {
        key: "alias", label: "别名 / ID",
        render: (r) => h("div", { class: "primary-cell" }, [
          h("div", { class: "row", style: "gap:6px" }, [
            h("span", { class: "primary-title", text: r.alias || r.id }),
            h("span", { class: `badge ${r._statusCls}`, text: r.status_label || "" }),
          ]),
          h("span", { class: "primary-sub mono", text: r.id }),
        ]),
      },
      {
        key: "tool", label: "Agent",
        render: (r) => h("span", { class: "badge" }, [
          h("span", { class: "agent-dot", style: `width:7px;height:7px;background:${r._spec.color || "#6366f1"}` }),
          r._spec.short_name || r._spec.display_name,
        ]),
      },
      {
        key: "provider", label: "提供方 / 默认预设",
        render: (r) => h("div", { class: "primary-cell" }, [
          h("span", { text: r.provider_name || r.provider }),
          h("span", { class: "primary-sub mono", text: r.preset }),
        ]),
      },
      { key: "secret_masked", label: "密钥", mono: true },
      { key: "priority", label: "优先级", num: true },
      {
        key: "actions", label: "操作", cls: "actions",
        render: (r) => h("div", { class: "row-actions" }, [
          r.has_secret
            ? h("button", {
                class: `btn xs${r.is_active ? "" : " primary"}`,
                text: r.is_active ? "重应用" : "切换",
                onclick: () => runCommand("keys-use", { profile_id: r.id }),
              })
            : null,
          h("button", {
            class: "btn xs", text: "编辑",
            onclick: () => navigateCommand("keys-update", {
              id: r.id, alias: r.alias, preset: r.preset, priority: r.priority, notes: r.notes || "",
            }),
          }),
          h("button", {
            class: "btn xs ghost", text: r.enabled ? "停用" : "启用",
            onclick: () => runCommand("keys-update", r.enabled ? { id: r.id, disable: true } : { id: r.id, enable: true }),
          }),
          h("button", {
            class: "btn xs danger-ghost", text: "删除",
            onclick: () => runCommand("keys-delete", { id: r.id }),
          }),
        ]),
      },
    ], rows));
    reportHeight();
  };

  if (profiles.length > 0) {
    const filterTabs = [
      { id: "all", label: `全部 (${profiles.length})` },
      ...agents.map((a) => ({
        id: a.id,
        label: `${a.short_name || a.display_name} (${profiles.filter((p) => p.tool === a.id).length})`,
      })).filter((t) => profiles.some((p) => p.tool === t.id) || t.id === keyToolFilter),
    ];
    wrap.appendChild(h("div", { class: "row-between" }, [
      h("div", { class: "seg" }, filterTabs.map((tab) => h("button", {
        class: `seg-btn${keyToolFilter === tab.id ? " active" : ""}`,
        text: tab.label,
        onclick: () => { keyToolFilter = tab.id; draw(); },
      }))),
      h("input", {
        class: "input sm", type: "search", value: keySearch,
        placeholder: "搜索别名 / 提供方 / 预设…", style: "width:220px",
        oninput: (e) => { keySearch = e.target.value; drawList(); },
      }),
    ]));
  }
  drawList();
  wrap.appendChild(listHost);

  const creds = data.creds || {};
  const credItems = Array.isArray(creds.items) ? creds.items : [];
  const credSection = h("div", { class: "card", style: "display:flex;flex-direction:column;gap:10px" }, [
    h("div", { class: "row-between" }, [
      h("div", {}, [
        h("h3", { class: "section-title", text: "凭据到期登记（ADO PAT / ClientSecret / 证书）" }),
        h("div", { class: "small muted", text: "仅保存到期元数据与续期指引，不保存任何明文凭据；过期/即将到期将在工作台与 doctor 告警。" }),
      ]),
      h("button", {
        class: "btn sm",
        text: "+ 登记凭据",
        onclick: () => navigateCommand("creds-health-add", {}),
      }),
    ]),
  ]);
  if (credItems.length > 0) {
    credSection.appendChild(buildTable([
      {
        key: "label", label: "名称 / ID",
        render: (r) => h("div", { class: "primary-cell" }, [
          h("span", { class: "primary-title", text: r.label || r.id }),
          h("span", { class: "primary-sub mono", text: r.id }),
        ]),
      },
      { key: "kind_label", label: "类型" },
      { key: "customer", label: "客户/项目" },
      { key: "expires_on", label: "到期日", mono: true },
      {
        key: "status", label: "状态",
        render: (r) => {
          const st = String(r.status || "");
          const cls = (st === "expired" || st === "invalid") ? "badge-danger" : (st === "expiring" ? "badge-warn" : "badge-ok");
          return h("span", { class: `badge ${cls}`, text: r.message || st });
        },
      },
      { key: "renew_hint", label: "续期指引", cls: "wrap-cell small muted" },
      {
        key: "actions", label: "操作", cls: "actions",
        render: (r) => h("div", { class: "row-actions" }, [
          h("button", {
            class: "btn xs",
            text: "更新",
            onclick: () => navigateCommand("creds-health-update", {
              id: r.id,
              expires: r.expires_on || "",
              label: r.label || "",
              customer: r.customer || "",
              hint: r.renew_hint || "",
              git_check: r.git_check_url || "",
            }),
          }),
          h("button", {
            class: "btn xs danger-ghost",
            text: "移除",
            onclick: () => runCommand("creds-health-remove", { id: r.id }),
          }),
        ]),
      },
    ], credItems));
  } else {
    credSection.appendChild(h("div", {
      class: "empty",
      text: "尚未登记到期凭据。点击右上角「+ 登记凭据」追踪 ADO PAT、Dataverse ClientSecret 或 .pfx 证书有效期。",
    }));
  }
  wrap.appendChild(credSection);
  return wrap;
}

// =========================================================================
// Page 3: 模型管理 ("models") — 经典列表 → 跳转 添加/移除/同步
// =========================================================================
function renderModelsPage(data, agents) {
  const wrap = h("div", { class: "page" });
  const presetsMap = data.catalog?.presets || {};
  const tools = data.tools || [];
  if (!agents.some((a) => a.id === modelToolFilter)) modelToolFilter = agents[0]?.id || "claude";

  const activeToolStatus = tools.find((t) => t.tool === modelToolFilter) || {};
  const currentList = presetsMap[modelToolFilter] || [];

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "模型管理" }),
      h("div", { class: "page-sub", text: `${getAgentSpec(agents, modelToolFilter).display_name} 共 ${currentList.length} 个模型预设 · 当前使用：${activeToolStatus.primary_model || "-"}` }),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm primary", text: "+ 添加模型",
        onclick: () => navigateCommand("models-add", { tool: modelToolFilter }),
      }),
      h("button", {
        class: "btn sm", text: "自动同步模型",
        onclick: () => runCommand("models-sync", { tool: modelToolFilter }),
      }),
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => runCommand(currentCommand, {}) }),
    ]),
  ]));

  const listHost = h("div");
  const drawList = () => {
    while (listHost.firstChild) listHost.removeChild(listHost.firstChild);
    const q = modelSearch.trim().toLowerCase();
    const filtered = currentList.filter((ps) => {
      if (!q) return true;
      return `${ps.name} ${ps.model} ${ps.provider} ${ps.provider_name} ${ps.description || ""}`.toLowerCase().includes(q);
    });
    if (filtered.length === 0) {
      listHost.appendChild(h("div", { class: "empty", text: "当前筛选下暂无模型预设。点击「+ 添加模型」或「自动同步模型」。" }));
      reportHeight();
      return;
    }
    const rows = filtered.map((ps) => {
      const isActive = activeToolStatus.matched_preset === ps.name;
      return { ...ps, _isActive: isActive, _rowClass: isActive ? "is-active-row" : "" };
    });
    listHost.appendChild(buildTable([
      {
        key: "name", label: "预设名",
        render: (r) => h("div", { class: "row", style: "gap:6px" }, [
          h("span", { class: "primary-title mono", text: r.name }),
          r._isActive ? h("span", { class: "badge badge-ok", text: "当前" }) : null,
          r.is_1m ? h("span", { class: "badge badge-info", text: "1M" }) : null,
          r.is_builtin
            ? h("span", { class: "badge", text: "内置" })
            : h("span", { class: "badge badge-warn", text: "自定义" }),
        ]),
      },
      { key: "provider_name", label: "提供方" },
      { key: "model", label: "模型 ID", mono: true },
      { key: "description", label: "说明", cls: "wrap-cell small muted" },
      {
        key: "actions", label: "操作", cls: "actions",
        render: (r) => h("div", { class: "row-actions" }, [
          h("button", {
            class: `btn xs${r._isActive ? "" : " primary"}`,
            text: r._isActive ? "重新应用" : "切换使用",
            onclick: () => runCommand("use", { tool: modelToolFilter, preset: r.name }),
          }),
          !r.is_builtin
            ? h("button", {
                class: "btn xs danger-ghost", text: "移除",
                onclick: () => runCommand("models-remove", { tool: modelToolFilter, name: r.name }),
              })
            : null,
        ]),
      },
    ], rows));
    reportHeight();
  };

  wrap.appendChild(h("div", { class: "row-between" }, [
    h("div", { class: "seg" }, agents.map((a) => h("button", {
      class: `seg-btn${modelToolFilter === a.id ? " active" : ""}`,
      text: `${a.short_name || a.display_name} (${(presetsMap[a.id] || []).length})`,
      onclick: () => { modelToolFilter = a.id; draw(); },
    }))),
    h("input", {
      class: "input sm", type: "search", value: modelSearch,
      placeholder: "搜索预设 / 模型 ID / 提供方…", style: "width:220px",
      oninput: (e) => { modelSearch = e.target.value; drawList(); },
    }),
  ]));
  drawList();
  wrap.appendChild(listHost);
  return wrap;
}

// =========================================================================
// Page 4: 用量与报表 ("usage")
// =========================================================================
function niceMax(maxVal, tickCount) {
  if (!(maxVal > 0)) return { max: 4, step: 1 };
  const rawStep = maxVal / tickCount;
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const norm = rawStep / mag;
  const stepNorm = norm <= 1 ? 1 : (norm <= 2 ? 2 : (norm <= 2.5 ? 2.5 : (norm <= 5 ? 5 : 10)));
  const step = stepNorm * mag;
  return { max: Math.ceil(maxVal / step) * step, step };
}

function renderDailyChart(container, days, todayDate) {
  const W = 860, H = 256, padL = 56, padR = 16, padT = 22, padB = 34;
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const n = Math.max(1, days.length);
  const maxVal = Math.max(0, ...days.map((d) => Number(d.total_tokens || 0)));
  const avgVal = days.length > 0 ? days.reduce((a, d) => a + Number(d.total_tokens || 0), 0) / days.length : 0;
  const { max: niceTop, step } = niceMax(maxVal, 4);
  const tickCount = Math.round(niceTop / step);

  if (chartMode === "stacked") {
    container.appendChild(h("div", { class: "legend" }, [
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-input)" }), "输入(非缓存)"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-cache-read)" }), "缓存读"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-cache-write)" }), "缓存写"]),
      h("span", { class: "legend-item" }, [h("span", { class: "legend-swatch", style: "background:var(--viz-output)" }), "输出"]),
    ]));
  }

  const svgNS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs) => {
    const node = document.createElementNS(svgNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, String(v));
    return node;
  };
  const svg = s("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `近 ${n} 天每日 Token 消耗` });

  for (let i = 0; i <= tickCount; i++) {
    const val = step * i;
    const y = padT + plotH - (val / niceTop) * plotH;
    svg.appendChild(s("line", { x1: padL, x2: padL + plotW, y1: y, y2: y, class: "grid" }));
    const label = s("text", { x: padL - 8, y: y + 4, "text-anchor": "end" });
    label.textContent = fmtCompact(val);
    svg.appendChild(label);
  }
  if (days.length > 1 && avgVal > 0 && niceTop > 0) {
    const avgY = padT + plotH - (avgVal / niceTop) * plotH;
    svg.appendChild(s("line", { x1: padL, x2: padL + plotW, y1: avgY, y2: avgY, class: "avg-line" }));
    const avgTxt = s("text", { x: padL + plotW - 2, y: Math.max(padT + 10, avgY - 4), "text-anchor": "end", class: "avg-lbl" });
    avgTxt.textContent = `日均 ${fmtCompact(avgVal)}`;
    svg.appendChild(avgTxt);
  }

  const slotW = plotW / n;
  const barW = Math.max(2, Math.min(26, slotW - Math.max(2, slotW * 0.24)));
  const labelEvery = Math.max(1, Math.ceil(n / 8));
  const maxIndex = days.reduce((best, d, i) => (Number(d.total_tokens || 0) > Number(days[best]?.total_tokens || 0) ? i : best), 0);

  const wrapper = h("div", { class: "chart-wrap" });
  const tooltip = h("div", { class: "viz-tooltip", style: "display:none" });
  wrapper.appendChild(svg);
  wrapper.appendChild(tooltip);

  const barGroups = [];
  days.forEach((d, i) => {
    const val = Number(d.total_tokens || 0);
    const slotX = padL + slotW * i;
    const barH = niceTop > 0 ? (val / niceTop) * plotH : 0;
    const x = slotX + (slotW - barW) / 2;
    const y = padT + plotH - barH;
    const groupEls = [];
    if (val > 0) {
      if (chartMode === "stacked") {
        const segs = [
          { v: Number(d.input_tokens || 0), cls: "bar-input" },
          { v: Number(d.cache_read_tokens || 0), cls: "bar-cache-read" },
          { v: Number(d.cache_write_tokens || 0), cls: "bar-cache-write" },
          { v: Number(d.output_tokens || 0), cls: "bar-output" },
        ].filter((seg) => seg.v > 0);
        let cursorY = padT + plotH;
        segs.forEach((seg, si) => {
          const sh = (seg.v / niceTop) * plotH;
          const sy = cursorY - sh;
          cursorY = sy;
          const isTop = si === segs.length - 1;
          const node = (isTop && sh > 2)
            ? s("path", { d: `M ${x} ${sy + sh} L ${x} ${sy + Math.min(4, barW / 2, sh)} Q ${x} ${sy} ${x + Math.min(4, barW / 2, sh)} ${sy} L ${x + barW - Math.min(4, barW / 2, sh)} ${sy} Q ${x + barW} ${sy} ${x + barW} ${sy + Math.min(4, barW / 2, sh)} L ${x + barW} ${sy + sh} Z`, class: `bar ${seg.cls}` })
            : s("rect", { x, y: sy, width: barW, height: Math.max(0.5, sh), class: `bar ${seg.cls}` });
          svg.appendChild(node);
          groupEls.push(node);
        });
      } else {
        const r = Math.min(4, barW / 2, barH);
        const bar = s("path", { d: `M ${x} ${y + barH} L ${x} ${y + r} Q ${x} ${y} ${x + r} ${y} L ${x + barW - r} ${y} Q ${x + barW} ${y} ${x + barW} ${y + r} L ${x + barW} ${y + barH} Z`, class: "bar bar-total" });
        svg.appendChild(bar);
        groupEls.push(bar);
      }
    }
    barGroups[i] = groupEls;
    if (i === maxIndex && val > 0) {
      const lbl = s("text", { x: x + barW / 2, y: Math.max(12, y - 5), "text-anchor": "middle", class: "lbl" });
      lbl.textContent = fmtCompact(val);
      svg.appendChild(lbl);
    }
    if (i % labelEvery === 0 || i === n - 1) {
      const xl = s("text", { x: slotX + slotW / 2, y: padT + plotH + 16, "text-anchor": "middle" });
      xl.textContent = String(d.date || "").slice(5);
      svg.appendChild(xl);
    }
    if (todayDate && d.date === todayDate) {
      svg.appendChild(s("circle", { cx: slotX + slotW / 2, cy: padT + plotH + 25, r: 2.5, class: "today-dot" }));
    }
    const hit = s("rect", { x: slotX, y: padT, width: slotW, height: plotH, class: "hit", tabindex: "0" });
    const show = (clientX) => {
      for (const el of barGroups[i] || []) el.classList.add("is-hover");
      while (tooltip.firstChild) tooltip.removeChild(tooltip.firstChild);
      tooltip.appendChild(h("div", { class: "t-title", text: `${d.date}${todayDate && d.date === todayDate ? " · 今日" : ""}` }));
      for (const [k, v] of [
        ["总 Token", fmtInt(d.total_tokens)], ["事件数", fmtInt(d.events)],
        ["输入(非缓存)", fmtInt(d.input_tokens)], ["缓存读", fmtInt(d.cache_read_tokens)],
        ["缓存写", fmtInt(d.cache_write_tokens)], ["输出", fmtInt(d.output_tokens)],
        ["命中率", fmtPct(d.cache_hit_rate)], ["估算成本", d.cost_label || "未配置价格"],
      ]) tooltip.appendChild(h("div", { class: "t-row" }, [h("span", { class: "t-k", text: k }), h("span", { text: v })]));
      tooltip.style.display = "block";
      const wrapRect = wrapper.getBoundingClientRect();
      const svgRect = svg.getBoundingClientRect();
      const scale = svgRect.width / W;
      const tipW = tooltip.offsetWidth || 200, tipH = tooltip.offsetHeight || 150;
      const anchorX = typeof clientX === "number" ? (clientX - wrapRect.left) : (slotX + slotW / 2) * scale;
      const left = Math.max(4, Math.min(wrapRect.width - tipW - 4, anchorX + 14 + tipW + 4 > wrapRect.width ? anchorX - tipW - 14 : anchorX + 14));
      const barTopPx = svgRect.top - wrapRect.top + y * scale;
      const top = barTopPx - tipH - 8 < 4 ? Math.min(Math.max(4, svgRect.height - tipH - 4), barTopPx + 10) : barTopPx - tipH - 8;
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${Math.max(4, top)}px`;
    };
    const hide = () => {
      for (const el of barGroups[i] || []) el.classList.remove("is-hover");
      tooltip.style.display = "none";
    };
    hit.addEventListener("pointerenter", (e) => show(e.clientX));
    hit.addEventListener("pointermove", (e) => show(e.clientX));
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("focus", () => show(undefined));
    hit.addEventListener("blur", hide);
    svg.appendChild(hit);
  });
  container.appendChild(wrapper);
}

function renderUsagePage(data, agents) {
  const wrap = h("div", { class: "page" });
  const usage = data.usage || {};
  const days = usage.days || [];
  const today = usage.today || {};
  const totals = usage.range_totals || {};
  const profiles = data.keys?.profiles || [];

  wrap.appendChild(h("div", { class: "page-head" }, [
    h("div", {}, [
      h("h2", { class: "page-title", text: "用量与报表" }),
      h("div", { class: "page-sub", text: `区间 ${data.date_from} ~ ${data.date_to} · 仅统计本地 Token 计数（含 Claude / Codex / Kimi）` }),
    ]),
    h("div", { class: "row" }, [
      h("div", { class: "seg" }, [7, 14, 30, 90].map((d) => h("button", {
        class: `seg-btn${currentRange === d ? " active" : ""}`, text: `近 ${d} 天`,
        onclick: () => {
          if (currentRange === d) return;
          currentRange = d;
          runCommand("usage-view", { days: d });
        },
      }))),
      h("button", {
        class: "btn sm primary", text: "生成 HTML 报表",
        onclick: () => runCommand("report", { date_from: data.date_from, date_to: data.date_to }),
      }),
      h("button", {
        class: "btn sm", text: "导出 CSV",
        onclick: () => runCommand("export-usage", { by: "detail", date_from: data.date_from, date_to: data.date_to }),
      }),
      h("button", {
        class: "btn sm ghost", text: "配置单价",
        onclick: () => navigateCommand("price-set", {}),
      }),
    ]),
  ]));

  const rangeTotal = Number(totals.total_tokens || 0);
  const dailyAvg = days.length > 0 ? rangeTotal / days.length : 0;
  const todayTokens = Number(today.total_tokens || 0);
  let deltaBadge = null;
  if (dailyAvg > 0) {
    const pct = ((todayTokens - dailyAvg) / dailyAvg) * 100;
    deltaBadge = h("span", { class: `badge ${pct > 30 ? "badge-warn" : "badge-info"}`, text: `较日均 ${pct >= 0 ? "+" : ""}${pct.toFixed(0)}%` });
  }
  wrap.appendChild(h("div", { class: "grid-kpi" }, [
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label" }, [h("span", { text: "今日 Token" }), deltaBadge]),
      h("div", { class: "kpi-value", text: fmtInt(todayTokens) }),
      h("div", { class: "kpi-sub", text: `事件 ${fmtInt(today.events)} · 成本 ${today.cost_label || "未配置价格"}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: `近 ${days.length} 天总 Token` }),
      h("div", { class: "kpi-value", text: fmtInt(rangeTotal) }),
      h("div", { class: "kpi-sub", text: `日均 ${fmtCompact(dailyAvg)} · 成本 ${totals.cost_label || "未配置价格"}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: "缓存命中率" }),
      h("div", { class: "kpi-value", text: fmtPct(totals.cache_hit_rate) }),
      h("div", { class: "kpi-sub", text: `读 ${fmtCompact(totals.cache_read_tokens)} · 写 ${fmtCompact(totals.cache_write_tokens)}` }),
    ]),
    h("div", { class: "card kpi-card" }, [
      h("div", { class: "kpi-label", text: "已配置 Agent / Key" }),
      h("div", { class: "kpi-value", text: `${(data.tools || []).filter((t) => t.exists).length} / ${profiles.length}` }),
      h("div", { class: "kpi-sub", text: `启用 Key ${profiles.filter((p) => p.enabled && p.has_secret).length} 个` }),
    ]),
  ]));

  const chartCard = h("div", { class: "card" }, [
    h("div", { class: "section-head" }, [
      h("h3", { class: "section-title", text: "每日 Token 消耗趋势" }),
      h("div", { class: "seg" }, [
        h("button", { class: `seg-btn${chartMode === "total" ? " active" : ""}`, text: "总 Token", onclick: () => { chartMode = "total"; draw(); } }),
        h("button", { class: `seg-btn${chartMode === "stacked" ? " active" : ""}`, text: "结构拆分", onclick: () => { chartMode = "stacked"; draw(); } }),
      ]),
    ]),
  ]);
  if (days.length > 0) renderDailyChart(chartCard, days, data.today);
  else chartCard.appendChild(h("div", { class: "empty", text: "当前区间暂无用量记录。" }));

  chartCard.appendChild(h("details", { class: "panel", style: "margin-top:12px", ontoggle: () => reportHeight() }, [
    h("summary", { text: `逐日明细表（${days.length} 天）` }),
    h("div", { class: "panel-body", style: "padding:10px" }, buildTable([
      { key: "date", label: "日期", mono: true }, { key: "events", label: "事件", num: true },
      { key: "input_tokens", label: "输入", num: true }, { key: "cache_read_tokens", label: "缓存读", num: true },
      { key: "cache_write_tokens", label: "缓存写", num: true }, { key: "output_tokens", label: "输出", num: true },
      { key: "total_tokens", label: "总 Token", num: true }, { key: "cache_hit_rate", label: "命中率", num: true },
      { key: "cost_label", label: "估算成本", num: true },
    ], [...days].reverse().map((d) => ({
      ...d,
      events: fmtInt(d.events), input_tokens: fmtInt(d.input_tokens),
      cache_read_tokens: fmtInt(d.cache_read_tokens), cache_write_tokens: fmtInt(d.cache_write_tokens),
      output_tokens: fmtInt(d.output_tokens), total_tokens: fmtInt(d.total_tokens),
      cache_hit_rate: fmtPct(d.cache_hit_rate),
    })))),
  ]));
  wrap.appendChild(chartCard);

  const dimMeta = {
    tool: { label: "按 Agent 工具", firstCol: "Agent 工具", rows: usage.by_tool || [] },
    model: { label: "按模型", firstCol: "模型", rows: usage.by_model || [] },
    project: { label: "按项目", firstCol: "项目", rows: usage.by_project || [] },
  };
  const activeDim = dimMeta[breakdownDim] || dimMeta.tool;
  const breakRows = activeDim.rows.map((r) => {
    const rawTot = Number(r.total_tokens || 0);
    return {
      ...r,
      key: breakdownDim === "tool" ? getAgentSpec(agents, r.key).display_name : r.key,
      events: fmtInt(r.events), input_tokens: fmtInt(r.input_tokens),
      cache_read_tokens: fmtInt(r.cache_read_tokens), cache_write_tokens: fmtInt(r.cache_write_tokens),
      output_tokens: fmtInt(r.output_tokens), total_tokens: fmtInt(rawTot),
      _pct: rangeTotal > 0 ? (rawTot / rangeTotal) * 100 : 0,
    };
  });
  wrap.appendChild(h("div", { class: "card" }, [
    h("div", { class: "section-head" }, [
      h("h3", { class: "section-title", text: "用量构成分析" }),
      h("div", { class: "seg" }, Object.entries(dimMeta).map(([id, m]) => h("button", {
        class: `seg-btn${breakdownDim === id ? " active" : ""}`, text: m.label,
        onclick: () => { breakdownDim = id; draw(); },
      }))),
    ]),
    breakRows.length > 0
      ? buildTable([
          { key: "key", label: activeDim.firstCol }, { key: "events", label: "事件", num: true },
          { key: "input_tokens", label: "输入", num: true }, { key: "cache_read_tokens", label: "缓存读", num: true },
          { key: "cache_write_tokens", label: "缓存写", num: true }, { key: "output_tokens", label: "输出", num: true },
          { key: "total_tokens", label: "总 Token", num: true },
          {
            key: "share", label: "占比", num: true,
            render: (r) => h("div", { class: "share-cell" }, [
              h("div", { class: "share-track" }, h("div", { class: "share-fill", style: `width:${Math.min(100, Math.max(0, r._pct)).toFixed(1)}%` })),
              h("span", { text: `${r._pct.toFixed(1)}%` }),
            ]),
          },
          { key: "cost_label", label: "估算成本", num: true },
        ], breakRows)
      : h("div", { class: "empty", text: "当前维度暂无用量记录。" }),
    (usage.unpriced_models || []).length > 0
      ? h("div", { class: "small muted", style: "margin-top:8px", text: `未配置单价的模型：${usage.unpriced_models.join("、")}` })
      : null,
  ]));
  return wrap;
}

// =========================================================================
// Main Dispatcher (single focused page per sidebar entry)
// =========================================================================
function draw() {
  if (!currentData) return;
  const agents = getAgentSpecs(currentData);
  while (root.firstChild) root.removeChild(root.firstChild);

  if (currentView === "keys") root.appendChild(renderKeysPage(currentData, agents));
  else if (currentView === "models") root.appendChild(renderModelsPage(currentData, agents));
  else if (currentView === "usage") root.appendChild(renderUsagePage(currentData, agents));
  else root.appendChild(renderAgentsPage(currentData, agents));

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
  if (msg.view) currentView = String(msg.view);
  if (msg.command) currentCommand = String(msg.command);
  currentData = msg.data || null;
  if (currentData) {
    const count = (currentData.usage?.days || []).length;
    currentRange = Number(currentData.days) > 0 ? Number(currentData.days) : (count || currentRange);
  }
  draw();
});

window.addEventListener("resize", reportHeight);
