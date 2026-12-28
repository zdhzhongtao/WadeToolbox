import { el } from './dom'

export const SHORTCUTS: Array<[string, string]> = [
  ['Ctrl / ⌘ + K', '聚焦搜索框'],
  ['Ctrl / ⌘ + Enter', '输入框里立即执行一次'],
  ['?', '打开这个面板'],
  ['Esc', '关闭弹窗，或清空搜索'],
  ['Tab / Shift + Tab', 'Markdown 编辑器里缩进 / 反缩进'],
  ['拖拽文件到窗口', '丢给当前工具处理'],
  ['#/t/<工具id>?src=…', '深链：把内容直接带进工具'],
]

let host: HTMLElement | null = null
let closeCurrent: (() => void) | null = null

export function openShortcuts(): void {
  if (closeCurrent) {
    closeCurrent()
    return
  }
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const appRoot = document.getElementById('app')
  const prevInert = appRoot?.inert ?? false

  const closeBtn = el('button', {
    class: 'btn ghost modal-close',
    type: 'button',
    'aria-label': '关闭快捷键面板',
    title: '关闭（Esc）',
    text: '×',
    onclick: () => close(),
  })

  const panel = el(
    'div',
    { class: 'modal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': '快捷键', tabindex: -1 },
    el('div', { class: 'modal-head' }, el('strong', { text: '快捷键' }), el('span', { class: 'spacer' }), closeBtn),
    el(
      'div',
      { class: 'shortcut-list' },
      ...SHORTCUTS.map(([k, v]) =>
        el('div', { class: 'shortcut-row' }, el('kbd', { text: k }), el('span', { text: v })),
      ),
    ),
    el('div', { class: 'hint', style: { marginTop: '10px' } }, '按 Esc 或再按一次 ? 关闭'),
  )
  host = el('div', {
    class: 'modal',
    onclick: (e: Event) => {
      if (e.target === host) close()
    },
  }, panel)
  if (appRoot) appRoot.inert = true
  document.body.appendChild(host)
  panel.focus()

  const onKey = (e: KeyboardEvent) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault()
      e.stopPropagation()
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      close()
      return
    }
    // 面板内只有一个可聚焦控件（关闭按钮）：把 Tab 锁在面板内，防止焦点穿到遮罩背后的页面上
    if (e.key === 'Tab') {
      e.preventDefault()
      closeBtn.focus()
    }
  }
  // 使用捕获阶段注册，确保先于 app.ts 的冒泡阶段 window keydown 监听执行，stopPropagation 才真正拦截 Ctrl/⌘+K
  window.addEventListener('keydown', onKey, true)

  function close(): void {
    window.removeEventListener('keydown', onKey, true)
    host?.remove()
    host = null
    closeCurrent = null
    if (appRoot) appRoot.inert = prevInert
    if (previousFocus && document.contains(previousFocus)) previousFocus.focus()
  }
  closeCurrent = close
}
