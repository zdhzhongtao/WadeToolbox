// Developer component showcase (#/__dev/components).

import { el, renderAnsiText, renderInteractiveTable, renderObjectCards } from "../render.js";

export function renderDevShowcase() {
  return el("div", { class: "stack" }, [
    el("div", { class: "page-header" }, [
      el("div", {}, [
        el("h1", { class: "page-title", text: "组件规范预览" }),
        el("p", { class: "page-subtitle", text: "WadeCliHub 离线零构建设计系统基础元件一览（浅色 / 深色双主题）。" }),
      ]),
    ]),
    el("div", { class: "card stack-sm" }, [
      el("h3", { class: "card-title", text: "按钮与语义徽标" }),
      el("div", { class: "row" }, [
        el("button", { class: "btn btn-primary", text: "主按钮" }),
        el("button", { class: "btn", text: "次按钮" }),
        el("button", { class: "btn btn-danger", text: "危险按钮" }),
        el("button", { class: "btn btn-ghost", text: "幽灵按钮" }),
      ]),
      el("div", { class: "row" }, [
        el("span", { class: "badge badge-ok", text: "成功" }),
        el("span", { class: "badge badge-warn", text: "警告" }),
        el("span", { class: "badge badge-danger", text: "失败" }),
        el("span", { class: "badge badge-info", text: "预览 / 只读" }),
        el("span", { class: "badge badge-accent", text: "HTML 产物" }),
        el("span", { class: "badge badge-neutral", text: "待标注" }),
      ]),
    ]),
    el("div", { class: "card stack-sm" }, [
      el("h3", { class: "card-title", text: "交互表格与折叠对象" }),
      renderInteractiveTable([
        { id: "claude", status: "ok", model: "claude-sonnet", latency_ms: 142 },
        { id: "codex", status: "warning", model: "gpt-5", latency_ms: 318 },
        { id: "kimi", status: "ok", model: "kimi-k2", latency_ms: 210 },
      ]),
      renderObjectCards({
        summary: "示例状态对象",
        count: 3,
        healthy: true,
        details: { nested_flag: false, note: "自动折叠展示" },
      }),
    ]),
    el("div", { class: "card stack-sm" }, [
      el("h3", { class: "card-title", text: "白名单 ANSI 文本渲染" }),
      renderAnsiText("\x1b[32m[OK]\x1b[0m 配置校验通过\n\x1b[33m[WARN]\x1b[0m 某项凭据即将到期\n\x1b[31m[ERR]\x1b[0m 示例错误输出（已纯文本转义 <script>）"),
    ]),
  ]);
}
