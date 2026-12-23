// Operations audit log explorer (multi-filter + detail + parameter backfill) and CLI log tail viewer.

import { apiGet } from "../api.js";
import { clear, el, formatBytes, modeBadgeMeta, renderObjectCards, statusBadgeMeta } from "../render.js";

export function renderAuditView({ tools, onRefillParams }) {
  const root = el("div", { class: "stack" });
  let tab = "operations"; // operations | tool_logs

  const headerTabs = el("div", { class: "tabs" });
  const content = el("div", { class: "stack" });

  function drawHeader() {
    clear(headerTabs);
    for (const [id, label] of [["operations", "操作审计"], ["tool_logs", "CLI 自带日志"]]) {
      headerTabs.appendChild(
        el("button", {
          class: `tab-btn${tab === id ? " active" : ""}`,
          text: label,
          onclick: () => { tab = id; drawHeader(); drawBody(); },
        })
      );
    }
  }

  async function drawOperations() {
    clear(content);
    const filters = { tool: "", command: "", mode: "", status: "", since: "", until: "", q: "", offset: 0, limit: 30 };

    const toolSel = el("select", { class: "select" }, [
      el("option", { value: "", text: "全部工具" }),
      ...tools.map((t) => el("option", { value: t.id, text: t.name })),
    ]);
    const modeSel = el("select", { class: "select" }, [
      el("option", { value: "", text: "全部模式" }),
      ...["read", "write", "danger"].map((m) => el("option", { value: m, text: m })),
    ]);
    const statusSel = el("select", { class: "select" }, [
      el("option", { value: "", text: "全部状态" }),
      ...["ok", "warning", "failed", "timeout", "canceled"].map((s) => el("option", { value: s, text: s })),
    ]);
    const cmdInp = el("input", { class: "input", type: "text", placeholder: "命令 ID" });
    const qInp = el("input", { class: "input", type: "search", placeholder: "关键词搜索" });
    const sinceInp = el("input", { class: "input", type: "date" });
    const untilInp = el("input", { class: "input", type: "date" });

    const tableBox = el("div", { class: "card stack-sm" });
    const detailBox = el("div");

    async function load() {
      const qs = new URLSearchParams();
      if (toolSel.value) qs.set("tool", toolSel.value);
      if (modeSel.value) qs.set("mode", modeSel.value);
      if (statusSel.value) qs.set("status", statusSel.value);
      if (cmdInp.value.trim()) qs.set("command", cmdInp.value.trim());
      if (qInp.value.trim()) qs.set("q", qInp.value.trim());
      if (sinceInp.value) qs.set("since", new Date(`${sinceInp.value}T00:00:00`).toISOString());
      if (untilInp.value) qs.set("until", new Date(`${untilInp.value}T23:59:59.999`).toISOString());
      qs.set("limit", String(filters.limit));
      qs.set("offset", String(filters.offset));

      clear(tableBox);
      try {
        const res = await apiGet(`/api/audit?${qs.toString()}`);
        const items = res.items || [];
        if (items.length === 0) {
          tableBox.appendChild(el("div", { class: "callout", text: "暂无匹配的审计记录。" }));
          return;
        }
        const tbody = el("tbody");
        for (const rec of items) {
          const sm = statusBadgeMeta(rec.status, null);
          const mm = modeBadgeMeta(rec.mode);
          const tr = el("tr", {
            style: "cursor:pointer",
            onclick: () => {
              clear(detailBox);
              detailBox.appendChild(
                el("div", { class: "card stack-sm" }, [
                  el("div", { class: "row-between" }, [
                    el("h3", { class: "card-title", text: `审计详情：${rec.tool} / ${rec.command}` }),
                    el("button", {
                      class: "btn btn-sm btn-primary",
                      text: "回填参数到表单",
                      onclick: () => onRefillParams?.(rec.tool, rec.command, rec.params || {}),
                    }),
                  ]),
                  renderObjectCards(rec),
                ])
              );
            },
          }, [
            el("td", { class: "mono small", text: rec.ts || "-" }),
            el("td", { text: rec.tool }),
            el("td", { class: "mono", text: rec.command }),
            el("td", { text: rec.phase }),
            el("td", {}, el("span", { class: `badge ${mm.cls}`, text: mm.label })),
            el("td", {}, el("span", { class: `badge ${sm.cls}`, text: sm.label })),
            el("td", { class: "mono", text: String(rec.exit_code ?? "-") }),
            el("td", { text: `${rec.duration_ms ?? 0} ms` }),
            el("td", { class: "mono small cmd-cell", title: rec.command_line || "", text: rec.command_line || "-" }),
          ]);
          tbody.appendChild(tr);
        }
        const table = el("table", { class: "data-table" }, [
          el("thead", {}, el("tr", {}, [
            "时间", "工具", "命令", "阶段", "模式", "状态", "退出码", "耗时", "实际执行命令",
          ].map((h) => el("th", { text: h })))),
          tbody,
        ]);
        tableBox.appendChild(el("div", { class: "row-between small muted" }, [
          el("span", { text: `共 ${res.total} 条（当前 ${filters.offset + 1} - ${filters.offset + items.length}）` }),
          el("div", { class: "row" }, [
            el("button", {
              class: "btn btn-sm",
              text: "上一页",
              disabled: filters.offset <= 0,
              onclick: () => { filters.offset = Math.max(0, filters.offset - filters.limit); load(); },
            }),
            el("button", {
              class: "btn btn-sm",
              text: "下一页",
              disabled: filters.offset + items.length >= res.total,
              onclick: () => { filters.offset += filters.limit; load(); },
            }),
          ]),
        ]));
        tableBox.appendChild(el("div", { class: "table-wrap" }, table));
      } catch (err) {
        tableBox.appendChild(el("div", { class: "callout callout-danger", text: `加载审计记录失败：${err.message}` }));
      }
    }

    const filterCard = el("div", { class: "card stack-sm" }, [
      el("div", { class: "form-grid" }, [
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "工具" }), toolSel]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "模式" }), modeSel]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "状态" }), statusSel]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "命令 ID" }), cmdInp]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "起始日期" }), sinceInp]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "结束日期" }), untilInp]),
        el("div", { class: "field" }, [el("label", { class: "field-label", text: "关键词" }), qInp]),
      ]),
      el("div", { class: "row" }, [
        el("button", { class: "btn btn-primary btn-sm", text: "筛选", onclick: () => { filters.offset = 0; load(); } }),
        el("button", {
          class: "btn btn-sm",
          text: "清空",
          onclick: () => {
            toolSel.value = ""; modeSel.value = ""; statusSel.value = "";
            cmdInp.value = ""; qInp.value = ""; sinceInp.value = ""; untilInp.value = "";
            filters.offset = 0;
            load();
          },
        }),
      ]),
    ]);
    content.appendChild(filterCard);
    content.appendChild(tableBox);
    content.appendChild(detailBox);
    await load();
  }

  async function drawToolLogs() {
    clear(content);
    const logChoices = [];
    for (const t of tools) {
      for (const lf of t.log_files || []) {
        logChoices.push({ toolId: t.id, toolName: t.name, ...lf });
      }
    }
    if (logChoices.length === 0) {
      content.appendChild(el("div", { class: "callout", text: "当前工具均未声明 log_files 日志白名单。" }));
      return;
    }
    let selected = logChoices[0];
    const selEl = el("select", { class: "select", style: "max-width:380px" },
      logChoices.map((lc, i) => el("option", { value: String(i), text: `${lc.toolName} · ${lc.label} (${lc.format})` }))
    );
    const linesInp = el("input", { class: "input", type: "number", value: "200", min: "10", max: "1000", style: "width:110px" });
    const viewBox = el("div", { class: "card stack-sm" });

    async function loadLog() {
      clear(viewBox);
      viewBox.appendChild(el("div", { class: "muted", text: "正在读取日志尾部…" }));
      try {
        const res = await apiGet(`/api/audit/tool-logs/${encodeURIComponent(selected.toolId)}/${encodeURIComponent(selected.id)}?lines=${encodeURIComponent(linesInp.value || "200")}`);
        clear(viewBox);
        if (!res.exists) {
          viewBox.appendChild(el("div", { class: "callout", text: "日志文件尚未生成。" }));
          return;
        }
        viewBox.appendChild(
          el("div", { class: "row-between small muted" }, [
            el("span", { text: `文件大小 ${formatBytes(res.size)} · 更新于 ${res.updated_at || "-"}${res.truncated ? "（已截取尾部）" : ""}` }),
            el("span", { class: "badge badge-info", text: "只读 · 已脱敏" }),
          ])
        );
        if (res.format === "jsonl" && Array.isArray(res.entries) && res.entries.length > 0) {
          viewBox.appendChild(el("pre", { class: "pre-box", text: res.entries.map((e) => JSON.stringify(e)).join("\n") }));
        } else {
          viewBox.appendChild(el("pre", { class: "pre-box", text: (res.lines || []).join("\n") || "(空文件)" }));
        }
      } catch (err) {
        clear(viewBox);
        viewBox.appendChild(el("div", { class: "callout callout-danger", text: `读取失败：${err.message}` }));
      }
    }

    selEl.addEventListener("change", () => {
      selected = logChoices[Number(selEl.value)] || logChoices[0];
      loadLog();
    });

    content.appendChild(
      el("div", { class: "card row" }, [
        selEl,
        el("span", { class: "small muted", text: "尾部行数" }),
        linesInp,
        el("button", { class: "btn btn-sm btn-primary", text: "刷新日志", onclick: loadLog }),
      ])
    );
    content.appendChild(viewBox);
    await loadLog();
  }

  function drawBody() {
    if (tab === "operations") drawOperations();
    else drawToolLogs();
  }

  root.appendChild(
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: "审计与日志" }),
        el("p", { class: "page-subtitle", text: "集中查询脱敏 Web 执行记录，或只读查看各 CLI 自带运行日志尾部。" }),
      ]),
      headerTabs,
    ])
  );
  root.appendChild(content);
  drawHeader();
  drawBody();
  return root;
}
