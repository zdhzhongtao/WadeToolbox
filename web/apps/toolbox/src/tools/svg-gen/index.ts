import { el, escapeHtml } from '../../core/dom'
import { copy, download } from '../../core/kit'
import { btn, foot, pane } from '../../core/ui'

type Tab = 'placeholder' | 'wave' | 'grid'

/** 尺寸安全区间：太小画不出东西，太大浏览器直接卡死 */
const MIN_SIZE = 20
const MAX_SIZE = 4000

const SVG_NS = 'http://www.w3.org/2000/svg'

/** SVG 里别留 55.00000000000001 这种浮点脏值 */
const r2 = (n: number): number => Number(n.toFixed(2))

/** 空值 / 非法值回落到默认值，0 这种有效输入夹到下限（`Number(v) || 默认` 会把 0 吃掉） */
function readSize(raw: string, fallback: number): { value: number; clamped: boolean } {
  if (!raw.trim()) return { value: fallback, clamped: false }
  const n = Number(raw)
  if (!Number.isFinite(n)) return { value: fallback, clamped: false }
  const value = Math.min(MAX_SIZE, Math.max(MIN_SIZE, Math.round(n)))
  return { value, clamped: value !== Math.round(n) }
}

interface Graphic {
  width: number
  height: number
  /** SVG 源码：复制 / 下载用，文本一律先转义 */
  code: string
  /** 给用户看的提醒，空串表示没有 */
  note: string
  preserveAspectRatio?: string
  /** 预览走 DOM 构建：和 code 是同一份数据，但永远不经过 innerHTML */
  draw: (svg: SVGSVGElement) => void
}

/** 建 SVG 节点 */
function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number>,
): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag)
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v))
  return node
}

