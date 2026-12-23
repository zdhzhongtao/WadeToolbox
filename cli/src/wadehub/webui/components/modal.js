// Modal dialogs (confirmation with focus on Cancel, artifact HTML sandbox preview, search modal).

import { buildCommandPreview } from "../command_preview.js";
import { clear, el, renderObjectCards, renderAnsiText } from "../render.js";

const modalRoot = () => document.getElementById("modal-root");

let activeEscHandler = null;

export function closeModal() {
  const root = modalRoot();
  if (!root) return;
  clear(root);
  root.classList.add("hidden");
  if (activeEscHandler) {
    window.removeEventListener("keydown", activeEscHandler);
    activeEscHandler = null;
  }
}

export function openModal(cardEl, { onClose } = {}) {
  closeModal();
  const root = modalRoot();
  root.appendChild(cardEl);
  root.classList.remove("hidden");
  activeEscHandler = (evt) => {
    if (evt.key === "Escape") {
      closeModal();
      onClose?.();
    }
  };
  window.addEventListener("keydown", activeEscHandler);
  root.onclick = (evt) => {
    if (evt.target === root) {
      closeModal();
      onClose?.();
    }
  };
}

export function confirmDialog({
  title,
  description,
  confirmLabel = "确认",
  cancelLabel = "取消",
  danger = false,
}) {
  return new Promise((resolve) => {
    const cancelBtn = el("button", {
      class: "btn",
      text: cancelLabel,
      onclick: () => { closeModal(); resolve(false); },
    });
    const okBtn = el("button", {
      class: `btn ${danger ? "btn-danger" : "btn-primary"}`,
      text: confirmLabel,
      onclick: () => { closeModal(); resolve(true); },
    });
    const card = el("div", { class: "modal-card stack" }, [
      el("h3", { class: "card-title", text: title }),
      el("div", { class: "muted", text: description }),
      el("div", { class: "row", style: "justify-content:flex-end" }, [cancelBtn, okBtn]),
    ]);
    openModal(card, { onClose: () => resolve(false) });
    // Safety rule: default focus always lands on Cancel
    cancelBtn.focus();
  });
}

