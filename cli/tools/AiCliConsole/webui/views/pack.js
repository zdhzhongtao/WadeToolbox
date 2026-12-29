// AI CLI 控制台 · ContextPack 上下文编译视图（沙箱 iframe）：
// 通过 parent.postMessage 与 WadeCliHub 交互：
//   pack-view    — 只读预览仓库压缩骨架、统计、目标规则文件状态与近期报告
//   pack-build   — 编译并写入 %LOCALAPPDATA%\AiCliConsole\reports\pack-*.md
//   pack-inject  — 危险写（自动先走 --dry-run 预览 diff，用户确认后才备份写入）
//   pack-restore — 从 backups\pack\ 回滚目标规则文件
// 安全约定：纯 DOM 节点构建（无 raw HTML 注入），零外部网络引用。

const root = document.getElementById("view-root");
const styleEl = document.createElement("style");
styleEl.textContent = `
  * { box-sizing: border-box; }
  body { font-family: var(--font-sans); font-size: 13px; line-height: 1.5; color: var(--text-primary); }
  .page { display: flex; flex-direction: column; gap: 13px; }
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

  .input {
    height: 32px; padding: 0 10px; border-radius: var(--radius-md);
    border: 1px solid var(--border-strong); background: var(--bg-surface);
    color: var(--text-primary); font: inherit; font-size: 12.5px;
    outline: none; min-width: 0;
  }
  .input:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }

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
    background: var(--bg-surface); padding: 13px 15px;
  }
  .form-grid { display: flex; flex-direction: column; gap: 10px; }
  .form-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .label { font-size: 12px; font-weight: 600; color: var(--text-secondary); min-width: 68px; }

  .badge {
    display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px;
    border: 1px solid var(--border-subtle); font-size: 11px; font-weight: 600;
    background: var(--bg-subtle); color: var(--text-secondary); white-space: nowrap;
  }
  .badge-ok { background: var(--ok-soft); color: var(--ok); border-color: var(--ok-border); }
  .badge-warn { background: var(--warn-soft); color: var(--warn); border-color: var(--warn-border); }
  .badge-danger { background: var(--danger-soft); color: var(--danger); border-color: var(--danger-border); }
  .badge-info { background: var(--info-soft); color: var(--info); border-color: var(--info-border); }

  .stats-strip {
    display: flex; align-items: center; justify-content: space-between;
    gap: 8px 14px; flex-wrap: wrap;
    padding: 9px 12px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-size: 12px; color: var(--text-secondary);
  }
  .stats-strip strong { color: var(--text-primary); font-variant-numeric: tabular-nums; }

  .target-chip {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-surface);
    font-size: 12px; cursor: pointer; user-select: none;
  }
  .target-chip input { margin: 0; cursor: pointer; }

  .preview-box {
    margin: 0; padding: 12px 14px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-subtle);
    font-family: var(--font-mono); font-size: 12px; line-height: 1.55;
    white-space: pre-wrap; word-break: break-word;
    max-height: 520px; overflow: auto;
  }

  .err-box {
    padding: 10px 13px; border-radius: var(--radius-md);
    border: 1px solid var(--danger-border); background: var(--danger-soft);
    color: var(--danger); font-size: 12.5px;
  }

  .empty {
    padding: 24px 18px; border: 1px dashed var(--border-strong); border-radius: var(--radius-lg);
    color: var(--text-muted); font-size: 13px; text-align: center;
    display: flex; flex-direction: column; align-items: center; gap: 8px;
  }

  .report-list { display: flex; flex-direction: column; gap: 6px; }
  .report-row {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 7px 10px; border-radius: var(--radius-md);
    border: 1px solid var(--border-subtle); background: var(--bg-surface);
    font-size: 12px;
  }
`;
document.head.appendChild(styleEl);

let currentData = null;
let currentCommand = "pack-view";
let formState = {
  repo: "",
  budget: 16000,
  task: "",
};
let selectedTargets = new Set(["claude", "codex", "gemini", "copilot"]);
let createIfMissing = false;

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

function runCommand(command, params) {
  parent.postMessage({ type: "run", command, params: params || {} }, "*");
}

