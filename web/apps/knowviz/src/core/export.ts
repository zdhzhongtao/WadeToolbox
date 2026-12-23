/**
 * 导出当前交互区为 PNG 或 SVG。
 * - SVG：克隆 SVG 元素，把计算样式（含 CSS 变量解析后的颜色）内联为 style，序列化为独立 .svg
 * - PNG：由 SVG 序列化后经 Image 绘制到 Canvas（默认 2 倍像素比）导出
 */
const INLINE_PROPS = [
  'fill',
  'fill-opacity',
  'stroke',
  'stroke-width',
  'stroke-opacity',
  'stroke-dasharray',
  'stroke-linecap',
  'stroke-linejoin',
  'opacity',
  'font-family',
  'font-size',
  'font-weight',
  'font-style',
  'text-anchor',
  'dominant-baseline',
  'letter-spacing',
  'paint-order',
]

function inlineSvgStyles(source: SVGSVGElement, dark: boolean): SVGSVGElement {
  const clone = source.cloneNode(true) as SVGSVGElement
  const rect = source.getBoundingClientRect()
  const width = Math.max(1, Math.round(rect.width))
  const height = Math.max(1, Math.round(rect.height))
  if (!clone.getAttribute('viewBox')) clone.setAttribute('viewBox', `0 0 ${width} ${height}`)
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  clone.setAttribute('width', String(width))
  clone.setAttribute('height', String(height))

  const srcEls: Element[] = [source, ...Array.from(source.querySelectorAll('*'))]
  const dstEls: Element[] = [clone, ...Array.from(clone.querySelectorAll('*'))]
  srcEls.forEach((src, i) => {
    const dst = dstEls[i]
    if (!dst || !(dst instanceof SVGElement)) return
    const cs = getComputedStyle(src)
    for (const prop of INLINE_PROPS) {
      const value = cs.getPropertyValue(prop)
      if (value) dst.style.setProperty(prop, value)
    }
  })

  const bg = document.createElementNS('http://www.w3.org/2000/svg', 'rect')
  bg.setAttribute('width', '100%')
  bg.setAttribute('height', '100%')
  const computedBg = getComputedStyle(source).backgroundColor
  const hasBg = computedBg && computedBg !== 'rgba(0, 0, 0, 0)' && computedBg !== 'transparent'
  bg.setAttribute('fill', hasBg ? computedBg : dark ? '#111b2e' : '#ffffff')
  clone.insertBefore(bg, clone.firstChild)

  // 去掉交互手柄 / 仅屏幕阅读器元素，导出更干净
  clone.querySelectorAll('[data-export-ignore="true"]').forEach((el) => el.remove())
  return clone
}

function svgToDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

function triggerDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function exportSvg(container: HTMLElement, filename: string, dark: boolean): boolean {
  const svg = container.querySelector('svg')
  if (!svg) return false
  const clone = inlineSvgStyles(svg, dark)
  const text = new XMLSerializer().serializeToString(clone)
  triggerDownload(new Blob([text], { type: 'image/svg+xml;charset=utf-8' }), `${filename}.svg`)
  return true
}

export async function exportPng(
  container: HTMLElement,
  filename: string,
  dark: boolean,
  scale = 2,
): Promise<boolean> {
  const svg = container.querySelector('svg')
  if (!svg) return false
  const clone = inlineSvgStyles(svg, dark)
  const rect = svg.getBoundingClientRect()
  const width = Math.max(1, Math.round(rect.width))
  const height = Math.max(1, Math.round(rect.height))
  const text = new XMLSerializer().serializeToString(clone)
  const img = new Image()
  img.decoding = 'async'
  const loaded = new Promise<void>((resolve, reject) => {
    img.onload = () => resolve()
    img.onerror = () => reject(new Error('SVG 渲染失败'))
  })
  img.src = svgToDataUrl(text)
  try {
    await loaded
  } catch {
    return false
  }
  const canvas = document.createElement('canvas')
  canvas.width = width * scale
  canvas.height = height * scale
  const ctx = canvas.getContext('2d')
  if (!ctx) return false
  ctx.scale(scale, scale)
  ctx.drawImage(img, 0, 0, width, height)
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/png'))
  if (!blob) return false
  triggerDownload(blob, `${filename}.png`)
  return true
}
