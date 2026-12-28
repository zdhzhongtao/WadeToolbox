/* 各工具共用的小能力：复制、下载、提示、防抖 */

/** 最多同时挂几个 toast，超了就把最早的挤掉，免得刷屏挡住界面 */
const MAX_TOASTS = 4

export function toast(msg: string): void {
  let host = document.getElementById('toast-host')
  if (!host) {
    // index.html 里已常驻 #toast-host；这里兜底（如测试环境）也要带上 live region 语义
    host = document.createElement('div')
    host.id = 'toast-host'
    host.setAttribute('role', 'status')
    host.setAttribute('aria-live', 'polite')
    host.setAttribute('aria-atomic', 'false')
    document.body.appendChild(host)
  }
  const node = document.createElement('div')
  node.className = 'toast'
  node.textContent = msg
  host.appendChild(node)
  while (host.childElementCount > MAX_TOASTS) host.firstElementChild?.remove()
  setTimeout(() => node.remove(), 1600)
}

/** 老浏览器 / 非安全上下文的兜底复制，返回是否真的复制成功 */
function legacyCopy(text: string): boolean {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.setAttribute('readonly', '')
  ta.style.position = 'fixed'
  ta.style.top = '-1000px'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  // iOS Safari 只认 setSelectionRange
  ta.setSelectionRange(0, text.length)
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  ta.remove()
  return ok
}

export async function copy(text: string, label = '已复制'): Promise<void> {
  if (!text) {
    toast('没有可复制的内容')
    return
  }
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      toast(label)
      return
    }
  } catch {
    /* 权限被拒 / 非 https：落到兜底方案 */
  }
  // 兜底也不能假装成功，否则用户以为复制了、实际粘出来是旧的
  toast(legacyCopy(text) ? label : '复制失败，请手动选中后 Ctrl+C')
}

export function download(filename: string, content: string | Blob, mime = 'text/plain;charset=utf-8'): void {
  const blob = typeof content === 'string' ? new Blob([content], { type: mime }) : content
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 3000)
}

/** 带 cancel() 的防抖；工具卸载时能真的把待触发的回调取消掉 */
export interface Debounced<A extends unknown[]> {
  (...args: A): void
  /** 取消还没触发的那一次 */
  cancel(): void
}

export function debounce<A extends unknown[]>(fn: (...args: A) => void, ms = 180): Debounced<A> {
  let timer = 0
  const wrapped = (...args: A): void => {
    window.clearTimeout(timer)
    timer = window.setTimeout(() => {
      timer = 0
      fn(...args)
    }, ms)
  }
  return Object.assign(wrapped, {
    cancel(): void {
      window.clearTimeout(timer)
      timer = 0
    },
  })
}

export function fmtBytes(n: number): string {
  if (!Number.isFinite(n) || n < 0) return '0 B'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}

/** 统计 UTF-8 字节数，不分配临时 Blob / Uint8Array */
export function utf8ByteLength(text: string): number {
  let bytes = 0
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i)
    if (code < 0x80) {
      bytes += 1
    } else if (code < 0x800) {
      bytes += 2
    } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
      const next = text.charCodeAt(i + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        bytes += 4
        i++
      } else {
        bytes += 3
      }
    } else {
      bytes += 3
    }
  }
  return bytes
}

/** 统计行数，等价于 text.split('\n').length 但零数组分配 */
export function countLines(text: string): number {
  let lines = 1
  let pos = 0
  while ((pos = text.indexOf('\n', pos)) !== -1) {
    lines++
    pos++
  }
  return lines
}

