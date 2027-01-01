// AI CLI 控制台 · 知识库视图（沙箱 iframe）：
// 通过 `parent.postMessage({ type: "run", command, params }, "*")` 与 WadeCliHub 交互：
//   archive-view   — 三态会话列表（已存 ✓ / 推荐存 ★ / 未存）+ 知识库报表
//   archive-save   — 单条 / 勾选批量 / 存全部推荐
//   archive-report — 刷新周报 Markdown 存档（_ai/02-知识库/_周报/YYYY-WW.md）
//   chat-index     — 增量更新会话索引（chat.db）
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  :root {
    --kb-claude: #d97706;
    --kb-codex: #059669;
    --kb-kimi: #7c3aed;
    --kb-rec-bg: rgba(59, 130, 246, 0.08);
  }
  * { box-sizing: border-box; }
  body { font-family: var(--font-sans); font-size: 13px; line-height: 1.5; color: var(--text-primary); }
  .page { display: flex; flex-direction: column; gap: 14px; }
  .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .mono { font-family: var(--font-mono); font-size: 12px; }
  .muted { color: var(--text-muted); }
  .small { font-size: 11.5px; }

  .page-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; flex-wrap: wrap;
    padding-bottom: 12px; border-bottom: 1px solid var(--border-subtle);
  }
  .page-title { font-size: 16px; font-weight: 700; margin: 0; letter-spacing: -0.01em; }
  .page-sub { font-size: 12px; color: var(--text-muted); margin-top: 2px; word-break: break-all; }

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

  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-claude { color: var(--kb-claude); border-color: rgba(217, 119, 6, 0.35); background: rgba(217, 119, 6, 0.1); }
  .badge-codex { color: var(--kb-codex); border-color: rgba(5, 150, 105, 0.35); background: rgba(5, 150, 105, 0.1); }
  .badge-kimi { color: var(--kb-kimi); border-color: rgba(124, 58, 237, 0.35); background: rgba(124, 58, 237, 0.1); }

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

  .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }

  .session-list { display: flex; flex-direction: column; gap: 8px; }
  .session-item {
    display: flex; align-items: flex-start; gap: 10px;
    border: 1px solid var(--border-subtle); border-radius: var(--radius-md);
    background: var(--bg-surface); padding: 11px 13px;
    transition: border-color 120ms ease, background 120ms ease;
  }
  .session-item:hover { border-color: var(--accent); }
  .session-item.is-rec { background: var(--kb-rec-bg); border-color: var(--info-border); }
  .session-item input[type="checkbox"] { margin-top: 3px; width: 15px; height: 15px; cursor: pointer; }
  .session-main { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
  .session-title { font-size: 13px; font-weight: 600; color: var(--text-primary); word-break: break-word; }
  .session-meta { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; font-size: 11.5px; color: var(--text-muted); }
  .session-reasons { font-size: 11.5px; color: var(--info); }
  .session-note { font-size: 11.5px; color: var(--text-muted); word-break: break-all; }

  .empty {
    padding: 22px 16px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md);
    color: var(--text-muted); font-size: 12.5px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }

  .report-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 12px; }
  .metric-card { display: flex; flex-direction: column; gap: 6px; }
  .metric-label { font-size: 12px; color: var(--text-muted); font-weight: 600; }
  .metric-value { font-size: 30px; font-weight: 800; line-height: 1.1; font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }
  .metric-sub { font-size: 11.5px; color: var(--text-muted); }
  .recent-list { display: flex; flex-direction: column; gap: 6px; max-height: 220px; overflow: auto; }
  .recent-row { display: flex; flex-direction: column; gap: 2px; padding-bottom: 6px; border-bottom: 1px solid var(--border-subtle); }
  .recent-row:last-child { border-bottom: none; padding-bottom: 0; }
  .recent-title { font-size: 12.5px; font-weight: 600; word-break: break-word; }
  .share-bar { display: flex; width: 100%; height: 12px; border-radius: 999px; overflow: hidden; background: var(--bg-subtle); border: 1px solid var(--border-subtle); }
  .share-seg { height: 100%; min-width: 2px; }
  .share-legend { display: flex; flex-wrap: wrap; gap: 6px 14px; margin-top: 8px; font-size: 12px; }
  .share-dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 5px; vertical-align: -1px; }