function triggerPreview() {
  const repo = (formState.repo || "").trim();
  const params = { budget: Number(formState.budget || 16000) };
  if (repo) params.repo = repo;
  if ((formState.task || "").trim()) params.task = formState.task.trim();
  runCommand(currentCommand, params);
}

function triggerBuild() {
  const repo = (formState.repo || "").trim();
  if (!repo) return;
  const params = { repo_path: repo, budget: Number(formState.budget || 16000) };
  if ((formState.task || "").trim()) params.task = formState.task.trim();
  runCommand("pack-build", params);
}

function triggerInjectPreview() {
  const repo = (formState.repo || "").trim();
  const targets = Array.from(selectedTargets);
  if (!repo || !targets.length) return;
  const params = {
    repo_path: repo,
    budget: Number(formState.budget || 16000),
    targets: targets.join(","),
  };
  if ((formState.task || "").trim()) params.task = formState.task.trim();
  if (createIfMissing) params.create = true;
  runCommand("pack-inject", params);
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
        h("h2", { class: "page-title", text: "上下文编译（ContextPack）" }),
        h("span", { class: "badge badge-info", text: "零依赖 · 目标仓库默认只读" }),
      ]),
      h("div", { class: "page-sub mono", text: data.reports_dir || "" }),
    ]),
    h("div", { class: "row" }, [
      h("button", { class: "btn sm ghost", text: "刷新", onclick: () => triggerPreview() }),
    ]),
  ]);
}

function renderControlCard(data) {
  let buildBtn = null;
  let injectBtn = null;
  const syncButtons = () => {
    const hasRepo = Boolean((formState.repo || "").trim());
    if (buildBtn) buildBtn.disabled = !hasRepo;
    if (injectBtn) injectBtn.disabled = !hasRepo || selectedTargets.size === 0;
  };

  const repoInput = h("input", {
    class: "input mono grow",
    type: "text",
    value: formState.repo,
    placeholder: "输入目标仓库根目录路径，例如：C:\\1A.Work\\Tool.Code\\WadeToolbox",
    oninput: (e) => {
      formState.repo = e.target.value;
      syncButtons();
    },
    onkeydown: (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        triggerPreview();
      }
    },
  });

  const taskInput = h("input", {
    class: "input grow",
    type: "text",
    value: formState.task,
    placeholder: "可选：输入任务关键词以提升相关模块权重（如：auth 路由 / 导出报表）",
    oninput: (e) => { formState.task = e.target.value; },
    onkeydown: (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        triggerPreview();
      }
    },
  });

  const budgetSeg = h("div", { class: "seg" }, [
    { val: 8000, label: "8k" },
    { val: 16000, label: "16k" },
    { val: 32000, label: "32k" },
  ].map((b) => h("button", {
    class: `seg-btn${Number(formState.budget) === b.val ? " active" : ""}`,
    type: "button",
    text: b.label,
    onclick: () => {
      formState.budget = b.val;
      if ((formState.repo || "").trim()) triggerPreview();
      else draw();
    },
  })));

  const targetDefs = Array.isArray(data.target_files) && data.target_files.length
    ? data.target_files
    : [
        { target: "claude", filename: "CLAUDE.md", exists: false, has_managed_block: false },
        { target: "codex", filename: "AGENTS.md", exists: false, has_managed_block: false },
        { target: "gemini", filename: "GEMINI.md", exists: false, has_managed_block: false },
        { target: "copilot", filename: ".github/copilot-instructions.md", exists: false, has_managed_block: false },
      ];

  const targetChecks = targetDefs.map((t) => {
    const cb = h("input", {
      type: "checkbox",
      checked: selectedTargets.has(t.target),
      onchange: (e) => {
        if (e.target.checked) selectedTargets.add(t.target);
        else selectedTargets.delete(t.target);
        syncButtons();
      },
    });
    const statusText = t.has_managed_block ? "已托管" : (t.exists ? "已存在" : "未创建");
    return h("label", { class: "target-chip" }, [
      cb,
      h("span", { class: "mono", text: t.filename }),
      h("span", { class: `badge${t.has_managed_block ? " badge-ok" : (t.exists ? " badge-info" : "")}`, text: statusText }),
    ]);
  });

  const createChk = h("input", {
    type: "checkbox",
    checked: createIfMissing,
    onchange: (e) => { createIfMissing = Boolean(e.target.checked); },
  });

  const hasRepo = Boolean((formState.repo || "").trim());
  buildBtn = h("button", { class: "btn sm primary", type: "button", text: "生成报告 (.md)", disabled: !hasRepo, onclick: () => triggerBuild() });
  injectBtn = h("button", { class: "btn sm", type: "button", text: "注入预演 (dry-run)", disabled: !hasRepo || selectedTargets.size === 0, onclick: () => triggerInjectPreview() });

  return h("div", { class: "card form-grid" }, [
    h("div", { class: "form-row" }, [
      h("span", { class: "label", text: "仓库路径" }),
      repoInput,
    ]),
    h("div", { class: "form-row" }, [
      h("span", { class: "label", text: "Token 预算" }),
      budgetSeg,
      h("span", { class: "small muted", text: "（留 10% 余量，CJK≈1.5/字，ASCII≈0.28/字符）" }),
    ]),
    h("div", { class: "form-row" }, [
      h("span", { class: "label", text: "任务聚焦" }),
      taskInput,
    ]),
    h("div", { class: "row-between", style: "padding-top:4px;border-top:1px solid var(--border-subtle)" }, [
      h("div", { class: "row" }, [
        h("span", { class: "label", text: "注入目标" }),
        ...targetChecks,
        h("label", { class: "target-chip" }, [
          createChk,
          h("span", { text: "不存在时新建" }),
        ]),
      ]),
      h("div", { class: "row" }, [
        h("button", { class: "btn sm", type: "button", text: "预览压缩", onclick: () => triggerPreview() }),
        buildBtn,
        injectBtn,
      ]),
    ]),
  ]);
}

