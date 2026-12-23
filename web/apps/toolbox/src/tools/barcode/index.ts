import JsBarcode from 'jsbarcode'
import jsQR from 'jsqr'
import { el } from '../../core/dom'
import { copy, download } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'
import { onFiles, readAsDataURL } from '../../core/files'

type Tab = 'gen' | 'scan'

const FORMATS = ['CODE128', 'CODE39', 'EAN13', 'EAN8', 'UPC', 'ITF14', 'MSI', 'pharmacode', 'codabar']

/** jsBarcode 只抛一句英文「不是合法输入」，按格式给个能照着改的中文原因 */
function invalidReason(format: string): string {
  switch (format) {
    case 'EAN13':
      return 'EAN13 要 12 位数字（第 13 位校验码会自动补）；填 13 位时末位校验码必须算对'
    case 'EAN8':
      return 'EAN8 要 7 位数字（第 8 位校验码会自动补）'
    case 'UPC':
      return 'UPC 要 11 位数字（第 12 位校验码会自动补）'
    case 'ITF14':
      return 'ITF14 要 13 位数字（第 14 位校验码会自动补）'
    case 'MSI':
      return 'MSI 只能全用数字'
    case 'pharmacode':
      return 'Pharmacode 只收 3–131070 之间的整数'
    case 'codabar':
      return 'Codabar 只收数字和 - $ : / . +，首尾可以用 A–D 当起始 / 终止符'
    case 'CODE39':
      return 'CODE39 只收数字、大写字母和 - . 空格 $ / + %'
    default:
      return 'CODE128 只收 ASCII 可见字符（0–127）'
  }
}