`;
document.head.appendChild(styleEl);

let currentData = null;
let currentCommand = "archive-view";
let formState = { status: "all", limit: 100, tab: "sessions" };
let selected = new Set();

const SHARE_COLORS = ["var(--accent)", "var(--info)", "var(--warn)", "var(--ok)", "var(--kb-kimi)"];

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

function toolLabel(tool) {
  if (tool === "claude") return "Claude";
  if (tool === "codex") return "Codex";
  if (tool === "kimi") return "Kimi";
  return tool || "-";
}

function toolBadgeClass(tool) {
  if (tool === "claude" || tool === "codex" || tool === "kimi") return `badge badge-${tool}`;
  return "badge";
}

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function triggerView(overrides) {
  const merged = { ...formState, ...(overrides || {}) };
  const out = {};
  for (const [k, v] of Object.entries(merged)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    out[k] = v;
  }
  runCommand(currentCommand, out);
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
  const stats = data.stats || {};
  return h("div", { class: "page-head" }, [
    h("div", {}, [
      h("div", { class: "row", style: "gap:8px" }, [
        h("h2", { class: "page-title", text: "知识库 · 归档与报表" }),
        h("span", { class: "badge badge-info", text: "AI 收件箱 · 台账去重" }),
      ]),
      h("div", { class: "page-sub", text: `知识库目录：${data.vault || "-"} · 台账：${data.ledger_path || "-"}` }),
    ]),
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm",
        text: "增量更新会话索引",
        onclick: () => runCommand("chat-index", {}),
      }),
      h("button", {
        class: "btn sm primary",
        text: "刷新周报存档",
        onclick: () => runCommand("archive-report", {}),
      }),
    ]),
  ]);
}

function renderStatsStrip(data) {
  const st = data.stats || {};
  const items = [
    h("span", {}, ["收录会话 ", h("strong", { text: String(st.total || 0) })]),
    h("span", {}, ["已存 ✓ ", h("strong", { text: String(st.archived || 0) })]),
    h("span", {}, ["推荐存 ★ ", h("strong", { text: String(st.recommended || 0) })]),
    h("span", {}, ["未存 ", h("strong", { text: String(st.unsaved || 0) })]),
    h("span", {}, ["收件箱待整理 ", h("strong", { text: String(st.inbox_untriaged || 0) })]),
    h("span", {}, ["本周捕获 ", h("strong", { text: String(st.this_week || 0) })]),
  ];
  return h("div", { class: "stats-strip" }, [
    h("div", { class: "row", style: "gap:14px" }, items),
    h("div", { class: "row", style: "gap:8px" }, [
      h("span", { class: "small muted", text: "台账去重：同一会话只存一次，已存自动跳过" }),
    ]),
  ]);
}

function renderTabs() {
  const tabs = [
    { id: "sessions", label: "会话归档" },
    { id: "report", label: "知识库报表" },
  ];
  return h("div", { class: "seg" }, tabs.map((t) => h("button", {
    class: `seg-btn${formState.tab === t.id ? " active" : ""}`,
    text: t.label,
    onclick: () => {
      formState.tab = t.id;
      triggerView({ tab: t.id });
    },
  })));
}

function stateBadge(s) {
  if (s.state === "archived") return h("span", { class: "badge badge-ok", text: "✓ 已存" });
  if (s.state === "recommended") return h("span", { class: "badge badge-info", text: "★ 推荐存" });
  if (s.evaluated) return h("span", { class: "badge", text: "已评估" });
  return h("span", { class: "badge", text: "未存" });
}

function renderSessionItem(s) {
  const checkbox = s.archived
    ? h("span", { class: "muted", text: "✓" })
    : h("input", {
        type: "checkbox",
        checked: selected.has(s.session_id),
        title: "勾选后可批量归档",
        onchange: (e) => {
          if (e.target.checked) selected.add(s.session_id);
          else selected.delete(s.session_id);
          draw();
        },
      });
  const reasons = s.state === "recommended" && Array.isArray(s.reasons) && s.reasons.length
    ? h("div", { class: "session-reasons", text: `推荐理由：${s.reasons.join("；")}` })
    : null;
  const archivedNote = s.archived
    ? h("div", { class: "session-note", text: `已存于 ${s.archived_at || "-"} · ${s.note_path || s.note_file || "-"}` })
    : (s.evaluated ? h("div", { class: "session-note", text: "已评估为不推荐（未达阈值，未落盘）；仍可手动归档" }) : null);
  const saveBtn = s.archived
    ? null
    : h("button", {
        class: `btn xs${s.state === "recommended" ? " primary" : ""}`,
        text: "存这一条",
        onclick: () => runCommand("archive-save", { id: s.session_id }),
      });
  return h("div", { class: `session-item${s.state === "recommended" ? " is-rec" : ""}` }, [
    checkbox,
    h("div", { class: "session-main" }, [
      h("div", { class: "session-meta" }, [
        stateBadge(s),
        h("span", { class: toolBadgeClass(s.tool), text: toolLabel(s.tool) }),
        h("span", { class: "badge", text: s.project || "其他" }),
        h("span", { class: "badge", text: `${s.turn_count || 0} 轮` }),
        h("span", { class: "badge", text: `分值 ${s.score || 0}` }),
        h("span", { text: s.updated_at || "-" }),
        h("span", { class: "mono", text: String(s.session_id || "").slice(0, 12) }),
      ]),
      h("div", { class: "session-title", text: s.title || "（无标题）" }),
      reasons,
      archivedNote,
    ]),
    saveBtn,
  ]);
}

function renderSessionsTab(data) {
  if (!data.indexed) {
    return h("div", { class: "empty" }, [
      h("div", { style: "font-size:14px;font-weight:700;color:var(--text-primary)", text: "尚未建立本地会话索引（chat.db）" }),
      h("div", { text: "点击下方按钮按需扫描 Claude Code / Codex / Kimi Code 本地会话日志并建立索引，随后即可三态归档。" }),
      h("button", {
        class: "btn primary",
        text: "立即建立会话索引",
        onclick: () => runCommand("chat-index", {}),
      }),
    ]);
  }
  const sessions = Array.isArray(data.sessions) ? data.sessions : [];
  const st = data.stats || {};
  selected = new Set(Array.from(selected).filter((sid) => sessions.some((s) => s.session_id === sid && !s.archived)));

  const filters = [
    { id: "all", label: "全部" },
    { id: "recommended", label: `★ 推荐存（${st.recommended || 0}）` },
    { id: "unsaved", label: `未存（${st.unsaved || 0}）` },
    { id: "archived", label: `✓ 已存（${st.archived || 0}）` },
  ];
  const filterSeg = h("div", { class: "seg" }, filters.map((f) => h("button", {
    class: `seg-btn${formState.status === f.id ? " active" : ""}`,
    text: f.label,
    onclick: () => {
      formState.status = f.id;
      triggerView({ status: f.id });
    },
  })));

  const recCount = Number(st.recommended || 0);
  const toolbar = h("div", { class: "toolbar" }, [
    filterSeg,
    h("div", { class: "row" }, [
      h("button", {
        class: "btn sm primary",
        text: `存全部推荐（${recCount}）`,
        disabled: recCount === 0,
        onclick: () => {
          selected.clear();
          runCommand("archive-save", { rec: true });
        },
      }),
      h("button", {
        class: "btn sm",
        text: `归档选中（${selected.size}）`,
        disabled: selected.size === 0,
        onclick: () => {
          const ids = Array.from(selected).join(",");
          selected.clear();
          runCommand("archive-save", { ids });
        },
      }),
    ]),
  ]);

  const listNode = sessions.length > 0
    ? h("div", { class: "session-list" }, sessions.map((s) => renderSessionItem(s)))
    : h("div", { class: "empty", text: "当前筛选条件下没有会话。可切换筛选或先增量更新会话索引。" });

  return h("div", { style: "display:flex;flex-direction:column;gap:10px" }, [
    toolbar,
    h("div", { class: "small muted", text: `显示 ${sessions.length} 条 · 按推荐优先排序（推荐按分值降序，其余按最近更新时间）` }),
    listNode,
  ]);
}

function renderMetricCard(label, value, sub, extra) {
  return h("div", { class: "card metric-card" }, [
    h("div", { class: "metric-label", text: label }),
    h("div", { class: "metric-value", text: String(value) }),
    h("div", { class: "metric-sub", text: sub }),
    extra || null,
  ]);
}

function renderShareBar(rows) {
  if (!rows || rows.length === 0) {
    return h("div", { class: "empty", text: "暂无归档来源数据。" });
  }
  const bar = h("div", { class: "share-bar" }, rows.map((r, idx) => h("div", {
    class: "share-seg",
    title: `${r.label}：${r.count}（${r.share}%）`,
    style: `width:${Math.max(Number(r.share || 0), 0)}%;background:${SHARE_COLORS[idx % SHARE_COLORS.length]}`,
  })));
  const legend = h("div", { class: "share-legend" }, rows.map((r, idx) => h("span", {}, [
    h("span", { class: "share-dot", style: `background:${SHARE_COLORS[idx % SHARE_COLORS.length]}` }),
    `${r.label} ${r.count}（${r.share}%）`,
  ])));
  return h("div", {}, [bar, legend]);
}

function renderReportTab(data) {
  const report = data.report || {};
  const blocks = report.blocks || {};
  const inbox = blocks.inbox || {};
  const captures = blocks.captures || {};
  const totals = report.totals || {};
  const recent = Array.isArray(blocks.recent) ? blocks.recent : [];

  const weekSource = Array.isArray(captures.by_source) && captures.by_source.length
    ? h("div", { class: "small muted", text: "本周来源：" + captures.by_source.map((s) => `${s.label} ${s.count}`).join(" · ") })
    : null;

  const recentNode = recent.length > 0
    ? h("div", { class: "recent-list" }, recent.map((r) => h("div", { class: "recent-row" }, [
        h("div", { class: "recent-title", text: r.title || "（无标题）" }),
        h("div", { class: "small muted", text: `${r.source_label || r.source || "-"} · ${r.archived_at || "-"} · ${r.note_path || "-"}` }),
      ])))
    : h("div", { class: "empty", text: "暂无归档记录。" });

  const grid = h("div", { class: "report-grid" }, [
    renderMetricCard(
      "收件箱待整理",
      inbox.untriaged || 0,
      `收件箱总数 ${inbox.total || 0} · 已打标 ${inbox.tagged || 0}`,
    ),
    renderMetricCard(
      "本周捕获",
      captures.this_week || 0,
      `${report.week || "-"}（${report.week_start || "-"} ~ ${report.week_end || "-"}）· 收件箱本周新增 ${captures.inbox_this_week || 0}`,
      weekSource,
    ),
    h("div", { class: "card" }, [
      h("div", { class: "metric-label", text: "最近归档清单" }),
      recentNode,
    ]),
  ]);

  const totalsCard = h("div", { class: "card", style: "display:flex;flex-direction:column;gap:10px" }, [
    h("div", { class: "row-between" }, [
      h("div", { class: "metric-label", text: "总量与来源占比" }),
      h("div", { class: "row", style: "gap:12px" }, [
        h("span", {}, ["已存总量 ", h("strong", { style: "font-size:18px", text: String(totals.archived || 0) })]),
        h("span", { class: "small muted", text: `评估未存 ${totals.evaluated || 0}` }),
      ]),
    ]),
    renderShareBar(Array.isArray(totals.by_source) ? totals.by_source : []),
  ]);

  const footer = h("div", { class: "row-between", style: "padding-top:4px" }, [
    h("span", { class: "small muted", text: `周报存档：${report.report_path || "-"}（${report.report_exists ? "已生成" : "尚未生成，点右上角刷新"}）` }),
    h("span", { class: "small muted", text: `生成时间：${report.generated_at || "-"}（实时计算，刷新周报存档后才落盘）` }),
  ]);

  return h("div", { style: "display:flex;flex-direction:column;gap:12px" }, [grid, totalsCard, footer]);
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);

  const page = h("div", { class: "page" });
  page.appendChild(renderHeader(currentData));
  page.appendChild(renderStatsStrip(currentData));
  page.appendChild(h("div", { class: "row-between" }, [renderTabs()]));

  if (formState.tab === "report") {
    page.appendChild(renderReportTab(currentData));
  } else {
    page.appendChild(renderSessionsTab(currentData));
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
      status: f.status || "all",
      limit: Number(f.limit || 100),
      tab: f.tab === "report" ? "report" : "sessions",
    };
  }
  draw();
});

window.addEventListener("resize", reportHeight);