function renderStatsStrip(data) {
  const st = data.stats;
  if (!st) return null;
  const hs = st.git_hotspots || {};
  const ratio = st.compression_ratio || 1;
  const tTok = st.tier_tokens || {};
  const hsLabel = hs.available ? `Git 热点 ${hs.tracked_files || 0} 文件` : `Git 已降级(${hs.reason || "-"})`;

  return h("div", { class: "stats-strip" }, [
    h("div", { class: "row", style: "gap:12px" }, [
      h("span", {}, ["文件 ", h("strong", { text: `${st.included_files}/${st.file_count}` })]),
      h("span", {}, ["符号 ", h("strong", { text: String(st.symbol_count || 0) })]),
      h("span", {}, [
        "Token ",
        h("strong", { text: `${Number(st.estimated_tokens || 0).toLocaleString()} / ${Number(data.budget || 0).toLocaleString()}` }),
      ]),
      h("span", {}, ["压缩比 ", h("strong", { text: `${ratio}x` })]),
      h("span", {}, ["耗时 ", h("strong", { text: `${st.duration_ms || 0} ms` })]),
    ]),
    h("div", { class: "row", style: "gap:8px" }, [
      h("span", { class: "badge", text: `T1:${tTok.tier1 || 0} T2:${tTok.tier2 || 0} T3:${tTok.tier3 || 0}` }),
      h("span", { class: "badge badge-info", text: hsLabel }),
      st.skipped_sensitive > 0
        ? h("span", { class: "badge badge-warn", text: `已跳过敏感 ${st.skipped_sensitive}` })
        : null,
    ]),
  ]);
}

function copyTextWithFallback(text) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    return navigator.clipboard.writeText(text).then(() => true).catch(() => copyTextExecCommand(text));
  }
  return Promise.resolve(copyTextExecCommand(text));
}

function copyTextExecCommand(text) {
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:-9999px;left:-9999px;opacity:0;";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return Boolean(ok);
  } catch {
    return false;
  }
}

function renderPreviewCard(data) {
  const md = data.preview_markdown || "";
  if (!md) return null;
  const tipBadge = h("span", { class: "badge badge-ok", style: "display:none", text: "" });
  let tipTimer = null;
  return h("div", { class: "card", style: "display:flex;flex-direction:column;gap:8px" }, [
    h("div", { class: "row-between" }, [
      h("div", { class: "row" }, [
        h("strong", { text: `压缩预览（${data.repo_name || ""}）` }),
        tipBadge,
      ]),
      h("button", {
        class: "btn xs",
        type: "button",
        text: "复制 Markdown",
        onclick: async () => {
          const ok = await copyTextWithFallback(md);
          tipBadge.textContent = ok ? "已复制" : "请手动选择复制";
          tipBadge.style.display = "inline-flex";
          if (tipTimer) clearTimeout(tipTimer);
          tipTimer = setTimeout(() => {
            tipBadge.style.display = "none";
          }, 1800);
        },
      }),
    ]),
    h("pre", { class: "preview-box", text: md }),
  ]);
}

