import { el } from '../../core/dom'
import { copy, fmtBytes } from '../../core/kit'
import { md5 } from '../../core/md5'
import type { ToolCtx } from '../../core/types'
import { btn, check, pane, toolbar } from '../../core/ui'

type Algo = 'MD5' | 'SHA-1' | 'SHA-256' | 'SHA-384' | 'SHA-512'

const ALGOS: Algo[] = ['MD5', 'SHA-1', 'SHA-256', 'SHA-384', 'SHA-512']
const ENC = new TextEncoder()
/** 整读进内存 + 同步 MD5 的成本随体积线性上涨，超过这个量就别在浏览器里硬扛 */
const MAX_FILE_BYTES = 256 * 1024 * 1024

const toHex = (buf: ArrayBuffer): string =>
  Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')

export default function render(root: HTMLElement, ctx: ToolCtx): () => void {
  let disposed = false
  let token = 0
  let upper = false
  let timer = 0
  let fileBytes: Uint8Array<ArrayBuffer> | null = null
  let fileName = ''
  const selected = new Set<Algo>(['MD5', 'SHA-256'])

  const input = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '输入要计算哈希的文本，或点「选择文件」/ 把文件拖进来…',
  })

  const resultHost = el('div', { class: 'stack' })
  const msg = el('div', { class: 'msg' })
  const fileTag = el('span', { class: 'hint' })
  const hasSubtle = typeof crypto !== 'undefined' && Boolean(crypto.subtle)
  /** 原始摘要值（小写）。大写只影响显示，不再为了一次展示把 1GB 文件重算一遍 */
  let rows: Array<[Algo, string]> = []

  function paintRows(): void {
    resultHost.innerHTML = ''
    if (!rows.length) return
    const body = el('tbody', null)
    for (const [algo, hex] of rows) {
      const shown = upper ? hex.toUpperCase() : hex
      body.append(
        el(
          'tr',
          null,
          el('td', { class: 'k', text: algo }),
          el('td', {
            class: 'v',
            text: shown,
            title: '点击复制',
            style: { cursor: 'pointer' },
            onclick: () => copy(shown, `${algo} 已复制`),
          }),
          el('td', { text: `${Math.round(hex.length / 2)} 字节` }),
        ),
      )
    }

    resultHost.append(
      el(
        'table',
        { class: 'data' },
        el(
          'thead',
          null,
          el('tr', null, el('th', { text: '算法' }), el('th', { text: '摘要（点击复制）' }), el('th', { text: '长度' })),
        ),
        body,
      ),
    )
  }

  async function compute(): Promise<void> {
    const my = ++token
    const data = fileBytes ?? ENC.encode(input.value)

    if (!data.length || selected.size === 0) {
      rows = []
      resultHost.innerHTML = ''
      msg.className = 'msg'
      msg.textContent = selected.size === 0 ? '至少选一个算法' : ''
      return
    }

    const next: Array<[Algo, string]> = []
    let missingSubtle = false
    for (const algo of ALGOS) {
      if (!selected.has(algo)) continue
      if (algo === 'MD5') {
        next.push([algo, md5(data)])
      } else if (!hasSubtle) {
        // 没有 WebCrypto 就当这行没算出来，别把提示文案伪装成摘要值
        missingSubtle = true
      } else {
        next.push([algo, toHex(await crypto.subtle.digest(algo, data))])
      }
      if (disposed || my !== token) return
    }
    if (disposed || my !== token) return

    rows = next
    paintRows()

    if (missingSubtle) {
      msg.className = 'msg err'
      msg.textContent = '当前环境不支持 WebCrypto（需 https 或 localhost），SHA 系列没算；MD5 仍可用'
      return
    }
    msg.className = 'msg info'
    msg.textContent = fileBytes
      ? `按文件「${fileName}」计算，${fmtBytes(fileBytes.length)}`
      : `按文本计算，${data.length} 字节（UTF-8）`
  }

  function loadFile(f: File): void {
    if (f.size > MAX_FILE_BYTES) {
      fileBytes = null
      fileName = ''
      fileTag.textContent = ''
      picker.value = ''
      rows = []
      resultHost.innerHTML = ''
      msg.className = 'msg err'
      msg.textContent = `文件 ${fmtBytes(f.size)} 超过 ${fmtBytes(MAX_FILE_BYTES)} 上限：整读进内存会卡死页面，大文件请用命令行算`
      return
    }
    void f.arrayBuffer().then((buf) => {
      fileBytes = new Uint8Array(buf)
      fileName = f.name
      fileTag.textContent = f.name
      void compute()
    })
  }

  const picker = el('input', { type: 'file', style: { display: 'none' } })
  picker.addEventListener('change', () => {
    const f = picker.files?.[0]
    if (f) loadFile(f)
  })

  const inputPane = pane('输入', input, {
    label: fileTag,
    actions: [
      btn('选择文件', () => picker.click()),
      btn('清空', () => {
        input.value = ''
        fileBytes = null
        fileName = ''
        fileTag.textContent = ''
        picker.value = ''
        void compute()
      }, 'ghost'),
    ],
  })

  inputPane.addEventListener('dragover', (e) => e.preventDefault())
  inputPane.addEventListener('drop', (e) => {
    e.preventDefault()
    // 不能再冒泡到 window：否则 app.ts 的全局拖拽也会处理同一个文件，紧跟着弹「当前工具不支持这种文件」
    e.stopPropagation()
    const f = (e as DragEvent).dataTransfer?.files?.[0]
    if (f) loadFile(f)
  })

  input.addEventListener('input', () => {
    window.clearTimeout(timer)
    timer = window.setTimeout(() => void compute(), 200)
  })

  const algoBoxes = el('div', { class: 'row' })
  for (const algo of ALGOS) {
    algoBoxes.append(
      check(algo, selected.has(algo), (v) => {
        if (v) selected.add(algo)
        else selected.delete(algo)
        void compute()
      }),
    )
  }

  const bar = toolbar(
    algoBoxes,
    el('span', { class: 'spacer' }),
    check('大写', false, (v) => {
      upper = v
      // 只换显示，不重算
      paintRows()
    }),
    btn('全部复制', () => {
      const lines = Array.from(resultHost.querySelectorAll('tbody tr')).map((tr) => {
        const tds = tr.querySelectorAll('td')
        return `${tds[0]?.textContent ?? ''}: ${tds[1]?.textContent ?? ''}`
      })
      copy(lines.join('\n'), '已复制全部摘要')
    }),
  )

  root.append(msg, bar, inputPane, el('div', { class: 'card-box', style: { marginTop: '12px' } }, resultHost), picker)
  if (ctx.src) {
    input.value = ctx.src
    void compute()
  }
  input.focus()

  return () => {
    disposed = true
    window.clearTimeout(timer)
  }
}