export default function render(root: HTMLElement, ctx: { src: string | null }) {
  let tab: Tab = 'gen'
  let offFiles: (() => void) | null = null
  /** 接力进来的图片，切到识别页时消费 */
  let pendingImage: string | null = null
  /** 内容框的值跨 tab 保留 */
  let genValue = 'WadeToolbox-2026'
  const tabs = el('div', { class: 'tabs' })
  const host = el('div')
  const msg = el('div', { class: 'msg' })

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: 'gen', label: '生成条码' },
    { id: 'scan', label: '识别二维码' },
  ]

  function paintTabs(): void {
    tabs.innerHTML = ''
    for (const t of TABS) {
      tabs.append(
        el('button', {
          class: `tab${tab === t.id ? ' on' : ''}`,
          text: t.label,
          onclick: () => {
            tab = t.id
            paintTabs()
            paintBody()
          },
        }),
      )
    }
  }

  /* ---------------- 生成 ---------------- */

  function genView(): void {
    host.innerHTML = ''
    const input = el('input', { class: 'inp mono', style: { flex: '1', minWidth: '240px' }, value: genValue })
    const fmtSel = el('select', { class: 'inp w-md' })
    for (const f of FORMATS) fmtSel.append(el('option', { value: f, text: f }))
    const showText = el('input', { type: 'checkbox', checked: true })
    const canvas = el('canvas', { style: { maxWidth: '100%', height: 'auto', background: '#fff' } })
    const downloadBtn = btn('下载 PNG', () => {
      canvas.toBlob((blob) => {
        if (blob) download('barcode.png', blob, 'image/png')
      }, 'image/png')
    }, 'primary')
    // 没生成成功之前不给下载：否则下到一张空白 300×150 的图
    downloadBtn.disabled = true

    const render = (): void => {
      msg.className = 'msg'
      msg.textContent = ''
      const value = input.value
      // 首尾空格对 CODE128 是合法内容，只有判空用 trim，渲染永远用原值
      if (!value.trim()) {
        const ctx = canvas.getContext('2d')
        ctx?.clearRect(0, 0, canvas.width, canvas.height)
        downloadBtn.disabled = true
        return
      }
      try {
        JsBarcode(canvas, value, {
          format: fmtSel.value,
          width: 2,
          height: 90,
          displayValue: showText.checked,
          margin: 12,
          fontSize: 14,
          lineColor: '#101828',
          background: '#ffffff',
        })
        downloadBtn.disabled = false
      } catch {
        const ctx = canvas.getContext('2d')
        ctx?.clearRect(0, 0, canvas.width, canvas.height)
        downloadBtn.disabled = true
        msg.className = 'msg err'
        msg.textContent = `${fmtSel.value} 生成失败：${invalidReason(fmtSel.value)}。`
      }
    }

    input.addEventListener('input', () => {
      genValue = input.value
      render()
    })
    fmtSel.addEventListener('change', render)
    showText.addEventListener('change', render)

    host.append(
      msg,
      toolbar(input, fmtSel, el('label', { class: 'check' }, showText, '显示文字'), el('span', { class: 'spacer' }), downloadBtn),
      el('div', { class: 'card-box' }, el('div', { class: 'canvas-box' }, canvas)),
      el('div', { class: 'hint', style: { marginTop: '8px' } },
        'CODE128 支持任意 ASCII；EAN13 必须是 12 位数字（第 13 位校验码自动补），EAN8 是 7 位。'),
    )
    render()
    input.focus()
  }

  /* ---------------- 识别 ---------------- */

  function scanView(): void {
    host.innerHTML = ''
    const fileInput = el('input', { type: 'file', accept: 'image/*', style: { display: 'none' } })
    const canvas = el('canvas', { style: { maxWidth: '100%', height: 'auto' } })
    const out = el('pre', { class: 'out', dataset: { ph: '识别结果…' }, style: { minHeight: '80px' } })
    let result = ''

    function handleSrc(url: string): void {
      msg.className = 'msg'
      msg.textContent = ''
      out.textContent = ''
      result = ''
      const img = new Image()
      img.onload = () => {
        const maxSide = 1400
        const scale = Math.min(1, maxSide / Math.max(img.width, img.height))
        canvas.width = Math.round(img.width * scale)
        canvas.height = Math.round(img.height * scale)
        const ctx = canvas.getContext('2d', { willReadFrequently: true })
        if (!ctx) return
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
        const data = ctx.getImageData(0, 0, canvas.width, canvas.height)
        const code = jsQR(data.data, data.width, data.height, { inversionAttempts: 'attemptBoth' })
        if (code) {
          result = code.data
          out.textContent = code.data
          msg.className = 'msg ok'
          msg.textContent = `识别成功，版本 ${code.version}`
        } else {
          msg.className = 'msg warn'
          msg.textContent = '这张图里没找到二维码。试试放大码区、提高对比度，或者别裁掉三个角。'
        }
      }
      img.onerror = () => {
        msg.className = 'msg err'
        msg.textContent = '图片打不开'
      }
      img.src = url
    }

    async function handle(file: File): Promise<void> {
      handleSrc(await readAsDataURL(file))
    }

    fileInput.addEventListener('change', () => {
      const file = fileInput.files?.[0]
      if (file) void handle(file)
    })

    offFiles = onFiles((detail) => {
      const image = detail.files.find((f) => f.type.startsWith('image/'))
      if (!image) return
      void handle(image)
    })

    host.append(
      msg,
      toolbar(
        btn('选图片', () => fileInput.click(), 'primary'),
        el('span', { class: 'hint', text: '也可以直接把图片拖进窗口' }),
        el('span', { class: 'spacer' }),
        btn('复制结果', () => copy(result)),
      ),
      el('div', { class: 'panes', style: { marginTop: '12px' } },
        pane('图片', el('div', { class: 'canvas-box' }, canvas), { foot: foot(el('span', { text: '不上传，纯本地解码' })) }),
        pane('识别内容', out),
      ),
      fileInput,
    )

    if (pendingImage) {
      const url = pendingImage
      pendingImage = null
      handleSrc(url)
    }
  }

  function paintBody(): void {
    // 切 tab 先统一摘掉上一个 tab 的全局拖拽监听：否则隐藏的扫码监听还在抢文件、
    // 还把「识别成功」写进 gen 页共用的 msg
    offFiles?.()
    offFiles = null
    msg.className = 'msg'
    msg.textContent = ''
    if (tab === 'gen') genView()
    else scanView()
  }

  if (ctx.src) {
    if (/^data:image\//i.test(ctx.src)) {
      // accepts 里也声明了 image：图片接力直接进识别页
      pendingImage = ctx.src
      tab = 'scan'
    } else {
      genValue = ctx.src
    }
  }

  paintTabs()
  root.append(tabs, host)
  paintBody()
  return () => {
    offFiles?.()
    offFiles = null
  }
}