function renderBackupsCard(data) {
  const backups = Array.isArray(data.backups) ? data.backups : [];
  if (!backups.length || !data.repo_path) return null;
  return h("div", { class: "card", style: "display:flex;flex-direction:column;gap:8px" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: `近期 Rules 备份（可回滚，共 ${backups.length}）` }),
      h("span", { class: "small muted", text: "点击回滚预演将先展示 diff 确认" }),
    ]),
    h("div", { class: "report-list" }, backups.map((b) => h("div", { class: "report-row" }, [
      h("div", { class: "grow" }, [
        h("div", { class: "row", style: "gap:6px" }, [
          h("span", { class: "badge badge-info", text: b.target }),
          h("span", { class: "mono", style: "font-weight:600", text: b.backup_id }),
        ]),
        h("div", { class: "small muted mono", text: `${b.target_path || ""} · ${fmtBytes(b.size)} · ${b.created_at || ""}` }),
      ]),
      h("button", {
        class: "btn xs",
        type: "button",
        text: "回滚预演",
        onclick: () => runCommand("pack-restore", {
          repo_path: data.repo_path,
          target: b.target,
          backup_id: b.backup_id,
        }),
      }),
    ]))),
  ]);
}

function renderRecentReports(data) {
  const reports = Array.isArray(data.recent_reports) ? data.recent_reports : [];
  if (!reports.length) return null;
  return h("div", { class: "card", style: "display:flex;flex-direction:column;gap:8px" }, [
    h("div", { class: "row-between" }, [
      h("strong", { text: `近期生成报告（${reports.length}）` }),
      h("span", { class: "small muted", text: "可在 WadeCliHub 产物面板中预览与下载" }),
    ]),
    h("div", { class: "report-list" }, reports.map((r) => h("div", { class: "report-row" }, [
      h("div", { class: "grow" }, [
        h("div", { class: "mono", style: "font-weight:600", text: r.name }),
        h("div", { class: "small muted mono", text: r.path }),
      ]),
      h("div", { class: "row" }, [
        h("span", { class: "small muted", text: fmtBytes(r.size_bytes) }),
        h("span", { class: "small muted", text: r.modified_at || "" }),
      ]),
    ]))),
  ]);
}

function draw() {
  if (!currentData) return;
  while (root.firstChild) root.removeChild(root.firstChild);

  const page = h("div", { class: "page" });
  page.appendChild(renderHeader(currentData));
  page.appendChild(renderControlCard(currentData));

  if (currentData.error) {
    page.appendChild(h("div", { class: "err-box", text: currentData.error }));
  }

  if (currentData.has_repo && currentData.stats) {
    page.appendChild(renderStatsStrip(currentData));
    page.appendChild(renderPreviewCard(currentData));
  } else if (!currentData.error) {
    page.appendChild(h("div", { class: "empty" }, [
      h("div", { style: "font-size:14px;font-weight:700;color:var(--text-primary)", text: "输入仓库路径开始编译高密度上下文包" }),
      h("div", { text: "扫描全程只读，自动跳过 .git / node_modules / bin / obj 与敏感密钥黑名单（.env* / *.key / *.pem / *.dat 等）。" }),
    ]));
  }

  const backupsCard = renderBackupsCard(currentData);
  if (backupsCard) page.appendChild(backupsCard);

  const recent = renderRecentReports(currentData);
  if (recent) page.appendChild(recent);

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
  if (currentData) {
    if (currentData.repo_path) formState.repo = currentData.repo_path;
    if (currentData.budget) formState.budget = Number(currentData.budget);
    if (currentData.task !== undefined) formState.task = currentData.task || "";
  }
  draw();
});

window.addEventListener("resize", reportHeight);