export default function render(root: HTMLElement): void {
  let tab: Tab = 'placeholder'
  let currentSvg = ''
  const tabs = el('div', { class: 'tabs' })
  const msg = el('div', { class: 'msg' })
  /** 控件行只建一次：update() 不再重建它，控件就不会被 detach（打字不掉焦点） */
  const controlsHost = el('div', { class: 'row' })
  const previewHost = el('div', { class: 'canvas-box', style: { minHeight: '180px' } })
  const codeHost = el('pre', { class: 'out', style: { minHeight: '160px' } })
  const codeFoot = el('span', { text: '' })
  const host = el(
    'div',
    null,
    msg,
    el('div', { class: 'card-box stack', style: { marginBottom: '12px' } }, controlsHost),
    el('div', { class: 'panes' },
      pane('预览', previewHost),
      pane('SVG 代码', codeHost, {
        actions: [
          btn('复制', () => copy(currentSvg)),
          btn('下载 .svg', () => download('graphic.svg', currentSvg, 'image/svg+xml;charset=utf-8')),
        ],
        foot: foot(codeFoot),
      }),
    ),
  )

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: 'placeholder', label: '占位图' },
    { id: 'wave', label: '波浪分隔' },
    { id: 'grid', label: '网格背景' },
  ]

  /** 只替换预览和代码两个节点，控件行原样留在 DOM 里 */
  function show(g: Graphic): void {
    currentSvg = g.code
    const svg = svgEl('svg', {
      xmlns: SVG_NS,
      width: g.width,
      height: g.height,
      viewBox: `0 0 ${g.width} ${g.height}`,
      style: 'max-width:100%;height:auto;display:block',
    })
    if (g.preserveAspectRatio) svg.setAttribute('preserveAspectRatio', g.preserveAspectRatio)
    g.draw(svg)
    previewHost.innerHTML = ''
    previewHost.append(svg)
    codeHost.textContent = g.code
    codeFoot.textContent = `${g.code.length} 字符`
    if (g.note) {
      msg.className = 'msg warn'
      msg.textContent = g.note
    } else {
      msg.className = 'msg'
      msg.textContent = ''
    }
  }

  /* ---------------- 占位图 ---------------- */

  function placeholderView(): void {
    controlsHost.innerHTML = ''
    const w = el('input', { class: 'inp w-sm', type: 'number', min: String(MIN_SIZE), max: String(MAX_SIZE), value: '640' })
    const h = el('input', { class: 'inp w-sm', type: 'number', min: String(MIN_SIZE), max: String(MAX_SIZE), value: '360' })
    const bg = el('input', { type: 'color', value: '#e5e7eb' })
    const fg = el('input', { type: 'color', value: '#6b7280' })
    const text = el('input', { class: 'inp', value: '640 × 360', style: { minWidth: '160px' } })

    const build = (): Graphic => {
      const ws = readSize(w.value, 640)
      const hs = readSize(h.value, 360)
      const width = ws.value
      const height = hs.value
      const labelText = text.value || `${width} × ${height}`
      // 代码里用转义后的文本；预览用 textContent，两条路都不会把 < > 当标签
      const label = escapeHtml(labelText)
      const fontSize = Math.max(12, Math.round(Math.min(width, height) / 9))
      const code = [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`,
        `  <rect width="${width}" height="${height}" fill="${bg.value}"/>`,
        `  <text x="50%" y="50%" fill="${fg.value}" font-family="-apple-system, Segoe UI, Microsoft YaHei, sans-serif" font-size="${fontSize}" font-weight="600" text-anchor="middle" dominant-baseline="middle">${label}</text>`,
        `</svg>`,
      ].join('\n')
      return {
        width,
        height,
        code,
        note: ws.clamped || hs.clamped ? `尺寸超出 ${MIN_SIZE}–${MAX_SIZE}，已按边界生成` : '',
        draw(svg) {
          const labelNode = svgEl('text', {
            x: '50%',
            y: '50%',
            fill: fg.value,
            'font-family': '-apple-system, Segoe UI, Microsoft YaHei, sans-serif',
            'font-size': fontSize,
            'font-weight': 600,
            'text-anchor': 'middle',
            'dominant-baseline': 'middle',
          })
          labelNode.textContent = labelText
          svg.append(svgEl('rect', { width, height, fill: bg.value }), labelNode)
        },
      }
    }

    const update = (): void => show(build())

    controlsHost.append(
      el('span', { class: 'hint', text: '宽' }), w,
      el('span', { class: 'hint', text: '高' }), h,
      el('span', { class: 'hint', text: '底色' }), bg,
      el('span', { class: 'hint', text: '字色' }), fg,
      el('span', { class: 'hint', text: '文字' }), text,
      el('span', { class: 'spacer' }),
      btn('刷新', update, 'primary'),
    )

    ;[w, h, text].forEach((c) => c.addEventListener('input', update))
    ;[bg, fg].forEach((c) => c.addEventListener('input', update))
    update()
  }

  /* ---------------- 波浪 ---------------- */

  function waveView(): void {
    controlsHost.innerHTML = ''
    const w = el('input', { class: 'inp w-sm', type: 'number', min: String(MIN_SIZE), max: String(MAX_SIZE), value: '1200' })
    const h = el('input', { class: 'inp w-sm', type: 'number', min: String(MIN_SIZE), max: String(MAX_SIZE), value: '120' })
    const color = el('input', { type: 'color', value: '#2563eb' })
    const opacity = el('input', { type: 'range', min: '0.2', max: '1', step: '0.05', value: '1', style: { width: '110px' } })
    const bottom = el('input', { type: 'checkbox', checked: true })

    const build = (): Graphic => {
      const ws = readSize(w.value, 1200)
      const hs = readSize(h.value, 120)
      const width = ws.value
      const height = hs.value
      // 坐标统一保留两位小数，避免 55.00000000000001 这种脏值
      const d = bottom.checked
        ? `M0 ${height} L0 ${r2(height * 0.55)} C ${r2(width * 0.25)} ${r2(height * 0.1)}, ${r2(width * 0.55)} ${r2(height * 1.05)}, ${width} ${r2(height * 0.45)} L${width} ${height} Z`
        : `M0 0 L0 ${r2(height * 0.45)} C ${r2(width * 0.25)} ${r2(height * 0.95)}, ${r2(width * 0.55)} ${r2(height * 0.05)}, ${width} ${r2(height * 0.6)} L${width} 0 Z`
      const fill = color.value
      const op = opacity.value
      const code = [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">`,
        `  <path d="${d}" fill="${fill}" fill-opacity="${op}"/>`,
        `</svg>`,
      ].join('\n')
      return {
        width,
        height,
        code,
        note: ws.clamped || hs.clamped ? `尺寸超出 ${MIN_SIZE}–${MAX_SIZE}，已按边界生成` : '',
        preserveAspectRatio: 'none',
        draw(svg) {
          svg.append(svgEl('path', { d, fill, 'fill-opacity': op }))
        },
      }
    }

    const update = (): void => show(build())

    controlsHost.append(
      el('span', { class: 'hint', text: '宽' }), w,
      el('span', { class: 'hint', text: '高' }), h,
      el('span', { class: 'hint', text: '颜色' }), color,
      el('span', { class: 'hint', text: '不透明度' }), opacity,
      el('label', { class: 'check' }, bottom, '贴底'),
      el('span', { class: 'spacer' }),
      btn('刷新', update, 'primary'),
    )

    ;[w, h].forEach((c) => c.addEventListener('input', update))
    ;[color, opacity, bottom].forEach((c) => c.addEventListener('input', update))
    update()
  }

  /* ---------------- 网格 ---------------- */

  function gridView(): void {
    controlsHost.innerHTML = ''
    const size = el('input', { class: 'inp w-sm', type: 'number', min: String(MIN_SIZE), max: String(MAX_SIZE), value: '480' })
    const cell = el('input', { class: 'inp w-sm', type: 'number', min: '4', max: '400', value: '24' })
    const line = el('input', { type: 'color', value: '#d0d5dd' })
    const bg = el('input', { type: 'color', value: '#ffffff' })

    const build = (): Graphic => {
      const ss = readSize(size.value, 480)
      const s = ss.value
      const c = Math.min(400, Math.max(4, Number(cell.value) || 24))
      const stroke = line.value
      const background = bg.value
      const code = [
        `<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 ${s} ${s}">`,
        `  <defs>`,
        `    <pattern id="grid" width="${c}" height="${c}" patternUnits="userSpaceOnUse">`,
        `      <path d="M ${c} 0 L 0 0 0 ${c}" fill="none" stroke="${stroke}" stroke-width="1"/>`,
        `    </pattern>`,
        `  </defs>`,
        `  <rect width="${s}" height="${s}" fill="${background}"/>`,
        `  <rect width="${s}" height="${s}" fill="url(#grid)"/>`,
        `</svg>`,
      ].join('\n')
      return {
        width: s,
        height: s,
        code,
        note: ss.clamped ? `尺寸超出 ${MIN_SIZE}–${MAX_SIZE}，已按边界生成` : '',
        draw(svg) {
          const defs = svgEl('defs', {})
          const pattern = svgEl('pattern', { id: 'grid', width: c, height: c, patternUnits: 'userSpaceOnUse' })
          pattern.append(svgEl('path', { d: `M ${c} 0 L 0 0 0 ${c}`, fill: 'none', stroke, 'stroke-width': 1 }))
          defs.append(pattern)
          svg.append(
            defs,
            svgEl('rect', { width: s, height: s, fill: background }),
            svgEl('rect', { width: s, height: s, fill: 'url(#grid)' }),
          )
        },
      }
    }

    const update = (): void => show(build())

    controlsHost.append(
      el('span', { class: 'hint', text: '画布' }), size,
      el('span', { class: 'hint', text: '格子' }), cell,
      el('span', { class: 'hint', text: '线条' }), line,
      el('span', { class: 'hint', text: '背景' }), bg,
      el('span', { class: 'spacer' }),
      btn('刷新', update, 'primary'),
    )

    ;[size, cell].forEach((c) => c.addEventListener('input', update))
    ;[line, bg].forEach((c) => c.addEventListener('input', update))
    update()
  }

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

  function paintBody(): void {
    if (tab === 'placeholder') placeholderView()
    else if (tab === 'wave') waveView()
    else gridView()
  }

  paintTabs()
  root.append(tabs, host)
  paintBody()
}