export function commandConfirmModal({
  toolName,
  tool = null,
  commandDef,
  params,
  previewResult = null,
  escalations = [],
  confirmLabel = "确认执行",
  isRetryAfterFailure = false,
}) {
  return new Promise((resolve) => {
    const selectedEscalations = new Set();
    const dangerParams = (commandDef.params || []).filter(
      (p) => p.risk === "danger" && params[p.name]
    );

    const commitLineEl = el("pre", { class: "pre-box cmd-line" });
    const previewLineEl = el("pre", { class: "pre-box cmd-line" });
    const refreshCommitLine = () => {
      const line = previewResult?.command_line || "";
      if (line) previewLineEl.textContent = line;
      if (tool) {
        commitLineEl.textContent = buildCommandPreview({
          tool,
          commandDef,
          params,
          phase: "commit",
          escalate: Array.from(selectedEscalations),
        });
      }
    };

    const cancelBtn = el("button", {
      class: "btn",
      text: "取消",
      onclick: () => { closeModal(); resolve({ confirmed: false, escalate: [] }); },
    });
    const okBtn = el("button", {
      class: `btn ${commandDef.mode === "danger" || dangerParams.length > 0 || isRetryAfterFailure ? "btn-danger" : "btn-primary"}`,
      text: confirmLabel,
      onclick: () => {
        closeModal();
        resolve({ confirmed: true, escalate: Array.from(selectedEscalations) });
      },
    });

    const maskedParams = {};
    for (const [k, v] of Object.entries(params || {})) {
      const pdef = (commandDef.params || []).find((p) => p.name === k);
      maskedParams[k] = pdef?.sensitive ? "***" : v;
    }

    const parts = [
      el("div", { class: "row-between" }, [
        el("h3", { class: "card-title", text: isRetryAfterFailure ? `需要升级确认：${commandDef.label}` : `确认操作：${toolName} · ${commandDef.label}` }),
        el("span", { class: `badge ${commandDef.mode === "danger" ? "badge-danger" : "badge-warn"}`, text: commandDef.mode === "danger" ? "危险操作" : "写操作" }),
      ]),
      el("div", { class: "small muted mono", text: `命令路径：${commandDef.argv.join(" ")}  |  参数：${JSON.stringify(maskedParams)}` }),
    ];

    if (previewResult?.command_line) {
      parts.push(
        el("div", { class: "stack-sm" }, [
          el("strong", { class: "small", text: "已执行预演命令（实际命令行）" }),
          previewLineEl,
        ])
      );
    }
    if (tool) {
      parts.push(
        el("div", { class: "stack-sm" }, [
          el("strong", { class: "small", text: "确认后将执行（实际命令行）" }),
          commitLineEl,
        ])
      );
    }

    if (dangerParams.length > 0) {
      parts.push(
        el("div", { class: "callout callout-danger stack-sm" }, [
          el("strong", { text: "高风险参数提醒" }),
          ...dangerParams.map((p) => el("div", { text: `• 已勾选：${p.label} (${p.flag || p.name})` })),
        ])
      );
    }

    if (previewResult) {
      if (previewResult.stderr && previewResult.stderr.trim()) {
        parts.push(
          el("div", { class: `callout ${previewResult.status === "failed" ? "callout-danger" : "callout-warn"} stack-sm` }, [
            el("strong", { text: previewResult.status === "failed" ? "上次执行失败信息" : "预演提示" }),
            renderAnsiText(previewResult.stderr),
          ])
        );
      }
      if (previewResult.data && typeof previewResult.data === "object") {
        const diff = previewResult.data.diff;
        if (typeof diff === "string" && diff.trim()) {
          parts.push(
            el("div", { class: "stack-sm" }, [
              el("strong", { text: "脱敏变更差异 (diff)" }),
              renderAnsiText(diff),
            ])
          );
        }
        parts.push(
          el("details", { class: "collapsible", open: !diff }, [
            el("summary", { text: "预演详情数据" }),
            el("div", { class: "collapsible-body" }, [renderObjectCards(previewResult.data)]),
          ])
        );
      } else if (typeof previewResult.data === "string" && previewResult.data.trim()) {
        parts.push(renderAnsiText(previewResult.data));
      }
    } else {
      parts.push(
        el("div", {
          class: "callout callout-warn",
          text: "该命令无干跑预演模式（previewable=false），点击确认后将直接提交执行。",
        })
      );
    }

    if (escalations.length > 0) {
      const box = el("div", { class: "callout callout-danger stack-sm" }, [
        el("strong", { text: "需要二次确认的升级选项" }),
      ]);
      for (const esc of escalations) {
        const cb = el("input", { type: "checkbox" });
        cb.addEventListener("change", () => {
          if (cb.checked) selectedEscalations.add(esc.flag);
          else selectedEscalations.delete(esc.flag);
          refreshCommitLine();
        });
        box.appendChild(
          el("label", { class: "checkbox-row danger-row" }, [
            cb,
            el("span", { text: `${esc.label} (${esc.flag})` }),
          ])
        );
      }
      parts.push(box);
    }

    refreshCommitLine();
    parts.push(el("div", { class: "row", style: "justify-content:flex-end;margin-top:8px" }, [cancelBtn, okBtn]));
    openModal(el("div", { class: "modal-card stack" }, parts), {
      onClose: () => resolve({ confirmed: false, escalate: [] }),
    });
    cancelBtn.focus();
  });
}

export function previewHtmlArtifactModal(artifact) {
  const closeBtn = el("button", { class: "btn btn-sm", text: "关闭", onclick: closeModal });
  const newTab = el("a", {
    class: "btn btn-sm btn-primary",
    href: artifact.url,
    target: "_blank",
    rel: "noopener noreferrer",
    text: "新标签打开",
  });
  const dlBtn = el("a", { class: "btn btn-sm", href: `${artifact.url}?download=1`, text: "下载" });
  const iframe = el("iframe", {
    class: "sandbox-frame grow",
    style: "flex:1 1 auto;min-height:0",
    sandbox: "allow-scripts",
    src: artifact.url,
    title: artifact.label || artifact.name,
  });
  const card = el("div", { class: "modal-card modal-wide stack-sm" }, [
    el("div", { class: "row-between" }, [
      el("div", { class: "row" }, [
        el("strong", { text: artifact.label || artifact.name }),
        el("span", { class: "badge badge-ok", text: "沙箱隔离预览" }),
      ]),
      el("div", { class: "row" }, [newTab, dlBtn, closeBtn]),
    ]),
    iframe,
  ]);
  openModal(card);
}
